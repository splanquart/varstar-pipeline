"""Reference catalogue of the field (SPEC §4.6), pure: epoch, coverage, contaminating neighbours.

The forced photometry measures every star of this catalogue on every image where it falls. Here:

- the field is the **union** of the images kept by the quality step: a star is kept when at
  least one of them covers it, and ``n_images`` tells how many (DECISIONS D20);
- positions are moved from the Gaia epoch (2016.0) to the mean date of those images with the
  proper motions (linear, on the sphere's tangent: < 1 mas over a few years);
- a star is **contaminated** when another Gaia star brighter than G + ``contamination_delta_mag``
  falls within 2 aperture radii or in the sky annulus. Radii scale with the FWHM: the catalogue
  flags with the median FWHM of the kept images and lists every neighbour, so that the
  photometry can decide again image by image (``is_contaminating``).

Nothing here reads a file: the use case gives the stars, the WCS and the FWHM.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from scipy.spatial import cKDTree

from .astrometry import CatalogStars, WcsSolution, angular_sep_arcsec
from .settings import CatalogSettings, PhotometrySettings

CATALOG_VERSION = 1
GAIA_EPOCH = 2016.0                 # reference epoch of the Gaia DR3 positions (Julian year)
MAS_PER_DEG = 3.6e6

STAR_COLUMNS = ("source_id", "ra", "dec", "g", "bp_rp", "pmra", "pmdec", "n_images", "contaminated",
                "contamination_zone", "n_neighbors", "nearest_neighbor_arcsec", "nearest_neighbor_dmag")
NEIGHBOR_COLUMNS = ("source_id", "neighbor_id", "sep_arcsec", "dmag")


# =========================================================================== epoch


def julian_year(t: dt.datetime) -> float:
    """Julian epoch of a UTC date (J2000.0 = 2000-01-01 12:00 TT; the TT−UTC minute is negligible here)."""
    if t.tzinfo is not None:
        t = t.astimezone(dt.timezone.utc).replace(tzinfo=None)
    days = (t - dt.datetime(2000, 1, 1, 12)).total_seconds() / 86400.0
    return 2000.0 + days / 365.25


def mean_epoch(times: Iterable[dt.datetime]) -> float:
    """Mean Julian epoch of the observations (``ValueError`` when there is none)."""
    years = [julian_year(t) for t in times]
    if not years:
        raise ValueError("aucune date d'observation")
    return float(np.mean(years))


def propagate(stars: CatalogStars, epoch: float, from_epoch: float = GAIA_EPOCH) -> tuple[np.ndarray, np.ndarray]:
    """(ra, dec) at ``epoch``: Gaia positions moved by their proper motion (none or NaN → not moved).

    ``pmra`` is μα* (it includes cos δ), as in Gaia. Linear motion is enough for a few years and
    stars away from the poles (|δ| < 89°).
    """
    dt_yr = epoch - from_epoch
    zeros = np.zeros(stars.n)
    pmra = zeros if stars.pmra is None else np.nan_to_num(np.asarray(stars.pmra, float), nan=0.0)
    pmdec = zeros if stars.pmdec is None else np.nan_to_num(np.asarray(stars.pmdec, float), nan=0.0)
    dec = stars.dec + pmdec * dt_yr / MAS_PER_DEG
    ra = (stars.ra + pmra * dt_yr / MAS_PER_DEG / np.cos(np.radians(stars.dec))) % 360.0
    return ra, dec


def at_epoch(stars: CatalogStars, epoch: float, from_epoch: float = GAIA_EPOCH) -> CatalogStars:
    """Same stars, positions moved to ``epoch`` (the proper motions are kept, for a later move)."""
    if stars.n == 0 or epoch == from_epoch:
        return stars
    ra, dec = propagate(stars, epoch, from_epoch)
    return replace(stars, ra=ra, dec=dec)


# =========================================================================== field


@dataclass(frozen=True)
class Footprint:
    """One image kept for the photometry: its WCS and its size (pixels)."""

    wcs: WcsSolution
    width: int
    height: int

    def contains(self, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
        """Stars whose centre falls on the image (pixel centres 0…width−1, half a pixel of border)."""
        ra, dec = np.asarray(ra, float), np.asarray(dec, float)
        out = np.zeros(ra.shape, dtype=bool)
        # Only the stars near the image are projected: the SIP inversion diverges far outside.
        cra, cdec = self.wcs.pixel_to_world((self.width - 1) / 2, (self.height - 1) / 2)
        near = angular_sep_arcsec(ra, dec, float(cra), float(cdec)) / 3600 <= 1.2 * self.half_diagonal_deg
        if near.any():
            x, y = self.wcs.world_to_pixel(ra[near], dec[near])
            out[near] = (x >= -0.5) & (x < self.width - 0.5) & (y >= -0.5) & (y < self.height - 0.5)
        return out

    @property
    def half_diagonal_deg(self) -> float:
        return 0.5 * math.hypot(self.width, self.height) * self.wcs.scale_arcsec / 3600

    def corners(self) -> tuple[np.ndarray, np.ndarray]:
        x = np.array([-0.5, self.width - 0.5, self.width - 0.5, -0.5])
        y = np.array([-0.5, -0.5, self.height - 0.5, self.height - 0.5])
        return self.wcs.pixel_to_world(x, y)


def coverage(ra: np.ndarray, dec: np.ndarray, footprints: Sequence[Footprint]) -> np.ndarray:
    """Number of images covering each star."""
    n = np.zeros(np.asarray(ra).shape, dtype=int)
    for fp in footprints:
        n += fp.contains(ra, dec)
    return n


def field_cone(footprints: Sequence[Footprint], margin_deg: float = 0.0) -> tuple[float, float, float]:
    """(ra, dec, radius) of a cone holding every image corner plus ``margin_deg``, radius rounded up to 0.01°."""
    if not footprints:
        raise ValueError("aucune image")
    ras, decs = [], []
    for fp in footprints:
        r, d = fp.corners()
        ras.extend(np.asarray(r, float))
        decs.extend(np.asarray(d, float))
    ra_r, dec_r = np.radians(ras), np.radians(decs)
    vec = np.column_stack([np.cos(dec_r) * np.cos(ra_r), np.cos(dec_r) * np.sin(ra_r), np.sin(dec_r)]).mean(axis=0)
    ra0 = math.degrees(math.atan2(vec[1], vec[0])) % 360.0
    dec0 = math.degrees(math.atan2(vec[2], math.hypot(vec[0], vec[1])))
    ra0, dec0 = round(ra0, 4), round(dec0, 4)
    spread = float(np.max(angular_sep_arcsec(ras, decs, ra0, dec0))) / 3600
    return ra0, dec0, math.ceil((spread + margin_deg) * 100) / 100


# =========================================================================== contamination


@dataclass(frozen=True)
class Radii:
    """Photometric radii (arcsec) for one FWHM: aperture, sky annulus."""

    aperture: float
    annulus_in: float
    annulus_out: float

    @classmethod
    def of(cls, fwhm_arcsec: float, p: PhotometrySettings) -> "Radii":
        return cls(p.k_aperture * fwhm_arcsec, p.annulus_in * fwhm_arcsec, p.annulus_out * fwhm_arcsec)

    @property
    def reach(self) -> float:
        """Farthest separation that can contaminate."""
        return max(2 * self.aperture, self.annulus_out)


def is_contaminating(sep_arcsec: np.ndarray | float, radii: Radii) -> np.ndarray:
    """A neighbour (already bright enough) contaminates within 2 aperture radii or in the sky annulus."""
    sep = np.asarray(sep_arcsec, float)
    return (sep < 2 * radii.aperture) | ((sep >= radii.annulus_in) & (sep <= radii.annulus_out))


def contamination_zone(sep_arcsec: np.ndarray | float, radii: Radii) -> np.ndarray:
    """Where a (bright enough) neighbour falls: ``aperture`` (< 2 radii), ``annulus``, or empty."""
    sep = np.asarray(sep_arcsec, float)
    return np.where(sep < 2 * radii.aperture, "aperture",
                    np.where((sep >= radii.annulus_in) & (sep <= radii.annulus_out), "annulus", ""))


def neighbor_pairs(targets: np.ndarray, pool: CatalogStars, ra: np.ndarray, dec: np.ndarray,
                   delta_mag: float, reach_arcsec: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Pairs (target index, neighbour index, separation ″) into ``pool``: every other star within
    ``reach_arcsec`` of a target and brighter than its G + ``delta_mag``. ``ra``/``dec``: pool
    positions at the observation epoch; ``targets``: pool indices."""
    if targets.size == 0 or pool.n < 2 or reach_arcsec <= 0:
        empty = np.empty(0, dtype=int)
        return empty, empty, np.empty(0)
    r, d = np.radians(ra), np.radians(dec)
    xyz = np.column_stack([np.cos(d) * np.cos(r), np.cos(d) * np.sin(r), np.sin(d)])
    chord = 2 * math.sin(math.radians(reach_arcsec / 3600) / 2)
    tree = cKDTree(xyz)
    ti, ni = [], []
    for t, near in zip(targets, tree.query_ball_point(xyz[targets], chord)):
        for j in near:
            if j != t and pool.mag[j] < pool.mag[t] + delta_mag:
                ti.append(t)
                ni.append(j)
    ti_a, ni_a = np.array(ti, dtype=int), np.array(ni, dtype=int)
    sep = angular_sep_arcsec(ra[ti_a], dec[ti_a], ra[ni_a], dec[ni_a]) if ti else np.empty(0)
    keep = sep <= reach_arcsec        # the chord test is exact up to rounding
    order = np.lexsort((sep[keep], ti_a[keep]))
    return ti_a[keep][order], ni_a[keep][order], np.asarray(sep[keep], float)[order]


# =========================================================================== the catalogue


@dataclass(frozen=True)
class ReferenceCatalog:
    """The stars to measure (brightest first) and their neighbours."""

    stars: list[dict[str, Any]]            # rows of STAR_COLUMNS
    neighbors: list[dict[str, Any]]        # rows of NEIGHBOR_COLUMNS
    summary: dict[str, Any]


def _id(pool: CatalogStars, i: int) -> str:
    return pool.ids[i] if pool.ids else f"#{i}"


def _num(a: np.ndarray | None, i: int, ndigits: int) -> float | None:
    if a is None or not math.isfinite(float(a[i])):
        return None
    return round(float(a[i]), ndigits)


def build_catalog(pool: CatalogStars, footprints: Sequence[Footprint], epoch: float, fwhm_arcsec: Sequence[float],
                  c: CatalogSettings, p: PhotometrySettings) -> ReferenceCatalog:
    """Reference catalogue from the Gaia stars of the field ``pool`` (down to G + Δmag).

    - targets: G < ``mag_limit_g`` and covered by at least one image of ``footprints``;
    - flag ``contaminated`` with the median FWHM of the kept images (``fwhm_arcsec``);
    - neighbours listed up to the reach of the largest FWHM, so that every image can be judged.
    """
    if not footprints:
        raise ValueError("aucune image")
    fwhm = [float(f) for f in fwhm_arcsec if f is not None and math.isfinite(float(f)) and f > 0]
    if not fwhm:
        raise ValueError("aucune FWHM mesurée")
    ref_radii = Radii.of(float(np.median(fwhm)), p)
    max_radii = Radii.of(max(fwhm), p)
    ra, dec = propagate(pool, epoch)
    bright = np.nonzero(pool.mag < c.mag_limit_g)[0]
    n_img = np.zeros(pool.n, dtype=int)
    n_img[bright] = coverage(ra[bright], dec[bright], footprints)
    targets = bright[n_img[bright] > 0]
    targets = targets[np.argsort(pool.mag[targets], kind="stable")]
    ti, ni, sep = neighbor_pairs(targets, pool, ra, dec, c.contamination_delta_mag, max_radii.reach)
    counted = is_contaminating(sep, ref_radii)
    zones = contamination_zone(sep, ref_radii)

    by_target: dict[int, list[int]] = {}
    for k, t in enumerate(ti):
        by_target.setdefault(int(t), []).append(k)
    stars, neighbors = [], []
    for t in targets:
        t = int(t)
        ks = by_target.get(t, [])
        hits = [k for k in ks if counted[k]]
        nearest = min(hits, key=lambda k: sep[k]) if hits else None
        # The aperture zone wins: a neighbour in the aperture biases the flux, in the annulus only the sky.
        zone = "aperture" if any(zones[k] == "aperture" for k in hits) else ("annulus" if hits else None)
        stars.append({
            "source_id": _id(pool, t), "ra": round(float(ra[t]), 8), "dec": round(float(dec[t]), 8),
            "g": round(float(pool.mag[t]), 4), "bp_rp": _num(pool.bp_rp, t, 4), "pmra": _num(pool.pmra, t, 4),
            "pmdec": _num(pool.pmdec, t, 4), "n_images": int(n_img[t]), "contaminated": bool(hits),
            "contamination_zone": zone,
            "n_neighbors": len(hits),
            "nearest_neighbor_arcsec": round(float(sep[nearest]), 3) if nearest is not None else None,
            "nearest_neighbor_dmag": (round(float(pool.mag[ni[nearest]] - pool.mag[t]), 4)
                                      if nearest is not None else None)})
        for k in ks:
            neighbors.append({"source_id": _id(pool, t), "neighbor_id": _id(pool, int(ni[k])),
                              "sep_arcsec": round(float(sep[k]), 3),
                              "dmag": round(float(pool.mag[ni[k]] - pool.mag[t]), 4)})
    n = len(stars)
    n_cont = sum(1 for s in stars if s["contaminated"])
    n_cont_ap = sum(1 for s in stars if s["contamination_zone"] == "aperture")
    full = sum(1 for s in stars if s["n_images"] == len(footprints))
    summary = {
        "version": CATALOG_VERSION, "epoch": round(epoch, 4), "n_images": len(footprints), "n_stars": n,
        "n_contaminated": n_cont, "n_contaminated_aperture": n_cont_ap, "n_contaminated_annulus": n_cont - n_cont_ap,
        "n_in_every_image": full, "n_pool": pool.n,
        "mag_limit_g": c.mag_limit_g, "contamination_delta_mag": c.contamination_delta_mag,
        "fwhm_median_arcsec": round(float(np.median(fwhm)), 3), "fwhm_max_arcsec": round(max(fwhm), 3),
        "radii_arcsec": {"aperture": round(ref_radii.aperture, 3), "annulus_in": round(ref_radii.annulus_in, 3),
                         "annulus_out": round(ref_radii.annulus_out, 3)},
        "neighbor_reach_arcsec": round(max_radii.reach, 3), "n_neighbor_pairs": len(neighbors),
        "with_proper_motion": pool.pmra is not None and pool.pmdec is not None,
        "magnitudes": magnitude_histogram([s["g"] for s in stars], [s["contaminated"] for s in stars])}
    return ReferenceCatalog(stars, neighbors, summary)


def magnitude_histogram(g: Sequence[float], contaminated: Sequence[bool], step: float = 1.0) -> list[dict[str, Any]]:
    """Number of stars (and contaminated stars) per G bin of ``step`` mag."""
    if not g:
        return []
    lo = math.floor(min(g) / step) * step
    hi = math.floor(max(g) / step) * step
    out = []
    edge = lo
    while edge <= hi + 1e-9:
        idx = [i for i, v in enumerate(g) if edge <= v < edge + step]
        out.append({"g_min": round(edge, 3), "g_max": round(edge + step, 3), "n": len(idx),
                    "n_contaminated": sum(1 for i in idx if contaminated[i])})
        edge += step
    return out


def contaminated_in_image(neighbors: Iterable[Mapping[str, Any]], fwhm_arcsec: float,
                          p: PhotometrySettings) -> set[str]:
    """Stars contaminated for an image of FWHM ``fwhm_arcsec`` (for the photometry, one image at a time).

    ``neighbors``: rows of ``catalog/neighbors.csv`` (``source_id``, ``sep_arcsec``; strings accepted).
    """
    radii = Radii.of(fwhm_arcsec, p)
    return {str(r["source_id"]) for r in neighbors
            if bool(is_contaminating(float(r["sep_arcsec"]), radii))}


__all__ = ["CATALOG_VERSION", "GAIA_EPOCH", "NEIGHBOR_COLUMNS", "STAR_COLUMNS", "Footprint", "Radii",
           "ReferenceCatalog", "build_catalog", "contaminated_in_image", "contamination_zone", "coverage", "field_cone",
           "is_contaminating", "julian_year", "magnitude_histogram", "mean_epoch", "neighbor_pairs", "propagate"]
