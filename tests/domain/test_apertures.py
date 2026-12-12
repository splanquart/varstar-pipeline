"""Best aperture per bin of G (issue #36, https://github.com/splanquart/varstar-pipeline/issues/36)."""

from __future__ import annotations

import numpy as np
import pytest

from builders import simulate_measures as simulate
from varstar.domain.apertures import (MIN_POINTS, aperture_key, choose_apertures, star_scatter, with_aperture)
from varstar.domain.differential import EnsembleSettings, FilterMeasures, solve_filter

# Jitter (seeing, recentring) not in the stated errors: large in a small aperture.
JITTER = {1.0: 0.018, 1.5: 0.008, 2.0: 0.0045}


def ensembles(cols, rejected=None):
    s = EnsembleSettings(min_snr=5.0)
    main = solve_filter(FilterMeasures.of(cols, s.min_snr), s)
    fixed = {n: f.reason for n, f in main.rejected.items()} if rejected is None else rejected
    out = {1.5: main}
    for k, tag in ((1.0, "k1"), (2.0, "k2")):
        out[k] = solve_filter(FilterMeasures.of(with_aperture(cols, tag), s.min_snr), s, rejected=fixed)
    return out


def test_aperture_key():
    assert [aperture_key(k) for k in (1, 1.5, 2.0)] == ["1.0", "1.5", "2.0"]


def test_magnitudes_of_an_extra_aperture():
    cols = {"mag": np.zeros(3), "flux_k1": np.array([100.0, 0.0, np.nan]), "flux_err_k1": np.array([2.0, 1.0, 1.0])}
    out = with_aperture(cols, "k1")
    assert out["mag"][0] == pytest.approx(-5.0) and np.isnan(out["mag"][1:]).all()
    assert out["mag_err"][0] == pytest.approx(1.0857 * 0.02, rel=1e-4) and np.isnan(out["mag_err"][1:]).all()
    assert out["snr"][0] == 50.0 and out["snr"][1] == 0.0 and np.isnan(out["snr"][2])
    assert cols["mag"].tolist() == [0, 0, 0]                     # the input is not modified


def test_best_aperture_per_bin_on_simulated_series():
    cols = simulate(n_stars=300, frames={"2021-09-06/1": 20}, apertures=JITTER)
    res = ensembles(cols)
    valid = ~cols["flagged"].astype(bool)
    choice = choose_apertures(cols["source_id"], cols["g"], {k: r.mag_diff for k, r in res.items()}, valid, 1.5,
                              [9, 10, 11, 12, 13])
    # Bright stars: the jitter rules, the large aperture wins; faint stars: the sky noise, the small one.
    assert [b["aperture"] for b in choice.bins] == [2.0, 1.5, 1.0, 1.0]
    b = choice.bins[0]
    assert b["n_stars"] > 50 and b["gain"] > 0.1 and b["scatter_mag"]["2.0"] < b["scatter_mag"]["1.5"]
    assert choice.bins[1]["gain"] == 0.0 and "note" not in choice.bins[1]
    # Per measure: the aperture of the star's bin.
    ap = choice.of(cols["source_id"])
    g = cols["g"].astype(float)
    assert (ap[g < 10] == 2.0).all() and (ap[(g >= 11) & (g < 13)] == 1.0).all()


def test_small_bins_small_gains_and_stars_outside_keep_the_main_aperture():
    rng = np.random.default_rng(4)
    n_pts = 20
    stars = np.repeat([f"s{i}" for i in range(30)], n_pts)
    g = np.repeat(np.r_[np.full(5, 9.5), np.full(20, 10.5), np.full(5, 16.0)], n_pts)
    noise = rng.normal(0, 1, stars.size)
    values = {1.5: 0.010 * noise, 1.0: 0.0099 * noise, 2.0: 0.020 * noise}      # 1.0 better by 1 % only
    choice = choose_apertures(stars, g, values, np.ones(stars.size, bool), 1.5, [9, 10, 11])
    few, small = choice.bins
    assert few["n_stars"] == 5 and few["aperture"] == 1.5 and "moins de 10 étoiles" in few["note"]
    assert small["n_stars"] == 20 and small["aperture"] == 1.5 and "gain de moins de 2 %" in small["note"]
    assert small["scatter_mag"]["1.0"] < small["scatter_mag"]["1.5"]
    assert "s29" not in choice.per_star and choice.of(np.array(["s29", "s0"])).tolist() == [1.5, 1.5]
    # An empty bin: no scatter.
    empty = choose_apertures(stars, g, values, np.ones(stars.size, bool), 1.5, [3, 4]).bins[0]
    assert empty["n_stars"] == 0 and empty["scatter_mag"]["1.5"] is None and empty["gain"] is None


def test_the_same_measures_judge_every_aperture():
    stars = np.repeat(["a", "b"], MIN_POINTS + 1)
    v15 = np.arange(stars.size, dtype=float)
    v10 = v15.copy()
    v10[0] = np.nan                                  # star a: one measure missing in 1.0 → left out of both
    valid = np.ones(stars.size, bool)
    valid[-2:] = False                                # star b: two invalid measures → too few points
    judged, scatter = star_scatter(stars, {1.5: v15, 1.0: v10}, valid)
    assert judged == ["a"] and scatter[1.5].size == scatter[1.0].size == 1
    assert scatter[1.5][0] == scatter[1.0][0]


def test_frames_rejected_beforehand_and_no_other():
    cloudy = simulate(zp=lambda i, seg: 1.0 if i == 2 else 0.0)
    s = EnsembleSettings(min_snr=5.0)
    m = FilterMeasures.of(cloudy, s.min_snr)
    assert len(solve_filter(m, s).rejected) == 1
    # The rejections are given: the cloudy frame is kept, another frame is rejected with its reason.
    kept_all = solve_filter(m, s, rejected={})
    assert not kept_all.rejected and kept_all.kept.all()
    name = sorted(set(cloudy["calibrated"].tolist()))[5]
    res = solve_filter(m, s, rejected={name: "rejetée par l'ouverture principale"})
    assert list(res.rejected) == [name] and res.rejected[name].reason == "rejetée par l'ouverture principale"
    assert np.isnan(res.mag_diff[cloudy["calibrated"] == name]).all()
