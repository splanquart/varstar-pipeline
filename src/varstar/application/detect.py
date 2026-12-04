"""Use case « detect » (SPEC §4.9), first part: variability indices, envelope and candidates.

Input: photometry/lightcurves.parquet (step « differential »). The indices and the decisions are in
``domain.detection`` (DECISIONS D25). The whole table is processed again when the light curves or the
settings change (well under a second for a night), there is no cache per group.

Outputs:
- results/variability.parquet: one row per star and filter with at least ``detection.min_points``
  valid measures, every index, the envelope and the status of the star;
- results/candidates.csv: the stars with status ``candidate`` or ``to_confirm``, one row per filter,
  with RA/Dec from catalog/stars.csv and the reason in French;
- results/detect.json: settings, envelope of each filter (sample), counts, notes.

The VSX cross-match and the Lomb–Scargle periodogram come with issue #24.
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
from ..domain.settings import Settings
from .catalog import STARS_REL
from .differential import LIGHTCURVES_REL, load_lightcurves
from .differential import MANIFEST_REL as DIFFERENTIAL_MANIFEST_REL
from .ports import ArtifactStore, Progress, ProvenanceRecorder

log = logging.getLogger("varstar")

VARIABILITY_REL = "results/variability.parquet"
CANDIDATES_REL = "results/candidates.csv"
SUMMARY_REL = "results/detect.json"
MANIFEST_REL = "manifests/detect.json"
REQUIRED = ("source_id", "filter", "session", "level", "bjd_tdb", "jd_utc", "mag", "mag_err", "g", "bp_rp",
            "contaminated", "contamination_zone", "saturated", "edge", "bad_pixel", "amp_glow", "trail")
CANDIDATE_COLUMNS = ("source_id", "ra", "dec", "g", "bp_rp", "status", "reason", "confirmations", "doubts", "filter",
                     "n_points", "n_nights", "levels", "mag_median", "scatter", "expected_err", "envelope", "excess",
                     "spread", "spread_envelope", "spread_excess",
                     "chi2_red", "inv_eta", "stetson_j", "stetson_pairs", "amp_intra", "amp_inter",
                     "contaminated_fraction")
STATUS_ORDER = {CANDIDATE: 0, TO_CONFIRM: 1}


def _silent(_: str) -> None:
    pass


def fingerprint(differential_fp: str | None, criteria: DetectionCriteria) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": DETECTION_VERSION, "differential": differential_fp, "criteria": criteria.to_dict()},
                        sort_keys=True).encode())
    return h.hexdigest()


def run_detect(cfg: Settings, *, store: ArtifactStore, provenance: ProvenanceRecorder, progress: Progress = _silent,
               force: bool = False) -> dict[str, Any]:
    """Step « detect » (indices and candidates); returns the summary (``error`` when there is nothing to work on)."""
    criteria = DetectionCriteria.of(cfg.detection)
    dif_fp = (store.read_json(DIFFERENTIAL_MANIFEST_REL) or {}).get("fingerprint")
    fp = fingerprint(dif_fp, criteria)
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
    res = detect(lc, criteria)
    store.write_table(VARIABILITY_REL, res.rows)
    rows = candidate_rows(res, _positions(store))
    store.write_csv(CANDIDATES_REL, CANDIDATE_COLUMNS, rows)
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
               "tables": {"variability": VARIABILITY_REL, "candidates": CANDIDATES_REL},
               "pending": "croisement VSX et périodogramme de Lomb–Scargle : issue #24", "fingerprint": fp}
    store.write_json(SUMMARY_REL, summary)
    store.write_json(MANIFEST_REL, {"fingerprint": fp})
    progress(f"  {summary['n_candidates']} candidate(s), {summary['n_to_confirm']} à confirmer, "
             f"{summary['n_unconfirmed']} sans confirmation → {CANDIDATES_REL}")
    provenance.record("detect", cfg, {"criteria": criteria.to_dict(), "differential": dif_fp,
                                      "n_candidates": summary["n_candidates"], "n_to_confirm": summary["n_to_confirm"],
                                      "n_unconfirmed": summary["n_unconfirmed"]})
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


def candidate_rows(res: DetectionResult, positions: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    """Rows of candidates.csv: candidates first, then the stars to confirm; strongest excess first (scatter or
    range)."""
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
        out.append({**row, "ra": ra or None, "dec": dec or None})
    return out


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
