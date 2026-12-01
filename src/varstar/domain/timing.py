"""Time of the measures (SPEC §4.7): mid-exposure in JD (UTC) and BJD_TDB, pure.

The solar-system part (UTC → TDB, barycentric position of the observer) comes from a
``BarycentricClock`` adapter, once per frame. The light travel time towards each star is then a dot
product (Rømer delay, as astropy's ``Time.light_travel_time``):

    BJD_TDB = JD_TDB(mid-exposure) + (r_obs · n̂_star) / c

with ``r_obs`` the barycentric position of the observer (ICRS axes, in light-seconds) and ``n̂_star``
the unit vector towards the star (ICRS, at the epoch of the observations). Over the 4° × 2.7° field of
the reference data, the delay changes by up to 20 s between the centre and a corner: it is computed for
each star (DECISIONS D22).

Site (issue #21): the ``SITELAT``/``SITELONG``/``SITEELEV`` keywords of the frame, else
``site.lat``/``site.lon``/``site.elev`` of the configuration, else the geocentre (error ≤ R⊕/c ≈ 21 ms).
The source is always reported (``Site.source``), never chosen silently.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass

import numpy as np

TIME_VERSION = 1
SECONDS_PER_DAY = 86400.0
JD_J2000 = 2451545.0
J2000_UTC = dt.datetime(2000, 1, 1, 12, 0, 0)
EARTH_RADIUS_KM = 6371.0
GEOCENTRE_MAX_ERROR_MS = 6378.137 / 299792.458 * 1000   # equatorial radius / c ≈ 21.3 ms

HEADER, CONFIG, GEOCENTRE = "header", "config", "geocenter"
SITE_SOURCES = (HEADER, CONFIG, GEOCENTRE)


@dataclass(frozen=True)
class Site:
    """Observing site (geodetic WGS84, longitude east-positive, elevation in metres)."""

    lat: float | None
    lon: float | None
    elev: float
    source: str                             # header | config | geocenter

    @classmethod
    def geocentre(cls) -> "Site":
        return cls(None, None, 0.0, GEOCENTRE)

    @property
    def is_geocentre(self) -> bool:
        return self.lat is None or self.lon is None

    def to_dict(self) -> dict[str, object]:
        return {"lat": self.lat, "lon": self.lon, "elev": self.elev, "source": self.source}


@dataclass(frozen=True)
class Epoch:
    """One instant at one site: what a ``BarycentricClock`` needs. ``utc`` is a naive UTC datetime."""

    utc: dt.datetime
    site: Site


@dataclass(frozen=True)
class ObserverState:
    """What a ``BarycentricClock`` returns for an ``Epoch``.

    ``jd_tdb``: the same instant in the TDB scale; ``position_ls``: barycentric position of the
    observer (ICRS axes), in light-seconds.
    """

    jd_tdb: float
    position_ls: tuple[float, float, float]


def site_problem(lat: float | None, lon: float | None) -> str | None:
    """Why a (lat, lon) pair from a header cannot be used (French), or None."""
    if lat is None or lon is None:
        return "SITELAT/SITELONG absents"
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return "SITELAT/SITELONG non numériques"
    if not -90.0 <= lat <= 90.0:
        return f"SITELAT = {lat:g} hors de [−90, 90]"
    if not -180.0 <= lon <= 360.0:
        return f"SITELONG = {lon:g} hors de [−180, 360]"
    if lat == 0.0 and lon == 0.0:
        return "SITELAT = SITELONG = 0 (valeur par défaut du logiciel ?)"
    return None


def frame_site(lat: float | None, lon: float | None, elev: float | None,
               config: tuple[float | None, float | None, float]) -> Site:
    """The site used for one frame: header, else configuration, else geocentre."""
    if site_problem(lat, lon) is None:
        e = elev if elev is not None and math.isfinite(elev) else 0.0
        return Site(float(lat), float(lon), float(e), HEADER)   # type: ignore[arg-type]
    clat, clon, celev = config
    if clat is not None and clon is not None:
        return Site(float(clat), float(clon), float(celev), CONFIG)
    return Site.geocentre()


def distance_km(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    """Distance between two sites (lat, lon, elev m): great circle on a sphere, plus the height difference."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    ground = 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))
    return math.hypot(ground, (a[2] - b[2]) / 1000)


def mid_exposure(date_obs: dt.datetime | None, exptime: float | None) -> dt.datetime | None:
    """``DATE-OBS`` (start of the exposure, N.I.N.A.) + ``EXPTIME``/2; None when one is missing."""
    if date_obs is None or exptime is None or not math.isfinite(exptime):
        return None
    if date_obs.tzinfo is not None:
        date_obs = date_obs.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return date_obs + dt.timedelta(seconds=exptime / 2)


def julian_date(utc: dt.datetime) -> float:
    """Julian date of a naive UTC datetime (calendar conversion, the UTC scale is kept)."""
    if utc.tzinfo is not None:
        utc = utc.astimezone(dt.timezone.utc).replace(tzinfo=None)
    delta = utc - J2000_UTC
    return JD_J2000 + delta.days + (delta.seconds + delta.microseconds / 1e6) / SECONDS_PER_DAY


def unit_vectors(ra_deg: np.ndarray, dec_deg: np.ndarray) -> np.ndarray:
    """(n, 3) unit vectors (ICRS) towards (ra, dec) in degrees."""
    ra, dec = np.radians(np.asarray(ra_deg, float)), np.radians(np.asarray(dec_deg, float))
    cd = np.cos(dec)
    return np.column_stack([cd * np.cos(ra), cd * np.sin(ra), np.sin(dec)])


def light_travel_time_s(state: ObserverState, ra_deg: np.ndarray, dec_deg: np.ndarray) -> np.ndarray:
    """Rømer delay (s) of each star: positive when the observer is closer to the star than the barycentre."""
    return unit_vectors(ra_deg, dec_deg) @ np.asarray(state.position_ls, float)


def bjd_tdb(state: ObserverState, ra_deg: np.ndarray, dec_deg: np.ndarray) -> np.ndarray:
    """BJD_TDB of each star for one frame (float64 days, resolution ≈ 40 µs)."""
    return state.jd_tdb + light_travel_time_s(state, ra_deg, dec_deg) / SECONDS_PER_DAY
