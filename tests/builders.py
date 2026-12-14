"""In-memory builders for domain objects (no file, no FITS): tests of the domain layer.

Defaults describe the reference setup (ASI294MM, gain 120, bin 2, −12 °C, NGC 1499 2021).
Every field can be overridden by keyword.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Callable

import numpy as np

from varstar.adapters.config_loader import load_settings
from varstar.domain.photometry import aperture_tag
from varstar.domain.model import (DARK, FLAT, LIGHT, Frame, FrameSet, Inventory, LightGroup, Match, SensorInfo,
                                  SensorKey)

T0 = dt.datetime(2021, 9, 6, 23, 0, 0)
SENSOR = SensorKey("ASI Camera (1) (ASCO", 120.0, None, 2, 2, 4144, 2822)
NINA_DEFAULTS = {"egain": 1.00224268436432, "xpixsz": 4.63, "focallen": 274.0, "ra": 60.44, "dec": 36.11,
                 "sitelat": 48.8163888888889, "sitelong": 2.26583333333333, "siteelev": 0.0}


def make_settings(**overrides: Any) -> dict[str, Any]:
    """Default configuration with section overrides, e.g. ``make_settings(matching={...})``."""
    return load_settings(overrides=overrides)


def make_frame(imagetyp: str = LIGHT, date_obs: dt.datetime = T0, *, exptime: float = 300.0,
               filter: str | None = "auto", ccd_temp: float | None = -12.0, set_temp: float | None = -12.0,
               rel_path: str | None = None, folder_label: str | None = None, sensor: SensorKey = SENSOR,
               **extra: Any) -> Frame:
    if filter == "auto":   # lights and flats get a filter, darks none
        filter = "H" if imagetyp in (LIGHT, FLAT) else None
    for key, value in NINA_DEFAULTS.items():
        extra.setdefault(key, value)
    stamp = f"{date_obs:%Y-%m-%d_%H-%M-%S}" if date_obs else "nodate"
    rel = rel_path or f"{imagetyp.lower()}/{stamp}_{filter or 'Dark'}_{exptime:g}s.fits"
    return Frame(path=Path("/raw") / rel, rel_path=rel, imagetyp=imagetyp, imagetyp_raw=imagetyp,
                 exptime=exptime, gain=sensor.gain, offset=sensor.offset, xbin=sensor.xbin, ybin=sensor.ybin,
                 naxis1=sensor.naxis1, naxis2=sensor.naxis2, bitpix=16, instrument=sensor.instrument,
                 ccd_temp=ccd_temp, set_temp=set_temp, filter=filter, date_obs=date_obs,
                 folder_label=folder_label, **extra)


def make_frames(n: int, imagetyp: str = LIGHT, start: dt.datetime = T0, step_s: float = 60.0,
                **kw: Any) -> list[Frame]:
    return [make_frame(imagetyp, start + dt.timedelta(seconds=i * step_s), **kw) for i in range(n)]


def make_frameset(kind: str = DARK, n: int = 5, start: dt.datetime = T0, *, exptime: float = 300.0,
                  filter: str | None = None, step_s: float | None = None, id: str | None = None,
                  **kw: Any) -> FrameSet:
    frames = make_frames(n, kind, start, step_s if step_s is not None else exptime + 10, exptime=exptime,
                         filter=filter, **kw)
    sid = id or f"{kind}-{exptime:g}s-{start:%Y%m%d}"
    return FrameSet(sid, kind, frames[0].sensor_key, exptime, filter if kind == FLAT else None, frames)


def make_light_group(n: int = 3, start: dt.datetime = T0, *, filter: str = "H", exptime: float = 300.0,
                     label: str | None = "s1", dark: Match | None = None, flat: Match | None = None,
                     darkflat: Match | None = None, offset_hours: float = -12.0, **kw: Any) -> LightGroup:
    frames = make_frames(n, LIGHT, start, exptime + 100, exptime=exptime, filter=filter, folder_label=label, **kw)
    return LightGroup(frames[0].session_date(offset_hours), label, filter, frames[0].sensor_key, exptime, frames,
                      dark, flat, darkflat)


def make_sensor_info(*, egain: float | None = 1.00224268436432, adu_scale: int | None = 4,
                     xpixsz: float | None = 4.63, focallen: float | None = 274.0, n_frames: int = 10) -> SensorInfo:
    return SensorInfo(SENSOR, n_frames, egain, adu_scale, "light/x.fits", xpixsz, focallen)


def make_inventory(groups: list[LightGroup], *, frames: list[Frame] | None = None,
                   sets: dict[str, list[FrameSet]] | None = None, cfg: dict[str, Any] | None = None) -> Inventory:
    frames = frames if frames is not None else [f for g in groups for f in g.frames]
    return Inventory(Path("/raw"), cfg or make_settings(), frames, groups, sets or {}, [make_sensor_info()], [],
                     [], [], {}, dt.datetime(2026, 1, 1))


# --------------------------------------------------------------------------- sessions (in memory)


def series_frames(folder: str, imagetyp: str, exptime: float, start: str, n: int, *, step_s: float = 60,
                  filter: str | None = None, **kw: Any) -> list[Frame]:
    """In-memory twin of ``fitsgen.series``: same folders, same times, labels taken from the path."""
    from varstar.domain.headers import folder_label_from_path

    t0 = dt.datetime.fromisoformat(start)
    out = []
    for i in range(n):
        t = t0 + dt.timedelta(seconds=i * step_s)
        rel = f"{folder}/{t:%Y-%m-%d_%H-%M-%S}_{filter or 'Dark'}_{exptime:.2f}s_{i:04d}.fits"
        out.append(make_frame(imagetyp, t, exptime=exptime, filter=filter, rel_path=rel,
                              folder_label=folder_label_from_path(rel), **kw))
    return out


def sept06_frames() -> list[Frame]:
    """In-memory twin of the ``complete_session`` fixture: one complete night, level A everywhere."""
    from varstar.domain.model import DARKFLAT
    return [
        *series_frames("light/H/SESSION_sept06", LIGHT, 300, "2021-09-06T23:04:00", 3, step_s=600, filter="H"),
        *series_frames("light/S/SESSION_sept06", LIGHT, 300, "2021-09-06T23:09:00", 3, step_s=600, filter="S"),
        *series_frames("flat/SESSION_sept06", FLAT, 1.13, "2021-09-07T13:21:00", 3, step_s=2, filter="H"),
        *series_frames("flat/SESSION_sept06", FLAT, 2.62, "2021-09-07T13:22:00", 3, step_s=2, filter="S"),
        *series_frames("dark/darklight/300s", DARK, 300, "2021-09-07T02:00:00", 4, step_s=310),
        *series_frames("dark/darkflat", DARKFLAT, 1.13, "2021-09-08T18:25:00", 3, step_s=2),
        *series_frames("dark/darkflat", DARKFLAT, 2.62, "2021-09-07T13:28:00", 3, step_s=3),
    ]


def make_scan(frames: list[Frame], **kw: Any):
    from varstar.domain.model import SourceScan
    return SourceScan(Path("/raw"), frames, **kw)


# --------------------------------------------------------------------------- pixel statistics (in memory)

CORNERS = ("haut_gauche", "haut_droit", "bas_gauche", "bas_droit")


def make_frame_stats(level: float = 500.0, sigma: float = 12.0, *, corners: float | dict[str, float] = 0.0,
                     block_range: float = 0.0, p005: float | None = None, frac_saturated: float = 0.0,
                     adu_scale: int = 4, corner_npix: int = 100) -> dict[str, Any]:
    """Quick statistics of one raw frame, as ``domain.qa.pixels.frame_quick_stats`` returns them."""
    if not isinstance(corners, dict):
        corners = {k: float(corners) for k in CORNERS}
    return {"median": float(level), "robust_sigma": float(sigma),
            "p005": float(level - 3 * sigma if p005 is None else p005), "corners": corners,
            "corner_npix": corner_npix, "block_range": float(block_range), "frac_saturated": frac_saturated,
            "adu_scale": adu_scale, "shape": [2822, 4144]}


def stats_for(frames, **kw: Any) -> dict[str, dict[str, Any]]:
    """Same statistics for every frame, keyed like the ``PixelStats`` port (``str(frame.path)``)."""
    return {str(f.path): make_frame_stats(**kw) for f in frames}


def inventory_of(frames: list[Frame], cfg: dict[str, Any] | None = None, *, adu_scale: int | None = 4,
                 **scan: Any) -> Inventory:
    """Inventory built by the domain from frames in memory (ADU scale measured as ``adu_scale``)."""
    from varstar.domain.inventory import build_inventory
    from varstar.domain.model import AduScaleReading

    readings = None if adu_scale is None else {
        f.sensor_key: AduScaleReading(f.rel_path, scale=adu_scale) for f in frames}
    return build_inventory(make_scan(frames, **scan), cfg or make_settings(), readings, dt.datetime(2026, 1, 1))


def two_nights_frames(*, light_temp: float = -12.0) -> list[Frame]:
    """In-memory twin of ``fitsgen.two_nights``: darks the nights of 02/09 and 07/09, lights both nights."""
    return [
        *series_frames("light/H/SESSION_sept02", LIGHT, 300, "2021-09-02T23:30:00", 3, step_s=600, filter="H"),
        *series_frames("light/H/SESSION_sept06", LIGHT, 300, "2021-09-06T23:04:00", 3, step_s=600, filter="H",
                       ccd_temp=light_temp),
        *series_frames("dark/a", DARK, 300, "2021-09-02T20:00:00", 5, step_s=310),
        *series_frames("dark/b", DARK, 300, "2021-09-07T02:00:00", 5, step_s=310),
    ]


def make_solution(ra: float = 60.44, dec: float = 36.11, *, scale_arcsec: float = 3.4877, width: int = 4144,
                  height: int = 2822, orientation_deg: float = 0.0, parity: int = -1):
    """A TAN solution centred on (ra, dec) with north at ``orientation_deg`` on the pixel grid."""
    import math
    from varstar.domain.astrometry import WcsSolution
    s = scale_arcsec / 3600
    t = math.radians(orientation_deg)
    # CD = s·diag(parity, 1)·R(t): CD maps the north direction (sin t, cos t) to (0, 1), det CD has the parity sign.
    rot = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    cd = s * np.diag([float(parity), 1.0]) @ rot
    return WcsSolution((ra, dec), ((width + 1) / 2, (height + 1) / 2), ((float(cd[0, 0]), float(cd[0, 1])),
                                                                       (float(cd[1, 0]), float(cd[1, 1]))))


def synthetic_sky(truth, shape: tuple[int, int], *, n: int = 900, seed: int = 1, noise: float = 8.0,
                  sky: float = 1000.0):
    """(image, catalogue): random stars around ``truth``'s field, imaged through ``truth`` (Gaussian PSF).

    The catalogue magnitudes are scattered by 0.3 mag (another band than the image).
    """
    import math
    from varstar.domain.astrometry import CatalogStars
    h, w = shape
    rng = np.random.default_rng(seed)
    ra0, dec0 = truth.crval
    half = 0.6 * max(w, h) * truth.scale_arcsec / 3600 + 0.05
    ra = ra0 + rng.uniform(-1.5 * half, 1.5 * half, n) / math.cos(math.radians(dec0))
    dec = dec0 + rng.uniform(-half, half, n)
    mag = rng.uniform(7, 13, n)
    x, y = truth.world_to_pixel(ra, dec)
    img = rng.normal(sky, noise, (h, w)).astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    for xi, yi, m in zip(x, y, mag):
        if -6 < xi < w + 6 and -6 < yi < h + 6:
            x0, y0 = int(round(xi)), int(round(yi))
            sl = (slice(max(0, y0 - 7), y0 + 8), slice(max(0, x0 - 7), x0 + 8))
            img[sl] += 10 ** (-0.4 * (m - 17)) / (2 * math.pi * 1.4 ** 2) * np.exp(
                -((xx[sl] - xi) ** 2 + (yy[sl] - yi) ** 2) / (2 * 1.4 ** 2))
    return img, CatalogStars(ra, dec, mag + rng.normal(0, 0.3, n), "synthétique")


# --------------------------------------------------------------------------- differential photometry

SIM_WIDTH, SIM_HEIGHT = 4000.0, 2800.0


def simulate_measures(n_stars: int = 150, frames: dict[str, int] | None = None, *, seed: int = 1,
             zp: Callable[[int, str], float] | None = None, level: str = "A",
             star_offset: Callable[[int, str], float] | None = None,
             variable: Callable[[int, int], float] | None = None,
             field: Callable[[int, np.ndarray, np.ndarray], np.ndarray] | None = None,
             flagged: Callable[[int, int], bool] | None = None,
             apertures: dict[float, float] | None = None) -> dict[str, np.ndarray]:
    """Columns of raw_measurements for one filter (differential photometry, SPEC §4.8).

    ``frames``: segment → number of frames (segments « night/n », one group per night). ``zp(i, seg)``:
    zero point of frame i; ``star_offset(s, seg)``: level of star s in a segment (flat residual);
    ``variable(s, i)``: intrinsic variation; ``field(i, u, v)``: zero point pattern over the frame.

    ``apertures`` (k → jitter in mag, the main aperture 1.5 among them; issue #36): columns ``flux_<tag>``
    of the extra apertures. In aperture k the sky noise is ``err`` × k / 1.5 (stated error) and an
    unstated jitter (seeing, recentring) adds its own noise, larger in small apertures.
    """
    rng = np.random.default_rng(seed)
    frames = frames or {"2021-09-06/1": 12}
    mags = rng.uniform(9.0, 13.0, n_stars)
    mags[:5] = 9.2 + 0.1 * np.arange(min(5, n_stars))           # stars 0–4 are bright
    err = 0.002 + 0.003 * 10 ** (0.4 * (mags - 9.0))          # 0.005 at G 9, 0.12 at G 13
    xs, ys = rng.uniform(50, SIM_WIDTH - 50, n_stars), rng.uniform(50, SIM_HEIGHT - 50, n_stars)
    extra = {k: aperture_tag(k) for k in (apertures or {}) if k != 1.5}
    cols: dict[str, list] = {c: [] for c in ("calibrated", "raw", "group", "session", "filter", "level",
                                            "segment_id", "source_id", "g", "mag", "mag_err", "snr", "x", "y",
                                            "flagged", *(f"{p}_{t}" for t in extra.values()
                                                         for p in ("flux", "flux_err")))}
    i = 0
    for seg, n in frames.items():
        night = seg.split("/")[0]
        for _ in range(n):
            x = xs + rng.normal(0, 2, n_stars)
            y = ys + rng.normal(0, 2, n_stars)
            u, v = 2 * x / SIM_WIDTH - 1, 2 * y / SIM_HEIGHT - 1
            base = mags + (zp(i, seg) if zp else 0.0)
            noise = rng.normal(0, err)
            if star_offset:
                base = base + np.array([star_offset(s, seg) for s in range(n_stars)])
            if variable:
                base = base + np.array([variable(s, i) for s in range(n_stars)])
            if field:
                base = base + field(i, u, v)
            m = base + noise
            fluxes = {}
            if apertures:
                m = m + rng.normal(0, apertures.get(1.5, 0.0), n_stars)
                for k, tag in extra.items():
                    e = err * k / 1.5
                    mk = base + rng.normal(0, np.hypot(e, apertures[k]))
                    fluxes[tag] = (10 ** (-0.4 * mk), 10 ** (-0.4 * mk) * e / 1.0857)
            for s in range(n_stars):
                cols["calibrated"].append(f"/work/calibrated/{seg}/{i:03d}.fits")
                cols["raw"].append(f"/raw/{seg}/{i:03d}.fits")
                cols["group"].append(f"{night}_H_300s")
                cols["session"].append(night)
                cols["filter"].append("H")
                cols["level"].append(level)
                cols["segment_id"].append(seg)
                cols["source_id"].append(str(1000 + s))
                cols["g"].append(mags[s])
                cols["mag"].append(m[s])
                cols["mag_err"].append(err[s])
                cols["snr"].append(1.0857 / err[s])
                cols["x"].append(x[s])
                cols["y"].append(y[s])
                cols["flagged"].append(bool(flagged(s, i)) if flagged else False)
                for tag, (fl, fe) in fluxes.items():
                    cols[f"flux_{tag}"].append(fl[s])
                    cols[f"flux_err_{tag}"].append(fe[s])
            i += 1
    return {k: np.array(v, dtype=object if isinstance(v[0], str) else None) for k, v in cols.items()}


def measurement_table(filters: dict[str, dict[str, Any]] | None = None) -> dict[str, np.ndarray]:
    """A whole raw_measurements table: ``simulate_measures`` per filter (keyword arguments per filter),
    with every column of the « photometry » step."""
    parts = []
    for filt, kwargs in (filters or {"H": {}}).items():
        cols = simulate_measures(**kwargs)
        n = len(cols["mag"])
        cols["filter"] = np.full(n, filt, dtype=object)
        cols["group"] = np.array([g.replace("_H_", f"_{filt}_") for g in cols["group"]], dtype=object)
        cols["calibrated"] = np.array([c.replace("/calibrated/", f"/calibrated/{filt}/") for c in cols["calibrated"]],
                                      dtype=object)
        cols["raw"] = np.array([c.replace("/raw/", f"/raw/{filt}/") for c in cols["raw"]], dtype=object)
        flagged = cols["flagged"].astype(bool)
        cols.update(date_obs=np.full(n, "2021-09-06T23:00:00", dtype=object), exptime=np.full(n, 300.0),
                    jd_utc=np.full(n, 2459464.5), bjd_tdb=np.full(n, 2459464.5015), airmass=np.full(n, 1.2),
                    fwhm_px=np.full(n, 1.6), bp_rp=np.full(n, 0.9), saturated=np.zeros(n, bool),
                    edge=np.zeros(n, bool), bad_pixel=np.zeros(n, bool), amp_glow=np.zeros(n, bool),
                    contaminated=flagged, low_snr=np.zeros(n, bool), trail=np.zeros(n, bool),
                    contamination_zone=np.array(["annulus" if f else None for f in flagged], dtype=object),
                    trail_zone=np.full(n, None, dtype=object), flagged=flagged)
        parts.append(cols)
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


# --------------------------------------------------------------------------- variability detection

LC_JD0 = 2459464.45            # 2021-09-06 ≈ 22:48 UTC


def simulate_lightcurves(n_stars: int = 200, nights: tuple[tuple[str, str, int], ...] = (("2021-09-06", "A", 30),),
                         bands: tuple[str, ...] = ("H", "S", "S"), *, seed: int = 1, cadence_min: float = 5.0,
                         signal: dict[int, Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]] | None = None,
                         contaminated: tuple[int, ...] = (),
                         flags: dict[str, Callable[[np.ndarray, np.ndarray], np.ndarray]] | None = None,
                         ) -> dict[str, np.ndarray]:
    """Columns of lightcurves.parquet (SPEC §4.8 output) for the « detect » step.

    ``nights``: (session, calibration level, frames); one frame every ``cadence_min`` minutes, the
    filters in turn (``bands``, e.g. H, S, S as the reference data). Stars 0–4 have G 11.0–11.4 (the
    usual test variables), the others G 9–14 at random; error 3 mmag + 4 mmag × 10^(0.4 (G − 10)).
    ``signal[s](t, night_index, band)``: variation of star s (mag); ``contaminated``: stars contaminated
    in the aperture; ``flags[name](star, frame)``: other flags (boolean arrays).
    """
    rng = np.random.default_rng(seed)
    g = rng.uniform(9.0, 14.0, n_stars)
    g[:5] = 11.0 + 0.1 * np.arange(min(5, n_stars))
    err = 0.003 + 0.004 * 10 ** (0.4 * (g - 10.0))
    rows_star, rows_frame, rows_t, rows_band, rows_night, rows_session, rows_level = [], [], [], [], [], [], []
    frame = 0
    for k, (session, level, n) in enumerate(nights):
        for i in range(n):
            t = LC_JD0 + k + i * cadence_min / 1440.0
            rows_star.append(np.arange(n_stars))
            rows_frame.append(np.full(n_stars, frame))
            rows_t.append(np.full(n_stars, t))
            rows_band.append(np.full(n_stars, bands[i % len(bands)], dtype=object))
            rows_night.append(np.full(n_stars, k))
            rows_session.append(np.full(n_stars, session, dtype=object))
            rows_level.append(np.full(n_stars, level, dtype=object))
            frame += 1
    star, fr, t = np.concatenate(rows_star), np.concatenate(rows_frame), np.concatenate(rows_t)
    band, night = np.concatenate(rows_band), np.concatenate(rows_night)
    mag = g[star] - 25.0 + rng.normal(0, err[star])          # instrumental scale: any constant
    for s, f in (signal or {}).items():
        sel = star == s
        mag[sel] += f(t[sel], night[sel], band[sel])
    n = star.size
    cont = np.isin(star, list(contaminated))
    cols = {"group": np.array([f"{s}_{b}_300s" for s, b in zip(np.concatenate(rows_session), band)], dtype=object),
            "session": np.concatenate(rows_session), "filter": band, "level": np.concatenate(rows_level),
            "segment_id": np.array([f"{s}/1" for s in np.concatenate(rows_session)], dtype=object),
            "calibrated": np.array([f"/work/calibrated/{i:04d}.fits" for i in fr], dtype=object),
            "source_id": np.array([str(1000 + s) for s in star], dtype=object), "g": g[star],
            "bp_rp": np.full(n, 0.9), "jd_utc": t - 0.0008, "bjd_tdb": t, "mag": mag, "mag_err": err[star],
            "snr": 1.0857 / err[star], "contaminated": cont,
            "contamination_zone": np.array(["aperture" if c else None for c in cont], dtype=object)}
    for name in ("saturated", "edge", "bad_pixel", "amp_glow", "low_snr", "trail"):
        cols[name] = np.asarray(flags[name](star, fr), bool) if flags and name in flags else np.zeros(n, bool)
    cols["flagged"] = cont | np.any([cols[f] for f in ("saturated", "edge", "bad_pixel", "amp_glow", "low_snr",
                                                       "trail")], axis=0)
    return cols


# =========================================================================== outputs read by the report

REPORT_RAW = "/raw/light/{band}/SESSION_sept06/{band}_{i}.fits"
REPORT_CAL = "/work/calibrated/2021-09-06_sept06/{band}/{band}_{i}.fits"
REPORT_PNG = b"\x89PNG\r\n\x1a\nfolded 1000"
CANDIDATE_CSV_COLUMNS = ("source_id", "ra", "dec", "g", "bp_rp", "status", "identification", "vsx_name", "vsx_type",
                         "vsx_period", "vsx_amplitude", "vsx_band", "period_days", "period_fap", "period_significant",
                         "period_warnings", "figure", "reason", "filter", "n_points", "n_nights", "mag_median",
                         "scatter", "excess", "spread", "spread_excess", "chi2_red", "inv_eta", "stetson_j")
KNOWN_CSV_COLUMNS = ("vsx_name", "vsx_type", "vsx_amplitude", "vsx_band", "vsx_period", "source_id", "g", "outcome",
                     "expected", "reason")


def _report_image(i: int, status: str = "ok", fwhm: float = 1.6, **kw: Any) -> dict[str, Any]:
    return {"time": f"2021-09-06T23:{10 * i:02d}:00", "status": status, "fwhm_px": fwhm,
            "fwhm_arcsec": None if fwhm is None else fwhm * 3.49,
            "background_adu": 1000.0 + 50 * i, "reasons": kw.get("reasons", []),
            "trail_search": {"trails": kw.get("trails", [])}, "calibrated": kw.get("calibrated", "")}


def report_files() -> dict[str, Any]:
    """Outputs of a small run (night sept06, H and S), as the steps write them: rel path → JSON data, CSV
    (columns, rows), table (dict of columns) or PNG bytes. Groups: H has 3 images (the third rejected by the
    quality, the second the sharpest), S has 3 (one without astrometry, one crossed by a trail and rejected by
    the differential photometry). Star 1000 is a known candidate (H and S), 1003 to confirm (S, no light-curve
    figure), 1004 to confirm but measured on no kept image (no vignette)."""
    cal = lambda b, i: REPORT_CAL.format(band=b, i=i)  # noqa: E731
    raw = lambda b, i: REPORT_RAW.format(band=b, i=i)  # noqa: E731
    files: dict[str, Any] = {}
    files["inventory.json"] = {
        "root": "/raw/NGC1499", "counts": {"LIGHT": 6, "DARK": 10},
        "light_groups": [
            {"session": "2021-09-06", "label": "sept06", "filter": "H", "n": 3, "exptime": 300.0, "mean_ccd_temp": -12.0,
             "level": "A", "dark": {"level": "A", "reasons": []}, "flat": {"level": "A", "reasons": []}},
            {"session": "2021-09-06", "label": "sept06", "filter": "S", "n": 3, "exptime": 300.0, "mean_ccd_temp": -12.1,
             "level": "A", "dark": {"level": "A", "reasons": []}},
            {"session": "2021-09-12", "label": "sept12", "filter": "O", "n": 2, "exptime": 300.0, "mean_ccd_temp": None,
             "level": "B", "dark": {"level": "B", "reasons": ["darks d'une autre nuit"]},
             "flat": {"level": "A", "reasons": ["ignorée car niveau A"]}}],
        "darks_todo": [{"exptime": 300}]}
    files["qa/qa.json"] = {
        "header": [{"check": "H1", "severity": "warning", "message": "2 fichier(s) mal rangé(s) <dossier>",
                    "files": [f"/raw/x/{i}.fits" for i in range(5)], "impact": "aucun", "advice": "ranger"},
                   {"check": "H11", "severity": "info", "message": "site lu dans l'en-tête"}],
        "quality": [{"check": "P6", "severity": "error", "message": "image floue", "files": [raw("H", 2)]}]}
    files["masters/plan.json"] = {"groups": {
        "2021-09-06_H_300s": {"session": "2021-09-06", "label": "sept06", "filter": "H", "level": "A"},
        "2021-09-06_S_300s": {"session": "2021-09-06", "label": "sept06", "filter": "S", "level": "A"}}}
    files["quality/2021-09-06_H_300s.json"] = {"n": 3, "n_ok": 2, "n_rejected": 1, "n_unsolved": 0, "images": {
        raw("H", 0): _report_image(0, calibrated=cal("H", 0)),
        raw("H", 1): _report_image(1, fwhm=1.4, calibrated=cal("H", 1)),
        raw("H", 2): _report_image(2, "rejected", fwhm=3.5, reasons=["FWHM 3.50 px > 1.5 × la médiane"],
                                   calibrated=cal("H", 2))}}
    files["quality/2021-09-06_S_300s.json"] = {"n": 3, "n_ok": 2, "n_rejected": 0, "n_unsolved": 1, "images": {
        raw("S", 0): _report_image(3, calibrated=cal("S", 0), trails=[{"length_px": 900}],
                                   reasons=["étoiles allongées"]),
        raw("S", 1): _report_image(4, "unsolved", fwhm=None),
        raw("S", 2): _report_image(5, fwhm=1.5, calibrated=cal("S", 2))}}
    files["photometry/photometry.json"] = {"settings": {"k_aperture": 1.5, "annulus_in": 4.0, "annulus_out": 7.0}}
    frames = lambda b, rows: {raw(b, i): {"zp": zp, "status": st, "reason": why} for i, zp, st, why in rows}  # noqa
    files["photometry/differential.json"] = {
        "n_measures": 40, "filters": {
            "H": {"n_stars": 5, "frames": frames("H", [(0, 0.02, "ok", ""), (1, -0.01, "ok", "")]),
                  "scatter_comparisons_by_g": [{"mag_min": 9.0, "mag_max": 10.0, "n_stars": 0},
                                               {"mag_min": 10.0, "mag_max": 11.0, "n_stars": 3, "scatter_mag": 0.0123,
                                                "expected_mag": 0.011}]},
            "S": {"n_stars": 5, "frames": frames("S", [(0, 0.5, "rejected", "chute du point zéro (D1)"),
                                                     (2, 0.0, "ok", "")])}}}
    lc_rows = [(cal(b, i), sid, 20.0 + 3 * k, 25.0 + 2 * k) for b, i in (("H", 0), ("H", 1), ("S", 0), ("S", 2))
               for k, sid in enumerate(("1000", "1001", "1002", "1003"))]
    files["photometry/lightcurves.parquet"] = {
        "calibrated": np.array([r[0] for r in lc_rows], dtype=object),
        "source_id": np.array([r[1] for r in lc_rows], dtype=object),
        "x": np.array([r[2] for r in lc_rows]), "y": np.array([r[3] for r in lc_rows])}
    files["results/detect.json"] = {
        "n_candidates": 1, "n_to_confirm": 2, "n_unconfirmed": 3, "settings": {"n_sigma": 5.0},
        "notes": ["une note de la détection"],
        "vsx": {"status": "ok", "source": "VSX fake", "n_known": 2, "n_measured": 2, "n_detected": 1,
                "n_expected": 1, "n_expected_missed": 1, "n_known_candidates": 1, "n_new_candidates": 2,
                "outcomes": {"detected": 1, "below": 1}}}
    base = {"ra": "60.1", "dec": "36.2", "g": "11.0", "bp_rp": "0.9", "n_points": "12", "n_nights": "1",
            "mag_median": "-14.0", "scatter": "0.05", "excess": "7.5", "spread": "0.2", "spread_excess": "",
            "chi2_red": "9.0", "inv_eta": "2.1", "stetson_j": "1.5", "period_days": "", "period_fap": "",
            "period_warnings": "", "vsx_name": "", "vsx_type": "", "vsx_period": "", "vsx_amplitude": "",
            "vsx_band": ""}
    known = {"identification": "known", "vsx_name": "V0001 Per", "vsx_type": "EW", "vsx_period": "0.39",
             "vsx_amplitude": "0.2", "vsx_band": "V", "period_days": "0.1159", "period_fap": "2e-07",
             "period_warnings": "moins de deux cycles"}
    files["results/candidates.csv"] = (CANDIDATE_CSV_COLUMNS, [
        {**base, **known, "source_id": "1000", "status": "candidate", "filter": "S", "figure": "results/folded/1000.png",
         "reason": "au-dessus de l'enveloppe : S 7.5 σ", "excess": "7.5", "spread_excess": "8.1"},
        {**base, **known, "source_id": "1000", "status": "candidate", "filter": "H", "figure": "results/folded/1000.png",
         "reason": "au-dessus de l'enveloppe : H 5.1 σ"},
        {**base, "source_id": "1003", "status": "to_confirm", "identification": "new", "filter": "S",
         "figure": "results/folded/1003.png", "period_fap": "0.4", "reason": "contaminée"},
        {**base, "source_id": "1004", "ra": "", "dec": "", "status": "to_confirm", "identification": "unchecked",
         "filter": "H", "figure": "", "reason": "à confirmer"}])
    files["results/folded/1000.png"] = REPORT_PNG
    files["results/known_variables.csv"] = (KNOWN_CSV_COLUMNS, [
        {"vsx_name": "V0001 Per", "vsx_type": "EW", "vsx_amplitude": "0.2", "vsx_band": "V", "vsx_period": "0.39",
         "source_id": "1000", "g": "11.0", "outcome": "detected", "expected": "", "reason": "ressort"},
        {"vsx_name": "V0002 Per", "vsx_type": "DSCT", "vsx_amplitude": "0.1", "vsx_band": "G", "vsx_period": "0.04",
         "source_id": "1005", "g": "10.3", "outcome": "below", "expected": "true", "reason": "à examiner"},
        {"vsx_name": "V0003 Per", "vsx_type": "L", "vsx_amplitude": "", "vsx_band": "", "vsx_period": "",
         "source_id": "1006", "g": "12.0", "outcome": "below", "expected": "false", "reason": "sous le seuil"}])
    rng = np.random.default_rng(3)
    n = 60
    mag = np.tile(np.linspace(-15, -10, n // 2), 2)
    env = 0.005 * 10 ** (0.2 * (mag + 15))
    status = np.array([""] * n, dtype=object)
    status[[5, 35]], status[40] = "candidate", "to_confirm"
    sid = np.array([str(1000 + i % 30) for i in range(n)], dtype=object)
    files["results/variability.parquet"] = {
        "source_id": sid, "filter": np.array(["H"] * (n // 2) + ["S"] * (n // 2), dtype=object),
        "mag_median": mag, "scatter": env * rng.uniform(0.7, 1.3, n), "spread": 4 * env * rng.uniform(0.7, 1.3, n),
        "envelope": env, "envelope_width": 0.2 * env, "spread_envelope": 4 * env, "spread_width": 0.8 * env,
        "status": status, "identification": np.array(["known" if i % 30 == 0 else "new" for i in range(n)],
                                                       dtype=object)}
    files["provenance.json"] = {"software": {"varstar": "0.1.0", "python": "3.13", "platform": "macOS"}}
    return files


def report_images() -> dict[str, np.ndarray]:
    """Calibrated images of ``report_files`` (the sharpest kept image of each filter)."""
    img = np.full((60, 80), 100.0, dtype=np.float32)
    img[25, 20] = 5000.0
    return {REPORT_CAL.format(band="H", i=1): img, REPORT_CAL.format(band="S", i=2): img}


def write_report_files(store: Any, files: dict[str, Any] | None = None) -> None:
    """``report_files`` written through an ``ArtifactStore``."""
    for rel, data in (report_files() if files is None else files).items():
        if rel.endswith(".json"):
            store.write_json(rel, data)
        elif rel.endswith(".csv"):
            store.write_csv(rel, *data)
        elif rel.endswith(".parquet"):
            store.write_table(rel, data)
        else:
            store.write_bytes(rel, data)


def injection_summary() -> dict[str, Any]:
    """injection/injection.json of « varstar inject » (issue #26): one filter, two bins of G, two amplitudes."""
    def cell(lo, amp, n, found):
        return {"g_lo": lo, "g_hi": lo + 1, "amplitude": amp, "n_injected": 10, "n_measured": n, "n_detected": found,
                "n_other_status": 0, "rate": found / n if n else None}
    cells = [cell(9, 0.0, 10, 0), cell(9, 0.05, 10, 7), cell(9, 0.2, 10, 10),
             cell(13, 0.0, 9, 1), cell(13, 0.05, 9, 0), cell(13, 0.2, 0, 0)]
    return {"version": 1, "settings": {"period_min_days": 0.1, "period_max_days": 30}, "n_stars": 60, "n_frames": 29,
            "min_sep_arcsec": 99.4, "measured_per_filter": {"H": 58, "S": 57},
            "cells": cells, "false_alarms": {"n_measured": 19, "n_detected": 1, "rate": 1 / 19},
            "limits": [{"g_lo": 9, "g_hi": 10, "amplitude_50": 0.05, "amplitude_90": 0.2},
                       {"g_lo": 13, "g_hi": 14, "amplitude_50": None, "amplitude_90": None}]}


def report_inputs(files: dict[str, Any] | None = None, **kw: Any):
    """``ReportInputs`` of ``report_files`` (CSV rows as text, like ``read_csv``)."""
    from varstar.domain.report import ReportInputs
    f = report_files() if files is None else files

    def rows(rel: str):
        if rel not in f:
            return None
        cols, rs = f[rel]
        return [{c: "" if r.get(c) is None else str(r.get(c)) for c in cols} for r in rs]

    plan = f.get("masters/plan.json")
    quality = {k: f[f"quality/{k}.json"] for k in (plan or {}).get("groups", {}) if f"quality/{k}.json" in f}
    args = dict(workdir="/work", generated="06/12/2026 12:00", inventory=f.get("inventory.json"), qa=f.get("qa/qa.json"),
                plan=plan, quality=quality, photometry=f.get("photometry/photometry.json"),
                differential=f.get("photometry/differential.json"), detect=f.get("results/detect.json"),
                candidates=rows("results/candidates.csv"), known=rows("results/known_variables.csv"),
                variability=f.get("results/variability.parquet"), provenance=f.get("provenance.json"))
    args.update(kw)
    return ReportInputs(**args)
