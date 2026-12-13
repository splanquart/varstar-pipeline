"""Use case « report » (SPEC §4.10): report.html from the outputs already written, nothing recomputed.

Read: inventory.json, qa/qa.json, masters/plan.json, quality/<group>.json, photometry/photometry.json,
photometry/differential.json, photometry/lightcurves.parquet (positions of the stars for the vignettes),
results/detect.json, candidates.csv, known_variables.csv, variability.parquet, results/folded/*.png,
provenance.json and injection/injection.json (« varstar inject », when it has run). Any of them may be absent: the section says so (``domain.report``).

Written: results/plots/quality_<night>.png, rms_mag_<filter>.png, cutouts/<source_id>.png and report.html,
a single self-contained file (figures embedded). Rewritten at each call, without cache (a few seconds; the
vignettes read one calibrated image per filter).
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import numpy as np

from ..domain.report import (STEP_OF, Cutout, CutoutFrame, Paragraph, ReportInputs, build_report, candidate_stars,
                             cutout_frames, make_cutout, night_quality, rms_mag_plots)
from ..domain.settings import Settings
from .check import REPORT_JSON as QA_REL
from .detect import CANDIDATES_REL, KNOWN_REL, SUMMARY_REL as DETECT_REL, load_variability
from .differential import SUMMARY_REL as DIFFERENTIAL_REL
from .differential import load_lightcurves
from .injection import load_injection
from .masters import PLAN_JSON
from .photometry import SUMMARY_REL as PHOTOMETRY_REL
from .ports import ArtifactStore, PixelStats, Progress, ProvenanceRecorder, ReportPlotter, ReportRenderer
from .quality import quality_rel

log = logging.getLogger("varstar")

REPORT_REL = "report.html"
INVENTORY_REL = "inventory.json"
PROVENANCE_REL = "provenance.json"


def _silent(_: str) -> None:
    pass


def load_inputs(store: ArtifactStore, generated: str) -> ReportInputs:
    """Every output the report shows, as written by the steps (absent ones stay ``None``)."""
    plan = store.read_json(PLAN_JSON)
    quality = {}
    for key in (plan or {}).get("groups", {}):
        q = store.read_json(quality_rel(key))
        if q is not None:
            quality[key] = q
    return ReportInputs(workdir=str(store.root), generated=generated, inventory=store.read_json(INVENTORY_REL),
                        qa=store.read_json(QA_REL), plan=plan, quality=quality,
                        photometry=store.read_json(PHOTOMETRY_REL), differential=store.read_json(DIFFERENTIAL_REL),
                        detect=store.read_json(DETECT_REL), candidates=store.read_csv(CANDIDATES_REL),
                        known=store.read_csv(KNOWN_REL), variability=load_variability(store),
                        provenance=store.read_json(PROVENANCE_REL), injection=load_injection(store))


def run_report(cfg: Settings, *, store: ArtifactStore, pixels: PixelStats, plotter: ReportPlotter,
               renderer: ReportRenderer, provenance: ProvenanceRecorder | None = None, progress: Progress = _silent,
               generated: str | None = None) -> dict[str, Any]:
    """Step « report » and command ``varstar report``; returns a short summary."""
    when = generated or dt.datetime.now().strftime("%d/%m/%Y %H:%M")
    inp = load_inputs(store, when)
    images: dict[str, bytes] = {}

    def keep(rel: str, png: bytes) -> None:
        store.write_bytes(rel, png)
        images[rel] = png

    nights = night_quality(inp)
    for n in nights:
        keep(n.rel, plotter.quality_png(n))
    n_sigma = ((inp.detect or {}).get("settings") or {}).get("n_sigma", cfg.detection.n_sigma_envelope)
    plots = rms_mag_plots(inp.variability, n_sigma)
    for p in plots:
        keep(p.rel, plotter.rms_mag_png(p))
    stars = candidate_stars(inp.candidates)
    if stars:
        progress(f"  rapport : vignettes de {len(stars)} étoile(s) …")
        for c in _cutouts(inp, stars, store, pixels):
            keep(c.rel, plotter.cutout_png(c))
    for _, rows in stars:
        fig = rows[0].get("figure")
        if fig and fig not in images:
            data = store.read_bytes(fig)
            if data is not None:
                images[fig] = data
    inp.figures = frozenset(images)

    report = build_report(inp, nights, plots)
    store.write_text(REPORT_REL, renderer.html(report, {rel: images[rel] for rel in report.figures()}))
    missing = [s.title for s in report.sections
               if any(isinstance(b, Paragraph) and b.kind == "missing" for b in s.blocks)]
    steps = sorted({STEP_OF[k] for k, v in (("inventory", inp.inventory), ("qa", inp.qa),
                                             ("quality", inp.quality or None),
                                             ("differential", inp.differential), ("detect", inp.detect))
                    if v is None})
    summary = {"path": REPORT_REL, "n_figures": len(report.figures()), "n_sections": len(report.sections),
               "missing_sections": missing, "missing_steps": steps, "n_candidate_stars": len(stars),
               "n_cutouts": sum(1 for r in images if r.startswith("results/plots/cutouts/")),
               "cutout_notes": dict(inp.cutout_notes), "generated": when}
    for title in missing:
        log.warning("Rapport : section « %s » incomplète (données absentes)", title)
    log.info("Rapport : %s, %d figure(s)", REPORT_REL, summary["n_figures"])
    if provenance is not None:
        provenance.record("report", cfg, {k: summary[k] for k in ("path", "n_figures", "missing_steps",
                                                                   "n_cutouts")})
    return summary


def _cutouts(inp: ReportInputs, stars: list[tuple[str, list[dict[str, str]]]], store: ArtifactStore,
             pixels: PixelStats) -> list[Cutout]:
    """One vignette per star, on the sharpest kept image of its first filter (another filter as a fallback),
    with the aperture of the star in the light curves.
    The reason of each missing vignette goes to ``inp.cutout_notes``."""
    frames = cutout_frames(inp)
    if not frames:
        inp.cutout_notes.update({sid: "aucune image retenue avec sa FWHM (étape « quality »)" for sid, _ in stars})
        return []
    lc = load_lightcurves(store)
    if lc is None or not {"calibrated", "source_id", "x", "y"} <= set(lc):
        inp.cutout_notes.update({sid: "positions des étoiles absentes (photometry/lightcurves.parquet)"
                                 for sid, _ in stars})
        return []
    calibrated = np.asarray(lc["calibrated"]).astype(str)
    source = np.asarray(lc["source_id"]).astype(str)
    x, y = np.asarray(lc["x"], float), np.asarray(lc["y"], float)
    aperture = np.asarray(lc["aperture"], float) if "aperture" in lc else None     # chosen per star (issue #36)
    positions: dict[str, tuple[dict[str, int], np.ndarray]] = {}
    loaded: dict[str, np.ndarray | None] = {}
    settings = (inp.photometry or {}).get("settings") or {}
    out = []
    for sid, rows in stars:
        bands = list(dict.fromkeys(str(r.get("filter", "")) for r in rows)) + sorted(frames)
        why: list[str] = []          # reasons, its own filter first
        for band in dict.fromkeys(bands):
            fr: CutoutFrame | None = frames.get(band)
            if fr is None:
                continue
            if fr.calibrated not in positions:
                idx = np.flatnonzero(calibrated == fr.calibrated)
                positions[fr.calibrated] = ({s: int(i) for s, i in zip(source[idx].tolist(), idx.tolist())}, idx)
            index, idx = positions[fr.calibrated]
            i = index.get(sid)
            if i is None or not (np.isfinite(x[i]) and np.isfinite(y[i])):
                why.append(f"étoile non mesurée sur l'image {fr.band} retenue")
                continue
            if fr.calibrated not in loaded:
                try:
                    loaded[fr.calibrated] = pixels.read_image(fr.calibrated)
                except (FileNotFoundError, OSError) as exc:
                    log.warning("Rapport : image calibrée illisible %s (%s)", fr.calibrated, exc)
                    loaded[fr.calibrated] = None
            image = loaded[fr.calibrated]
            if image is None:
                why.append(f"image calibrée {fr.band} illisible ou absente (étape « calibrate »)")
                continue
            others = idx[source[idx] != sid]
            radii = {**settings, "k_aperture": float(aperture[i])} if aperture is not None else settings
            out.append(make_cutout(sid, fr, image, float(x[i]), float(y[i]), x[others], y[others], radii))
            break
        else:
            inp.cutout_notes[sid] = why[0] if why else "aucune image retenue dans ses filtres"
    return out
