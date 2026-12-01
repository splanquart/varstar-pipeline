"""Time of the measures (issue #21): mid-exposure, JD, site, light travel time towards each star."""

import datetime as dt
import math

import numpy as np
import pytest

from varstar.domain.timing import (CONFIG, GEOCENTRE, GEOCENTRE_MAX_ERROR_MS, HEADER, ObserverState, Site, bjd_tdb,
                                   distance_km, frame_site, julian_date, light_travel_time_s, mid_exposure,
                                   site_problem, unit_vectors)

PARIS = (48.8163888888889, 2.26583333333333)
NO_CONFIG = (None, None, 0.0)


@pytest.mark.parametrize("utc, jd", [
    (dt.datetime(2000, 1, 1, 12), 2451545.0),                  # J2000
    (dt.datetime(1858, 11, 17), 2400000.5),                    # MJD 0
    (dt.datetime(2021, 9, 7), 2459464.5),
    (dt.datetime(2021, 9, 6, 23, 6, 30, 500000), 2459464.5 - (53 * 60 + 29.5) / 86400),
    (dt.datetime(2021, 9, 7, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=2))), 2459464.5 - 2 / 24),
])
def test_julian_date_of_known_instants(utc, jd):
    assert julian_date(utc) == pytest.approx(jd, abs=1e-9)


def test_mid_exposure_is_date_obs_plus_half_the_exposure():
    start = dt.datetime(2021, 9, 6, 23, 4, 0, 108000)
    assert mid_exposure(start, 300.0) == dt.datetime(2021, 9, 6, 23, 6, 30, 108000)
    assert mid_exposure(start.replace(tzinfo=dt.timezone.utc), 1.0) == dt.datetime(2021, 9, 6, 23, 4, 0, 608000)
    assert mid_exposure(None, 300.0) is None
    assert mid_exposure(start, None) is None
    assert mid_exposure(start, float("nan")) is None


@pytest.mark.parametrize("lat, lon, problem", [
    (48.8, 2.3, None), (-33.9, 151.2, None), (10.0, 350.0, None),
    (None, 2.3, "absents"), (48.8, None, "absents"),
    (float("nan"), 2.3, "non numériques"),
    (91.0, 2.3, "SITELAT = 91 hors"), (48.8, -181.0, "SITELONG = -181 hors"),
    (0.0, 0.0, "valeur par défaut"),
])
def test_site_problem(lat, lon, problem):
    got = site_problem(lat, lon)
    assert (got is None) if problem is None else (problem in got)


def test_frame_site_header_then_config_then_geocentre():
    s = frame_site(*PARIS, None, (10.0, 20.0, 30.0))
    assert s == Site(PARIS[0], PARIS[1], 0.0, HEADER) and not s.is_geocentre
    assert frame_site(*PARIS, 85.0, NO_CONFIG).elev == 85.0
    assert frame_site(*PARIS, float("nan"), NO_CONFIG).elev == 0.0
    # Missing or unusable header: the configuration, then the geocentre.
    assert frame_site(None, None, None, (10.0, 20.0, 30.0)) == Site(10.0, 20.0, 30.0, CONFIG)
    assert frame_site(0.0, 0.0, 0.0, (10.0, 20.0, 30.0)).source == CONFIG
    geo = frame_site(None, 2.0, None, NO_CONFIG)
    assert geo == Site.geocentre() and geo.source == GEOCENTRE and geo.is_geocentre
    assert geo.to_dict() == {"lat": None, "lon": None, "elev": 0.0, "source": "geocenter"}


def test_distance_between_sites():
    assert distance_km((*PARIS, 0.0), (*PARIS, 0.0)) == 0.0
    # 1° of latitude ≈ 111.2 km on the sphere; 3 km of height.
    assert distance_km((48.0, 2.0, 0.0), (49.0, 2.0, 0.0)) == pytest.approx(111.19, abs=0.01)
    assert distance_km((48.0, 2.0, 0.0), (48.0, 2.0, 3000.0)) == pytest.approx(3.0)
    assert distance_km((0.0, 0.0, 0.0), (0.0, 180.0, 0.0)) == pytest.approx(math.pi * 6371.0)


def test_geocentre_error_bound_is_earth_radius_over_c():
    assert GEOCENTRE_MAX_ERROR_MS == pytest.approx(21.27, abs=0.01)


def test_unit_vectors_point_to_the_axes():
    v = unit_vectors(np.array([0.0, 90.0, 123.0]), np.array([0.0, 0.0, 90.0]))
    assert np.allclose(v, [[1, 0, 0], [0, 1, 0], [0, 0, 1]], atol=1e-15)
    assert np.allclose(np.linalg.norm(unit_vectors(np.array([60.44]), np.array([36.11])), axis=1), 1.0)


def test_light_travel_time_is_the_projection_on_each_star():
    """Observer 500 light-seconds from the barycentre along +x: the delay is 500 s × cos(angle)."""
    state = ObserverState(2459464.5, (500.0, 0.0, 0.0))
    ra, dec = np.array([0.0, 180.0, 90.0, 60.0, 0.0]), np.array([0.0, 0.0, 0.0, 0.0, 60.0])
    assert np.allclose(light_travel_time_s(state, ra, dec), [500.0, -500.0, 0.0, 250.0, 250.0], atol=1e-9)
    bjd = bjd_tdb(state, ra, dec)
    assert bjd.dtype == np.float64
    assert np.allclose((bjd - 2459464.5) * 86400, [500.0, -500.0, 0.0, 250.0, 250.0], atol=1e-4)


def test_two_stars_4_degrees_apart_differ_by_tens_of_seconds():
    """Why the delay is computed per star (DECISIONS D22): over the 4° field, up to 20 s."""
    state = ObserverState(2459464.5, (0.0, 499.0, 0.0))
    dt_s = np.diff(light_travel_time_s(state, np.array([60.44 - 2.47, 60.44 + 2.47]), np.array([36.11, 36.11])))
    assert 10 < abs(dt_s[0]) < 40
