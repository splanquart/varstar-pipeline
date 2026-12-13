"""Use case « inject » (SPEC §9, issue #26): injection test of artificial variable stars.

Run after a complete « run ». Everything is written under ``<workdir>/injection/``, a work directory of
its own (``store``), read from the main one (``main``) and never written there:

1. artificial stars (``domain.injection``): magnitudes, light curves, positions far from the catalogue
   stars, on most of the frames kept by « quality »;
2. copies of the kept calibrated frames with the artificial stars (``FrameInjector``) in
   ``injection/frames/<group>/`` (never the raw lights, never ``calibrated/``); the flux of each star
   follows the zero point of the frame, measured on the real stars of the same colour in the aperture that
   measures the star (best aperture per bin of G of the main run, D31);
3. the outputs the next steps read, copied with the calibrated frames replaced by the copies, and the
   catalogue with the artificial stars added;
4. the steps « photometry », « differential » (artificial stars never comparisons) and « detect » (artificial
   stars outside the envelopes, no periodogram), unchanged;
5. detection rates per bin of G and amplitude (``injection/injection.json``) and one row per artificial star and
   filter (``injection/stars.csv``).

The injected copies are kept (inspection, a new detection without injecting again): the step skips the
injection when nothing it depends on has changed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import math
import time
import zlib
from pathlib import PurePath
from typing import Any

import numpy as np

from ..domain.astrometry import WcsSolution
from ..domain.apertures import with_aperture
from ..domain.injection import (INJECTION_VERSION, FakeStar, FrameArea, InjectionJob, aperture_of, completeness,
                                draw_stars, frame_zero_points, injected_flux, place_stars_on_sky, star_rows)
from ..domain.model import Frame, Inventory
from ..domain.photometry import aperture_tag, place_stars
from ..domain.plan import MastersPlan
from ..domain.settings import Settings
from ..domain.timing import julian_date, mid_exposure
from .astrometry import load_solutions, solutions_rel
from .calibrate import manifest_rel as calibrate_manifest_rel
from .catalog import NEIGHBORS_REL, STARS_REL
from .catalog import SUMMARY_REL as CATALOG_SUMMARY_REL
from .detect import VARIABILITY_REL, run_detect
from .differential import SUMMARY_REL as DIFFERENTIAL_SUMMARY_REL
from .differential import run_differential
from .masters import PLAN_JSON, load_plan
from .photometry import load_measurements, run_photometry
from .ports import (ArtifactStore, BarycentricClock, FrameInjector, Photometer, Progress, ProvenanceRecorder,
                    QAReport)
from .quality import load_quality, quality_rel
from .vsx import SUMMARY_REL as VSX_SUMMARY_REL
from .vsx import VSX_REL, load_known_variables

log = logging.getLogger("varstar")

INJECTION_DIR = "injection"                 # under the main work directory
SUMMARY_REL = "injection.json"              # in the injection work directory
STARS_OUT_REL = "stars.csv"
FAKES_REL = "fakes.json"
MANIFEST_REL = "manifests/injection.json"
FRAMES_DIR = "frames"
STAR_COLUMNS = ("source_id", "filter", "g", "amplitude", "period_days", "phase", "ra", "dec", "n_points", "status",
                "excess", "spread_excess")


def _silent(_: str) -> None:
    pass


def _gain(inv: Inventory, frame: Frame) -> float | None:
    for s in inv.sensors:
        if s.key == frame.sensor_key:
            return s.effective_gain
    return inv.sensors[0].effective_gain if inv.sensors else None


def _fingerprint(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _error(problem: str, progress: Progress) -> dict[str, Any]:
    log.error("Test d'injection : %s", problem)
    progress(f"  test d'injection impossible : {problem}")
    return {"error": problem}


def run_injection(cfg: Settings, inv: Inventory, *, main: ArtifactStore, store: ArtifactStore,
                  injector: FrameInjector, photometer: Photometer, clock: BarycentricClock,
                  provenance: ProvenanceRecorder, qa_report: QAReport, progress: Progress = _silent,
                  force: bool = False) -> dict[str, Any]:
    """« varstar inject »: the summary (detection rates), or ``error`` when the main run is incomplete."""
    t0 = time.monotonic()
    s, p = cfg.injection, cfg.photometry
    plan = load_plan(main)
    if plan is None:
        return _error("plan des masters absent : lancer d'abord « varstar run »", progress)
    meas = load_measurements(main)
    stars = main.read_csv(STARS_REL)
    if meas is None or stars is None or main.read_csv(NEIGHBORS_REL) is None:
        return _error("catalogue ou photométrie absents : lancer d'abord « varstar run » jusqu'à l'étape "
                      "« photometry »", progress)

    frames = {str(f.path): f for f in inv.frames}
    kept, keys, notes = _kept_frames(plan, main, frames)
    if not kept:
        return _error("aucune image retenue par l'étape « quality » avec une WCS", progress)
    main_k = float(p.k_aperture)
    apertures = _apertures(main.read_json(DIFFERENTIAL_SUMMARY_REL) or {}, main_k)
    zps: dict[float, dict[str, float]] = {}
    for k in sorted({main_k, *(b[2] for bins in apertures.values() for b in bins)}):
        cols = meas if k == main_k else (with_aperture(meas, aperture_tag(k)) if f"flux_{aperture_tag(k)}" in meas
                                         else None)
        if cols is None:
            continue
        clean = ~np.asarray(meas["flagged"], bool) & (np.asarray(cols["snr"], float) >= p.min_snr)
        zps[k], zp_notes = frame_zero_points(meas["calibrated"], cols["mag"], meas["g"], meas["bp_rp"], clean,
                                             s.bp_rp)
        if k == main_k:
            notes += zp_notes
    apertures = {f: [b for b in bins if b[2] in zps] for f, bins in apertures.items()}
    missing = [k for k in kept if k["calibrated"] not in zps[main_k]]
    for k in missing:
        notes.append(f"{k['calibrated']} : absente de la photométrie, pas de copie")
    kept = [k for k in kept if k["calibrated"] in zps[main_k]]

    # ------------------------------------------------------------------ artificial stars
    rng = np.random.default_rng(s.seed)
    drawn = draw_stars(s, rng)
    fwhm_arcsec = [k["fwhm_arcsec"] for k in kept if k["fwhm_arcsec"]]
    widest = float(np.percentile(fwhm_arcsec, 90)) if fwhm_arcsec else 10.0
    k_max = max([p.k_aperture, *p.extra_apertures])
    min_sep = (p.annulus_out + k_max) * widest
    areas = [FrameArea(WcsSolution.from_dict(k["wcs"]), k["frame"].naxis1, k["frame"].naxis2,
                       p.annulus_out * k["fwhm_px"] + 2.0) for k in kept]
    cat_ra = np.array([float(r["ra"]) for r in stars])
    cat_dec = np.array([float(r["dec"]) for r in stars])
    fakes, place_notes = place_stars_on_sky(drawn, areas, cat_ra, cat_dec, min_sep, rng)
    notes += place_notes
    progress(f"  {len(fakes)} étoile(s) artificielle(s) ({len(s.amplitudes)} amplitude(s), tranches de G "
             f"{s.g_bins[0]:g}–{s.g_bins[-1]:g}) sur {len(kept)} image(s), à plus de {min_sep:.0f}″ des étoiles "
             "du catalogue …")

    # ------------------------------------------------------------------ injected copies
    jobs, jd = _jobs(kept, fakes, zps, apertures, main_k, inv, store, s.seed)
    catalog_fp = (main.read_json(CATALOG_SUMMARY_REL) or {}).get("fingerprint", "")
    fp = _fingerprint({"v": INJECTION_VERSION, "injector": injector.name(), "injection": cfg.section("injection"),
                       "photometry": cfg.section("photometry"), "catalog": catalog_fp,
                       "apertures": apertures,
                       "frames": {j.target: [j.source, round(zps[main_k][k["calibrated"]], 4)]
                                  for j, k in zip(jobs, kept)}})
    prev = None if force else store.read_json(MANIFEST_REL)
    failed: dict[str, str] = {}
    if prev and prev.get("fingerprint") == fp and all(store.exists(_rel(store, j.target)) for j in jobs):
        progress("  copies avec étoiles artificielles inchangées, reprises")
        failed = dict(prev.get("failed") or {})
    else:
        progress(f"  copie de {len(jobs)} image(s) calibrée(s) avec les étoiles artificielles → "
                 f"{INJECTION_DIR}/{FRAMES_DIR}/ …")
        res = injector.inject(jobs, progress)
        failed = {j.source: r for j in jobs if (r := res.get(j.target, "copie non faite"))}
        store.write_json(MANIFEST_REL, {"fingerprint": fp, "failed": failed})
    for src, why in failed.items():
        notes.append(f"{src} : {why}")
        log.error("Injection %s : %s", src, why)

    # ------------------------------------------------------------------ inputs of the next steps
    targets = {j.source: j.target for j in jobs if j.source not in failed}
    _copy_inputs(main, store, plan, keys, targets, failed, fakes, stars)
    store.write_json(FAKES_REL, {"stars": [f.to_dict() for f in fakes], "min_sep_arcsec": min_sep})

    # ------------------------------------------------------------------ photometry, differential, detection
    run_photometry(plan, keys, cfg, inv, measurer=photometer, clock=clock, store=store, provenance=provenance,
                   progress=progress, force=force)
    known = load_known_variables(store)
    fake_ids = [f.source_id for f in fakes]
    run_differential(cfg, store=store, provenance=provenance, qa_report=qa_report, exclude=[*known.ids, *fake_ids],
                     exclude_note=known.note(), progress=progress, force=force)
    no_periods = dataclasses.replace(cfg, detection=dataclasses.replace(cfg.detection, lomb_scargle=False))
    det = run_detect(no_periods, store=store, provenance=provenance, plotter=None, progress=progress, force=force,
                     outside_envelope=frozenset(fake_ids))
    rows = store.read_table(VARIABILITY_REL)
    if det.get("error") or rows is None:
        return _error(f"détection impossible sur les copies : {det.get('error', 'variabilité absente')}", progress)

    # ------------------------------------------------------------------ results
    comp = completeness(fakes, rows["source_id"], rows["filter"], rows["status"], s.g_bins, s.amplitudes)
    per_star = star_rows(fakes, rows["source_id"], rows["filter"], rows["status"], rows["excess"],
                         rows["spread_excess"], rows["n_points"])
    store.write_csv(STARS_OUT_REL, STAR_COLUMNS, per_star)
    real = ~np.array([str(x) in set(fake_ids) for x in rows["source_id"]], dtype=bool)
    summary = {"version": INJECTION_VERSION, "settings": cfg.section("injection"), "n_stars": len(fakes),
               "n_frames": len(jobs) - len(failed), "min_sep_arcsec": round(min_sep, 1), "apertures": apertures,
               "jd_range": [min(jd.values()), max(jd.values())] if jd else None,
               **comp, "real_candidates": int(np.count_nonzero(real & (rows["status"] == "candidate"))),
               "notes": notes, "seconds": round(time.monotonic() - t0, 1), "fingerprint": fp,
               "tables": {"stars": f"{INJECTION_DIR}/{STARS_OUT_REL}"}}
    store.write_json(SUMMARY_REL, summary)
    lim = ", ".join(f"G {L['g_lo']:g}–{L['g_hi']:g} : {_amp(L['amplitude_50'])}" for L in comp["limits"])
    fa = comp["false_alarms"]
    progress(f"  amplitude détectée une fois sur deux — {lim} ; fausses alarmes {fa['n_detected']}/{fa['n_measured']}")
    log.info("Injection : limites %s ; fausses alarmes %s", comp["limits"], fa)
    provenance.record("inject", cfg, {"injector": injector.name(), "n_stars": len(fakes),
                                      "n_frames": summary["n_frames"], "failed": failed, "fingerprint": fp})
    return summary


def _amp(v: float | None) -> str:
    return "jamais" if v is None else f"{v:g} mag"


def _rel(store: ArtifactStore, path: str) -> str:
    return str(PurePath(path).relative_to(store.root))


def _kept_frames(plan: MastersPlan, main: ArtifactStore,
                 frames: dict[str, Frame]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Frames kept by « quality » with a WCS and a FWHM, the groups that have their inputs, notes."""
    kept, keys, notes = [], [], []
    for key in sorted(plan.groups):
        quality, sol = load_quality(main, key), load_solutions(main, key)
        if quality is None or sol is None or main.read_json(calibrate_manifest_rel(key)) is None:
            notes.append(f"{key} : calibration, astrométrie ou qualité absente, groupe ignoré")
            continue
        keys.append(key)
        for raw, row in sorted(quality["images"].items()):
            s = sol["images"].get(raw, {})
            frame = frames.get(raw)
            if row.get("status") == "ok" and s.get("ok") and s.get("wcs") and row.get("fwhm_px") and frame:
                kept.append({"key": key, "raw": raw, "calibrated": row["calibrated"], "wcs": s["wcs"],
                             "fwhm_px": float(row["fwhm_px"]), "fwhm_arcsec": row.get("fwhm_arcsec"),
                             "frame": frame})
    return kept, keys, notes


def _apertures(differential: dict[str, Any], main_k: float) -> dict[str, list[list[float]]]:
    """Per filter, the bins ``[lo, hi, k]`` of G whose stars the main run measures with another aperture than the
    main one (``differential.json``, D31)."""
    out: dict[str, list[list[float]]] = {}
    for band, f in sorted((differential.get("filters") or {}).items()):
        ap = f.get("apertures") or {}
        if ap.get("enabled"):
            out[band] = [[float(b["mag_min"]), float(b["mag_max"]), float(b["aperture"])]
                         for b in ap.get("bins") or [] if float(b["aperture"]) != main_k]
    return out


def _jobs(kept: list[dict[str, Any]], fakes: list[FakeStar], zps: dict[float, dict[str, float]],
          apertures: dict[str, list[list[float]]], main_k: float, inv: Inventory, store: ArtifactStore,
          seed: int) -> tuple[list[InjectionJob], dict[str, float]]:
    ra = np.array([f.ra for f in fakes])
    dec = np.array([f.dec for f in fakes])
    g = np.array([f.g for f in fakes])
    jobs, jd = [], {}
    for k in kept:
        frame: Frame = k["frame"]
        mid = mid_exposure(frame.date_obs, frame.exptime)
        t = julian_date(mid) if mid is not None else math.nan
        jd[k["calibrated"]] = t
        idx, x, y = place_stars(WcsSolution.from_dict(k["wcs"]), ra, dec, frame.naxis1, frame.naxis2)
        dm = np.array([fakes[i].delta_mag(t) for i in idx], float) if math.isfinite(t) else np.zeros(idx.size)
        ks = aperture_of(apertures.get(frame.filter or "", []), g[idx], main_k)
        cal = k["calibrated"]
        zp = np.array([zps[a].get(cal, zps[main_k][cal]) for a in ks], float)
        flux = injected_flux(g[idx], zp, dm, ks)
        target = store.root / FRAMES_DIR / k["key"] / PurePath(k["calibrated"]).name
        jobs.append(InjectionJob(k["calibrated"], str(target), x, y, flux, k["fwhm_px"], _gain(inv, frame) or 1.0,
                                 seed * 1_000_003 + zlib.crc32(k["raw"].encode())))
    return jobs, jd


def _copy_inputs(main: ArtifactStore, store: ArtifactStore, plan: MastersPlan, keys: list[str],
                 targets: dict[str, str], failed: dict[str, str], fakes: list[FakeStar],
                 stars: list[dict[str, str]]) -> None:
    """What « photometry », « differential » and « detect » read, in the injection work directory: the
    calibrated frames replaced by their copies (a frame without copy is set aside), the catalogue with the
    artificial stars."""
    store.write_json(PLAN_JSON, plan.to_dict())
    for key in keys:
        store.write_json(calibrate_manifest_rel(key), main.read_json(calibrate_manifest_rel(key)))
        store.write_json(solutions_rel(key), main.read_json(solutions_rel(key)))
        quality = main.read_json(quality_rel(key))
        for row in quality["images"].values():
            cal = row.get("calibrated")
            if cal in targets:
                row["calibrated"] = targets[cal]
            elif row.get("status") == "ok":
                row["status"] = "rejected"
                row["reasons"] = [*(row.get("reasons") or []),
                                  f"copie avec étoiles artificielles impossible : {failed.get(cal, 'non faite')}"]
        store.write_json(quality_rel(key), quality)
    columns = list(stars[0].keys()) if stars else ["source_id", "ra", "dec", "g", "bp_rp"]
    extra = [{"source_id": f.source_id, "ra": f"{f.ra:.8f}", "dec": f"{f.dec:.8f}", "g": f"{f.g:.4f}",
              "bp_rp": "", "pmra": "0", "pmdec": "0", "contaminated": "false", "n_neighbors": "0"} for f in fakes]
    store.write_csv(STARS_REL, columns, [*stars, *extra])
    store.write_csv(NEIGHBORS_REL, ["source_id", "neighbor_id", "sep_arcsec", "dmag"], main.read_csv(NEIGHBORS_REL)
                    or [])
    cat = main.read_json(CATALOG_SUMMARY_REL) or {}
    cat["fingerprint"] = _fingerprint({"catalog": cat.get("fingerprint"), "fakes": [f.to_dict() for f in fakes]})
    store.write_json(CATALOG_SUMMARY_REL, cat)
    vsx = main.read_json(VSX_SUMMARY_REL)
    if vsx is not None:
        store.write_json(VSX_SUMMARY_REL, vsx)
        rows = main.read_csv(VSX_REL) or []
        if rows:
            store.write_csv(VSX_REL, list(rows[0].keys()), rows)


def load_injection(main: ArtifactStore) -> dict[str, Any] | None:
    """injection/injection.json of a work directory (report), None when « varstar inject » has not run."""
    return main.read_json(f"{INJECTION_DIR}/{SUMMARY_REL}")
