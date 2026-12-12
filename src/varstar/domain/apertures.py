"""Best aperture radius per G bin (SPEC §4.8, issue #36, DECISIONS D31), pure.

The « photometry » step measures every star with the main aperture (``k_aperture`` × FWHM) and the
``extra_apertures``. A small aperture takes less sky noise (faint stars); a large one is less sensitive to
the seeing and to the recentring (bright stars). The « differential » step fits a whole ensemble for each
aperture, then keeps, per filter and per bin of G, the aperture whose light curves scatter least:

- judged on **every star** of the bin, not only the comparison stars (there are none beyond G ≈ 13, where
  the small aperture should help most): median over the stars of the robust scatter (1.4826 × MAD) of the
  differential magnitudes of their unflagged measures on the kept frames, the same measures for every
  aperture; the few variables do not move the median;
- a bin with fewer than ``MIN_STARS`` stars keeps the main aperture, and so does a bin where the best
  aperture lowers the scatter by less than ``MIN_GAIN`` (no switch on noise);
- a star outside the bins keeps the main aperture.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import numpy as np

MAG_ERR = 2.5 / math.log(10.0)        # σ_mag = 1.0857 σ_F / F
MIN_STARS = 10                        # stars of a bin, below: main aperture
MIN_GAIN = 0.02                       # relative drop of the scatter needed to leave the main aperture
MIN_POINTS = 5                        # valid measures of a star for its scatter


def aperture_key(k: float) -> str:
    """Label of an aperture in the summaries: 1.0 → ``"1.0"``, 1.5 → ``"1.5"``."""
    return str(float(k))


def with_aperture(cols: Mapping[str, np.ndarray], tag: str) -> dict[str, np.ndarray]:
    """Columns of raw_measurements where ``mag``, ``mag_err`` and ``snr`` are those of the aperture
    ``flux_<tag>`` (NaN when its flux is ≤ 0 or missing)."""
    flux = np.asarray(cols[f"flux_{tag}"], float)
    err = np.asarray(cols[f"flux_err_{tag}"], float)
    pos = np.isfinite(flux) & (flux > 0)
    safe = np.where(pos, flux, 1.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        snr = np.where(np.isfinite(flux) & (err > 0), flux / err, np.nan)
        mag = np.where(pos, -2.5 * np.log10(safe), np.nan)
        mag_err = np.where(pos, MAG_ERR * err / safe, np.nan)
    return {**cols, "mag": mag, "mag_err": mag_err, "snr": snr}


def _robust_sigma(x: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


def star_scatter(star: np.ndarray, values: Mapping[float, np.ndarray], valid: np.ndarray
                 ) -> tuple[list[str], dict[float, np.ndarray]]:
    """Stars with ≥ ``MIN_POINTS`` measures valid in every aperture; per aperture, the robust scatter of
    each of them (same order)."""
    ok = valid.copy()
    for v in values.values():
        ok &= np.isfinite(v)
    rows = np.flatnonzero(ok)
    st = np.asarray(star)[rows].astype(str)
    order = np.argsort(st, kind="stable")
    rows, st = rows[order], st[order]
    bounds = np.flatnonzero(st[1:] != st[:-1]) + 1
    chunks = [c for c in np.split(np.arange(rows.size), bounds) if c.size >= MIN_POINTS]
    stars = [str(st[c[0]]) for c in chunks]
    out = {k: np.array([_robust_sigma(v[rows[c]]) for c in chunks], float) for k, v in values.items()}
    return stars, out


@dataclass(frozen=True)
class ApertureChoice:
    """Per bin: stars, median scatter per aperture, aperture kept and why; per star, its aperture."""

    main: float
    bins: list[dict[str, Any]]
    per_star: dict[str, float]

    def of(self, star: np.ndarray) -> np.ndarray:
        """Aperture of each measure (the main one for the stars outside the bins)."""
        return np.array([self.per_star.get(str(s), self.main) for s in star], float)


def choose_apertures(star: np.ndarray, g: np.ndarray, values: Mapping[float, np.ndarray], valid: np.ndarray,
                     main: float, edges: Iterable[float], *, min_stars: int = MIN_STARS,
                     min_gain: float = MIN_GAIN) -> ApertureChoice:
    """Best aperture per bin of G (``edges``) among ``values`` (aperture → differential magnitude of every
    measure; the main aperture among them); ``valid``: measures that judge (unflagged, kept frames, not a
    known variable)."""
    stars, scatter = star_scatter(star, values, valid)
    st = np.asarray(star).astype(str)
    gs = np.asarray(g, float)
    uniq, first = np.unique(st, return_index=True)        # G is a catalogue value: one per star
    g_of = {str(s): float(gs[i]) for s, i in zip(uniq, first)}
    g_judged = np.array([g_of[s] for s in stars], float)
    keys = sorted(values)
    edges = list(edges)
    bins: list[dict[str, Any]] = []
    per_star: dict[str, float] = {}
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = (g_judged >= lo) & (g_judged < hi)
        n = int(np.count_nonzero(sel))
        med = {k: float(np.median(scatter[k][sel])) if n else float("nan") for k in keys}
        chosen, why = main, ""
        if n < min_stars:
            why = f"moins de {min_stars} étoiles : ouverture principale"
        else:
            best = min(keys, key=lambda k: (med[k], k != main))
            if best != main and med[best] > (1 - min_gain) * med[main]:
                why = f"gain de moins de {100 * min_gain:g} % : ouverture principale"
            else:
                chosen = best
        bins.append({"mag_min": lo, "mag_max": hi, "n_stars": n, "aperture": chosen,
                     "scatter_mag": {aperture_key(k): (round(v, 5) if math.isfinite(v) else None)
                                     for k, v in med.items()},
                     "gain": (round(1 - med[chosen] / med[main], 4) if n and med[main] > 0 else None),
                     **({"note": why} if why else {})})
        for s, gv in g_of.items():
            if lo <= gv < hi:
                per_star[s] = chosen
    return ApertureChoice(main, bins, per_star)


__all__ = ["ApertureChoice", "MIN_GAIN", "MIN_POINTS", "MIN_STARS", "aperture_key", "choose_apertures",
           "star_scatter", "with_aperture"]
