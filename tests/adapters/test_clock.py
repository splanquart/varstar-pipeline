"""AstropyClock: same BJD_TDB as astropy's ``Time.light_travel_time`` star by star, offline (issue #21)."""

import datetime as dt

import astropy.units as u
import astropy.utils.data
import numpy as np
import pytest
from astropy.coordinates import EarthLocation, SkyCoord
from astropy.time import Time
from astropy.utils import iers

from varstar.adapters.clock import AstropyClock
from varstar.domain.timing import Epoch, Site, bjd_tdb, julian_date, light_travel_time_s

PARIS = Site(48.8163888888889, 2.26583333333333, 0.0, "header")
# Centre and corners of the 4° × 2.7° field of NGC 1499 (reference data).
RA = np.array([60.44, 62.91, 57.97, 62.91, 57.97])
DEC = np.array([36.11, 37.46, 37.46, 34.76, 34.76])


def astropy_reference(utc: dt.datetime, site: Site, ra, dec) -> tuple[Time, np.ndarray]:
    """TDB of ``utc`` and light travel time (s) towards each star, by astropy directly."""
    loc = (EarthLocation.from_geocentric(0, 0, 0, unit=u.m) if site.is_geocentre
           else EarthLocation.from_geodetic(site.lon * u.deg, site.lat * u.deg, site.elev * u.m))
    t = Time(utc.isoformat(), scale="utc", location=loc)
    ltt = t.light_travel_time(SkyCoord(ra * u.deg, dec * u.deg), ephemeris="builtin")
    return t.tdb, ltt.to_value(u.s)


ULP_JD_S = float(np.spacing(2459464.5)) * 86400    # 40 µs: resolution of a JD in float64


@pytest.mark.parametrize("utc, site", [
    (dt.datetime(2021, 9, 6, 23, 6, 30, 108000), PARIS),
    (dt.datetime(2021, 10, 8, 3, 2, 30), Site(-24.627, -70.404, 2635.0, "config")),    # Paranal, west longitude
    (dt.datetime(2022, 1, 3, 20, 0, 0), Site(10.0, 350.0, 0.0, "header")),             # longitude > 180
    (dt.datetime(2021, 9, 6, 23, 6, 30), Site.geocentre()),
])
def test_bjd_agrees_with_astropy_star_by_star(utc, site):
    (state,) = AstropyClock().observe([Epoch(utc, site)])
    tdb, ltt = astropy_reference(utc, site, RA, DEC)
    # Light travel time: the domain projection gives astropy's value to better than 1 µs.
    assert np.abs(light_travel_time_s(state, RA, DEC) - ltt).max() < 1e-6
    # TDB and BJD: equal up to the float64 resolution of a JD.
    assert abs(state.jd_tdb - (tdb.jd1 + tdb.jd2)) * 86400 <= ULP_JD_S
    exact = (tdb + ltt * u.s)
    assert np.abs(bjd_tdb(state, RA, DEC) - (exact.jd1 + exact.jd2)).max() * 86400 <= 2 * ULP_JD_S


def test_reference_values_sept06():
    """Mid-exposure of the first H frame of sept06 (2021-09-06 23:04:00.108 UTC + 150 s), frozen values."""
    utc = dt.datetime(2021, 9, 6, 23, 6, 30, 108000)
    (state,) = AstropyClock().observe([Epoch(utc, PARIS)])
    assert state.jd_tdb == pytest.approx(2459464.463649196, abs=1e-9)
    # TDB − UTC = 37 s (TAI − UTC) + 32.184 s (TT − TAI) + TDB − TT (−1.5 ms in September).
    assert (state.jd_tdb - julian_date(utc)) * 86400 == pytest.approx(69.1825, abs=1e-3)
    assert np.linalg.norm(state.position_ls) == pytest.approx(498.454, abs=1e-3)
    ltt = light_travel_time_s(state, RA, DEC)
    assert ltt[0] == pytest.approx(73.381, abs=1e-3)                                  # centre of the field
    assert np.ptp(ltt) == pytest.approx(38.93, abs=0.01)                               # corner to corner
    assert bjd_tdb(state, RA[:1], DEC[:1])[0] == pytest.approx(2459464.4644985134, abs=1e-9)


def test_several_epochs_in_one_call_keep_their_order():
    utcs = [dt.datetime(2021, 9, 6, 23, 0) + dt.timedelta(minutes=10 * i) for i in range(4)]
    epochs = [Epoch(u_, PARIS if i % 2 else Site.geocentre()) for i, u_ in enumerate(utcs)]
    states = AstropyClock().observe(epochs)
    singles = [AstropyClock().observe([e])[0] for e in epochs]
    assert [s.jd_tdb for s in states] == pytest.approx([s.jd_tdb for s in singles], abs=1e-12)
    assert np.allclose([s.position_ls for s in states], [s.position_ls for s in singles], atol=1e-9)
    assert np.all(np.diff([s.jd_tdb for s in states]) > 0)


def test_empty_and_name():
    assert AstropyClock().observe([]) == []
    assert AstropyClock().name().startswith("astropy ") and "builtin" in AstropyClock().name()


def test_offline_even_when_the_iers_tables_are_stale(monkeypatch):
    """Tables deemed stale (``auto_max_age`` tiny): astropy's default setup fails on them, the clock does not
    and never downloads (reproducibility; UT1 − UTC errors cost < 2 µs on the BJD)."""
    calls = []

    def forbidden(*a, **k):
        calls.append(a)
        raise OSError("téléchargement interdit")
    monkeypatch.setattr(astropy.utils.data, "download_file", forbidden)
    with iers.conf.set_temp("auto_max_age", 1e-6):
        monkeypatch.setattr(iers.IERS_Auto, "iers_table", None)
        (state,) = AstropyClock().observe([Epoch(dt.datetime(2021, 9, 6, 23, 6, 30), PARIS)])
    assert np.isfinite(state.jd_tdb) and calls == []
