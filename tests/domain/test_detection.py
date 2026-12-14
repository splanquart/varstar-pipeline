"""Variability detection (SPEC §4.9, DECISIONS D25) on simulated series: constant, sinusoid, eclipse,
steps between nights, contamination; indices checked against hand computations."""

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from builders import LC_JD0, make_settings, simulate_lightcurves
from varstar.domain.detection import (CANDIDATE, CONFIRM_FILTERS, CONFIRM_NIGHTS, CONFIRM_STETSON,
                                      DOUBT_CONTAMINATION, DOUBT_LEVEL_C, ENVELOPE_MIN_WIDTH_MAG, NONE, TO_CONFIRM,
                                      UNCONFIRMED, VARIABILITY_COLUMNS, DetectionCriteria, LightCurves, codes, detect,
                                      envelope, envelope_profile, group_quantile, inverse_von_neumann, reduced_chi2,
                                      robust_sigma, stetson_j)

CRIT = DetectionCriteria()


def run(cols, **kw):
    return detect(LightCurves.of(cols), DetectionCriteria(**kw) if kw else CRIT)


def star_rows(res, star):
    r = res.rows
    idx = np.flatnonzero(r["source_id"] == str(1000 + star))
    return {r["filter"][i]: {c: r[c][i] for c in VARIABILITY_COLUMNS} for i in idx}


def status(res, star):
    rows = star_rows(res, star)
    (st_,) = {r["status"] for r in rows.values()}
    return st_


def sinusoid(amp, period_d):
    return lambda t, night, band: amp * np.sin(2 * np.pi * (t - LC_JD0) / period_d)


def eclipse(depth, start_h, length_h):
    def f(t, night, band):
        h = (t - LC_JD0 - night) * 24
        return np.where((h >= start_h) & (h < start_h + length_h), depth, 0.0)
    return f


def white(sigma, seed=7):
    rng = np.random.default_rng(seed)
    return lambda t, night, band: rng.normal(0, sigma, t.size)


# --------------------------------------------------------------------------- settings


def test_criteria_from_settings():
    c = DetectionCriteria.of(make_settings().detection)
    assert (c.min_points, c.n_sigma, c.pair_max_dt_min, c.require_confirmation) == (10, 5.0, 15.0, True)
    d = c.to_dict()
    assert d["envelope_window"] == 50 and d["confirm_sigma"] == 3.0 and d["high_stetson_j"] == 1.0
    assert d["excluded_flags"] == ["saturated", "edge", "bad_pixel", "amp_glow", "trail"]


# --------------------------------------------------------------------------- simulated series


def test_constant_stars_give_no_candidate():
    res = run(simulate_lightcurves())
    r = res.rows
    assert set(r["filter"]) == {"H", "S"} and len(r["source_id"]) == 400
    assert set(r["status"]) == {NONE} and res.count(CANDIDATE) == 0
    assert res.notes == []
    # Constant stars: χ² ≈ 1, 1/η ≈ 1/2, J ≈ 0, scatter ≈ expected error.
    assert 0.8 < np.median(r["chi2_red"]) < 1.2
    assert 0.4 < np.median(r["inv_eta"]) < 0.6
    assert abs(np.median(r["stetson_j"])) < 0.1
    assert 0.8 < np.median(r["scatter"] / r["expected_err"]) < 1.2
    assert np.all(r["n_points"][r["filter"] == "H"] == 10) and np.all(r["n_points"][r["filter"] == "S"] == 20)
    assert set(r["levels"]) == {"A"} and set(r["n_nights"]) == {1}
    assert np.isnan(r["amp_inter"]).all()


def test_sinusoid_is_a_candidate():
    res = run(simulate_lightcurves(signal={0: sinusoid(0.1, 0.1)}))
    rows = star_rows(res, 0)
    assert status(res, 0) == CANDIDATE
    h, s = rows["H"], rows["S"]
    assert h["above_envelope"] and s["above_envelope"] and h["excess"] > 10
    assert h["confirmations"] == f"{CONFIRM_FILTERS};{CONFIRM_STETSON}" and h["doubts"] == ""
    assert h["stetson_j"] > 3 and h["stetson_j"] == s["stetson_j"]      # one J per star
    assert h["inv_eta"] > 2 and h["chi2_red"] > 20                         # smooth variation
    assert 0.17 < s["amp_intra"] < 0.23                                    # peak to peak 0.2
    assert "au-dessus de l'enveloppe : H" in h["reason"] and "plusieurs filtres" in h["reason"]
    assert res.count(CANDIDATE) == 1
    f = res.filters["H"]
    assert f["n_stars"] == 200 and f["n_above"] == 1 and f["n_candidate"] == 1 and f["n_to_confirm"] == 0
    assert f["envelope"][0]["mag"] < f["envelope"][-1]["mag"]


def test_eclipse_is_a_candidate():
    # 0.3 mag deep for 75 min of a 150 min night: half of the points.
    res = run(simulate_lightcurves(signal={1: eclipse(0.3, 0.5, 1.25)}))
    rows = star_rows(res, 1)
    assert status(res, 1) == CANDIDATE
    assert CONFIRM_STETSON in rows["S"]["confirmations"] and rows["S"]["stetson_j"] > 5
    assert 0.27 < rows["S"]["amp_intra"] < 0.35


@pytest.mark.parametrize("minutes, depth", [(20, 0.1), (40, 0.1), (40, 0.3)])
def test_short_eclipse_is_caught_by_the_range(minutes, depth):
    """https://github.com/splanquart/varstar-pipeline/issues/39: a few points out of 30 hardly move the MAD;
    the 5–95 % range sees them, and consecutive measures in the eclipse confirm it (Stetson J)."""
    res = run(simulate_lightcurves(signal={1: eclipse(depth, 0.5, minutes / 60)}))
    rows = star_rows(res, 1)
    assert status(res, 1) == CANDIDATE
    assert rows["S"]["excess"] < 5 and rows["S"]["spread_excess"] > 5        # the robust scatter alone misses it
    assert rows["S"]["confirmations"] == CONFIRM_STETSON and rows["S"]["stetson_j"] >= 1
    assert "(plage)" in rows["S"]["reason"]
    assert rows["S"]["spread"] == pytest.approx(rows["S"]["amp_intra"])      # one night: the same range


def test_single_outlier_is_not_a_candidate():
    # One H measure (frame 6 of H, S, S …) 0.5 mag off, e.g. an unflagged cosmic ray: with 10 points the
    # range sees it, nothing confirms it (the other filter and the neighbours in time are normal).
    one = lambda t, night, band: np.where(np.abs(t - LC_JD0 - 6 * 5 / 1440.0) < 1e-6, 0.5, 0.0)  # noqa: E731
    res = run(simulate_lightcurves(signal={1: one}))
    rows = star_rows(res, 1)
    assert status(res, 1) == UNCONFIRMED and rows["H"]["spread_excess"] > 5
    assert rows["H"]["stetson_j"] < 1 and rows["H"]["confirmations"] == ""
    assert rows["H"]["reason"].endswith("(plage seule : Stetson J ou plusieurs nuits exigés)")


def test_range_only_is_not_confirmed_by_another_filter():
    # A bad point in H and noise at 3 σ in S do not make a variable: the other filter does not
    # confirm a star above the envelope through its range only (sept06, issue #39).
    one = lambda t, night, band: np.where(np.abs(t - LC_JD0 - 6 * 5 / 1440.0) < 1e-6, 0.5, 0.0)  # noqa: E731
    noisy = white(0.03)
    sig = {1: lambda t, night, band: one(t, night, band) + np.where(band == "S", noisy(t, night, band), 0.0)}
    rows = star_rows(run(simulate_lightcurves(signal=sig)), 1)
    assert rows["H"]["spread_excess"] > 5 and rows["S"]["excess"] >= 3 and rows["H"]["excess"] < 5
    assert rows["H"]["status"] == UNCONFIRMED


@pytest.mark.parametrize("seed", range(1, 11))
def test_constant_stars_over_several_draws(seed):
    res = run(simulate_lightcurves(seed=seed))
    assert res.count(CANDIDATE) == 0 and res.count(TO_CONFIRM) == 0
    assert res.count(UNCONFIRMED) <= 2                                   # never listed as candidates


def test_low_snr_measures_are_kept():
    # The eclipse takes the star below the SNR threshold: low_snr measures still count.
    dip = eclipse(0.3, 0.5, 1.25)
    cols = simulate_lightcurves(signal={1: dip}, flags={"low_snr": lambda s, i: (s == 1) & (i >= 12) & (i < 20)})
    rows = star_rows(run(cols), 1)
    assert rows["S"]["n_points"] == 20 and rows["S"]["amp_intra"] > 0.25


def test_excluded_flags_and_times():
    cols = simulate_lightcurves(flags={"trail": lambda s, i: (s == 3) & (i < 3),
                                       "saturated": lambda s, i: s == 4})
    cols["bjd_tdb"] = np.where(np.arange(len(cols["mag"])) % 2 == 0, np.nan, cols["bjd_tdb"])
    lc = LightCurves.of(cols)
    assert lc.n_rows == len(cols["mag"]) and len(lc) == lc.n_rows - 3 - 30
    assert not np.isnan(lc.t).any()                                       # JD UTC when BJD is unknown
    res = detect(lc, CRIT)
    assert star_rows(res, 3)["S"]["n_points"] == 18 and star_rows(res, 4) == {}


def test_white_noise_without_confirmation_is_unconfirmed():
    # Extra white noise in one filter only, one night: above the envelope, but J ≈ 0 and nothing else.
    noisy = white(0.08)
    sig = {2: lambda t, night, band: np.where(band == "S", noisy(t, night, band), 0.0)}
    res = run(simulate_lightcurves(signal=sig))
    rows = star_rows(res, 2)
    assert status(res, 2) == UNCONFIRMED and rows["S"]["above_envelope"] and not rows["H"]["above_envelope"]
    assert rows["S"]["stetson_j"] < 1 and rows["S"]["confirmations"] == ""
    assert rows["S"]["reason"].endswith("sans confirmation indépendante")
    assert res.filters["S"]["n_unconfirmed"] == 1 and res.count(UNCONFIRMED) == 1
    # Confirmation not required: candidate all the same, and the reason says so.
    res = run(simulate_lightcurves(signal=sig), require_confirmation=False)
    assert status(res, 2) == CANDIDATE and "confirmation non exigée" in star_rows(res, 2)["S"]["reason"]


def test_several_nights_confirm():
    # White noise in one filter, three nights: seen above the envelope of each night.
    noisy = white(0.08)
    nights = (("2021-09-06", "A", 30), ("2021-09-07", "A", 30), ("2021-09-08", "A", 30))
    sig = {2: lambda t, night, band: np.where(band == "S", noisy(t, night, band), 0.0)}
    res = run(simulate_lightcurves(nights=nights, signal=sig))
    rows = star_rows(res, 2)
    assert status(res, 2) == CANDIDATE and rows["S"]["confirmations"] == CONFIRM_NIGHTS
    assert rows["S"]["n_variable_nights"] == 3 and rows["S"]["n_nights"] == 3 and "3 nuits" in rows["S"]["reason"]


def steps(offsets):
    return lambda t, night, band: np.asarray(offsets)[night]


def test_steps_between_level_c_nights_only_are_to_confirm():
    nights = (("2021-09-06", "A", 30), ("2021-09-07", "C", 30), ("2021-09-08", "C", 30))
    res = run(simulate_lightcurves(nights=nights, signal={0: steps([0.0, 0.15, 0.3])}))
    rows = star_rows(res, 0)
    assert status(res, 0) == TO_CONFIRM and rows["H"]["doubts"] == DOUBT_LEVEL_C
    assert "seulement entre sessions de niveau C" in rows["H"]["reason"]
    assert rows["H"]["levels"] == "A,C" and rows["H"]["n_variable_nights"] == 0
    assert 0.28 < rows["H"]["amp_inter"] < 0.32 and rows["H"]["amp_intra"] < 0.1


def test_steps_between_other_nights_are_candidates():
    nights = (("2021-09-06", "A", 30), ("2021-09-07", "A", 30), ("2021-09-08", "C", 30))
    res = run(simulate_lightcurves(nights=nights, signal={0: steps([0.0, 0.15, 0.3])}))
    assert status(res, 0) == CANDIDATE


def test_level_c_with_intra_night_variation_is_a_candidate():
    nights = (("2021-09-06", "C", 30), ("2021-09-07", "C", 30))
    res = run(simulate_lightcurves(nights=nights, signal={0: sinusoid(0.1, 0.1)}))
    assert status(res, 0) == CANDIDATE


def test_contaminated_candidate_is_to_confirm():
    res = run(simulate_lightcurves(signal={0: sinusoid(0.1, 0.1)}, contaminated=(0, 5)))
    rows = star_rows(res, 0)
    assert status(res, 0) == TO_CONFIRM and rows["H"]["doubts"] == DOUBT_CONTAMINATION
    assert rows["H"]["contaminated_fraction"] == 1.0
    assert "contaminée par une voisine dans l'ouverture (100 % des mesures)" in rows["H"]["reason"]
    assert star_rows(res, 5)["H"]["status"] == NONE                        # contaminated but constant


def test_too_few_points_or_stars():
    res = run(simulate_lightcurves(), min_points=25)                     # H has 10 points, S 20
    assert len(res.rows["source_id"]) == 0 and "detection.min_points" in res.notes[0]
    res = run(simulate_lightcurves(n_stars=8))
    assert set(res.rows["status"]) == {NONE} and np.isnan(res.rows["excess"]).all()
    assert res.notes == ["H : 8 étoile(s) seulement, pas d'enveloppe (au moins 10)",
                         "S : 8 étoile(s) seulement, pas d'enveloppe (au moins 10)"]
    assert res.filters["H"] == {"n_stars": 8, "envelope": [], "n_above": 0, "n_candidate": 0, "n_to_confirm": 0,
                                "n_unconfirmed": 0}


# --------------------------------------------------------------------------- indices


def test_stetson_j_by_hand():
    # One band, times 0, 1, 2, 10, 11 min, pairs within 5 min: (0, 1) and (3, 4) paired, 2 alone (not counted).
    t = np.array([0, 1, 2, 10, 11]) / 1440.0
    mag = np.array([0.1, 0.2, -0.1, -0.2, 0.0])
    err = np.full(5, 0.1)
    star, band = np.full(5, "a", dtype=object), np.full(5, "H", dtype=object)
    ids, j, pairs = stetson_j(star, band, t, mag, err, 5 / 1440.0)
    d = math.sqrt(5 / 4) * mag / 0.1                                      # mean 0
    p = [d[0] * d[1], d[3] * d[4]]
    assert list(ids) == ["a"] and pairs[0] == 2
    assert j[0] == pytest.approx(np.mean([math.copysign(math.sqrt(abs(x)), x) for x in p]))


def test_stetson_j_pairs_across_bands_each_normalised_by_its_band():
    # Same variation in two bands of different levels: pairs H–S give a large positive J.
    t = np.arange(12) * 5 / 1440.0
    band = np.array(["H", "S"] * 6, dtype=object)
    wave = np.array([0.1, 0.1, -0.1, -0.1] * 3)
    mag = wave + np.where(band == "H", 10.0, 12.0)
    ids, j, pairs = stetson_j(np.full(12, "a", dtype=object), band, t, mag, np.full(12, 0.01), 6 / 1440.0)
    assert pairs[0] == 6 and j[0] > 5
    # A bad point left alone does not make J large (Stetson 1996 counted it as δ² − 1); no pair: no J.
    t2 = np.concatenate([[k * 20, k * 20 + 1] for k in range(10)] + [[5]]) / 1440.0      # 10 pairs, 1 alone
    m2 = np.concatenate([[0.1, -0.1]] * 10 + [[1.0]])
    ids, j, pairs = stetson_j(np.full(21, "a", dtype=object), np.full(21, "H", dtype=object), t2, m2,
                              np.full(21, 0.1), 5 / 1440.0)
    assert pairs[0] == 10 and abs(j[0]) < 1
    ids, j, pairs = stetson_j(np.full(3, "a", dtype=object), np.full(3, "H", dtype=object), np.arange(3.0),
                              np.array([0.0, 1.0, 0.0]), np.full(3, 0.1), 5 / 1440.0)
    assert pairs[0] == 0 and np.isnan(j[0])
    # A band with a single measure is left out; a star with nothing left has no J.
    ids, j, pairs = stetson_j(np.array(["a", "b"], dtype=object), np.array(["H", "H"], dtype=object),
                              np.zeros(2), np.zeros(2), np.ones(2), 1.0)
    assert ids.size == 0 and j.size == 0


def test_chi2_and_von_neumann():
    gid = np.zeros(6, dtype=np.int64)
    mag = np.array([0.0, 0.1, 0.2, 0.3, 0.4, 0.5])
    chi = reduced_chi2(mag, np.full(6, 0.1), gid, 1)
    assert chi[0] == pytest.approx(np.sum((mag - mag.mean()) ** 2) / 0.01 / 5)
    trend = inverse_von_neumann(mag, np.arange(6.0), gid, 1)[0]
    zigzag = inverse_von_neumann(np.array([0.0, 0.5, 0.1, 0.4, 0.2, 0.3]), np.arange(6.0), gid, 1)[0]
    assert trend == pytest.approx(np.var(mag) * 6 / (0.01 * 5)) and trend > 3 > 1 > zigzag
    assert np.isnan(inverse_von_neumann(np.ones(3), np.arange(3.0), np.zeros(3, np.int64), 1)[0])
    assert np.isnan(reduced_chi2(np.ones(1), np.ones(1), np.zeros(1, np.int64), 1)[0])


def test_envelope():
    mag = np.arange(30.0)
    rng = np.random.default_rng(0)
    expected = 0.01 * 10 ** (0.1 * mag)                                   # steep: × 20 over the range
    scatter = expected * rng.uniform(0.9, 1.1, 30)
    scatter[10] = 10 * expected[10]
    env = envelope(mag, scatter, expected, window=10)
    assert env is not None
    ex = env.excess(scatter)
    assert ex[10] > 100 and np.all(np.abs(np.delete(ex, 10)) < 5)        # the ends are not biased
    ratio = scatter[:10] / expected[:10]
    assert env.centre[0] == pytest.approx(np.median(ratio) * expected[0])  # window shifted at the ends
    assert env.centre[4] == pytest.approx(np.median(ratio) * expected[4])
    flat = envelope(mag, np.full(30, 0.02), np.full(30, 0.02), window=10)
    assert np.all(flat.width == ENVELOPE_MIN_WIDTH_MAG)
    assert envelope(mag[:9], scatter[:9], expected[:9]) is None
    prof = envelope_profile(mag, env, step=10)
    assert [p["mag"] for p in prof] == [0.0, 10.0, 20.0, 29.0]


def test_envelope_without_some_stars():
    """Issue #26: the artificial stars of the injection test are judged against the envelope of the real stars,
    without making it (hundreds of variables at the same magnitude would widen it)."""
    rng = np.random.default_rng(1)
    mag = np.sort(rng.uniform(9, 14, 200))
    expected = 0.003 + 0.004 * 10 ** (0.4 * (mag - 10))
    scatter = expected * rng.uniform(0.9, 1.1, 200)
    real = np.ones(200, bool)
    real[::4] = False                                                      # 50 « artificial » stars …
    scatter[~real] *= 8.0                                                  # … all variable
    alone = envelope(mag[real], scatter[real], expected[real])
    env = envelope(mag, scatter, expected, reference=real)
    assert np.allclose(env.centre[real], alone.centre) and np.allclose(env.width[real], alone.width)
    assert np.all(env.excess(scatter)[~real] > 20)                         # judged against the real stars
    mixed = envelope(mag, scatter, expected)
    assert np.median(mixed.width / env.width) > 1.5                        # they would widen the envelope
    assert envelope(mag, scatter, expected, reference=np.arange(200) < 9) is None


def test_detect_keeps_artificial_stars_out_of_the_envelope():
    cols = simulate_lightcurves(n_stars=120, signal={s: (lambda t, n, b: 0.3 * np.sin(2 * np.pi * t / 0.08))
                                                     for s in range(60, 120)})
    lc = LightCurves.of(cols)
    fakes = frozenset(str(1000 + s) for s in range(60, 120))
    both = detect(lc, CRIT, outside_envelope=fakes)
    status = dict(zip(both.rows["source_id"], both.rows["status"]))
    assert sum(status[f] == CANDIDATE for f in fakes) >= 55
    assert detect(lc, CRIT).count(CANDIDATE) < both.count(CANDIDATE)      # they hide each other otherwise


def test_helpers():
    gid, n, first = codes(np.array(["b", "a", "b", "a"]), np.array(["H", "H", "S", "H"]))
    assert n == 3 and gid[1] == gid[3] and len(set(gid.tolist())) == 3 and first.size == 3
    assert math.isnan(robust_sigma(np.array([np.nan])))
    assert robust_sigma(np.array([1.0, 2.0, 3.0])) == pytest.approx(1.4826)
    assert np.isnan(group_quantile(np.array([1.0]), np.array([1]), 2, 0.5)[0])


@given(st.lists(st.tuples(st.integers(0, 4), st.floats(-10, 10)), min_size=1, max_size=60),
       st.floats(0, 1))
def test_group_quantile_matches_numpy(rows, q):
    gid = np.array([g for g, _ in rows], dtype=np.int64)
    vals = np.array([v for _, v in rows])
    got = group_quantile(vals, gid, 5, q)
    for g in range(5):
        sel = gid == g
        if sel.any():
            assert got[g] == pytest.approx(np.quantile(vals[sel], q), abs=1e-9)
        else:
            assert np.isnan(got[g])
