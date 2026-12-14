"""Use case « inject » with fakes (issue #26): copies requested, injection work directory, steps, rates, cache."""

import math
from pathlib import Path

import numpy as np
import pytest

from builders import make_frame_stats, make_settings, sept06_frames
from fakes import (FakeCalibrator, FakeClock, FakeFrameInjector, FakeImageMeasurer, FakeMasterBuilder,
                   FakePhotometer, FakePixelReader, FakePixelStats, FakePlateSolver, FakeProvenance,
                   FakeReportPlotter, FakeStarCatalog, InMemoryArtifactStore, InMemoryFrameSource,
                   InMemoryMasterRepository, RecordingAstrometryReport, RecordingInventoryReport,
                   RecordingMastersReport, RecordingQAReport, RecordingReporter, RecordingReportRenderer)
from varstar.application.catalog import STARS_REL
from varstar.application.differential import LIGHTCURVES_REL
from varstar.application.injection import (FAKES_REL, MANIFEST_REL, STARS_OUT_REL, SUMMARY_REL, load_injection,
                                           run_injection)
from varstar.application.inventory import load_inventory
from varstar.application.photometry import MEASUREMENTS_REL
from varstar.application.pipeline import PipelineServices, run_pipeline
from varstar.application.quality import quality_rel
from varstar.domain.astrometry import CatalogStars
from varstar.domain.injection import FakeStar, gaussian_fraction

ROOT = Path("/raw")
H = "2021-09-06_H_300s"


def offset(east=0.0, north=0.0, ra0=60.44, dec0=36.11):
    return ra0 + east / 3600 / math.cos(math.radians(dec0)), dec0 + north / 3600


def gaia_field() -> CatalogStars:
    pos = [offset(), offset(east=15), offset(north=900), offset(east=1000, north=-200)]
    return CatalogStars(np.array([p[0] for p in pos]), np.array([p[1] for p in pos]),
                        np.array([10.0, 12.0, 14.0, 13.0]), "Gaia DR3 (fake)", ("1", "2", "3", "5"),
                        pmra=np.zeros(4), pmdec=np.zeros(4), bp_rp=np.array([0.8, 1.0, np.nan, 0.9]))


SMALL = {"g_bins": [9, 10, 11], "amplitudes": [0, 0.2], "stars_per_cell": 1}


class Main:
    """A complete run with fakes (inventory → report), then « inject » in its own work directory."""

    def __init__(self, **sections):
        self.cfg = make_settings(injection=SMALL, differential={"min_comparisons": 1}, detection={"min_points": 3},
                                 **sections)
        self.store, repo = InMemoryArtifactStore(Path("/work")), InMemoryMasterRepository()
        self.source = InMemoryFrameSource(sept06_frames())
        svc = PipelineServices(
            store=self.store, provenance=FakeProvenance(), source=self.source, pixel_reader=FakePixelReader(4),
            pixel_stats=FakePixelStats(default=lambda f: make_frame_stats(516.0),
                                       default_image=np.full((16, 16), 40.0)),
            inventory_report=RecordingInventoryReport(), qa_report=RecordingQAReport(),
            masters_report=RecordingMastersReport(), repo=repo, references=None,
            calibration_tools=lambda: (FakeMasterBuilder(repo), FakeCalibrator(self.store)),
            reporter=RecordingReporter(), start_log=lambda step: None,
            astrometry_tools=lambda: (FakePlateSolver(), FakeStarCatalog()),
            astrometry_report=RecordingAstrometryReport(), image_measurer=FakeImageMeasurer(),
            star_catalog=lambda: FakeStarCatalog(gaia_field()), photometer=FakePhotometer(), clock=FakeClock(),
            report_plotter=FakeReportPlotter(), report_renderer=RecordingReportRenderer())
        run_pipeline(ROOT, self.cfg, svc)
        self.inv = load_inventory(self.source, FakePixelReader(4), ROOT, self.cfg)
        self.inj = InMemoryArtifactStore(Path("/work/injection"))
        self.prov = FakeProvenance()
        self.reporter = RecordingReporter()

    def inject(self, injector=None, **kw):
        self.injector = injector or FakeFrameInjector(self.inj)
        self.photometer = FakePhotometer()
        return run_injection(self.cfg, self.inv, main=self.store, store=self.inj, injector=self.injector,
                             photometer=self.photometer, clock=FakeClock(), provenance=self.prov,
                             qa_report=RecordingQAReport(), progress=self.reporter.progress, **kw)


@pytest.fixture(scope="module")
def done():
    m = Main()
    m.writes_before = list(m.store.writes)
    m.out = m.inject()
    return m


def test_copies_of_every_kept_frame_with_the_artificial_stars(done):
    out, jobs = done.out, done.injector.jobs
    assert "error" not in out and out["n_stars"] == 4 and out["n_frames"] == 6
    assert len(jobs) == 6
    q = done.store.read_json(quality_rel(H))
    sources = {r["calibrated"] for r in q["images"].values()}
    assert {j.source for j in jobs if H in j.target} == sources
    assert all(j.target.startswith(f"/work/injection/frames/{H}/") or "/S_" in j.target or "_S_" in j.target
               for j in jobs)
    assert all(Path(j.target).name == Path(j.source).name for j in jobs)
    assert all(j.x.size == 4 and j.fwhm_px == 2.5 for j in jobs)
    # Flux of the constant star: the zero point of the frame (mag_inst − G of the clean real stars), set so
    # that the main aperture holds it.
    fakes = done.inj.read_json(FAKES_REL)["stars"]
    const = [i for i, f in enumerate(fakes) if f["amplitude"] == 0]
    zp = np.median([-2.5 * math.log10(10000.0) - g for g in (14.0, 13.0)])       # stars 3 and 5 (1, 2 contaminated)
    j = jobs[0]
    for i in const:
        assert j.flux[i] * gaussian_fraction(1.5) == pytest.approx(10 ** (-0.4 * (fakes[i]["g"] + zp)))
    varying = [i for i, f in enumerate(fakes) if f["amplitude"] == 0.2]
    assert len({round(float(jb.flux[varying[0]]), 3) for jb in jobs}) > 1
    assert len({jb.seed for jb in jobs}) == 6


def test_flux_matched_in_the_aperture_that_measures_the_star():
    """The main run measures G 9–10 in H with the 1 × FWHM aperture (D31): the flux of those artificial stars is
    matched in that aperture, every other one in the main aperture (1.5 × FWHM)."""
    m = Main()
    dif = m.store.read_json("photometry/differential.json")
    dif["filters"]["H"]["apertures"] = {"enabled": True, "main": 1.5, "bins": [
        {"mag_min": 9.0, "mag_max": 10.0, "aperture": 1.0}, {"mag_min": 10.0, "mag_max": 11.0, "aperture": 1.5}]}
    m.store.write_json("photometry/differential.json", dif)
    out = m.inject()
    assert out["apertures"]["H"] == [[9.0, 10.0, 1.0]] and out["apertures"]["S"] == []
    fakes = [FakeStar.from_dict(f) for f in m.inj.read_json(FAKES_REL)["stars"]]
    zp = np.median([-2.5 * math.log10(10000.0) - g for g in (14.0, 13.0)])   # same flux in every aperture (fake)
    for j in m.injector.jobs:
        for i, f in enumerate(fakes):
            if f.amplitude:
                continue
            k = 1.0 if f.g < 10 and "_H_" in j.target else 1.5
            assert j.flux[i] * gaussian_fraction(k) == pytest.approx(10 ** (-0.4 * (f.g + zp)))
            assert j.flux[i] * gaussian_fraction(2.5 - k) != pytest.approx(10 ** (-0.4 * (f.g + zp)))


def test_injection_work_directory_and_the_main_one_untouched(done):
    assert done.store.writes == done.writes_before                  # nothing written in the main work directory
    q = done.inj.read_json(quality_rel(H))
    assert all(r["calibrated"].startswith("/work/injection/frames/") for r in q["images"].values())
    stars = done.inj.read_csv(STARS_REL)
    assert sorted(s["source_id"] for s in stars[:4]) == ["1", "2", "3", "5"]   # catalogue order (by G)
    assert [s["source_id"] for s in stars][4:] == ["inj-0001", "inj-0002", "inj-0003", "inj-0004"]
    # The steps ran on the copies.
    assert all(j.calibrated.startswith("/work/injection/frames/") for j in done.photometer.jobs)
    t = done.inj.read_table(MEASUREMENTS_REL)
    assert {s for s in t["source_id"] if s.startswith("inj-")} == {"inj-0001", "inj-0002", "inj-0003", "inj-0004"}
    lc = done.inj.read_table(LIGHTCURVES_REL)
    fake = np.array([s.startswith("inj-") for s in lc["source_id"]])
    assert fake.any() and not lc["comparison"][fake].any()           # never comparison stars
    assert "inject" in done.prov.records and done.prov.records["inject"]["n_frames"] == 6


def test_rates_and_tables(done):
    s = done.inj.read_json(SUMMARY_REL)
    assert s["n_stars"] == 4 and s["measured_per_filter"] == {"H": 4, "S": 4}
    assert [(c["g_lo"], c["amplitude"], c["n_injected"], c["n_measured"]) for c in s["cells"]] == [
        (9, 0, 1, 1), (9, 0.2, 1, 1), (10, 0, 1, 1), (10, 0.2, 1, 1)]
    assert s["false_alarms"]["n_measured"] == 2 and s["real_candidates"] == 0
    rows = done.inj.read_csv(STARS_OUT_REL)
    assert len(rows) == 8 and {r["filter"] for r in rows} == {"H", "S"}
    assert load_injection(done.store) is None                        # read from the main work directory
    done.store.files["injection/injection.json"] = done.inj.files[SUMMARY_REL]
    assert load_injection(done.store)["n_stars"] == 4
    assert any(line.startswith("  amplitude détectée une fois sur deux — G 9–10 : ") for line in done.reporter.lines)


def test_unchanged_copies_are_kept():
    m = Main()
    m.inject()
    first = m.injector
    out = m.inject(injector=first)
    assert len(first.jobs) == 6 and "error" not in out                # not injected again
    assert "  copies avec étoiles artificielles inchangées, reprises" in m.reporter.lines
    m.inject(injector=first, force=True)
    assert len(first.jobs) == 12


def test_a_frame_without_copy_is_set_aside():
    m = Main()
    q = m.store.read_json(quality_rel(H))
    bad = sorted(r["calibrated"] for r in q["images"].values())[0]
    out = m.inject(injector=FakeFrameInjector(m.inj, failing={Path(bad).name: "disque plein"}))
    assert out["n_frames"] == 5 and any("disque plein" in n for n in out["notes"])
    row = next(r for r in m.inj.read_json(quality_rel(H))["images"].values() if r["calibrated"] == bad)
    assert row["status"] == "rejected" and "disque plein" in row["reasons"][-1]
    assert m.inj.read_json(MANIFEST_REL)["failed"] == {bad: "disque plein"}


def test_errors_when_the_main_run_is_incomplete():
    m = Main()
    empty = InMemoryArtifactStore(Path("/other"))
    out = run_injection(m.cfg, m.inv, main=empty, store=m.inj, injector=FakeFrameInjector(), photometer=FakePhotometer(),
                        clock=FakeClock(), provenance=FakeProvenance(), qa_report=RecordingQAReport())
    assert out == {"error": "plan des masters absent : lancer d'abord « varstar run »"}
    m.store.tables.pop(MEASUREMENTS_REL)
    assert "jusqu'à l'étape « photometry »" in m.inject()["error"]
