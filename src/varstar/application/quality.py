"""Use case « quality » (SPEC §4.5): measure each calibrated image, set the bad ones aside (P6).

Measures (stars, FWHM, ellipticity, background) are cached per group: a group whose calibration
and measuring settings are unchanged is not measured again (manifest per group). The decisions
are cheap: they are made again at every run, from the current settings and astrometry (an image
without WCS cannot be measured by the photometry anyway). Results: quality/<group>.json.

Satellite and aircraft trails (issue #29) are searched next, on every kept frame, against its kept
neighbours of the same group and segment (``TrailDetector``). They never set a frame
aside: they are kept per frame (``trail_search``) for the photometry, which flags the measures they
touch, and counted in P6. Their cache is keyed on the calibration, the WCS, the kept frames and the
search settings.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from typing import Any

from ..domain.astrometry import WcsSolution
from ..domain.plan import MastersPlan
from ..domain.qa.model import QAItem
from ..domain.qa.quality import quality_checks, rejected_rows
from ..domain.quality import (QUALITY_VERSION, ImageMeasure, MeasureSettings, group_summary, judge_group,
                              with_trails)
from ..domain.settings import Settings
from ..domain.trails import TRAILS_VERSION, TrailJob, TrailSearch, TrailSettings, pick_neighbours
from .astrometry import load_solutions
from .calibrate import manifest_rel as calibrate_manifest_rel
from .check import load_report, log_items, save_report
from .ports import ArtifactStore, ImageMeasurer, Progress, ProvenanceRecorder, QAReport, TrailDetector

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


def trails_fingerprint(calibration_fp: str, frames: dict[str, Any], settings: TrailSettings, detector: str) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": TRAILS_VERSION, "calibration": calibration_fp, "detector": detector,
                         "settings": settings.to_dict(), "frames": frames}, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _seconds(iso: str | None) -> float:
    try:
        return dt.datetime.fromisoformat(iso).timestamp() if iso else 0.0
    except ValueError:
        return 0.0


def run_quality(plan: MastersPlan, keys: list[str], cfg: Settings, *, measurer: ImageMeasurer,
                store: ArtifactStore, trails: TrailDetector | None = None, provenance: ProvenanceRecorder, qa_report: QAReport,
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

    for t in todo.values():
        t["measures"] = {raw: t["cached"][raw] if t["cached"] and raw in t["cached"] else measured.get(
            out, ImageMeasure.failed("image non mesurée")) for raw, out in t["outputs"].items()}
        images = {}
        for raw, out in t["outputs"].items():
            sol = t["solutions"].get(raw, {})
            images[raw] = {"raw": raw, "calibrated": out, "time": sol.get("time"), "solved": bool(sol.get("ok")),
                           "segment_id": sol.get("segment_id"), "scale_arcsec": sol.get("scale_arcsec"),
                           "measure": t["measures"][raw]}
        t["judged"] = judge_group(images, q)
    # Trails on the kept frames only (the ones the photometry measures), against kept neighbours: a blurred,
    # cloudy or elongated frame is a poor reference and its residual is full of star rings.
    trail_settings = TrailSettings.of(q)
    searches = _search_trails(todo, trail_settings, trails, store, progress, force) if q.trails else {}

    results: dict[str, dict[str, Any]] = {}
    for key, t in todo.items():
        g = t["group"]
        judged = with_trails(t["judged"], {raw: s.to_dict() for raw, s in searches.get(key, {}).items()})
        res = {"group": key, "label": g.display, "fingerprint": t["fingerprint"], "measurer": measurer.name(),
               "settings": settings.to_dict(), "trails": {"searched": bool(q.trails and trails is not None),
                                                          "detector": trails.name() if trails else None,
                                                          "settings": trail_settings.to_dict()},
               **judged, "skipped": t["cached"] is not None}
        store.write_json(quality_rel(key), {k: v for k, v in res.items() if k != "skipped"})
        store.write_json(manifest_rel(key), {"fingerprint": t["fingerprint"],
                                             "trails_fingerprint": t.get("trails_fingerprint")})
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
        "trails": {"detector": trails.name() if trails and q.trails else None,
                   "settings": TrailSettings.of(q).to_dict() if q.trails else None},
        "images": {row["calibrated"]: {"status": row["status"], "fwhm_px": row["fwhm_px"],
                                       "reasons": row["reasons"],
                                       "trails": len((row.get("trail_search") or {}).get("trails") or [])}
                   for r in results.values() for row in r["images"].values()},
        "errors": errors})
    return {"measurer": measurer.name(), "groups": results, "rows": rows, "rejected": rejected, "errors": errors,
            "n_images": sum(r["n"] for r in results.values()),
            "n_ok": sum(r["n_ok"] for r in results.values()),
            "n_rejected": sum(r["n_rejected"] for r in results.values()),
            "n_unsolved": sum(r["n_unsolved"] for r in results.values()),
            "n_trail_images": sum(r["n_trail_images"] for r in results.values()),
            "qa": [i.to_dict() for i in items]}


def _search_trails(todo: dict[str, dict[str, Any]], s: TrailSettings, detector: TrailDetector | None,
                   store: ArtifactStore, progress: Progress, force: bool) -> dict[str, dict[str, TrailSearch]]:
    """Trail search of every kept frame (status ``ok``: solved, measured, not rejected): raw path →
    ``TrailSearch``, per group.

    The neighbours are the ``s.neighbours`` frames closest in time within the same group and segment
    (whole-pixel shift by the WCS, in the domain). A frame alone in its segment is not searched (noted).
    """
    if detector is None:
        log.warning("Traînées non cherchées : détecteur non configuré")
        return {}
    out: dict[str, dict[str, TrailSearch]] = {}
    jobs: dict[str, tuple[str, str]] = {}
    pending: list[TrailJob] = []
    for key, t in todo.items():
        rows = t["judged"]["images"]
        frames = {raw: sol for raw, sol in t["solutions"].items()
                  if raw in rows and rows[raw]["status"] == "ok" and sol.get("wcs")}
        fp = trails_fingerprint(t["fingerprint"], {raw: {"wcs": sol["wcs"], "segment": sol.get("segment_id"),
                                                         "time": sol.get("time")} for raw, sol in sorted(frames.items())},
                                s, detector.name())
        t["trails_fingerprint"] = fp
        prev = None if force else store.read_json(manifest_rel(key))
        stored = store.read_json(quality_rel(key)) if prev and prev.get("trails_fingerprint") == fp else None
        if stored:
            prev_rows = stored.get("images", {})
            if all(prev_rows.get(raw, {}).get("trail_search") is not None for raw in frames):
                out[key] = {raw: TrailSearch.from_dict(prev_rows[raw]["trail_search"]) for raw in frames}
                log.info("Traînées %s inchangées, reprises", key)
                continue
        out[key] = {}
        order = [(raw, _seconds(sol.get("time")), sol.get("segment_id")) for raw, sol in sorted(frames.items())]
        for raw, sol in sorted(frames.items()):
            near = pick_neighbours(order, raw, s.neighbours)
            if not near:
                out[key][raw] = TrailSearch(notes=("seule image de son segment : traînées non cherchées",))
                continue
            job = TrailJob(t["outputs"][raw], WcsSolution.from_dict(sol["wcs"]),
                           tuple((t["outputs"][n], WcsSolution.from_dict(frames[n]["wcs"])) for n in near))
            jobs[job.calibrated] = (key, raw)
            pending.append(job)
    if pending:
        progress(f"  traînées de satellites et d'avions sur {len(pending)} image(s) …")
        found = detector.detect(pending, s, progress)
        for cal, (key, raw) in jobs.items():
            out[key][raw] = found.get(cal, TrailSearch.failed("image non examinée"))
    for key, per in out.items():
        for raw, r in per.items():
            if r.error:
                log.warning("Traînées %s : %s (%s)", key, r.error, raw)
            elif r.trails:
                log.info("Traînées %s : %d sur %s", key, len(r.trails), raw)
    return out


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
