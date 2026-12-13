"""Image quality (SPEC §4.5), pure part: measures of one calibrated frame and the rejection rules.

- ``measure_image``: stars detected (``domain.stars``), median FWHM and ellipticity of the
  brightest isolated, unsaturated stars (elliptical Gaussian fitted on the pixels, nothing
  resampled), sky background, noise and saturated fraction. The image is never modified.
- ``judge_group``: per light group, each image against the group (median FWHM, best star
  count, median background): rejected (criteria of ``quality.reject_on``) or only flagged.

Satellite and aircraft trails are found by ``domain.trails`` (against the neighbouring frames); they
never reject an image: ``with_trails`` adds them to a judged group and counts them.

The FWHM measured here sets the apertures of the photometry (M4). The zero-point drop
(``quality.zp_drop_max_mag``) needs the photometry: it belongs to the « differential » step.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

import numpy as np
from scipy import optimize

from .settings import REJECT_CRITERIA, QualitySettings
from .stars import detect_stars

QUALITY_VERSION = 1

GAUSS_FWHM = 2.0 * math.sqrt(2.0 * math.log(2.0))   # FWHM / σ of a Gaussian

CRITERIA = REJECT_CRITERIA
"""Findings that ``quality.reject_on`` may turn into rejections (the others are only flagged)."""

ALWAYS_REJECTED = ("no_stars", "error")
"""No measurable star, or a frame that could not be read: never usable for the photometry."""


@dataclass(frozen=True)
class MeasureSettings:
    """What the measures depend on (the cache of the step is keyed on it)."""

    detect_sigma: float = 5.0
    max_stars: int = 50000          # cap on the detected stars counted
    shape_stars: int = 100          # isolated stars fitted for the FWHM and the ellipticity
    window_px: int = 8              # half-size of the fitted window
    saturation_adu: float | None = None

    @classmethod
    def of(cls, q: QualitySettings, saturation_adu: float | None = None) -> "MeasureSettings":
        return cls(detect_sigma=q.detect_sigma, max_stars=q.max_stars, shape_stars=q.shape_stars,
                   saturation_adu=saturation_adu)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ImageMeasure:
    """Measures of one calibrated frame (pixel units; ``None`` when not measurable)."""

    n_stars: int = 0                    # stars detected above ``detect_sigma`` (capped at ``max_stars``)
    n_saturated: int = 0                # stars left out because saturated
    n_shape: int = 0                    # stars whose profile was fitted
    fwhm_px: float | None = None        # median FWHM (geometric mean of the two axes)
    fwhm_spread_px: float | None = None  # 1.4826 × MAD of the FWHM over the fitted stars
    ellipticity: float | None = None    # median 1 − minor/major axis
    angle_deg: float | None = None      # median direction of the major axis (0–180°, from +x towards +y)
    background_adu: float = 0.0         # median sky background
    noise_adu: float = 0.0              # robust noise of the background-subtracted frame
    saturated_frac: float = 0.0         # fraction of pixels at or above the saturation level
    error: str | None = None            # French, when the frame could not be measured

    @property
    def ok(self) -> bool:
        return self.error is None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ImageMeasure":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})

    @classmethod
    def failed(cls, error: str) -> "ImageMeasure":
        return cls(error=error)


# =========================================================================== measures


def _gauss2d(p: np.ndarray, xx: np.ndarray, yy: np.ndarray) -> np.ndarray:
    amp, x0, y0, lsa, lsb, theta, bg = p
    sa, sb = math.exp(lsa), math.exp(lsb)
    c, s = math.cos(theta), math.sin(theta)
    dx, dy = xx - x0, yy - y0
    u, v = c * dx + s * dy, -s * dx + c * dy
    return bg + amp * np.exp(-0.5 * ((u / sa) ** 2 + (v / sb) ** 2))


def fit_star(win: np.ndarray) -> tuple[float, float, float] | None:
    """(FWHM px, ellipticity, major-axis angle °) of the star centred in ``win``; ``None`` if the fit fails.

    Elliptical Gaussian plus a constant background, fitted by least squares on the pixels.
    """
    h, w = win.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    border = np.concatenate([win[0], win[-1], win[1:-1, 0], win[1:-1, -1]])
    bg0 = float(np.median(border))
    pos = np.clip(win - bg0, 0, None)
    tot = float(pos.sum())
    if tot <= 0:
        return None
    cx, cy = float((pos * xx).sum() / tot), float((pos * yy).sum() / tot)
    var = float((pos * ((xx - cx) ** 2 + (yy - cy) ** 2)).sum() / tot / 2)
    s0 = min(max(math.sqrt(max(var, 0.25)), 0.6), h / 4)
    p0 = np.array([float(win.max()) - bg0, cx, cy, math.log(s0), math.log(s0), 0.0, bg0])
    try:
        res = optimize.least_squares(lambda p: (_gauss2d(p, xx, yy) - win).ravel(), p0, method="lm",
                                     max_nfev=200)
    except (ValueError, FloatingPointError):   # pragma: no cover (degenerate windows)
        return None
    amp, x0, y0, lsa, lsb, theta, _ = res.x
    sa, sb = math.exp(lsa), math.exp(lsb)
    if not res.success or amp <= 0 or not (0.3 < sa < w / 2 and 0.3 < sb < w / 2):
        return None
    if abs(x0 - (w - 1) / 2) > 2 or abs(y0 - (h - 1) / 2) > 2:
        return None
    major, minor = max(sa, sb), min(sa, sb)
    angle = math.degrees(theta if sa >= sb else theta + math.pi / 2) % 180.0
    return GAUSS_FWHM * math.sqrt(sa * sb), 1.0 - minor / major, angle


def _robust_spread(x: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


def axial_median_deg(angles: Sequence[float]) -> float:
    """Median direction of axes (angles modulo 180°)."""
    a = np.radians(np.asarray(angles, dtype=float) * 2.0)
    mean = math.atan2(float(np.mean(np.sin(a))), float(np.mean(np.cos(a))))
    # Median of the deviations around the mean direction: robust to a few odd stars.
    dev = (a - mean + math.pi) % (2 * math.pi) - math.pi
    out = math.degrees((mean + float(np.median(dev))) / 2.0) % 180.0
    return 0.0 if out >= 180.0 else out      # -1e-15 % 180 == 180.0


def measure_image(img: np.ndarray, s: MeasureSettings) -> ImageMeasure:
    """Measures of one calibrated frame (ADU, float32), see ``ImageMeasure``."""
    data = np.asarray(img, dtype=np.float32)
    finite = np.isfinite(data)
    if not finite.any():
        return ImageMeasure.failed("image sans pixel valide")
    sat_frac = float(np.mean(data[finite] >= s.saturation_adu)) if s.saturation_adu else 0.0
    stars = detect_stars(data, threshold_sigma=s.detect_sigma, max_stars=s.max_stars,
                         saturation=s.saturation_adu)
    base = {"n_stars": stars.n, "n_saturated": stars.n_saturated, "background_adu": stars.background_adu,
            "noise_adu": stars.noise_adu, "saturated_frac": sat_frac}
    if stars.n == 0:
        return ImageMeasure(**base)
    work = np.where(finite, data, np.float32(stars.background_adu))
    r = int(s.window_px)
    h, w = data.shape
    xs, ys = stars.x, stars.y
    fits = []
    for i in range(stars.n):
        if len(fits) >= s.shape_stars:
            break
        x0, y0 = int(round(float(xs[i]))), int(round(float(ys[i])))
        if x0 - r < 0 or y0 - r < 0 or x0 + r >= w or y0 + r >= h:
            continue
        d2 = (xs - xs[i]) ** 2 + (ys - ys[i]) ** 2
        d2[i] = np.inf
        if float(d2.min()) < (r + 2) ** 2:       # a neighbour in the window: profile biased
            continue
        fit = fit_star(work[y0 - r:y0 + r + 1, x0 - r:x0 + r + 1].astype(float))
        if fit is not None:
            fits.append(fit)
    if not fits:
        return ImageMeasure(**base)
    f = np.array(fits)
    return ImageMeasure(**base, n_shape=len(fits), fwhm_px=float(np.median(f[:, 0])),
                        fwhm_spread_px=_robust_spread(f[:, 0]), ellipticity=float(np.median(f[:, 1])),
                        angle_deg=axial_median_deg(f[:, 2]))


# =========================================================================== decisions


@dataclass(frozen=True)
class GroupReference:
    """What each image of a group is compared with."""

    fwhm_px: float | None       # median FWHM of the measured images
    n_stars_best: int           # star count of the best image
    background_adu: float | None  # median background
    ellipticity: float | None = None  # median ellipticity: a whole group of elongated stars is kept (issue #26)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def group_reference(measures: Sequence[ImageMeasure], solved: Sequence[bool] | None = None) -> GroupReference:
    """Median FWHM and background over every measured image; best star count over the solved ones.

    A WCS proves that the detections are stars (they match the catalogue). An unsolved image can
    count thousands of artefacts (fog, high background, trailed stars) and would raise the bar of
    every other image (sept23 / O with the lights of ``removed/``,
    https://github.com/splanquart/varstar-pipeline/issues/27). No solved image: every image counts.
    """
    ok = [m for m in measures if m.ok]
    fwhm = [m.fwhm_px for m in ok if m.fwhm_px is not None]
    flags = list(solved) if solved is not None else [True] * len(measures)
    proven = [m for m, s in zip(measures, flags) if m.ok and s] or ok
    ell = [m.ellipticity for m in ok if m.ellipticity is not None]
    return GroupReference(float(np.median(fwhm)) if fwhm else None, max((m.n_stars for m in proven), default=0),
                          float(np.median([m.background_adu for m in ok])) if ok else None,
                          float(np.median(ell)) if ell else None)


def findings(m: ImageMeasure, ref: GroupReference, q: QualitySettings) -> dict[str, str]:
    """Finding code → French reason, for one image measured against its group."""
    if not m.ok:
        return {"error": f"mesure impossible : {m.error}"}
    out: dict[str, str] = {}
    if m.fwhm_px is None:
        out["no_stars"] = (f"aucune étoile mesurable ({m.n_stars} détectée(s)"
                           + (f", {m.n_saturated} saturée(s)" if m.n_saturated else "") + ")")
    elif ref.fwhm_px and m.fwhm_px > q.fwhm_max_factor * ref.fwhm_px:
        out["fwhm"] = (f"FWHM {m.fwhm_px:.2f} px > {q.fwhm_max_factor:g} × la médiane du groupe "
                       f"({ref.fwhm_px:.2f} px)")
    if ref.n_stars_best and m.n_stars < q.min_star_fraction * ref.n_stars_best:
        out["stars"] = (f"{m.n_stars} étoiles détectées < {100 * q.min_star_fraction:.0f} % de la meilleure "
                        f"image ({ref.n_stars_best})")
    bg_ref = ref.background_adu
    if bg_ref and bg_ref > 0 and m.background_adu > q.background_max_factor * bg_ref:
        out["background"] = (f"fond {m.background_adu:.0f} ADU > {q.background_max_factor:g} × la médiane du "
                             f"groupe ({ref.background_adu:.0f} ADU)")
    if m.saturated_frac > q.saturated_frac_max:
        out["saturation"] = (f"{100 * m.saturated_frac:.3f} % de pixels saturés "
                             f"(> {100 * q.saturated_frac_max:.3f} %)")
    if m.ellipticity is not None and m.ellipticity > q.ellipticity_max:
        axis = f" (axe à {m.angle_deg:.0f}°)" if m.angle_deg is not None else ""
        e_ref = ref.ellipticity
        if e_ref is None or m.ellipticity > e_ref + q.ellipticity_max_excess:
            out["elongation"] = (f"étoiles allongées : ellipticité {m.ellipticity:.2f} > {q.ellipticity_max:g}"
                                 + (f", médiane du groupe {e_ref:.2f}" if e_ref is not None else "") + axis)
        else:
            # The whole group is elongated (tracking drift over the night, sept12 in 2021): the apertures
            # follow the FWHM and the zero point of each frame absorbs the loss; kept (issue #26).
            out["elongated_group"] = (f"étoiles allongées dans tout le groupe : ellipticité {m.ellipticity:.2f}, "
                                      f"médiane du groupe {e_ref:.2f}{axis}")
    return out


def judge_image(m: ImageMeasure, solved: bool, ref: GroupReference, q: QualitySettings) -> dict[str, Any]:
    """Status of one image: ``ok``, ``rejected`` (with the reasons) or ``unsolved`` (no WCS, A1)."""
    found = findings(m, ref, q)
    rejecting = [c for c in found if c in ALWAYS_REJECTED or c in q.reject_on]
    if not solved:
        status = "unsolved"
    else:
        status = "rejected" if rejecting else "ok"
    return {"status": status, "findings": sorted(found), "rejected_by": sorted(rejecting),
            "reasons": [found[c] for c in sorted(found)]}


def judge_group(images: Mapping[str, Mapping[str, Any]], q: QualitySettings) -> dict[str, Any]:
    """``images``: raw path → {``measure`` (``ImageMeasure``), ``solved``, …}; returns the judged group.

    The median FWHM and background are taken over every measured image, WCS or not: an image the
    astrometry could not solve is often the worst one, it must not lower the bar of the others.
    The best star count is taken over the solved images only (see ``group_reference``).
    """
    ref = group_reference([i["measure"] for i in images.values()], [bool(i.get("solved")) for i in images.values()])
    rows: dict[str, dict[str, Any]] = {}
    for raw, i in images.items():
        m: ImageMeasure = i["measure"]
        scale = i.get("scale_arcsec")
        rows[raw] = {**{k: v for k, v in i.items() if k != "measure"}, **m.to_dict(),
                     "fwhm_arcsec": m.fwhm_px * scale if m.fwhm_px is not None and scale else None,
                     **judge_image(m, bool(i.get("solved")), ref, q)}
    statuses = [r["status"] for r in rows.values()]
    return {"reference": ref.to_dict(), "reject_on": list(q.reject_on), "images": rows,
            "n": len(rows), "n_ok": statuses.count("ok"), "n_rejected": statuses.count("rejected"),
            "n_unsolved": statuses.count("unsolved")}


def with_trails(judged: Mapping[str, Any], searches: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The judged group with the trail search of each image (raw path → ``TrailSearch.to_dict()``; ``None``
    for the images not searched) and the counts of crossed images and trails."""
    rows = {raw: {**r, "trail_search": searches.get(raw)} for raw, r in judged["images"].items()}
    return {**judged, "images": rows, "n_trail_images": sum(1 for r in rows.values() if trail_count(r)),
            "n_trails": sum(trail_count(r) for r in rows.values())}


def trail_count(row: Mapping[str, Any]) -> int:
    """Trails found on a judged image (``trail_search`` of the quality step, issue #29)."""
    return len((row.get("trail_search") or {}).get("trails") or [])


def group_summary(key: str, label: str, judged: Mapping[str, Any]) -> dict[str, Any]:
    """Table row of a judged group (qa.md)."""
    rows = list(judged["images"].values())
    ok = [r for r in rows if r["status"] == "ok"]

    def med(field: str, among: list[dict[str, Any]] = ok) -> float | None:
        vals = [r[field] for r in among if r.get(field) is not None]
        return float(np.median(vals)) if vals else None

    return {"group": key, "label": label, "n": judged["n"], "n_ok": judged["n_ok"],
            "n_rejected": judged["n_rejected"], "n_unsolved": judged["n_unsolved"],
            "n_trail_images": judged.get("n_trail_images", 0),
            "fwhm_median_px": med("fwhm_px"), "fwhm_median_arcsec": med("fwhm_arcsec"),
            "ellipticity_median": med("ellipticity"), "background_median_adu": med("background_adu"),
            "n_stars_median": med("n_stars"), "n_stars_best": judged["reference"]["n_stars_best"]}


__all__ = ["ALWAYS_REJECTED", "CRITERIA", "QUALITY_VERSION", "GroupReference", "ImageMeasure", "MeasureSettings",
           "axial_median_deg", "findings", "fit_star", "group_reference", "group_summary", "judge_group",
           "judge_image", "measure_image", "trail_count", "with_trails"]
