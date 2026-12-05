"""Lomb–Scargle period search of the candidates (issue #24): same numbers as astropy, significance, warnings."""

import math

import numpy as np
import pytest
from astropy.timeseries import LombScargle
from astropy.timeseries.periodograms.lombscargle import _statistics

from varstar.domain.periods import (MIN_PERIOD_DAYS, CurvePlot, PeriodSearch, centred_by_filter,
                                    false_alarm_probability, frequency_grid, lomb_scargle, phase, search_period)


def night_series(nights=1, n=36, cadence_min=5.0, seed=3):
    """Times (days) of ``n`` frames per night, one night after the other; filters H, S, S in turn."""
    rng = np.random.default_rng(seed)
    t = np.concatenate([k + np.arange(n) * cadence_min / 1440.0 for k in range(nights)])
    band = np.array([("H", "S", "S")[i % 3] for i in range(t.size)])
    night = np.repeat([f"n{k}" for k in range(nights)], n)
    err = rng.uniform(0.004, 0.008, t.size)
    return t, band, night, err, rng


def test_power_and_false_alarm_match_astropy():
    t, _, _, dy, rng = night_series(nights=2)
    y = 0.05 * np.sin(2 * np.pi * t / 0.07) + rng.normal(0, dy) + 3.0
    f = frequency_grid(float(np.ptp(t)))
    assert np.allclose(lomb_scargle(t, y, dy, f), LombScargle(t, y, dy).power(f), atol=1e-9)
    for z in (0.1, 0.3, 0.6):      # astropy's own formula (its periodogram method moves fmax to its own grid)
        assert false_alarm_probability(z, f[-1], t, dy) == pytest.approx(
            _statistics.fap_baluev(z, f[-1], t, y, dy), rel=1e-9)
    # Very significant peak: the probability keeps its precision instead of rounding to 0.
    assert 0 < false_alarm_probability(0.9, f[-1], t, dy) < 1e-20
    assert false_alarm_probability(1.0, f[-1], t, dy) == 0.0
    assert false_alarm_probability(0.5, f[-1], t[:3], dy[:3]) == 1.0


def test_frequency_grid():
    f = frequency_grid(0.12)
    assert f[0] == pytest.approx(1 / 0.12) and f[-1] == pytest.approx(1 / MIN_PERIOD_DAYS)
    assert f[1] - f[0] == pytest.approx(1 / (10 * 0.12), rel=0.01)
    assert frequency_grid(0.01).size == 0 and frequency_grid(0.0).size == 0
    assert frequency_grid(1e5).size == 200_000


def test_one_night_sinusoid_is_found():
    t, band, night, err, rng = night_series()
    mag = 0.08 * np.sin(2 * np.pi * t / 0.04) + rng.normal(0, err) + np.where(band == "H", 0.5, -0.3)
    res, freq, power = search_period("1", t, band, night, mag, err, PeriodSearch(0.01))
    assert res.period_days == pytest.approx(0.04, rel=0.02) and res.significant and res.fap < 1e-10
    assert res.n_cycles > 2 and res.warnings == [] and res.aliases == [] and freq.size == power.size
    d = res.to_dict()
    assert d["significant"] and d["n_points"] == 36 and d["n_nights"] == 1


def test_noise_has_no_significant_period():
    t, band, night, err, rng = night_series(nights=2)
    res, _, _ = search_period("1", t, band, night, rng.normal(0, err), err, PeriodSearch(0.01))
    assert not res.significant and res.fap > 0.01 and math.isfinite(res.period_days)


def test_slow_trend_warns_about_too_few_cycles():
    t, band, night, err, rng = night_series()
    res, _, _ = search_period("1", t, band, night, 1.5 * t + rng.normal(0, err), err, PeriodSearch(0.01))
    assert res.significant and res.n_cycles < 2
    assert res.warnings[0].startswith("moins de deux cycles couverts (1,0) : période peu sûre")


def test_several_nights_warn_about_daily_aliases():
    t, band, night, err, rng = night_series(nights=3, n=30)
    mag = 0.1 * np.sin(2 * np.pi * t / 0.5) + rng.normal(0, err)       # half a day: nightly sampling
    res, _, _ = search_period("1", t, band, night, mag, err, PeriodSearch(0.01))
    assert res.significant and res.n_nights == 3
    # Three short nights cannot tell 1/2 day from 1/3 or 1/4 day: the true period is the best peak or one of the
    # aliases, and both warnings say so.
    periods = [res.period_days] + [a["period_days"] for a in res.aliases]
    assert any(abs(p - 0.5) < 0.005 for p in periods)
    assert any(w.startswith("période proche de 1/") for w in res.warnings)
    assert res.aliases and any("alias journaliers" in w for w in res.warnings)
    assert all(a["power_ratio"] >= 0.8 for a in res.aliases) and len(res.aliases) <= 3


def test_too_few_points_or_too_short():
    t, band, night, err, _ = night_series(n=5)
    res, freq, _ = search_period("1", t, band, night, np.zeros(5), err, PeriodSearch())
    assert math.isnan(res.period_days) and "trop peu de mesures" in res.warnings[0] and freq.size == 0
    t, band, night, err, _ = night_series(n=12, cadence_min=1.0)                   # 11 minutes
    res, _, _ = search_period("1", t, band, night, np.zeros(12), err, PeriodSearch())
    assert math.isnan(res.period_days) and "durée couverte trop courte (11 min" in res.warnings[0]
    assert res.to_dict()["period_days"] is None and res.to_dict()["fap"] is None


def test_centring_phase_and_plot():
    assert centred_by_filter(np.array(["H", "H", "S"]), np.array([1.0, 3.0, 5.0])).tolist() == [-1.0, 1.0, 0.0]
    assert phase(np.array([10.0, 10.25, 10.5]), 0.5, 10.0).tolist() == [0.0, 0.5, 0.0]
    assert PeriodSearch().to_dict()["fap_max"] == 0.01
    p = CurvePlot("t", "s", np.zeros(1), np.array(["H"]), np.zeros(1), np.zeros(1))
    assert not p.folded and CurvePlot("t", "s", p.t, p.band, p.mag, p.err, 0.5, 0.0).folded
