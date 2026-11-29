"""Reference catalogue (pure): epoch, coverage, field cone, contaminating neighbours."""

import datetime as dt
import math

import numpy as np
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from builders import make_settings, make_solution
from varstar.domain.astrometry import CatalogStars, angular_sep_arcsec
from varstar.domain.catalog import (GAIA_EPOCH, Footprint, Radii, at_epoch, build_catalog, contaminated_in_image,
                                    contamination_zone, coverage,
                                    field_cone, is_contaminating, julian_year, magnitude_histogram, mean_epoch,
                                    neighbor_pairs, propagate)

CFG = make_settings()
P = CFG.photometry          # k_aperture 1.5, annulus 4–7 (× FWHM)
C = CFG.catalog             # G < 14.5, Δmag 2.5
SMALL = dict(width=200, height=100)      # 200 × 100 px at 3.4877″/px: 0.19° × 0.10°


def stars(ra, dec, mag, **kw):
    return CatalogStars(np.asarray(ra, float), np.asarray(dec, float), np.asarray(mag, float), "test",
                        **{k: (np.asarray(v, float) if not isinstance(v, tuple) else v) for k, v in kw.items()})


def offset(ra0, dec0, east_arcsec=0.0, north_arcsec=0.0):
    """A position ``east``/``north`` arcsec away (small offsets)."""
    return ra0 + east_arcsec / 3600 / math.cos(math.radians(dec0)), dec0 + north_arcsec / 3600


# --------------------------------------------------------------------------- epoch


def test_julian_year():
    assert julian_year(dt.datetime(2000, 1, 1, 12)) == 2000.0
    assert julian_year(dt.datetime(2016, 1, 1, 12)) == pytest.approx(2016.0, abs=0.001)
    # Timezone-aware dates are taken in UTC.
    aware = dt.datetime(2021, 9, 7, 3, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    assert julian_year(aware) == julian_year(dt.datetime(2021, 9, 7, 1))


def test_mean_epoch():
    t = [dt.datetime(2021, 8, 28), dt.datetime(2021, 10, 8)]
    assert mean_epoch(t) == pytest.approx((julian_year(t[0]) + julian_year(t[1])) / 2)
    with pytest.raises(ValueError):
        mean_epoch([])


def test_propagate_applies_the_proper_motion():
    s = stars([10.0, 10.0, 10.0, 359.9999], [0.0, 60.0, 60.0, 0.0], [9, 9, 9, 9],
              pmra=[1000.0, 1000.0, np.nan, 1000.0], pmdec=[-2000.0, 0.0, np.nan, 0.0])
    ra, dec = propagate(s, GAIA_EPOCH + 1)
    # 1000 mas/yr = 1″/yr; pmra includes cos δ, so RA moves by 2″ at δ = 60°.
    assert (ra[0] - 10.0) * 3600 == pytest.approx(1.0) and (dec[0] - 0.0) * 3600 == pytest.approx(-2.0)
    assert (ra[1] - 10.0) * 3600 == pytest.approx(2.0, rel=1e-6)
    assert ra[2] == 10.0 and dec[2] == 60.0                    # no proper motion (2-parameter solution)
    assert 0 <= ra[3] < 0.001                                  # wraps at 360°
    # No proper-motion column at all: positions unchanged.
    plain = stars([10.0], [5.0], [9.0])
    assert propagate(plain, 2021.7) == (pytest.approx([10.0]), pytest.approx([5.0]))


def test_at_epoch_moves_the_positions_and_keeps_the_rest():
    s = stars([10.0, 20.0], [0.0, 5.0], [9, 10], pmra=[1000.0, np.nan], pmdec=[0.0, np.nan], bp_rp=[0.8, 1.2],
              ids=("1", "2"))
    moved = at_epoch(s, GAIA_EPOCH + 2)
    assert (moved.ra[0] - 10.0) * 3600 == pytest.approx(2.0) and moved.ra[1] == 20.0
    assert moved.ids == s.ids and moved.mag is s.mag and moved.pmra is s.pmra and moved.source == "test"
    assert s.ra[0] == 10.0                                     # the input is not modified
    assert at_epoch(s, GAIA_EPOCH) is s
    empty = s.select(np.zeros(2, bool))
    assert at_epoch(empty, 2021.7) is empty


@given(st.floats(-80, 80), st.floats(-500, 500), st.floats(-500, 500), st.floats(-20, 20))
@example(0.0, 0.0, 0.0, 0.0)
def test_propagate_moves_by_the_total_proper_motion(dec, pmra, pmdec, years):
    """The angular displacement equals |μ| × Δt (small displacements: well under 1′)."""
    s = stars([120.0], [dec], [10.0], pmra=[pmra], pmdec=[pmdec])
    ra2, dec2 = propagate(s, GAIA_EPOCH + years)
    moved = float(angular_sep_arcsec(120.0, dec, ra2[0], dec2[0]))
    expected = math.hypot(pmra, pmdec) * abs(years) / 1000
    assert moved == pytest.approx(expected, rel=1e-3, abs=1e-6)


# --------------------------------------------------------------------------- field


def test_footprint_contains_and_coverage():
    a = Footprint(make_solution(60.44, 36.11, **SMALL), **SMALL)
    b = Footprint(make_solution(*offset(60.44, 36.11, east_arcsec=300), **SMALL), **SMALL)  # 86 px east
    ra = np.array([60.44, offset(60.44, 36.11, east_arcsec=-300)[0], offset(60.44, 36.11, east_arcsec=500)[0],
                   200.0])
    dec = np.array([36.11, 36.11, 36.11, -40.0])
    assert list(a.contains(ra, dec)) == [True, True, False, False]
    assert list(coverage(ra, dec, [a, b])) == [2, 1, 1, 0]    # union: each star counts its images
    # Border: half a pixel around the pixel centres.
    x_edge = np.array([-0.49, -0.51, 199.49, 199.51])
    r, d = a.wcs.pixel_to_world(x_edge, np.full(4, 50.0))
    assert list(a.contains(r, d)) == [True, False, True, False]


def test_field_cone_holds_every_corner():
    fps = [Footprint(make_solution(60.44, 36.11, **SMALL), **SMALL),
           Footprint(make_solution(*offset(60.44, 36.11, east_arcsec=600, north_arcsec=-200), orientation_deg=180,
                                   **SMALL), **SMALL)]
    ra, dec, radius = field_cone(fps, margin_deg=0.01)
    for fp in fps:
        r, d = fp.corners()
        assert np.all(angular_sep_arcsec(r, d, ra, dec) / 3600 <= radius - 0.01 + 1e-9)
    assert radius < 0.25
    with pytest.raises(ValueError):
        field_cone([])


# --------------------------------------------------------------------------- contamination


def test_radii_and_contaminating_zones():
    r = Radii.of(6.0, P)                         # aperture 9″, annulus 24–42″
    assert (r.aperture, r.annulus_in, r.annulus_out, r.reach) == (9.0, 24.0, 42.0, 42.0)
    seps = np.array([1.0, 17.9, 18.0, 23.9, 24.0, 42.0, 42.1])
    assert list(is_contaminating(seps, r)) == [True, True, False, False, True, True, False]
    assert list(contamination_zone(seps, r)) == ["aperture", "aperture", "", "", "annulus", "annulus", ""]


def test_neighbor_pairs_follow_the_brightness_rule():
    ra0, dec0 = 60.44, 36.11
    pos = [offset(ra0, dec0), offset(ra0, dec0, east_arcsec=10), offset(ra0, dec0, north_arcsec=30),
           offset(ra0, dec0, east_arcsec=60), offset(ra0, dec0, north_arcsec=-20)]
    # target G 12; neighbours: 14.4 (< 12 + 2.5: counts), 13 (counts), 9 (too far), 14.6 (too faint)
    s = stars([p[0] for p in pos], [p[1] for p in pos], [12.0, 14.4, 13.0, 9.0, 14.6])
    ti, ni, sep = neighbor_pairs(np.array([0]), s, s.ra, s.dec, 2.5, 42.0)
    assert list(ti) == [0, 0] and list(ni) == [1, 2]                # sorted by separation, itself excluded
    assert sep == pytest.approx([10.0, 30.0], abs=1e-3)
    empty = neighbor_pairs(np.array([], dtype=int), s, s.ra, s.dec, 2.5, 42.0)
    assert all(a.size == 0 for a in empty)
    assert neighbor_pairs(np.array([0]), s, s.ra, s.dec, 2.5, 0.0)[0].size == 0


# --------------------------------------------------------------------------- the catalogue


@pytest.fixture
def field():
    """One 200 × 100 px image; stars around its centre."""
    ra0, dec0 = 60.44, 36.11
    fp = Footprint(make_solution(ra0, dec0, **SMALL), **SMALL)
    pos = [offset(ra0, dec0),                         # 0  G 10, neighbour 1 inside 2 apertures
           offset(ra0, dec0, east_arcsec=12),         # 1  G 12  (its neighbour 0, G 10, also counts)
           offset(ra0, dec0, north_arcsec=100),       # 2  G 11, neighbour 3 in the gap 18–24″
           offset(ra0, dec0, north_arcsec=120),       # 3  G 13
           offset(ra0, dec0, north_arcsec=-140),      # 4  G 13.5, neighbour 5 in the annulus (30″)
           offset(ra0, dec0, north_arcsec=-170),      # 5  G 16.5: only a neighbour (G ≥ 14.5)
           offset(ra0, dec0, east_arcsec=-250),       # 6  G 14.0, isolated
           offset(ra0, dec0, east_arcsec=-2000),      # 7  G 9, outside the image (not measured)
           offset(ra0, dec0, east_arcsec=150)]        # 8  G 14.7: too faint to be measured
    s = CatalogStars(np.array([p[0] for p in pos]), np.array([p[1] for p in pos]),
                     np.array([10.0, 12.0, 11.0, 13.0, 13.5, 16.5, 14.0, 9.0, 14.7]), "test",
                     tuple(str(100 + i) for i in range(9)), pmra=np.zeros(9), pmdec=np.zeros(9),
                     bp_rp=np.array([0.8, 1.2, np.nan, 1.0, 1.1, 2.0, 0.5, 0.3, 1.0]))
    return s, fp


def test_build_catalog(field):
    s, fp = field
    ref = build_catalog(s, [fp], 2021.7, [6.0, 5.0, 7.0], C, P)       # median FWHM 6″, max 7″
    by_id = {r["source_id"]: r for r in ref.stars}
    assert [r["source_id"] for r in ref.stars] == ["100", "102", "101", "103", "104", "106"]   # brightest first
    assert by_id["100"]["contaminated"] and by_id["100"]["nearest_neighbor_arcsec"] == pytest.approx(12, abs=0.01)
    assert by_id["100"]["contamination_zone"] == "aperture" and by_id["106"]["contamination_zone"] is None
    assert by_id["101"]["contaminated"] and by_id["101"]["nearest_neighbor_dmag"] == -2.0
    assert not by_id["102"]["contaminated"]                        # neighbour in the gap between 18″ and 24″
    assert not by_id["104"]["contaminated"] and by_id["104"]["n_neighbors"] == 0   # G 16.5 ≥ 13.5 + 2.5
    assert not by_id["106"]["contaminated"] and by_id["106"]["nearest_neighbor_arcsec"] is None
    assert by_id["102"]["bp_rp"] is None and by_id["100"]["bp_rp"] == 0.8 and by_id["100"]["n_images"] == 1
    # Neighbours: every pair within the reach of the largest FWHM (7 × 7″ = 49″), counted or not.
    pairs = {(n["source_id"], n["neighbor_id"]) for n in ref.neighbors}
    assert ("102", "103") in pairs and ("100", "101") in pairs and ("101", "100") in pairs
    sm = ref.summary
    assert (sm["n_stars"], sm["n_images"], sm["n_in_every_image"], sm["epoch"]) == (6, 1, 6, 2021.7)
    assert sm["fwhm_median_arcsec"] == 6.0 and sm["radii_arcsec"] == {"aperture": 9.0, "annulus_in": 24.0,
                                                                        "annulus_out": 42.0}
    assert sm["neighbor_reach_arcsec"] == 49.0 and sm["with_proper_motion"]
    assert sum(b["n"] for b in sm["magnitudes"]) == 6


def test_a_fainter_neighbour_counts_with_a_wider_delta(field):
    """G 16.5 next to G 13.5: Δ = 3.0 > 2.5, so it does not count; with Δmag 3.5 it does."""
    s, fp = field
    ref = build_catalog(s, [fp], 2021.7, [6.0], C, P)
    assert not {r["source_id"]: r for r in ref.stars}["104"]["contaminated"]
    wider = make_settings(catalog={"contamination_delta_mag": 3.5}).catalog
    ref = build_catalog(s, [fp], 2021.7, [6.0], wider, P)
    row = {r["source_id"]: r for r in ref.stars}["104"]
    assert row["contaminated"] and row["nearest_neighbor_arcsec"] == pytest.approx(30, abs=0.01)
    assert row["contamination_zone"] == "annulus"
    assert ref.summary["n_contaminated_annulus"] == 1 and ref.summary["n_contaminated_aperture"] == 2


def test_build_catalog_moves_the_stars_to_the_epoch(field):
    s, fp = field
    moving = CatalogStars(s.ra, s.dec, s.mag, s.source, s.ids, pmra=np.full(9, 1000.0), pmdec=np.zeros(9),
                          bp_rp=s.bp_rp)
    ref = build_catalog(moving, [fp], GAIA_EPOCH + 5, [6.0], C, P)
    row = ref.stars[0]
    assert float(angular_sep_arcsec(row["ra"], row["dec"], s.ra[0], s.dec[0])) == pytest.approx(5.0, abs=0.01)


def test_build_catalog_without_ids_or_inputs(field):
    s, fp = field
    anon = CatalogStars(s.ra, s.dec, s.mag)
    ref = build_catalog(anon, [fp], 2021.7, [6.0], C, P)
    assert ref.stars[0]["source_id"] == "#0" and ref.stars[0]["pmra"] is None
    assert not ref.summary["with_proper_motion"]
    with pytest.raises(ValueError, match="aucune image"):
        build_catalog(s, [], 2021.7, [6.0], C, P)
    with pytest.raises(ValueError, match="FWHM"):
        build_catalog(s, [fp], 2021.7, [None, float("nan"), 0.0], C, P)


def test_contaminated_in_image_uses_the_fwhm_of_the_image(field):
    s, fp = field
    ref = build_catalog(s, [fp], 2021.7, [6.0, 7.0], C, P)
    rows = [{k: str(v) for k, v in n.items()} for n in ref.neighbors]     # as read back from the CSV
    assert "102" not in contaminated_in_image(rows, 6.0, P)              # 20″ falls in the gap (18–24″)
    assert "102" in contaminated_in_image(rows, 5.0, P)                  # annulus 20–35″
    assert {"100", "101"} <= contaminated_in_image(rows, 6.0, P)


def test_magnitude_histogram():
    assert magnitude_histogram([], []) == []
    h = magnitude_histogram([9.2, 9.8, 11.5], [True, False, False])
    assert h == [{"g_min": 9.0, "g_max": 10.0, "n": 2, "n_contaminated": 1},
                 {"g_min": 10.0, "g_max": 11.0, "n": 0, "n_contaminated": 0},
                 {"g_min": 11.0, "g_max": 12.0, "n": 1, "n_contaminated": 0}]
