"""Use case « quality » (SPEC §4.5): measure each calibrated image, set the bad ones aside (P6).

Measures (stars, FWHM, ellipticity, background) are cached per group: a group whose calibration
and measuring settings are unchanged is not measured again (manifest per group). The decisions
are cheap: they are made again at every run, from the current settings and astrometry (an image
without WCS cannot be measured by the photometry anyway). Results: quality/<group>.json.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from typing import Any

from ..domain.plan import MastersPlan
from ..domain.qa.model import QAItem
from ..domain.qa.quality import quality_checks, rejected_rows
from ..domain.quality import QUALITY_VERSION, ImageMeasure, MeasureSettings, group_summary, judge_group
from ..domain.settings import Settings
from .astrometry import load_solutions
from .calibrate import manifest_rel as calibrate_manifest_rel
from .check import load_report, log_items, save_report
from .ports import ArtifactStore, ImageMeasurer, Progress, ProvenanceRecorder, QAReport

log = logging.getLogger("varstar")


def _silent(_: str) -> None:
    pass


def manifest_rel(key: str) -> str:
    return f"manifests/quality/{key}.json"


def quality_rel(key: str) -> str:
    return f"quality/{key}.json"


def measure_fingerprint(calibration_fp: str, settings: MeasureSettings, measurer: str) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": QUALITY_VERSION, "calibration": calibration_fp, "measurer": measurer,
                         "settings": settings.to_dict()}, sort_keys=True, default=str).encode())
    return h.hexdigest()


def run_quality(plan: MastersPlan, keys: list[str], cfg: Settings, *, measurer: ImageMeasurer,
                store: ArtifactStore, provenance: ProvenanceRecorder, qa_report: QAReport,
                saturation_adu: float | None = None, progress: Progress = _silent, force: bool = False,
                now: dt.datetime | None = None) -> dict[str, Any]:
    """Step « quality » for the calibrated and solved groups ``keys``; returns per-group results and errors."""
    q = cfg.quality
    settings = MeasureSettings.of(q, saturation_adu)
    errors: dict[str, str] = {}
    todo: dict[str, dict[str, Any]] = {}
    for key in keys:
        group = plan.groups.get(key)
        cal = store.read_json(calibrate_manifest_rel(key))
        if group is None or cal is None:
            errors[key] = "images calibrées absentes (relancer l'étape « calibrate »)"
            continue
        solutions = load_solutions(store, key)
        if solutions is None:
            errors[key] = "astrométrie absente (relancer l'étape « astrometry »)"
            continue
        fp = measure_fingerprint(cal["fingerprint"], settings, measurer.name())
        prev = None if force else store.read_json(manifest_rel(key))
        stored = store.read_json(quality_rel(key))
        cached = None
        if prev and prev.get("fingerprint") == fp and stored:
            cached = {raw: ImageMeasure.from_dict(row) for raw, row in stored["images"].items()}
        todo[key] = {"group": group, "outputs": cal["outputs"], "solutions": solutions["images"],
                     "fingerprint": fp, "cached": cached}

    pending = [k for k, t in todo.items() if t["cached"] is None]
    measured: dict[str, ImageMeasure] = {}
    if pending:
        paths = [out for k in pending for out in todo[k]["outputs"].values()]
        progress(f"  qualité de {len(paths)} image(s) ({len(pending)} groupe(s)) …")
        measured = measurer.measure(paths, settings, progress)
    for key in todo:
        if key not in pending:
            log.info("Mesures de qualité %s inchangées, reprises", key)

    results: dict[str, dict[str, Any]] = {}
    for key, t in todo.items():
        g = t["group"]
        images = {}
        for raw, out in t["outputs"].items():
            sol = t["solutions"].get(raw, {})
            m = t["cached"][raw] if t["cached"] and raw in t["cached"] else measured.get(
                out, ImageMeasure.failed("image non mesurée"))
            images[raw] = {"raw": raw, "calibrated": out, "time": sol.get("time"), "solved": bool(sol.get("ok")),
                           "segment_id": sol.get("segment_id"), "scale_arcsec": sol.get("scale_arcsec"),
                           "measure": m}
        judged = judge_group(images, q)
        res = {"group": key, "label": g.display, "fingerprint": t["fingerprint"], "measurer": measurer.name(),
               "settings": settings.to_dict(), **judged, "skipped": t["cached"] is not None}
        store.write_json(quality_rel(key), {k: v for k, v in res.items() if k != "skipped"})
        store.write_json(manifest_rel(key), {"fingerprint": t["fingerprint"]})
        results[key] = res

    # P6 over every group measured so far (a run on one session keeps the findings of the others).
    every = dict(results)
    for key in plan.groups:
        if key not in every and (stored := store.read_json(quality_rel(key))):
            every[key] = stored
    groups_qa = [{"key": k, "label": r["label"], "judged": r} for k, r in sorted(every.items())]
    items = quality_checks(groups_qa)
    rows = [group_summary(k, r["label"], r) for k, r in sorted(every.items())]
    rejected = rejected_rows(groups_qa)
    _record(store, qa_report, items, rows, rejected, now)
    log_items(items)

    provenance.record("quality", cfg, {
        "measurer": measurer.name(), "settings": settings.to_dict(),
        "images": {row["calibrated"]: {"status": row["status"], "fwhm_px": row["fwhm_px"],
                                       "reasons": row["reasons"]}
                   for r in results.values() for row in r["images"].values()},
        "errors": errors})
    return {"measurer": measurer.name(), "groups": results, "rows": rows, "rejected": rejected, "errors": errors,
            "n_images": sum(r["n"] for r in results.values()),
            "n_ok": sum(r["n_ok"] for r in results.values()),
            "n_rejected": sum(r["n_rejected"] for r in results.values()),
            "n_unsolved": sum(r["n_unsolved"] for r in results.values()),
            "qa": [i.to_dict() for i in items]}


def _record(store: ArtifactStore, renderer: QAReport, items: list[QAItem], rows: list[dict[str, Any]],
            rejected: list[dict[str, Any]], now: dt.datetime | None) -> None:
    """Replace the quality findings and tables in qa.json (they cover every measured group)."""
    rep = load_report(store)
    rep["quality"] = [i.to_dict() for i in items]
    rep.setdefault("tables", {})["quality"] = rows
    rep["tables"]["quality_rejected"] = rejected
    save_report(store, rep, renderer, now)


def load_quality(store: ArtifactStore, key: str) -> dict[str, Any] | None:
    """Quality of a group (quality/<key>.json), for the photometry: status and FWHM of each image."""
    return store.read_json(quality_rel(key))
