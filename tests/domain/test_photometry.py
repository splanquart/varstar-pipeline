"""Forced aperture photometry (domain): exact pixel weights, flux, error, flags, recentring."""

import math

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from builders import make_settings, make_solution
from varstar.domain.masks import DEAD, HOT, VERY_HOT
from varstar.domain.photometry import (ApertureSettings, FramePhotometry, Neighbours, aperture_tag, bad_pixel_bits,
                                       circle_box_area, contamination_in_frame, flag_counts, measure_columns,
                                       measure_frame, pixel_weights, place_stars)

SIGMA = 1.5
FWHM = 2.3548 * SIGMA
GAIN = 0.25


def gaussian_frame(stars, shape=(120, 160), sky=1000.0, noise=0.0, seed=1, sigma=SIGMA):
    rng = np.random.default_rng(seed)
    yy, xx = np.indices(shape, dtype=float)
    img = np.full(shape, sky) + (rng.normal(0, noise, shape) if noise else 0.0)
    for x, y, f in stars:
        img += f / (2 * math.pi * sigma ** 2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))
    return img.astype(np.float32)


def enclosed(k: float) -> float:
    """Fraction of a Gaussian star within k × FWHM."""
    r = k * FWHM
    return 1 - math.exp(-r * r / (2 * SIGMA ** 2))


# =========================================================================== exact weights


def test_circle_box_area_known_values():
    assert float(circle_box_area(-5, 5, -5, 5, 1.0)) == pytest.approx(math.pi)
    assert float(circle_box_area(0, 5, 0, 5, 1.0)) == pytest.approx(math.pi / 4)
    # Circular segment above y = 0.5: r² acos(d/r) − d √(r² − d²).
    assert float(circle_box_area(-1, 1, 0.5, 2, 1.0)) == pytest.approx(math.acos(0.5) - 0.5 * math.sqrt(0.75))
    assert float(circle_box_area(2, 3, 2, 3, 1.0)) == 0.0
    assert float(circle_box_area(-0.1, 0.1, -0.1, 0.1, 1.0)) == pytest.approx(0.04)
    assert float(circle_box_area(0, 1, 0, 1, 0.0)) == 0.0


@settings(max_examples=60, deadline=None)
@given(cx=st.floats(-0.5, 0.5), cy=st.floats(-0.5, 0.5), r=st.floats(0.3, 12.0))
@example(cx=0.0, cy=0.0, r=0.5)
@example(cx=0.5, cy=-0.5, r=2.3)
def test_pixel_weights_sum_to_the_disc_area(cx, cy, r):
    """Partition: the pixels of a grid share the disc exactly, each one between 0 and 1."""
    h = int(math.ceil(r)) + 2
    edges = np.arange(-h, h + 2) - 0.5
    w = pixel_weights((edges - cx)[None, :], (edges - cy)[None, :], r)[0]
    assert w.sum() == pytest.approx(math.pi * r * r, rel=1e-9)
    assert w.min() >= 0 and w.max() <= 1 + 1e-12


def test_pixel_weights_are_symmetric():
    edges = np.arange(-4, 6) - 0.5
    w = pixel_weights(edges[None, :], edges[None, :], 2.7)[0]
    assert np.allclose(w, w.T) and np.allclose(w, w[::-1, ::-1])


# =========================================================================== settings


def test_settings_from_the_configuration():
    cfg = make_settings()
    s = ApertureSettings.of(cfg.photometry, cfg.masks.bad_pixel_flags, 65532)
    assert s.saturation_adu == pytest.approx(0.85 * 65532) and s.low_snr == 5.0 and s.recenter_min_snr == 20
    assert s.bad_pixel_bits == bad_pixel_bits(["very_hot", "unstable", "cold", "dead", "saturated"])
    assert s.bad_pixel_bits & HOT == 0 and s.bad_pixel_bits & VERY_HOT
    assert s.extras == (1.0, 2.0) and s.to_dict()["k_aperture"] == 1.5
    assert ApertureSettings.of(cfg.photometry, (), None).saturation_adu is None
    assert ApertureSettings(extra_apertures=(1.5, 2.0, 2.0)).extras == (2.0,)
    with pytest.raises(ValueError, match="inconnue : lukewarm"):
        bad_pixel_bits(["lukewarm"])


def test_aperture_tags_and_columns():
    assert [aperture_tag(k) for k in (1.0, 2.0, 2.5)] == ["k1", "k2", "k2p5"]
    cols = measure_columns(ApertureSettings())
    assert cols[:3] == ("x", "y", "dx") and "flux_k1" in cols and "flux_err_k2" in cols and cols[-1] == "low_snr"


# =========================================================================== flux and error


def test_flux_of_gaussian_stars():
    stars = [(30.3, 40.7, 40000.0), (80.0, 60.2, 20000.0), (120.6, 90.5, 10000.0)]
    img = gaussian_frame(stars)
    x, y = np.array([s[0] for s in stars]), np.array([s[1] for s in stars])
    res = measure_frame(img, x, y, FWHM, GAIN, ApertureSettings(recenter_max_px=0))
    assert res.ok and res.notes == ()
    c = res.columns
    flux = np.array([s[2] for s in stars])
    assert np.allclose(c["flux"] / flux, enclosed(1.5), atol=2e-3)
    # Small aperture (r = 3.5 px): the pixels sample the profile at their centre, ≈ 1 % off a true integral.
    assert np.allclose(c["flux_k1"] / flux, enclosed(1.0), atol=0.01)
    assert np.allclose(c["flux_k2"] / flux, enclosed(2.0), atol=2e-3)
    assert np.allclose(c["sky_adu"], 1000.0) and np.allclose(c["area_px"], math.pi * (1.5 * FWHM) ** 2)
    assert np.allclose(c["aperture_px"], 1.5 * FWHM)
    assert np.allclose(c["mag"], -2.5 * np.log10(c["flux"]))
    assert not any(c[f].any() for f in ("saturated", "edge", "bad_pixel", "amp_glow", "low_snr", "recentered"))


def test_error_follows_the_ccd_equation_and_the_observed_scatter():
    """Sky 1000 ADU with its photon noise (gain 0.25): the predicted error matches the scatter of the flux."""
    grid = [(x, y, 20000.0) for x in range(30, 380, 50) for y in range(30, 280, 50)]
    errs, fluxes = [], []
    for seed in range(4):
        rng = np.random.default_rng(seed)
        img = gaussian_frame(grid, shape=(300, 400)).astype(float)
        img = rng.poisson(img * GAIN) / GAIN + rng.normal(0, 1.5 / GAIN, img.shape)
        c = measure_frame(img.astype(np.float32), np.array([g[0] for g in grid], float),
                          np.array([g[1] for g in grid], float), FWHM, GAIN,
                          ApertureSettings(recenter_max_px=0)).columns
        errs.append(c["flux_err"])
        fluxes.append(c["flux"])
    scatter = np.std(np.concatenate(fluxes))
    predicted = np.median(np.concatenate(errs))
    assert scatter == pytest.approx(predicted, rel=0.2)
    # Model and measured sky noise agree when the sky is pure photon noise.
    assert np.median(c["sky_noise_model_adu"]) == pytest.approx(np.median(c["sky_sigma_adu"]), rel=0.05)


def test_structured_sky_inflates_the_error():
    """A sky scatter above the model (structured nebula) takes over in the error."""
    img = gaussian_frame([(80, 60, 20000.0)], shape=(120, 160), noise=100.0)     # model: 63 ADU
    quiet = gaussian_frame([(80, 60, 20000.0)], shape=(120, 160), noise=0.0)
    s = ApertureSettings(recenter_max_px=0)
    loud = measure_frame(img, np.array([80.0]), np.array([60.0]), FWHM, GAIN, s).columns
    calm = measure_frame(quiet, np.array([80.0]), np.array([60.0]), FWHM, GAIN, s).columns
    assert loud["sky_sigma_adu"][0] > loud["sky_noise_model_adu"][0] and loud["flux_err"][0] > calm["flux_err"][0]
    assert calm["sky_sigma_adu"][0] == pytest.approx(0, abs=1e-3)       # model only
    assert calm["flux_err"][0] == pytest.approx(math.sqrt(
        calm["flux"][0] * GAIN + calm["area_px"][0] * (1 + calm["area_px"][0] / calm["n_sky"][0])
        * (1000 * GAIN + 1.5 ** 2)) / GAIN, rel=1e-6)


def test_sky_ignores_a_neighbour_and_bad_pixels():
    img = gaussian_frame([(80, 60, 20000.0), (80 + 5 * FWHM, 60, 200000.0)])
    bpm = np.zeros(img.shape, np.uint8)
    img[60, 80 + int(4.5 * FWHM)] = 60000.0
    bpm[60, 80 + int(4.5 * FWHM)] = VERY_HOT
    c = measure_frame(img, np.array([80.0]), np.array([60.0]), FWHM, GAIN,
                      ApertureSettings(recenter_max_px=0, bad_pixel_bits=VERY_HOT), bpm=bpm).columns
    assert c["sky_adu"][0] == pytest.approx(1000.0, abs=1.0)
    assert c["flux"][0] / 20000 == pytest.approx(enclosed(1.5), abs=0.01)
    assert not c["bad_pixel"][0]                         # the bad pixel is in the annulus, not the aperture


# =========================================================================== flags


def test_saturated_on_the_raw_peak():
    img = gaussian_frame([(40, 40, 30000.0), (100, 70, 30000.0)])
    raw = img + 500
    raw[70, 100] = 65532
    s = ApertureSettings(recenter_max_px=0, saturation_adu=0.85 * 65532)
    c = measure_frame(img, np.array([40.0, 100.0]), np.array([40.0, 70.0]), FWHM, GAIN, s, raw=raw).columns
    assert list(c["saturated"]) == [False, True] and c["peak_raw_adu"][1] == 65532
    # Without the raw light, the calibrated peak stands in for it (said in the notes).
    no_raw = measure_frame(img, np.array([40.0]), np.array([40.0]), FWHM, GAIN, s)
    assert no_raw.notes and "image calibrée" in no_raw.notes[0] and not no_raw.columns["saturated"][0]
    assert measure_frame(img, np.array([40.0]), np.array([40.0]), FWHM, GAIN,
                         ApertureSettings(saturation_adu=None)).notes == ()


def test_bad_pixel_and_amp_glow_in_the_aperture():
    img = gaussian_frame([(40, 40, 30000.0), (100, 70, 30000.0)])
    bpm = np.zeros(img.shape, np.uint8)
    bpm[41, 41] = DEAD
    bpm[70, 101] = HOT                                   # warm only: not in masks.bad_pixel_flags
    amp = np.zeros(img.shape, np.uint8)
    amp[:, 98:] = 1
    s = ApertureSettings(recenter_max_px=0, bad_pixel_bits=bad_pixel_bits(["dead", "very_hot"]))
    c = measure_frame(img, np.array([40.0, 100.0]), np.array([40.0, 70.0]), FWHM, GAIN, s, bpm=bpm,
                      ampglow=amp).columns
    assert list(c["bad_pixel"]) == [True, False] and list(c["amp_glow"]) == [False, True]
    # The flux is measured all the same, pixels untouched.
    assert c["flux"][0] / 30000 == pytest.approx(enclosed(1.5), abs=0.01)


def test_edge_and_low_snr():
    img = gaussian_frame([(2.0, 60.0, 30000.0), (80.0, 60.0, 300.0), (80.0, 5.0, 30000.0)], noise=10.0)
    c = measure_frame(img, np.array([2.0, 80.0, 80.0]), np.array([60.0, 60.0, 5.0]), FWHM, GAIN,
                      ApertureSettings(recenter_max_px=0)).columns
    assert list(c["edge"]) == [True, False, True]
    assert np.isnan(c["flux"][0]) and np.isnan(c["flux_err"][0]) and np.isnan(c["mag"][0])
    assert c["low_snr"][0] and c["low_snr"][1] and 0 < c["snr"][1] < 5
    # 5 px from the border: the main aperture (5.3 px, pixel edge at −0.5) fits, the 2 × FWHM one does not.
    assert np.isfinite(c["flux"][2]) and np.isfinite(c["flux_k1"][2]) and np.isnan(c["flux_k2"][2])


def test_too_few_sky_pixels():
    img = gaussian_frame([(80, 60, 30000.0)])
    bpm = np.ones(img.shape, np.uint8) * DEAD
    c = measure_frame(img, np.array([80.0]), np.array([60.0]), FWHM, GAIN,
                      ApertureSettings(recenter_max_px=0, bad_pixel_bits=DEAD), bpm=bpm).columns
    assert c["n_sky"][0] == 0 and np.isnan(c["sky_adu"][0]) and np.isnan(c["flux"][0]) and c["edge"][0]


# =========================================================================== recentring


def test_bright_stars_are_recentred_faint_ones_stay_at_the_wcs_position():
    img = gaussian_frame([(40.4, 40.3, 50000.0), (100.4, 70.3, 400.0)], noise=5.0)
    x, y = np.array([40.0, 100.0]), np.array([40.0, 70.0])
    c = measure_frame(img, x, y, FWHM, GAIN, ApertureSettings()).columns
    assert list(c["recentered"]) == [True, False]
    assert c["dx"][0] == pytest.approx(0.4, abs=0.05) and c["dy"][0] == pytest.approx(0.3, abs=0.05)
    assert (c["x"][1], c["y"][1], c["dx"][1]) == (100.0, 70.0, 0.0)
    fixed = measure_frame(img, x, y, FWHM, GAIN, ApertureSettings(recenter_max_px=0)).columns
    assert not fixed["recentered"].any() and c["flux"][0] >= fixed["flux"][0]


def test_a_shift_beyond_the_limit_keeps_the_wcs_position():
    img = gaussian_frame([(42.0, 40.0, 50000.0)])
    c = measure_frame(img, np.array([40.0]), np.array([40.0]), FWHM, GAIN,
                      ApertureSettings(recenter_max_px=1.0)).columns
    assert not c["recentered"][0] and c["x"][0] == 40.0


def test_batches_give_the_same_result():
    stars = [(20 + 25 * i, 30 + 15 * (i % 4), 20000.0) for i in range(6)]
    img = gaussian_frame(stars, noise=5.0)
    x, y = np.array([s[0] for s in stars], float), np.array([s[1] for s in stars], float)
    one = measure_frame(img, x, y, FWHM, GAIN, ApertureSettings()).columns
    two = measure_frame(img, x, y, FWHM, GAIN, ApertureSettings(batch=4)).columns
    for k in one:
        np.testing.assert_array_equal(one[k], two[k])


# =========================================================================== failures


def test_failures_and_empty_jobs():
    img = gaussian_frame([])
    one = (np.array([10.0]), np.array([10.0]))
    assert measure_frame(img[None], *one, FWHM, GAIN, ApertureSettings()).error == "image à 3 dimension(s), 2 attendues"
    assert "FWHM" in measure_frame(img, *one, None, GAIN, ApertureSettings()).error
    assert "gain" in measure_frame(img, *one, FWHM, None, ApertureSettings()).error
    bad = measure_frame(img, *one, FWHM, GAIN, ApertureSettings(), bpm=np.zeros((3, 3)))
    assert not bad.ok and "masque de pixels défectueux" in bad.error
    empty = measure_frame(img, np.empty(0), np.empty(0), FWHM, GAIN, ApertureSettings())
    assert empty.ok and all(v.size == 0 for v in empty.columns.values())
    assert set(empty.columns) == set(measure_columns(ApertureSettings()))
    assert FramePhotometry.failed("x").error == "x" and not FramePhotometry.failed("x").ok


# =========================================================================== stars of a frame


def test_place_stars_keeps_the_stars_on_the_frame():
    wcs = make_solution(60.44, 36.11, scale_arcsec=3.4877, width=200, height=100)
    xs, ys = np.array([10.0, 100.0, 199.0, 250.0]), np.array([5.0, 50.0, 99.0, 50.0])
    ra, dec = wcs.pixel_to_world(xs, ys)
    idx, x, y = place_stars(wcs, ra, dec, 200, 100)
    assert list(idx) == [0, 1, 2] and np.allclose(x, xs[:3]) and np.allclose(y, ys[:3])
    none = place_stars(wcs, np.array([10.0]), np.array([-30.0]), 200, 100)
    assert none[0].size == 0 and none[1].size == 0


def test_contamination_with_the_fwhm_of_the_frame():
    p = make_settings().photometry
    nb = Neighbours.of([{"source_id": "1", "sep_arcsec": "15.0"}, {"source_id": "1", "sep_arcsec": "40.0"},
                        {"source_id": "2", "sep_arcsec": "40.0"}, {"source_id": "3", "sep_arcsec": "100.0"}])
    # FWHM 8.7″: aperture 13″ (2 radii 26″), annulus 35–61″.
    assert contamination_in_frame(nb, 8.7, p) == {"1": "aperture", "2": "annulus"}
    # FWHM 3.5″: 2 radii 10.5″, annulus 14–24.5″: 15″ falls in the annulus, 40″ nowhere.
    assert contamination_in_frame(nb, 3.5, p) == {"1": "annulus"}
    assert contamination_in_frame(Neighbours.of([]), 3.5, p) == {}


def test_flag_counts():
    cols = {"saturated": [True, False], "edge": [False, False], "low_snr": [True, True], "flagged": [True, True]}
    assert flag_counts(cols) == {"saturated": 1, "edge": 0, "low_snr": 2, "flagged": 2}
