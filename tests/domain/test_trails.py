"""Satellite and aircraft trails (issue #29): search against the neighbours, measures touched."""

import dataclasses
import math

import numpy as np
import pytest

from builders import make_settings, make_solution
from varstar.domain.trails import (Trail, TrailSearch, TrailSettings, _best_run, _inside_range, detect_trails,
                                   distance_to_segment, integer_shift, pick_neighbours, reference,
                                   required_contrast, search_frame, shift_image, trail_zones)

H, W = 256, 384
MARGIN = 24
OFFSETS = [(0, 0), (3, -2), (-4, 5), (6, 1), (-2, -6)]      # (ox, oy) of each frame on the sky canvas


class Scene:
    """A sky canvas (sky, nebula filament, stars) seen by several frames shifted by whole pixels (dithering)."""

    def __init__(self, seed=1, n_stars=250, noise=20.0, nebula=300.0):
        rng = np.random.default_rng(seed)
        self.rng, self.noise = rng, noise
        ch, cw = H + 2 * MARGIN, W + 2 * MARGIN
        y, x = np.indices((ch, cw), dtype=float)
        # A curved filament, a few tens of pixels wide: the structured background of NGC 1499.
        d = y - (0.4 * ch + 0.15 * x + 25 * np.sin(x / 60))
        canvas = 1000.0 + nebula * np.exp(-0.5 * (d / 18) ** 2)
        self.stars = np.column_stack([rng.uniform(5, cw - 5, n_stars), rng.uniform(5, ch - 5, n_stars),
                                      rng.lognormal(8.5, 1.0, n_stars)])
        self.canvas = canvas

    def frame(self, k, *, psf=1.3, trail=None, gradient=0.0):
        ox, oy = OFFSETS[k]
        y, x = np.indices((H, W), dtype=float)
        img = self.canvas[MARGIN + oy:MARGIN + oy + H, MARGIN + ox:MARGIN + ox + W].copy()
        for sx, sy, f in self.stars:
            cx, cy = sx - MARGIN - ox, sy - MARGIN - oy
            if -10 < cx < W + 10 and -10 < cy < H + 10:
                img += f / (2 * math.pi * psf ** 2) * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * psf ** 2))
        img += gradient * x / W
        if trail is not None:
            (x0, y0, x1, y1), amp, sigma = trail
            img += amp * np.exp(-0.5 * (distance_to_segment(x.ravel(), y.ravel(), Trail(x0, y0, x1, y1, 0))
                                        .reshape(H, W) / sigma) ** 2)
        return (img + self.rng.normal(0, self.noise, img.shape)).astype(np.float32)

    def shifted(self, frame_k, others):
        """Neighbours on the pixel grid of frame ``frame_k``."""
        fx, fy = OFFSETS[frame_k]
        return [shift_image(self.frame(k), fx - OFFSETS[k][0], fy - OFFSETS[k][1]) for k in others]

    @staticmethod
    def wcs(k):
        base = make_solution(width=W, height=H)
        ox, oy = OFFSETS[k]
        return dataclasses.replace(base, crpix=(base.crpix[0] - ox, base.crpix[1] - oy))


def assert_on(trail, ends, tol=12.0):
    """``trail`` lies along the segment ``ends``: its middle within 3 px of the line, its ends within a bin
    (10 px) of the segment and within ``tol`` of the true ends (or of the 16-px margins of the search)."""
    x0, y0, x1, y1 = ends
    truth = Trail(x0, y0, x1, y1, 0)
    mid = distance_to_segment(np.array([(trail.x0 + trail.x1) / 2]), np.array([(trail.y0 + trail.y1) / 2]), truth)
    assert mid[0] < 3, (trail, ends)
    d = distance_to_segment(np.array([trail.x0, trail.x1]), np.array([trail.y0, trail.y1]), truth)
    assert (d < 12).all(), (trail, ends)
    got = sorted([(trail.x0, trail.y0), (trail.x1, trail.y1)])
    want = sorted([(x0, y0), (x1, y1)])
    for (gx, gy), (wx, wy) in zip(got, want):
        assert math.hypot(gx - wx, gy - wy) < tol + 16 * math.sqrt(2), (trail, ends)


@pytest.fixture(scope="module")
def scene():
    return Scene()


def test_bright_trail_across_the_frame(scene):
    ends = (0, 40, W - 1, 220)
    img = scene.frame(0, trail=(ends, 400.0, 1.0))
    res = detect_trails(img, scene.shifted(0, [1, 2, 3, 4]), TrailSettings())
    assert res.checked and res.n_neighbours == 4 and res.error is None and not res.notes
    (t,) = res.trails
    assert_on(t, ends)
    assert t.contrast > 10 and 1.5 <= t.half_width_px <= 4.5
    assert t.length_px > 300 and t.angle_deg == pytest.approx(math.degrees(math.atan2(180, W - 1)), abs=1)


def test_faint_trail_that_ends_in_the_field(scene):
    """A satellite entering the Earth's shadow: faint (≈ 1.5 σ per pixel), stops mid-frame."""
    ends = (30, 200, 260, 70)
    img = scene.frame(1, trail=(ends, 30.0, 1.0))
    res = detect_trails(img, scene.shifted(1, [0, 2, 3]), TrailSettings())
    (t,) = res.trails
    assert_on(t, ends, tol=25)
    assert t.contrast >= required_contrast(t.length_px, TrailSettings())


def test_two_trails_and_a_vertical_one(scene):
    a, b = (20, 30, 360, 60), (200, 0, 200, H - 1)
    img = scene.frame(2, trail=(a, 300.0, 1.0)) + scene.frame(2, trail=(b, 300.0, 1.0)) - scene.frame(2)
    res = detect_trails(img, scene.shifted(2, [0, 1, 3, 4]), TrailSettings())
    assert len(res.trails) == 2
    by_angle = sorted(res.trails, key=lambda t: abs(t.angle_deg - 90))
    assert_on(by_angle[0], b)
    assert_on(by_angle[1], a)


def test_no_trail_on_stars_nebula_seeing_and_gradient(scene):
    """Stars a little sharper than in the neighbours, the nebula and a sky gradient that changes during the
    night: residuals, but no line."""
    img = scene.frame(0, psf=1.15, gradient=150.0)
    res = detect_trails(img, scene.shifted(0, [1, 2, 3, 4]), TrailSettings())
    assert res.checked and res.trails == ()


def test_a_trail_in_a_neighbour_is_not_one_of_the_frame(scene):
    other = scene.frame(1, trail=((0, 100, W - 1, 150), 500.0, 1.0))
    res = detect_trails(scene.frame(0), [shift_image(other, -3, 2)], TrailSettings())
    assert res.n_neighbours == 1 and res.trails == ()


def test_without_neighbour_or_with_a_wrong_one(scene):
    img = scene.frame(0)
    alone = detect_trails(img, [], TrailSettings())
    assert not alone.checked and alone.notes == ("aucune voisine : traînées non cherchées",)
    bad = detect_trails(img, [np.zeros((10, 10), np.float32)], TrailSettings())
    assert bad.error.startswith("voisine de taille") and not bad.checked
    assert detect_trails(np.zeros((2, 3, 4)), [], TrailSettings()).error == "image à 3 dimension(s), 2 attendues"
    far = detect_trails(img, [shift_image(img, W, 0)], TrailSettings())
    assert far.error == "aucun recouvrement avec les voisines"
    flat = np.full((H, W), 1000.0, np.float32)
    assert detect_trails(flat, [flat], TrailSettings()).error == "résidu sans bruit mesurable"


def test_residual_too_noisy(scene):
    """A neighbour unlike the frame (another field: its stars everywhere in the residual): no search, said so."""
    other = Scene(seed=7, n_stars=600).frame(0)
    s = TrailSettings(max_candidate_frac=0.001, min_candidate_cap=10)
    res = detect_trails(scene.frame(0), [other], s)
    assert res.trails == () and res.error.startswith("résidu trop bruité") and not res.checked


def test_search_frame_shifts_the_neighbours_by_the_wcs(scene):
    ends = (0, 60, W - 1, 200)
    img = scene.frame(0, trail=(ends, 300.0, 1.0))
    nbs = [(f"n{k}", scene.frame(k), Scene.wcs(k)) for k in (1, 2, 3)]
    res = search_frame(img, Scene.wcs(0), nbs, TrailSettings())
    assert res.n_neighbours == 3 and not res.notes
    assert_on(res.trails[0], ends)
    # A rotated neighbour (another night) cannot be brought back by a whole-pixel shift: left out.
    rot = make_solution(width=W, height=H, orientation_deg=2.0)
    res = search_frame(img, Scene.wcs(0), [("n1", scene.frame(1), Scene.wcs(1)), ("tourné", scene.frame(2), rot),
                                           ("petite", np.zeros((5, 5)), Scene.wcs(2))], TrailSettings())
    assert res.n_neighbours == 1 and len(res.notes) == 2
    assert "voisine tourné laissée de côté" in res.notes[0] and "petite" in res.notes[1]
    assert search_frame(np.zeros((2, 2, 2)), Scene.wcs(0), [], TrailSettings()).error


def test_integer_shift_and_shift_image():
    dx, dy, mis = integer_shift(Scene.wcs(0), Scene.wcs(1), W, H)
    assert (dx, dy) == (-3, 2) and mis < 0.01
    a = np.arange(12, dtype=np.float32).reshape(3, 4)
    out = shift_image(a, 1, -1)
    assert out[1, 0] == a[0, 1] and np.isnan(out[0]).all() and np.isnan(out[:, 3]).all()
    assert np.isnan(shift_image(a, 10, 0)).all()


def test_reference_levels_and_median():
    img = np.full((8, 8), 100.0, np.float32)
    nbs = [np.full((8, 8), v, np.float32) for v in (90.0, 130.0, 50.0)]
    nbs[0][2, 2] = 1000.0               # a star or a trail in one neighbour: out of the median
    ref = reference(img, nbs)
    assert np.allclose(ref, 100.0)
    assert np.allclose(reference(img, [np.full((8, 8), 70.0, np.float32)]), 100.0)


def test_pick_neighbours():
    frames = [("a", 0.0, "s1"), ("b", 300.0, "s1"), ("c", 600.0, "s2"), ("d", 900.0, "s1"), ("e", 1200.0, "s1")]
    assert pick_neighbours(frames, "b", 2) == ["a", "d"]
    assert pick_neighbours(frames, "e", 4) == ["d", "b", "a"]
    assert pick_neighbours(frames, "c", 4) == []          # alone in its segment (after a meridian flip)
    assert pick_neighbours(frames, "a", 0) == []


def test_trail_zones_and_distance():
    t = Trail(0.0, 0.0, 100.0, 0.0, half_width_px=2.0)
    x = np.array([50.0, 50.0, 50.0, 50.0, -10.0, 130.0])
    y = np.array([3.0, 8.0, 20.0, 40.0, 0.0, 0.0])
    assert np.allclose(distance_to_segment(x, y, t), [3, 8, 20, 40, 10, 30])
    zones = trail_zones(x, y, [t], r_aperture=2.5, r_annulus=14.0, margin=1.5)
    assert list(zones) == ["aperture", "annulus", None, None, "annulus", None]
    assert list(trail_zones(x, y, [], 2.5, 14.0, 1.5)) == [None] * 6
    assert trail_zones(np.empty(0), np.empty(0), [t], 2.5, 14.0, 1.5).size == 0
    dot = Trail(5.0, 5.0, 5.0, 5.0, 1.0)
    assert distance_to_segment(np.array([8.0]), np.array([9.0]), dot)[0] == pytest.approx(5.0)


def test_serialisation_and_settings():
    t = Trail(1.0, 2.0, 4.0, 6.0, 2.5, 3.0)
    d = t.to_dict()
    assert d["length_px"] == 5.0 and d["angle_deg"] == pytest.approx(53.13, abs=0.01)
    assert Trail.from_dict(d) == t
    assert Trail(0, 0, -1, 0, 1).angle_deg == 0.0
    s = TrailSearch((t,), 3, 12.5, None, ("note",))
    assert TrailSearch.from_dict(s.to_dict()) == s and s.checked
    assert TrailSearch.from_dict({}) == TrailSearch()
    assert not TrailSearch.failed("x").checked
    q = make_settings(quality={"trail_sigma": 4.0, "trail_min_length_px": 150, "trail_neighbours": 2}).quality
    ts = TrailSettings.of(q)
    assert (ts.sigma, ts.min_length_px, ts.neighbours) == (4.0, 150.0, 2) and ts.to_dict()["edge_px"] == 16
    assert q.trails and q.trail_margin_fwhm == 1.0


def test_required_contrast_grows_for_short_trails():
    s = TrailSettings()
    assert required_contrast(1000, s) == s.min_contrast == required_contrast(300, s)
    assert required_contrast(100, s) == pytest.approx(s.min_contrast * math.sqrt(3))


def test_runs_and_ranges():
    assert _best_run(np.array([0, 3, 3, 0, 0, 0, 3, 0]), 1.0) == (1, 2)
    assert _best_run(np.zeros(5), 1.0) == (0, -1)
    lo, hi = _inside_range(np.array([10.0, 5.0]), np.array([1.0, 0.0]), 100, 50)
    assert (lo, hi) == (-10.0, 89.0)
    assert _inside_range(np.array([10.0, 80.0]), np.array([1.0, 0.0]), 100, 50) == (0.0, -1.0)
