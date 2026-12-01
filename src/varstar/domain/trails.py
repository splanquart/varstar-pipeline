"""Satellite and aircraft trails (issue #29), pure part: find them on a calibrated frame, then tell which
measures they touch.

A trail is a straight streak, a few pixels wide, crossing all or part of one frame. It escapes the
frame-wide medians of the quality step (FWHM, ellipticity, background), yet it adds flux to the
stars it crosses. Method, for one frame:

- **reference**: median of the neighbouring frames of the same group and segment, each shifted by a
  whole number of pixels (``integer_shift``, from the WCS) and brought to the level of the frame. The
  shift only serves to build the mask: the frame itself is never resampled nor modified;
- **residual** = frame − reference, less its smooth background (sky gradients change over the night),
  smoothed (Gaussian, ``smooth_px``): the nebula and the stars cancel out, a trail stays. Pixels above ``sigma`` × the robust noise are candidates (star residuals too, as
  compact blobs);
- **Hough transform** of the candidates. Each peak is refined (straight line through the pixels of its
  band) and checked along the line: the core band must hold more candidates than two side bands, over a
  run of at least ``min_length_px``, with a median excess on its axis of ``min_contrast`` × the noise,
  more for a short one (``required_contrast``; a line of star residuals or noise has less). An accepted trail removes its pixels and the search goes on.

A trail is kept as a segment (ends, half-width). The photometry flags a measure ``trail`` when the
aperture or the annulus comes within the half-width plus a margin (``trail_zones``).
"""

from __future__ import annotations

import math
import warnings
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

import numpy as np
from scipy import ndimage

from .astrometry import WcsSolution
from .settings import QualitySettings
from .stars import background_map

TRAILS_VERSION = 1


@dataclass(frozen=True)
class TrailSettings:
    """What the search depends on (the cache of the trails is keyed on it). Lengths in pixels."""

    sigma: float = 3.0                # candidate pixels: smoothed residual > sigma × noise
    min_length_px: float = 100.0      # shortest trail
    neighbours: int = 4               # neighbouring frames in the reference (median)
    smooth_px: float = 1.0            # Gaussian smoothing of the residual
    edge_px: int = 16                 # margin left out along the edges of the overlap
    max_misalign_px: float = 3.0      # neighbour left out if a whole-pixel shift leaves a corner further off
    max_trails: int = 10
    max_peaks: int = 40               # Hough peaks examined (accepted or not)
    n_theta: int = 360                # Hough angles (0.5°)
    rho_px: float = 2.0               # Hough distance bins
    bin_px: float = 10.0              # bins along the line for the check
    bin_cap: float = 3.0              # excess of a bin counted at most (a star residual is one bin)
    bin_cost: float = 0.8             # excess needed per bin, on average
    min_positive: float = 0.4         # fraction of the bins of a trail with an excess
    min_contrast: float = 1.2         # median excess on the axis (pixel noise units), trails ≥ 3 × min_length_px
    background_block: int = 64        # smooth background of the residual (sky gradients changing over the night)
    max_candidate_frac: float = 0.05  # more candidates than that (and than ``min_candidate_cap``): residual
    min_candidate_cap: int = 20000    # too noisy (neighbours too different), no search; a small frame is searched

    @classmethod
    def of(cls, q: QualitySettings) -> "TrailSettings":
        return cls(sigma=q.trail_sigma, min_length_px=q.trail_min_length_px, neighbours=q.trail_neighbours)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Trail:
    """One trail: segment (x0, y0)–(x1, y1) in 0-based pixels of the frame, half-width in pixels."""

    x0: float
    y0: float
    x1: float
    y1: float
    half_width_px: float
    contrast: float = 0.0             # median excess on the axis / pixel noise of the smoothed residual

    @property
    def length_px(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)

    @property
    def angle_deg(self) -> float:
        """Direction (0–180°, from +x towards +y)."""
        a = math.degrees(math.atan2(self.y1 - self.y0, self.x1 - self.x0)) % 180.0
        return 0.0 if a >= 180.0 else a

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "length_px": round(self.length_px, 1), "angle_deg": round(self.angle_deg, 2)}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Trail":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


@dataclass(frozen=True)
class TrailSearch:
    """Result of the search on one frame. ``checked``: the frame was searched (with ≥ 1 neighbour)."""

    trails: tuple[Trail, ...] = ()
    n_neighbours: int = 0
    noise_adu: float | None = None    # robust noise of the smoothed residual
    error: str | None = None          # French: the frame could not be searched
    notes: tuple[str, ...] = ()

    @property
    def checked(self) -> bool:
        return self.error is None and self.n_neighbours > 0

    def to_dict(self) -> dict[str, Any]:
        return {"trails": [t.to_dict() for t in self.trails], "n_neighbours": self.n_neighbours,
                "noise_adu": self.noise_adu, "error": self.error, "notes": list(self.notes)}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "TrailSearch":
        return cls(tuple(Trail.from_dict(t) for t in d.get("trails") or ()), int(d.get("n_neighbours") or 0),
                   d.get("noise_adu"), d.get("error"), tuple(d.get("notes") or ()))

    @classmethod
    def failed(cls, error: str) -> "TrailSearch":
        return cls(error=error)


@dataclass(frozen=True, eq=False)
class TrailJob:
    """One frame to search: its calibrated file and WCS, and its neighbours (calibrated file, WCS)."""

    calibrated: str
    wcs: WcsSolution
    neighbours: tuple[tuple[str, WcsSolution], ...] = ()


# =========================================================================== neighbours


def pick_neighbours(frames: Sequence[tuple[str, float, Any]], key: str, n: int) -> list[str]:
    """The ``n`` frames closest in time to ``key`` within its segment. ``frames``: (key, time in s, segment)."""
    by_key = {k: (t, seg) for k, t, seg in frames}
    t0, seg0 = by_key[key]
    others = [(abs(t - t0), i, k) for i, (k, t, seg) in enumerate(frames) if k != key and seg == seg0]
    return [k for _, _, k in sorted(others)[:max(0, n)]]


def integer_shift(frame: WcsSolution, neighbour: WcsSolution, width: int, height: int) -> tuple[int, int, float]:
    """(dx, dy, misalignment px): whole-pixel shift taking the frame onto the neighbour at the centre of
    the frame, and the largest distance left at the corners (rotation, scale)."""
    xs = np.array([(width - 1) / 2, 0.0, width - 1.0, 0.0, width - 1.0])
    ys = np.array([(height - 1) / 2, 0.0, 0.0, height - 1.0, height - 1.0])
    ra, dec = frame.pixel_to_world(xs, ys)
    xn, yn = neighbour.world_to_pixel(ra, dec)
    xn, yn = np.asarray(xn, float), np.asarray(yn, float)
    dx, dy = int(round(float(xn[0] - xs[0]))), int(round(float(yn[0] - ys[0])))
    misalign = float(np.max(np.hypot(xn - xs - dx, yn - ys - dy)))
    return dx, dy, misalign


def shift_image(img: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """``out[y, x] = img[y + dy, x + dx]`` (NaN outside): a neighbour on the pixel grid of the frame."""
    a = np.asarray(img, dtype=np.float32)
    out = np.full(a.shape, np.nan, dtype=np.float32)
    h, w = a.shape
    y0, y1 = max(0, -dy), min(h, h - dy)
    x0, x1 = max(0, -dx), min(w, w - dx)
    if y0 < y1 and x0 < x1:
        out[y0:y1, x0:x1] = a[y0 + dy:y1 + dy, x0 + dx:x1 + dx]
    return out


# =========================================================================== search


def _robust_sigma(x: np.ndarray) -> float:
    x = x[np.isfinite(x)]
    if x.size == 0:
        return 0.0
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


def reference(img: np.ndarray, shifted: Sequence[np.ndarray]) -> np.ndarray:
    """Median of the shifted neighbours, each brought to the level of the frame (median difference)."""
    data = np.asarray(img, dtype=np.float32)
    levelled = []
    for nb in shifted:
        diff = data[::4, ::4] - nb[::4, ::4]
        diff = diff[np.isfinite(diff)]
        levelled.append(nb + np.float32(np.median(diff)) if diff.size else nb)
    if len(levelled) == 1:
        return levelled[0]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # pixels outside every neighbour
        return np.nanmedian(np.stack(levelled), axis=0).astype(np.float32)


class _Hough:
    """Accumulator of the candidate pixels over (θ, ρ); ρ = x cos θ + y sin θ."""

    def __init__(self, shape: tuple[int, int], s: TrailSettings):
        h, w = shape
        self.theta = np.arange(s.n_theta) * math.pi / s.n_theta
        self.cos, self.sin = np.cos(self.theta), np.sin(self.theta)
        self.rmax = math.hypot(h, w)
        self.drho = s.rho_px
        self.n_rho = int(math.ceil(2 * self.rmax / self.drho)) + 2

    def votes(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        acc = np.zeros((self.theta.size, self.n_rho), np.int32)
        for i in range(self.theta.size):
            r = np.rint((xs * self.cos[i] + ys * self.sin[i] + self.rmax) / self.drho).astype(np.int64)
            acc[i] = np.bincount(r, minlength=self.n_rho)[:self.n_rho]
        return acc

    def line(self, i: int, j: int) -> tuple[np.ndarray, np.ndarray]:
        """(point on the line, unit direction) of the bin (θ_i, ρ_j)."""
        rho = j * self.drho - self.rmax
        n = np.array([self.cos[i], self.sin[i]])
        return n * rho, np.array([-n[1], n[0]])


def _fit_line(xs: np.ndarray, ys: np.ndarray, p0: np.ndarray, u: np.ndarray,
              half: float) -> tuple[np.ndarray, np.ndarray]:
    """Straight line (total least squares) through the candidates within ``half`` px of (p0, u)."""
    for _ in range(3):
        d = (xs - p0[0]) * -u[1] + (ys - p0[1]) * u[0]
        sel = np.abs(d) <= half
        if np.count_nonzero(sel) < 10:
            break
        pts = np.column_stack([xs[sel], ys[sel]])
        c = pts.mean(axis=0)
        _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
        p0, u = c, vt[0] / np.linalg.norm(vt[0])
        half = max(3.0, half - 1.0)
    return p0, u


def _best_run(excess: np.ndarray, cost: float) -> tuple[int, int]:
    """(first, last) bins of the run of largest total ``excess − cost`` (maximum subarray)."""
    best, best_a, best_b = 0.0, 0, -1
    run, a = 0.0, 0
    for i, e in enumerate(excess - cost):
        if run <= 0:
            run, a = 0.0, i
        run += float(e)
        if run > best:
            best, best_a, best_b = run, a, i
    return best_a, best_b


def _inside_range(p0: np.ndarray, u: np.ndarray, w: int, h: int) -> tuple[float, float]:
    """Range of t for which p0 + t·u lies on the frame (empty: lo > hi)."""
    lo, hi = -math.inf, math.inf
    for c, uc, size in ((p0[0], u[0], w), (p0[1], u[1], h)):
        if abs(uc) > 1e-9:
            a, b = (0 - c) / uc, (size - 1 - c) / uc
            lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
        elif not 0 <= c <= size - 1:
            return 0.0, -1.0
    return float(lo), float(hi)


def _check_line(cand_x: np.ndarray, cand_y: np.ndarray, valid: np.ndarray, p0: np.ndarray, u: np.ndarray,
                s: TrailSettings) -> tuple[float, float] | None:
    """Range (t0, t1) along the line where the trail is real, or ``None``.

    Per bin of ``bin_px`` along the line: candidates in the core band |d| ≤ 2 px minus those in two side
    bands 8 < |d| ≤ 10 px (same area), capped at ``bin_cap`` (a star residual weighs no more than a
    bin of trail). The trail is the run of largest total excess, less ``bin_cost`` per bin (bins off the
    valid area cost as much); it must reach ``min_length_px`` with an excess in ``min_positive`` of its
    bins (a chain of star residuals has holes between them). A faint trail (contrast ≈ 1.3) lights
    about one bin in two.
    """
    nrm = np.array([-u[1], u[0]])
    d = (cand_x - p0[0]) * nrm[0] + (cand_y - p0[1]) * nrm[1]
    t = (cand_x - p0[0]) * u[0] + (cand_y - p0[1]) * u[1]
    near = np.abs(d) <= 10.0
    d, t = d[near], t[near]
    h, w = valid.shape
    lo, hi = _inside_range(p0, u, w, h)
    if t.size == 0 or not hi - lo >= s.min_length_px:
        return None
    nb = int(math.ceil((hi - lo) / s.bin_px))
    b = np.clip(((t - lo) / s.bin_px).astype(int), 0, nb - 1)
    core = np.bincount(b[np.abs(d) <= 2.0], minlength=nb)
    side = np.bincount(b[np.abs(d) > 8.0], minlength=nb)
    centres = lo + (np.arange(nb) + 0.5) * s.bin_px
    cx = np.clip(np.rint(p0[0] + centres * u[0]).astype(int), 0, w - 1)
    cy = np.clip(np.rint(p0[1] + centres * u[1]).astype(int), 0, h - 1)
    excess = np.where(valid[cy, cx], np.minimum(core - side, s.bin_cap), 0).astype(float)
    a, z = _best_run(excess, s.bin_cost)
    if z < a or (z - a + 1) * s.bin_px < s.min_length_px:
        return None
    if np.mean(excess[a:z + 1] > 0) < s.min_positive:
        return None
    return lo + a * s.bin_px, lo + (z + 1) * s.bin_px


def _half_width(sm: np.ndarray, valid: np.ndarray, p0: np.ndarray, u: np.ndarray, t0: float, t1: float,
                noise: float, max_half: int = 30) -> tuple[float, float]:
    """(half-width px, contrast): median profile across the trail; the half-width ends where the median
    excess drops below the pixel noise, on the widest side."""
    nrm = np.array([-u[1], u[0]])
    h, w = sm.shape
    tt = np.arange(t0, t1, 1.0)
    prof = []
    for dd in range(-max_half, max_half + 1):
        x = np.rint(p0[0] + tt * u[0] + dd * nrm[0]).astype(int)
        y = np.rint(p0[1] + tt * u[1] + dd * nrm[1]).astype(int)
        ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        ok[ok] &= valid[y[ok], x[ok]]
        prof.append(float(np.median(sm[y[ok], x[ok]])) if ok.any() else 0.0)
    p = np.array(prof)
    c = max_half
    contrast = p[c] / noise if noise > 0 else 0.0
    sides = []
    for step in (1, -1):
        k = 0
        while 0 <= c + step * (k + 1) <= 2 * max_half and p[c + step * (k + 1)] > noise:
            k += 1
        sides.append(k)
    return max(1.5, float(max(sides)) + 0.5), float(contrast)


def required_contrast(length_px: float, s: TrailSettings) -> float:
    """Contrast a trail of this length needs: ``min_contrast`` from 3 × ``min_length_px`` on, more for a
    shorter one (× √(3 × min_length / length)). Among the many Hough peaks, a short stretch of noise often
    reaches a contrast of 1.3; a faint real trail is long (≈ 1.2–1.7 over 800–3000 px in 2021)."""
    return s.min_contrast * math.sqrt(max(1.0, 3.0 * s.min_length_px / max(length_px, 1e-9)))


def detect_trails(img: np.ndarray, shifted: Sequence[np.ndarray], s: TrailSettings) -> TrailSearch:
    """Trails on one calibrated frame, given its neighbours already on its pixel grid (``shift_image``)."""
    data = np.asarray(img, dtype=np.float32)
    if data.ndim != 2:
        return TrailSearch.failed(f"image à {data.ndim} dimension(s), 2 attendues")
    shifted = [np.asarray(a, np.float32) for a in shifted if a is not None]
    for a in shifted:
        if a.shape != data.shape:
            return TrailSearch.failed(f"voisine de taille {a.shape}, {data.shape} attendue")
    if not shifted:
        return TrailSearch(notes=("aucune voisine : traînées non cherchées",))
    resid = data - reference(data, shifted)
    finite = np.isfinite(resid)
    valid = ndimage.minimum_filter(finite.astype(np.uint8), size=2 * s.edge_px + 1, mode="constant",
                                   cval=0).astype(bool)
    if not valid.any():
        return TrailSearch(n_neighbours=len(shifted), error="aucun recouvrement avec les voisines")
    filled = np.where(finite, resid, 0.0).astype(np.float32)
    filled -= background_map(filled, s.background_block)
    sm = ndimage.gaussian_filter(filled, s.smooth_px)
    noise = _robust_sigma(sm[valid][::7])
    if noise <= 0:
        return TrailSearch(n_neighbours=len(shifted), noise_adu=noise, error="résidu sans bruit mesurable")
    cand = valid & (sm > s.sigma * noise)
    n_cand = int(np.count_nonzero(cand))
    if n_cand > max(s.max_candidate_frac * np.count_nonzero(valid), s.min_candidate_cap):
        return TrailSearch(n_neighbours=len(shifted), noise_adu=noise, error=(
            f"résidu trop bruité ({100 * n_cand / np.count_nonzero(valid):.1f} % de pixels > "
            f"{s.sigma:g} σ, voisines trop différentes) : traînées non cherchées"))
    ys, xs = np.nonzero(cand)
    xs, ys = xs.astype(float), ys.astype(float)
    hough = _Hough(data.shape, s)
    acc = hough.votes(xs, ys)
    keep = np.ones(xs.size, bool)
    min_votes = 0.3 * s.min_length_px
    trails: list[Trail] = []
    for _ in range(s.max_peaks):
        if len(trails) >= s.max_trails:
            break
        flat = int(np.argmax(acc))
        i, j = divmod(flat, acc.shape[1])
        if acc[i, j] < min_votes:
            break
        p0, u = _fit_line(xs[keep], ys[keep], *hough.line(i, j), half=4.0)
        span = _check_line(xs[keep], ys[keep], valid, p0, u, s)
        if span is None:
            acc[max(0, i - 2):i + 3, max(0, j - 3):j + 4] = 0      # this peak is not a trail
            continue
        hw, contrast = _half_width(sm, valid, p0, u, span[0], span[1], noise)
        if contrast < required_contrast(span[1] - span[0], s):  # residuals of stars or noise on a line
            acc[max(0, i - 2):i + 3, max(0, j - 3):j + 4] = 0
            continue
        a, b = p0 + span[0] * u, p0 + span[1] * u
        trails.append(Trail(float(a[0]), float(a[1]), float(b[0]), float(b[1]), hw, contrast))
        # Remove the pixels of the trail (and its halo) and vote again.
        nrm = np.array([-u[1], u[0]])
        d = (xs - p0[0]) * nrm[0] + (ys - p0[1]) * nrm[1]
        t = (xs - p0[0]) * u[0] + (ys - p0[1]) * u[1]
        gone = keep & (np.abs(d) <= hw + 3) & (t >= span[0] - s.bin_px) & (t <= span[1] + s.bin_px)
        keep &= ~gone
        acc -= hough.votes(xs[gone], ys[gone])
    return TrailSearch(tuple(trails), len(shifted), noise)


def search_frame(img: np.ndarray, wcs: WcsSolution, neighbours: Sequence[tuple[str, np.ndarray, WcsSolution]],
                 s: TrailSettings) -> TrailSearch:
    """Trails on one frame: each neighbour (name, pixels, WCS) is shifted onto the frame by whole pixels;
    a neighbour that a whole-pixel shift cannot bring within ``max_misalign_px`` at the corners is left out."""
    data = np.asarray(img)
    if data.ndim != 2:
        return TrailSearch.failed(f"image à {data.ndim} dimension(s), 2 attendues")
    h, w = data.shape
    shifted, notes = [], []
    for name, nb, nb_wcs in neighbours:
        if nb.shape != data.shape:
            notes.append(f"voisine {name} de taille {nb.shape}, {data.shape} attendue : laissée de côté")
            continue
        dx, dy, misalign = integer_shift(wcs, nb_wcs, w, h)
        if misalign > s.max_misalign_px:
            notes.append(f"voisine {name} laissée de côté : décalage de {misalign:.1f} px dans les coins "
                         f"(> {s.max_misalign_px:g} px)")
            continue
        shifted.append(shift_image(nb, dx, dy))
    out = detect_trails(data, shifted, s)
    return TrailSearch(out.trails, out.n_neighbours, out.noise_adu, out.error, (*notes, *out.notes)) if notes else out


# =========================================================================== measures touched


def distance_to_segment(x: np.ndarray, y: np.ndarray, t: Trail) -> np.ndarray:
    """Distance (px) from the points (x, y) to the segment of the trail."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    vx, vy = t.x1 - t.x0, t.y1 - t.y0
    n2 = vx * vx + vy * vy
    if n2 <= 0:
        return np.hypot(x - t.x0, y - t.y0)
    f = np.clip(((x - t.x0) * vx + (y - t.y0) * vy) / n2, 0.0, 1.0)
    return np.hypot(x - (t.x0 + f * vx), y - (t.y0 + f * vy))


def trail_zones(x: np.ndarray, y: np.ndarray, trails: Sequence[Trail], r_aperture: float, r_annulus: float,
                margin: float) -> np.ndarray:
    """Per star: ``aperture`` (a trail comes into the aperture), ``annulus`` (only into the sky annulus) or
    ``None``. A trail reaches its half-width plus ``margin`` around its axis."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    zone = np.full(x.size, None, dtype=object)
    if not trails or x.size == 0:
        return zone
    in_ap = np.zeros(x.size, bool)
    in_an = np.zeros(x.size, bool)
    for t in trails:
        dist = distance_to_segment(x, y, t) - t.half_width_px - margin
        in_ap |= dist <= r_aperture
        in_an |= dist <= r_annulus
    zone[in_an] = "annulus"
    zone[in_ap] = "aperture"
    return zone


__all__ = ["TRAILS_VERSION", "Trail", "TrailJob", "TrailSearch", "TrailSettings", "detect_trails",
           "distance_to_segment", "integer_shift", "pick_neighbours", "reference", "required_contrast", "search_frame", "shift_image",
           "trail_zones"]
