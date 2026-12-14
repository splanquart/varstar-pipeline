"""Use case « quality » with fakes: measures, decisions, cache, P6, partial runs, errors."""

from pathlib import Path

import numpy as np
import pytest

from builders import make_frame_stats, make_settings, sept06_frames
from fakes import FakeReportPlotter, RecordingReportRenderer
from fakes import (FakeClock, FakePhotometer, GOOD_MEASURE, FakeCalibrator, FakeImageMeasurer, FakeMasterBuilder, FakePixelReader,
                   FakeTrailDetector,
                   FakePixelStats, FakePlateSolver, FakeProvenance, FakeStarCatalog, InMemoryArtifactStore,
                   InMemoryFrameSource, InMemoryMasterRepository, RecordingAstrometryReport,
                   RecordingInventoryReport, RecordingMastersReport, RecordingQAReport, RecordingReporter)
from varstar.application.masters import load_plan
from varstar.application.pipeline import PipelineServices, run_pipeline
from varstar.application.quality import load_quality, run_quality
from varstar.domain.quality import ImageMeasure
from varstar.domain.trails import Trail

ROOT = Path("/raw")
H, S = "2021-09-06_H_300s", "2021-09-06_S_300s"
BLURRED = ImageMeasure(**{**GOOD_MEASURE.to_dict(), "fwhm_px": 6.0})


class Run:
    """A pipeline run up to « astrometry » with fakes, then the quality use case on its outputs."""

    def __init__(self, cfg=None, solver=None):
        self.cfg = cfg or make_settings()
        self.store, repo = InMemoryArtifactStore(), InMemoryMasterRepository()
        self.prov = FakeProvenance()
        svc = PipelineServices(
            store=self.store, provenance=self.prov, source=InMemoryFrameSource(sept06_frames()),
            pixel_reader=FakePixelReader(4), pixel_stats=FakePixelStats(default=lambda f: make_frame_stats(516.0),
                                                                        default_image=np.full((16, 16), 40.0)),
            inventory_report=RecordingInventoryReport(), qa_report=RecordingQAReport(),
            masters_report=RecordingMastersReport(), repo=repo, references=None,
            calibration_tools=lambda: (FakeMasterBuilder(repo), FakeCalibrator(self.store)),
            reporter=RecordingReporter(), start_log=lambda step: None,
            astrometry_tools=lambda: (solver or FakePlateSolver(), FakeStarCatalog()),
            astrometry_report=RecordingAstrometryReport(), image_measurer=FakeImageMeasurer(), star_catalog=lambda: FakeStarCatalog(), photometer=FakePhotometer(), clock=FakeClock(),
            report_plotter=FakeReportPlotter(), report_renderer=RecordingReportRenderer())
        self.summary = run_pipeline(ROOT, self.cfg, svc)
        for rel in [r for r in self.store.files if r.startswith(("quality/", "manifests/quality/"))]:
            del self.store.files[rel]
        self.plan = load_plan(self.store)
        self.keys = self.summary["groups"]
        self.reporter = RecordingReporter()

    def quality(self, measurer=None, cfg=None, **kw):
        self.measurer = measurer or FakeImageMeasurer()
        return run_quality(self.plan, kw.pop("keys", self.keys), cfg or self.cfg, measurer=self.measurer,
                           store=self.store, provenance=self.prov, qa_report=RecordingQAReport(),
                           saturation_adu=58000.0, progress=self.reporter.progress, **kw)


@pytest.fixture
def ready():
    return Run()


def test_measures_every_image_and_keeps_the_good_ones(ready):
    out = ready.quality()
    assert (out["n_images"], out["n_ok"], out["n_rejected"], out["n_unsolved"]) == (6, 6, 0, 0)
    assert out["errors"] == {} and out["qa"] == [] and out["rejected"] == []
    (paths,) = ready.measurer.calls                     # one call for every group: parallel in the adapter
    assert len(paths) == 6 and all(p.endswith(".fits") for p in paths)
    assert ready.reporter.lines == ["  qualité de 6 image(s) (2 groupe(s)) …"]
    q = load_quality(ready.store, H)
    row = next(iter(q["images"].values()))
    assert row["status"] == "ok" and row["fwhm_px"] == 2.5 and abs(row["fwhm_arcsec"] - 2.5 * 3.4855) < 0.01
    assert row["segment_id"] == "2021-09-06/1" and row["solved"] and row["calibrated"] in paths
    assert q["settings"]["saturation_adu"] == 58000.0 and q["measurer"] == "mesure fake"
    assert q["reference"]["fwhm_px"] == 2.5 and q["reject_on"] == ["fwhm", "stars", "elongation"]
    qa = ready.store.read_json("qa/qa.json")
    assert qa["quality"] == [] and [r["n_ok"] for r in qa["tables"]["quality"]] == [3, 3]
    assert ready.prov.records["quality"]["measurer"] == "mesure fake"
    assert {i["status"] for i in ready.prov.records["quality"]["images"].values()} == {"ok"}


def test_a_bad_image_is_rejected_and_reported(ready):
    out = ready.quality(FakeImageMeasurer(overrides={"23-14-00_H": BLURRED}))
    assert out["n_rejected"] == 1
    (p6,) = out["qa"]
    assert p6["check"] == "P6" and p6["severity"] == "warning" and "1/3 image(s) écartée(s)" in p6["message"]
    (rej,) = out["rejected"]
    assert rej["group"] == H and "FWHM 6.00 px" in rej["reasons"][0]
    qa = ready.store.read_json("qa/qa.json")
    assert qa["tables"]["quality_rejected"] == out["rejected"]


def test_cache_measures_but_decides_again(ready):
    ready.quality(FakeImageMeasurer(overrides={"23-14-00_H": BLURRED}))
    again = ready.quality()                          # measures unchanged: taken from quality/<group>.json
    assert ready.measurer.calls == [] and all(g["skipped"] for g in again["groups"].values())
    assert again["n_rejected"] == 1
    # A decision setting changed: decided again, still without measuring.
    lax = make_settings(quality={"fwhm_max_factor": 3.0})
    assert ready.quality(cfg=lax)["n_rejected"] == 0 and ready.measurer.calls == []
    # A measuring setting changed, or --force: measured again.
    ready.quality(cfg=make_settings(quality={"detect_sigma": 4.0}))
    assert len(ready.measurer.calls) == 1
    ready.quality(force=True)
    assert len(ready.measurer.calls[0]) == 6


def test_images_without_wcs_are_not_counted_as_rejected():
    r = Run(solver=FakePlateSolver(failing=["_23-04-00_H"]))
    out = r.quality()
    assert (out["n_ok"], out["n_rejected"], out["n_unsolved"]) == (5, 0, 1)
    row = next(v for k, v in load_quality(r.store, H)["images"].items() if "_23-04-00_H" in k)
    assert row["status"] == "unsolved" and row["fwhm_px"] == 2.5 and row["segment_id"] is None


def test_partial_run_keeps_the_other_groups(ready):
    ready.quality(FakeImageMeasurer(overrides={"23-14-00_H": BLURRED}))
    out = ready.quality(keys=[S], force=True)
    assert list(out["groups"]) == [S] and out["n_images"] == 3
    qa = ready.store.read_json("qa/qa.json")
    assert [i["data"]["group"] for i in qa["quality"]] == [H]          # the H rejection is still reported
    assert [r["group"] for r in qa["tables"]["quality"]] == [H, S]


def test_missing_inputs_are_errors(ready):
    del ready.store.files[f"astrometry/{S}.json"]
    out = ready.quality(keys=[H, S, "2099-01-01_H_300s"])
    assert "relancer l'étape « astrometry »" in out["errors"][S]
    assert "relancer l'étape « calibrate »" in out["errors"]["2099-01-01_H_300s"]
    assert list(out["groups"]) == [H]


def test_unreadable_images_are_rejected():
    r = Run()
    out = r.quality(FakeImageMeasurer(default=ImageMeasure.failed("image calibrée introuvable")), keys=[S])
    (p6,) = out["qa"]
    assert p6["severity"] == "error" and out["n_rejected"] == 3
    assert out["rejected"][0]["reasons"] == ["mesure impossible : image calibrée introuvable"]


# --------------------------------------------------------------------------- trails (issue #29)

TRAIL = Trail(0.0, 100.0, 4000.0, 900.0, 2.5, 3.0)


def row_of(store, key, part):
    return next(v for k, v in load_quality(store, key)["images"].items() if part in k)


def test_trails_are_searched_on_the_kept_frames_and_reported(ready):
    det = FakeTrailDetector({"23-14-00_H": [TRAIL]})
    out = ready.quality(trails=det)
    assert out["n_trail_images"] == 1 and out["n_ok"] == 6          # never a rejection
    assert len(det.jobs) == 6 and all(len(j.neighbours) == 2 for j in det.jobs)
    job = next(j for j in det.jobs if "23-14-00_H" in j.calibrated)
    assert all("_H_" in n for n, _ in job.neighbours) and job.wcs.crval
    assert "  traînées de satellites et d'avions sur 6 image(s) …" in ready.reporter.lines
    row = row_of(ready.store, H, "23-14-00_H")
    assert row["status"] == "ok" and Trail.from_dict(row["trail_search"]["trails"][0]) == TRAIL
    assert row_of(ready.store, H, "23-04-00_H")["trail_search"]["trails"] == []
    q = load_quality(ready.store, H)
    assert q["n_trail_images"] == 1 and q["n_trails"] == 1 and q["trails"]["detector"] == "traînées fake"
    (p6,) = out["qa"]
    assert p6["severity"] == "warning" and p6["data"]["criterion"] == "trail"
    assert "1/3 image(s)" in p6["message"] and "jusqu'à 4079 px" in p6["message"]
    qa = ready.store.read_json("qa/qa.json")
    assert [r["n_trail_images"] for r in qa["tables"]["quality"]] == [1, 0]
    assert ready.prov.records["quality"]["trails"]["detector"] == "traînées fake"


def test_rejected_frames_are_neither_searched_nor_neighbours(ready):
    det = FakeTrailDetector()
    ready.quality(FakeImageMeasurer(overrides={"23-14-00_H": BLURRED}), trails=det)
    assert len(det.jobs) == 5
    assert not any("23-14-00_H" in j.calibrated or any("23-14-00_H" in n for n, _ in j.neighbours)
                   for j in det.jobs)
    assert row_of(ready.store, H, "23-14-00_H")["trail_search"] is None


def test_a_frame_alone_in_its_segment_is_not_searched(ready):
    det = FakeTrailDetector()
    clouds = ImageMeasure(**{**GOOD_MEASURE.to_dict(), "n_stars": 10})        # rejected: too few stars
    out = ready.quality(FakeImageMeasurer(overrides={"23-14-00_H": clouds, "23-24-00_H": clouds}), trails=det)
    search = row_of(ready.store, H, "23-04-00_H")["trail_search"]
    assert search["notes"] == ["seule image de son segment : traînées non cherchées"]
    info = next(i for i in out["qa"] if i["severity"] == "info")
    assert info["data"]["criterion"] == "trail_unsearched" and "1/3 image(s)" in info["message"]
    assert "seule image de son segment" in info["message"]


def test_trail_cache_and_failures(ready):
    det = FakeTrailDetector({"23-14-00_H": [TRAIL]})
    ready.quality(trails=det)
    again = FakeTrailDetector()
    assert ready.quality(trails=again)["n_trail_images"] == 1 and again.jobs == []      # taken from the cache
    ready.quality(trails=again, cfg=make_settings(quality={"trail_sigma": 4.0}))
    assert len(again.jobs) == 6
    failing = FakeTrailDetector(failing={"_S_": "image calibrée illisible (x)"})
    out = ready.quality(trails=failing, force=True)
    info = next(i for i in out["qa"] if i["severity"] == "info")
    assert "3/3 image(s)" in info["message"] and "image calibrée illisible (x) (3)" in info["message"]


def test_trails_can_be_switched_off(ready):
    det = FakeTrailDetector({"23-14-00_H": [TRAIL]})
    out = ready.quality(trails=det, cfg=make_settings(quality={"trails": False}))
    assert det.jobs == [] and out["n_trail_images"] == 0 and out["qa"] == []
    assert row_of(ready.store, H, "23-14-00_H")["trail_search"] is None
