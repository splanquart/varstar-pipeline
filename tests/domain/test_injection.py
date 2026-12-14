"""Injection test, pure part (issue #26): artificial stars, positions, flux, pixels, detection rates."""

import math

import numpy as np
import pytest

from builders import make_settings, make_solution
from varstar.domain.injection import (COVERAGE, FakeStar, FrameArea, add_stars, completeness, draw_stars,
                                      frame_zero_points, gaussian_fraction, injected_flux, is_injected,
                                      place_stars_on_sky, star_rows)
from varstar.domain.photometry import place_stars


def settings(**kw):
    return make_settings(injection=kw).injection


def test_draw_stars_fills_every_cell():
    s = settings(g_bins=[9, 10, 12], amplitudes=[0, 0.1], stars_per_cell=3, period_min_days=0.2,
                 period_max_days=5)
    stars = draw_stars(s, np.random.default_rng(1))
    assert len(stars) == 2 * 2 * 3 and len({x.source_id for x in stars}) == 12
    assert all(x.source_id.startswith("inj-") for x in stars) and is_injected([stars[0].source_id, "2192"]).tolist() \
        == [True, False]
    assert sum(9 <= x.g < 10 and x.amplitude == 0.1 for x in stars) == 3
    assert sum(10 <= x.g < 12 and x.amplitude == 0 for x in stars) == 3
    assert all(0.2 <= x.period_days <= 5 and 0 <= x.phase < 1 for x in stars)
    key = lambda x: (x.source_id, x.g, x.amplitude, x.period_days, x.phase)  # noqa: E731 (no position: NaN)
    assert [key(x) for x in draw_stars(s, np.random.default_rng(1))] == [key(x) for x in stars]   # reproducible
    placed = FakeStar(*key(stars[0]), 60.0, 36.0)
    assert FakeStar.from_dict(placed.to_dict()) == placed


def test_light_curve_peak_to_peak():
    star = FakeStar("inj-0001", 12.0, 0.2, 0.5, 0.25)
    t = np.linspace(2459460.0, 2459461.0, 20001)
    d = star.delta_mag(t)
    assert d.max() - d.min() == pytest.approx(0.2, abs=1e-6)
    assert star.delta_mag(0.0) == pytest.approx(0.1)                            # phase 1/4: maximum
    assert np.all(FakeStar("inj-0002", 12.0, 0.0, 1.0, 0.0).delta_mag(t) == 0)


def field(n=300, seed=3, half_deg=1.0):
    rng = np.random.default_rng(seed)
    ra = 60.44 + rng.uniform(-half_deg, half_deg, n) / math.cos(math.radians(36.11))
    dec = 36.11 + rng.uniform(-half_deg * 0.7, half_deg * 0.7, n)
    return ra, dec


def sep_arcsec(ra1, dec1, ra2, dec2):
    a = np.radians
    c = (np.sin(a(dec1)) * np.sin(a(dec2)) + np.cos(a(dec1)) * np.cos(a(dec2)) * np.cos(a(ra1 - ra2)))
    return np.degrees(np.arccos(np.clip(c, -1, 1))) * 3600


def test_positions_avoid_the_catalogue_and_fall_on_the_frames():
    ra, dec = field()
    frames = [FrameArea(make_solution(60.44 + d, 36.11), 4144, 2822, 20.0) for d in (0.0, 0.01, -0.01)]
    stars = draw_stars(settings(g_bins=[9, 14], amplitudes=[0, 0.1], stars_per_cell=20), np.random.default_rng(2))
    placed, notes = place_stars_on_sky(stars, frames, ra, dec, 120.0, np.random.default_rng(4))
    assert notes == [] and len(placed) == 40
    assert [p.source_id for p in placed] == [s.source_id for s in stars] and placed[0].g == stars[0].g
    pra, pdec = np.array([p.ra for p in placed]), np.array([p.dec for p in placed])
    for r, d in zip(pra, pdec):
        assert sep_arcsec(r, d, ra, dec).min() >= 120.0 - 1e-6
        others = sep_arcsec(r, d, pra, pdec)
        assert np.sort(others)[1] >= 120.0 - 1e-6
    on = sum(f.contains(pra, pdec).astype(int) for f in frames)
    assert (on >= COVERAGE * len(frames)).all()
    idx, x, y = place_stars(frames[0].wcs, pra, pdec, 4144, 2822)
    assert idx.size == 40 and (x >= 20).all() and (y <= 2822 - 21).all()


def test_positions_when_the_field_is_full_or_empty():
    ra, dec = field(n=3000, half_deg=0.3)
    frames = [FrameArea(make_solution(), 4144, 2822, 20.0)]
    stars = draw_stars(settings(g_bins=[9, 14], amplitudes=[0.1], stars_per_cell=50), np.random.default_rng(2))
    placed, notes = place_stars_on_sky(stars, frames, ra, dec, 300.0, np.random.default_rng(4), tries=3)
    assert len(placed) < 50 and "sans place libre" in notes[0] and "300″" in notes[0]
    assert place_stars_on_sky(stars, frames, np.array([]), np.array([]), 60.0, np.random.default_rng(1))[0] == []
    assert place_stars_on_sky([], frames, ra, dec, 60.0, np.random.default_rng(1)) == ([], [])


def test_zero_points_follow_the_stars_of_the_same_colour():
    cal = np.array(["a"] * 8 + ["b"] * 6, dtype=object)
    g = np.full(14, 10.0)
    bp_rp = np.array([1.0, 1.1, 0.9, 1.2, 0.8, 3.0, 3.0, 1.0] + [3.0] * 4 + [1.0, 1.0])
    mag = g + np.where(bp_rp > 2, 0.5, 0.1) + np.array([0, 0, 0, 0, 0, 0, 0, 9] + [0] * 6)
    clean = np.array([True] * 7 + [False] + [True] * 6)                   # the outlier is flagged
    zps, notes = frame_zero_points(cal, mag, g, bp_rp, clean, 1.0)
    assert zps["a"] == pytest.approx(0.1)                                  # 5 stars of colour 1 ± 0.3
    assert zps["b"] == pytest.approx(0.5) and notes == [
        "b : moins de 5 étoiles de couleur 1 ± 0.3, flux calé sur toutes les étoiles"]
    zps, notes = frame_zero_points(cal, mag, g, bp_rp, np.zeros(14, bool), 1.0)     # every star flagged
    assert zps["b"] == pytest.approx(0.5) and notes[-1] == "b : aucune étoile non marquée, flux calé sur toutes les mesures"


def test_injected_flux_matches_a_real_star_in_the_main_aperture():
    assert gaussian_fraction(1.5) == pytest.approx(1 - 2 ** (-9.0))
    f = injected_flux(np.array([10.0, 12.5]), -25.0, np.array([0.0, 0.1]), 1.5)
    assert f[0] * gaussian_fraction(1.5) == pytest.approx(10 ** (-0.4 * -15.0))
    assert -2.5 * math.log10(f[1] / f[0]) == pytest.approx(2.6)


def test_add_stars_total_flux_centre_noise_and_edges():
    sky = np.full((60, 80), 100.0, dtype=np.float32)
    rng = np.random.default_rng(0)
    out = add_stars(sky, np.array([30.3, 2.0, np.nan]), np.array([25.7, 58.5, 3.0]), np.array([5e5, 1e4, 1e4]),
                    2.5, 1e4, rng)
    assert out is not sky and (sky == 100).all() and out.dtype == np.float32
    d = (out - sky).astype(float)
    star = d[:, 10:]
    assert star.sum() == pytest.approx(5e5, rel=2e-3)
    yy, xx = np.mgrid[:60, 10:80]
    assert (star * xx).sum() / star.sum() == pytest.approx(30.3, abs=0.01)
    assert (star * yy).sum() / star.sum() == pytest.approx(25.7, abs=0.01)
    assert 0 < d[:, :10].sum() < 1e4                                       # cut by the edge, no error
    # Photon noise: with 0.25 e-/ADU, the scatter of the added flux follows √(F/g).
    trials = [add_stars(np.zeros((21, 21)), np.array([10.0]), np.array([10.0]), np.array([4000.0]), 2.0, 0.25,
                        np.random.default_rng(i)).sum() for i in range(300)]
    assert np.std(trials) == pytest.approx(math.sqrt(4000 / 0.25), rel=0.15)


def test_completeness_rates_limits_and_false_alarms():
    stars = [FakeStar(f"inj-{i:04d}", 9.5 if i < 30 else 12.5, amp, 1.0, 0.0)
             for i, amp in enumerate([0.0] * 10 + [0.02] * 10 + [0.1] * 10 + [0.0] * 10 + [0.02] * 10 + [0.1] * 10)]
    found = {**{f"inj-{i:04d}": "candidate" for i in range(10, 16)},          # bright 0.02: 6/10
             **{f"inj-{i:04d}": "candidate" for i in range(20, 30)},          # bright 0.1: 10/10
             "inj-0000": "candidate",                                         # one false alarm
             **{f"inj-{i:04d}": "candidate" for i in range(50, 59)},          # faint 0.1: 9/10
             "inj-0045": "to_confirm"}
    ids = [s.source_id for s in stars if s.source_id != "inj-0059"] + ["4711"]   # inj-0059: too few points
    status = [found.get(i, "") for i in ids[:-1]] + ["candidate"]
    # Two filters; the status of a star is the same in every filter, one filter row may be missing.
    ids2 = ids + [i for i in ids if i != "inj-0010"]
    band = ["H"] * len(ids) + ["S"] * (len(ids) - 1)
    status2 = status + [st for i, st in zip(ids, status) if i != "inj-0010"]
    out = completeness(stars, np.array(ids2, dtype=object), np.array(band, dtype=object),
                       np.array(status2, dtype=object), [9, 10, 12, 13], [0.0, 0.02, 0.1])
    assert out["n_stars"] == 60 and out["levels"] == [0.5, 0.9]
    assert out["measured_per_filter"] == {"H": 59, "S": 58}
    cell = {(c["g_lo"], c["amplitude"]): c for c in out["cells"]}
    assert cell[(9, 0.02)]["rate"] == 0.6 and cell[(9, 0.1)]["n_detected"] == 10
    assert cell[(12, 0.1)]["n_injected"] == 10 and cell[(12, 0.1)]["n_measured"] == 9 and cell[(12, 0.1)]["rate"] == 1.0
    assert cell[(12, 0.02)]["n_other_status"] == 1 and cell[(12, 0.02)]["rate"] == 0.0
    assert cell[(10, 0.1)]["rate"] is None                                    # empty bin
    limits = {L["g_lo"]: L for L in out["limits"]}
    assert limits[9]["amplitude_50"] == 0.02 and limits[9]["amplitude_90"] == 0.1
    assert limits[12]["amplitude_50"] == 0.1 and limits[10]["amplitude_50"] is None
    assert out["false_alarms"] == {"n_measured": 20, "n_detected": 1, "rate": 0.05}


def test_star_rows():
    stars = [FakeStar("inj-0001", 11.0, 0.1, 2.0, 0.5, 60.1, 36.2)]
    rows = star_rows(stars, np.array(["inj-0001", "inj-0001", "77"], dtype=object),
                     np.array(["S", "H", "H"], dtype=object), np.array(["candidate", "", "x"], dtype=object),
                     np.array([6.12345, np.nan, 1.0]), np.array([2.0, 1.0, 1.0]), np.array([40, 38, 9]))
    assert [(r["filter"], r["status"], r["excess"], r["n_points"]) for r in rows] == [
        ("H", "", None, 38), ("S", "candidate", 6.123, 40)]
    assert rows[0]["ra"] == 60.1 and rows[0]["amplitude"] == 0.1


def test_aperture_of_a_star_and_gaussian_fraction_of_several():
    from varstar.domain.injection import aperture_of
    assert aperture_of([[9, 10, 1.0], [12, 13, 2.0]], np.array([8.0, 9.0, 9.99, 10.0, 12.5, 14.0]), 1.5).tolist() == [
        1.5, 1.0, 1.0, 1.5, 2.0, 1.5]
    assert aperture_of([], np.array([9.0]), 1.5).tolist() == [1.5]
    many = gaussian_fraction(np.array([1.0, 1.5]))
    assert many.tolist() == pytest.approx([gaussian_fraction(1.0), gaussian_fraction(1.5)])
