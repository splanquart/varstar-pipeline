"""``BarycentricClock`` with astropy: UTC → TDB and barycentric position of the observer (issue #21).

Same computation as ``astropy.time.Time.light_travel_time`` (site ITRS → GCRS → ICRS, « builtin » ERFA
ephemeris), but the position vector is returned once per frame; the domain then projects it on each star
(``varstar.domain.timing``). Offline: no IERS download, the tables shipped with astropy are used (an
error on UT1 − UTC of 1 s moves the site by < 0.5 km, i.e. < 2 µs on the BJD).
"""

from __future__ import annotations

from typing import Sequence

import astropy
import astropy.units as u
import numpy as np
from astropy.coordinates import GCRS, ICRS, EarthLocation, solar_system_ephemeris
from astropy.time import Time
from astropy.utils import iers

from ..domain.timing import Epoch, ObserverState

EPHEMERIS = "builtin"
LIGHT_SECOND_M = 299792458.0


class AstropyClock:
    def name(self) -> str:
        return f"astropy {astropy.__version__}, éphéméride {EPHEMERIS}, IERS hors ligne"

    def observe(self, epochs: Sequence[Epoch]) -> list[ObserverState]:
        if not epochs:
            return []
        with iers.conf.set_temp("auto_download", False), iers.conf.set_temp("iers_degraded_accuracy", "warn"):
            t = Time([e.utc.isoformat(timespec="microseconds") for e in epochs], format="isot", scale="utc")
            geo = np.array([e.site.is_geocentre for e in epochs])
            lat = np.array([0.0 if g else e.site.lat for e, g in zip(epochs, geo)])
            lon = np.array([0.0 if g else e.site.lon for e, g in zip(epochs, geo)])
            elev = np.array([0.0 if g else e.site.elev for e, g in zip(epochs, geo)])
            loc = EarthLocation.from_geodetic(lon * u.deg, lat * u.deg, elev * u.m)
            x, y, z = (np.where(geo, 0.0, c.to_value(u.m)) for c in (loc.x, loc.y, loc.z))
            loc = EarthLocation.from_geocentric(x, y, z, unit=u.m)
            with solar_system_ephemeris.set(EPHEMERIS):
                bary = loc.get_itrs(obstime=t).transform_to(GCRS(obstime=t)).transform_to(ICRS())
            pos = bary.cartesian.xyz.to_value(u.m).T / LIGHT_SECOND_M
            tdb = t.tdb
            jd_tdb = tdb.jd1 + tdb.jd2
        return [ObserverState(float(j), (float(p[0]), float(p[1]), float(p[2]))) for j, p in zip(jd_tdb, pos)]
