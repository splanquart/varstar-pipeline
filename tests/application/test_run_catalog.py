"""Use case « catalog » with fakes: field of the kept images, epoch, outputs, cache, errors."""

import math
from pathlib import Path

import numpy as np
import pytest

from builders import make_frame_stats, make_settings, sept06_frames
from fakes import FakeReportPlotter, RecordingReportRenderer
from fakes import (FakeClock, FakePhotometer, GOOD_MEASURE, FakeCalibrator, FakeImageMeasurer, FakeMasterBuilder, FakePixelReader,
                   FakePixelStats, FakePlateSolver, FakeProvenance, FakeStarCatalog, InMemoryArtifactStore,
                   InMemoryFrameSource, InMemoryMasterRepository, RecordingAstrometryReport,
                   RecordingInventoryReport, RecordingMastersReport, RecordingQAReport, RecordingReporter)
from varstar.application.catalog import (MANIFEST_REL, NEIGHBORS_REL, STARS_REL, SUMMARY_REL, load_catalog,
                                         run_catalog)
from varstar.application.inventory import load_inventory
from varstar.application.masters import load_plan
from varstar.application.pipeline import PipelineServices, run_pipeline
from varstar.domain.astrometry import CatalogStars
from varstar.domain.catalog import julian_year
from varstar.domain.quality import ImageMeasure

ROOT = Path("/raw")
H, S = "2021-09-06_H_300s", "2021-09-06_S_300s"
BLURRED = ImageMeasure(**{**GOOD_MEASURE.to_dict(), "fwhm_px": 6.0})
FWHM_ARCSEC = 2.5 * 3.4855                  # GOOD_MEASURE on the fake WCS: ≈ 8.7″ → aperture 13″, annulus 35–61″


def offset(east=0.0, north=0.0, ra0=60.44, dec0=36.11):
    return ra0 + east / 3600 / math.cos(math.radians(dec0)), dec0 + north / 3600


def gaia_field() -> CatalogStars:
    """Five stars near the centre of the fake WCS, and one far outside the 4° × 2.7° field."""
    pos = [offset(), offset(east=15), offset(north=500), offset(north=-900), offset(east=600), offset(east=40000)]
    return CatalogStars(np.array([p[0] for p in pos]), np.array([p[1] for p in pos]),
                        np.array([10.0, 12.0, 14.0, 16.0, 13.0, 9.0]), "Gaia DR3 (fake)",
                        ("1", "2", "3", "4", "5", "6"), pmra=np.array([100.0, 0, 0, 0, np.nan, 0]),
                        pmdec=np.zeros(6), bp_rp=np.array([0.8, 1.0, np.nan, 1.5, 0.9, 0.4]))


class Run:
    """A pipeline run up to « quality » with fakes, then the catalog use case on its outputs."""

    def __init__(self, cfg=None, solver=None, measurer=None):
        self.cfg = cfg or make_settings()
        self.store, repo = InMemoryArtifactStore(), InMemoryMasterRepository()
        self.prov = FakeProvenance()
        self.source = InMemoryFrameSource(sept06_frames())
        svc = PipelineServices(
            store=self.store, provenance=self.prov, source=self.source, pixel_reader=FakePixelReader(4),
            pixel_stats=FakePixelStats(default=lambda f: make_frame_stats(516.0), default_image=np.full((16, 16), 40.0)),
            inventory_report=RecordingInventoryReport(), qa_report=RecordingQAReport(),
            masters_report=RecordingMastersReport(), repo=repo, references=None,
            calibration_tools=lambda: (FakeMasterBuilder(repo), FakeCalibrator(self.store)),
            reporter=RecordingReporter(), start_log=lambda step: None,
            astrometry_tools=lambda: (solver or FakePlateSolver(), FakeStarCatalog()),
            astrometry_report=RecordingAstrometryReport(), image_measurer=measurer or FakeImageMeasurer(),
            star_catalog=lambda: FakeStarCatalog(), photometer=FakePhotometer(), clock=FakeClock(),
            report_plotter=FakeReportPlotter(), report_renderer=RecordingReportRenderer())
        self.summary = run_pipeline(ROOT, self.cfg, svc)
        for rel in [r for r in self.store.files if r.startswith(("catalog/", "manifests/catalog"))]:
            del self.store.files[rel]
        self.plan = load_plan(self.store)
        self.inv = load_inventory(self.source, FakePixelReader(4), ROOT, self.cfg)
        self.keys = self.summary["groups"]
        self.reporter = RecordingReporter()

    def catalog(self, catalog=None, cfg=None, **kw):
        self.gaia = catalog or FakeStarCatalog(gaia_field())
        return run_catalog(self.plan, kw.pop("keys", self.keys), cfg or self.cfg, self.inv, catalog=self.gaia,
                           store=self.store, provenance=self.prov, progress=self.reporter.progress, **kw)


@pytest.fixture
def ready():
    return Run()


def test_builds_the_catalogue_of_the_field(ready):
    out = ready.catalog()
    assert out["errors"] == {} and not out["skipped"]
    # One cone over the field, deep enough for the neighbours (G 14.5 + 2.5).
    ((ra, dec, radius, mag),) = ready.gaia.calls
    assert (ra, dec) == pytest.approx((60.44, 36.11), abs=0.01) and 2.4 < radius < 2.6 and mag == 17.0
    stars, neighbors = load_catalog(ready.store)
    assert [s["source_id"] for s in stars] == ["1", "2", "5", "3"]     # G < 14.5, inside, brightest first
    by_id = {s["source_id"]: s for s in stars}
    assert by_id["1"]["contaminated"] == "true" and by_id["2"]["contaminated"] == "true"   # 15″ apart
    assert by_id["3"]["contaminated"] == "false" and by_id["3"]["bp_rp"] == ""
    assert {s["n_images"] for s in stars} == {"6"}
    # Positions at the mean date of the images (sept06 2021): star 1 moves 100 mas/yr east for ≈ 5.7 yr.
    epoch = julian_year(sept06_frames()[0].date_obs)
    assert out["epoch"] == pytest.approx(epoch, abs=0.01)
    moved = (float(by_id["1"]["ra"]) - 60.44) * math.cos(math.radians(36.11)) * 3.6e6
    assert moved == pytest.approx(100 * (epoch - 2016.0), rel=1e-3)
    assert float(by_id["5"]["ra"]) == pytest.approx(offset(east=600)[0])        # NaN proper motion: not moved
    assert {(n["source_id"], n["neighbor_id"]) for n in neighbors} == {("1", "2"), ("2", "1")}
    summary = ready.store.read_json(SUMMARY_REL)
    assert summary["n_stars"] == 4 and summary["n_contaminated"] == 2 and summary["n_images"] == 6
    assert summary["fwhm_median_arcsec"] == pytest.approx(FWHM_ARCSEC, abs=0.01)
    assert summary["source"] == "catalogue fake" and summary["groups"] == [H, S]
    assert out["n_stars"] == 4 and ready.store.read_json(MANIFEST_REL)["fingerprint"] == summary["fingerprint"]
    assert ready.prov.records["catalog"]["n_stars"] == 4
    assert ready.reporter.lines[0].startswith("  catalogue : catalogue fake, cône de 2.4")
    assert ready.reporter.lines[1].startswith("  4 étoiles G < 14.5 sur 6 image(s) (époque 2021.6")


def test_second_run_is_skipped_unless_something_changed(ready):
    ready.catalog()
    again = ready.catalog()
    assert again["skipped"] and ready.gaia.calls == [] and again["n_stars"] == 4
    assert ready.reporter.lines[-1] == "  catalogue inchangé : 4 étoiles (G < 14.5)"
    assert not ready.catalog(force=True)["skipped"]
    deeper = make_settings(catalog={"mag_limit_g": 16.5})
    out = ready.catalog(cfg=deeper)
    assert not out["skipped"] and out["n_stars"] == 5 and ready.gaia.calls[0][3] == 19.0
    # A wider annulus changes the radii (fingerprint), and the outputs.
    assert not ready.catalog(cfg=make_settings(photometry={"annulus_out": 8.0}))["skipped"]
    del ready.store.files[STARS_REL]                              # output removed: built again
    assert not ready.catalog()["skipped"]


def test_only_the_kept_images_make_the_field():
    r = Run(measurer=FakeImageMeasurer(overrides={"23-14-00_H": BLURRED}))
    out = r.catalog()
    assert out["n_images"] == 5
    stars, _ = load_catalog(r.store)
    assert {s["n_images"] for s in stars} == {"5"}


def test_images_without_wcs_are_left_out():
    r = Run(solver=FakePlateSolver(failing=["_23-04-00_H"]))
    assert r.catalog()["n_images"] == 5


def test_groups_without_quality_are_errors_and_others_still_count(ready):
    del ready.store.files[f"quality/{S}.json"]
    out = ready.catalog()
    assert "relancer l'étape « quality »" in out["errors"][S] and out["groups"] == [H] and out["n_images"] == 3
    # A run on one group keeps the field of every group already measured.
    ready2 = Run()
    out = ready2.catalog(keys=[S])
    assert out["groups"] == [H, S] and out["n_images"] == 6


def test_no_kept_image_writes_nothing():
    r = Run(measurer=FakeImageMeasurer(default=ImageMeasure.failed("illisible")))
    out = r.catalog()
    assert out["n_stars"] == 0 and "aucune image retenue" in out["error"]
    assert r.gaia.calls == [] and not r.store.exists(STARS_REL) and load_catalog(r.store) is None
    assert r.reporter.lines == ["  catalogue impossible : aucune image retenue par l'étape « quality » : "
                                "pas de champ pour le catalogue"]


def test_no_fwhm_writes_nothing(ready):
    # Kept images without FWHM in arcsec (no pixel scale): the radii cannot be placed.
    for key in (H, S):
        q = ready.store.read_json(f"quality/{key}.json")
        for row in q["images"].values():
            row["fwhm_arcsec"] = None
        ready.store.write_json(f"quality/{key}.json", q)
    r = ready
    out = r.catalog()
    assert "FWHM" in out["error"] and not r.store.exists(NEIGHBORS_REL)


def test_a_catalogue_without_proper_motions_or_dates(ready, caplog):
    caplog.set_level("INFO", logger="varstar")
    plain = gaia_field()
    plain = CatalogStars(plain.ra, plain.dec, plain.mag, "fichier cat.csv", plain.ids)
    out = ready.catalog(FakeStarCatalog(plain))
    assert out["n_stars"] == 4 and not out["with_proper_motion"]
    assert "sans mouvements propres" in caplog.text
    for key in (H, S):                               # no readable date: Gaia epoch kept, with a warning
        sol = ready.store.read_json(f"astrometry/{key}.json")
        for row in sol["images"].values():
            row["time"] = None
        ready.store.write_json(f"astrometry/{key}.json", sol)
    assert ready.catalog(FakeStarCatalog(plain))["epoch"] == 2016.0
    assert "aucune date d'observation lisible" in caplog.text
