"""Quality measures on calibrated FITS files (synthetic stars), sequential and in worker processes."""

import math

import numpy as np
import pytest
from astropy.io import fits

from varstar.adapters.image_quality import InternalImageMeasurer, measure_file
from varstar.domain.quality import GAUSS_FWHM, MeasureSettings

SIGMA = 1.6


def star_frame(shape=(160, 240), sigma=SIGMA, seed=0):
    rng = np.random.default_rng(seed)
    img = rng.normal(800.0, 6.0, shape)
    yy, xx = np.indices(shape, dtype=float)
    for y in range(20, shape[0] - 19, 30):
        for x in range(20, shape[1] - 19, 30):
            img += 30000 / (2 * math.pi * sigma ** 2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))
    return img.astype(np.float32)


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    d = tmp_path_factory.mktemp("quality")
    paths = []
    for i, sigma in enumerate([SIGMA, SIGMA, SIGMA, 2.6]):
        p = d / f"cal_{i}.fits"
        fits.writeto(p, star_frame(sigma=sigma, seed=i))
        paths.append(str(p))
    return d, paths


@pytest.mark.parametrize("processes", [1, 3])
def test_measures_every_file(frames, processes):
    d, paths = frames
    missing = str(d / "absent.fits")
    out = InternalImageMeasurer(processes).measure(paths + [missing], MeasureSettings(saturation_adu=60000.0))
    assert list(out) == paths + [missing]
    for p in paths[:3]:
        assert out[p].ok and out[p].n_stars == 35 and abs(out[p].fwhm_px - GAUSS_FWHM * SIGMA) < 0.05
    assert abs(out[paths[3]].fwhm_px - GAUSS_FWHM * 2.6) < 0.1
    assert out[missing].error == "image calibrée introuvable"
    assert InternalImageMeasurer(processes).name().startswith("interne v")


def test_unreadable_files(tmp_path):
    bad = tmp_path / "bad.fits"
    bad.write_bytes(b"not a FITS file")
    assert measure_file(str(bad), MeasureSettings()).error.startswith("image illisible")
    cube = tmp_path / "cube.fits"
    fits.writeto(cube, np.zeros((2, 8, 8), np.float32))
    assert measure_file(str(cube), MeasureSettings()).error == "image à 3 dimension(s), 2 attendues"
