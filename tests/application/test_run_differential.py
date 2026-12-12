"""Use case « differential » with fakes: outputs, rejected frames (D1), cache, missing measures."""

import datetime as dt

import numpy as np
import pytest

from builders import make_settings, measurement_table
from fakes import FakeProvenance, InMemoryArtifactStore, RecordingQAReport, RecordingReporter
from varstar.application.differential import (COLUMNS, LIGHTCURVES_REL, MANIFEST_REL, SUMMARY_REL, VSX_NOTE,
                                              load_lightcurves, run_differential)
from varstar.application.photometry import MEASUREMENTS_REL
from varstar.application.photometry import SUMMARY_REL as PHOTOMETRY_SUMMARY_REL

NOW = dt.datetime(2026, 12, 1, 12, 0, 0)
CLOUDS = {"H": {"zp": lambda i, seg: 1.0 if i == 2 else 0.0},
          "S": {"seed": 3, "frames": {"2021-09-06/1": 6, "2021-09-06/2": 6}}}


class Env:
    def __init__(self, filters=None, cfg=None):
        self.cfg = cfg or make_settings(photometry={"min_snr": 5})
        self.store, self.prov = InMemoryArtifactStore(), FakeProvenance()
        self.qa, self.reporter = RecordingQAReport(), RecordingReporter()
        self.table = measurement_table(filters or CLOUDS)
        self.store.write_table(MEASUREMENTS_REL, self.table)
        groups = sorted(set(self.table["group"].tolist()))
        self.store.write_json(PHOTOMETRY_SUMMARY_REL, {"groups": {
            g: {"label": f"sept06 / {g.split('_')[1]}", "fingerprint": f"fp-{g}"} for g in groups}})

    def run(self, **kw):
        return run_differential(self.cfg, store=self.store, provenance=self.prov, qa_report=self.qa,
                                progress=self.reporter.progress, now=NOW, **kw)


def test_outputs_per_filter_and_rejected_frame():
    env = Env()
    res = env.run()
    assert not res["skipped"] and set(res["filters"]) == {"H", "S"}
    t = load_lightcurves(env.store)
    assert list(t) == list(COLUMNS)
    # The cloudy H frame (zero point +1 mag) is rejected and left out of the light curves.
    assert res["n_frames"] == 24 and res["n_rejected"] == 1 and res["filters"]["H"]["n_rejected"] == 1
    assert len(t["source_id"]) == 150 * 23 == res["n_measures"]
    assert not any("002.fits" in c for c in t["calibrated"][t["filter"] == "H"])
    (rej,) = res["rejected"]
    assert rej["raw"].endswith("/raw/H/2021-09-06/1/002.fits") and "point zéro 1.00 mag" in rej["reason"]
    # Columns: instrumental and differential magnitudes, zero points, comparison flag, segment zero point.
    assert np.allclose(t["mag"], t["mag_inst"] - t["zp"], equal_nan=True)
    assert (t["mag_err"] >= t["mag_inst_err"]).all() and t["comparison"].any()
    s = res["filters"]["S"]
    assert set(s["segments"]) == {"2021-09-06/1", "2021-09-06/2"} and s["n_comparisons"] > 100
    assert set(np.unique(t["zp_segment"][t["filter"] == "S"]).round(9)) == {
        round(v["zp"], 9) for v in s["segments"].values()}
    assert s["scatter_comparisons_by_g"][0]["mag_min"] == 9.0
    assert res["known_variables"] == {"excluded": [], "n_excluded": {"H": 0, "S": 0}, "note": VSX_NOTE}
    assert f"  {VSX_NOTE}" in env.reporter.lines
    assert env.reporter.lines[-1] == f"  {150 * 23} mesure(s), 23/24 image(s) gardée(s) → {LIGHTCURVES_REL}"
    # D1 in qa.json, with the table of rejected frames.
    qa = env.store.read_json("qa/qa.json")
    (item,) = qa["differential"]
    assert item["check"] == "D1" and item["severity"] == "warning" and item["message"].startswith("sept06 / H : 1/12")
    assert qa["tables"]["differential_rejected"][0]["label"] == "sept06 / H" and qa["updated"] == NOW.isoformat()
    prov = env.prov.records["differential"]
    assert prov["filters"]["H"]["n_rejected"] == 1 and prov["photometry_groups"]["2021-09-06_H_300s"] == "fp-2021-09-06_H_300s"
    summary = env.store.read_json(SUMMARY_REL)
    assert summary["fingerprint"] == env.store.read_json(MANIFEST_REL)["fingerprint"]
    assert summary["filters"]["H"]["frames"][rej["raw"]]["status"] == "rejected"


def test_unchanged_inputs_are_not_computed_again():
    env = Env()
    first = env.run()
    again = env.run()
    assert again["skipped"] and again["n_measures"] == first["n_measures"]
    assert env.reporter.lines[-1] == "  photométrie différentielle inchangée"
    assert not env.run(force=True)["skipped"]
    # Another setting, or other measures (fingerprint of a photometry group): computed again.
    env.cfg = make_settings(photometry={"min_snr": 5}, differential={"field_term": "linear"})
    assert not env.run()["skipped"]
    env.store.write_json(PHOTOMETRY_SUMMARY_REL, {"groups": {"2021-09-06_H_300s": {"fingerprint": "new"}}})
    assert not env.run()["skipped"]


def test_excluded_known_variables_are_listed():
    env = Env({"H": {}})
    res = env.run(exclude=["1000", 1001, "999999"])
    assert res["known_variables"] == {"excluded": ["1000", "1001", "999999"], "n_excluded": {"H": 2}, "note": ""}
    assert res["filters"]["H"]["n_known_excluded"] == 2         # 999999 is not in the field
    t = load_lightcurves(env.store)
    assert not t["comparison"][np.isin(t["source_id"], ["1000", "1001"])].any()


def test_note_of_a_missing_vsx_list_is_kept_and_reruns():
    env = Env({"H": {}})
    res = env.run(exclude_note="liste VSX inaccessible (x)")
    assert res["known_variables"]["note"] == "liste VSX inaccessible (x)"
    assert "  liste VSX inaccessible (x)" in env.reporter.lines
    assert env.run(exclude_note="liste VSX inaccessible (x)")["skipped"]
    assert not env.run(exclude_note="liste VSX non consultée")["skipped"]      # the note changed: summary rewritten


def test_no_measures():
    env = Env()
    env.store.tables.clear()
    res = env.run()
    assert "relancer l'étape « photometry »" in res["error"] and res["n_measures"] == 0
    assert not env.store.exists(LIGHTCURVES_REL)


def test_measures_of_an_older_version_are_refused():
    """A raw_measurements table from before the « trail » flag (issue #29): measured again first, never a guess."""
    env = Env()
    table = {k: v for k, v in env.table.items() if k not in ("trail", "trail_zone")}
    env.store.write_table(MEASUREMENTS_REL, table)
    res = env.run()
    assert "version antérieure, sans trail, trail_zone" in res["error"] and "relancer" in res["error"]
    assert not env.store.exists(LIGHTCURVES_REL)


def test_every_frame_rejected():
    env = Env({"H": {"n_stars": 5, "frames": {"2021-09-06/1": 3}}})
    res = env.run()
    assert res["n_rejected"] == 3 and res["n_measures"] == 0
    assert res["filters"]["H"]["zp_range"] is None and res["filters"]["H"]["n_comparisons_per_frame"] is None
    assert env.store.read_json("qa/qa.json")["differential"][0]["severity"] == "error"


@pytest.mark.parametrize("field_term", ["none", "quadratic"])
def test_field_term_setting_reaches_the_frames(field_term):
    env = Env({"H": {"n_stars": 300}}, make_settings(photometry={"min_snr": 5},
                                                     differential={"field_term": field_term}))
    res = env.run()
    orders = {f["field_order"] for f in res["filters"]["H"]["frames"].values()}
    assert orders == {0 if field_term == "none" else 2}


# --------------------------------------------------------------------------- best aperture (issue #36)

JITTER = {1.0: 0.018, 1.5: 0.008, 2.0: 0.0045}     # unstated noise (seeing, recentring) per aperture


def test_best_aperture_per_bin_of_g():
    """https://github.com/splanquart/varstar-pipeline/issues/36"""
    env = Env({"H": {"n_stars": 300, "frames": {"2021-09-06/1": 20}, "apertures": JITTER,
                     "zp": lambda i, seg: 1.0 if i == 2 else 0.0}})
    res = env.run()
    h = res["filters"]["H"]
    assert res["apertures"] == {"enabled": True, "main": 1.5, "candidates": [1.5, 1.0, 2.0],
                                "bins_g": [6.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0]}
    ap = h["apertures"]
    chosen = {(b["mag_min"], b["mag_max"]): b["aperture"] for b in ap["bins"] if b["n_stars"]}
    assert chosen == {(9.0, 10.0): 2.0, (10.0, 11.0): 1.5, (11.0, 12.0): 1.0, (12.0, 13.0): 1.0}
    assert set(ap["ensembles"]) == {"1.0", "1.5", "2.0"} and ap["notes"] == []
    assert sum(ap["n_stars"].values()) == 300
    # The cloudy frame is rejected by the main aperture, and left out for every aperture.
    assert h["n_rejected"] == 1
    t = load_lightcurves(env.store)
    assert len(t["source_id"]) == 300 * 19 and not any("002.fits" in c for c in t["calibrated"])
    # One aperture per star; magnitudes, zero points and comparisons of that aperture.
    g = t["g"].astype(float)
    assert (t["aperture"][g < 10] == 2.0).all() and (t["aperture"][(g >= 11) & (g < 13)] == 1.0).all()
    assert np.allclose(t["mag"], t["mag_inst"] - t["zp"], equal_nan=True)
    big = t["aperture"] == 2.0
    flux = env.table["flux_k2"][np.isin(env.table["calibrated"], t["calibrated"])]
    assert np.allclose(t["mag_inst"][big], -2.5 * np.log10(flux[big]))
    assert t["comparison"][big].any() and t["comparison"][t["aperture"] == 1.0].any()
    assert not np.allclose(t["zp"][big][:5], t["zp"][t["aperture"] == 1.5][:5])


def test_an_aperture_without_zero_point_on_a_kept_frame_is_left_aside():
    env = Env({"H": {"apertures": JITTER}})
    env.table["flux_k2"][env.table["calibrated"] == env.table["calibrated"][0]] = np.nan
    env.store.write_table(MEASUREMENTS_REL, env.table)
    ap = env.run()["filters"]["H"]["apertures"]
    assert ap["notes"] == ["ouverture 2.0 × FWHM écartée : pas de point zéro sur 1 image(s)"]
    assert set(ap["ensembles"]) == {"1.0", "1.5"} and "2.0" not in ap["n_stars"]


def test_main_aperture_only_when_disabled_or_when_extra_apertures_are_missing():
    cfg = make_settings(photometry={"min_snr": 5}, differential={"best_aperture": False})
    env = Env({"H": {"apertures": JITTER}}, cfg)
    res = env.run()
    assert res["apertures"]["enabled"] is False and res["apertures"]["candidates"] == [1.5]
    assert res["filters"]["H"]["apertures"] == {"enabled": False, "main": 1.5, "n_stars": {"1.5": 150}}
    t = load_lightcurves(env.store)
    assert (t["aperture"] == 1.5).all()
    # Switched on: computed again (fingerprint).
    env.cfg = make_settings(photometry={"min_snr": 5})
    assert not env.run()["skipped"]
    # Measures without the extra apertures: main aperture, with a note.
    env = Env({"H": {}})
    ap = env.run()["filters"]["H"]["apertures"]
    assert ap["enabled"] is True and set(ap["ensembles"]) == {"1.5"}
    assert ap["notes"][0].startswith("ouverture 1.0 × FWHM absente des mesures (flux_k1)")
    assert "  " + ap["notes"][1] in env.reporter.lines
    assert all(b["aperture"] == 1.5 for b in ap["bins"])
