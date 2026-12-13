"""FrameInjector adapter (issue #26): FITS copies with artificial stars, header kept, in parallel."""

import numpy as np
import pytest
from astropy.io import fits

from varstar.adapters.injector import InternalFrameInjector, inject_job
from varstar.domain.injection import INJECTION_VERSION, InjectionJob


def write(path, value=100.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    hdr = fits.Header()
    hdr["FILTER"] = "H"
    fits.writeto(path, np.full((60, 70), value, dtype=np.float32), hdr)
    return path


def job(src, dst, flux=2e5, seed=3):
    return InjectionJob(str(src), str(dst), np.array([30.0]), np.array([20.0]), np.array([flux]), 2.5, 1e4, seed)


def test_copy_with_the_star_and_the_header(tmp_path):
    src = write(tmp_path / "cal" / "a.fits")
    dst = tmp_path / "injection" / "frames" / "g" / "a.fits"
    assert inject_job(job(src, dst)) is None
    with fits.open(dst) as h:
        data, hdr = h[0].data, h[0].header
    assert data.dtype.kind == "f" and data.dtype.itemsize == 4 and hdr["FILTER"] == "H" and hdr["VSINJECT"] == 1
    assert "varstar inject" in str(hdr["HISTORY"])
    assert (data - 100.0).sum() == pytest.approx(2e5, rel=5e-3)
    assert np.unravel_index(np.argmax(data), data.shape) == (20, 30)
    assert not list(dst.parent.glob("*.part"))
    # Same seed, same copy (the cache of the use case relies on it).
    dst2 = tmp_path / "again.fits"
    inject_job(job(src, dst2))
    assert np.array_equal(fits.getdata(dst2), data)
    with fits.open(src) as h:
        assert (h[0].data == 100.0).all()


def test_errors_never_raise(tmp_path):
    src = write(tmp_path / "a.fits")
    assert inject_job(job(src, src)) == "la copie remplacerait l'image calibrée : refusé"
    bad = tmp_path / "bad.fits"
    bad.write_text("not a FITS file")
    assert inject_job(job(bad, tmp_path / "o.fits")).startswith("image calibrée illisible")
    blocked = tmp_path / "file"
    blocked.write_text("x")
    assert inject_job(job(src, blocked / "sub" / "o.fits")) is not None


def test_parallel(tmp_path):
    srcs = [write(tmp_path / "cal" / f"{i}.fits", 10.0 * i) for i in range(4)]
    jobs = [job(s, tmp_path / "out" / s.name, seed=i) for i, s in enumerate(srcs)]
    out = InternalFrameInjector(2).inject(jobs)
    assert list(out) == [j.target for j in jobs] and all(v is None for v in out.values())
    assert fits.getdata(tmp_path / "out" / "3.fits").min() == pytest.approx(30.0)
    assert InternalFrameInjector(0).processes == 1 and InternalFrameInjector().name() == f"interne v{INJECTION_VERSION}"
