"""Trail search on calibrated FITS files: neighbours read and shifted by the WCS, sequential and in processes."""

import dataclasses
import math

import numpy as np
import pytest
from astropy.io import fits

from builders import make_solution
from varstar.adapters.trail_detector import InternalTrailDetector, detect_job
from varstar.domain.trails import Trail, TrailJob, TrailSettings, distance_to_segment

SHAPE = (200, 300)
OFFSETS = [(0, 0), (4, -3), (-5, 2), (2, 5)]       # dithering (px) of each frame
ENDS = (0.0, 30.0, 299.0, 170.0)


def frames(d, seed=0):
    """Four dithered frames of the same stars; the first one crossed by a trail."""
    rng = np.random.default_rng(seed)
    pad = 10
    yy, xx = np.indices((SHAPE[0] + 2 * pad, SHAPE[1] + 2 * pad), dtype=float)
    sky = np.full(yy.shape, 1000.0)
    for x, y, f in zip(rng.uniform(0, xx.shape[1], 120), rng.uniform(0, yy.shape[0], 120), rng.lognormal(8, 1, 120)):
        sky += f / (2 * math.pi * 1.69) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * 1.69))
    base = make_solution(width=SHAPE[1], height=SHAPE[0])
    out = []
    y, x = np.indices(SHAPE, dtype=float)
    for k, (ox, oy) in enumerate(OFFSETS):
        img = sky[pad + oy:pad + oy + SHAPE[0], pad + ox:pad + ox + SHAPE[1]] + rng.normal(0, 15, SHAPE)
        if k == 0:
            dist = distance_to_segment(x.ravel(), y.ravel(), Trail(*ENDS, 0)).reshape(SHAPE)
            img = img + 300.0 * np.exp(-0.5 * dist ** 2)
        p = d / f"cal_{k}.fits"
        fits.writeto(p, img.astype(np.float32))
        out.append((str(p), dataclasses.replace(base, crpix=(base.crpix[0] - ox, base.crpix[1] - oy))))
    return out


@pytest.fixture(scope="module")
def jobs(tmp_path_factory):
    d = tmp_path_factory.mktemp("trails")
    fr = frames(d)
    return d, [TrailJob(p, w, tuple(o for o in fr if o[0] != p)) for p, w in fr]


@pytest.mark.parametrize("processes", [1, 3])
def test_every_frame_is_searched(jobs, processes):
    _, js = jobs
    out = InternalTrailDetector(processes).detect(js, TrailSettings(min_length_px=60))
    assert list(out) == [j.calibrated for j in js]
    (t,) = out[js[0].calibrated].trails
    mid = distance_to_segment(np.array([(t.x0 + t.x1) / 2]), np.array([(t.y0 + t.y1) / 2]), Trail(*ENDS, 0))
    assert mid[0] < 2 and t.length_px > 200
    for j in js[1:]:
        r = out[j.calibrated]
        assert r.checked and r.n_neighbours == 3 and r.trails == ()
    assert InternalTrailDetector(processes).name().startswith("interne v")


def test_unreadable_frame_and_neighbours(jobs, tmp_path):
    d, js = jobs
    bad = tmp_path / "bad.fits"
    bad.write_text("pas un FITS")
    s = TrailSettings(min_length_px=60)
    assert detect_job(TrailJob(str(tmp_path / "absent.fits"), js[0].wcs), s).error == "image calibrée introuvable"
    assert detect_job(TrailJob(str(bad), js[0].wcs), s).error.startswith("image calibrée illisible")
    job = TrailJob(js[1].calibrated, js[1].wcs, (*js[1].neighbours[:1], (str(tmp_path / "absent.fits"), js[0].wcs)))
    r = detect_job(job, s)
    assert r.n_neighbours == 1 and r.notes[0].startswith("voisine absent.fits illisible")
