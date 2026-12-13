"""Use case « detect » (SPEC §4.9): variability indices, envelope, candidates, VSX identification and periods.

Input: photometry/lightcurves.parquet (step « differential »). The indices and the decisions are in
``domain.detection`` (DECISIONS D25). The whole table is processed again when the light curves or the
settings change (well under a second for a night), there is no cache per group.

Outputs:
- results/variability.parquet: one row per star and filter with at least ``detection.min_points``
  valid measures, every index, the envelope and the status of the star;
- results/candidates.csv: the stars with status ``candidate`` or ``to_confirm``, one row per filter,
  with RA/Dec from catalog/stars.csv and the reason in French;
- results/known_variables.csv: every VSX variable of the catalogue, whether it comes out, the probable reason when
  it does not (``domain.vsx``, coherence check);
- results/folded/<source_id>.png: light curve of each candidate and star to confirm, folded at its period when
  the Lomb–Scargle periodogram (``domain.periods``) finds a significant one;
- results/detect.json: settings, envelope of each filter (sample), counts, VSX, periods, notes.

The candidates are labelled from catalog/vsx.csv (step « catalog », issue #24): known variable, new candidate,
or « VSX non consulté » when the list could not be read (never « new » then).
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

import numpy as np

from ..domain.detection import (CANDIDATE, DETECTION_VERSION, DOUBT_CONTAMINATION, DOUBT_LEVEL_C, TO_CONFIRM,
                                UNCONFIRMED, VARIABILITY_COLUMNS, DetectionCriteria, DetectionResult, LightCurves,
                                detect)
from ..domain.periods import CurvePlot, PeriodResult, PeriodSearch, search_period
from ..domain.settings import Settings
from ..domain.vsx import (DETECTED, KNOWN, KNOWN_COLUMNS, NEW, KnownVariable, StarDetection, by_star, identification_text,
                          identify, known_variable_rows)
from .catalog import STARS_REL
from .differential import LIGHTCURVES_REL, load_lightcurves
from .differential import MANIFEST_REL as DIFFERENTIAL_MANIFEST_REL
from .ports import ArtifactStore, LightCurvePlotter, Progress, ProvenanceRecorder
from .vsx import KnownVariables, load_known_variables

log = logging.getLogger("varstar")

VARIABILITY_REL = "results/variability.parquet"
CANDIDATES_REL = "results/candidates.csv"
SUMMARY_REL = "results/detect.json"
KNOWN_REL = "results/known_variables.csv"
FOLDED_DIR = "results/folded"
MANIFEST_REL = "manifests/detect.json"
REQUIRED = ("source_id", "filter", "session", "level", "bjd_tdb", "jd_utc", "mag", "mag_err", "g", "bp_rp",
            "contaminated", "contamination_zone", "saturated", "edge", "bad_pixel", "amp_glow", "trail")
CANDIDATE_COLUMNS = ("source_id", "ra", "dec", "g", "bp_rp", "status", "identification", "vsx_name", "vsx_type",
                     "vsx_period", "vsx_amplitude", "vsx_band", "period_days", "period_fap", "period_significant",
                     "period_warnings", "figure", "reason", "confirmations", "doubts", "filter",
                     "n_points", "n_nights", "levels", "mag_median", "scatter", "expected_err", "envelope", "excess",
                     "spread", "spread_envelope", "spread_excess",
                     "chi2_red", "inv_eta", "stetson_j", "stetson_pairs", "amp_intra", "amp_inter",
                     "contaminated_fraction")
STATUS_ORDER = {CANDIDATE: 0, TO_CONFIRM: 1}


def _silent(_: str) -> None:
    pass


def fingerprint(differential_fp: str | None, criteria: DetectionCriteria, known: dict[str, Any] | None = None,
                periods: dict[str, Any] | None = None, outside_envelope: frozenset[str] = frozenset()) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": DETECTION_VERSION, "differential": differential_fp, "criteria": criteria.to_dict(),
                         "known": known, "periods": periods,
                         **({"outside_envelope": sorted(outside_envelope)} if outside_envelope else {})},
                        sort_keys=True).encode())
    return h.hexdigest()


def run_detect(cfg: Settings, *, store: ArtifactStore, provenance: ProvenanceRecorder,
               plotter: LightCurvePlotter | None = None, progress: Progress = _silent,
               force: bool = False, outside_envelope: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Step « detect »; returns the summary (``error`` when there is nothing to work on).

    ``plotter``: figures of the candidates (none without it, the periods are still searched).
    ``outside_envelope``: stars that do not make the envelopes (artificial stars of « varstar inject »)."""
    criteria = DetectionCriteria.of(cfg.detection)
    search = PeriodSearch(cfg.detection.ls_fap_max) if cfg.detection.lomb_scargle else None
    known = load_known_variables(store)
    dif_fp = (store.read_json(DIFFERENTIAL_MANIFEST_REL) or {}).get("fingerprint")
    fp = fingerprint(dif_fp, criteria, {**known.to_dict(), "fingerprint": known.fingerprint},
                     {**search.to_dict(), "plots": plotter is not None} if search else None, outside_envelope)
    prev = None if force else store.read_json(MANIFEST_REL)
    if prev and prev.get("fingerprint") == fp and all(store.exists(p) for p in (VARIABILITY_REL, CANDIDATES_REL,
                                                                                    SUMMARY_REL)):
        log.info("Détection de variabilité inchangée, reprise")
        progress("  détection de variabilité inchangée")
        return {**store.read_json(SUMMARY_REL), "skipped": True}

    table = load_lightcurves(store)
    missing = [c for c in REQUIRED if table is not None and c not in table]
    if table is None or not len(table.get("source_id", [])) or missing:
        problem = (f"courbes de lumière absentes ou vides ({LIGHTCURVES_REL} : relancer l'étape « differential »)"
                   if not missing else f"courbes de lumière d'une version antérieure, sans {', '.join(missing)} "
                   f"({LIGHTCURVES_REL} : relancer l'étape « differential »)")
        log.error("Détection de variabilité : %s", problem)
        progress(f"  détection impossible : {problem}")
        return {"error": problem, "filters": {}, "n_candidates": 0, "n_to_confirm": 0, "skipped": False}

    lc = LightCurves.of(table)
    progress(f"  indices de variabilité : {len(lc)}/{lc.n_rows} mesure(s) valide(s), "
             f"{len(set(lc.star.tolist()))} étoile(s) …")
    res = detect(lc, criteria, outside_envelope)
    known_by_star = by_star(known.rows)
    ident = identify(res.rows["source_id"], known_by_star, known.checked)
    res.rows["identification"] = np.array(ident, dtype=object)
    res.rows["vsx_name"] = np.array([known_by_star[s].name if s in known_by_star else "" for s in res.rows["source_id"]],
                                    dtype=object)
    res.rows["vsx_type"] = np.array([known_by_star[s].var_type if s in known_by_star else ""
                                     for s in res.rows["source_id"]], dtype=object)
    store.write_table(VARIABILITY_REL, res.rows)

    targets = sorted({s for s, st in zip(res.rows["source_id"], res.rows["status"]) if st in STATUS_ORDER})
    periods, spectra = _periods(lc, targets, search, progress) if search else ({}, {})
    figures = _figures(lc, res, targets, periods, spectra, known_by_star, plotter, store) if plotter else {}
    rows = candidate_rows(res, _positions(store), known_by_star, periods, figures)
    store.write_csv(CANDIDATES_REL, CANDIDATE_COLUMNS, rows)
    known_rows = _known_rows(table, lc, res, known, criteria)
    store.write_csv(KNOWN_REL, KNOWN_COLUMNS, known_rows)
    vsx_summary = _vsx_summary(known, res, known_rows)
    if not known.checked:
        res.notes.append(f"{known.missing()} : candidates « VSX non consulté » (jamais « nouvelles »)")
    for note in res.notes:
        log.warning("Détection : %s", note)
    for b, f in res.filters.items():
        log.info("Détection %s : %d étoile(s), %d au-dessus de l'enveloppe ; %d candidate(s), %d à confirmer, "
                 "%d sans confirmation", b, f["n_stars"], f.get("n_above", 0), f.get("n_candidate", 0),
                 f.get("n_to_confirm", 0), f.get("n_unconfirmed", 0))

    summary = {"version": DETECTION_VERSION, "settings": criteria.to_dict(), "filters": res.filters,
               "n_measures": res.n_rows, "n_valid": res.n_valid, "n_star_filters": int(len(res.rows["source_id"])),
               "n_candidates": res.count(CANDIDATE), "n_to_confirm": res.count(TO_CONFIRM),
               "n_unconfirmed": res.count(UNCONFIRMED), "to_confirm_reasons": _doubts(res), "notes": res.notes,
               "vsx": vsx_summary,
               "periods": {"settings": search.to_dict() if search else None,
                           "n_searched": len(periods), "n_significant": sum(p.significant for p in periods.values()),
                           "stars": [p.to_dict() for p in periods.values()]},
               "figures": sorted(figures.values()),
               "tables": {"variability": VARIABILITY_REL, "candidates": CANDIDATES_REL, "known_variables": KNOWN_REL},
               "fingerprint": fp}
    store.write_json(SUMMARY_REL, summary)
    store.write_json(MANIFEST_REL, {"fingerprint": fp})
    progress(f"  {summary['n_candidates']} candidate(s), {summary['n_to_confirm']} à confirmer, "
             f"{summary['n_unconfirmed']} sans confirmation → {CANDIDATES_REL}")
    if known.checked:
        progress(f"  VSX : {vsx_summary['n_known_candidates']} connue(s) et {vsx_summary['n_new_candidates']} "
                 f"nouvelle(s) parmi les candidates et à confirmer ; {vsx_summary['n_detected']}/"
                 f"{vsx_summary['n_measured']} variable(s) VSX mesurée(s) ressortent ({vsx_summary['n_expected']} "
                 f"attendue(s), {vsx_summary['n_expected_missed']} manquée(s)) → {KNOWN_REL}")
    if periods:
        progress(f"  périodogrammes : {summary['periods']['n_significant']}/{len(periods)} période(s) "
                 f"significative(s){f' → {FOLDED_DIR}/' if figures else ''}")
    provenance.record("detect", cfg, {"criteria": criteria.to_dict(), "differential": dif_fp,
                                      "n_candidates": summary["n_candidates"], "n_to_confirm": summary["n_to_confirm"],
                                      "n_unconfirmed": summary["n_unconfirmed"], "vsx": known.to_dict(),
                                      "periods": summary["periods"]["settings"]})
    return {**summary, "skipped": False}


def _positions(store: ArtifactStore) -> dict[str, tuple[str, str]]:
    """RA/Dec of the catalogue stars (catalog/stars.csv), by Gaia id; empty when absent."""
    return {r["source_id"]: (r.get("ra", ""), r.get("dec", "")) for r in store.read_csv(STARS_REL) or []}


def _value(v: Any) -> Any:
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else round(float(v), 6)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    return v


def candidate_rows(res: DetectionResult, positions: dict[str, tuple[str, str]],
                   known: dict[str, KnownVariable] | None = None, periods: dict[str, PeriodResult] | None = None,
                   figures: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Rows of candidates.csv: candidates first, then the stars to confirm; strongest excess first (scatter or
    range). The reason ends with the identification (VSX) and the period."""
    known, periods, figures = known or {}, periods or {}, figures or {}
    r = res.rows
    idx = [i for i, s in enumerate(r["status"]) if s in STATUS_ORDER]
    best: dict[str, float] = {}
    for i in idx:
        ex = float(np.nan_to_num(np.fmax(r["excess"][i], r["spread_excess"][i]), nan=-np.inf))
        best[r["source_id"][i]] = max(best.get(r["source_id"][i], -np.inf), ex)
    idx.sort(key=lambda i: (STATUS_ORDER[r["status"][i]], -best[r["source_id"][i]], r["source_id"][i], r["filter"][i]))
    out = []
    for i in idx:
        sid = str(r["source_id"][i])
        ra, dec = positions.get(sid, ("", ""))
        row = {c: _value(r[c][i]) for c in CANDIDATE_COLUMNS if c in VARIABILITY_COLUMNS}
        ident = str(r["identification"][i]) if "identification" in r else ""
        k = known.get(sid)
        p = periods.get(sid)
        reason = row["reason"]
        if ident:
            reason += " ; " + identification_text(ident, k)
        if p is not None:
            reason += " ; " + period_text(p)
        out.append({**row, "ra": ra or None, "dec": dec or None, "identification": ident or None,
                    "vsx_name": k.name if k else None, "vsx_type": k.var_type if k else None,
                    "vsx_period": _value(k.period) if k else None, "vsx_amplitude": _value(k.amplitude) if k else None,
                    "vsx_band": k.band if k else None,
                    "period_days": _value(p.period_days) if p and p.significant else None,
                    "period_fap": float(f"{p.fap:.3g}") if p and np.isfinite(p.fap) else None,
                    "period_significant": p.significant if p else None,
                    "period_warnings": " ; ".join(p.warnings) if p and p.warnings else None,
                    "figure": figures.get(sid), "reason": reason})
    return out


def period_text(p: PeriodResult) -> str:
    """French summary of a periodogram, for the reasons."""
    if not np.isfinite(p.period_days):
        return "pas de périodogramme" + (f" ({p.warnings[0]})" if p.warnings else "")
    if not p.significant:
        return f"pas de période significative (meilleure : {_days(p.period_days)}, fausse alarme {p.fap:.2g})"
    text = f"période {_days(p.period_days)} (fausse alarme {p.fap:.2g})"
    return text + (" — " + " ; ".join(p.warnings) if p.warnings else "")


def _days(period: float) -> str:
    s = f"{period:.5f} j" if period >= 1 else f"{period * 24:.3f} h"
    return s.replace(".", ",")


def _star_curve(lc: LightCurves, sid: str) -> LightCurves:
    return lc.subset(lc.star == sid)


Spectrum = tuple[np.ndarray, np.ndarray]     # frequencies (cycles per day) and Lomb–Scargle power


def _periods(lc: LightCurves, targets: list[str], search: PeriodSearch,
             progress: Progress) -> tuple[dict[str, PeriodResult], dict[str, Spectrum]]:
    """Lomb–Scargle of each target, every filter together (all its valid measures)."""
    if targets:
        progress(f"  périodogrammes de Lomb–Scargle : {len(targets)} étoile(s) …")
    out, spectra = {}, {}
    for sid in targets:
        c = _star_curve(lc, sid)
        res, freq, power = search_period(sid, c.t, c.band, c.night, c.mag, c.err, search)
        out[sid], spectra[sid] = res, (freq, power)
        log.info("Période %s : %s", sid, period_text(res))
    return out, spectra


def _figures(lc: LightCurves, res: DetectionResult, targets: list[str], periods: dict[str, PeriodResult],
             spectra: dict[str, Spectrum], known: dict[str, KnownVariable], plotter: LightCurvePlotter,
             store: ArtifactStore) -> dict[str, str]:
    """One PNG per target: the light curve, folded at its period when significant (with the periodogram)."""
    status = {s: st for s, st in zip(res.rows["source_id"], res.rows["status"]) if st}
    out = {}
    for sid in targets:
        c = _star_curve(lc, sid)
        p = periods.get(sid)
        k = known.get(sid)
        words = {CANDIDATE: "candidate", TO_CONFIRM: "à confirmer"}.get(status.get(sid, ""), "")
        name = f" = {k.label()}" if k else ""
        subtitle = period_text(p) if p else "périodogramme non demandé (detection.lomb_scargle)"
        folded = p is not None and p.significant
        freq, power = spectra.get(sid, (np.empty(0), np.empty(0)))
        plot = CurvePlot(f"Gaia DR3 {sid}{name} — {words}", subtitle, c.t, c.band, c.mag, c.err,
                         p.period_days if folded else np.nan, float(np.min(c.t)) if folded else np.nan, freq, power)
        rel = f"{FOLDED_DIR}/{sid}.png"
        store.write_bytes(rel, plotter.png(plot))
        out[sid] = rel
    return out


def _known_rows(table: dict[str, np.ndarray], lc: LightCurves, res: DetectionResult, known: KnownVariables,
                c: DetectionCriteria) -> list[dict[str, Any]]:
    """Rows of known_variables.csv (empty without the VSX list)."""
    if not known.checked:
        return []
    r = res.rows
    dets: dict[str, list[StarDetection]] = {}
    for i, sid in enumerate(r["source_id"]):
        best = float(np.fmax(r["excess"][i], r["spread_excess"][i]))
        threshold = float(r["spread_envelope"][i] + c.n_sigma * r["spread_width"][i])
        dets.setdefault(str(sid), []).append(StarDetection(str(r["filter"][i]), int(r["n_points"][i]),
                                                           str(r["status"][i]), best, threshold, float(r["g"][i])))
    all_ids, all_counts = np.unique(np.asarray(table["source_id"]).astype(str), return_counts=True)
    valid_ids, valid_counts = np.unique(lc.star, return_counts=True)
    valid = dict(zip(valid_ids.tolist(), valid_counts.tolist()))
    measures = {sid: (int(n), int(valid.get(sid, 0))) for sid, n in zip(all_ids.tolist(), all_counts.tolist())}
    span = float(np.max(lc.t) - np.min(lc.t)) if len(lc) else float("nan")
    return known_variable_rows(known.rows, dets, measures, span, c.min_points)


def _vsx_summary(known: KnownVariables, res: DetectionResult, known_rows: list[dict[str, Any]]) -> dict[str, Any]:
    r = res.rows
    targets = {str(s): str(i) for s, st, i in zip(r["source_id"], r["status"], r["identification"])
               if st in STATUS_ORDER}
    measured = [k for k in known_rows if k["n_measures"]]
    expected = [k for k in measured if k["expected"]]
    return {**known.to_dict(), "note": known.note(),
            "n_known_candidates": sum(1 for i in targets.values() if i == KNOWN),
            "n_new_candidates": sum(1 for i in targets.values() if i == NEW),
            "n_measured": len({k["source_id"] for k in measured}),
            "n_detected": len({k["source_id"] for k in measured if k["outcome"] == DETECTED}),
            "n_expected": len({k["source_id"] for k in expected}),
            "n_expected_missed": len({k["source_id"] for k in expected if k["outcome"] != DETECTED}),
            "outcomes": {o: sum(1 for k in known_rows if k["outcome"] == o)
                         for o in sorted({k["outcome"] for k in known_rows})}}


def _doubts(res: DetectionResult) -> dict[str, int]:
    """Stars to confirm by doubt (contamination, level C)."""
    out: dict[str, set[str]] = {DOUBT_CONTAMINATION: set(), DOUBT_LEVEL_C: set()}
    for sid, st, doubts in zip(res.rows["source_id"], res.rows["status"], res.rows["doubts"]):
        for d in str(doubts).split(";") if st == TO_CONFIRM and doubts else []:
            out[d].add(sid)
    return {k: len(v) for k, v in out.items()}


def load_variability(store: ArtifactStore) -> dict[str, np.ndarray] | None:
    """results/variability.parquet, for the report (None when absent)."""
    return store.read_table(VARIABILITY_REL)
