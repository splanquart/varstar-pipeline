"""Integration test on the reference dataset (pytest -m real_data)."""

from pathlib import Path

import pytest

from varstar.adapters.config_loader import load_settings
from varstar.cli.bootstrap import load_inventory as build_inventory
from varstar.domain.inventory import darks_todo

CONFIG = Path(__file__).resolve().parents[2] / "config.yaml"

DATA = Path("/Users/steph/Pictures/pixinsight/NGC1499/YEAR_2021")

pytestmark = [pytest.mark.real_data,
              pytest.mark.skipif(not DATA.exists(), reason="jeu de référence absent")]


def test_reference_inventory():
    inv = build_inventory(DATA, load_settings(CONFIG))
    c = inv.counts_by_type()
    assert c["LIGHT"] == 192                                  # 170 + 22 set aside in removed/ (D29, issue #27)
    (back,) = [a for a in inv.anomalies if a.code == "removed_included"]
    assert len(back.files) == 22
    lv = {(inv.session_label(s).split(" ")[1].strip("()"), f): v
          for (s, f), v in inv.levels_by_session_filter().items()}
    assert lv[("aout27", "H")] == "B"
    assert lv[("sept02", "H")] == lv[("sept02", "S")] == "B"  # D11: sept06 flats
    assert lv[("sept06", "H")] == lv[("sept06", "S")] == "A"
    # D16: only aout31, sept02 and sept06 have darks taken the same night; the others borrow → B.
    assert {k for k, v in lv.items() if v == "A"} == {("aout31", "H"), ("aout31", "S"), ("sept06", "H"),
                                                       ("sept06", "S")}
    assert [(t.kind, t.exptime) for t in darks_todo(inv)] == [("darkflat", 1.61)]
    assert inv.sensors[0].adu_scale == 4
    assert any(a.code == "folder_exptime" and len(a.files) == 2 for a in inv.anomalies)


WORKDIR = DATA.parent / "varstar_work" / DATA.name


@pytest.mark.skipif(not (WORKDIR / "manifests" / "calibrate").exists(), reason="sept06 pas encore calibrée")
def test_reference_astrometry_sept06():
    """M3 acceptance: every sept06 image solved against Gaia DR3 (cached after the first run)."""
    from varstar.cli.bootstrap import run_pipeline
    cfg = load_settings(CONFIG)
    summary = run_pipeline(DATA, cfg, WORKDIR, from_step="astrometry", sessions=["sept06"])
    ast = summary["astrometry"]
    assert ast["n_images"] == 29 and ast["n_solved"] == 29
    for row in ast["rows"]:
        assert row["rms_median_arcsec"] < 0.6
        assert abs(row["scale_median_arcsec"] - 3.486) < 0.005        # SPEC §4.4: ≈ 3.49″/px
        assert row["segments"] == [1]                                  # no meridian flip that night


@pytest.mark.skipif(not (WORKDIR / "catalog" / "stars.csv").exists(), reason="catalogue sept06 pas encore construit")
def test_reference_photometry_sept06():
    """M4 acceptance (#20): every star of the catalogue measured on the 29 sept06 frames; error ≈ scatter."""
    import numpy as np
    import pandas as pd
    from varstar.cli.bootstrap import run_pipeline
    cfg = load_settings(CONFIG)
    summary = run_pipeline(DATA, cfg, WORKDIR, from_step="photometry", sessions=["sept06"])
    pho = summary["photometry"]
    assert pho["n_frames"] == 29 and pho["n_excluded"] == 0 and pho["errors"] == {}
    t = pd.read_parquet(WORKDIR / "photometry" / "raw_measurements.parquet")
    t = t[t["session"] == "2021-09-06"]
    assert len(t) > 0.95 * 6225 * 29
    assert np.allclose(t["gain_e_per_adu"], 1.0022 / 4, rtol=1e-3)       # detected, not hard-coded
    # Repeatability: robust zero point per frame, then scatter of each clean star against its error.
    clean = t[~t["flagged"]].copy()
    clean["d"] = clean["mag"] - clean.groupby(["filter", "source_id"])["mag"].transform("mean")
    clean["m"] = clean["mag"] - clean.groupby("calibrated")["d"].transform("median")
    s = clean.groupby(["filter", "source_id"]).agg(g=("g", "first"), sd=("m", "std"), err=("mag_err", "median"),
                                                   n=("m", "size"))
    mid = s[(s["n"] >= 8) & (s["g"] > 11) & (s["g"] < 13)]
    assert 0.8 < (mid["sd"] / mid["err"]).median() < 1.3
    assert s[(s["n"] >= 8) & (s["g"] < 10)]["sd"].median() < 0.015      # bright stars: ≈ 1 % or better


@pytest.mark.skipif(not (WORKDIR / "photometry" / "raw_measurements.parquet").exists(),
                    reason="photométrie sept06 pas encore faite")
def test_reference_differential_sept06():
    """M5 acceptance (#22): ensemble of several hundred comparison stars per filter, no frame rejected,
    bright comparison stars at about 1 % or better, scatter ≈ expected error for G 11–13."""
    import pandas as pd
    from varstar.cli.bootstrap import run_pipeline
    cfg = load_settings(CONFIG)
    summary = run_pipeline(DATA, cfg, WORKDIR, from_step="differential", sessions=["sept06"], force=True)
    dif = summary["differential"]
    assert dif["n_rejected"] == 0 and dif["n_frames"] >= 29
    for filt in ("H", "S"):
        f = dif["filters"][filt]
        assert f["n_comparisons"] > 500 and f["n_removed"] < 0.05 * f["n_comparisons"]
        assert f["iterations"][-1]["n_removed"] == 0                       # converged
        bins = {b["mag_min"]: b for b in f["scatter_comparisons_by_g"]}
        assert bins[9.0]["scatter_mag"] < 0.01
        for lo in (11.0, 12.0):
            assert 0.8 < bins[lo]["scatter_mag"] / bins[lo]["expected_mag"] < 1.2
    t = pd.read_parquet(WORKDIR / "photometry" / "lightcurves.parquet")
    assert len(t) == dif["n_measures"] and t["comparison"].any()
    known = t["mag_inst_err"].notna()                                    # flux ≤ 0: no magnitude
    assert (t.loc[known, "mag_err"] >= t.loc[known, "mag_inst_err"]).all() and t["mag"][~known].isna().all()


@pytest.mark.skipif(not (WORKDIR / "photometry" / "lightcurves.parquet").exists(),
                    reason="photométrie différentielle sept06 pas encore faite")
def test_reference_detect_sept06():
    """M5 acceptance (#23, #39): indices for every star with 10 valid points per filter; a handful of stars
    above the envelope (≈ 1 %), the blends of the aperture set aside as « à confirmer », the stars above
    through a single bad point (range only, no Stetson J) left unconfirmed."""
    import pandas as pd
    from varstar.cli.bootstrap import run_pipeline
    cfg = load_settings(CONFIG)
    summary = run_pipeline(DATA, cfg, WORKDIR, from_step="detect", sessions=["sept06"], force=True)
    det = summary["detect"]
    assert det["filters"]["H"]["n_stars"] > 3000 and det["filters"]["S"]["n_stars"] > 5000
    for f in det["filters"].values():
        assert 0 < f["n_above"] < 0.02 * f["n_stars"]                    # scatter or range (#39)
    assert det["n_candidates"] >= 1 and det["to_confirm_reasons"]["contamination"] == det["n_to_confirm"]
    v = pd.read_parquet(WORKDIR / "results" / "variability.parquet")
    assert len(v) == det["n_star_filters"] and (v["n_points"] >= 10).all()
    const = v[v["status"] == ""]
    assert 0.8 < (const["scatter"] / const["expected_err"]).median() < 1.3
    assert abs(const["stetson_j"].median()) < 0.05 and 0.4 < const["inv_eta"].median() < 0.6
    assert det["n_candidates"] <= 3                                       # 1 on 2026-12-04
    c = pd.read_csv(WORKDIR / "results" / "candidates.csv")
    assert set(c["status"]) <= {"candidate", "to_confirm"} and c["ra"].notna().all()
