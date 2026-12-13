"""Image quality (SPEC §4.5): star profiles, measures of a frame, rejection rules."""

import math

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from builders import make_settings
from varstar.domain.quality import (GAUSS_FWHM, GroupReference, ImageMeasure, MeasureSettings, axial_median_deg,
                                    findings, fit_star, group_reference, group_summary, judge_group, measure_image)


def gaussian(shape, x0, y0, flux, sa, sb=None, theta_deg=0.0):
    sb = sa if sb is None else sb
    yy, xx = np.indices(shape, dtype=float)
    t = math.radians(theta_deg)
    u = math.cos(t) * (xx - x0) + math.sin(t) * (yy - y0)
    v = -math.sin(t) * (xx - x0) + math.cos(t) * (yy - y0)
    return flux / (2 * math.pi * sa * sb) * np.exp(-0.5 * ((u / sa) ** 2 + (v / sb) ** 2))


def star_field(shape=(200, 300), sigma=1.5, n=40, seed=3, sky=1000.0, noise=5.0, ellip=None, angle=30.0):
    """Stars on a regular grid (isolated), Gaussian noise, flat sky."""
    rng = np.random.default_rng(seed)
    img = rng.normal(sky, noise, shape)
    h, w = shape
    k = 0
    for y in range(20, h - 19, 32):
        for x in range(20, w - 19, 32):
            if k >= n:
                break
            sb = sigma * (1 - ellip) if ellip else None
            img += gaussian(shape, x + rng.uniform(-0.5, 0.5), y + rng.uniform(-0.5, 0.5),
                            rng.uniform(20000, 60000), sigma, sb, angle)
            k += 1
    return img.astype(np.float32)


# --------------------------------------------------------------------------- one star


def test_fit_star_round_and_elliptical():
    win = gaussian((17, 17), 8.2, 7.9, 30000, 1.6) + 1000
    fwhm, e, _ = fit_star(win)
    assert abs(fwhm - GAUSS_FWHM * 1.6) < 1e-3 and e < 1e-3
    win = gaussian((17, 17), 8, 8, 30000, 2.0, 1.2, 40.0) + 500
    fwhm, e, angle = fit_star(win)
    assert abs(fwhm - GAUSS_FWHM * math.sqrt(2.0 * 1.2)) < 1e-3
    assert abs(e - 0.4) < 1e-3 and abs(angle - 40.0) < 0.1
    # Major axis along y: angle 90° (the fit may swap the axes, the result may not).
    _, e, angle = fit_star(gaussian((17, 17), 8, 8, 30000, 1.0, 2.0, 0.0))
    assert abs(e - 0.5) < 1e-3 and abs(angle - 90.0) < 0.1


def test_fit_star_failures():
    assert fit_star(np.full((17, 17), 100.0)) is None                    # nothing above the background
    off = gaussian((17, 17), 14.5, 8, 30000, 1.5) + 100                 # not centred
    assert fit_star(off) is None
    spike = np.zeros((17, 17))
    spike[8, 8] = 1000.0                                                # a single pixel: too narrow
    assert fit_star(spike) is None


@given(st.lists(st.floats(0, 180, allow_nan=False), min_size=1, max_size=20), st.floats(-720, 720))
@example([179.0, 1.0], 0.0)
@example([0.0, 0.0, 0.0, 2.0], 0.0)
@settings(max_examples=60, deadline=None)
def test_axial_median_is_rotation_equivariant(angles, shift):
    """Axes are modulo 180°: rotating every axis rotates the median by as much (179° and 1° → 0°)."""
    a = axial_median_deg(angles)
    b = axial_median_deg([x + shift for x in angles])
    d = abs((b - (a + shift)) % 180.0)
    assert 0 <= a < 180 and min(d, 180 - d) < 1e-6


def test_axial_median_wraps():
    assert min(axial_median_deg([179.0, 1.0, 0.0]), 180 - axial_median_deg([179.0, 1.0, 0.0])) < 1e-9


# --------------------------------------------------------------------------- one frame


def test_measure_image_on_a_star_field():
    img = star_field(sigma=1.5)
    m = measure_image(img, MeasureSettings(saturation_adu=60000.0))
    assert m.ok and m.n_stars == 40 and m.n_shape == 40 and m.n_saturated == 0
    assert abs(m.fwhm_px - GAUSS_FWHM * 1.5) < 0.05 and m.fwhm_spread_px < 0.05
    assert m.ellipticity < 0.05
    assert abs(m.background_adu - 1000) < 2 and 3 < m.noise_adu < 7 and m.saturated_frac == 0.0
    blurred = measure_image(star_field(sigma=2.5), MeasureSettings())
    assert abs(blurred.fwhm_px - GAUSS_FWHM * 2.5) < 0.1
    trailed = measure_image(star_field(sigma=2.0, ellip=0.4, angle=120.0), MeasureSettings())
    assert abs(trailed.ellipticity - 0.4) < 0.05 and abs(trailed.angle_deg - 120.0) < 3


def test_measure_image_limits_and_saturation():
    img = star_field(sigma=1.5)
    few = measure_image(img, MeasureSettings(shape_stars=5, max_stars=10))
    assert few.n_stars == 10 and few.n_shape == 5
    sat = img.copy()
    sat[:20, :] = 65000.0                      # a saturated band (dawn, a satellite…)
    m = measure_image(sat, MeasureSettings(saturation_adu=60000.0))
    assert abs(m.saturated_frac - 0.1) < 1e-6
    # Stars touching the border or with a close neighbour are counted but not fitted.
    pair = np.random.default_rng(0).normal(100, 3, (60, 60)) + gaussian((60, 60), 30, 30, 40000, 1.5) \
        + gaussian((60, 60), 36, 30, 40000, 1.5) + gaussian((60, 60), 50, 7, 40000, 1.5)
    m = measure_image(pair, MeasureSettings())
    assert m.n_stars == 3 and m.n_shape == 0 and m.fwhm_px is None


def test_measure_image_without_stars_or_pixels():
    blank = np.random.default_rng(1).normal(100, 3, (80, 80))
    m = measure_image(blank, MeasureSettings())
    assert m.ok and m.n_stars == 0 and m.fwhm_px is None and abs(m.background_adu - 100) < 1
    assert measure_image(np.full((20, 20), np.nan), MeasureSettings()).error == "image sans pixel valide"
    holes = star_field()
    holes[50:60, 50:60] = np.nan
    assert measure_image(holes, MeasureSettings()).ok


def test_measure_round_trip_and_settings():
    m = ImageMeasure(n_stars=3, fwhm_px=2.0)
    assert ImageMeasure.from_dict({**m.to_dict(), "status": "ok"}) == m
    assert not ImageMeasure.failed("x").ok
    s = MeasureSettings.of(make_settings().quality, 58000.0)
    assert s.saturation_adu == 58000.0 and s.max_stars == 50000 and s.to_dict()["shape_stars"] == 100


# --------------------------------------------------------------------------- decisions


def good(**kw):
    base = dict(n_stars=300, n_shape=50, fwhm_px=2.5, ellipticity=0.1, angle_deg=10.0, background_adu=1000.0,
                noise_adu=10.0, saturated_frac=1e-5)
    return ImageMeasure(**{**base, **kw})


def test_findings_against_the_group():
    q = make_settings().quality
    ref = GroupReference(fwhm_px=2.5, n_stars_best=300, background_adu=1000.0)
    assert findings(good(), ref, q) == {}
    f = findings(good(fwhm_px=4.6, n_stars=140, background_adu=1600.0, saturated_frac=0.01, ellipticity=0.35),
                 ref, q)
    assert sorted(f) == ["background", "elongation", "fwhm", "saturation", "stars"]
    assert f["fwhm"] == "FWHM 4.60 px > 1.8 × la médiane du groupe (2.50 px)"
    assert f["stars"] == "140 étoiles détectées < 50 % de la meilleure image (300)"
    assert f["elongation"] == "étoiles allongées : ellipticité 0.35 > 0.3 (axe à 10°)"
    assert "axe à 10°" in f["elongation"] and "1.000 % de pixels saturés" in f["saturation"]
    assert findings(good(fwhm_px=None, n_stars=2, n_saturated=1), ref, q)["no_stars"] == \
        "aucune étoile mesurable (2 détectée(s), 1 saturée(s))"
    assert findings(ImageMeasure.failed("illisible"), ref, q) == {"error": "mesure impossible : illisible"}
    # No reference (nothing measured, negative background): those criteria are left out.
    assert findings(good(background_adu=50.0), GroupReference(None, 0, -3.0), q) == {}


def test_judge_group_rejects_on_the_configured_criteria_only():
    q = make_settings().quality
    images = {
        "a": {"measure": good(), "solved": True, "scale_arcsec": 3.5, "time": "t1"},
        "b": {"measure": good(fwhm_px=2.6), "solved": True, "scale_arcsec": 3.5, "time": "t2"},
        "c": {"measure": good(fwhm_px=5.0), "solved": True, "scale_arcsec": 3.5, "time": "t3"},       # seeing
        "d": {"measure": good(n_stars=100, background_adu=2500.0), "solved": True, "time": "t4"},     # clouds+Moon
        "e": {"measure": good(ellipticity=0.5), "solved": True, "time": "t5"},                        # trails
        "f": {"measure": ImageMeasure.failed("illisible"), "solved": True, "time": "t6"},
        "g": {"measure": good(fwhm_px=9.0), "solved": False, "time": "t7"},                           # no WCS
    }
    j = judge_group(images, q)
    rows = j["images"]
    # Reference over every measured image, the one without WCS included (median of 2.5 ×3, 2.6, 5, 9).
    assert j["reference"] == {"fwhm_px": 2.55, "n_stars_best": 300, "background_adu": 1000.0, "ellipticity": 0.1}
    assert {k: r["status"] for k, r in rows.items()} == {"a": "ok", "b": "ok", "c": "rejected", "d": "rejected",
                                                         "e": "rejected", "f": "rejected", "g": "unsolved"}
    assert rows["d"]["rejected_by"] == ["stars"] and rows["d"]["findings"] == ["background", "stars"]
    # Elongated among round images: rejected by default (issue #26).
    assert rows["e"]["findings"] == ["elongation"] and rows["e"]["rejected_by"] == ["elongation"]
    assert rows["f"]["rejected_by"] == ["error"] and rows["g"]["findings"] == ["fwhm"]
    assert abs(rows["a"]["fwhm_arcsec"] - 8.75) < 1e-9 and rows["d"]["fwhm_arcsec"] is None
    assert (j["n"], j["n_ok"], j["n_rejected"], j["n_unsolved"]) == (7, 2, 4, 1)
    assert "measure" not in rows["a"] and rows["a"]["time"] == "t1"
    # The user chooses the criteria: the P6 findings may reject too, elongation may only be flagged.
    strict = make_settings(quality={"reject_on": ["fwhm", "stars", "background"]}).quality
    rows = judge_group(images, strict)["images"]
    assert rows["e"]["status"] == "ok" and rows["d"]["rejected_by"] == ["background", "stars"]


def test_a_whole_elongated_group_is_kept():
    # sept12 in 2021: every frame trailed by the tracking (ellipticity 0.47 to 0.72): kept, flagged (issue #26).
    q = make_settings().quality
    images = {f"s{i}": {"measure": good(ellipticity=e), "solved": True} for i, e in enumerate((0.47, 0.53, 0.54,
                                                                                              0.62))}
    j = judge_group(images, q)
    assert j["n_ok"] == 4 and abs(j["reference"]["ellipticity"] - 0.535) < 1e-9
    assert {tuple(r["findings"]) for r in j["images"].values()} == {("elongated_group",)}
    assert "médiane du groupe 0.5" in j["images"]["s3"]["reasons"][0]
    # One more frame, much worse than the others: rejected.
    images["s4"] = {"measure": good(ellipticity=0.8), "solved": True}
    assert judge_group(images, q)["images"]["s4"]["rejected_by"] == ["elongation"]
    from varstar.domain.qa.quality import quality_checks
    (item,) = quality_checks([{"key": "k", "label": "sept12 / S", "judged": j}])
    assert "étoiles allongées dans tout le groupe sur 4/4" in item.message
    assert "ellipticité jusqu'à 0.62" in item.message and "ellipticity_max_excess" in item.message


def test_unsolved_artefacts_do_not_raise_the_star_bar():
    # https://github.com/splanquart/varstar-pipeline/issues/27: a foggy image of removed/ counted 11916
    # « stars » (unsolved); the 10 good images (~5000 stars) were rejected for too few stars.
    q = make_settings().quality
    images = {f"g{i}": {"measure": good(n_stars=5000 + i), "solved": True} for i in range(3)}
    images["fog"] = {"measure": good(n_stars=11916, background_adu=18700.0), "solved": False}
    j = judge_group(images, q)
    assert j["reference"]["n_stars_best"] == 5002 and j["n_ok"] == 3
    assert j["images"]["fog"]["status"] == "unsolved"
    # Nothing solved: every image counts, as before.
    assert group_reference([good(n_stars=10), good(n_stars=40)], [False, False]).n_stars_best == 40


def test_group_reference_and_summary():
    ref = group_reference([good(fwhm_px=None), ImageMeasure.failed("x")])
    assert ref == GroupReference(None, 300, 1000.0, 0.1)
    assert group_reference([]) == GroupReference(None, 0, None)
    j = judge_group({"a": {"measure": good(), "solved": True, "scale_arcsec": 3.5},
                     "a2": {"measure": good(), "solved": True, "scale_arcsec": 3.5},
                     "b": {"measure": good(fwhm_px=6.0), "solved": True}}, make_settings().quality)
    row = group_summary("k", "sept06 / H", j)
    assert row["n_ok"] == 2 and row["n_rejected"] == 1
    assert row["fwhm_median_px"] == 2.5 and row["fwhm_median_arcsec"] == 8.75
    assert row["n_stars_best"] == 300 and row["label"] == "sept06 / H"
    none = group_summary("k", "l", judge_group({"a": {"measure": ImageMeasure.failed("x"), "solved": True}},
                                               make_settings().quality))
    assert none["fwhm_median_px"] is None and none["n_rejected"] == 1


@pytest.mark.parametrize("bad, msg", [(["fwhm", "moon"], "critère(s) inconnu(s) moon"), ("fwhm", "liste attendue")])
def test_reject_on_is_checked(bad, msg):
    import re
    from varstar.domain.settings import SettingsError
    with pytest.raises(SettingsError, match=re.escape(msg)):
        make_settings(quality={"reject_on": bad})
    assert make_settings(quality={"reject_on": ["stars", "stars", "fwhm"]}).quality.reject_on == ("stars", "fwhm")
