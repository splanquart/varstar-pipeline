"""Use case « run » : the steps in order, resumable with ``--from``.

The adapters are given by the composition root (``varstar.cli.bootstrap``) as ``PipelineServices``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..domain.calibration import CalibrationSensor, PipelineError, group_key, select_groups
from ..domain.settings import Settings
from .astrometry import run_astrometry
from .calibrate import run_calibrate
from .catalog import run_catalog
from .check import run_checks
from .detect import run_detect
from .differential import run_differential
from .inventory import load_inventory, run_inventory
from .masters import load_plan, run_masters
from .photometry import run_photometry
from .ports import (ArtifactStore, AstrometryReport, BarycentricClock, Calibrator, FrameSource, ImageMeasurer,
                    InventoryReport, LightCurvePlotter, MasterBuilder, MasterRepository, MastersReport, Photometer,
                    PixelReader, PixelStats, PlateSolver, ProvenanceRecorder, QAReport, ReferenceMasters, Reporter,
                    ReportPlotter, ReportRenderer, StarCatalog, TrailDetector, VariableCatalog)
from .quality import run_quality
from .report import run_report
from .vsx import load_known_variables, run_vsx

STEPS = ["inventory", "check", "masters", "calibrate", "astrometry", "quality", "catalog", "photometry",
         "differential", "detect", "report"]


@dataclass
class PipelineServices:
    """The ports used by the pipeline. ``calibration_tools`` is called only when a step needs Siril."""

    store: ArtifactStore
    provenance: ProvenanceRecorder
    source: FrameSource
    pixel_reader: PixelReader
    pixel_stats: PixelStats
    inventory_report: InventoryReport
    qa_report: QAReport
    masters_report: MastersReport
    repo: MasterRepository
    references: ReferenceMasters | None
    calibration_tools: Callable[[], tuple[MasterBuilder, Calibrator]]
    reporter: Reporter
    start_log: Callable[[str], None]   # one log file per step
    astrometry_tools: Callable[[], tuple[PlateSolver, StarCatalog]] | None = None
    astrometry_report: AstrometryReport | None = None
    image_measurer: ImageMeasurer | None = None
    trail_detector: TrailDetector | None = None              # satellite and aircraft trails (issue #29)
    star_catalog: Callable[[], StarCatalog] | None = None   # reference stars of the « catalog » step
    photometer: Photometer | None = None
    clock: BarycentricClock | None = None                     # time of the measures (BJD_TDB)
    variable_catalog: Callable[[], VariableCatalog | None] | None = None   # known variables, VSX (None: not read)
    plotter: LightCurvePlotter | None = None                  # folded light curves of the candidates
    report_plotter: ReportPlotter | None = None               # figures of report.html
    report_renderer: ReportRenderer | None = None             # layout of report.html


def check_step(step: str) -> int:
    if step not in STEPS:
        raise PipelineError(f"Étape inconnue : {step} (étapes : {', '.join(STEPS)})")
    return STEPS.index(step)


def run_pipeline(root: Path, cfg: Settings, svc: PipelineServices, from_step: str = "inventory",
                 sessions: list[str] | None = None, filters: list[str] | None = None,
                 force: bool = False) -> dict[str, Any]:
    start = check_step(from_step)
    root = root.resolve()
    summary: dict[str, Any] = {"steps": []}
    say = svc.reporter.progress

    inv = None
    if start <= STEPS.index("inventory"):
        svc.start_log("inventory")
        res = run_inventory(root, cfg, store=svc.store, provenance=svc.provenance, source=svc.source,
                            pixels=svc.pixel_reader, report=svc.inventory_report, force=force)
        inv = res.inventory
        summary["steps"].append("inventory")
    if inv is None:   # step skipped (unchanged) or resumed later: headers are read again
        inv = load_inventory(svc.source, svc.pixel_reader, root, cfg, exclude=[svc.store.root])
    groups = select_groups(inv, sessions, filters)
    if not groups:
        raise PipelineError("Aucun groupe de lights ne correspond à la sélection")
    summary["groups"] = [group_key(g) for g in groups]
    if start <= STEPS.index("check"):
        summary["qa"] = run_checks(inv, cfg, store=svc.store, pixels=svc.pixel_stats, report=svc.qa_report,
                                   progress=say)
        summary["steps"].append("check")
    builder, calibrator = svc.calibration_tools()

    if start <= STEPS.index("masters"):
        svc.start_log("masters")
        plan = run_masters(inv, groups, cfg, source=svc.source, pixels=svc.pixel_stats, builder=builder,
                           repo=svc.repo, references=svc.references, store=svc.store, provenance=svc.provenance,
                           report=svc.masters_report, progress=say)
        summary["steps"].append("masters")
    else:
        plan = load_plan(svc.store)
        if plan is None:
            raise PipelineError("plan des masters absent : relancer depuis l'étape « masters »")
    summary["plan"] = plan.to_dict()

    if start <= STEPS.index("calibrate"):
        svc.start_log("calibrate")
        summary["calibrate"] = run_calibrate(plan, summary["groups"], cfg, CalibrationSensor.of(inv),
                                             calibrator=calibrator, source=svc.source, store=svc.store,
                                             pixels=svc.pixel_stats, qa_report=svc.qa_report,
                                             provenance=svc.provenance, progress=say, force=force)
        summary["steps"].append("calibrate")

    sensor = inv.sensors[0] if inv.sensors else None
    saturation = 0.9 * sensor.saturation_adu if sensor and sensor.saturation_adu else None
    failed_keys = set(summary.get("calibrate", {}).get("errors", {}))
    if start <= STEPS.index("astrometry"):
        if svc.astrometry_tools is None or svc.astrometry_report is None:
            raise PipelineError("astrométrie non configurée")
        keys = [k for k in summary["groups"] if k not in failed_keys]
        svc.start_log("astrometry")
        solver, catalog = svc.astrometry_tools()
        summary["astrometry"] = run_astrometry(plan, keys, cfg, inv, solver=solver, catalog=catalog,
                                               store=svc.store, provenance=svc.provenance,
                                               qa_report=svc.qa_report, report=svc.astrometry_report,
                                               saturation_adu=saturation, progress=say, force=force)
        summary["steps"].append("astrometry")
        failed_keys |= set(summary["astrometry"]["errors"])

    if start <= STEPS.index("quality"):
        if svc.image_measurer is None:
            raise PipelineError("mesure de la qualité des images non configurée")
        keys = [k for k in summary["groups"] if k not in failed_keys]
        svc.start_log("quality")
        summary["quality"] = run_quality(plan, keys, cfg, measurer=svc.image_measurer, trails=svc.trail_detector,
                                         store=svc.store, provenance=svc.provenance, qa_report=svc.qa_report,
                                         saturation_adu=saturation, progress=say, force=force)
        summary["steps"].append("quality")
        failed_keys |= set(summary["quality"]["errors"])

    if start <= STEPS.index("catalog"):
        if svc.star_catalog is None:
            raise PipelineError("catalogue de référence non configuré")
        keys = [k for k in summary["groups"] if k not in failed_keys]
        svc.start_log("catalog")
        summary["catalog"] = run_catalog(plan, keys, cfg, inv, catalog=svc.star_catalog(), store=svc.store,
                                         provenance=svc.provenance, progress=say, force=force)
        if not summary["catalog"].get("error"):
            summary["catalog"]["vsx"] = run_vsx(cfg, catalog=svc.variable_catalog() if svc.variable_catalog else None,
                                                store=svc.store, provenance=svc.provenance, progress=say, force=force)
        summary["steps"].append("catalog")
        failed_keys |= set(summary["catalog"]["errors"])

    if start <= STEPS.index("photometry"):
        if svc.photometer is None or svc.clock is None:
            raise PipelineError("photométrie non configurée")
        keys = [k for k in summary["groups"] if k not in failed_keys]
        svc.start_log("photometry")
        summary["photometry"] = run_photometry(plan, keys, cfg, inv, measurer=svc.photometer, clock=svc.clock,
                                               store=svc.store, provenance=svc.provenance, progress=say,
                                               force=force)
        summary["steps"].append("photometry")

    if start <= STEPS.index("differential"):
        svc.start_log("differential")
        known = load_known_variables(svc.store)
        summary["differential"] = run_differential(cfg, store=svc.store, provenance=svc.provenance,
                                                   qa_report=svc.qa_report, exclude=known.ids,
                                                   exclude_note=known.note(), progress=say, force=force)
        summary["steps"].append("differential")

    if start <= STEPS.index("detect"):
        svc.start_log("detect")
        summary["detect"] = run_detect(cfg, store=svc.store, provenance=svc.provenance, plotter=svc.plotter,
                                       progress=say, force=force)
        summary["steps"].append("detect")

    if start <= STEPS.index("report"):
        if svc.report_plotter is None or svc.report_renderer is None:
            raise PipelineError("rapport non configuré")
        svc.start_log("report")
        summary["report"] = run_report(cfg, store=svc.store, pixels=svc.pixel_stats, plotter=svc.report_plotter,
                                       renderer=svc.report_renderer, provenance=svc.provenance, progress=say)
        summary["steps"].append("report")
    return summary
