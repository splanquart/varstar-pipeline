"""Use case « run » with in-memory fakes: order of the steps, ``--from``, errors."""

from pathlib import Path

import numpy as np
import pytest

from builders import make_frame_stats, make_settings, sept06_frames
from fakes import (FakeClock, FakeCalibrator, FakeCurvePlotter, FakeImageMeasurer, FakeMasterBuilder, FakePhotometer,
                   FakePixelReader, FakePixelStats, FakePlateSolver,
                   FakeProvenance, FakeReportPlotter, FakeStarCatalog, FakeVariableCatalog, InMemoryArtifactStore, InMemoryFrameSource,
                   InMemoryMasterRepository, RecordingAstrometryReport, RecordingInventoryReport,
                   RecordingMastersReport, RecordingQAReport, RecordingReporter, RecordingReportRenderer)
from varstar.application.pipeline import STEPS, PipelineServices, check_step, run_pipeline
from varstar.domain.calibration import PipelineError
from varstar.domain.model import LIGHT
from varstar.domain.vsx import VsxStars

ROOT = Path("/raw")


@pytest.fixture
def svc():
    store, repo = InMemoryArtifactStore(), InMemoryMasterRepository()
    tools = {"calls": 0}

    def calibration_tools():
        tools["calls"] += 1
        return FakeMasterBuilder(repo), FakeCalibrator(store)

    logs = []
    s = PipelineServices(
        store=store, provenance=FakeProvenance(), source=InMemoryFrameSource(sept06_frames()),
        pixel_reader=FakePixelReader(4), pixel_stats=FakePixelStats(default=lambda f: make_frame_stats(516.0),
                                   default_image=np.full((16, 16), 40.0)),
        inventory_report=RecordingInventoryReport(), qa_report=RecordingQAReport(),
        masters_report=RecordingMastersReport(), repo=repo, references=None, calibration_tools=calibration_tools,
        reporter=RecordingReporter(), start_log=logs.append,
        astrometry_tools=lambda: (FakePlateSolver(), FakeStarCatalog()), astrometry_report=RecordingAstrometryReport(),
        image_measurer=FakeImageMeasurer(), star_catalog=lambda: FakeStarCatalog(), photometer=FakePhotometer(), clock=FakeClock(),
        variable_catalog=lambda: FakeVariableCatalog(VsxStars.from_rows([{"vsx_name": "NSV 1", "ra": 60.44 + 1 / 3600,
                                                                          "dec": 36.11, "vsx_type": "EW"}])),
        plotter=FakeCurvePlotter(), report_plotter=FakeReportPlotter(), report_renderer=RecordingReportRenderer())
    s.logs, s.tools = logs, tools
    return s


def test_full_run(svc):
    summary = run_pipeline(ROOT, make_settings(), svc)
    assert summary["steps"] == STEPS
    assert summary["groups"] == ["2021-09-06_H_300s", "2021-09-06_S_300s"]
    assert svc.logs == ["inventory", "masters", "calibrate", "astrometry", "quality", "catalog", "photometry",
                        "differential", "detect", "report"]
    assert summary["report"]["path"] == "report.html" and svc.store.exists("report.html")
    assert set(summary["calibrate"]["results"]) == set(summary["groups"])
    assert summary["plan"] == svc.store.read_json("masters/plan.json")
    assert {"inventory.json", "qa/qa.json", "masters/plan.json"} <= set(svc.store.files)
    assert svc.reporter.lines[0] == "  masters pour sept06 / H …"
    assert "  calibration sept06 / S (3 images) …" in svc.reporter.lines
    lines = svc.reporter.lines
    first = next(i for i, line in enumerate(lines) if line.startswith("  astrométrie de 6 image(s)"))
    assert lines[first + 1] == "  qualité de 6 image(s) (2 groupe(s)) …"
    assert lines[first + 2].startswith("  catalogue : catalogue fake, cône de")
    assert lines[first + 3].startswith("  1 étoiles G < 14.5 sur 6 image(s)")
    assert lines[first + 4].startswith("  variables connues : VSX fake, cône de")
    assert lines[first + 5].startswith("  1 variable(s) connue(s) VSX parmi les étoiles du catalogue (1 entrée(s)")
    assert lines[first + 6] == "  photométrie de 6 image(s) (2 groupe(s), 1 étoiles au catalogue) …"
    assert lines[first + 7].startswith("  6 mesure(s) sur 6 image(s), 0 exclue(s)")
    assert lines[first + 8].startswith("  différentiel H : 3 image(s), 1 étoile(s)")
    assert summary["astrometry"]["n_solved"] == 6
    assert summary["quality"]["n_ok"] == 6
    assert summary["catalog"]["n_stars"] == 1 and svc.store.exists("catalog/stars.csv")
    # The known variable of the field (VSX) never serves as a comparison star.
    vsx = summary["catalog"]["vsx"]
    assert vsx["status"] == "ok" and vsx["by_position"] == 1
    known = svc.store.read_csv("catalog/vsx.csv")[0]["source_id"]
    assert summary["differential"]["known_variables"] == {"excluded": [known], "n_excluded": {"H": 1, "S": 1},
                                                          "note": ""}
    assert summary["photometry"]["n_measures"] == 6 and svc.store.exists("photometry/raw_measurements.parquet")
    # One catalogue star: fewer comparison stars than differential.min_comparisons, every frame rejected (D1).
    assert summary["differential"]["n_frames"] == 6 and summary["differential"]["n_rejected"] == 6
    assert [i["check"] for i in summary["differential"]["qa"]] == ["D1", "D1"]
    assert svc.source.scans == 1          # the inventory built by the first step is reused


def test_resume_from_calibrate_uses_the_saved_plan(svc, cfg):
    run_pipeline(ROOT, cfg, svc)
    svc.logs.clear()
    again = run_pipeline(ROOT, cfg, svc, "calibrate")
    assert again["steps"] == ["calibrate", "astrometry", "quality", "catalog", "photometry", "differential", "detect", "report"]
    assert svc.logs == ["calibrate", "astrometry", "quality", "catalog", "photometry", "differential", "detect", "report"]
    assert again["differential"]["skipped"]                # same measures, same settings
    assert again["catalog"]["skipped"]                     # same images, same WCS, same settings
    assert all(g["skipped"] for g in again["photometry"]["groups"].values())
    assert all(r["skipped"] for r in again["calibrate"]["results"].values())


def test_resume_without_plan_is_an_error(svc, cfg):
    with pytest.raises(PipelineError, match="plan des masters absent"):
        run_pipeline(ROOT, cfg, svc, "calibrate")


def test_selection(svc, cfg):
    summary = run_pipeline(ROOT, cfg, svc, sessions=["sept06"], filters=["S"])
    assert summary["groups"] == ["2021-09-06_S_300s"]
    with pytest.raises(PipelineError, match="inconnue"):
        run_pipeline(ROOT, cfg, svc, sessions=["sept99"])
    with pytest.raises(PipelineError, match="Aucun groupe"):
        run_pipeline(ROOT, cfg, svc, filters=["O"])


def test_unknown_step(svc, cfg):
    with pytest.raises(PipelineError, match="Étape inconnue : photo"):
        run_pipeline(ROOT, cfg, svc, "photo")
    assert check_step("masters") == 2


def test_resume_from_quality(svc, cfg):
    run_pipeline(ROOT, cfg, svc)
    again = run_pipeline(ROOT, cfg, svc, "quality")
    assert again["steps"] == ["quality", "catalog", "photometry", "differential", "detect", "report"] and again["quality"]["n_ok"] == 6
    assert all(g["skipped"] for g in again["quality"]["groups"].values())   # measures taken from the cache
    svc.image_measurer = None
    with pytest.raises(PipelineError, match="qualité des images non configurée"):
        run_pipeline(ROOT, cfg, svc, "quality")


def test_resume_from_catalog(svc, cfg):
    run_pipeline(ROOT, cfg, svc)
    again = run_pipeline(ROOT, cfg, svc, "catalog", force=True)
    assert again["steps"] == ["catalog", "photometry", "differential", "detect", "report"] and not again["catalog"]["skipped"] and again["catalog"]["n_stars"] == 1
    svc.star_catalog = None
    with pytest.raises(PipelineError, match="catalogue de référence non configuré"):
        run_pipeline(ROOT, cfg, svc, "catalog")


def test_resume_from_photometry(svc, cfg):
    run_pipeline(ROOT, cfg, svc)
    again = run_pipeline(ROOT, cfg, svc, "photometry")
    assert again["steps"] == ["photometry", "differential", "detect", "report"] and again["photometry"]["n_measures"] == 6
    svc.photometer = None
    with pytest.raises(PipelineError, match="photométrie non configurée"):
        run_pipeline(ROOT, cfg, svc, "photometry")


def test_resume_from_differential(svc, cfg):
    run_pipeline(ROOT, cfg, svc)
    again = run_pipeline(ROOT, cfg, svc, "differential", force=True)
    assert again["steps"] == ["differential", "detect", "report"] and not again["differential"]["skipped"]
    assert svc.store.exists("photometry/lightcurves.parquet")


def test_resume_from_report(svc, cfg):
    """``--from report``: the report alone, from the outputs already written."""
    run_pipeline(ROOT, cfg, svc)
    svc.logs.clear()
    summary = run_pipeline(ROOT, cfg, svc, "report")
    assert summary["steps"] == ["report"] and svc.logs == ["report"]
    assert len(svc.report_renderer.reports) == 2


def test_report_not_configured(svc, cfg):
    svc.report_plotter = None
    with pytest.raises(PipelineError, match="rapport non configuré"):
        run_pipeline(ROOT, cfg, svc)


def test_no_light_no_group(svc, cfg):
    svc.source.frames = [f for f in sept06_frames() if f.imagetyp != LIGHT]
    with pytest.raises(PipelineError, match="Aucun groupe"):
        run_pipeline(ROOT, cfg, svc)
    assert svc.tools["calls"] == 0         # Siril is never started for nothing
