"""Use case « differential » (SPEC §4.8): differential magnitudes, one filter at a time.

Input: photometry/raw_measurements.parquet (every group measured so far). The comparison ensemble
and the zero points (per frame and per segment, ``domain.differential``) are fitted on every night
of a filter at once: the step is computed again as a whole when the measures or its settings
change (well under a second for a night), there is no cache per group.

Outputs:
- photometry/lightcurves.parquet: every measure of the kept frames (targets with flags included),
  with the differential magnitude and its error, the zero points, ``comparison``;
- photometry/differential.json: summary per filter (ensemble, iterations, zero points per frame and
  per segment, rejected frames, scatter by magnitude);
- qa.json / qa.md: check D1 (frames rejected: zero point drop, too few comparison stars).

Known variables (VSX, catalog/vsx.csv, issue #24) are excluded from the ensemble: ``exclude`` is given by
``application.pipeline``. Without the VSX list, ``exclude_note`` says why and the summary repeats it; a variable
that varies in the data leaves the ensemble anyway through its abnormal scatter.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from typing import Any, Iterable

import numpy as np

from ..domain.differential import (DIFFERENTIAL_VERSION, ERROR_FLOOR_MAG, EnsembleResult, EnsembleSettings, FilterMeasures,
                                   scatter_by_magnitude, solve_filter)
from ..domain.photometry import FLAGS
from ..domain.qa.differential import differential_checks, rejected_rows
from ..domain.settings import Settings
from .check import load_report, log_items, save_report
from .photometry import MEASUREMENTS_REL
from .photometry import SUMMARY_REL as PHOTOMETRY_SUMMARY_REL
from .photometry import load_measurements
from .ports import ArtifactStore, Progress, ProvenanceRecorder, QAReport

log = logging.getLogger("varstar")

LIGHTCURVES_REL = "photometry/lightcurves.parquet"
SUMMARY_REL = "photometry/differential.json"
MANIFEST_REL = "manifests/differential.json"
VSX_NOTE = ("variables connues VSX non exclues de l'ensemble (aucune liste fournie) ; une variable qui varie "
            "dans les données en sort par sa dispersion anormale")
SCATTER_BINS_G = [6.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0]

KEPT_COLUMNS = ("group", "session", "filter", "level", "segment_id", "raw", "calibrated", "date_obs", "exptime",
                "jd_utc", "bjd_tdb", "airmass", "fwhm_px", "source_id", "g", "bp_rp", "x", "y", "snr")
COLUMNS = (*KEPT_COLUMNS, "mag_inst", "mag_inst_err", "mag", "mag_err", "zp", "zp_err", "zp_segment",
           "comparison", *FLAGS, "contamination_zone", "trail_zone", "flagged")


def _silent(_: str) -> None:
    pass


def fingerprint(groups: dict[str, Any], settings: EnsembleSettings, exclude: list[str], note: str = "") -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": DIFFERENTIAL_VERSION, "groups": groups, "settings": settings.to_dict(),
                         "exclude": exclude, **({"note": note} if note else {})}, sort_keys=True,
                        default=str).encode())
    return h.hexdigest()


def run_differential(cfg: Settings, *, store: ArtifactStore, provenance: ProvenanceRecorder, qa_report: QAReport,
                     exclude: Iterable[str] = (), exclude_note: str | None = None, progress: Progress = _silent,
                     force: bool = False, now: dt.datetime | None = None) -> dict[str, Any]:
    """Step « differential »; returns the summary (``error`` when there is nothing to work on).

    ``exclude``: Gaia ids of the known variables (VSX), never comparison stars; ``exclude_note``: why the list is
    missing or incomplete (default: a note when ``exclude`` is empty)."""
    settings = EnsembleSettings.of(cfg.differential, cfg.photometry.min_snr, cfg.quality.zp_drop_max_mag)
    exclude = sorted(set(map(str, exclude)))
    note = exclude_note if exclude_note is not None else ("" if exclude else VSX_NOTE)
    pho = store.read_json(PHOTOMETRY_SUMMARY_REL) or {}
    groups_fp = {k: g.get("fingerprint") for k, g in (pho.get("groups") or {}).items()}
    fp = fingerprint(groups_fp, settings, exclude, note)
    prev = None if force else store.read_json(MANIFEST_REL)
    if prev and prev.get("fingerprint") == fp and store.exists(LIGHTCURVES_REL) and store.exists(SUMMARY_REL):
        log.info("Photométrie différentielle inchangée, reprise")
        progress("  photométrie différentielle inchangée")
        return {**store.read_json(SUMMARY_REL), "skipped": True}

    table = load_measurements(store)
    missing = [c for c in (*FLAGS, "trail_zone") if table is not None and c not in table]
    if table is None or not len(table.get("source_id", [])) or missing:
        problem = (f"mesures absentes ({MEASUREMENTS_REL} : relancer l'étape « photometry »)" if not missing else
                   f"mesures d'une version antérieure, sans {', '.join(missing)} ({MEASUREMENTS_REL} : relancer "
                   "l'étape « photometry »)")
        log.error("Photométrie différentielle : %s", problem)
        progress(f"  photométrie différentielle impossible : {problem}")
        return {"error": problem, "filters": {}, "n_measures": 0, "skipped": False}

    labels = {k: g.get("label", k) for k, g in (pho.get("groups") or {}).items()}
    filters = sorted({str(f) for f in table["filter"]})
    parts: list[dict[str, np.ndarray]] = []
    per_filter: dict[str, dict[str, Any]] = {}
    frames_all: list[dict[str, Any]] = []
    for filt in filters:
        sel = np.asarray(table["filter"]).astype(str) == filt
        cols = {c: np.asarray(v)[sel] for c, v in table.items()}
        n_frames = len(set(cols["calibrated"].tolist()))
        progress(f"  différentiel {filt} : {n_frames} image(s), {len(set(cols['source_id'].tolist()))} étoile(s) …")
        res = solve_filter(FilterMeasures.of(cols, settings.min_snr), settings, exclude)
        parts.append(_rows(cols, res))
        raw_of = dict(zip(cols["calibrated"].tolist(), cols["raw"].tolist()))
        frames = [{**f.to_dict(), "raw": raw_of.get(name)} for name, f in res.frames.items()]
        frames_all += frames
        per_filter[filt] = _filter_summary(cols, res, frames)
        for name, f in res.rejected.items():
            log.warning("Différentiel %s : image rejetée %s (%s)", filt, raw_of.get(name, name), f.reason)
        for note in res.notes:
            log.info("Différentiel %s : %s", filt, note)
        log.info("Différentiel %s : %d étoiles de comparaison (%d retirées pour dispersion anormale), %d/%d images "
                 "gardées", filt, len(res.comparison_stars), len(res.removed), n_frames - len(res.rejected), n_frames)

    out = {c: np.concatenate([p[c] for p in parts]) for c in COLUMNS}
    store.write_table(LIGHTCURVES_REL, out)
    items = differential_checks(frames_all, labels)
    rows = rejected_rows(frames_all, labels)
    rep = load_report(store)
    rep["differential"] = [i.to_dict() for i in items]
    rep.setdefault("tables", {})["differential_rejected"] = rows
    save_report(store, rep, qa_report, now)
    log_items(items)
    if note:
        log.warning("Photométrie différentielle : %s", note)
        progress(f"  {note}")
    excluded = {f: r["n_known_excluded"] for f, r in per_filter.items()}
    if exclude:
        log.info("Photométrie différentielle : variables connues VSX écartées de l'ensemble : %s",
                 ", ".join(f"{f} {n}" for f, n in excluded.items()))

    n_rejected = sum(f["n_rejected"] for f in per_filter.values())
    summary = {"version": DIFFERENTIAL_VERSION, "settings": settings.to_dict(), "scale": (
        "instrumentale : point zéro médian des images de chaque filtre = 0 (pas de calage sur Gaia G)"),
        "error_floor_mag": ERROR_FLOOR_MAG, "known_variables": {"excluded": exclude, "n_excluded": excluded, "note": note},
        "filters": per_filter, "n_measures": int(len(out["source_id"])),
        "n_frames": sum(f["n_frames"] for f in per_filter.values()), "n_rejected": n_rejected,
        "rejected": rows, "table": LIGHTCURVES_REL, "qa": [i.to_dict() for i in items], "fingerprint": fp}
    store.write_json(SUMMARY_REL, summary)
    store.write_json(MANIFEST_REL, {"fingerprint": fp})
    progress(f"  {summary['n_measures']} mesure(s), {summary['n_frames'] - n_rejected}/{summary['n_frames']} "
             f"image(s) gardée(s) → {LIGHTCURVES_REL}")
    provenance.record("differential", cfg, {
        "settings": settings.to_dict(), "photometry_groups": groups_fp, "known_variables_excluded": exclude,
        "filters": {k: {"n_comparisons": f["n_comparisons"], "n_removed": f["n_removed"],
                        "n_rejected": f["n_rejected"], "segments": f["segments"]} for k, f in per_filter.items()},
        "rejected": {r["raw"]: r["reason"] for r in rows}})
    return {**summary, "skipped": False}


def _rows(cols: dict[str, np.ndarray], res: EnsembleResult) -> dict[str, np.ndarray]:
    """Rows of lightcurves.parquet for the kept frames of one filter."""
    k = res.kept
    seg_zp = {name: s.zp for name, s in res.segments.items()}
    out = {c: cols[c][k] for c in KEPT_COLUMNS}
    out.update(mag_inst=np.asarray(cols["mag"], float)[k], mag_inst_err=np.asarray(cols["mag_err"], float)[k],
               mag=res.mag_diff[k], mag_err=res.mag_diff_err[k], zp=res.zp[k], zp_err=res.zp_err[k],
               zp_segment=np.array([seg_zp[str(s)] for s in cols["segment_id"][k]], float),
               comparison=res.comparison[k], contamination_zone=cols["contamination_zone"][k],
               trail_zone=cols["trail_zone"][k],
               flagged=np.asarray(cols["flagged"], bool)[k])
    for f in FLAGS:
        out[f] = np.asarray(cols[f], bool)[k]
    return out


def _filter_summary(cols: dict[str, np.ndarray], res: EnsembleResult, frames: list[dict[str, Any]]) -> dict[str, Any]:
    comp = np.isin(cols["source_id"].astype(str), res.comparison_stars) & res.kept
    ok = [f for f in frames if f["status"] == "ok"]
    zps = [f["zp"] for f in ok if f["zp"] is not None]
    return {"n_frames": len(frames), "n_rejected": len(frames) - len(ok),
            "n_stars": len(set(cols["source_id"].tolist())), "n_comparisons": len(res.comparison_stars),
            "n_removed": len(res.removed), "removed": res.removed, "iterations": res.iterations,
            "n_known_excluded": len(res.excluded),
            "zp_range": [min(zps), max(zps)] if zps else None,
            "n_comparisons_per_frame": [min(f["n_comparisons"] for f in ok), max(f["n_comparisons"] for f in ok)]
            if ok else None,
            "segments": {k: s.to_dict() for k, s in res.segments.items()},
            "frames": {f["raw"] or f["frame"]: {c: v for c, v in f.items() if c not in ("raw",)} for f in frames},
            "scatter_comparisons_by_g": scatter_by_magnitude(cols["g"][comp], cols["source_id"][comp].astype(str),
                                                             res.mag_diff[comp], res.mag_diff_err[comp],
                                                             SCATTER_BINS_G),
            "notes": res.notes}


def load_lightcurves(store: ArtifactStore) -> dict[str, np.ndarray] | None:
    """photometry/lightcurves.parquet, for the « detect » step (None when absent)."""
    return store.read_table(LIGHTCURVES_REL)
