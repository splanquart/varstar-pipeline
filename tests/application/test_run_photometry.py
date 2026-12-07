"""Use case « photometry » with fakes: frames measured or excluded, columns, contamination, cache, errors."""

import datetime as dt
import math
from pathlib import Path

import numpy as np
import pytest

from builders import make_frame_stats, make_settings, sept06_frames
from fakes import FakeReportPlotter, RecordingReportRenderer
from fakes import (FakeClock, GOOD_MEASURE, FakeCalibrator, FakeImageMeasurer, FakeMasterBuilder, FakePhotometer,
                   FakePixelReader, FakePixelStats, FakePlateSolver, FakeProvenance, FakeStarCatalog,
                   InMemoryArtifactStore, InMemoryFrameSource, InMemoryMasterRepository, RecordingAstrometryReport,
                   RecordingInventoryReport, RecordingMastersReport, RecordingQAReport, RecordingReporter)
from varstar.application.catalog import STARS_REL
from varstar.application.inventory import load_inventory
from varstar.application.masters import load_plan
from varstar.application.photometry import (MEASUREMENTS_REL, SUMMARY_REL, columns, group_summary_rel,
                                            group_table_rel, load_measurements, run_photometry)
from varstar.application.pipeline import PipelineServices, run_pipeline
from varstar.domain.astrometry import CatalogStars
from varstar.domain.quality import ImageMeasure
from varstar.domain.timing import bjd_tdb, julian_date, mid_exposure

ROOT = Path("/raw")
H, S = "2021-09-06_H_300s", "2021-09-06_S_300s"
BLURRED = ImageMeasure(**{**GOOD_MEASURE.to_dict(), "fwhm_px": 6.0})


def offset(east=0.0, north=0.0, ra0=60.44, dec0=36.11):
    return ra0 + east / 3600 / math.cos(math.radians(dec0)), dec0 + north / 3600


def gaia_field() -> CatalogStars:
    """Stars near the centre of the fake WCS: 1 and 2 are 15″ apart (contaminated); 3 and 5 alone."""
    pos = [offset(), offset(east=15), offset(north=500), offset(east=600)]
    return CatalogStars(np.array([p[0] for p in pos]), np.array([p[1] for p in pos]),
                        np.array([10.0, 12.0, 14.0, 13.0]), "Gaia DR3 (fake)", ("1", "2", "3", "5"),
                        pmra=np.zeros(4), pmdec=np.zeros(4), bp_rp=np.array([0.8, 1.0, np.nan, 0.9]))


class Run:
    """A pipeline run up to « catalog » with fakes, then the photometry use case on its outputs."""

    def __init__(self, cfg=None, solver=None, measurer=None):
        self.cfg = cfg or make_settings()
        self.store, repo = InMemoryArtifactStore(), InMemoryMasterRepository()
        self.prov = FakeProvenance()
        self.source = InMemoryFrameSource(sept06_frames())
        svc = PipelineServices(
            store=self.store, provenance=self.prov, source=self.source, pixel_reader=FakePixelReader(4),
            pixel_stats=FakePixelStats(default=lambda f: make_frame_stats(516.0),
                                       default_image=np.full((16, 16), 40.0)),
            inventory_report=RecordingInventoryReport(), qa_report=RecordingQAReport(),
            masters_report=RecordingMastersReport(), repo=repo, references=None,
            calibration_tools=lambda: (FakeMasterBuilder(repo), FakeCalibrator(self.store)),
            reporter=RecordingReporter(), start_log=lambda step: None,
            astrometry_tools=lambda: (solver or FakePlateSolver(), FakeStarCatalog()),
            astrometry_report=RecordingAstrometryReport(), image_measurer=measurer or FakeImageMeasurer(),
            star_catalog=lambda: FakeStarCatalog(gaia_field()), photometer=FakePhotometer(), clock=FakeClock(),
            report_plotter=FakeReportPlotter(), report_renderer=RecordingReportRenderer())
        self.summary = run_pipeline(ROOT, self.cfg, svc)
        for rel in [r for r in list(self.store.files) + list(self.store.tables)
                    if r.startswith(("photometry/", "manifests/photometry"))]:
            self.store.files.pop(rel, None)
            self.store.tables.pop(rel, None)
        self.plan = load_plan(self.store)
        self.inv = load_inventory(self.source, FakePixelReader(4), ROOT, self.cfg)
        self.keys = self.summary["groups"]
        self.reporter = RecordingReporter()

    def photometry(self, photometer=None, cfg=None, clock=None, **kw):
        self.photometer = photometer or FakePhotometer()
        self.clock = clock or FakeClock()
        return run_photometry(self.plan, kw.pop("keys", self.keys), cfg or self.cfg, self.inv,
                              measurer=self.photometer, clock=self.clock, store=self.store, provenance=self.prov,
                              progress=self.reporter.progress, **kw)


@pytest.fixture
def ready():
    return Run()


def test_measures_every_star_on_every_kept_frame(ready):
    out = ready.photometry()
    assert out["errors"] == {} and out["n_frames"] == 6 and out["n_excluded"] == 0
    assert out["n_measures"] == 6 * 4 and out["n_catalog_stars"] == 4
    t = load_measurements(ready.store)
    assert list(t) == list(columns(ready.photometer.settings[0]))
    assert len(t["source_id"]) == 24 and set(t["source_id"]) == {"1", "2", "3", "5"}
    assert set(t["group"]) == {H, S} and set(t["level"]) == {"A"} and set(t["filter"]) == {"H", "S"}
    assert set(t["session"]) == {"2021-09-06"} and (t["exptime"] == 300).all()
    assert all(s and s.endswith("/1") for s in t["segment_id"])
    assert t["date_obs"][0].startswith("2021-09-06T23:")
    # The gain comes from the inventory (EGAIN / detected ADU scale), never hard-coded.
    gain = ready.inv.sensors[0].effective_gain
    assert gain and np.allclose(t["gain_e_per_adu"], gain)
    assert all(j.gain == gain for j in ready.photometer.jobs)
    # The FWHM of each frame (quality) sets its apertures; the stars are placed by its WCS.
    assert all(j.fwhm_px == GOOD_MEASURE.fwhm_px for j in ready.photometer.jobs)
    job = ready.photometer.jobs[0]
    assert job.raw in ready.plan.groups[H].files + ready.plan.groups[S].files
    assert job.bpm == ready.plan.groups[H].bpm and job.ampglow == ready.plan.groups[H].ampglow
    assert job.x.size == 4 and np.isfinite(job.x).all()
    # Saturation level: saturation_frac × the raw saturation of the sensor (65532 for ×4 data).
    assert ready.photometer.settings[0].saturation_adu == pytest.approx(0.85 * 65532)
    assert ready.photometer.settings[0].low_snr == 5.0 and ready.photometer.settings[0].recenter_min_snr == 20
    assert len(ready.photometer.calls) == 1                     # one call: the adapter spreads the frames
    s = ready.store.read_json(SUMMARY_REL)
    assert s["table"] == MEASUREMENTS_REL and set(s["groups"]) == {H, S} and s["apertures_fwhm"] == [1.5, 1.0, 2.0]
    assert ready.prov.records["photometry"]["groups"][H]["n_measured"] == 3
    assert ready.reporter.lines[0] == "  photométrie de 6 image(s) (2 groupe(s), 4 étoiles au catalogue) …"
    assert ready.reporter.lines[-1] == ("  24 mesure(s) sur 6 image(s), 0 exclue(s) "
                                        "→ photometry/raw_measurements.parquet")


def test_contamination_is_judged_with_the_fwhm_of_each_frame(ready):
    """Stars 1 and 2 are 15″ apart: within 2 apertures (2 × 1.5 × 8.7″) on sharp frames only."""
    ready.photometry()
    t = load_measurements(ready.store)
    by = {(g, s): z for g, s, z in zip(t["calibrated"], t["source_id"], t["contamination_zone"])}
    assert {by[k] for k in by if k[1] in ("1", "2")} == {"aperture"}
    assert {by[k] for k in by if k[1] in ("3", "5")} == {None}
    assert (t["contaminated"] == (t["contamination_zone"] != None)).all()   # noqa: E711
    assert (t["flagged"] == t["contaminated"]).all()             # nothing else flagged by the fake
    # Sharper frames: 15″ falls between 2 apertures (2 × 1.5 × 3.5″) and the annulus (14–24″).
    for key in (H, S):
        q = ready.store.read_json(f"quality/{key}.json")
        for row in q["images"].values():
            row["fwhm_arcsec"] = 3.5
        ready.store.write_json(f"quality/{key}.json", q)
    ready.photometry()
    t = load_measurements(ready.store)
    assert not t["contaminated"][np.isin(t["source_id"], ["3", "5"])].any()
    assert set(t["contamination_zone"][np.isin(t["source_id"], ["1", "2"])]) == {"annulus"}


def test_frames_set_aside_are_not_measured_and_say_why():
    r = Run(measurer=FakeImageMeasurer(overrides={"23-14-00_H": BLURRED}),
            solver=FakePlateSolver(failing=["_23-09-00_S"]))
    out = r.photometry()
    assert out["n_frames"] == 4 and out["n_excluded"] == 2 and out["n_measures"] == 16
    reasons = {Path(e["raw"]).name: e["reason"] for g in out["groups"].values() for e in g["excluded"]}
    blurred = next(v for k, v in reasons.items() if "23-14-00_H" in k)
    assert blurred.startswith("écartée par l'étape « quality » : FWHM")
    unsolved = next(v for k, v in reasons.items() if "23-09-00_S" in k)
    assert unsolved.startswith("sans astrométrie (A1)")
    assert sum(len(c) for c in r.photometer.calls) == 4
    excluded = r.prov.records["photometry"]["groups"]
    assert sum(len(g["excluded"]) for g in excluded.values()) == 2


def test_a_frame_that_cannot_be_measured_is_excluded(ready):
    out = ready.photometry(FakePhotometer(failing={"23-04-00_H": "image calibrée introuvable"}))
    assert out["n_frames"] == 5 and out["n_excluded"] == 1
    (ex,) = out["groups"][H]["excluded"]
    assert ex["status"] == "error" and ex["reason"] == "mesure impossible : image calibrée introuvable"


def test_flags_are_counted(ready):
    out = ready.photometry(FakePhotometer(flags={"_H_": {"saturated": True, "low_snr": True}}))
    assert out["flags"]["saturated"] == 12 and out["flags"]["low_snr"] == 12 and out["flags"]["edge"] == 0
    assert out["groups"][H]["flags"]["saturated"] == 12 and out["groups"][S]["flags"]["saturated"] == 0
    # H: every measure flagged; S: only stars 1 and 2 (contaminated) on its 3 frames.
    assert out["flags"]["contaminated"] == 12 and out["flags"]["flagged"] == 12 + 6


def test_second_run_is_skipped_unless_something_changed(ready):
    ready.photometry()
    again = ready.photometry()
    assert all(g["skipped"] for g in again["groups"].values()) and ready.photometer.calls == []
    assert again["n_measures"] == 24
    assert not any(g["skipped"] for g in ready.photometry(force=True)["groups"].values())
    wider = make_settings(photometry={"annulus_out": 8.0})
    assert not any(g["skipped"] for g in ready.photometry(cfg=wider)["groups"].values())
    del ready.store.tables[group_table_rel(H)]                      # output removed: measured again
    out = ready.photometry(cfg=wider)
    assert not out["groups"][H]["skipped"] and out["groups"][S]["skipped"]


def test_a_run_on_one_group_keeps_the_others(ready):
    ready.photometry()
    out = ready.photometry(keys=[S], force=True)
    assert set(out["groups"]) == {S} and out["n_measures"] == 24        # H taken from its earlier table
    assert set(ready.store.read_json(SUMMARY_REL)["groups"]) == {H, S}


def test_without_catalogue_nothing_is_measured(ready):
    del ready.store.files[STARS_REL]
    out = ready.photometry()
    assert "catalogue absent" in out["error"] and out["n_measures"] == 0
    assert not ready.store.exists(MEASUREMENTS_REL) and ready.photometer.calls == []
    assert ready.reporter.lines == ["  photométrie impossible : catalogue absent (relancer l'étape « catalog »)"]


def test_missing_inputs_and_unknown_gain_are_errors(ready):
    del ready.store.files[f"quality/{S}.json"]
    out = ready.photometry()
    assert "relancer l'étape « quality »" in out["errors"][S] and set(out["groups"]) == {H}
    del ready.store.files[f"astrometry/{H}.json"]
    assert "relancer l'étape « astrometry »" in ready.photometry()["errors"][H]
    assert "relancer l'étape « calibrate »" in ready.photometry(keys=["2021-09-06_O_300s"])["errors"][
        "2021-09-06_O_300s"]
    r = Run()
    r.inv.sensors[0].egain = None
    out = r.photometry()
    assert set(out["errors"]) == {H, S} and "gain effectif inconnu" in out["errors"][H]
    assert out["n_measures"] == 0


def test_group_outputs(ready):
    ready.photometry()
    g = ready.store.read_json(group_summary_rel(H))
    assert g["n_measured"] == 3 and g["n_measures"] == 12 and g["n_stars"] == 4 and g["label"] == "sept06 / H"
    assert len(ready.store.read_table(group_table_rel(H))["source_id"]) == 12


# --------------------------------------------------------------------------- time (issue #21)


def lights(r):
    return [f for f in r.inv.frames if f.imagetyp == "LIGHT"]


def test_time_columns_mid_exposure_and_bjd_per_star(ready):
    ready.photometry()
    t = load_measurements(ready.store)
    frames = {str(f.path): f for f in ready.inv.frames}
    stars = {r["source_id"]: (float(r["ra"]), float(r["dec"])) for r in ready.store.read_csv(STARS_REL)}
    # One clock call for every frame, at mid-exposure, at the site of the header.
    (epochs,) = ready.clock.calls
    assert len(epochs) == 6 and {e.site.source for e in epochs} == {"header"}
    assert {e.utc for e in epochs} == {mid_exposure(f.date_obs, f.exptime) for f in lights(ready)}
    states = dict(zip([e.utc for e in epochs], ready.clock.observe(epochs)))
    for raw in set(t["raw"]):
        rows = t["raw"] == raw
        f = frames[raw]
        mid = mid_exposure(f.date_obs, 300.0)
        assert mid == f.date_obs + dt.timedelta(seconds=150)
        assert np.all(t["jd_utc"][rows] == julian_date(mid))
        ra = np.array([stars[i][0] for i in t["source_id"][rows]])
        dec = np.array([stars[i][1] for i in t["source_id"][rows]])
        assert np.allclose(t["bjd_tdb"][rows], bjd_tdb(states[mid], ra, dec), rtol=0, atol=1e-9)
    # BJD − JD(UTC): TDB − UTC (69.184 s) plus the light travel time (≤ 499 s).
    assert t["bjd_tdb"].dtype == np.float64 and t["jd_utc"].dtype == np.float64
    assert np.all(np.abs((t["bjd_tdb"] - t["jd_utc"]) * 86400 - 69.184) <= 500)
    # Stars 10′ apart: different BJD on the same frame.
    first = t["raw"] == t["raw"][0]
    assert np.ptp(t["bjd_tdb"][first]) * 86400 > 0.1
    g = ready.store.read_json(group_summary_rel(H))["time"]
    assert g == {"scale": "BJD_TDB", "mid_exposure": "DATE-OBS + EXPTIME/2",
                 "site_sources": {"header": 3, "config": 0, "geocenter": 0},
                 "sites": [[48.8163888888889, 2.26583333333333, 0.0]], "warning": ""}
    assert ready.prov.records["photometry"]["clock"] == "horloge fake"
    assert ready.prov.records["photometry"]["groups"][H]["time"]["site_sources"]["header"] == 3


def test_without_site_the_geocentre_is_used_and_said(ready):
    for f in lights(ready):
        f.sitelat = f.sitelong = None
    ready.photometry()
    assert {e.site.source for e in ready.clock.calls[0]} == {"geocenter"}
    g = ready.store.read_json(group_summary_rel(H))["time"]
    assert g["site_sources"] == {"header": 0, "config": 0, "geocenter": 3} and g["sites"] == []
    assert "3 image(s) sans site" in g["warning"] and "géocentre" in g["warning"] and "H11" in g["warning"]
    assert any("géocentre" in line for line in ready.reporter.lines)


def test_without_site_in_the_header_the_configured_site_is_used(ready):
    lights(ready)[0].sitelat = None
    cfg = make_settings(site={"lat": 45.0, "lon": 5.0, "elev": 200})
    ready.photometry(cfg=cfg)
    sources = sorted(e.site.source for e in ready.clock.calls[0])
    assert sources == ["config"] + ["header"] * 5
    summaries = [ready.store.read_json(group_summary_rel(k))["time"] for k in (H, S)]
    assert sum(s["site_sources"]["config"] for s in summaries) == 1
    with_config = next(s for s in summaries if s["site_sources"]["config"])
    assert [45.0, 5.0, 200.0] in with_config["sites"] and "site de la configuration" in with_config["warning"]


def test_a_change_of_site_measures_again(ready):
    ready.photometry()
    again = ready.photometry(cfg=make_settings(site={"lat": 45.0, "lon": 5.0, "elev": 0}))
    assert not any(g["skipped"] for g in again["groups"].values())
    assert all(g["skipped"] for g in ready.photometry(cfg=make_settings(site={"lat": 45.0, "lon": 5.0, "elev": 0}))
               ["groups"].values())
    for f in lights(ready):
        f.sitelat += 0.1
    assert not any(g["skipped"] for g in ready.photometry(cfg=make_settings(
        site={"lat": 45.0, "lon": 5.0, "elev": 0}))["groups"].values())


def test_unknown_time_gives_empty_columns_and_a_note(ready):
    frame = lights(ready)[0]
    frame.exptime = None
    ready.photometry()
    t = load_measurements(ready.store)
    rows = t["raw"] == str(frame.path)
    assert rows.sum() == 4 and np.isnan(t["jd_utc"][rows]).all() and np.isnan(t["bjd_tdb"][rows]).all()
    assert np.isfinite(t["bjd_tdb"][~rows]).all()
    assert len(ready.clock.calls[0]) == 5
    notes = [n for k in (H, S) for n in ready.store.read_json(group_summary_rel(k))["notes"]]
    assert any("temps inconnu" in n for n in notes)


def test_trails_of_the_quality_step_flag_the_measures_they_touch(ready):
    """Issue #29: a trail through star 3 on one frame: ``aperture`` for it, ``annulus`` within the sky annulus
    (+ half-width + margin), nothing elsewhere; the frame is measured again (its trails are in the fingerprint)."""
    from varstar.domain.trails import Trail, TrailSearch
    ready.photometry()
    t = load_measurements(ready.store)
    raw = sorted(set(t["raw"]))[0]
    on = (t["raw"] == raw)
    x3, y3 = (float(t[c][on & (t["source_id"] == "3")][0]) for c in ("x", "y"))
    fwhm = float(t["fwhm_px"][on][0])
    q = ready.store.read_json(f"quality/{H}.json")
    trail = Trail(x3 - 500.0, y3 + 0.5, x3 + 500.0, y3 + 0.5, half_width_px=2.0)
    q["images"][raw]["trail_search"] = TrailSearch((trail,), 2, 10.0).to_dict()
    ready.store.write_json(f"quality/{H}.json", q)
    out = ready.photometry()
    assert not out["groups"][H]["skipped"] and out["groups"][S]["skipped"]
    t = load_measurements(ready.store)
    on = (t["raw"] == raw)
    zone = dict(zip(t["source_id"][on], t["trail_zone"][on]))
    assert zone["3"] == "aperture"
    reach = (7.0 + 1.0) * fwhm + 2.0                          # annulus_out + margin (× FWHM) + half-width
    for sid in ("1", "2", "5"):
        dy = abs(float(t["y"][on & (t["source_id"] == sid)][0]) - (y3 + 0.5))
        assert zone[sid] == ("annulus" if dy <= reach else None), (sid, dy, reach)
    assert (t["trail"] == (t["trail_zone"] != None)).all()          # noqa: E711
    assert not t["trail"][~on].any() and t["flagged"][on & t["trail"]].all()
    assert out["flags"]["trail"] == int(t["trail"].sum()) >= 1
