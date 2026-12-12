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

Aperture (issue #36, ``domain.apertures``): with ``differential.best_aperture``, a whole ensemble is fitted for
each aperture of the photometry (``photometry.k_aperture`` and ``extra_apertures``), the extra ones on the frames
kept by the main one; per filter and bin of G (``differential.aperture_bins_g``), the stars take the aperture
whose light curves scatter least, with the zero points of that aperture. Column ``aperture`` (× FWHM) of
lightcurves.parquet; choice per bin in differential.json (``apertures``). The frames and segments of the
summary are those of the main aperture.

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

from ..domain.apertures import aperture_key, choose_apertures, with_aperture
from ..domain.differential import (DIFFERENTIAL_VERSION, ERROR_FLOOR_MAG, EnsembleResult, EnsembleSettings, FilterMeasures,
                                   scatter_by_magnitude, solve_filter)
from ..domain.photometry import FLAGS, aperture_tag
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
COLUMNS = (*KEPT_COLUMNS, "aperture", "mag_inst", "mag_inst_err", "mag", "mag_err", "zp", "zp_err", "zp_segment",
           "comparison", *FLAGS, "contamination_zone", "trail_zone", "flagged")


def _silent(_: str) -> None:
    pass


def fingerprint(groups: dict[str, Any], settings: EnsembleSettings, exclude: list[str], note: str = "",
                apertures: dict[str, Any] | None = None) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": DIFFERENTIAL_VERSION, "groups": groups, "settings": settings.to_dict(),
                         "exclude": exclude, **({"note": note} if note else {}),
                         **({"apertures": apertures} if apertures else {})}, sort_keys=True, default=str).encode())
    return h.hexdigest()


def aperture_settings(cfg: Settings) -> dict[str, Any]:
    """Main aperture, candidates (main first) and bins of G of the aperture choice."""
    main = float(cfg.photometry.k_aperture)
    extras = [float(k) for k in dict.fromkeys(cfg.photometry.extra_apertures) if float(k) != main]
    return {"enabled": bool(cfg.differential.best_aperture and extras), "main": main,
            "candidates": [main, *extras] if cfg.differential.best_aperture else [main],
            "bins_g": [float(b) for b in cfg.differential.aperture_bins_g]}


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
    ap = aperture_settings(cfg)
    fp = fingerprint(groups_fp, settings, exclude, note, ap)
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
        best = _best_apertures(cols, res, settings, exclude, ap, progress) if ap["enabled"] else None
        merged = _merge(cols, res, best, ap["main"])
        parts.append(_rows(cols, res.kept, merged))
        raw_of = dict(zip(cols["calibrated"].tolist(), cols["raw"].tolist()))
        frames = [{**f.to_dict(), "raw": raw_of.get(name)} for name, f in res.frames.items()]
        frames_all += frames
        per_filter[filt] = _filter_summary(cols, res, frames, merged, best, ap)
        for name, f in res.rejected.items():
            log.warning("Différentiel %s : image rejetée %s (%s)", filt, raw_of.get(name, name), f.reason)
        for note in res.notes:
            log.info("Différentiel %s : %s", filt, note)
        for b in best["choice"].bins if best else []:
            log.info("Différentiel %s : G %g–%g, %d étoile(s) → ouverture %s × FWHM%s", filt, b["mag_min"],
                     b["mag_max"], b["n_stars"], aperture_key(b["aperture"]), f" ({b['note']})" if b.get("note") else "")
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
    summary = {"version": DIFFERENTIAL_VERSION, "settings": settings.to_dict(), "apertures": ap, "scale": (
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


def _best_apertures(cols: dict[str, np.ndarray], main: EnsembleResult, settings: EnsembleSettings,
                    exclude: list[str], ap: dict[str, Any], progress: Progress) -> dict[str, Any]:
    """Ensemble of every extra aperture (frames rejected by the main one) and choice per bin of G.

    Returns ``results`` (aperture → (columns, result)), ``choice`` and ``notes`` (apertures left aside)."""
    rejected = {name: f.reason for name, f in main.rejected.items()}
    results: dict[float, tuple[dict[str, np.ndarray], EnsembleResult]] = {ap["main"]: (cols, main)}
    notes: list[str] = []
    for k in ap["candidates"][1:]:
        tag = aperture_tag(k)
        if f"flux_{tag}" not in cols or f"flux_err_{tag}" not in cols:
            notes.append(f"ouverture {aperture_key(k)} × FWHM absente des mesures (flux_{tag}) : relancer l'étape "
                         "« photometry »")
            continue
        ck = with_aperture(cols, tag)
        res = solve_filter(FilterMeasures.of(ck, settings.min_snr), settings, exclude, rejected=rejected)
        lost = [n for n, f in res.frames.items() if f.status == "ok" and not np.isfinite(f.zp)]
        if lost:
            notes.append(f"ouverture {aperture_key(k)} × FWHM écartée : pas de point zéro sur {len(lost)} image(s)")
            continue
        results[k] = (ck, res)
    valid = (~np.asarray(cols["flagged"], bool) & main.kept
             & ~np.isin(np.asarray(cols["source_id"]).astype(str), exclude))
    choice = choose_apertures(cols["source_id"], cols["g"], {k: r.mag_diff for k, (_, r) in results.items()}, valid,
                              ap["main"], ap["bins_g"])
    for n in notes:
        progress(f"  {n}")
    return {"results": results, "choice": choice, "notes": notes}


def _merge(cols: dict[str, np.ndarray], main: EnsembleResult, best: dict[str, Any] | None,
           k_main: float) -> dict[str, np.ndarray]:
    """Per measure, the columns of the aperture of its star: instrumental and differential magnitudes,
    zero points, comparison flag, SNR."""
    results = best["results"] if best else {k_main: (cols, main)}
    aperture = best["choice"].of(cols["source_id"]) if best else np.full(len(main.mag_diff), k_main)
    n = aperture.size
    out = {c: np.full(n, np.nan) for c in ("mag_inst", "mag_inst_err", "snr", "mag", "mag_err", "zp", "zp_err",
                                           "zp_segment")}
    out["comparison"] = np.zeros(n, bool)
    out["aperture"] = aperture
    for k, (ck, res) in results.items():
        sel = aperture == k
        seg_zp = {name: s.zp for name, s in res.segments.items()}
        out["mag_inst"][sel] = np.asarray(ck["mag"], float)[sel]
        out["mag_inst_err"][sel] = np.asarray(ck["mag_err"], float)[sel]
        out["snr"][sel] = np.asarray(ck["snr"], float)[sel]
        out["mag"][sel], out["mag_err"][sel] = res.mag_diff[sel], res.mag_diff_err[sel]
        out["zp"][sel], out["zp_err"][sel] = res.zp[sel], res.zp_err[sel]
        out["zp_segment"][sel] = [seg_zp[str(s)] for s in cols["segment_id"][sel]]
        out["comparison"][sel] = res.comparison[sel]
    return out


def _rows(cols: dict[str, np.ndarray], kept: np.ndarray, merged: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Rows of lightcurves.parquet for the kept frames of one filter."""
    k = kept
    out = {c: cols[c][k] for c in KEPT_COLUMNS}
    out.update({c: v[k] for c, v in merged.items()})
    out.update(contamination_zone=cols["contamination_zone"][k], trail_zone=cols["trail_zone"][k],
               flagged=np.asarray(cols["flagged"], bool)[k])
    for f in FLAGS:
        out[f] = np.asarray(cols[f], bool)[k]
    return out


def _filter_summary(cols: dict[str, np.ndarray], res: EnsembleResult, frames: list[dict[str, Any]],
                    merged: dict[str, np.ndarray], best: dict[str, Any] | None, ap: dict[str, Any]) -> dict[str, Any]:
    """Summary of one filter: ensemble, frames and segments of the main aperture; scatter by G of the final
    light curves (comparison stars of the ensemble of their aperture); choice of the aperture."""
    sid = cols["source_id"].astype(str)
    comp_stars = set(sid[merged["comparison"]].tolist())
    comp = np.isin(sid, list(comp_stars)) & res.kept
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
            "scatter_comparisons_by_g": scatter_by_magnitude(cols["g"][comp], sid[comp], merged["mag"][comp],
                                                             merged["mag_err"][comp], SCATTER_BINS_G),
            "apertures": _aperture_summary(sid, merged["aperture"], best, ap),
            "notes": res.notes}


def _aperture_summary(sid: np.ndarray, aperture: np.ndarray, best: dict[str, Any] | None,
                      ap: dict[str, Any]) -> dict[str, Any]:
    stars = dict(zip(sid.tolist(), aperture.tolist()))
    count = {aperture_key(k): sum(1 for v in stars.values() if v == k) for k in sorted(set(stars.values()))}
    if best is None:
        return {"enabled": False, "main": ap["main"], "n_stars": count}
    return {"enabled": True, "main": ap["main"], "n_stars": count, "bins": best["choice"].bins,
            "ensembles": {aperture_key(k): {"n_comparisons": len(r.comparison_stars), "n_removed": len(r.removed)}
                          for k, (_, r) in sorted(best["results"].items())},
            "notes": best["notes"]}


def load_lightcurves(store: ArtifactStore) -> dict[str, np.ndarray] | None:
    """photometry/lightcurves.parquet, for the « detect » step (None when absent)."""
    return store.read_table(LIGHTCURVES_REL)
