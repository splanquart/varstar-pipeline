"""Differential photometry (SPEC §4.8), pure: comparison ensemble and zero points, one filter at a time.

Model, two levels (DECISIONS D23):

- **inside a segment** (one night, one orientation): the instrumental magnitude of a comparison
  star ``s`` on frame ``i`` is ``m = L[s, seg] + z[i] + P_i(u, v)``: its level in the segment, the
  zero point of the frame and an optional field term (polynomial of the normalised position);
- **between segments**: ``L[s, seg] = M[s] + Z[seg] + Q_seg(ū, v̄)``: the mean magnitude of the star,
  the zero point of the segment and its own field term.

The residuals of the flat that differ from one segment to the next (meridian flip, another night)
stay in ``L`` for the comparison stars instead of adding noise to the zero points; a target keeps its
variations between nights. Differential magnitude: ``m − z[i] − P_i − Z[seg] − Q_seg``.

Scale: instrumental, not Gaia G (the H and S bands depend on the colour of the star): the constant
is set so that the median zero point of the frames of the filter is 0.

Fit: weighted means (1/σ², with a small error floor), iterative clipping at ``clip_sigma`` of the
normalised residuals; then the comparison stars whose robust scatter / expected error is abnormal
(above median + ``clip_sigma`` σ of the ensemble) are dropped and the fit is done again, at most
``iterations`` times. Frames with too few comparison stars, or whose zero point drops by more than
``zp_drop_max_mag`` below the best frame of their group (clouds), are rejected and the ensemble is
fitted again without them.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import numpy as np

from .settings import DifferentialSettings

DIFFERENTIAL_VERSION = 2               # 2: best aperture per bin of G (issue #36)
FIELD_ORDERS = {"none": 0, "linear": 1, "quadratic": 2}
ORDER_NAMES = {v: k for k, v in FIELD_ORDERS.items()}
ERROR_FLOOR_MAG = 0.003          # added in quadrature to the weights: a few bright stars do not rule the zero point
FIELD_STARS_PER_TERM = 10        # field term fitted only with ≥ 10 comparison stars per coefficient
INNER_ITERATIONS = 50
INNER_TOLERANCE_MAG = 1e-6
CLIP_PASSES = 5
MIN_POINTS_SCATTER = 3


@dataclass(frozen=True)
class EnsembleSettings:
    iterations: int = 5
    min_snr: float = 20.0
    min_frame_fraction: float = 0.8
    min_comparisons: int = 10
    zp_drop_max_mag: float = 0.7
    field_term: str = "auto"
    clip_sigma: float = 3.0

    @classmethod
    def of(cls, d: DifferentialSettings, min_snr: float, zp_drop_max_mag: float) -> "EnsembleSettings":
        return cls(iterations=d.ensemble_iterations, min_snr=min_snr, min_frame_fraction=d.min_frame_fraction,
                   min_comparisons=d.min_comparisons, zp_drop_max_mag=zp_drop_max_mag, field_term=d.field_term)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def field_order(setting: str, level: str | None) -> int:
    """Degree of the field term: ``auto`` → quadratic for calibration level C (no flat), none otherwise."""
    if setting == "auto":
        return 2 if level == "C" else 0
    return FIELD_ORDERS[setting]


def n_field_terms(order: int) -> int:
    """Coefficients of the field polynomial, without the constant: 0, 2 (u, v) or 5 (+ u², uv, v²)."""
    return {0: 0, 1: 2, 2: 5}[order]


def design(u: np.ndarray, v: np.ndarray, order: int) -> np.ndarray:
    """Columns 1, then u, v, then u², uv, v² (``order`` 0, 1, 2)."""
    cols = [np.ones_like(u)]
    if order >= 1:
        cols += [u, v]
    if order >= 2:
        cols += [u * u, u * v, v * v]
    return np.stack(cols, axis=1)


def _robust_sigma(x: np.ndarray) -> float:
    x = x[np.isfinite(x)]
    if x.size == 0:
        return float("nan")
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


@dataclass(frozen=True)
class LinearFit:
    """Weighted least squares with clipping: coefficients (constant first), error of the constant, rows kept."""

    coef: np.ndarray
    err: float
    keep: np.ndarray
    chi2: float

    @property
    def n(self) -> int:
        return int(np.count_nonzero(self.keep))


def fit_clipped(y: np.ndarray, w: np.ndarray, a: np.ndarray, clip_sigma: float) -> LinearFit | None:
    """Weighted fit of ``y ≈ a @ coef`` with weights ``w`` (1/σ²), dropping the rows whose normalised
    residual is more than ``clip_sigma`` × its robust scatter (never below 1) from the median residual;
    a row dropped once may come back. None when too few rows."""
    n_par = a.shape[1]
    keep = np.isfinite(y) & (w > 0)
    if np.count_nonzero(keep) < n_par:
        return None
    coef = np.zeros(n_par)
    for _ in range(CLIP_PASSES):
        sw = np.sqrt(w[keep])
        coef, *_ = np.linalg.lstsq(a[keep] * sw[:, None], y[keep] * sw, rcond=None)
        t = (y - a @ coef) * np.sqrt(w)
        centre = float(np.median(t[keep]))        # an outlier pulls the first fit: clip around the median
        scale = max(1.0, _robust_sigma(t[keep]))
        new = (np.isfinite(y) & (w > 0)) & (np.abs(t - centre) <= clip_sigma * scale)
        if np.count_nonzero(new) < n_par or np.array_equal(new, keep):
            break
        keep = new
    resid = (y - a @ coef)[keep]
    n = int(np.count_nonzero(keep))
    chi2 = float(np.sum(resid ** 2 * w[keep]) / (n - n_par)) if n > n_par else 1.0
    try:
        cov = np.linalg.inv((a[keep] * w[keep][:, None]).T @ a[keep])
        err = math.sqrt(max(cov[0, 0], 0.0) * max(1.0, chi2))
    except np.linalg.LinAlgError:
        err = float("nan")
    return LinearFit(coef, err, keep, chi2)


def _wmean(values: np.ndarray, w: np.ndarray, idx: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Weighted mean per index and its error (1/√Σw); NaN where nothing."""
    sw = np.bincount(idx, weights=w, minlength=n)
    swx = np.bincount(idx, weights=w * values, minlength=n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(sw > 0, swx / sw, np.nan), np.where(sw > 0, 1.0 / np.sqrt(sw), np.nan)


# =========================================================================== inputs


@dataclass(frozen=True, eq=False)
class FilterMeasures:
    """Every measure of one filter (one row per frame and star)."""

    frame: np.ndarray            # frame id (calibrated path)
    group: np.ndarray            # group of the frame (night, filter, exposure): zero point drop
    segment: np.ndarray          # segment of the frame (night/n)
    level: np.ndarray            # calibration level of the frame's group
    star: np.ndarray             # Gaia id
    mag: np.ndarray              # instrumental magnitude (NaN when the flux is ≤ 0)
    mag_err: np.ndarray
    x: np.ndarray
    y: np.ndarray
    usable: np.ndarray           # may serve as comparison: not flagged, SNR ≥ min_snr, finite magnitude

    @classmethod
    def of(cls, cols: Mapping[str, np.ndarray], min_snr: float) -> "FilterMeasures":
        """From the columns of raw_measurements (already restricted to one filter)."""
        mag = np.asarray(cols["mag"], float)
        err = np.asarray(cols["mag_err"], float)
        usable = (~np.asarray(cols["flagged"], bool) & (np.asarray(cols["snr"], float) >= min_snr)
                  & np.isfinite(mag) & np.isfinite(err) & (err > 0))
        obj = lambda c: np.asarray(cols[c], dtype=object).astype(str)  # noqa: E731
        return cls(obj("calibrated"), obj("group"), obj("segment_id"), obj("level"), obj("source_id"), mag, err,
                   np.asarray(cols["x"], float), np.asarray(cols["y"], float), usable)

    def __len__(self) -> int:
        return int(self.mag.size)


# =========================================================================== result


@dataclass
class FrameZeroPoint:
    frame: str
    group: str
    segment: str
    level: str
    status: str = "ok"                       # ok | rejected
    reason: str = ""
    zp: float = float("nan")                 # total: z (frame, inside its segment) + Z (segment)
    zp_err: float = float("nan")
    zp_frame: float = float("nan")
    zp_frame_err: float = float("nan")
    n_comparisons: int = 0
    n_clipped: int = 0
    field_order: int = 0
    field: list[float] = field(default_factory=list)
    chi2: float = float("nan")
    scatter_mag: float = float("nan")        # robust scatter of the comparison residuals on this frame

    def to_dict(self) -> dict[str, Any]:
        return {k: _jsonable(v) for k, v in self.__dict__.items()}


@dataclass
class SegmentZeroPoint:
    segment: str
    zp: float = 0.0
    zp_err: float = 0.0
    n_frames: int = 0
    n_comparisons: int = 0
    n_shared: int = 0                        # comparison stars also measured in another segment (the tie)
    field_order: int = 0
    field: list[float] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {k: _jsonable(v) for k, v in self.__dict__.items()}


def _jsonable(v: Any) -> Any:
    if isinstance(v, float):
        return None if not math.isfinite(v) else v
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    return v


@dataclass(eq=False)
class EnsembleResult:
    """Per measure (in the order of the input): differential magnitude, error, zero points, comparison flag."""

    mag_diff: np.ndarray
    mag_diff_err: np.ndarray
    zp: np.ndarray
    zp_err: np.ndarray
    comparison: np.ndarray                   # measure of a star of the final ensemble, used in its frame's fit
    kept: np.ndarray                         # frame not rejected
    frames: dict[str, FrameZeroPoint]
    segments: dict[str, SegmentZeroPoint]
    comparison_stars: list[str]
    removed: dict[str, dict[str, Any]]       # star → why it left the ensemble (iteration, ratio)
    excluded: list[str]                      # stars excluded beforehand (known variables)
    iterations: list[dict[str, Any]]
    notes: list[str]

    @property
    def rejected(self) -> dict[str, FrameZeroPoint]:
        return {k: f for k, f in self.frames.items() if f.status != "ok"}


# =========================================================================== the fit


class _Index:
    """Integer codes of the frames, stars and segments of the measures."""

    def __init__(self, m: FilterMeasures):
        self.frames, self.fi = np.unique(m.frame, return_inverse=True)
        self.stars, self.si = np.unique(m.star, return_inverse=True)
        self.segments = np.unique(m.segment)
        first = np.zeros(self.frames.size, int)
        first[self.fi[::-1]] = np.arange(m.mag.size)[::-1]
        self.frame_segment = np.searchsorted(self.segments, m.segment[first])
        self.frame_group = m.group[first]
        self.frame_level = m.level[first]
        self.gi = self.frame_segment[self.fi]          # segment code of each measure
        # Normalised positions: [-1, 1] over the extent of the stars measured on each frame.
        u, v = np.zeros(m.mag.size), np.zeros(m.mag.size)
        for f in range(self.frames.size):
            sel = self.fi == f
            for src, dst in ((m.x, u), (m.y, v)):
                vals = src[sel]
                ok = np.isfinite(vals)
                if not ok.any():
                    continue
                lo, hi = float(vals[ok].min()), float(vals[ok].max())
                dst[sel] = np.where(ok, 2 * (vals - lo) / (hi - lo) - 1, 0.0) if hi > lo else 0.0
        self.u, self.v = u, v


@dataclass(eq=False)
class _Fit:
    z: np.ndarray                 # per frame
    z_err: np.ndarray
    field: list[np.ndarray]       # per frame: field coefficients (without the constant)
    order: np.ndarray             # per frame: order actually used
    n_used: np.ndarray
    n_clipped: np.ndarray
    chi2: np.ndarray
    scatter: np.ndarray
    used: np.ndarray              # per measure: kept by the clipping in its frame's fit
    level: dict[tuple[int, int], float]   # (star, segment) → L
    level_err: dict[tuple[int, int], float]
    seg_z: np.ndarray
    seg_err: np.ndarray
    seg_field: list[np.ndarray]
    seg_order: np.ndarray
    seg_n: np.ndarray
    seg_shared: np.ndarray
    seg_notes: list[str]

    def frame_model(self, ix: _Index, rows: np.ndarray) -> np.ndarray:
        """z + P(u, v) of the measures ``rows``."""
        out = self.z[ix.fi[rows]].copy()
        for f in np.unique(ix.fi[rows]):
            if self.order[f] and self.field[f].size:
                r = rows[ix.fi[rows] == f]
                out[ix.fi[rows] == f] += design(ix.u[r], ix.v[r], int(self.order[f]))[:, 1:] @ self.field[f]
        return out

    def segment_model(self, ix: _Index, rows: np.ndarray) -> np.ndarray:
        out = self.seg_z[ix.gi[rows]].copy()
        for g in np.unique(ix.gi[rows]):
            if self.seg_order[g] and self.seg_field[g].size:
                r = rows[ix.gi[rows] == g]
                out[ix.gi[rows] == g] += design(ix.u[r], ix.v[r], int(self.seg_order[g]))[:, 1:] @ self.seg_field[g]
        return out


def _weights(err: np.ndarray) -> np.ndarray:
    return 1.0 / (err ** 2 + ERROR_FLOOR_MAG ** 2)


def _comparison_pairs(m: FilterMeasures, ix: _Index, frame_ok: np.ndarray, star_ok: np.ndarray,
                      s: EnsembleSettings) -> np.ndarray:
    """Per measure: usable, on a kept frame, of a star that is usable in ≥ min_frame_fraction of the
    kept frames of the segment."""
    n_seg = ix.segments.size
    frames_per_seg = np.bincount(ix.frame_segment[frame_ok], minlength=n_seg)
    cand = m.usable & frame_ok[ix.fi] & star_ok[ix.si]
    key = ix.si * n_seg + ix.gi
    counts = np.bincount(key[cand], minlength=ix.stars.size * n_seg)
    need = s.min_frame_fraction * frames_per_seg[ix.gi]
    return cand & (counts[key] >= need - 1e-9)


def _fit_segments(m: FilterMeasures, ix: _Index, rows: np.ndarray, frame_ok: np.ndarray, orders: np.ndarray,
                  s: EnsembleSettings) -> _Fit:
    """Both levels for the comparison measures ``rows`` (indices)."""
    n_f, n_seg, n_s = ix.frames.size, ix.segments.size, ix.stars.size
    w_all = _weights(m.mag_err)
    z = np.full(n_f, np.nan)
    z_err = np.full(n_f, np.nan)
    fields = [np.zeros(0) for _ in range(n_f)]
    used_order = np.zeros(n_f, int)
    n_used, n_clip = np.zeros(n_f, int), np.zeros(n_f, int)
    chi2, scatter = np.full(n_f, np.nan), np.full(n_f, np.nan)
    used = np.zeros(m.mag.size, bool)
    level: dict[tuple[int, int], float] = {}
    level_err: dict[tuple[int, int], float] = {}

    for g in range(n_seg):
        seg_frames = np.nonzero((ix.frame_segment == g) & frame_ok)[0]
        r = rows[np.isin(ix.fi[rows], seg_frames)]
        if r.size == 0:
            continue
        si, fi = ix.si[r], ix.fi[r]
        y, w = m.mag[r], w_all[r]
        # Order per frame, lowered when the frame has too few comparison stars for its polynomial.
        counts = np.bincount(fi, minlength=n_f)
        for f in seg_frames:
            o = int(orders[f])
            while o and counts[f] < FIELD_STARS_PER_TERM * n_field_terms(o):
                o -= 1
            used_order[f] = o
        lvl, _ = _wmean(y, w, si, n_s)
        model = np.zeros(r.size)
        keep = np.ones(r.size, bool)
        for _ in range(INNER_ITERATIONS):
            prev = z[seg_frames].copy()
            for f in seg_frames:
                sel = fi == f
                if not sel.any():
                    continue
                a = design(ix.u[r[sel]], ix.v[r[sel]], int(used_order[f]))
                fit = fit_clipped(y[sel] - lvl[si[sel]], w[sel], a, s.clip_sigma)
                if fit is None:
                    z[f] = np.nan
                    keep[sel] = False
                    continue
                z[f], z_err[f] = fit.coef[0], fit.err
                fields[f] = fit.coef[1:]
                keep[sel] = fit.keep
                n_used[f], n_clip[f], chi2[f] = fit.n, int(sel.sum()) - fit.n, fit.chi2
            # Gauge inside the segment: mean frame zero point 0, mean field coefficients 0 (the static part
            # of the field pattern stays in the levels of the stars).
            ok = seg_frames[np.isfinite(z[seg_frames])]
            if ok.size:
                z[ok] -= np.mean(z[ok])
                for o in (1, 2):
                    same = [f for f in ok if used_order[f] == o]
                    if len(same) > 1:
                        mean = np.mean([fields[f] for f in same], axis=0)
                        for f in same:
                            fields[f] = fields[f] - mean
            model = z[fi].copy()
            for f in seg_frames:
                if used_order[f] and fields[f].size:
                    sel = fi == f
                    model[sel] += design(ix.u[r[sel]], ix.v[r[sel]], int(used_order[f]))[:, 1:] @ fields[f]
            good = keep & np.isfinite(model)
            lvl, lvl_err = _wmean((y - model)[good], w[good], si[good], n_s)
            if np.all(np.abs(np.nan_to_num(z[seg_frames] - prev, nan=0.0)) < INNER_TOLERANCE_MAG) and \
                    np.array_equal(np.isfinite(z[seg_frames]), np.isfinite(prev)):
                break
        used[r] = keep & np.isfinite(model)
        for f in seg_frames:
            sel = (fi == f) & keep
            if sel.any():
                scatter[f] = _robust_sigma((y - lvl[si] - model)[sel])
        for star in np.unique(si[keep]):
            if np.isfinite(lvl[star]):
                level[(int(star), g)] = float(lvl[star])
                level_err[(int(star), g)] = float(lvl_err[star])
    seg = _tie_segments(ix, level, level_err, m, rows, used, frame_ok, orders, s)
    return _Fit(z, z_err, fields, used_order, n_used, n_clip, chi2, scatter, used, level, level_err, *seg)


def _tie_segments(ix: _Index, level: dict[tuple[int, int], float], level_err: dict[tuple[int, int], float],
                  m: FilterMeasures, rows: np.ndarray, used: np.ndarray, frame_ok: np.ndarray, orders: np.ndarray,
                  s: EnsembleSettings) -> tuple[Any, ...]:
    """Zero point (and field term) of each segment from the levels of the stars seen in several segments."""
    n_seg = ix.segments.size
    seg_z, seg_err = np.zeros(n_seg), np.zeros(n_seg)
    seg_field = [np.zeros(0) for _ in range(n_seg)]
    seg_order = np.zeros(n_seg, int)
    seg_n = np.zeros(n_seg, int)
    seg_shared = np.zeros(n_seg, int)
    notes = ["" for _ in range(n_seg)]
    if not level:
        return seg_z, seg_err, seg_field, seg_order, seg_n, seg_shared, notes
    keys = np.array(list(level), dtype=int)
    st, sg = keys[:, 0], keys[:, 1]
    lv = np.array([level[(int(a), int(b))] for a, b in keys])
    w = 1.0 / (np.array([level_err[(int(a), int(b))] for a, b in keys]) ** 2 + ERROR_FLOOR_MAG ** 2)
    # Mean normalised position of each (star, segment) for the segment field term.
    r = rows[used[rows]]
    pair = ix.si[r] * n_seg + ix.gi[r]
    cnt = np.bincount(pair, minlength=ix.stars.size * n_seg)
    with np.errstate(invalid="ignore", divide="ignore"):
        mu = np.bincount(pair, weights=ix.u[r], minlength=cnt.size) / cnt
        mv = np.bincount(pair, weights=ix.v[r], minlength=cnt.size) / cnt
    pu, pv = mu[st * n_seg + sg], mv[st * n_seg + sg]
    n_segs_of_star = np.bincount(st, minlength=ix.stars.size)
    shared = n_segs_of_star[st] > 1
    for g in range(n_seg):
        seg_n[g] = int(np.count_nonzero(sg == g))
        seg_shared[g] = int(np.count_nonzero((sg == g) & shared))
        frames = np.nonzero((ix.frame_segment == g) & frame_ok)[0]
        seg_order[g] = int(orders[frames].max()) if frames.size else 0
        while seg_order[g] and seg_shared[g] < FIELD_STARS_PER_TERM * n_field_terms(int(seg_order[g])):
            seg_order[g] -= 1
    present = np.unique(sg)
    if present.size <= 1:
        return seg_z, seg_err, seg_field, seg_order, seg_n, seg_shared, notes
    mean, _ = _wmean(lv, w, st, ix.stars.size)
    for _ in range(INNER_ITERATIONS):
        prev = seg_z.copy()
        for g in present:
            sel = (sg == g) & shared
            if not sel.any():
                seg_z[g], seg_err[g] = 0.0, float("nan")
                notes[g] = "aucune étoile de comparaison commune avec les autres segments : point zéro du segment non relié (0)"
                continue
            a = design(pu[sel], pv[sel], int(seg_order[g]))
            fit = fit_clipped(lv[sel] - mean[st[sel]], w[sel], a, s.clip_sigma)
            if fit is None:
                continue
            seg_z[g], seg_err[g], seg_field[g] = fit.coef[0], fit.err, fit.coef[1:]
        seg_z[present] -= np.mean(seg_z[present])
        model = seg_z[sg].copy()
        for g in present:
            if seg_order[g] and seg_field[g].size:
                sel = sg == g
                model[sel] += design(pu[sel], pv[sel], int(seg_order[g]))[:, 1:] @ seg_field[g]
        mean, _ = _wmean(lv - model, w, st, ix.stars.size)
        if np.all(np.abs(seg_z - prev) < INNER_TOLERANCE_MAG):
            break
    return seg_z, seg_err, seg_field, seg_order, seg_n, seg_shared, notes


def _abnormal_stars(m: FilterMeasures, ix: _Index, fit: _Fit, rows: np.ndarray,
                    s: EnsembleSettings) -> tuple[np.ndarray, np.ndarray]:
    """Stars whose robust scatter / expected error is above median + clip σ of the ensemble; (stars, ratios)."""
    r = rows[np.isfinite(fit.z[ix.fi[rows]])]
    lv = np.array([fit.level.get((int(a), int(b)), np.nan) for a, b in zip(ix.si[r], ix.gi[r])])
    resid = m.mag[r] - lv - fit.frame_model(ix, r)
    ratio = np.full(ix.stars.size, np.nan)
    order = np.argsort(ix.si[r], kind="stable")
    stars_sorted = ix.si[r][order]
    bounds = np.flatnonzero(np.diff(stars_sorted)) + 1
    for chunk in np.split(order, bounds):
        if chunk.size < MIN_POINTS_SCATTER:
            continue
        res = resid[chunk]
        res = res[np.isfinite(res)]
        if res.size < MIN_POINTS_SCATTER:
            continue
        expected = float(np.median(np.sqrt(m.mag_err[r][chunk] ** 2 + ERROR_FLOOR_MAG ** 2)))
        ratio[ix.si[r][chunk[0]]] = _robust_sigma(res) / expected
    known = ratio[np.isfinite(ratio)]
    if known.size < 3:
        return np.zeros(0, int), ratio
    limit = float(np.median(known)) + s.clip_sigma * _robust_sigma(known)
    return np.flatnonzero(np.isfinite(ratio) & (ratio > limit)), ratio


def _ensemble(m: FilterMeasures, ix: _Index, frame_ok: np.ndarray, star_ok: np.ndarray, orders: np.ndarray,
              s: EnsembleSettings) -> tuple[_Fit, np.ndarray, np.ndarray, dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Iterations: fit, drop the comparison stars of abnormal scatter, fit again (at most ``s.iterations``)."""
    active = star_ok.copy()
    removed: dict[str, dict[str, Any]] = {}
    history: list[dict[str, Any]] = []
    for it in range(1, s.iterations + 1):
        rows = np.flatnonzero(_comparison_pairs(m, ix, frame_ok, active, s))
        fit = _fit_segments(m, ix, rows, frame_ok, orders, s)
        bad, ratio = _abnormal_stars(m, ix, fit, rows, s)
        bad = bad[active[bad]]
        n_comp = int(np.unique(ix.si[rows]).size)
        known = ratio[np.isfinite(ratio)]
        history.append({"iteration": it, "n_comparisons": n_comp, "n_removed": int(bad.size),
                        "ratio_median": float(np.median(known)) if known.size else None})
        if bad.size == 0 or it == s.iterations:
            if bad.size and it == s.iterations:
                history[-1]["converged"] = False
            return fit, rows, active, removed, history
        for b in bad:
            removed[str(ix.stars[b])] = {"iteration": it, "ratio": round(float(ratio[b]), 3)}
        active[bad] = False
    raise AssertionError("unreachable")  # pragma: no cover


def solve_filter(m: FilterMeasures, s: EnsembleSettings, exclude: Iterable[str] = (),
                 rejected: Mapping[str, str] | None = None) -> EnsembleResult:
    """Ensemble, zero points and differential magnitudes of the measures of one filter.

    ``rejected`` (frame → reason): the frames rejected beforehand, and no other (the other apertures follow
    the rejections of the main one, issue #36); None: the frames are rejected here (clouds, too few stars)."""
    ix = _Index(m)
    excluded = sorted(set(map(str, exclude)) & set(ix.stars.tolist()))
    star_ok = ~np.isin(ix.stars, excluded)
    orders = np.array([field_order(s.field_term, str(lvl)) for lvl in ix.frame_level], int)
    frame_ok = np.ones(ix.frames.size, bool)
    reasons: dict[int, str] = {}
    notes: list[str] = []
    for f, name in enumerate(ix.frames):
        if rejected is not None and str(name) in rejected:
            frame_ok[f], reasons[f] = False, rejected[str(name)]
    while True:
        fit, rows, active, removed, history = _ensemble(m, ix, frame_ok, star_ok, orders, s)
        if rejected is not None:
            break
        total = fit.z + fit.seg_z[ix.frame_segment]
        new: dict[int, str] = {}
        for f in np.flatnonzero(frame_ok):
            if not np.isfinite(fit.z[f]) or fit.n_used[f] < s.min_comparisons:
                new[f] = (f"{fit.n_used[f]} étoile(s) de comparaison, moins que differential.min_comparisons "
                          f"({s.min_comparisons})")
        for grp in np.unique(ix.frame_group):
            fs = np.flatnonzero((ix.frame_group == grp) & frame_ok & np.isfinite(total))
            fs = np.array([f for f in fs if f not in new], int)
            if fs.size == 0:
                continue
            best = float(np.min(total[fs]))
            for f in fs:
                drop = float(total[f]) - best
                if drop > s.zp_drop_max_mag:
                    new[f] = (f"point zéro {drop:.2f} mag sous la meilleure image du groupe (seuil "
                              f"quality.zp_drop_max_mag = {s.zp_drop_max_mag:g}) : nuages ?")
        if not new:
            break
        for f, why in new.items():
            frame_ok[f] = False
            reasons[f] = why
        if not frame_ok.any():
            break

    # Global constant: the median zero point of the kept frames is 0 (instrumental scale, not Gaia G).
    total = fit.z + fit.seg_z[ix.frame_segment]
    good = frame_ok & np.isfinite(total)
    shift = float(np.median(total[good])) if good.any() else 0.0
    fit.seg_z = fit.seg_z - shift

    n = len(m)
    all_rows = np.arange(n)
    kept = frame_ok[ix.fi]
    zp_meas = np.full(n, np.nan)
    if kept.any():
        k = all_rows[kept]
        zp_meas[k] = fit.frame_model(ix, k) + fit.segment_model(ix, k)
    zp_tot_err = np.sqrt(fit.z_err ** 2 + np.nan_to_num(fit.seg_err, nan=0.0)[ix.frame_segment] ** 2)
    zp_err = np.where(kept, zp_tot_err[ix.fi], np.nan)
    mag_diff = m.mag - zp_meas
    mag_diff_err = np.sqrt(m.mag_err ** 2 + zp_err ** 2)
    comparison = np.zeros(n, bool)
    comparison[rows] = fit.used[rows]
    comparison &= kept

    frames: dict[str, FrameZeroPoint] = {}
    for f, name in enumerate(ix.frames):
        g = int(ix.frame_segment[f])
        fz = FrameZeroPoint(str(name), str(ix.frame_group[f]), str(ix.segments[g]), str(ix.frame_level[f]))
        if frame_ok[f]:
            fz.zp = float(fit.z[f] + fit.seg_z[g])
            fz.zp_err = float(zp_tot_err[f])
            fz.zp_frame, fz.zp_frame_err = float(fit.z[f]), float(fit.z_err[f])
            fz.n_comparisons, fz.n_clipped = int(fit.n_used[f]), int(fit.n_clipped[f])
            fz.field_order = int(fit.order[f])
            fz.field = [float(c) for c in fit.field[f]] if fit.order[f] else []
            fz.chi2, fz.scatter_mag = float(fit.chi2[f]), float(fit.scatter[f])
        else:
            fz.status, fz.reason = "rejected", reasons.get(f, "")
        frames[str(name)] = fz
        if orders[f] > fit.order[f] and frame_ok[f]:
            notes.append(f"{name} : terme de champ réduit à « {ORDER_NAMES[int(fit.order[f])]} » "
                         f"({fit.n_used[f]} étoiles de comparaison)")
    segments: dict[str, SegmentZeroPoint] = {}
    for g, name in enumerate(ix.segments):
        sz = SegmentZeroPoint(str(name), float(fit.seg_z[g]), float(fit.seg_err[g]),
                              int(np.count_nonzero((ix.frame_segment == g) & frame_ok)), int(fit.seg_n[g]),
                              int(fit.seg_shared[g]), int(fit.seg_order[g]),
                              [float(c) for c in fit.seg_field[g]] if fit.seg_order[g] else [], fit.seg_notes[g])
        segments[str(name)] = sz
        if sz.note:
            notes.append(f"segment {name} : {sz.note}")
    comp_stars = sorted({str(ix.stars[i]) for i in np.unique(ix.si[rows[fit.used[rows]]])})
    return EnsembleResult(mag_diff, mag_diff_err, zp_meas, zp_err, comparison, kept, frames, segments, comp_stars,
                          removed, excluded, history, notes)


def scatter_by_magnitude(mag: np.ndarray, star: np.ndarray, value: np.ndarray, err: np.ndarray,
                         bins: Iterable[float]) -> list[dict[str, Any]]:
    """Per bin of ``mag`` (one value per star: its median): number of stars, median robust scatter of
    ``value`` and median expected error (summary of the step, plancher des étoiles brillantes)."""
    order = np.argsort(star, kind="stable")
    st = star[order]
    bounds = np.flatnonzero(st[1:] != st[:-1]) + 1
    per: list[tuple[float, float, float]] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for chunk in np.split(order, bounds):
            vals = value[chunk]
            ok = np.isfinite(vals)
            if np.count_nonzero(ok) < MIN_POINTS_SCATTER:
                continue
            per.append((float(np.nanmedian(mag[chunk])), _robust_sigma(vals[ok]), float(np.nanmedian(err[chunk][ok]))))
    edges = list(bins)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = [p for p in per if lo <= p[0] < hi]
        if sel:
            out.append({"mag_min": lo, "mag_max": hi, "n_stars": len(sel),
                        "scatter_mag": round(float(np.median([p[1] for p in sel])), 4),
                        "expected_mag": round(float(np.median([p[2] for p in sel])), 4)})
    return out


__all__ = ["DIFFERENTIAL_VERSION", "ERROR_FLOOR_MAG", "FIELD_ORDERS", "EnsembleResult", "EnsembleSettings",
           "FilterMeasures", "FrameZeroPoint", "LinearFit", "SegmentZeroPoint", "design", "field_order",
           "fit_clipped", "n_field_terms", "scatter_by_magnitude", "solve_filter"]
