"""Forced aperture photometry (SPEC §4.7), pure: one calibrated frame, the catalogue stars at their WCS position.

Nothing is resampled and no pixel is modified:

- **apertures**: circles of ``k`` × the FWHM of the frame (``k_aperture``, then ``extra_apertures``);
  each pixel counts for the exact area of its overlap with the circle (``circle_box_area``), so
  the flux does not jump when a star moves by a fraction of a pixel from one frame to the next;
- **sky**: pixels whose centre lies in the annulus ``annulus_in``–``annulus_out`` × FWHM, bad pixels
  left out, median after iterative 3 σ clipping (the Hα background of NGC 1499 is structured: the
  annulus stays local);
- **error**: CCD equation in electrons with the *detected* effective gain. Per-pixel sky term: the
  larger of the model (sky × gain + read noise²) and the scatter measured in the annulus; both kept;
- **recentring**: only for stars with SNR ≥ ``recenter_min_snr`` (a faint star's centroid follows the
  noise and inflates its flux), shift ≤ ``recenter_max_px``, else the WCS position is kept;
- **flags** (the measure is kept, never repaired): ``saturated`` (raw peak in the aperture),
  ``edge`` (an aperture leaves the frame, or too few sky pixels), ``bad_pixel`` (bad-pixel-map bits
  of ``masks.bad_pixel_flags`` in the aperture), ``amp_glow`` (aperture in the amp-glow mask),
  ``low_snr``; ``contaminated`` comes from the catalogue neighbours with the FWHM of the frame, ``trail``
  from the satellite and aircraft trails of the quality step (``domain.trails.trail_zones``).

The adapter reads the files and runs ``measure_frame`` in parallel; the use case places the stars.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from .astrometry import WcsSolution
from .catalog import Footprint, Radii, contamination_zone, is_contaminating
from .masks import BIT_NAMES
from .settings import PhotometrySettings

PHOTOMETRY_VERSION = 3   # 2: jd_utc and bjd_tdb columns (issue #21); 3: trail, trail_zone (issue #29)
MAG_ERR = 2.5 / math.log(10.0)        # σ_mag = 1.0857 σ_F / F
FLAGS = ("saturated", "edge", "bad_pixel", "amp_glow", "contaminated", "low_snr", "trail")
"""Flags of a measure (boolean columns); ``flagged`` is their union."""


def aperture_tag(k: float) -> str:
    """Column suffix of an extra aperture: 1.0 → ``k1``, 2.5 → ``k2p5``."""
    return "k" + f"{k:g}".replace(".", "p").replace("-", "m")


def bad_pixel_bits(names: Iterable[str]) -> int:
    """Bits of the bad pixel map (``domain.masks``) named in ``masks.bad_pixel_flags``."""
    by_name = {name: bit for bit, name in BIT_NAMES.items()}
    bits = 0
    for n in names:
        if n not in by_name:
            raise ValueError(f"catégorie de pixel défectueux inconnue : {n} (catégories : {', '.join(by_name)})")
        bits |= by_name[n]
    return bits


@dataclass(frozen=True)
class ApertureSettings:
    """What a measure depends on (the cache of the step is keyed on it). Radii in units of the FWHM."""

    k_aperture: float = 1.5
    extra_apertures: tuple[float, ...] = (1.0, 2.0)
    annulus_in: float = 4.0
    annulus_out: float = 7.0
    saturation_adu: float | None = None     # raw peak at or above → saturated (None: not tested)
    read_noise_e: float = 1.5
    recenter_max_px: float = 1.0            # 0: no recentring
    recenter_min_snr: float = 20.0
    low_snr: float = 5.0
    bad_pixel_bits: int = 0
    sky_clip_sigma: float = 3.0
    sky_iterations: int = 5
    min_sky_pixels: int = 20
    batch: int = 1000                       # stars measured at once (memory bound)

    @classmethod
    def of(cls, p: PhotometrySettings, bad_pixel_flags: Iterable[str],
           raw_saturation_adu: float | None) -> "ApertureSettings":
        return cls(k_aperture=p.k_aperture, extra_apertures=tuple(p.extra_apertures), annulus_in=p.annulus_in,
                   annulus_out=p.annulus_out,
                   saturation_adu=p.saturation_frac * raw_saturation_adu if raw_saturation_adu else None,
                   read_noise_e=p.read_noise_e, recenter_max_px=p.recenter_max_px, recenter_min_snr=p.min_snr,
                   low_snr=p.low_snr, bad_pixel_bits=bad_pixel_bits(bad_pixel_flags))

    @property
    def extras(self) -> tuple[float, ...]:
        """Extra apertures, without the main one and without repeats."""
        return tuple(dict.fromkeys(k for k in self.extra_apertures if k != self.k_aperture))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# =========================================================================== exact aperture weights


def _chord_integral(t: np.ndarray, r: float) -> np.ndarray:
    """∫₀ᵗ √(r² − u²) du, ``t`` clipped to [−r, r]."""
    t = np.clip(t, -r, r)
    return 0.5 * (t * np.sqrt(np.maximum(r * r - t * t, 0.0)) + r * r * np.arcsin(t / r))


def _disc_below(x: np.ndarray, y: np.ndarray, r: float) -> np.ndarray:
    """Area of the disc (centre 0, radius ``r``) where X ≤ x and Y ≤ y.

    Integral over X of the height of the disc below ``y``: 2 s(X) where the whole chord is below,
    y + s(X) where ``y`` cuts it (|X| ≤ w = √(r² − y²)), 0 where the chord is above ``y``.
    """
    x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
    w = np.sqrt(np.maximum(r * r - y * y, 0.0))
    up = y >= 0
    s = lambda t: _chord_integral(t, r)  # noqa: E731
    a = np.clip(x, -r, -w)
    c = np.clip(x, w, r)
    b = np.clip(x, -w, w)
    outer = np.where(up, 2 * (s(a) - s(-r)) + 2 * (s(c) - s(w)), 0.0)
    return outer + y * (b + w) + s(b) - s(-w)


def circle_box_area(x0, x1, y0, y1, r: float) -> np.ndarray:
    """Exact area of the intersection of the disc (centre 0, radius ``r``) with the box [x0, x1] × [y0, y1]."""
    if r <= 0:
        return np.zeros(np.broadcast(np.asarray(x0), np.asarray(y0)).shape)
    area = _disc_below(x1, y1, r) - _disc_below(x0, y1, r) - _disc_below(x1, y0, r) + _disc_below(x0, y0, r)
    return np.where(area > 1e-10, area, 0.0)


def pixel_weights(dx_edges: np.ndarray, dy_edges: np.ndarray, r: float) -> np.ndarray:
    """Overlap of each pixel with the disc. ``dx_edges`` (…, n+1): pixel edges along x relative to
    the centre; same for y. Returns (…, ny, nx); 1 inside, 0 outside, the exact fraction on the rim."""
    g = _disc_below(dx_edges[..., None, :], dy_edges[..., :, None], r)
    area = g[..., 1:, 1:] - g[..., :-1, 1:] - g[..., 1:, :-1] + g[..., :-1, :-1]
    return np.where(area > 1e-10, np.minimum(area, 1.0), 0.0)


# =========================================================================== one frame


@dataclass(frozen=True, eq=False)
class FrameJob:
    """One calibrated frame to measure: its files and the stars at their WCS pixel positions (0-based)."""

    calibrated: str
    x: np.ndarray
    y: np.ndarray
    fwhm_px: float
    gain: float                          # e⁻/ADU16, detected (EGAIN / ADU scale), never hard-coded
    raw: str | None = None               # raw light (read-only): saturation on the raw peak
    bpm: str | None = None
    ampglow: str | None = None


@dataclass(frozen=True, eq=False)
class FramePhotometry:
    """Measures of one frame: one value per star of the job, in its order (``columns``)."""

    columns: dict[str, np.ndarray] = field(default_factory=dict)
    error: str | None = None
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.error is None

    @classmethod
    def failed(cls, error: str) -> "FramePhotometry":
        return cls(error=error)


def measure_columns(s: ApertureSettings) -> tuple[str, ...]:
    """Columns of ``measure_frame``, in order."""
    extra = [c for k in s.extras for c in (f"flux_{aperture_tag(k)}", f"flux_err_{aperture_tag(k)}")]
    return ("x", "y", "dx", "dy", "recentered", "aperture_px", "area_px", "flux", "flux_err", "snr", "mag",
            "mag_err", *extra, "sky_adu", "sky_sigma_adu", "sky_noise_model_adu", "n_sky", "peak_raw_adu",
            "saturated", "edge", "bad_pixel", "amp_glow", "low_snr")


class _Frame:
    """The arrays of one frame, padded so that every cutout stays inside."""

    def __init__(self, img: np.ndarray, raw: np.ndarray | None, bpm: np.ndarray | None,
                 ampglow: np.ndarray | None, pad: int):
        self.h, self.w = img.shape
        self.pad = pad
        self.img = np.pad(np.asarray(img, np.float32), pad, constant_values=np.nan)
        self.raw = None if raw is None else np.pad(np.asarray(raw, np.float32), pad, constant_values=np.nan)
        self.bpm = None if bpm is None else np.pad(np.asarray(bpm).astype(np.int64), pad)
        self.amp = None if ampglow is None else np.pad(np.asarray(ampglow).astype(bool), pad)

    def cut(self, a: np.ndarray, ix: np.ndarray, iy: np.ndarray, half: int) -> np.ndarray:
        d = np.arange(-half, half + 1)
        return a[(iy[:, None] + d + self.pad)[:, :, None], (ix[:, None] + d + self.pad)[:, None, :]]

    def inside(self, ix: np.ndarray, iy: np.ndarray, half: int) -> np.ndarray:
        d = np.arange(-half, half + 1)
        gx, gy = ix[:, None] + d, iy[:, None] + d
        return ((gy >= 0) & (gy < self.h))[:, :, None] & ((gx >= 0) & (gx < self.w))[:, None, :]


def _clipped_sky(vals: np.ndarray, s: ApertureSettings) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per row (NaN = not a sky pixel): sigma-clipped median, standard deviation, pixel count."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # rows without any sky pixel
        for _ in range(s.sky_iterations):
            med = np.nanmedian(vals, axis=1)
            sd = np.nanstd(vals, axis=1)
            out = np.abs(vals - med[:, None]) > s.sky_clip_sigma * sd[:, None]
            if not out.any():
                break
            vals = np.where(out, np.nan, vals)
        n = np.sum(np.isfinite(vals), axis=1)
        med = np.nanmedian(vals, axis=1)
        sd = np.nanstd(vals, axis=1)
    few = n < s.min_sky_pixels
    return np.where(few, np.nan, med), np.where(few, np.nan, sd), n


def _measure_at(fr: _Frame, x: np.ndarray, y: np.ndarray, fwhm: float, gain: float,
                s: ApertureSettings) -> dict[str, np.ndarray]:
    """Every column of ``measure_columns`` (except dx, dy, recentered) for stars at (x, y)."""
    n = x.size
    ix, iy = np.rint(x).astype(int), np.rint(y).astype(int)
    r_in, r_out = s.annulus_in * fwhm, s.annulus_out * fwhm
    half = int(math.ceil(r_out)) + 1
    d = np.arange(-half, half + 1)
    px = (ix[:, None] + d - x[:, None])[:, None, :]
    py = (iy[:, None] + d - y[:, None])[:, :, None]
    r2 = px * px + py * py
    cut = fr.cut(fr.img, ix, iy, half).astype(np.float64)
    inside = fr.inside(ix, iy, half)
    finite = np.isfinite(cut)
    bad = (fr.cut(fr.bpm, ix, iy, half) & s.bad_pixel_bits) != 0 if fr.bpm is not None and s.bad_pixel_bits \
        else np.zeros(cut.shape, bool)
    ring = (r2 >= r_in * r_in) & (r2 <= r_out * r_out) & finite & ~bad
    sky, sky_sd, n_sky = _clipped_sky(np.where(ring, cut, np.nan).reshape(n, -1), s)
    model_var_e = np.maximum(sky, 0.0) * gain + s.read_noise_e ** 2       # e⁻² per pixel
    pix_var_e = np.fmax(model_var_e, (sky_sd * gain) ** 2)
    out: dict[str, np.ndarray] = {"x": x, "y": y, "sky_adu": sky, "sky_sigma_adu": sky_sd,
                                  "sky_noise_model_adu": np.sqrt(model_var_e) / gain, "n_sky": n_sky}
    edge = n_sky < s.min_sky_pixels
    for k in (s.k_aperture, *s.extras):
        r = k * fwhm
        h = int(math.ceil(r)) + 1
        sub = slice(half - h, half + h + 1)
        e = np.arange(-h, h + 2) - 0.5
        wts = pixel_weights(ix[:, None] + e - x[:, None], iy[:, None] + e - y[:, None], r)
        on = wts > 0
        c, ok = cut[:, sub, sub], (finite & inside)[:, sub, sub]
        cut_off = np.any(on & ~ok, axis=(1, 2))
        area = wts.sum(axis=(1, 2))
        flux = np.sum(np.where(on, c, 0.0) * wts, axis=(1, 2)) - area * sky
        var_e = np.maximum(flux, 0.0) * gain + area * (1 + area / np.maximum(n_sky, 1)) * pix_var_e
        err = np.sqrt(var_e) / gain
        flux = np.where(cut_off, np.nan, flux)
        err = np.where(np.isfinite(flux), err, np.nan)
        edge = edge | np.any(on & ~inside[:, sub, sub], axis=(1, 2))
        if k == s.k_aperture:
            with np.errstate(divide="ignore", invalid="ignore"):
                snr = flux / err
                mag = np.where(flux > 0, -2.5 * np.log10(np.where(flux > 0, flux, 1.0)), np.nan)
                mag_err = np.where(flux > 0, MAG_ERR / snr, np.nan)
            out.update(aperture_px=np.full(n, r), area_px=area, flux=flux, flux_err=err, snr=snr, mag=mag,
                       mag_err=mag_err)
            out["bad_pixel"] = np.any(on & bad[:, sub, sub], axis=(1, 2))
            out["amp_glow"] = (np.any(on & fr.cut(fr.amp, ix, iy, half)[:, sub, sub], axis=(1, 2))
                               if fr.amp is not None else np.zeros(n, bool))
            peak_src = fr.raw if fr.raw is not None else fr.img
            peak_cut = fr.cut(peak_src, ix, iy, half)[:, sub, sub]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                peak = np.nanmax(np.where(on, peak_cut, np.nan), axis=(1, 2))
            out["peak_raw_adu"] = peak
            out["saturated"] = (peak >= s.saturation_adu) if s.saturation_adu else np.zeros(n, bool)
        else:
            out[f"flux_{aperture_tag(k)}"] = flux
            out[f"flux_err_{aperture_tag(k)}"] = err
    out["edge"] = edge
    out["low_snr"] = ~(out["snr"] >= s.low_snr)
    return out


def _centroids(fr: _Frame, x: np.ndarray, y: np.ndarray, sky: np.ndarray, radius: float,
               iterations: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """Intensity-weighted centroid (sky-subtracted, positive pixels) within ``radius``, iterated."""
    cx, cy = x.copy(), y.copy()
    h = int(math.ceil(radius)) + 1
    d = np.arange(-h, h + 1)
    for _ in range(iterations):
        ix, iy = np.rint(cx).astype(int), np.rint(cy).astype(int)
        cut = fr.cut(fr.img, ix, iy, h).astype(np.float64)
        px = (ix[:, None] + d)[:, None, :] * np.ones((1, d.size, 1))
        py = (iy[:, None] + d)[:, :, None] * np.ones((1, 1, d.size))
        inside = (px - cx[:, None, None]) ** 2 + (py - cy[:, None, None]) ** 2 <= radius * radius
        wt = np.where(inside & np.isfinite(cut), np.clip(cut - sky[:, None, None], 0, None), 0.0)
        tot = wt.sum(axis=(1, 2))
        good = tot > 0
        safe = np.where(good, tot, 1.0)
        cx = np.where(good, (wt * px).sum(axis=(1, 2)) / safe, cx)
        cy = np.where(good, (wt * py).sum(axis=(1, 2)) / safe, cy)
    return cx, cy


def measure_frame(img: np.ndarray, x: np.ndarray, y: np.ndarray, fwhm_px: float, gain: float,
                  s: ApertureSettings, *, raw: np.ndarray | None = None, bpm: np.ndarray | None = None,
                  ampglow: np.ndarray | None = None) -> FramePhotometry:
    """Forced photometry of the stars at (x, y) (0-based pixels) on one calibrated frame (ADU16).

    ``raw``: the raw light, for the saturation test (else the calibrated peak is used, with a note).
    """
    if img.ndim != 2:
        return FramePhotometry.failed(f"image à {img.ndim} dimension(s), 2 attendues")
    if not (fwhm_px and math.isfinite(fwhm_px) and fwhm_px > 0):
        return FramePhotometry.failed("FWHM de l'image inconnue")
    if not (gain and math.isfinite(gain) and gain > 0):
        return FramePhotometry.failed("gain effectif inconnu")
    for name, a in (("brute", raw), ("masque de pixels défectueux", bpm), ("masque d'amp glow", ampglow)):
        if a is not None and a.shape != img.shape:
            return FramePhotometry.failed(f"image {name} de taille {a.shape}, {img.shape} attendue")
    x, y = np.asarray(x, float).ravel(), np.asarray(y, float).ravel()
    notes = () if raw is not None or not s.saturation_adu else (
        "image brute non lue : saturation estimée sur l'image calibrée",)
    pad = int(math.ceil(max(s.annulus_out, s.k_aperture, *s.extras) * fwhm_px + s.recenter_max_px)) + 3
    fr = _Frame(img, raw, bpm, ampglow, pad)
    cols = measure_columns(s)
    parts: list[dict[str, np.ndarray]] = []
    for start in range(0, x.size, max(1, s.batch)):
        bx, by = x[start:start + s.batch], y[start:start + s.batch]
        m = _measure_at(fr, bx, by, fwhm_px, gain, s)
        dx, dy, moved = np.zeros(bx.size), np.zeros(bx.size), np.zeros(bx.size, bool)
        if s.recenter_max_px > 0:
            todo = np.nonzero(m["snr"] >= s.recenter_min_snr)[0]
            if todo.size:
                cx, cy = _centroids(fr, bx[todo], by[todo], m["sky_adu"][todo],
                                    max(s.k_aperture * fwhm_px, 1.5))
                shift = np.hypot(cx - bx[todo], cy - by[todo])
                keep = shift <= s.recenter_max_px
                sel = todo[keep]
                if sel.size:
                    m2 = _measure_at(fr, cx[keep], cy[keep], fwhm_px, gain, s)
                    for c in m2:
                        m[c] = np.array(m[c], copy=True)
                        m[c][sel] = m2[c]
                    dx[sel], dy[sel], moved[sel] = cx[keep] - bx[sel], cy[keep] - by[sel], True
        m.update(dx=dx, dy=dy, recentered=moved)
        parts.append(m)
    if not parts:
        return FramePhotometry({c: np.empty(0) for c in cols}, notes=notes)
    return FramePhotometry({c: np.concatenate([p[c] for p in parts]) for c in cols}, notes=notes)


# =========================================================================== stars of a frame


def place_stars(wcs: WcsSolution, ra: np.ndarray, dec: np.ndarray, width: int,
                height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(catalogue indices, x, y) of the stars whose centre falls on the frame (0-based pixels)."""
    ra, dec = np.asarray(ra, float), np.asarray(dec, float)
    idx = np.nonzero(Footprint(wcs, width, height).contains(ra, dec))[0]
    if idx.size == 0:
        return idx, np.empty(0), np.empty(0)
    x, y = wcs.world_to_pixel(ra[idx], dec[idx])
    return idx, np.asarray(x, float), np.asarray(y, float)


@dataclass(frozen=True, eq=False)
class Neighbours:
    """Rows of catalog/neighbors.csv as arrays (target id, separation ″)."""

    ids: np.ndarray
    sep_arcsec: np.ndarray

    @classmethod
    def of(cls, rows: Iterable[Mapping[str, Any]]) -> "Neighbours":
        rows = list(rows)
        return cls(np.array([str(r["source_id"]) for r in rows], dtype=object),
                   np.array([float(r["sep_arcsec"]) for r in rows], dtype=float))


def contamination_in_frame(nb: Neighbours, fwhm_arcsec: float, p: PhotometrySettings) -> dict[str, str]:
    """Star id → zone (``aperture`` wins over ``annulus``) of its contaminating neighbours, for a frame
    of FWHM ``fwhm_arcsec`` (same rule as ``domain.catalog``, radii of this frame)."""
    if nb.ids.size == 0:
        return {}
    radii = Radii.of(fwhm_arcsec, p)
    hit = is_contaminating(nb.sep_arcsec, radii)
    zones = contamination_zone(nb.sep_arcsec, radii)
    out: dict[str, str] = {}
    for sid, z in zip(nb.ids[hit], zones[hit]):
        if out.get(sid) != "aperture":
            out[sid] = str(z)
    return out


def flag_counts(columns: Mapping[str, Sequence[Any]]) -> dict[str, int]:
    """Number of measures carrying each flag, and ``flagged`` (any of them)."""
    out = {f: int(np.count_nonzero(np.asarray(columns[f], bool))) for f in FLAGS if f in columns}
    if "flagged" in columns:
        out["flagged"] = int(np.count_nonzero(np.asarray(columns["flagged"], bool)))
    return out


__all__ = ["FLAGS", "PHOTOMETRY_VERSION", "ApertureSettings", "FrameJob", "FramePhotometry", "Neighbours",
           "aperture_tag", "bad_pixel_bits", "circle_box_area", "contamination_in_frame", "flag_counts",
           "measure_columns", "measure_frame", "pixel_weights", "place_stars"]
