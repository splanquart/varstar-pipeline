"""InternalPhotometer: files read (calibrated, raw, masks), failures, parallel run."""

import math

import numpy as np
from astropy.io import fits

from varstar.adapters.photometer import InternalPhotometer, measure_job
from varstar.domain.masks import DEAD
from varstar.domain.photometry import ApertureSettings, FrameJob

FWHM = 2.3548 * 1.5


def frame(tmp_path, name="cal.fits", shape=(80, 100)):
    yy, xx = np.indices(shape, dtype=float)
    img = 1000 + 30000 / (2 * math.pi * 1.5 ** 2) * np.exp(-((xx - 50) ** 2 + (yy - 40) ** 2) / 4.5)
    p = tmp_path / name
    fits.writeto(p, img.astype(np.float32))
    return p, img


def job(path, **kw):
    return FrameJob(str(path), np.array([50.0]), np.array([40.0]), FWHM, 0.25, **kw)


def test_raw_and_masks_are_read(tmp_path):
    p, img = frame(tmp_path)
    raw = tmp_path / "raw.fits"
    r = (img + 500).astype(np.uint16)
    r[40, 50] = 65532
    fits.writeto(raw, r)
    bpm = tmp_path / "bpm.fits"
    m = np.zeros(img.shape, np.uint8)
    m[41, 50] = DEAD
    fits.writeto(bpm, m)
    amp = tmp_path / "amp.fits"
    fits.writeto(amp, np.zeros(img.shape, np.uint8))
    s = ApertureSettings(saturation_adu=0.85 * 65532, bad_pixel_bits=DEAD)
    out = measure_job(job(p, raw=str(raw), bpm=str(bpm), ampglow=str(amp)), s)
    assert out.ok and out.notes == ()
    assert out.columns["saturated"][0] and out.columns["bad_pixel"][0] and not out.columns["amp_glow"][0]
    assert out.columns["peak_raw_adu"][0] == 65532


def test_unreadable_files(tmp_path):
    p, _ = frame(tmp_path)
    s = ApertureSettings(saturation_adu=60000)
    assert measure_job(job(tmp_path / "nope.fits"), s).error == "image calibrée introuvable"
    (tmp_path / "junk.fits").write_text("not a fits file")
    assert "illisible" in measure_job(job(tmp_path / "junk.fits"), s).error
    missing_raw = measure_job(job(p, raw=str(tmp_path / "noraw.fits")), s)
    assert missing_raw.ok and "image brute illisible" in missing_raw.notes[0]
    bad_mask = measure_job(job(p, bpm=str(tmp_path / "nobpm.fits")), s)
    assert not bad_mask.ok and "masque illisible" in bad_mask.error


def test_parallel_run_gives_the_same_result(tmp_path):
    paths = [frame(tmp_path, f"cal{i}.fits")[0] for i in range(3)]
    jobs = [job(p) for p in paths]
    s = ApertureSettings()
    seq = InternalPhotometer(1).measure(jobs, s)
    par = InternalPhotometer(2).measure(jobs, s)
    assert list(par) == [str(p) for p in paths] and InternalPhotometer(2).name().startswith("interne v")
    for k in seq:
        np.testing.assert_array_equal(seq[k].columns["flux"], par[k].columns["flux"])
