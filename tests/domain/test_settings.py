"""Interpretation of matching.same_optical_setup (periods where flats can be shared)."""

import datetime as dt

import pytest

from varstar.domain.settings import optical_setup_periods


def cfg(periods):
    return periods


def test_periods_accept_strings_dates_and_datetimes_and_reorder():
    periods = optical_setup_periods(cfg([["2021-09-02", "2021-09-07"],
                                         [dt.datetime(2021, 9, 20, 12), dt.date(2021, 9, 12)]]))
    assert periods == [(dt.date(2021, 9, 2), dt.date(2021, 9, 7)), (dt.date(2021, 9, 12), dt.date(2021, 9, 20))]


@pytest.mark.parametrize("raw", [None, []])
def test_no_period(raw):
    assert optical_setup_periods(cfg(raw)) == []


@pytest.mark.parametrize("bad", [["2021-09-02"], "2021-09-02", ["2021-09-02", "2021-09-03", "2021-09-04"]])
def test_invalid_period_is_reported_in_french(bad):
    with pytest.raises(ValueError, match="période invalide"):
        optical_setup_periods(cfg([bad]))


def test_astrometry_engine_is_checked():
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    assert make_settings().astrometry.engine == "internal"
    assert make_settings().astrometry.tap_urls[0].startswith("https://gaia.ari")
    with pytest.raises(SettingsError, match="astrometry.engine = 'siril'.*D17"):
        make_settings(astrometry={"engine": "siril"})


def test_rotation_answers_are_parsed_and_checked():
    import datetime as dt
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    a = make_settings().astrometry
    assert a.whole_train_rotation is None and a.whole_train_rotation_nights == ()
    a = make_settings(astrometry={"whole_train_rotation_nights": {dt.date(2021, 9, 2): True, "2021-08-31": False}}).astrometry
    assert a.whole_train_rotation_nights == ((dt.date(2021, 8, 31), False), (dt.date(2021, 9, 2), True))
    with pytest.raises(SettingsError, match="true ou false"):
        make_settings(astrometry={"whole_train_rotation_nights": {"2021-09-02": "oui"}})
    with pytest.raises(SettingsError, match="date invalide"):
        make_settings(astrometry={"whole_train_rotation_nights": {"hier": True}})
    with pytest.raises(SettingsError, match="AAAA-MM-JJ"):
        make_settings(astrometry={"whole_train_rotation_nights": [True]})


def test_catalog_and_photometry_sections_are_typed():
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    cfg = make_settings()
    assert cfg.catalog.source == "gaia_dr3" and cfg.catalog.mag_limit_g == 14.5          # Q6, DECISIONS D20
    assert cfg.catalog.contamination_delta_mag == 2.5
    p = cfg.photometry
    assert (p.k_aperture, p.extra_apertures, p.annulus_in, p.annulus_out) == (1.5, (1.0, 2.0), 4.0, 7.0)
    with pytest.raises(SettingsError, match="catalog.mag_limit_g"):
        make_settings(catalog={"mag_limit_g": "quinze"})
    with pytest.raises(SettingsError, match="annulus_out doit dépasser"):
        make_settings(photometry={"annulus_in": 7.0, "annulus_out": 7.0})


# --------------------------------------------------------------------------- site (issue #21)


def test_site_defaults_to_no_fallback():
    from builders import make_settings
    s = make_settings().site
    assert (s.lat, s.lon, s.elev) == (None, None, 0.0) and s.as_tuple() == (None, None, 0.0)
    assert make_settings(site={"lat": 48.8, "lon": 2.3, "elev": 35}).site.as_tuple() == (48.8, 2.3, 35.0)


@pytest.mark.parametrize("site, message", [
    ({"lat": 48.8}, "vont ensemble"),
    ({"lon": 2.3}, "vont ensemble"),
    ({"lat": 95, "lon": 2.3}, "site.lat = 95 hors"),
    ({"lat": 48.8, "lon": 400}, "site.lon = 400 hors"),
    ({"lat": "Paris", "lon": 2.3}, "nombre attendu"),
])
def test_invalid_site_is_reported_in_french(site, message):
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    with pytest.raises(SettingsError, match=message):
        make_settings(site=site)


# --------------------------------------------------------------------------- differential (issue #22)


def test_differential_section_is_typed():
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    d = make_settings().differential
    assert (d.ensemble_iterations, d.field_term, d.min_frame_fraction, d.min_comparisons) == (5, "quadratic", 0.8, 10)
    assert make_settings(differential={"field_term": None}).differential.field_term == "none"
    assert make_settings(differential={"field_term": "quadratic"}).differential.field_term == "quadratic"
    assert d.best_aperture is True and d.aperture_bins_g == (6.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0)


@pytest.mark.parametrize("values, message", [
    ({"field_term": "cubic"}, "differential.field_term = 'cubic'"),
    ({"ensemble_iterations": 0}, "ensemble_iterations doit valoir au moins 1"),
    ({"min_frame_fraction": 0.0}, "min_frame_fraction = 0 hors de"),
    ({"min_frame_fraction": 1.5}, "min_frame_fraction = 1.5 hors de"),
    ({"min_comparisons": 0}, "min_comparisons doit valoir au moins 1"),
    ({"aperture_bins_g": [10]}, "aperture_bins_g doit donner au moins deux bornes croissantes"),
    ({"aperture_bins_g": [10, 9]}, "aperture_bins_g doit donner au moins deux bornes croissantes"),
])
def test_invalid_differential_settings(values, message):
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    with pytest.raises(SettingsError, match=message):
        make_settings(differential=values)


# --------------------------------------------------------------------------- detection (issue #23)


def test_detection_section_is_typed():
    from builders import make_settings
    d = make_settings().detection
    assert (d.min_points, d.n_sigma_envelope, d.stetson_pair_max_dt_min, d.require_independent_confirmation,
            d.lomb_scargle, d.ls_fap_max, d.vsx_match_radius_arcsec) == (10, 5.0, 15.0, True, True, 0.01, 7.0)
    c = make_settings().catalog
    assert c.vsx_source == "vizier" and c.vsx_urls == ("https://vizier.cds.unistra.fr", "https://vizier.cfa.harvard.edu")


@pytest.mark.parametrize("values, message", [
    ({"min_points": 2}, "detection.min_points doit valoir au moins 3"),
    ({"n_sigma_envelope": 0}, "detection.n_sigma_envelope = 0 doit être positif"),
    ({"stetson_pair_max_dt_min": -1}, "stetson_pair_max_dt_min = -1 doit être positif"),
    ({"vsx_match_radius_arcsec": 0}, "vsx_match_radius_arcsec = 0 doit être positif"),
    ({"ls_fap_max": 0}, "detection.ls_fap_max = 0 doit être entre 0 et 1"),
    ({"ls_fap_max": 1.5}, "detection.ls_fap_max = 1.5 doit être entre 0 et 1"),
    ({"require_independent_confirmation": "oui"}, "true ou false attendu"),
])
def test_invalid_detection_settings(values, message):
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    with pytest.raises(SettingsError, match=message):
        make_settings(detection=values)


@pytest.mark.parametrize("key,value,message", [("trail_neighbours", 0, "au moins 1"), ("trail_sigma", 0, "positif"),
                                               ("trail_min_length_px", -5, "positif"),
                                               ("trail_margin_fwhm", -1, "positif ou nul")])
def test_trail_settings_are_checked(key, value, message):
    from builders import make_settings
    from varstar.domain.settings import SettingsError
    q = make_settings().quality
    assert (q.trails, q.trail_sigma, q.trail_min_length_px, q.trail_neighbours) == (True, 3.0, 100.0, 4)
    with pytest.raises(SettingsError, match=f"quality.{key}.*{message}"):
        make_settings(quality={key: value})
