"""Period search of the candidates (SPEC §4.9), pure: Lomb–Scargle periodogram, significance, aliases, folding.

Choices validated before coding (issue #24, DECISIONS D27):

- One periodogram per star, **every filter together**: the magnitudes of each filter are brought to
  their median (H and S show the same variation of a star; the filters alternate every few minutes,
  so together they sample the night twice as densely).
- **Generalised Lomb–Scargle** (floating mean, weights 1/σ², Zechmeister & Kürster 2009), « standard »
  normalisation: power = 1 − χ²(sinusoid + constant) / χ²(constant), between 0 and 1. Same numbers as
  ``astropy.timeseries.LombScargle`` (checked by the tests).
- **Periods** from ``MIN_PERIOD_DAYS`` (30 min, a few points per cycle at one frame every ~5 min) to
  the time covered (first to last measure); frequency step 1 / (``OVERSAMPLING`` × time covered).
- **Significance**: false-alarm probability of the highest peak (Baluev 2008), the period is kept
  when it is below ``detection.ls_fap_max`` (1 %). Baluev assumes white noise: slow trends and
  correlated residuals make it optimistic, hence the warnings below.
- **Warnings**: fewer than ``MIN_CYCLES`` cycles covered; with two nights or more, a period close to
  one day or a fraction of a day, or a daily alias (frequency ± 1 or 2 cycles per day) whose peak
  reaches ``ALIAS_POWER_RATIO`` of the highest one (nightly sampling).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

MIN_PERIOD_DAYS = 30.0 / 1440.0
OVERSAMPLING = 10
MAX_FREQUENCIES = 200_000          # the frequency step grows beyond (very long time spans)
MIN_POINTS = 10
MIN_CYCLES = 2.0
ALIAS_POWER_RATIO = 0.8
DAILY_ALIASES = (1.0, 2.0)          # cycles per day
MAX_DAY_FRACTION = 4                # « period close to 1/k day » for k up to 4 (periods ≥ 6 h)
MAX_ALIASES = 3                     # aliases listed
CHUNK = 4_000_000                   # frequency × points per block (memory)


@dataclass(frozen=True)
class PeriodSearch:
    fap_max: float = 0.01

    def to_dict(self) -> dict[str, Any]:
        return {"fap_max": self.fap_max, "min_period_min": MIN_PERIOD_DAYS * 1440.0, "oversampling": OVERSAMPLING,
                "min_cycles": MIN_CYCLES, "alias_power_ratio": ALIAS_POWER_RATIO, "method": "Lomb–Scargle généralisé, "
                "tous filtres ensemble (ramenés à leur médiane) ; fausse alarme de Baluev (2008)"}


@dataclass
class PeriodResult:
    """Best period of a star (``period_days`` NaN when there is no periodogram)."""

    source_id: str
    n_points: int
    n_nights: int
    span_days: float
    period_days: float = math.nan
    power: float = math.nan
    fap: float = math.nan
    significant: bool = False
    n_cycles: float = math.nan
    aliases: list[dict[str, float]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        r = lambda x, d=6: None if not math.isfinite(x) else round(float(x), d)  # noqa: E731
        return {"source_id": self.source_id, "n_points": self.n_points, "n_nights": self.n_nights,
                "span_days": r(self.span_days), "period_days": r(self.period_days, 7), "power": r(self.power, 4),
                "fap": None if not math.isfinite(self.fap) else float(f"{self.fap:.3g}"),
                "significant": self.significant, "n_cycles": r(self.n_cycles, 2), "aliases": self.aliases,
                "warnings": self.warnings}


def lomb_scargle(t: np.ndarray, y: np.ndarray, dy: np.ndarray, freq: np.ndarray) -> np.ndarray:
    """Generalised Lomb–Scargle power (floating mean, standard normalisation) at the frequencies ``freq``
    (cycles per unit of ``t``)."""
    t, y, dy, freq = (np.asarray(a, float) for a in (t, y, dy, freq))
    w = 1.0 / dy ** 2
    w = w / w.sum()
    t = t - t.min()
    ybar = float(np.dot(w, y))
    yc = y - ybar
    yy = float(np.dot(w, yc ** 2))
    power = np.empty(freq.size)
    step = max(1, CHUNK // max(t.size, 1))
    for a in range(0, freq.size, step):
        f = freq[a:a + step]
        arg = 2.0 * np.pi * np.outer(f, t)
        s, c = np.sin(arg), np.cos(arg)
        # Weighted least squares of yc on (sin, cos, 1): normal equations, 3 × 3 per frequency.
        S, C = s @ w, c @ w
        SS, CC, SC = (s * s) @ w, (c * c) @ w, (s * c) @ w
        YS, YC = s @ (w * yc), c @ (w * yc)
        m = np.empty((f.size, 3, 3))
        m[:, 0, 0], m[:, 0, 1], m[:, 0, 2] = SS, SC, S
        m[:, 1, 0], m[:, 1, 1], m[:, 1, 2] = SC, CC, C
        m[:, 2, 0], m[:, 2, 1], m[:, 2, 2] = S, C, 1.0
        b = np.stack([YS, YC, np.zeros_like(YS)], axis=1)
        theta = np.einsum("fij,fj->fi", np.linalg.pinv(m), b)
        power[a:a + step] = np.einsum("fi,fi->f", theta, b) / yy if yy > 0 else 0.0
    return np.clip(power, 0.0, 1.0)


def false_alarm_probability(z: float, fmax: float, t: np.ndarray, dy: np.ndarray) -> float:
    """Baluev (2008) false-alarm probability of a peak of standard power ``z`` searched up to ``fmax``
    (same formula as ``astropy.timeseries.LombScargle.false_alarm_probability(method="baluev")``)."""
    from scipy.special import gammaln
    n = t.size
    if n < 4 or not 0 <= z < 1:
        return 0.0 if z >= 1 else 1.0
    nh, nk = n - 1, n - 3
    fap_single = (1 - z) ** (0.5 * nk)
    w = 1.0 / np.asarray(dy, float) ** 2
    w = w / w.sum()
    var_t = float(np.dot(w, (t - np.dot(w, t)) ** 2))
    teff = math.sqrt(4 * math.pi * var_t)
    gamma = math.sqrt(2 / nh) * math.exp(gammaln(nh / 2) - gammaln((nh - 1) / 2))
    tau = gamma * fmax * teff * (1 - z) ** (0.5 * (nk - 1)) * math.sqrt(0.5 * nh * z)
    # 1 − (1 − single) e^(−τ), written so that small probabilities keep their precision
    return float(min(1.0, fap_single + (1 - fap_single) * -math.expm1(-tau)))


def frequency_grid(span_days: float) -> np.ndarray:
    """Frequencies (cycles per day) from 1 / span to 1 / MIN_PERIOD_DAYS; empty when the span is shorter."""
    if not span_days > 0:
        return np.empty(0)
    fmin, fmax = 1.0 / span_days, 1.0 / MIN_PERIOD_DAYS
    if not math.isfinite(fmin) or fmin >= fmax:
        return np.empty(0)
    df = 1.0 / (OVERSAMPLING * span_days)
    n = int(math.ceil((fmax - fmin) / df)) + 1
    if n > MAX_FREQUENCIES:
        n = MAX_FREQUENCIES
    return np.linspace(fmin, fmax, n)


def centred_by_filter(band: np.ndarray, mag: np.ndarray) -> np.ndarray:
    """Magnitudes minus the median of their filter."""
    out = np.asarray(mag, float).copy()
    for b in np.unique(band):
        sel = band == b
        out[sel] -= np.median(out[sel])
    return out


def search_period(source_id: str, t: np.ndarray, band: np.ndarray, night: np.ndarray, mag: np.ndarray,
                  err: np.ndarray, s: PeriodSearch) -> tuple[PeriodResult, np.ndarray, np.ndarray]:
    """Best period of one star (every filter together); also the frequency grid and the power (for plots)."""
    t, mag, err = (np.asarray(a, float) for a in (t, mag, err))
    order = np.argsort(t, kind="stable")
    t, band, night, mag, err = t[order], np.asarray(band)[order], np.asarray(night)[order], mag[order], err[order]
    n_nights = len(set(np.asarray(night).tolist()))
    span = float(t[-1] - t[0]) if t.size else 0.0
    res = PeriodResult(source_id, int(t.size), n_nights, span)
    if t.size < MIN_POINTS:
        res.warnings.append(f"trop peu de mesures pour un périodogramme ({t.size}, au moins {MIN_POINTS})")
        return res, np.empty(0), np.empty(0)
    freq = frequency_grid(span)
    if freq.size == 0:
        res.warnings.append(f"durée couverte trop courte ({span * 1440:.0f} min, au moins "
                            f"{MIN_PERIOD_DAYS * 1440:.0f} min)")
        return res, freq, np.empty(0)
    y = centred_by_filter(band, mag)
    power = lomb_scargle(t, y, err, freq)
    i = int(np.argmax(power))
    f = float(freq[i])
    res.period_days, res.power = 1.0 / f, float(power[i])
    res.fap = false_alarm_probability(res.power, float(freq[-1]), t, err)
    res.significant = bool(res.fap < s.fap_max)
    res.n_cycles = span * f
    if res.n_cycles < MIN_CYCLES:
        cycles = f"{res.n_cycles:.1f}".replace(".", ",")
        res.warnings.append(f"moins de deux cycles couverts ({cycles}) : période peu sûre, peut-être une variation "
                            "plus lente")
    if n_nights >= 2:
        res.aliases, alias_notes = _aliases(freq, power, f, span)
        res.warnings += alias_notes
    return res, freq, power


def _aliases(freq: np.ndarray, power: np.ndarray, f: float, span: float) -> tuple[list[dict[str, float]], list[str]]:
    """Daily aliases of the best frequency ``f``: peaks at |f ± k| (k in DAILY_ALIASES) and closeness of ``f`` to
    a whole number of cycles per day."""
    notes: list[str] = []
    tol = max(1.0 / span, 0.01)
    k = round(f)
    if 1 <= k <= MAX_DAY_FRACTION and abs(f - k) < tol:
        notes.append(f"période proche de 1/{k} jour : alias probable de l'échantillonnage nocturne")
    best = float(np.max(power))
    found = []
    for d in DAILY_ALIASES:
        for fa in (f + d, abs(f - d)):
            sel = np.abs(freq - fa) <= tol
            if not sel.any() or fa < freq[0]:
                continue
            j = np.flatnonzero(sel)[int(np.argmax(power[sel]))]
            ratio = float(power[j]) / best if best > 0 else 0.0
            if ratio >= ALIAS_POWER_RATIO and abs(float(freq[j]) - f) > tol:
                found.append({"period_days": round(1.0 / float(freq[j]), 7), "power_ratio": round(ratio, 3)})
    found = sorted({a["period_days"]: a for a in found}.values(), key=lambda a: -a["power_ratio"])[:MAX_ALIASES]
    if found:
        listed = ", ".join(f"{_fr(a['period_days'])} j ({100 * a['power_ratio']:.0f} %)" for a in found)
        notes.append(f"alias journaliers presque aussi forts : {listed} — la vraie période peut être l'une d'elles")
    return found, notes


def _fr(x: float) -> str:
    return f"{x:.5f}".rstrip("0").rstrip(".").replace(".", ",")


def phase(t: np.ndarray, period_days: float, t0: float) -> np.ndarray:
    """Phase in [0, 1) of each time, from the reference ``t0``."""
    return np.mod((np.asarray(t, float) - t0) / period_days, 1.0)


@dataclass(frozen=True, eq=False)
class CurvePlot:
    """What a light-curve figure shows: the measures by filter against time, and folded when there is a period."""

    title: str
    subtitle: str
    t: np.ndarray                # days (BJD_TDB)
    band: np.ndarray
    mag: np.ndarray
    err: np.ndarray
    period_days: float = math.nan             # NaN: no folded panel
    t0: float = math.nan
    frequency: np.ndarray = field(default_factory=lambda: np.empty(0))
    power: np.ndarray = field(default_factory=lambda: np.empty(0))

    @property
    def folded(self) -> bool:
        return math.isfinite(self.period_days)
