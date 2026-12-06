"""« minisky » : a tiny, deterministic N.I.N.A.-like dataset with planted defects.

Three nights on a 64×96 px sensor (≈12 kB per frame, ≈45 frames):

- night ``s1`` (2021-09-06): lights H and S, darks of the same night, flats the next
  morning (one H flat misfiled in a ``dark/`` folder), dark-flats → level A;
- night ``s2`` (2021-09-09): lights H, flats the next morning, but darks taken with the
  cooler at −5 °C instead of −12 °C: they are rejected (ΔT > tolerance) and the darks of the
  nearest night (s1) are borrowed → level B;
- night ``s3`` (2021-09-20): lights S and darks, no flat within 7 days → level C; its last
  light is blurred (seeing, focus: FWHM 1.6 × the others) and must be rejected by the quality step.

The second S light of s1 is crossed by a satellite trail through the brightest star: the quality
step finds it, the frame is kept and the photometry flags the measures it touches (issue #29).

Pixel model (ADU before ×4 quantisation): offset, dark current, read noise, a hot pixel,
an amp glow corner, a dead pixel (low response), a vignetted flat field, a few Gaussian
stars and a light-only hot pixel (cosmic ray) that must survive calibration untouched.
File names follow N.I.N.A. (spaces in ``NGC 1499``). Every file gets a fixed mtime.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Callable

import numpy as np
import yaml

from fitsgen import series

SHAPE = (64, 96)
OFFSET = 500.0
DARK_CURRENT = 0.02          # ADU/s at −12 °C
DARK_CURRENT_WARM = 0.06     # ADU/s at −5 °C
READ_NOISE = 3.0
GAIN_E_PER_ADU16 = 0.25      # EGAIN ≈ 1 e⁻/ADU14, samples stored ×4
HOT = (5, 7)                 # +10 ADU/s in every frame
HOT_RATE = 10.0
AMP_GLOW = (slice(0, 16), slice(80, 96))   # top-right corner
AMP_GLOW_RATE = 0.1          # ADU/s → +30 ADU in 300 s
DEAD = (40, 60)              # pixel response 30 %
DEAD_RESPONSE = 0.3
COSMIC = (20, 30)            # first H light of s1 only
COSMIC_ADU = 2000.0
SKY = 1000.0                 # ADU in 300 s at the optical centre
FLAT_LEVEL = 25000.0         # ≈38 % of the dynamic range
FLAT_NOISE = 100.0
STARS = [((32.0, 48.0), 40000.0), ((15.0, 20.0), 20000.0), ((50.0, 80.0), 30000.0),
         # M3: enough stars for the plate solver (≥ 14 px apart, away from the planted defects).
         ((10.0, 45.0), 25000.0), ((12.0, 65.0), 15000.0), ((28.0, 10.0), 18000.0), ((45.0, 25.0), 22000.0),
         ((55.0, 45.0), 16000.0), ((35.0, 70.0), 28000.0), ((40.0, 88.0), 14000.0)]
STAR_SIGMA = 1.5
# Satellite trail (issue #29) on the second S light of s1: a straight streak through the brightest star
# (y 32, x 48), (x, y) from (0, 10) to (95, 55), Gaussian profile. The frame is kept, the measures it touches
# are flagged ``trail``.
TRAIL = ((0.0, 10.0), (95.0, 55.0))
TRAIL_ADU = 300.0
TRAIL_SIGMA = 0.8
BLURRED_SIGMA = 2.4          # last light of s3: FWHM 1.6 × the others → rejected (quality.fwhm_max_factor 1.5)
LIGHT_EXP = 300.0
FLAT_EXP = {"H": 1.13, "S": 2.62}

# Astrometry: the true WCS of every light (north 180.6° from +y, mirrored like the N.I.N.A. frames of
# the reference set-up), and a header pointing 10″ off, as a mount would write it.
TRUE_CENTER = (60.4400, 36.1100)
TRUE_ORIENTATION_DEG = 180.6
TRUE_SCALE_ARCSEC = 3.4877
HEADER_RADEC = (TRUE_CENTER[0] + 10 / 3600 / 0.8077, TRUE_CENTER[1] - 6 / 3600)
CATALOG_NAME = "catalog.csv"
VSX_NAME = "vsx.csv"
# The first planted star moves (mas/yr): ≈ 0.4″ between 2016.0 and the observations. The plate solver still
# uses the 2016 positions (residuals 0.02″ → 0.12″): https://github.com/splanquart/varstar-pipeline/issues/31
MOVING_PM = (60.0, -40.0)
EPOCH = 2021.6916            # mean date of the 11 lights kept by the quality step

# Block sizes and the P4 binning are not set here: they adapt to the 64×96 px images by themselves
# (https://github.com/splanquart/varstar-pipeline/issues/4).
CONFIG = {
    "runtime": {"processes": 1},
    "paths": {"pixinsight_masters": None},
    "astrometry": {"min_matches": 6, "pointing_tolerance_deg": 0.02, "sip_order": 0},
    # A blur strong enough for the default 1.8 × the median FWHM would leave too few stars for the plate
    # solver on these tiny frames (the 16-px background blocks swallow the wide stars).
    "quality": {"fwhm_max_factor": 1.5, "trail_min_length_px": 40},
}


def true_wcs():
    """The WCS used to place the stars (``varstar.domain.astrometry.WcsSolution``)."""
    import math

    from varstar.domain.astrometry import WcsSolution
    s = TRUE_SCALE_ARCSEC / 3600
    t = math.radians(TRUE_ORIENTATION_DEG)
    rot = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    cd = s * np.diag([1.0, 1.0]) @ rot          # parity +1 (mirrored), like the TOP-DOWN N.I.N.A. files
    h, w = SHAPE
    return WcsSolution(TRUE_CENTER, ((w + 1) / 2, (h + 1) / 2),
                       ((float(cd[0, 0]), float(cd[0, 1])), (float(cd[1, 0]), float(cd[1, 1]))))


def write_catalog(path: Path) -> Path:
    """Reference stars: the planted ones, plus distractors outside the field and too faint.

    Gaia-like columns: positions at epoch 2016.0. The first planted star moves (``MOVING_PM``): its
    2016 position is set back so that, moved to ``EPOCH``, it falls on the planted one (catalog step).
    """
    import math
    wcs = true_wcs()
    rows = ["source_id,ra,dec,phot_g_mean_mag,pmra,pmdec,bp_rp"]
    for i, ((yc, xc), flux) in enumerate(STARS):
        ra, dec = (float(v) for v in wcs.pixel_to_world(xc, yc))
        pmra, pmdec = MOVING_PM if i == 0 else (0.0, 0.0)
        years = EPOCH - 2016.0
        ra -= pmra * years / 3.6e6 / math.cos(math.radians(dec))
        dec -= pmdec * years / 3.6e6
        bp_rp = "" if i == 1 else f"{0.5 + 0.1 * i:.2f}"          # one star without colour
        rows.append(f"{1000 + i},{ra:.9f},{dec:.9f},{20 - 2.5 * np.log10(flux):.3f},{pmra:g},{pmdec:g},{bp_rp}")
    rng = np.random.default_rng(7)
    for i in range(30):             # around the field, up to 3′ outside
        x, y = rng.uniform(-60, 156), rng.uniform(-60, 124)
        if -2 < x < 98 and -2 < y < 66:
            continue
        ra, dec = wcs.pixel_to_world(x, y)
        rows.append(f"{2000 + i},{float(ra):.8f},{float(dec):.8f},{rng.uniform(8.5, 10.5):.3f},,,")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def vignetting() -> np.ndarray:
    y, x = np.indices(SHAPE, dtype=float)
    r2 = ((y - SHAPE[0] / 2) / SHAPE[0]) ** 2 + ((x - SHAPE[1] / 2) / SHAPE[1]) ** 2
    return 1.0 - 0.8 * r2          # 1 at the centre, ≈0.8 in the corners


def response() -> np.ndarray:
    r = vignetting()
    r[DEAD] *= DEAD_RESPONSE
    return r


def stars(sigma: float = STAR_SIGMA) -> np.ndarray:
    y, x = np.indices(SHAPE, dtype=float)
    img = np.zeros(SHAPE)
    for (yc, xc), flux in STARS:
        img += flux / (2 * np.pi * sigma ** 2) * np.exp(-((y - yc) ** 2 + (x - xc) ** 2) / (2 * sigma ** 2))
    return img


def q4(x: np.ndarray) -> np.ndarray:
    """14-bit sample stored ×4 in uint16, as N.I.N.A. writes the ASI294MM frames."""
    return (np.round(np.clip(x, 0, 65532) / 4) * 4).astype(np.uint16)


def _thermal(exp: float, rate: float) -> np.ndarray:
    d = np.full(SHAPE, OFFSET + rate * exp)
    d[HOT] += HOT_RATE * exp
    d[AMP_GLOW] += AMP_GLOW_RATE * exp
    return d


def thermal_noise(exp: float, rate: float, rng: np.random.Generator) -> np.ndarray:
    """Read noise + shot noise of the uniform dark current (variance in ADU16² = signal / gain).

    QA check P1 tells an offset jump (noise unchanged) from an extra signal (noise grows)
    with exactly this shot noise. The hot pixel is kept noise-free so that its correction by
    the dark can be asserted sharply.
    """
    return rng.normal(0, np.sqrt(READ_NOISE ** 2 + rate * exp / GAIN_E_PER_ADU16), SHAPE)


def dark_maker(exp: float, rng: np.random.Generator, rate: float = DARK_CURRENT) -> Callable[[int], np.ndarray]:
    return lambda i: q4(_thermal(exp, rate) + thermal_noise(exp, rate, rng))


def flat_maker(exp: float, rng: np.random.Generator) -> Callable[[int], np.ndarray]:
    return lambda i: q4(_thermal(exp, DARK_CURRENT) + FLAT_LEVEL * response() + rng.normal(0, FLAT_NOISE, SHAPE))


def trail() -> np.ndarray:
    """The satellite trail: Gaussian profile across the segment ``TRAIL``."""
    (x0, y0), (x1, y1) = TRAIL
    y, x = np.indices(SHAPE, dtype=float)
    ux, uy = (x1 - x0) / np.hypot(x1 - x0, y1 - y0), (y1 - y0) / np.hypot(x1 - x0, y1 - y0)
    d = (x - x0) * -uy + (y - y0) * ux
    return TRAIL_ADU * np.exp(-0.5 * (d / TRAIL_SIGMA) ** 2)


def light_maker(rng: np.random.Generator, cosmic: bool = False,
                blurred: int | None = None, trailed: int | None = None) -> Callable[[int], np.ndarray]:
    def make(i: int) -> np.ndarray:
        psf = stars(BLURRED_SIGMA if i == blurred else STAR_SIGMA)
        if i == trailed:
            psf = psf + trail()
        d = _thermal(LIGHT_EXP, DARK_CURRENT) + (SKY + psf) * response() + thermal_noise(
            LIGHT_EXP, DARK_CURRENT, rng)
        if cosmic and i == 0:
            d[COSMIC] += COSMIC_ADU
        return q4(d)
    return make


def _fix_mtimes(root: Path) -> None:
    """Deterministic mtimes (master ids and caches depend on them)."""
    base = dt.datetime(2021, 10, 1).timestamp()
    for i, p in enumerate(sorted(root.rglob("*.fits"))):
        os.utime(p, (base + i, base + i))


def make_minisky(root: Path) -> Path:
    """Write the minisky dataset under ``root`` (returned)."""
    rng = np.random.default_rng(20210906)
    kw = {"shape": SHAPE}
    sky = {"extra": {"RA": HEADER_RADEC[0], "DEC": HEADER_RADEC[1]}}
    cold = {"temp": -5.0, "extra": {"SET-TEMP": -5.0}}

    # Night s1 — level A.
    series(root, "light/H/SESSION_s1", "LIGHT", LIGHT_EXP, "2021-09-06T23:00:00", 3, step_s=400, filt="H",
           make=light_maker(rng, cosmic=True), **kw, **sky)
    series(root, "light/S/SESSION_s1", "LIGHT", LIGHT_EXP, "2021-09-07T00:30:00", 3, step_s=400, filt="S",
           make=light_maker(rng, trailed=1), **kw, **sky)
    series(root, "dark/darklight/300s", "DARK", LIGHT_EXP, "2021-09-07T02:00:00", 8, step_s=310, prefix="",
           make=dark_maker(LIGHT_EXP, rng), **kw)
    series(root, "flat/SESSION_s1", "FLAT", FLAT_EXP["H"], "2021-09-07T06:00:00", 4, step_s=2, filt="H",
           make=flat_maker(FLAT_EXP["H"], rng), **kw)
    # Trap: one H flat of the same series misfiled in a dark folder (the header wins).
    series(root, "dark/oops", "FLAT", FLAT_EXP["H"], "2021-09-07T06:00:08", 1, step_s=2, filt="H",
           make=flat_maker(FLAT_EXP["H"], rng), **kw)
    series(root, "flat/SESSION_s1", "FLAT", FLAT_EXP["S"], "2021-09-07T06:05:00", 5, step_s=3, filt="S",
           make=flat_maker(FLAT_EXP["S"], rng), **kw)
    series(root, "dark/darkflat", "DARKFLAT", FLAT_EXP["H"], "2021-09-07T07:00:00", 5, step_s=2, prefix="",
           make=dark_maker(FLAT_EXP["H"], rng), **kw)
    series(root, "dark/darkflat", "DARKFLAT", FLAT_EXP["S"], "2021-09-07T07:01:00", 5, step_s=3, prefix="",
           make=dark_maker(FLAT_EXP["S"], rng), **kw)

    # Night s2 — level B: darks of the night at −5 °C (rejected), s1 darks borrowed.
    series(root, "light/H/SESSION_s2", "LIGHT", LIGHT_EXP, "2021-09-09T23:00:00", 3, step_s=400, filt="H",
           make=light_maker(rng), **kw, **sky)
    series(root, "flat/SESSION_s2", "FLAT", FLAT_EXP["H"], "2021-09-10T06:00:00", 5, step_s=2, filt="H",
           make=flat_maker(FLAT_EXP["H"], rng), **kw)
    series(root, "dark/darklight/300s", "DARK", LIGHT_EXP, "2021-09-10T02:00:00", 5, step_s=310, prefix="",
           make=dark_maker(LIGHT_EXP, rng, DARK_CURRENT_WARM), **kw, **cold)

    # Night s3 — level C: no flat within 7 days.
    series(root, "light/S/SESSION_s3", "LIGHT", LIGHT_EXP, "2021-09-20T23:00:00", 3, step_s=400, filt="S",
           make=light_maker(rng, blurred=2), **kw, **sky)
    series(root, "dark/darklight/300s", "DARK", LIGHT_EXP, "2021-09-21T02:00:00", 5, step_s=310, prefix="",
           make=dark_maker(LIGHT_EXP, rng), **kw)

    _fix_mtimes(root)
    return root


def write_vsx(path: Path) -> Path:
    """Known variables (VSX-like CSV, issue #24): one named after a planted star (matched by its Gaia id even
    though it sits 10″ away), one by position near another, one too far from every star."""
    wcs = true_wcs()
    head = "vsx_oid,vsx_name,ra,dec,vsx_type,vsx_max,vsx_band,vsx_min,vsx_min_band,vsx_min_is_amplitude,vsx_period"
    rows = []
    for oid, name, (x, y), extra in ((1, "Gaia DR3 1003", (48.0, 10.0), "EW,9.2,V,9.6,V,false,0.35"),
                                     (2, "NSV 99999", (65.0, 12.0), "SR,9.8,V,0.4,V,true,"),
                                     (3, "NSV 88888", (5.0, 60.0), "L,10.0,V,10.3,V,false,")):
        dy = 10 / TRUE_SCALE_ARCSEC if name.startswith("Gaia") else 0.5      # 10″ off, or 1.7″ off
        ra, dec = wcs.pixel_to_world(x, y + dy)
        rows.append(f"{oid},{name},{float(ra):.7f},{float(dec):.7f},{extra}")
    path.write_text("\n".join([head, *rows]) + "\n", encoding="utf-8")
    return path


def write_config(path: Path, library: Path, catalog: Path | None = None, vsx: Path | None = None) -> Path:
    cfg = {**CONFIG, "paths": {**CONFIG["paths"], "library": str(library)}}
    if catalog is not None:
        cfg["astrometry"] = {**CONFIG["astrometry"], "catalog": str(catalog)}
        cfg["catalog"] = {**CONFIG.get("catalog", {}), "source": str(catalog)}
    # Never the network in the end-to-end tests: a local list, or none.
    cfg["catalog"] = {**cfg.get("catalog", {}), "vsx_source": str(vsx) if vsx is not None else "none"}
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return path


def file_state(root: Path) -> list[tuple[str, int, str]]:
    """(path, mtime_ns, sha256) of every file: raw frames must stay untouched."""
    import hashlib
    return sorted((str(p), p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                  for p in root.rglob("*") if p.is_file())
