"""Known variables (AAVSO VSX, VizieR ``B/vsx/vsx``), pure: identification of the catalogue stars and the
coherence check of the detection (SPEC §4.9, DECISIONS D27).

Choices validated before coding (issue #24):

- **Matching**: about 80 % of the VSX entries are named ``Gaia DR3 <id>`` (variables found by Gaia).
  Such an entry is matched **by its Gaia identifier only**: on sept06, 11 of them fall within 7″ of
  another catalogue star, which a position match would label. The other entries are matched to the
  nearest catalogue star within ``detection.vsx_match_radius_arcsec`` (VSX positions are J2000,
  the catalogue positions are at the epoch of the images: proper motions move a star by well under
  an arcsecond in twenty years).
- **Amplitude**: ``min − max`` when both are in the same passband, or ``min`` itself when VSX flags it
  as an amplitude (``f_min``). In the VSX passband (G, V, CV…), not in H or S: an order of magnitude.
- **Coherence**: a VSX variable « should come out » when its amplitude reaches the detection
  threshold of the range index (5–95 %) at its magnitude, in its most favourable filter, and its
  VSX period fits in the time covered. Each one that does not come out gets the probable reason.
- **No VSX period** (irregular or untyped variables, added after the sept06 run): the VSX amplitude
  was measured over years and says nothing of one night, so such a variable is « expected: unknown »
  (``expected`` empty) instead of « expected », unless its amplitude is already below the threshold.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from .astrometry import angular_sep_arcsec

VSX_VERSION = 1
MATCH_GAIA, MATCH_POSITION = "gaia_id", "position"
GAIA_NAME = re.compile(r"^\s*Gaia\s+DR3\s+(\d+)\s*$")
FLAGGED_FRACTION = 0.5            # more than half of the measures set aside by their flags → probable reason

# Outcome of a known variable in the detection
DETECTED, UNCONFIRMED_OUT, BELOW, TOO_FEW, NOT_MEASURED = "detected", "unconfirmed", "below", "too_few", "not_measured"

VSX_COLUMNS = ("vsx_oid", "vsx_name", "ra", "dec", "vsx_type", "vsx_max", "vsx_band", "vsx_min", "vsx_min_band",
               "vsx_min_is_amplitude", "vsx_amplitude", "vsx_period", "source_id", "match", "sep_arcsec")
KNOWN_COLUMNS = ("vsx_name", "vsx_oid", "vsx_type", "vsx_max", "vsx_band", "vsx_amplitude", "vsx_period", "source_id",
                 "match", "sep_arcsec", "g", "filters", "n_measures", "n_valid", "outcome", "status", "best_filter",
                 "excess", "threshold_mag", "span_days", "expected", "reason")


def gaia_dr3_id(name: str) -> str | None:
    """Gaia DR3 identifier of a VSX name ``Gaia DR3 <id>``, else None."""
    m = GAIA_NAME.match(str(name))
    return m.group(1) if m else None


def _float(v: Any) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return math.nan
    return x if math.isfinite(x) else math.nan


@dataclass(frozen=True, eq=False)
class VsxStars:
    """VSX entries (J2000 positions, degrees). Text columns as tuples, numbers as float arrays (NaN: none)."""

    oid: tuple[str, ...]
    name: tuple[str, ...]
    ra: np.ndarray
    dec: np.ndarray
    var_type: tuple[str, ...]
    max_mag: np.ndarray
    max_band: tuple[str, ...]
    min_mag: np.ndarray
    min_band: tuple[str, ...]
    min_is_amplitude: np.ndarray          # bool: ``min`` is an amplitude, not a magnitude
    period: np.ndarray                    # days
    source: str = ""

    @property
    def n(self) -> int:
        return int(self.ra.size)

    @classmethod
    def from_rows(cls, rows: Sequence[Mapping[str, Any]], source: str = "") -> "VsxStars":
        """From rows with the keys of ``VSX_COLUMNS`` (text or numbers); rows without a position are dropped."""
        keep = [r for r in rows if math.isfinite(_float(r.get("ra"))) and math.isfinite(_float(r.get("dec")))]
        text = lambda k: tuple(str(r.get(k) or "").strip() for r in keep)  # noqa: E731
        num = lambda k: np.array([_float(r.get(k)) for r in keep], dtype=float)  # noqa: E731
        amp = np.array([str(r.get("vsx_min_is_amplitude") or "").strip().lower() in ("true", "1", "y", "yes", "(")
                        for r in keep], dtype=bool)
        return cls(text("vsx_oid"), text("vsx_name"), num("ra"), num("dec"), text("vsx_type"), num("vsx_max"),
                   text("vsx_band"), num("vsx_min"), text("vsx_min_band"), amp, num("vsx_period"), source)

    def select(self, index: np.ndarray, source: str | None = None) -> "VsxStars":
        idx = np.arange(self.n)[index]
        t = lambda a: tuple(a[i] for i in idx)  # noqa: E731
        return VsxStars(t(self.oid), t(self.name), self.ra[idx], self.dec[idx], t(self.var_type), self.max_mag[idx],
                        t(self.max_band), self.min_mag[idx], t(self.min_band), self.min_is_amplitude[idx],
                        self.period[idx], self.source if source is None else source)

    def amplitude(self) -> np.ndarray:
        """Amplitude in the passband of ``max``: ``min`` when flagged as an amplitude, else ``min − max`` when
        both magnitudes are in the same passband (or ``min`` has none); NaN otherwise."""
        same = np.array([not mb or mb == xb for mb, xb in zip(self.min_band, self.max_band)], dtype=bool)
        diff = np.where(same, self.min_mag - self.max_mag, np.nan)
        amp = np.where(self.min_is_amplitude, self.min_mag, diff)
        return np.where(np.isfinite(amp) & (amp >= 0), amp, np.nan)


@dataclass(frozen=True, eq=False)
class VsxMatch:
    """Catalogue star of each VSX entry (empty when none), how and how far."""

    source_id: np.ndarray                 # object: Gaia id or ""
    method: np.ndarray                    # object: MATCH_GAIA, MATCH_POSITION or ""
    sep_arcsec: np.ndarray

    def count(self, method: str) -> int:
        return int(np.count_nonzero(self.method == method))


def match_vsx(vsx: VsxStars, ids: Sequence[str], ra: np.ndarray, dec: np.ndarray, radius_arcsec: float) -> VsxMatch:
    """Catalogue star of each VSX entry: by Gaia identifier for the ``Gaia DR3 <id>`` entries (an entry whose
    star is not in the catalogue stays unmatched, never matched to a neighbour), else the nearest star
    within ``radius_arcsec``."""
    ids = [str(i) for i in ids]
    ra, dec = np.asarray(ra, float), np.asarray(dec, float)
    where = {sid: i for i, sid in enumerate(ids)}
    out_id = np.full(vsx.n, "", dtype=object)
    method = np.full(vsx.n, "", dtype=object)
    sep = np.full(vsx.n, np.nan)
    for k in range(vsx.n):
        gid = gaia_dr3_id(vsx.name[k])
        if gid is not None:
            i = where.get(gid)
            if i is not None:
                out_id[k], method[k] = gid, MATCH_GAIA
                sep[k] = float(angular_sep_arcsec(vsx.ra[k], vsx.dec[k], ra[i], dec[i]))
            continue
        if not ids:
            continue
        d = angular_sep_arcsec(ra, dec, vsx.ra[k], vsx.dec[k])
        i = int(np.argmin(d))
        if d[i] <= radius_arcsec:
            out_id[k], method[k], sep[k] = ids[i], MATCH_POSITION, float(d[i])
    return VsxMatch(out_id, method, sep)


def vsx_rows(vsx: VsxStars, match: VsxMatch) -> list[dict[str, Any]]:
    """Rows of catalog/vsx.csv (``VSX_COLUMNS``), every entry of the cone, matched ones first."""
    amp = vsx.amplitude()
    rows = []
    for k in range(vsx.n):
        rows.append({"vsx_oid": vsx.oid[k], "vsx_name": vsx.name[k], "ra": round(float(vsx.ra[k]), 6),
                     "dec": round(float(vsx.dec[k]), 6), "vsx_type": vsx.var_type[k],
                     "vsx_max": _num(vsx.max_mag[k]), "vsx_band": vsx.max_band[k], "vsx_min": _num(vsx.min_mag[k]),
                     "vsx_min_band": vsx.min_band[k], "vsx_min_is_amplitude": bool(vsx.min_is_amplitude[k]),
                     "vsx_amplitude": _num(amp[k]), "vsx_period": _num(vsx.period[k], 9),
                     "source_id": match.source_id[k] or None, "match": match.method[k] or None,
                     "sep_arcsec": _num(match.sep_arcsec[k], 2)})
    rows.sort(key=lambda r: (r["source_id"] is None, r["vsx_name"]))
    return rows


def _num(v: float, digits: int = 4) -> float | None:
    return None if not np.isfinite(v) else round(float(v), digits)


# =========================================================================== known variables

@dataclass(frozen=True)
class KnownVariable:
    """A matched VSX entry (from catalog/vsx.csv)."""

    source_id: str
    name: str
    oid: str
    var_type: str
    max_mag: float
    band: str
    amplitude: float
    period: float
    match: str
    sep_arcsec: float

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> "KnownVariable":
        return cls(str(row.get("source_id") or ""), str(row.get("vsx_name") or ""), str(row.get("vsx_oid") or ""),
                   str(row.get("vsx_type") or ""), _float(row.get("vsx_max")), str(row.get("vsx_band") or ""),
                   _float(row.get("vsx_amplitude")), _float(row.get("vsx_period")), str(row.get("match") or ""),
                   _float(row.get("sep_arcsec")))

    def label(self) -> str:
        """« NAME (TYPE, P = 1,234 j, ampl. 0,30 V) » for the reasons and reports."""
        parts = [self.var_type or "type inconnu"]
        if math.isfinite(self.period):
            parts.append(f"P = {_fr(self.period, 6)} j")
        if math.isfinite(self.amplitude):
            parts.append(f"ampl. {_fr(self.amplitude, 2)} {self.band}".rstrip())
        return f"{self.name} ({', '.join(parts)})"


def _fr(x: float, digits: int) -> str:
    """French decimal with up to ``digits`` significant decimals (trailing zeros removed)."""
    s = f"{x:.{digits}f}".rstrip("0").rstrip(".") if digits else f"{x:.0f}"
    return s.replace(".", ",")


def by_star(known: Sequence[KnownVariable]) -> dict[str, KnownVariable]:
    """One VSX entry per catalogue star: matched by Gaia id first, then the nearest."""
    out: dict[str, KnownVariable] = {}
    rank = lambda k: (k.match != MATCH_GAIA, k.sep_arcsec if math.isfinite(k.sep_arcsec) else 1e9)  # noqa: E731
    for k in sorted(known, key=rank):
        if k.source_id:
            out.setdefault(k.source_id, k)
    return out


@dataclass(frozen=True)
class StarDetection:
    """What the detection says of one star in one filter (row of variability.parquet)."""

    band: str
    n_points: int
    status: str                  # candidate, to_confirm, unconfirmed or ""
    excess: float                # the larger of the scatter and range excesses
    threshold: float             # range (5–95 %) that would put the star at n_sigma above its envelope
    g: float


STATUS_RANK = {"candidate": 0, "to_confirm": 1, "unconfirmed": 2, "": 3}


def known_variable_rows(known: Sequence[KnownVariable], detections: Mapping[str, Sequence[StarDetection]],
                        measures: Mapping[str, tuple[int, int]], span_days: float, min_points: int) -> list[dict[str, Any]]:
    """Rows of results/known_variables.csv (``KNOWN_COLUMNS``), one per matched VSX entry.

    ``detections``: star → its rows of variability.parquet; ``measures``: star → (measures in the light
    curves, valid measures); ``span_days``: time covered by the light curves (first to last measure)."""
    rows = []
    for k in sorted(known, key=lambda k: (k.name, k.oid)):
        if not k.source_id:
            continue
        dets = sorted(detections.get(k.source_id, ()), key=lambda d: (STATUS_RANK.get(d.status, 9), -_nz(d.excess)))
        n_meas, n_valid = measures.get(k.source_id, (0, 0))
        best = dets[0] if dets else None
        thresholds = [d.threshold for d in dets if math.isfinite(d.threshold)]
        threshold = min(thresholds) if thresholds else math.nan
        amp_ok = (math.isfinite(k.amplitude) and math.isfinite(threshold) and k.amplitude >= threshold)
        period_ok = not math.isfinite(k.period) or (math.isfinite(span_days) and k.period <= span_days)
        expected: bool | None = None
        if math.isfinite(k.period) and not period_ok:
            expected = False
        elif math.isfinite(k.amplitude) and math.isfinite(threshold):
            # Without a VSX period, an amplitude above the threshold does not say the star varies in one night.
            expected = False if not amp_ok else (True if math.isfinite(k.period) else None)
        outcome, reason = _outcome(k, best, n_meas, n_valid, threshold, span_days, min_points, amp_ok, period_ok,
                                   expected)
        rows.append({"vsx_name": k.name, "vsx_oid": k.oid, "vsx_type": k.var_type, "vsx_max": _num(k.max_mag),
                     "vsx_band": k.band, "vsx_amplitude": _num(k.amplitude), "vsx_period": _num(k.period, 9),
                     "source_id": k.source_id, "match": k.match, "sep_arcsec": _num(k.sep_arcsec, 2),
                     "g": _num(best.g) if best else None,
                     "filters": ",".join(sorted(d.band for d in dets)), "n_measures": n_meas, "n_valid": n_valid,
                     "outcome": outcome, "status": best.status if best else "",
                     "best_filter": best.band if best else None, "excess": _num(best.excess, 2) if best else None,
                     "threshold_mag": _num(threshold), "span_days": _num(span_days, 4), "expected": expected,
                     "reason": reason})
    rows.sort(key=lambda r: ({DETECTED: 0, UNCONFIRMED_OUT: 1, BELOW: 2, TOO_FEW: 3, NOT_MEASURED: 4}[r["outcome"]],
                             {True: 0, None: 1, False: 2}[r["expected"]], r["vsx_name"]))
    return rows


def _nz(x: float) -> float:
    return x if math.isfinite(x) else -1e9


def _outcome(k: KnownVariable, best: StarDetection | None, n_meas: int, n_valid: int, threshold: float,
             span: float, min_points: int, amp_ok: bool, period_ok: bool, expected: bool | None) -> tuple[str, str]:
    """Outcome code and French reason of a known variable."""
    if best is not None and best.status in ("candidate", "to_confirm"):
        word = "candidate" if best.status == "candidate" else "à confirmer"
        return DETECTED, f"ressort ({word}, {best.band} {best.excess:.1f} σ)"
    if n_meas == 0:
        return NOT_MEASURED, "aucune mesure dans les images gardées"
    flagged = 1 - n_valid / n_meas if n_meas else 0.0
    marks = f" ; {100 * flagged:.0f} % des mesures écartées par leurs marqueurs" if flagged > FLAGGED_FRACTION else ""
    if best is None:
        return TOO_FEW, f"trop peu de mesures valides ({n_valid}, au moins {min_points} par filtre){marks}"
    if best.status == "unconfirmed":
        return UNCONFIRMED_OUT, f"au-dessus de l'enveloppe ({best.band} {best.excess:.1f} σ) mais sans confirmation " \
                                f"indépendante{marks}"
    why = []
    if math.isfinite(k.amplitude) and math.isfinite(threshold) and not amp_ok:
        why.append(f"amplitude VSX {_fr(k.amplitude, 3)} mag ({k.band or '?'}) sous le seuil de détection "
                   f"({_fr(threshold, 3)} mag à sa magnitude)")
    elif not math.isfinite(k.amplitude):
        why.append("amplitude VSX inconnue")
    if not period_ok:
        why.append(f"période VSX {_fr(k.period, 3)} j plus longue que la durée couverte ({_fr(span, 3)} j)")
    elif not math.isfinite(k.period) and amp_ok:
        why.append("période VSX inconnue : amplitude VSX mesurée sur une durée inconnue, pas forcément atteinte "
                   "dans la durée couverte")
    if marks:
        why.append(marks[3:])
    if expected and not marks:
        why.append("non détectée malgré une amplitude attendue au-dessus du seuil : à examiner")
    return BELOW, " ; ".join(why) or "sous l'enveloppe"


# =========================================================================== identification of the detections

KNOWN, NEW, UNCHECKED = "known", "new", "unchecked"


def identify(source_ids: Sequence[str], known: Mapping[str, KnownVariable], checked: bool) -> list[str]:
    """``known`` (VSX variable), ``new`` (absent from VSX) or ``unchecked`` (VSX not consulted) for each star: a
    star is never called new when the VSX list could not be read."""
    return [KNOWN if str(s) in known else NEW if checked else UNCHECKED for s in source_ids]


def identification_text(ident: str, k: KnownVariable | None) -> str:
    """French words of an identification, for the reasons."""
    if ident == KNOWN and k is not None:
        return f"variable connue VSX : {k.label()}"
    if ident == NEW:
        return "absente de VSX : nouvelle candidate"
    return "VSX non consulté : identification impossible"
