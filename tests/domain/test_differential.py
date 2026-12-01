"""Differential photometry (SPEC §4.8): ensemble, zero points per frame and per segment, on simulated series."""

from __future__ import annotations

import numpy as np
import pytest

from varstar.domain.differential import (ERROR_FLOOR_MAG, EnsembleSettings, FilterMeasures, design, field_order,
                                         fit_clipped, n_field_terms, scatter_by_magnitude, solve_filter)
from builders import simulate_measures as simulate
from varstar.domain.settings import DifferentialSettings

def solve(cols, exclude=(), **settings):
    s = EnsembleSettings(**{"min_snr": 5.0, **settings})
    return solve_filter(FilterMeasures.of(cols, s.min_snr), s, exclude)


def per_star_scatter(cols, res, stars):
    out = []
    for sid in stars:
        sel = (cols["source_id"] == sid) & res.kept
        out.append(np.std(res.mag_diff[sel]))
    return np.array(out)


def test_settings_from_the_configuration():
    s = EnsembleSettings.of(DifferentialSettings(4, "linear", 0.5, 7), min_snr=20.0, zp_drop_max_mag=0.6)
    assert (s.iterations, s.field_term, s.min_frame_fraction, s.min_comparisons, s.zp_drop_max_mag, s.min_snr) == (
        4, "linear", 0.5, 7, 0.6, 20.0)
    assert s.to_dict()["clip_sigma"] == 3.0


def test_field_order_and_design():
    assert field_order("auto", "C") == 2 and field_order("auto", "A") == 0 and field_order("auto", None) == 0
    assert field_order("linear", "A") == 1 and field_order("none", "C") == 0 and field_order("quadratic", "B") == 2
    assert [n_field_terms(o) for o in (0, 1, 2)] == [0, 2, 5]
    a = design(np.array([0.5]), np.array([-1.0]), 2)
    assert a.tolist() == [[1.0, 0.5, -1.0, 0.25, -0.5, 1.0]]


def test_fit_clipped_drops_an_outlier_and_needs_enough_rows():
    y = np.array([0.0, 0.01, -0.01, 0.0, 0.02, -0.02, 0.0, 1.0])
    w = np.full(y.size, 1 / 0.01 ** 2)
    fit = fit_clipped(y, w, np.ones((y.size, 1)), 3.0)
    assert not fit.keep[-1] and fit.n == 7 and abs(fit.coef[0]) < 0.01 and 0 < fit.err < 0.01
    assert fit_clipped(np.array([np.nan]), np.ones(1), np.ones((1, 1)), 3.0) is None
    assert fit_clipped(np.array([1.0, 2.0]), np.ones(2), design(np.zeros(2), np.zeros(2), 1), 3.0) is None


def test_usable_measures():
    cols = simulate(3, {"n/1": 2})
    cols["flagged"][0] = True
    cols["snr"][1] = 4.0
    cols["mag"][2] = np.nan
    m = FilterMeasures.of(cols, 5.0)
    assert m.usable.tolist() == [False, False, False, True, True, True] and len(m) == 6


def test_constant_stars_recover_the_zero_points_of_the_frames():
    """Transparency changing from frame to frame: the zero points follow it, the stars stay constant."""
    clouds = [0.0, 0.05, 0.12, -0.03, 0.30, 0.08, 0.0, 0.02, 0.15, 0.04, -0.01, 0.06]
    cols = simulate(zp=lambda i, seg: clouds[i])
    res = solve(cols)
    zps = np.array([res.frames[f].zp for f in sorted(res.frames)])
    # Instrumental scale: the median zero point of the frames is 0; the differences are those simulated.
    assert np.median(zps) == pytest.approx(0.0, abs=1e-12)
    assert np.allclose(zps - zps[0], np.array(clouds) - clouds[0], atol=0.003)
    # Inside the segment the frame zero points average 0; the segment carries the global constant.
    assert not res.rejected
    assert res.segments["2021-09-06/1"].zp == pytest.approx(np.mean(clouds) - np.median(clouds), abs=0.003)
    # Differential magnitude = true magnitude + a constant; the scatter follows the expected error.
    bright = [str(1000 + s) for s in range(150) if cols["g"][s] < 10.5]
    scatter = per_star_scatter(cols, res, bright)
    expected = np.array([cols["mag_err"][s] for s in range(150) if cols["g"][s] < 10.5])
    assert np.median(scatter / expected) == pytest.approx(1.0, abs=0.2)
    assert res.comparison.sum() > 0 and res.iterations[-1]["n_removed"] == 0
    assert np.all(res.mag_diff_err >= cols["mag_err"])
    f0 = res.frames[sorted(res.frames)[0]]
    assert f0.n_comparisons > 100 and f0.field == [] and f0.status == "ok" and f0.to_dict()["reason"] == ""


def test_a_variable_star_leaves_the_ensemble_and_keeps_its_variations():
    var = "1003"
    cols = simulate(variable=lambda s, i: 0.3 * np.sin(i) if s == 3 else 0.0)
    res = solve(cols)
    assert var in res.removed and res.removed[var]["iteration"] == 1 and var not in res.comparison_stars
    sel = cols["source_id"] == var
    assert not res.comparison[sel].any()
    curve = res.mag_diff[sel] - np.mean(res.mag_diff[sel])
    truth = 0.3 * np.sin(np.arange(12))
    assert np.allclose(curve, truth - truth.mean(), atol=0.02)


def test_excluded_stars_never_enter_the_ensemble():
    cols = simulate(20, {"n/1": 4})
    res = solve(cols, exclude=["1000", "1001", "9999"])
    assert res.excluded == ["1000", "1001"]
    assert "1000" not in res.comparison_stars and np.isfinite(res.mag_diff[cols["source_id"] == "1000"]).all()


def test_flagged_measures_and_sparse_stars_are_not_comparisons():
    # Star 0 flagged on half the frames (< 80 % usable): not a comparison, but measured.
    cols = simulate(30, {"n/1": 10}, flagged=lambda s, i: s == 0 and i % 2 == 0)
    res = solve(cols)
    assert "1000" not in res.comparison_stars and "1001" in res.comparison_stars
    assert np.isfinite(res.mag_diff[cols["source_id"] == "1000"]).all()
    res = solve(cols, min_frame_fraction=0.5)
    assert "1000" in res.comparison_stars
    assert not res.comparison[(cols["source_id"] == "1000") & cols["flagged"].astype(bool)].any()


def test_segment_zero_points_absorb_star_dependent_offsets_and_keep_a_target_step():
    """After a meridian flip each comparison star has its own offset (flat residuals); a target that
    really brightened by 0.1 mag between the two segments keeps its step."""
    rng = np.random.default_rng(5)
    flat = rng.normal(0, 0.02, 150)
    target = 2

    def offset(s, seg):
        if s == target:
            return -0.1 if seg.endswith("/2") else 0.0
        return flat[s] + 0.2 if seg.endswith("/2") else 0.0

    cols = simulate(frames={"n/1": 8, "n/2": 8}, star_offset=offset)
    res = solve(cols)
    seg1, seg2 = res.segments["n/1"], res.segments["n/2"]
    assert seg2.zp - seg1.zp == pytest.approx(0.2, abs=0.01) and seg1.n_shared == seg2.n_shared > 50
    tid = str(1000 + target)
    sel = cols["source_id"] == tid
    step = (np.mean(res.mag_diff[sel & (cols["segment_id"] == "n/2")])
            - np.mean(res.mag_diff[sel & (cols["segment_id"] == "n/1")]))
    assert step == pytest.approx(-0.3, abs=0.02)       # −0.1 intrinsic − 0.2 of the segment, not removed
    # The per-segment offsets of the comparison stars do not add noise inside a segment.
    bright = [str(1000 + s) for s in range(150) if cols["g"][s] < 10.0 and s != target]
    inside = []
    for sid in bright:
        for seg in ("n/1", "n/2"):
            inside.append(np.std(res.mag_diff[(cols["source_id"] == sid) & (cols["segment_id"] == seg)]))
    assert np.median(inside) < 0.01


def test_field_term_removes_a_gradient_that_changes_from_frame_to_frame():
    """Level C (no flat): a quadratic pattern that moves with the frame (pointing drift) is fitted."""
    def pattern(i, u, v):
        return 0.02 * (i % 4) * (u + 0.5 * v * v)

    cols = simulate(300, {"n/1": 8}, field=pattern, level="C")
    with_term = solve(cols)
    without = solve(cols, field_term="none")
    bright = [str(1000 + s) for s in range(300) if cols["g"][s] < 10.0]
    assert np.median(per_star_scatter(cols, with_term, bright)) < 0.6 * np.median(
        per_star_scatter(cols, without, bright))
    f = next(iter(with_term.frames.values()))
    assert f.field_order == 2 and len(f.field) == 5
    assert all(fz.field_order == 0 for fz in without.frames.values())


def test_field_term_lowered_when_too_few_comparison_stars():
    cols = simulate(40, {"n/1": 4}, level="C")
    res = solve(cols)
    assert all(f.field_order < 2 for f in res.frames.values())
    assert any("terme de champ réduit" in n for n in res.notes)


def test_a_cloudy_frame_is_rejected_and_the_others_kept():
    cols = simulate(zp=lambda i, seg: 1.0 if i == 4 else 0.0)
    res = solve(cols, zp_drop_max_mag=0.7)
    (name,) = res.rejected
    assert name.endswith("004.fits") and "point zéro 1.00 mag" in res.rejected[name].reason
    assert not res.kept[cols["calibrated"] == name].any() and res.kept.sum() == 150 * 11
    assert np.isnan(res.mag_diff[~res.kept]).all() and np.isnan(res.zp[~res.kept]).all()
    assert res.frames[name].to_dict()["zp"] is None and res.frames[name].status == "rejected"


def test_frames_with_too_few_comparison_stars_are_rejected():
    cols = simulate(8, {"n/1": 3})
    res = solve(cols, min_comparisons=10)
    assert len(res.rejected) == 3 and all("moins que differential.min_comparisons (10)" in f.reason
                                          for f in res.rejected.values())
    assert not res.kept.any()


def test_segments_without_shared_stars_are_not_tied():
    a = simulate(30, {"a/1": 4}, seed=1)
    b = simulate(30, {"b/1": 4}, seed=2)
    b["source_id"] = np.array([str(2000 + int(s) - 1000) for s in b["source_id"]], dtype=object)
    cols = {k: np.concatenate([a[k], b[k]]) for k in a}
    res = solve(cols)
    assert any("non relié" in n for n in res.notes)
    assert res.segments["a/1"].n_shared == 0


def test_weights_have_an_error_floor():
    assert 0 < ERROR_FLOOR_MAG < 0.01


def test_scatter_by_magnitude():
    star = np.array(["a"] * 4 + ["b"] * 4 + ["c"] * 2)
    mag = np.array([9.5] * 4 + [11.5] * 4 + [12.5] * 2)
    value = np.array([0.0, 0.01, -0.01, 0.0, 0.0, 0.1, -0.1, 0.0, 0.0, 0.0])
    rows = scatter_by_magnitude(mag, star, value, np.full(10, 0.01), [9, 10, 11, 12, 13])
    assert [r["mag_min"] for r in rows] == [9, 11] and rows[0]["n_stars"] == 1 and rows[1]["scatter_mag"] > 0.05
