"""Use case « photometry » (SPEC §4.7): forced aperture photometry of every catalogue star on every kept frame.

Inputs: the stars of the « catalog » step (positions at the epoch of the observations, neighbours),
the WCS of each frame (« astrometry »), its status and FWHM (« quality »), the masks of its group
(« masters ») and the detected effective gain (inventory). Frames set aside by the quality step, or
without WCS (A1), are not measured: the reason is kept in photometry/photometry.json.

Outputs:
- photometry/groups/<group>.parquet: the measures of one group (cache: a group whose frames, WCS,
  FWHM, catalogue and settings are unchanged is not measured again);
- photometry/raw_measurements.parquet: every group measured so far, one row per (frame, star);
- photometry/photometry.json: summary per group (frames measured or excluded, flags, site used for the time).

Trails (issue #29): a measure is flagged ``trail`` when its aperture (``trail_zone`` = ``aperture``) or only
its sky annulus (``annulus``) comes within the half-width of a trail found by the quality step, plus
``quality.trail_margin_fwhm`` × the FWHM of the frame.

Time (issue #21): ``jd_utc`` of the mid-exposure, and ``bjd_tdb`` of each star (``domain.timing``); the
``BarycentricClock`` gives the TDB and the observer position once per frame. The site comes from the header,
else from ``site`` in the configuration, else the geocentre, with a warning.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

import numpy as np

from ..domain.astrometry import WcsSolution
from ..domain.model import Frame, Inventory, SensorInfo
from ..domain.photometry import (FLAGS, PHOTOMETRY_VERSION, ApertureSettings, FrameJob, FramePhotometry,
                                 Neighbours, contamination_in_frame, flag_counts, measure_columns, place_stars)
from ..domain.plan import GroupPlan, MastersPlan
from ..domain.settings import Settings
from ..domain.timing import (CONFIG, GEOCENTRE, GEOCENTRE_MAX_ERROR_MS, SITE_SOURCES, TIME_VERSION, Epoch,
                             ObserverState, Site, bjd_tdb, frame_site, julian_date, mid_exposure)
from ..domain.trails import Trail, trail_zones
from .astrometry import load_solutions
from .calibrate import manifest_rel as calibrate_manifest_rel
from .catalog import SUMMARY_REL as CATALOG_SUMMARY_REL
from .catalog import load_catalog
from .ports import ArtifactStore, BarycentricClock, Photometer, Progress, ProvenanceRecorder
from .quality import load_quality

log = logging.getLogger("varstar")

MEASUREMENTS_REL = "photometry/raw_measurements.parquet"
SUMMARY_REL = "photometry/photometry.json"

FRAME_COLUMNS = ("group", "session", "filter", "level", "segment_id", "raw", "calibrated", "date_obs", "exptime",
                 "jd_utc", "airmass", "fwhm_px", "gain_e_per_adu")
STAR_COLUMNS = ("source_id", "g", "bp_rp", "bjd_tdb")


def _silent(_: str) -> None:
    pass


def group_table_rel(key: str) -> str:
    return f"photometry/groups/{key}.parquet"


def group_summary_rel(key: str) -> str:
    return f"photometry/groups/{key}.json"


def manifest_rel(key: str) -> str:
    return f"manifests/photometry/{key}.json"


def columns(settings: ApertureSettings) -> tuple[str, ...]:
    """Columns of raw_measurements.parquet, in order."""
    return (*FRAME_COLUMNS, *STAR_COLUMNS, *measure_columns(settings), "contaminated", "contamination_zone",
            "trail", "trail_zone", "flagged")


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


class _Stars:
    """catalog/stars.csv as arrays."""

    def __init__(self, rows: list[dict[str, str]]):
        self.ids = np.array([r["source_id"] for r in rows], dtype=object)
        self.ra = np.array([_float(r["ra"]) for r in rows])
        self.dec = np.array([_float(r["dec"]) for r in rows])
        self.g = np.array([_float(r["g"]) for r in rows])
        self.bp_rp = np.array([_float(r.get("bp_rp")) for r in rows])


def _sensor(inv: Inventory, frames: list[Frame]) -> SensorInfo | None:
    keys = {f.sensor_key for f in frames}
    for s in inv.sensors:
        if s.key in keys:
            return s
    return inv.sensors[0] if inv.sensors else None


def group_fingerprint(calibration_fp: str, catalog_fp: str, images: dict[str, Any], settings: ApertureSettings,
                      cfg: Settings, measurer: str, gain: float, clock: str = "") -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": PHOTOMETRY_VERSION, "time": TIME_VERSION, "calibration": calibration_fp,
                         "catalog": catalog_fp, "measurer": measurer, "clock": clock,
                         "settings": settings.to_dict(), "gain": gain, "photometry": cfg.section("photometry"),
                         "site": cfg.section("site"), "images": images},
                        sort_keys=True, default=str).encode())
    return h.hexdigest()


def _exclusion(row: dict[str, Any], sol: dict[str, Any]) -> str:
    if row.get("status") == "unsolved" or not sol.get("ok"):
        return "sans astrométrie (A1)" + (f" : {sol['reason']}" if sol.get("reason") else "")
    if row.get("status") == "rejected":
        return "écartée par l'étape « quality » : " + "; ".join(row.get("reasons") or ["raison inconnue"])
    return f"statut « {row.get('status')} »"


def run_photometry(plan: MastersPlan, keys: list[str], cfg: Settings, inv: Inventory, *, measurer: Photometer,
                   clock: BarycentricClock, store: ArtifactStore, provenance: ProvenanceRecorder,
                   progress: Progress = _silent, force: bool = False) -> dict[str, Any]:
    """Step « photometry » for the groups ``keys``; returns the summary and the groups in error.

    Without a catalogue nothing is measured: the summary says why (``error``) and the pipeline goes on.
    """
    p = cfg.photometry
    errors: dict[str, str] = {}
    cat = load_catalog(store)
    if cat is None:
        problem = "catalogue absent (relancer l'étape « catalog »)"
        log.error("Photométrie : %s", problem)
        progress(f"  photométrie impossible : {problem}")
        return {"error": problem, "groups": {}, "errors": errors, "n_measures": 0, "n_frames": 0,
                "n_excluded": 0}
    stars, neighbours = _Stars(cat[0]), Neighbours.of(cat[1])
    catalog_fp = (store.read_json(CATALOG_SUMMARY_REL) or {}).get("fingerprint", "")
    frames = {str(f.path): f for f in inv.frames}

    todo: dict[str, dict[str, Any]] = {}
    for key in keys:
        group = plan.groups.get(key)
        cal = store.read_json(calibrate_manifest_rel(key))
        quality = load_quality(store, key)
        solutions = load_solutions(store, key)
        if group is None or cal is None:
            errors[key] = "images calibrées absentes (relancer l'étape « calibrate »)"
            continue
        if solutions is None:
            errors[key] = "astrométrie absente (relancer l'étape « astrometry »)"
            continue
        if quality is None:
            errors[key] = "qualité des images absente (relancer l'étape « quality »)"
            continue
        sensor = _sensor(inv, [frames[r] for r in group.files if r in frames])
        gain = sensor.effective_gain if sensor else None
        if not gain:
            errors[key] = ("gain effectif inconnu (EGAIN absent de l'en-tête ou facteur ADU non détecté) : "
                           "erreurs photométriques impossibles")
            continue
        settings = ApertureSettings.of(p, cfg.masks.bad_pixel_flags, sensor.saturation_adu if sensor else None)
        kept, excluded = {}, []
        for raw, row in sorted(quality["images"].items()):
            sol = solutions["images"].get(raw, {})
            if row.get("status") == "ok" and sol.get("ok") and sol.get("wcs") and row.get("fwhm_px"):
                frame = frames.get(raw)
                kept[raw] = {"wcs": sol["wcs"], "fwhm_px": row["fwhm_px"], "fwhm_arcsec": row.get("fwhm_arcsec"),
                             "segment_id": sol.get("segment_id"), "calibrated": row["calibrated"],
                             "trails": (row.get("trail_search") or {}).get("trails") or [],
                             "site": _site(frame, cfg).to_dict() if frame else None}
            else:
                excluded.append({"raw": raw, "calibrated": row.get("calibrated"), "status": row.get("status"),
                                 "reason": _exclusion(row, sol)})
        fp = group_fingerprint(cal["fingerprint"], catalog_fp, kept, settings, cfg, measurer.name(), gain,
                               clock.name())
        prev = None if force else store.read_json(manifest_rel(key))
        cached = bool(prev and prev.get("fingerprint") == fp and store.exists(group_table_rel(key))
                      and store.exists(group_summary_rel(key)))
        todo[key] = {"group": group, "settings": settings, "gain": gain, "kept": kept, "excluded": excluded,
                     "fingerprint": fp, "cached": cached}

    jobs: dict[str, tuple[str, str, FrameJob, np.ndarray]] = {}
    for key, t in todo.items():
        if t["cached"]:
            log.info("Photométrie %s inchangée, reprise", key)
            continue
        g: GroupPlan = t["group"]
        for raw, im in t["kept"].items():
            frame = frames.get(raw)
            if frame is None:
                t["excluded"].append({"raw": raw, "calibrated": im["calibrated"], "status": "ok",
                                      "reason": "en-tête de l'image brute introuvable"})
                continue
            idx, x, y = place_stars(WcsSolution.from_dict(im["wcs"]), stars.ra, stars.dec, frame.naxis1,
                                    frame.naxis2)
            job = FrameJob(im["calibrated"], x, y, float(im["fwhm_px"]), t["gain"], raw=raw, bpm=g.bpm,
                           ampglow=g.ampglow)
            jobs[im["calibrated"]] = (key, raw, job, idx)

    states = _observer_states(jobs, frames, cfg, clock)
    measured: dict[str, FramePhotometry] = {}
    pending = sorted({k for k, *_ in jobs.values()})
    if jobs:
        progress(f"  photométrie de {len(jobs)} image(s) ({len(pending)} groupe(s), {len(stars.ids)} étoiles "
                 "au catalogue) …")
        # One call per set of settings (one in practice: one sensor), the adapter spreads the frames over
        # its processes.
        by_settings: dict[ApertureSettings, list[FrameJob]] = {}
        for key, _, job, _ in jobs.values():
            by_settings.setdefault(todo[key]["settings"], []).append(job)
        for settings, batch in by_settings.items():
            measured.update(measurer.measure(batch, settings, progress))

    results: dict[str, dict[str, Any]] = {}
    for key, t in todo.items():
        if t["cached"]:
            results[key] = {**store.read_json(group_summary_rel(key)), "skipped": True}
            continue
        g = t["group"]
        parts: list[dict[str, np.ndarray]] = []
        n_frames, notes, sites = 0, [], []
        for cal_path, (k, raw, job, idx) in jobs.items():
            if k != key:
                continue
            res = measured.get(cal_path, FramePhotometry.failed("image non mesurée"))
            if not res.ok:
                t["excluded"].append({"raw": raw, "calibrated": cal_path, "status": "error",
                                      "reason": f"mesure impossible : {res.error}"})
                log.error("Photométrie %s : %s", cal_path, res.error)
                continue
            notes.extend(f"{cal_path} : {n}" for n in res.notes)
            state = states.get(cal_path)
            if state is None:
                notes.append(f"{cal_path} : DATE-OBS ou EXPTIME absent, temps inconnu (jd_utc et bjd_tdb vides)")
            parts.append(_frame_rows(g, raw, frames[raw], t["kept"][raw], job, idx, res, stars, neighbours, p,
                                     state, cfg.quality.trail_margin_fwhm))
            sites.append(_site(frames[raw], cfg))
            n_frames += 1
        table = _concat(parts, columns(t["settings"]))
        store.write_table(group_table_rel(key), table)
        summary = {"group": key, "label": g.display, "level": g.level, "n_images": n_frames + len(t["excluded"]),
                   "n_measured": n_frames, "n_excluded": len(t["excluded"]), "excluded": t["excluded"],
                   "n_measures": int(len(table["source_id"])),
                   "n_stars": int(len(set(table["source_id"].tolist()))),
                   "flags": flag_counts(table), "gain_e_per_adu": t["gain"], "notes": notes,
                   "time": _time_summary(sites), "fingerprint": t["fingerprint"]}
        store.write_json(group_summary_rel(key), summary)
        store.write_json(manifest_rel(key), {"fingerprint": t["fingerprint"]})
        for ex in t["excluded"]:
            log.info("Photométrie %s : image exclue %s (%s)", key, ex["raw"], ex["reason"])
        if summary["time"]["warning"]:
            log.warning("Photométrie %s : %s", key, summary["time"]["warning"])
            progress(f"  {key} : {summary['time']['warning']}")
        results[key] = {**summary, "skipped": False}

    # raw_measurements: every group measured so far (a run on one session keeps the others).
    every = sorted(k for k in plan.groups if store.exists(group_table_rel(k)))
    n_rows = store.concat_tables([group_table_rel(k) for k in every], MEASUREMENTS_REL) if every else 0
    groups_all = {k: results[k] if k in results else store.read_json(group_summary_rel(k)) for k in every}
    groups_all = {k: {f: v for f, v in r.items() if f != "skipped"} for k, r in groups_all.items() if r}
    flags = {f: sum(r["flags"].get(f, 0) for r in groups_all.values()) for f in (*FLAGS, "flagged")}
    any_settings = next(iter(todo.values()))["settings"] if todo else ApertureSettings.of(
        p, cfg.masks.bad_pixel_flags, None)
    summary = {"version": PHOTOMETRY_VERSION, "measurer": measurer.name(), "settings": any_settings.to_dict(),
               "apertures_fwhm": [p.k_aperture, *any_settings.extras], "n_catalog_stars": int(len(stars.ids)),
               "groups": groups_all, "n_measures": n_rows,
               "n_frames": sum(r["n_measured"] for r in groups_all.values()),
               "n_excluded": sum(r["n_excluded"] for r in groups_all.values()), "flags": flags,
               "table": MEASUREMENTS_REL}
    store.write_json(SUMMARY_REL, summary)
    n_new = sum(r["n_measured"] for r in results.values() if not r["skipped"])
    progress(f"  {n_rows} mesure(s) sur {summary['n_frames']} image(s), {summary['n_excluded']} exclue(s) "
             f"→ {MEASUREMENTS_REL}")
    log.info("Photométrie : %d mesures, %d images mesurées (%d dans cette exécution), %d exclues ; marqueurs %s",
             n_rows, summary["n_frames"], n_new, summary["n_excluded"], flags)
    provenance.record("photometry", cfg, {
        "measurer": measurer.name(), "clock": clock.name(), "settings": any_settings.to_dict(),
        "catalog_fingerprint": catalog_fp,
        "groups": {k: {"n_measured": r["n_measured"], "n_measures": r["n_measures"], "gain_e_per_adu":
                       r["gain_e_per_adu"], "time": r.get("time"),
                       "excluded": {e["raw"]: e["reason"] for e in r["excluded"]}}
                   for k, r in results.items()},
        "errors": errors})
    return {**summary, "groups": results, "errors": errors}


def _site(frame: Frame, cfg: Settings) -> Site:
    return frame_site(frame.sitelat, frame.sitelong, frame.siteelev, cfg.site.as_tuple())


def _observer_states(jobs: dict[str, tuple[str, str, FrameJob, np.ndarray]], frames: dict[str, Frame],
                     cfg: Settings, clock: BarycentricClock) -> dict[str, ObserverState]:
    """TDB and barycentric position of the observer at mid-exposure, per calibrated frame (one clock call)."""
    epochs: dict[str, Epoch] = {}
    for cal_path, (_, raw, _, _) in jobs.items():
        frame = frames[raw]
        mid = mid_exposure(frame.date_obs, frame.exptime)
        if mid is not None:
            epochs[cal_path] = Epoch(mid, _site(frame, cfg))
    if not epochs:
        return {}
    return dict(zip(epochs, clock.observe(list(epochs.values()))))


def _time_summary(sites: list[Site]) -> dict[str, Any]:
    """Where the site of each frame came from, and the warning when it is not the header (never silent)."""
    counts = {s: sum(1 for x in sites if x.source == s) for s in SITE_SOURCES}
    used = sorted({(x.lat, x.lon, x.elev) for x in sites if not x.is_geocentre})
    warning = ""
    if counts[GEOCENTRE]:
        warning = (f"{counts[GEOCENTRE]} image(s) sans site (ni SITELAT/SITELONG, ni site.lat/site.lon) : BJD_TDB "
                   f"calculé au géocentre, erreur ≤ {GEOCENTRE_MAX_ERROR_MS:.0f} ms (contrôle H11)")
    elif counts[CONFIG]:
        warning = (f"{counts[CONFIG]} image(s) sans site dans l'en-tête : site de la configuration utilisé "
                   "(contrôle H11)")
    return {"scale": "BJD_TDB", "mid_exposure": "DATE-OBS + EXPTIME/2", "site_sources": counts, "sites": [list(s) for s in used], "warning": warning}


def _frame_rows(g: GroupPlan, raw: str, frame: Frame, im: dict[str, Any], job: FrameJob, idx: np.ndarray,
                res: FramePhotometry, stars: _Stars, neighbours: Neighbours, p: Any,
                state: ObserverState | None, trail_margin_fwhm: float = 1.0) -> dict[str, np.ndarray]:
    n = idx.size
    ids = stars.ids[idx]
    zones = contamination_in_frame(neighbours, im["fwhm_arcsec"], p) if im.get("fwhm_arcsec") else {}
    zone = np.array([zones.get(s) for s in ids], dtype=object)
    contaminated = np.array([z is not None for z in zone], dtype=bool)
    fwhm = job.fwhm_px
    tzone = trail_zones(res.columns["x"], res.columns["y"], [Trail.from_dict(t) for t in im.get("trails") or []],
                        p.k_aperture * fwhm, p.annulus_out * fwhm, trail_margin_fwhm * fwhm) if n else \
        np.empty(0, dtype=object)
    full = lambda v, dtype=object: np.full(n, v, dtype=dtype)  # noqa: E731
    mid = mid_exposure(frame.date_obs, frame.exptime)
    cols: dict[str, np.ndarray] = {
        "group": full(g.key), "session": full(g.session), "filter": full(g.filter), "level": full(g.level),
        "segment_id": full(im.get("segment_id")), "raw": full(raw), "calibrated": full(job.calibrated),
        "date_obs": full(frame.date_obs.isoformat() if frame.date_obs else None),
        "exptime": full(frame.exptime if frame.exptime is not None else np.nan, float),
        "jd_utc": full(julian_date(mid) if mid is not None else np.nan, float),
        "bjd_tdb": (bjd_tdb(state, stars.ra[idx], stars.dec[idx]) if state is not None
                    else np.full(n, np.nan)),
        "airmass": full(frame.airmass if frame.airmass is not None else np.nan, float),
        "fwhm_px": full(job.fwhm_px, float), "gain_e_per_adu": full(job.gain, float),
        "source_id": ids, "g": stars.g[idx], "bp_rp": stars.bp_rp[idx], **res.columns,
        "contaminated": contaminated, "contamination_zone": zone,
        "trail": np.array([z is not None for z in tzone], dtype=bool), "trail_zone": tzone}
    cols["flagged"] = np.any([np.asarray(cols[f], bool) for f in FLAGS], axis=0) if n else np.zeros(0, bool)
    return cols


def _concat(parts: list[dict[str, np.ndarray]], names: tuple[str, ...]) -> dict[str, np.ndarray]:
    if not parts:
        empty_obj = ("group", "session", "filter", "level", "segment_id", "raw", "calibrated", "date_obs",
                     "source_id", "contamination_zone", "trail_zone")
        bools = (*FLAGS, "flagged", "recentered")
        return {c: np.empty(0, dtype=object if c in empty_obj else bool if c in bools else float) for c in names}
    return {c: np.concatenate([np.asarray(pt[c]) for pt in parts]) for c in names}


def load_measurements(store: ArtifactStore) -> dict[str, np.ndarray] | None:
    """photometry/raw_measurements.parquet, for the « differential » step (None when absent)."""
    return store.read_table(MEASUREMENTS_REL)
