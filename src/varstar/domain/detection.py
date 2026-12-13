"""Variability detection (SPEC §4.9), pure: indices per star and filter, envelope, candidates.

Input: the differential light curves (one row per frame and star, ``photometry/lightcurves.parquet``).
Choices validated before coding (issue #23, DECISIONS D25):

- **Valid measures**: finite magnitude and error, none of the flags ``saturated``, ``edge``,
  ``bad_pixel``, ``amp_glow``, ``trail``. ``low_snr`` is kept (an eclipse may take the star below the
  threshold), ``contaminated`` too (counted, see below).
- **Indices per star and filter** (at least ``min_points`` valid measures): median magnitude, robust
  scatter (1.4826 × MAD), expected error (median error), reduced χ² against a constant (weighted
  mean), von Neumann 1/η (time order), intra-night amplitude (largest 95th − 5th percentile of a
  night) and amplitude between nights (largest − smallest night median), nights of at least
  ``MIN_POINTS_NIGHT`` measures.
- **Stetson J** (Stetson 1996), one per star, every filter together: each measure is normalised
  against the weighted mean of its own filter, ``δ = √(n/(n−1)) (m − m̄)/σ``; in time order,
  consecutive measures less than ``pair_max_dt`` apart are paired (each measure in at most one pair,
  pairs across filters allowed), ``P = δᵢ δⱼ``, ``J = mean(sgn P √|P|)`` over the pairs only (a
  measure left alone is not counted, issue #39: alone, one bad point made J large).
- **Envelope** per filter: robust scatter against median magnitude, running median over the
  ``ENVELOPE_WINDOW`` stars nearest in magnitude (rank window), width 1.4826 × MAD in the same
  window, linear scale; inside the window the scatters are brought to the magnitude of the star
  through the expected errors (see ``envelope``). Excess = (scatter − median) / width.
- **Range** (issue #39): the robust scatter ignores a short eclipse (a quarter of the points hardly
  moves the MAD). The range between the 5th and 95th percentiles of the measures gets the same
  envelope; a star is above the envelope when its scatter **or** its range exceeds it by ``n_sigma``.
  A single outlier also widens the range, but it is neither repeated in another filter nor
  correlated in time: the independent confirmation keeps it out.
- **Independent confirmation**: another filter at least ``CONFIRM_SIGMA`` above its envelope (scatter
  or range; not for a star above the envelope through its range only, where a bad point in one filter
  and noise in the other would be enough: issue #39); or at least ``CONFIRM_SIGMA`` above the envelopes of the night (scatter or range) (same rule, night by night) in two nights
  or more; or Stetson J ≥ ``HIGH_STETSON_J``.
- **To confirm** (``to_confirm``) instead of ``candidate``:
  - variation seen only between sessions of level C: the star has level-C measures, no night shows
    a variation (night envelope; Stetson J, measured against the mean of every night, also grows
    with steps between nights and is not used here), and without the level-C nights fewer than two nights remain or
    their medians agree within ``CONFIRM_SIGMA``;
  - contaminated by a neighbour in the aperture in more than ``CONTAMINATED_FRACTION`` of its
    measures (blends follow the seeing in every filter).
- Stars above the envelope without confirmation are ``unconfirmed`` (kept in the full table only).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .settings import DetectionSettings

DETECTION_VERSION = 3              # 2: range of the measures (issue #39); 3: VSX, periods, spread_width (issue #24)
EXCLUDED_FLAGS = ("saturated", "edge", "bad_pixel", "amp_glow", "trail")
ENVELOPE_WINDOW = 50              # stars nearest in magnitude
MIN_ENVELOPE_STARS = 10           # fewer stars (filter or night): no envelope
ENVELOPE_MIN_WIDTH_MAG = 1e-4     # the width of a window of identical scatters is not 0
CONFIRM_SIGMA = 3.0               # other filter / nights: excess above the envelope
HIGH_STETSON_J = 1.0
MIN_POINTS_NIGHT = 5              # night statistics (amplitudes, night envelope, night medians)
CONTAMINATED_FRACTION = 0.5       # contaminated in the aperture in more than half of the measures → to confirm
AMPLITUDE_PERCENTILES = (0.05, 0.95)
MEDIAN_EFFICIENCY = 1.2533        # error of a median: 1.2533 σ/√n
LEVEL_C = "C"

CANDIDATE, TO_CONFIRM, UNCONFIRMED, NONE = "candidate", "to_confirm", "unconfirmed", ""
CONFIRM_FILTERS, CONFIRM_NIGHTS, CONFIRM_STETSON = "filters", "nights", "stetson"
DOUBT_CONTAMINATION, DOUBT_LEVEL_C = "contamination", "level_c"


@dataclass(frozen=True)
class DetectionCriteria:
    min_points: int = 10
    n_sigma: float = 5.0
    pair_max_dt_min: float = 15.0
    require_confirmation: bool = True

    @classmethod
    def of(cls, d: DetectionSettings) -> "DetectionCriteria":
        return cls(min_points=d.min_points, n_sigma=d.n_sigma_envelope, pair_max_dt_min=d.stetson_pair_max_dt_min,
                   require_confirmation=d.require_independent_confirmation)

    def to_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "envelope_window": ENVELOPE_WINDOW, "confirm_sigma": CONFIRM_SIGMA,
                "high_stetson_j": HIGH_STETSON_J, "min_points_night": MIN_POINTS_NIGHT,
                "contaminated_fraction": CONTAMINATED_FRACTION, "excluded_flags": list(EXCLUDED_FLAGS)}


# =========================================================================== grouped statistics


def codes(*keys: np.ndarray) -> tuple[np.ndarray, int, np.ndarray]:
    """Group id of each row for the combination of ``keys``, number of groups, first row of each group."""
    gid = np.zeros(len(keys[0]), dtype=np.int64)
    for k in keys:
        _, inv = np.unique(np.asarray(k), return_inverse=True)
        gid = gid * (int(inv.max()) + 1 if inv.size else 1) + inv
    uniq, first, inv = np.unique(gid, return_index=True, return_inverse=True)
    return inv.astype(np.int64), int(uniq.size), first


def group_quantile(values: np.ndarray, gid: np.ndarray, n: int, q: float) -> np.ndarray:
    """Quantile ``q`` of ``values`` in each group (linear interpolation); NaN for an empty group."""
    order = np.lexsort((values, gid))
    v = values[order]
    counts = np.bincount(gid, minlength=n)
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    pos = starts + q * np.maximum(counts - 1, 0)
    lo = np.floor(pos).astype(np.int64)
    hi = np.ceil(pos).astype(np.int64)
    out = np.full(n, np.nan)
    ok = counts > 0
    lo, hi, pos = lo[ok], hi[ok], pos[ok]
    out[ok] = v[lo] + (v[hi] - v[lo]) * (pos - lo)
    return out


def group_median(values: np.ndarray, gid: np.ndarray, n: int) -> np.ndarray:
    return group_quantile(values, gid, n, 0.5)


def group_robust_sigma(values: np.ndarray, gid: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Median and robust scatter (1.4826 × MAD) of each group."""
    med = group_median(values, gid, n)
    return med, 1.4826 * group_median(np.abs(values - med[gid]), gid, n)


def group_weighted_mean(values: np.ndarray, w: np.ndarray, gid: np.ndarray, n: int) -> np.ndarray:
    sw = np.bincount(gid, weights=w, minlength=n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.bincount(gid, weights=w * values, minlength=n) / sw


def robust_sigma(x: np.ndarray) -> float:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if x.size == 0:
        return float("nan")
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


# =========================================================================== indices


def reduced_chi2(mag: np.ndarray, err: np.ndarray, gid: np.ndarray, n: int) -> np.ndarray:
    """χ² against the weighted mean, divided by (n − 1), per group."""
    w = 1.0 / err ** 2
    mean = group_weighted_mean(mag, w, gid, n)
    counts = np.bincount(gid, minlength=n)
    chi = np.bincount(gid, weights=(mag - mean[gid]) ** 2 * w, minlength=n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(counts > 1, chi / (counts - 1), np.nan)


def inverse_von_neumann(mag: np.ndarray, t: np.ndarray, gid: np.ndarray, n: int) -> np.ndarray:
    """1/η = variance / mean square successive difference (time order), per group; NaN when undefined."""
    order = np.lexsort((t, gid))
    m, g = mag[order], gid[order]
    same = g[1:] == g[:-1]
    d2 = np.bincount(g[1:][same], weights=np.diff(m)[same] ** 2, minlength=n)
    counts = np.bincount(gid, minlength=n)
    mean = np.bincount(gid, weights=mag, minlength=n) / np.maximum(counts, 1)
    var = np.bincount(gid, weights=(mag - mean[gid]) ** 2, minlength=n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where((counts > 1) & (d2 > 0), var / d2, np.nan)


def stetson_j(star: np.ndarray, band: np.ndarray, t: np.ndarray, mag: np.ndarray, err: np.ndarray,
              max_dt_days: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Stetson J per star over the pairs of measures (all bands together, pairs across bands allowed).

    Returns the star ids (sorted), J and the number of pairs. Each measure is normalised against the
    weighted mean of its own band (a band with a single measure is left out). In time order, a
    measure is paired with the next one when they are less than ``max_dt_days`` apart and the
    previous measure did not take it already (greedy, chains are split (0, 1), (2, 3) …).
    ``J = mean(sgn P √|P|)`` with ``P = δᵢ δⱼ`` over the pairs only; NaN without any pair.

    Stetson (1996) also counts each measure left alone, as ``δ² − 1``: one bad point left alone
    then makes J large by itself (issue #39, sept06). Over the pairs only, a single bad point is
    multiplied by a normal neighbour and J stays small."""
    sb, nsb, _ = codes(star, band)
    counts = np.bincount(sb, minlength=nsb)
    keep = counts[sb] > 1
    star, sb, t, mag, err = star[keep], sb[keep], t[keep], mag[keep], err[keep]
    ids, sid = np.unique(star, return_inverse=True)
    if star.size == 0:
        return ids, np.array([]), np.array([], dtype=np.int64)
    mean = group_weighted_mean(mag, 1.0 / err ** 2, sb, nsb)
    nb = counts[sb]
    delta = np.sqrt(nb / (nb - 1)) * (mag - mean[sb]) / err

    order = np.lexsort((t, sid))
    s, tt, d = sid[order], t[order], delta[order]
    link = (s[1:] == s[:-1]) & (np.diff(tt) <= max_dt_days)
    # Position of each measure inside its chain of linked measures: pairs (0, 1), (2, 3) …
    starts = np.concatenate([[True], ~link])
    run_start = np.maximum.accumulate(np.where(starts, np.arange(s.size), 0))
    k = np.arange(s.size) - run_start
    first = np.zeros(s.size, bool)
    first[:-1] = link & (k[:-1] % 2 == 0)
    idx_first = np.flatnonzero(first)
    p = d[idx_first] * d[idx_first + 1]
    n_ids = ids.size
    total = np.bincount(s[idx_first], weights=np.sign(p) * np.sqrt(np.abs(p)), minlength=n_ids)
    pairs = np.bincount(s[idx_first], minlength=n_ids)
    with np.errstate(divide="ignore", invalid="ignore"):
        return ids, np.where(pairs > 0, total / pairs, np.nan), pairs


# =========================================================================== envelope


@dataclass(frozen=True)
class Envelope:
    """Running median of the scatter and its width, for stars sorted by magnitude."""

    centre: np.ndarray            # one value per star, in the input order
    width: np.ndarray

    def excess(self, scatter: np.ndarray) -> np.ndarray:
        return (scatter - self.centre) / self.width


def envelope(mag: np.ndarray, scatter: np.ndarray, expected: np.ndarray,
             window: int = ENVELOPE_WINDOW, reference: np.ndarray | None = None) -> Envelope | None:
    """Running median of the scatter over the ``window`` stars nearest in magnitude (rank window, shifted
    at the ends so that it keeps its size), and its width 1.4826 × MAD. None with fewer than
    ``MIN_ENVELOPE_STARS`` stars.

    The scatter rises steeply with the magnitude, so a window of stars that are all brighter (at the
    faint end) would put the faintest ones above the envelope. Inside the window, the scatters are
    therefore compared at the magnitude of the star through the expected errors: median and MAD of
    scatter / expected error, multiplied by the expected error of the star.

    ``reference`` (mask): only those stars make the envelope; the others (artificial stars of the injection
    test, issue #26) are judged against it, with the window of the reference stars nearest in magnitude."""
    ok = np.isfinite(mag) & np.isfinite(scatter) & np.isfinite(expected) & (expected > 0)
    ref = ok if reference is None else ok & np.asarray(reference, bool)
    n = int(np.count_nonzero(ref))
    centre = np.full(mag.size, np.nan)
    width = np.full(mag.size, np.nan)
    if n < MIN_ENVELOPE_STARS:
        return None
    idx = np.flatnonzero(ref)[np.argsort(mag[ref], kind="stable")]
    ratio = scatter[idx] / expected[idx]
    w = min(window, n)
    windows = sliding_window_view(ratio, w)
    med = np.median(windows, axis=1)
    mad = 1.4826 * np.median(np.abs(windows - med[:, None]), axis=1)
    start = np.clip(np.arange(n) - w // 2, 0, n - w)
    centre[idx] = med[start] * expected[idx]
    width[idx] = np.maximum(mad[start] * expected[idx], ENVELOPE_MIN_WIDTH_MAG)
    others = np.flatnonzero(ok & ~ref)
    if others.size:
        rank = np.searchsorted(mag[idx], mag[others])
        st = np.clip(rank - w // 2, 0, n - w)
        centre[others] = med[st] * expected[others]
        width[others] = np.maximum(mad[st] * expected[others], ENVELOPE_MIN_WIDTH_MAG)
    return Envelope(centre, width)


def envelope_profile(mag: np.ndarray, env: Envelope, step: int = ENVELOPE_WINDOW // 2) -> list[dict[str, float]]:
    """A sample of the envelope (every ``step`` stars in magnitude order), for the summary and the plots."""
    ok = np.isfinite(mag) & np.isfinite(env.centre)
    idx = np.flatnonzero(ok)[np.argsort(mag[ok], kind="stable")]
    picks = list(idx[::step]) + ([idx[-1]] if idx.size and (idx.size - 1) % step else [])
    return [{"mag": round(float(mag[i]), 4), "scatter_mag": round(float(env.centre[i]), 5),
             "width_mag": round(float(env.width[i]), 5)} for i in picks]


# =========================================================================== inputs


@dataclass(frozen=True, eq=False)
class LightCurves:
    """The valid differential measures (one row per frame and star)."""

    star: np.ndarray
    band: np.ndarray             # filter
    night: np.ndarray            # session
    level: np.ndarray            # calibration level of the measure's group
    t: np.ndarray                # BJD_TDB (JD UTC when unknown), days
    mag: np.ndarray
    err: np.ndarray
    contaminated: np.ndarray     # contaminated by a neighbour inside the aperture
    g: np.ndarray
    bp_rp: np.ndarray
    n_rows: int                  # rows read, valid or not

    @classmethod
    def of(cls, cols: Mapping[str, np.ndarray]) -> "LightCurves":
        """From the columns of lightcurves.parquet; keeps the valid measures only."""
        mag = np.asarray(cols["mag"], float)
        err = np.asarray(cols["mag_err"], float)
        valid = np.isfinite(mag) & np.isfinite(err) & (err > 0)
        for f in EXCLUDED_FLAGS:
            valid &= ~np.asarray(cols[f], bool)
        text = lambda c: np.asarray(cols[c], dtype=object).astype(str)[valid]  # noqa: E731
        t = np.asarray(cols["bjd_tdb"], float)
        t = np.where(np.isfinite(t), t, np.asarray(cols["jd_utc"], float))[valid]
        zone = np.asarray(cols["contamination_zone"], dtype=object)
        cont = (np.asarray(cols["contaminated"], bool) & (zone == "aperture"))[valid]
        return cls(text("source_id"), text("filter"), text("session"), text("level"), t, mag[valid], err[valid],
                   cont, np.asarray(cols["g"], float)[valid], np.asarray(cols["bp_rp"], float)[valid],
                   int(mag.size))

    def __len__(self) -> int:
        return int(self.mag.size)

    def subset(self, keep: np.ndarray) -> "LightCurves":
        return LightCurves(*(getattr(self, f)[keep] for f in ("star", "band", "night", "level", "t", "mag", "err",
                                                              "contaminated", "g", "bp_rp")), self.n_rows)


# =========================================================================== result


VARIABILITY_COLUMNS = ("source_id", "filter", "g", "bp_rp", "n_points", "n_nights", "levels", "mag_median",
                       "scatter", "expected_err", "chi2_red", "inv_eta", "stetson_j", "stetson_pairs",
                       "amp_intra", "amp_inter", "envelope", "envelope_width", "excess", "spread", "spread_envelope",
                       "spread_width", "spread_excess", "above_envelope",
                       "n_variable_nights", "contaminated_fraction", "status", "confirmations", "doubts", "reason")


@dataclass
class DetectionResult:
    rows: dict[str, np.ndarray]                       # VARIABILITY_COLUMNS, one row per star and filter
    filters: dict[str, dict[str, Any]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    n_valid: int = 0
    n_rows: int = 0

    def count(self, status: str) -> int:
        return len({s for s, st in zip(self.rows["source_id"], self.rows["status"]) if st == status})


@dataclass(frozen=True)
class _Nights:
    """Statistics per star, filter and night (nights of at least MIN_POINTS_NIGHT measures)."""

    sf: np.ndarray               # star-filter group of each night
    night: np.ndarray
    level: np.ndarray
    n: np.ndarray
    median: np.ndarray
    median_err: np.ndarray
    amplitude: np.ndarray
    excess: np.ndarray           # above the night envelopes, scatter or range, the larger (NaN without one)


def _night_stats(lc: LightCurves, sf: np.ndarray, reference: np.ndarray | None = None) -> _Nights:
    gid, n, first = codes(sf, lc.night)
    counts = np.bincount(gid, minlength=n)
    med, scat = group_robust_sigma(lc.mag, gid, n)
    lo = group_quantile(lc.mag, gid, n, AMPLITUDE_PERCENTILES[0])
    hi = group_quantile(lc.mag, gid, n, AMPLITUDE_PERCENTILES[1])
    err = group_median(lc.err, gid, n)
    ok = counts >= MIN_POINTS_NIGHT
    nights = _Nights(sf[first][ok], lc.night[first][ok], lc.level[first][ok], counts[ok], med[ok],
                     MEDIAN_EFFICIENCY * np.maximum(scat, err)[ok] / np.sqrt(counts[ok]), (hi - lo)[ok],
                     np.full(int(np.count_nonzero(ok)), np.nan))
    band = lc.band[first][ok]
    for b in np.unique(band):
        for night in np.unique(nights.night[band == b]):
            sel = (band == b) & (nights.night == night)
            r = None if reference is None else reference[nights.sf[sel]]
            env = envelope(nights.median[sel], scat[ok][sel], err[ok][sel], reference=r)
            spread = envelope(nights.median[sel], nights.amplitude[sel], err[ok][sel], reference=r)
            if env is not None and spread is not None:
                nights.excess[sel] = np.fmax(env.excess(scat[ok][sel]), spread.excess(nights.amplitude[sel]))
    return nights


def _medians_differ(median: np.ndarray, err: np.ndarray) -> bool:
    """The largest and the smallest night medians differ by more than CONFIRM_SIGMA combined errors."""
    if median.size < 2:
        return False
    i, j = int(np.argmax(median)), int(np.argmin(median))
    return bool(median[i] - median[j] > CONFIRM_SIGMA * math.hypot(err[i], err[j]))


def detect(lc: LightCurves, c: DetectionCriteria, outside_envelope: frozenset[str] = frozenset()) -> DetectionResult:
    """Indices of every star and filter with at least ``min_points`` valid measures, envelope per filter,
    status of each star (``candidate``, ``to_confirm``, ``unconfirmed`` or empty).

    ``outside_envelope``: stars judged against the envelopes without making them (the artificial stars of the
    injection test, issue #26: hundreds of variables at the same magnitudes would widen the envelope)."""
    sf_all, _, _ = codes(lc.star, lc.band)
    enough = np.bincount(sf_all)[sf_all] >= c.min_points
    lc = lc.subset(enough)
    notes: list[str] = []
    empty = {k: np.array([], dtype=object if k in ("source_id", "filter", "levels", "status", "confirmations",
                                                   "doubts", "reason") else float) for k in VARIABILITY_COLUMNS}
    if not len(lc):
        notes.append(f"aucune étoile n'a {c.min_points} mesures valides dans un filtre (detection.min_points)")
        return DetectionResult(empty, {}, notes, 0, lc.n_rows)

    sf, n, first = codes(lc.star, lc.band)
    star, band = lc.star[first], lc.band[first]
    counts = np.bincount(sf, minlength=n)
    med, scatter = group_robust_sigma(lc.mag, sf, n)
    spread = (group_quantile(lc.mag, sf, n, AMPLITUDE_PERCENTILES[1])
              - group_quantile(lc.mag, sf, n, AMPLITUDE_PERCENTILES[0]))
    expected = group_median(lc.err, sf, n)
    chi2 = reduced_chi2(lc.mag, lc.err, sf, n)
    ieta = inverse_von_neumann(lc.mag, lc.t, sf, n)
    contaminated = np.bincount(sf, weights=lc.contaminated.astype(float), minlength=n) / counts
    levels = _levels(lc.level, sf, n)
    ids, j, pairs = stetson_j(lc.star, lc.band, lc.t, lc.mag, lc.err, c.pair_max_dt_min / 1440.0)
    pos = np.searchsorted(ids, star)
    stetson = j[pos] if ids.size else np.full(n, np.nan)
    stetson_pairs = pairs[pos] if ids.size else np.zeros(n, np.int64)

    reference = (np.array([str(x) not in outside_envelope for x in star], dtype=bool) if outside_envelope
                 else None)
    nights = _night_stats(lc, sf, reference)
    n_nights = np.bincount(nights.sf, minlength=n)
    amp_intra = np.full(n, np.nan)
    np.fmax.at(amp_intra, nights.sf, nights.amplitude)
    hi, lo = np.full(n, -np.inf), np.full(n, np.inf)
    np.maximum.at(hi, nights.sf, nights.median)
    np.minimum.at(lo, nights.sf, nights.median)
    amp_inter = np.where(n_nights >= 2, hi - lo, np.nan)
    n_var_nights = np.bincount(nights.sf, weights=(nights.excess >= CONFIRM_SIGMA).astype(float),
                               minlength=n).astype(int)

    centre, width, spread_centre, spread_width = (np.full(n, np.nan) for _ in range(4))
    filters: dict[str, dict[str, Any]] = {}
    for b in sorted(set(band.tolist())):
        sel = band == b
        r = None if reference is None else reference[sel]
        env = envelope(med[sel], scatter[sel], expected[sel], reference=r)
        if env is None:
            notes.append(f"{b} : {int(np.count_nonzero(sel))} étoile(s) seulement, pas d'enveloppe "
                         f"(au moins {MIN_ENVELOPE_STARS})")
            filters[b] = {"n_stars": int(np.count_nonzero(sel)), "envelope": []}
            continue
        env_spread = envelope(med[sel], spread[sel], expected[sel], reference=r)   # same stars: never None
        centre[sel], width[sel] = env.centre, env.width
        spread_centre[sel], spread_width[sel] = env_spread.centre, env_spread.width  # type: ignore[union-attr]
        filters[b] = {"n_stars": int(np.count_nonzero(sel)), "envelope": envelope_profile(med[sel], env),
                      "spread_envelope": envelope_profile(med[sel], env_spread)}  # type: ignore[arg-type]
    excess = (scatter - centre) / width
    spread_excess = (spread - spread_centre) / spread_width
    best = np.fmax(excess, spread_excess)
    index = np.where(np.nan_to_num(spread_excess, nan=-np.inf) > np.nan_to_num(excess, nan=-np.inf), "plage",
                     "dispersion")
    above = np.nan_to_num(best, nan=-np.inf) >= c.n_sigma

    status = np.full(n, NONE, dtype=object)
    confirmations = np.full(n, "", dtype=object)
    doubts = np.full(n, "", dtype=object)
    reason = np.full(n, "", dtype=object)
    for s in np.unique(star[above]):
        rows = np.flatnonzero(star == s)
        st, conf, doubt, why = _decide(rows, band, best, index, excess, above, n_var_nights, stetson,
                                       contaminated, levels, nights, c)
        status[rows], confirmations[rows], doubts[rows], reason[rows] = st, conf, doubt, why

    for b, f in filters.items():
        sel = band == b
        f.update(n_above=int(np.count_nonzero(above & sel)),
                 **{f"n_{k}": len(set(star[sel & (status == k)].tolist())) for k in (CANDIDATE, TO_CONFIRM,
                                                                                       UNCONFIRMED)})
    g = group_median(lc.g, sf, n)
    bp_rp = group_median(lc.bp_rp, sf, n)
    rows_out = {"source_id": star.astype(object), "filter": band.astype(object), "g": g, "bp_rp": bp_rp,
                "n_points": counts, "n_nights": n_nights, "levels": levels, "mag_median": med, "scatter": scatter,
                "expected_err": expected, "chi2_red": chi2, "inv_eta": ieta, "stetson_j": stetson,
                "stetson_pairs": stetson_pairs, "amp_intra": amp_intra, "amp_inter": amp_inter, "envelope": centre,
                "envelope_width": width, "excess": excess, "spread": spread, "spread_envelope": spread_centre,
                "spread_width": spread_width, "spread_excess": spread_excess, "above_envelope": above,
                "n_variable_nights": n_var_nights, "contaminated_fraction": contaminated, "status": status,
                "confirmations": confirmations, "doubts": doubts, "reason": reason}
    return DetectionResult(rows_out, filters, notes, len(lc), lc.n_rows)


def _levels(level: np.ndarray, sf: np.ndarray, n: int) -> np.ndarray:
    """Calibration levels of each star-filter group, e.g. ``A,C``."""
    _, _, first = codes(sf, level)
    found: list[set[str]] = [set() for _ in range(n)]
    for g, lv in zip(sf[first].tolist(), level[first].tolist()):
        found[g].add(lv)
    return np.array([",".join(sorted(f)) for f in found], dtype=object)


def _decide(rows: np.ndarray, band: np.ndarray, excess: np.ndarray, index: np.ndarray, scatter_excess: np.ndarray,
            above: np.ndarray, n_var_nights: np.ndarray, stetson: np.ndarray, contaminated: np.ndarray,
            levels: np.ndarray, nights: _Nights, c: DetectionCriteria) -> tuple[str, str, str, str]:
    """Status, confirmations and doubts (codes), French reason of a star above the envelope in one filter or more.

    ``excess``: the larger of the scatter and range excesses, ``index``: which one (« dispersion », « plage »).
    A star above the envelope through its range only is confirmed by Stetson J or several nights, not
    by another filter (a single bad point widens the range of one filter)."""
    up = [r for r in rows if above[r]]
    what = ", ".join(f"{band[r]} {excess[r]:.1f} σ ({index[r]})" for r in up)
    range_only = not any(scatter_excess[r] >= c.n_sigma for r in rows)
    conf, details = [], []
    others = [r for r in rows if excess[r] >= CONFIRM_SIGMA and not above[r]]
    if not range_only and (len(up) >= 2 or others):
        conf.append(CONFIRM_FILTERS)
        details.append("plusieurs filtres" + (" (" + ", ".join(f"{band[r]} {excess[r]:.1f} σ" for r in others) + ")"
                                              if others else ""))
    var_nights = max(int(n_var_nights[r]) for r in rows)
    if var_nights >= 2:
        conf.append(CONFIRM_NIGHTS)
        details.append(f"{var_nights} nuits")
    j = float(stetson[rows[0]])
    if np.isfinite(j) and j >= HIGH_STETSON_J:
        conf.append(CONFIRM_STETSON)
        details.append(f"Stetson J {j:.2f}")
    text = f"au-dessus de l'enveloppe : {what}"
    if not conf and c.require_confirmation:
        need = " (plage seule : Stetson J ou plusieurs nuits exigés)" if range_only else ""
        return UNCONFIRMED, "", "", f"{text} ; sans confirmation indépendante{need}"
    text += f" ; confirmée : {', '.join(details)}" if conf else " ; confirmation non exigée"

    doubts: dict[str, str] = {}
    frac = float(np.max(contaminated[rows]))
    if frac > CONTAMINATED_FRACTION:
        doubts[DOUBT_CONTAMINATION] = f"contaminée par une voisine dans l'ouverture ({100 * frac:.0f} % des mesures)"
    if _only_between_level_c(rows, levels, n_var_nights, nights, up):
        doubts[DOUBT_LEVEL_C] = "variation visible seulement entre sessions de niveau C"
    if doubts:
        return TO_CONFIRM, ";".join(conf), ";".join(doubts), f"{text} ; à confirmer : {' ; '.join(doubts.values())}"
    return CANDIDATE, ";".join(conf), "", text


def _only_between_level_c(rows: np.ndarray, levels: np.ndarray, n_var_nights: np.ndarray, nights: _Nights,
                          up: list[int]) -> bool:
    """No intra-night variation, level-C measures, and no significant variation between the other nights.

    Stetson J is not a sign of intra-night variation here: measured against the mean of all the
    nights, a step between two nights gives every pair of a night the same sign (large J)."""
    if not any(LEVEL_C in str(levels[r]).split(",") for r in rows):
        return False
    if any(n_var_nights[r] > 0 for r in rows):
        return False
    for r in up:
        sel = (nights.sf == r) & (nights.level != LEVEL_C)
        if _medians_differ(nights.median[sel], nights.median_err[sel]):
            return False
    return True
