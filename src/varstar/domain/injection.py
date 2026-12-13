"""Injection test (SPEC §9, issue #26), pure part: artificial variable stars of known amplitude.

The artificial stars are added to **copies** of the calibrated frames (never the raw lights, never
``calibrated/``); the photometry, the differential photometry and the detection then run unchanged on
the copies, and the detection rate of the artificial stars gives the smallest amplitude detected at each
magnitude.

- ``draw_stars``: G drawn uniformly in each bin of ``injection.g_bins``, every amplitude of
  ``injection.amplitudes`` (peak to peak; 0 = constant stars, for the false alarms), ``stars_per_cell``
  stars per (bin, amplitude); sinusoid of period drawn log-uniformly in [``period_min_days``,
  ``period_max_days``] and random phase.
- ``place_stars_on_sky``: positions far from every catalogue star and from each other (``min_sep_arcsec``:
  the aperture and the sky annulus of a star never touch another star), on most frames
  (``COVERAGE``), away from the edges.
- ``frame_zero_points`` / ``injected_flux``: the flux of an artificial star of magnitude G on a frame is the
  one of the real stars of the same colour (median of ``mag_inst − G`` on that frame), so that clouds and
  airmass dim it like the others. Its total flux is set so that the main aperture (``k_aperture`` × FWHM)
  holds the same flux as a real star of the same G.
- ``add_stars``: circular Gaussian of the frame FWHM integrated over each pixel, photon noise (Poisson, in
  electrons with the detected gain). Known limit: real stars have wings and are slightly elongated; with the
  smaller apertures (1.0 × FWHM) an artificial star keeps a little more of its flux than a real one.
- ``completeness``: per bin of G and amplitude, fraction of the artificial stars found as ``candidate`` (the
  status of a star is decided over every filter at once); smallest amplitude detected half of the time (and 9
  times out of 10); false alarms among the constant ones.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from scipy.spatial import cKDTree
from scipy.special import erf

from .astrometry import WcsSolution
from .settings import InjectionSettings

INJECTION_VERSION = 2
ID_PREFIX = "inj-"
COVERAGE = 0.9              # an artificial star falls on at least 90 % of the frames kept by « quality »
COLOUR_HALF_WIDTH = 0.3     # real stars within ± 0.3 in BP−RP of the artificial ones set the flux
MIN_ZP_STARS = 5            # fewer such stars on a frame: every clean star (with a note)
DETECTED = "candidate"
LEVELS = (0.5, 0.9)         # detection rates of the smallest amplitude reported


@dataclass(frozen=True)
class FakeStar:
    """One artificial star: magnitude, light curve (``amplitude`` peak to peak) and position."""

    source_id: str
    g: float
    amplitude: float
    period_days: float
    phase: float                    # in cycles, [0, 1)
    ra: float = math.nan
    dec: float = math.nan

    def delta_mag(self, t_days: np.ndarray | float) -> np.ndarray:
        """Magnitude offset at the times ``t_days`` (JD): sinusoid of half the amplitude."""
        t = np.asarray(t_days, float)
        return 0.5 * self.amplitude * np.sin(2.0 * math.pi * (t / self.period_days + self.phase))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "FakeStar":
        return cls(str(d["source_id"]), float(d["g"]), float(d["amplitude"]), float(d["period_days"]),
                   float(d["phase"]), float(d.get("ra", math.nan)), float(d.get("dec", math.nan)))


def is_injected(ids: Iterable[Any]) -> np.ndarray:
    """True for the identifiers of artificial stars."""
    return np.array([str(s).startswith(ID_PREFIX) for s in ids], dtype=bool)


def draw_stars(s: InjectionSettings, rng: np.random.Generator) -> list[FakeStar]:
    """Magnitudes and light curves (no position yet), ``stars_per_cell`` per (bin of G, amplitude)."""
    out: list[FakeStar] = []
    lo_p, hi_p = math.log(s.period_min_days), math.log(s.period_max_days)
    for lo, hi in zip(s.g_bins, s.g_bins[1:]):
        for amp in s.amplitudes:
            for _ in range(s.stars_per_cell):
                out.append(FakeStar(f"{ID_PREFIX}{len(out) + 1:04d}", float(rng.uniform(lo, hi)), float(amp),
                                    float(math.exp(rng.uniform(lo_p, hi_p))), float(rng.uniform(0.0, 1.0))))
    return out


# =========================================================================== positions


def _unit(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    ra, dec = np.radians(np.asarray(ra, float)), np.radians(np.asarray(dec, float))
    return np.column_stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])


def _chord(arcsec: float) -> float:
    return 2.0 * math.sin(math.radians(arcsec / 3600.0) / 2.0)


def _tangent(ra: np.ndarray, dec: np.ndarray, ra0: float, dec0: float) -> tuple[np.ndarray, np.ndarray]:
    """Gnomonic projection (radians) around (ra0, dec0)."""
    a, d = np.radians(ra), np.radians(dec)
    a0, d0 = math.radians(ra0), math.radians(dec0)
    cosc = math.sin(d0) * np.sin(d) + math.cos(d0) * np.cos(d) * np.cos(a - a0)
    xi = np.cos(d) * np.sin(a - a0) / cosc
    eta = (math.cos(d0) * np.sin(d) - math.sin(d0) * np.cos(d) * np.cos(a - a0)) / cosc
    return xi, eta


def _untangent(xi: np.ndarray, eta: np.ndarray, ra0: float, dec0: float) -> tuple[np.ndarray, np.ndarray]:
    a0, d0 = math.radians(ra0), math.radians(dec0)
    rho = np.hypot(xi, eta)
    c = np.arctan(rho)
    with np.errstate(invalid="ignore", divide="ignore"):
        dec = np.where(rho > 0, np.arcsin(np.cos(c) * math.sin(d0) + eta * np.sin(c) * math.cos(d0) / rho), d0)
    ra = a0 + np.arctan2(xi * np.sin(c), rho * math.cos(d0) * np.cos(c) - eta * math.sin(d0) * np.sin(c))
    return np.degrees(ra) % 360.0, np.degrees(dec)


@dataclass(frozen=True)
class FrameArea:
    """A frame where the artificial stars must fall: its WCS, size and the margin kept from its edges."""

    wcs: WcsSolution
    width: int
    height: int
    margin_px: float

    def contains(self, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
        x, y = self.wcs.world_to_pixel(ra, dec)
        x, y = np.asarray(x, float), np.asarray(y, float)
        m = self.margin_px
        return (x >= m) & (x <= self.width - 1 - m) & (y >= m) & (y <= self.height - 1 - m)


def place_stars_on_sky(stars: Sequence[FakeStar], frames: Sequence[FrameArea], cat_ra: np.ndarray,
                       cat_dec: np.ndarray, min_sep_arcsec: float, rng: np.random.Generator,
                       tries: int = 40) -> tuple[list[FakeStar], list[str]]:
    """The stars with a position (in their order), and notes. Positions drawn uniformly over the area of the
    catalogue, kept when they fall on ``COVERAGE`` of the frames and lie ``min_sep_arcsec`` away from every
    catalogue star and every artificial star already placed. Stars left without a place are dropped (note)."""
    notes: list[str] = []
    if not stars:
        return [], notes
    cat_ra, cat_dec = np.asarray(cat_ra, float), np.asarray(cat_dec, float)
    if cat_ra.size == 0 or not frames:
        return [], ["aucune étoile au catalogue ou aucune image retenue : étoiles artificielles non placées"]
    centre = _unit(cat_ra, cat_dec).mean(axis=0)
    ra0 = math.degrees(math.atan2(centre[1], centre[0])) % 360.0
    dec0 = math.degrees(math.asin(centre[2] / np.linalg.norm(centre)))
    xi, eta = _tangent(cat_ra, cat_dec, ra0, dec0)
    box = (float(xi.min()), float(xi.max()), float(eta.min()), float(eta.max()))
    tree = cKDTree(_unit(cat_ra, cat_dec))
    chord = _chord(min_sep_arcsec)
    need = len(stars)
    placed: list[np.ndarray] = []
    for _ in range(tries):
        n = 20 * need
        cra, cdec = _untangent(rng.uniform(box[0], box[1], n), rng.uniform(box[2], box[3], n), ra0, dec0)
        on = np.zeros(n)
        for f in frames:
            on += f.contains(cra, cdec)
        keep = on >= COVERAGE * len(frames)
        if not keep.any():
            continue
        vec = _unit(cra[keep], cdec[keep])
        dist, _ = tree.query(vec)
        far = dist >= chord
        for v in vec[far]:
            if all(np.linalg.norm(v - p) >= chord for p in placed):
                placed.append(v)
                if len(placed) == need:
                    break
        if len(placed) == need:
            break
    if len(placed) < need:
        notes.append(f"{need - len(placed)} étoile(s) artificielle(s) sans place libre (écart minimal "
                     f"{min_sep_arcsec:.0f}″ aux étoiles du catalogue) : non injectées")
    out = []
    for star, v in zip(stars, placed):
        out.append(FakeStar(star.source_id, star.g, star.amplitude, star.period_days, star.phase,
                            math.degrees(math.atan2(v[1], v[0])) % 360.0, math.degrees(math.asin(v[2]))))
    return out, notes


# =========================================================================== flux


def gaussian_fraction(k: float | np.ndarray) -> float | np.ndarray:
    """Fraction of the flux of a circular Gaussian inside a radius of ``k`` × FWHM."""
    if np.ndim(k):
        return 1.0 - np.exp(-4.0 * math.log(2.0) * np.square(np.asarray(k, float)))
    return 1.0 - math.exp(-4.0 * math.log(2.0) * float(k) * float(k))


def aperture_of(bins: Sequence[Sequence[float]], g: np.ndarray, main: float) -> np.ndarray:
    """Aperture (``k`` × FWHM) that measures stars of magnitude ``g``: that of their bin ``(lo, hi, k)`` of G
    (lo ≤ G < hi, best aperture of « differential », D31), the main one outside the bins."""
    g = np.asarray(g, float)
    out = np.full(g.shape, float(main))
    for lo, hi, k in bins:
        out[(g >= lo) & (g < hi)] = float(k)
    return out


def frame_zero_points(calibrated: np.ndarray, mag: np.ndarray, g: np.ndarray, bp_rp: np.ndarray,
                      clean: np.ndarray, colour: float) -> tuple[dict[str, float], list[str]]:
    """Per frame, median of ``mag_inst − G`` over the clean stars of colour ``colour`` ± ``COLOUR_HALF_WIDTH``
    (every clean star when fewer than ``MIN_ZP_STARS``, with a note). ``clean``: unflagged, SNR high enough."""
    calibrated = np.asarray(calibrated, dtype=object)
    d = np.asarray(mag, float) - np.asarray(g, float)
    finite = np.isfinite(d)
    ok = np.asarray(clean, bool) & finite
    near = ok & (np.abs(np.asarray(bp_rp, float) - colour) <= COLOUR_HALF_WIDTH)
    out: dict[str, float] = {}
    notes: list[str] = []
    for frame in sorted(set(calibrated[finite].tolist())):
        sel = calibrated == frame
        if np.count_nonzero(near & sel) >= MIN_ZP_STARS:
            out[frame] = float(np.median(d[near & sel]))
        elif np.any(ok & sel):
            out[frame] = float(np.median(d[ok & sel]))
            notes.append(f"{frame} : moins de {MIN_ZP_STARS} étoiles de couleur {colour:g} ± {COLOUR_HALF_WIDTH:g}, "
                         "flux calé sur toutes les étoiles")
        else:
            out[frame] = float(np.median(d[finite & sel]))
            notes.append(f"{frame} : aucune étoile non marquée, flux calé sur toutes les mesures")
    return out, notes


def injected_flux(g: np.ndarray, zero_point: float | np.ndarray, delta_mag: np.ndarray,
                  k_aperture: float | np.ndarray) -> np.ndarray:
    """Total flux (ADU) of artificial stars of magnitude ``g`` + ``delta_mag`` on a frame of zero point
    ``zero_point`` (``mag_inst − G`` in the aperture ``k_aperture``), such that this aperture holds the flux of a
    real star. The aperture is the one that measures the star (``aperture_of``): the profile of the real stars
    departs from a Gaussian (wings, trailing), and a flux matched in another aperture would shift the artificial
    stars from night to night."""
    m = np.asarray(g, float) + zero_point + np.asarray(delta_mag, float)
    return np.power(10.0, -0.4 * m) / gaussian_fraction(k_aperture)


# =========================================================================== pixels


def _profile(centre: float, first: int, n: int, sigma: float) -> np.ndarray:
    edges = np.arange(first, first + n + 1, dtype=float) - 0.5
    return 0.5 * np.diff(erf((edges - centre) / (math.sqrt(2.0) * sigma)))


def add_stars(image: np.ndarray, x: np.ndarray, y: np.ndarray, flux: np.ndarray, fwhm_px: float, gain: float,
              rng: np.random.Generator) -> np.ndarray:
    """``image`` (a copy, float32) with circular Gaussians of the given total ``flux`` (ADU) at (x, y) (0-based),
    integrated over each pixel, with photon noise (Poisson in electrons, ``gain`` e⁻/ADU)."""
    out = np.array(image, dtype=np.float32, copy=True)
    h, w = out.shape
    sigma = fwhm_px / (2.0 * math.sqrt(2.0 * math.log(2.0)))
    r = int(math.ceil(4.0 * fwhm_px)) + 2
    for xs, ys, f in zip(np.asarray(x, float), np.asarray(y, float), np.asarray(flux, float)):
        if not (np.isfinite(xs) and np.isfinite(ys) and np.isfinite(f)) or f <= 0:
            continue
        x0, x1 = max(0, int(round(xs)) - r), min(w, int(round(xs)) + r + 1)
        y0, y1 = max(0, int(round(ys)) - r), min(h, int(round(ys)) + r + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        model = f * np.outer(_profile(ys, y0, y1 - y0, sigma), _profile(xs, x0, x1 - x0, sigma))
        electrons = rng.poisson(np.maximum(model * gain, 0.0))
        out[y0:y1, x0:x1] += (electrons / gain).astype(np.float32)
    return out


@dataclass(frozen=True, eq=False)
class InjectionJob:
    """One frame to copy with artificial stars: source (calibrated) and target paths, stars at their WCS pixel
    positions (0-based) with their total flux (ADU), the frame FWHM, the detected gain and the seed of its noise."""

    source: str
    target: str
    x: np.ndarray
    y: np.ndarray
    flux: np.ndarray
    fwhm_px: float
    gain: float
    seed: int


# =========================================================================== results


def completeness(stars: Sequence[FakeStar], source_id: np.ndarray, band: np.ndarray, status: np.ndarray,
                 g_bins: Sequence[float], amplitudes: Sequence[float]) -> dict[str, Any]:
    """Detection rates per bin of G and amplitude, from the variability rows (one per star and filter with
    enough valid measures). The status of a star is decided over every filter at once (``domain.detection``):
    a star is measured when it has a row in at least one filter, detected when it is a ``candidate``."""
    by_id = {s.source_id: s for s in stars}
    source_id, band, status = (np.asarray(a, dtype=object) for a in (source_id, band, status))
    mine = np.array([s in by_id for s in source_id], dtype=bool)
    rows: dict[str, str] = {}
    for sid, st in zip(source_id[mine], status[mine]):
        rows[str(sid)] = DETECTED if st == DETECTED or rows.get(str(sid)) == DETECTED else str(st or "")
    edges = list(g_bins)
    cells = []
    for lo, hi in zip(edges, edges[1:]):
        for amp in amplitudes:
            group = [s for s in stars if lo <= s.g < hi and s.amplitude == amp]
            measured = [s for s in group if s.source_id in rows]
            found = [s for s in measured if rows[s.source_id] == DETECTED]
            other = [s for s in measured if rows[s.source_id] not in ("", DETECTED)]
            cells.append({"g_lo": lo, "g_hi": hi, "amplitude": amp, "n_injected": len(group),
                          "n_measured": len(measured), "n_detected": len(found), "n_other_status": len(other),
                          "rate": len(found) / len(measured) if measured else None})
    limits = []
    for lo, hi in zip(edges, edges[1:]):
        row = [c for c in cells if c["g_lo"] == lo and c["amplitude"] > 0]
        limits.append({"g_lo": lo, "g_hi": hi, **{f"amplitude_{round(100 * lv)}": _smallest(row, lv) for lv in LEVELS}})
    const = [c for c in cells if c["amplitude"] == 0]
    n0, f0 = sum(c["n_measured"] for c in const), sum(c["n_detected"] for c in const)
    per_filter = {str(b): len(set(source_id[mine & (band == b)].tolist())) for b in sorted(set(band[mine].tolist()))}
    return {"cells": cells, "limits": limits, "false_alarms": {"n_measured": n0, "n_detected": f0,
                                                               "rate": f0 / n0 if n0 else None},
            "measured_per_filter": per_filter, "levels": list(LEVELS), "n_stars": len(stars)}


def _smallest(cells: Sequence[Mapping[str, Any]], level: float) -> float | None:
    """Smallest amplitude whose rate, and the rate of every larger amplitude, reach ``level`` (None: never)."""
    cells = sorted((c for c in cells if c["rate"] is not None), key=lambda c: c["amplitude"])
    best = None
    for c in reversed(cells):
        if c["rate"] < level:
            break
        best = c["amplitude"]
    return best


def star_rows(stars: Sequence[FakeStar], source_id: np.ndarray, band: np.ndarray, status: np.ndarray,
              excess: np.ndarray, spread_excess: np.ndarray, n_points: np.ndarray) -> list[dict[str, Any]]:
    """One row per artificial star and filter measured (injection/stars.csv)."""
    by_id = {s.source_id: s for s in stars}
    out = []
    for sid, b, st, ex, sp, n in zip(source_id, band, status, excess, spread_excess, n_points):
        s = by_id.get(str(sid))
        if s is None:
            continue
        out.append({**s.to_dict(), "filter": str(b), "n_points": int(n), "status": str(st) or "",
                    "excess": _round(ex), "spread_excess": _round(sp)})
    return sorted(out, key=lambda r: (r["source_id"], r["filter"]))


def _round(v: Any) -> float | None:
    v = float(v)
    return round(v, 3) if math.isfinite(v) else None


__all__ = ["COVERAGE", "DETECTED", "FakeStar", "FrameArea", "ID_PREFIX", "INJECTION_VERSION", "InjectionJob",
           "LEVELS", "add_stars", "aperture_of", "completeness", "draw_stars", "frame_zero_points", "gaussian_fraction",
           "injected_flux", "is_injected", "place_stars_on_sky", "star_rows"]
