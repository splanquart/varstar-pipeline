"""Use case « report » with fakes: figures written, vignettes, folded curves embedded, missing outputs."""

import numpy as np

from builders import REPORT_CAL, REPORT_PNG, make_settings, report_files, report_images, write_report_files
from fakes import FakePixelStats, FakeProvenance, FakeReportPlotter, InMemoryArtifactStore, RecordingReporter
from fakes import RecordingReportRenderer
from varstar.application.report import REPORT_REL, load_inputs, run_report
from varstar.domain.report import Figure, Paragraph, StarCard


class Env:
    def __init__(self, files=None, images=None):
        self.cfg = make_settings()
        self.store, self.prov, self.reporter = InMemoryArtifactStore(), FakeProvenance(), RecordingReporter()
        write_report_files(self.store, files)
        self.pixels = FakePixelStats(images=report_images() if images is None else images)
        self.plotter, self.renderer = FakeReportPlotter(), RecordingReportRenderer()

    def run(self, **kw):
        return run_report(self.cfg, store=self.store, pixels=self.pixels, plotter=self.plotter,
                          renderer=self.renderer, provenance=self.prov, progress=self.reporter.progress,
                          generated="06/12/2026 12:00", **kw)

    @property
    def report(self):
        return self.renderer.reports[-1]

    def section(self, anchor):
        return next(s for s in self.report.sections if s.anchor == anchor)


def test_report_outputs():
    env = Env()
    res = env.run()
    assert res["path"] == REPORT_REL == "report.html" and env.store.files[REPORT_REL].startswith("Étoiles variables")
    kinds = [k for k, _ in env.plotter.figures]
    assert kinds == ["quality", "rms_mag", "rms_mag", "cutout", "cutout"]
    written = {"results/plots/quality_2021-09-06.png", "results/plots/rms_mag_H.png", "results/plots/rms_mag_S.png",
               "results/plots/cutouts/1000.png", "results/plots/cutouts/1003.png"}
    assert written <= set(env.store.blobs)
    # Every figure of the report is given to the renderer, the folded curve of « detect » as it is.
    images = env.renderer.images[-1]
    assert set(images) == written | {"results/folded/1000.png"} and images["results/folded/1000.png"] == REPORT_PNG
    assert res["n_figures"] == 6 and res["n_cutouts"] == 2 and res["missing_sections"] == []
    assert res["missing_steps"] == [] and res["generated"] == "06/12/2026 12:00"
    assert res["cutout_notes"] == {"1004": "étoile non mesurée sur l'image H retenue"}
    assert env.reporter.lines == ["  rapport : vignettes de 3 étoile(s) …"]
    assert env.prov.records["report"]["n_figures"] == 6


def test_vignettes_on_the_sharpest_kept_image():
    env = Env()
    env.run()
    cutouts = {c.source_id: c for k, c in env.plotter.figures if k == "cutout"}
    # Star 1000: first filter S; S image 0 is rejected by the differential photometry, 1 has no WCS → image 2.
    c = cutouts["1000"]
    assert "S, sept06" in c.title and c.image.shape == (61, 61)
    assert (c.x, c.y) == (30.0, 30.0) and np.isclose(c.r_aperture, 1.5 * 1.5) and np.isclose(c.r_out, 7 * 1.5)
    # The other catalogue stars of that image, in the vignette's coordinates.
    assert len(c.others_x) == 3 and c.others_x[0] == 33.0 and c.others_y[0] == 32.0
    assert c.image[25 - 25 + 30, 20 - 20 + 30] == 5000.0     # the bright pixel of the image, at the star


def test_cards_and_missing_curve():
    env = Env()
    env.run()
    cards = [b for b in env.section("candidates").blocks if isinstance(b, StarCard)]
    assert [c.anchor for c in cards] == ["etoile-1000", "etoile-1003", "etoile-1004"]
    assert [f.rel for f in cards[0].figures] == ["results/plots/cutouts/1000.png", "results/folded/1000.png"]
    # 1003: its figure is announced in candidates.csv but absent → the card says to run « detect » again.
    assert any("Courbe de lumière absente (results/folded/1003.png)" in f for f in cards[1].facts)
    assert any(f.startswith("Vignette indisponible : étoile non mesurée") for f in cards[2].facts)


def test_unreadable_calibrated_image():
    env = Env(images={})
    res = env.run()
    assert res["n_cutouts"] == 0
    assert res["cutout_notes"]["1000"] == "image calibrée S illisible ou absente (étape « calibrate »)"


def test_no_kept_image_and_no_positions():
    files = report_files()
    for q in ("quality/2021-09-06_H_300s.json", "quality/2021-09-06_S_300s.json"):
        for im in files[q]["images"].values():
            im["status"] = "rejected"
    env = Env(files)
    assert set(env.run()["cutout_notes"].values()) == {"aucune image retenue avec sa FWHM (étape « quality »)"}
    files = report_files()
    del files["photometry/lightcurves.parquet"]
    env = Env(files)
    assert set(env.run()["cutout_notes"].values()) == {"positions des étoiles absentes "
                                                       "(photometry/lightcurves.parquet)"}


def test_empty_workdir_says_what_is_missing():
    env = Env(files={})
    res = env.run()
    assert env.plotter.figures == [] and env.store.exists(REPORT_REL)
    assert res["missing_steps"] == ["check", "detect", "differential", "inventory", "quality"]
    assert "Résumé" in res["missing_sections"] and "Candidates" in res["missing_sections"]
    texts = [b.text for s in env.report.sections for b in s.blocks if isinstance(b, Paragraph) and b.kind == "missing"]
    assert any("Relancer l'étape « detect »" in t for t in texts)
    assert not any(isinstance(b, Figure) for s in env.report.sections for b in s.blocks)


def test_without_provenance_recorder_and_default_date():
    env = Env()
    res = run_report(env.cfg, store=env.store, pixels=env.pixels, plotter=env.plotter, renderer=env.renderer)
    assert len(res["generated"]) == 16 and "report" not in env.prov.records


def test_load_inputs_reads_every_output():
    env = Env()
    inp = load_inputs(env.store, "maintenant")
    assert set(inp.quality) == {"2021-09-06_H_300s", "2021-09-06_S_300s"}
    assert inp.candidates[0]["source_id"] == "1000" and inp.known[1]["expected"] == "true"
    assert inp.variability["mag_median"].size == 60 and inp.workdir == str(env.store.root)
    image = inp.quality["2021-09-06_H_300s"]["images"]["/raw/light/H/SESSION_sept06/H_0.fits"]
    assert image["calibrated"] == REPORT_CAL.format(band="H", i=0)


def test_vignette_draws_the_aperture_chosen_for_the_star():
    """https://github.com/splanquart/varstar-pipeline/issues/36: the circle of the aperture of the light curves."""
    files = report_files()
    lc = files["photometry/lightcurves.parquet"]
    lc["aperture"] = np.where(lc["source_id"] == "1000", 2.0, 1.5)
    env = Env(files)
    env.run()
    cutouts = {c.source_id: c for k, c in env.plotter.figures if k == "cutout"}
    assert np.isclose(cutouts["1000"].r_aperture, 2.0 * 1.5) and np.isclose(cutouts["1003"].r_aperture, 1.5 * 1.5)
