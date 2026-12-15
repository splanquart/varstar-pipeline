"""Composition root: instantiates the adapters and gives them to the use cases.

Nothing else in the code base builds an adapter (checked by tests/architecture/test_layers.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from ..adapters.clock import AstropyClock
from ..adapters.config_loader import load_settings, resolve_workdir  # noqa: F401  (used by cli.app)
from ..adapters.console import ConsoleReporter, StepLog
from ..adapters.curve_plot import MatplotlibCurvePlotter
from ..adapters.discovery import FilesystemFrameSource
from ..adapters.fits_io import FitsPixelReader
from ..adapters.image_quality import InternalImageMeasurer
from ..adapters.installation import SystemInstallation
from ..adapters.injector import InternalFrameInjector
from ..adapters.trail_detector import InternalTrailDetector
from ..adapters.library import DiskMasterRepository
from ..adapters.photometer import InternalPhotometer
from ..adapters.pixel_stats import PixelStatsCache
from ..adapters.pixinsight import PixInsightMasters
from ..adapters.provenance import ProvenanceStore
from ..adapters.plate_solver import InternalPlateSolver
from ..adapters.reporting.astrometry_markdown import AstrometryReportAdapter
from ..adapters.reporting.inventory_report import InventoryReportAdapter
from ..adapters.reporting.masters_markdown import MastersReportAdapter
from ..adapters.reporting.html_report import HtmlReportAdapter
from ..adapters.reporting.qa_markdown import QAReportAdapter
from ..adapters.report_plots import MatplotlibReportPlotter
from ..adapters.siril import Siril, SirilError
from ..adapters.siril_calibrator import SirilCalibrator
from ..adapters.siril_masters import SirilMasterBuilder
from ..adapters.star_catalog import CsvStarCatalog, GaiaTapCatalog
from ..adapters.vsx_catalog import CsvVariableCatalog, VizierVsxCatalog
from ..adapters.workspace import Workspace
from ..application import check as check_use_case
from ..application import doctor as doctor_use_case
from ..application import injection as injection_use_case
from ..application import inventory as inventory_use_case
from ..application import pipeline as pipeline_use_case
from ..application import report as report_use_case
from ..application.inventory import InventoryResult
from ..application.pipeline import PipelineServices
from ..application.ports import Progress
from ..domain.calibration import PipelineError
from ..domain.doctor import Diagnostic
from ..domain.model import Inventory
from ..domain.settings import Settings

USER_ERRORS = (PipelineError, SirilError)
"""Errors shown to the user as « ERREUR : … » (no traceback)."""


def _log_level(cfg: Settings) -> str:
    return cfg.runtime.log_level


def run_doctor(config: Path | None, offline: bool = False,
               progress: Progress = lambda message: None) -> Iterator[Diagnostic]:
    """« varstar doctor »: diagnostics of the installation, one by one; nothing is written."""
    default = Path("config.yaml")
    ignored = str(default) if config is None and default.is_file() else None
    return doctor_use_case.run_doctor(lambda: load_settings(config), SystemInstallation(),
                                      config=None if config is None else str(config), ignored_config=ignored,
                                      offline=offline, progress=progress)


def step_log(workdir: Path, cfg: Settings) -> StepLog:
    return StepLog(workdir, _log_level(cfg))


def load_inventory(source: Path, cfg: Settings, exclude: list[Path] | None = None) -> Inventory:
    """Inventory of a source folder (headers + ADU scale), nothing written."""
    return inventory_use_case.load_inventory(FilesystemFrameSource(), FitsPixelReader(), source, cfg, exclude)


def run_inventory(source: Path, cfg: Settings, workdir: Path, force: bool = False) -> InventoryResult:
    workdir.mkdir(parents=True, exist_ok=True)
    step_log(workdir, cfg).start("inventory")
    return inventory_use_case.run_inventory(
        source.resolve(), cfg, store=Workspace(workdir), provenance=ProvenanceStore(workdir),
        source=FilesystemFrameSource(), pixels=FitsPixelReader(), report=InventoryReportAdapter(), force=force)


def run_checks(source: Path, cfg: Settings, workdir: Path, raw: bool = True) -> dict[str, Any]:
    """« varstar check »: header (+ raw pixel) checks, qa/qa.json and qa/qa.md."""
    workdir.mkdir(parents=True, exist_ok=True)
    step_log(workdir, cfg).start("check")
    inv = load_inventory(source, cfg, exclude=[workdir])
    reporter = ConsoleReporter()
    return check_use_case.run_checks(inv, cfg, store=Workspace(workdir),
                                     pixels=PixelStatsCache.from_config(workdir, cfg, reporter.progress),
                                     report=QAReportAdapter(), raw=raw, progress=reporter.progress)


def pipeline_services(source: Path, cfg: Settings, workdir: Path) -> PipelineServices:
    reporter = ConsoleReporter()

    def calibration_tools():
        siril = Siril.from_config(cfg, workdir)   # raises SirilError when siril-cli is missing
        return SirilMasterBuilder(siril, library, workdir / "siril", cfg), SirilCalibrator(siril, workdir)

    library = DiskMasterRepository(Path(cfg.paths.library).expanduser())

    def astrometry_tools():
        a = cfg.astrometry
        catalog = (GaiaTapCatalog(library.root / "catalogs", a.tap_urls) if a.catalog == "gaia"
                   else CsvStarCatalog(Path(a.catalog)))
        return InternalPlateSolver(cfg.runtime.processes), catalog

    def star_catalog():
        source = cfg.catalog.source
        return (GaiaTapCatalog(library.root / "catalogs", cfg.astrometry.tap_urls) if source == "gaia_dr3"
                else CsvStarCatalog(Path(source)))

    def variable_catalog():
        source = cfg.catalog.vsx_source
        if source == "none":
            return None
        return (VizierVsxCatalog(library.root / "catalogs", cfg.catalog.vsx_urls) if source == "vizier"
                else CsvVariableCatalog(Path(source)))

    return PipelineServices(
        store=Workspace(workdir), provenance=ProvenanceStore(workdir), source=FilesystemFrameSource(),
        pixel_reader=FitsPixelReader(), pixel_stats=PixelStatsCache.from_config(workdir, cfg, reporter.progress),
        inventory_report=InventoryReportAdapter(), qa_report=QAReportAdapter(),
        masters_report=MastersReportAdapter(), repo=library,
        references=PixInsightMasters.from_config(cfg, source.resolve()), calibration_tools=calibration_tools,
        reporter=reporter, start_log=step_log(workdir, cfg).start, astrometry_tools=astrometry_tools,
        astrometry_report=AstrometryReportAdapter(), image_measurer=InternalImageMeasurer(cfg.runtime.processes),
        trail_detector=InternalTrailDetector(cfg.runtime.processes), star_catalog=star_catalog,
        photometer=InternalPhotometer(cfg.runtime.processes),
        clock=AstropyClock(), variable_catalog=variable_catalog, plotter=MatplotlibCurvePlotter(),
        report_plotter=MatplotlibReportPlotter(), report_renderer=HtmlReportAdapter())


def run_pipeline(source: Path, cfg: Settings, workdir: Path, from_step: str = "inventory",
                 sessions: list[str] | None = None, filters: list[str] | None = None,
                 force: bool = False) -> dict[str, Any]:
    """« varstar run »."""
    pipeline_use_case.check_step(from_step)
    workdir.mkdir(parents=True, exist_ok=True)
    return pipeline_use_case.run_pipeline(source, cfg, pipeline_services(source, cfg, workdir), from_step,
                                          sessions, filters, force)


def report_settings(workdir: Path) -> Settings:
    """Configuration of a work directory: its config.used.yaml (written by the step « inventory »), else the
    defaults."""
    used = workdir / "config.used.yaml"
    return load_settings(used if used.exists() else None)


def run_report(workdir: Path) -> dict[str, Any]:
    """« varstar report »: report.html again from the outputs already written, nothing recomputed."""
    if not (workdir / "inventory.json").exists() and not (workdir / "provenance.json").exists():
        raise PipelineError(f"{workdir} n'est pas un dossier de travail de varstar (ni inventory.json ni "
                            "provenance.json)")
    cfg = report_settings(workdir)
    step_log(workdir, cfg).start("report")
    reporter = ConsoleReporter()
    return report_use_case.run_report(cfg, store=Workspace(workdir), pixels=PixelStatsCache.from_config(
        workdir, cfg, reporter.progress), plotter=MatplotlibReportPlotter(), renderer=HtmlReportAdapter(),
        provenance=ProvenanceStore(workdir), progress=reporter.progress)


def run_injection(workdir: Path, force: bool = False) -> dict[str, Any]:
    """« varstar inject »: injection test on the outputs of a complete run, in <workdir>/injection/."""
    if not (workdir / "inventory.json").exists():
        raise PipelineError(f"{workdir} n'est pas un dossier de travail de varstar (inventory.json absent) : lancer "
                            "d'abord « varstar run »")
    cfg = report_settings(workdir)
    root = Path(json.loads((workdir / "inventory.json").read_text(encoding="utf-8"))["root"])
    if not root.exists():
        raise PipelineError(f"dossier source {root} introuvable (en-têtes des images brutes nécessaires)")
    inj = workdir / injection_use_case.INJECTION_DIR
    inj.mkdir(parents=True, exist_ok=True)
    step_log(inj, cfg).start("inject")
    inv = load_inventory(root, cfg, exclude=[workdir])
    reporter = ConsoleReporter()
    return injection_use_case.run_injection(
        cfg, inv, main=Workspace(workdir), store=Workspace(inj), injector=InternalFrameInjector(cfg.runtime.processes),
        photometer=InternalPhotometer(cfg.runtime.processes), clock=AstropyClock(), provenance=ProvenanceStore(inj),
        qa_report=QAReportAdapter(), progress=reporter.progress, force=force)
