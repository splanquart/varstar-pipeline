"""``VariableCatalog`` adapters: AAVSO VSX through the VizieR servers (``B/vsx/vsx``, cached on disk), or a local
CSV file.

On 01/12/2026 and 05/12/2026, the AAVSO VSX API answered 403, VizieR in Strasbourg 404 and TAPVizieR timed out;
the Harvard mirror of VizieR answered. The servers of ``catalog.vsx_urls`` are tried in order, through the
plain ASU interface (tab-separated text), the simplest one VizieR offers. Like Gaia, a field is downloaded
once into the shared library (``<library>/catalogs``), then reused by every run.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import logging
import math
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import requests

from ..domain.astrometry import angular_sep_arcsec
from ..domain.calibration import PipelineError
from ..domain.vsx import VsxStars
from .star_catalog import atomic_write

log = logging.getLogger("varstar")

CACHE_VERSION = 1
TABLE = "B/vsx/vsx"
# VizieR column → our column (catalog/vsx.csv and the cache CSV)
VIZIER_COLUMNS = {"OID": "vsx_oid", "Name": "vsx_name", "RAJ2000": "ra", "DEJ2000": "dec", "Type": "vsx_type",
                  "max": "vsx_max", "n_max": "vsx_band", "f_min": "vsx_min_is_amplitude", "min": "vsx_min",
                  "n_min": "vsx_min_band", "Period": "vsx_period"}
CSV_COLUMNS = ("vsx_oid", "vsx_name", "ra", "dec", "vsx_type", "vsx_max", "vsx_band", "vsx_min", "vsx_min_band",
               "vsx_min_is_amplitude", "vsx_period")


def parse_asu_tsv(text: str) -> list[dict[str, str]]:
    """Rows of a VizieR ASU tab-separated answer, with our column names (``VIZIER_COLUMNS``).

    ``ValueError`` (French message) when the answer is a VizieR error, or not an ASU table at all
    (an HTML page). A table without any row (empty cone) gives an empty list."""
    lines = text.splitlines()
    for line in lines:
        if line.startswith("#INFO") and "Error=" in line:
            raise ValueError("erreur VizieR : " + line.split("Error=", 1)[1].strip()[:160])
    if not any(line.startswith("#Table") for line in lines):
        raise ValueError("réponse inattendue (pas une table VizieR : page de maintenance ?)")
    data = [line for line in lines if line.strip() and not line.startswith("#")]
    if not data:
        return []
    header = [h.strip() for h in data[0].split("\t")]
    missing = [c for c in ("Name", "RAJ2000", "DEJ2000") if c not in header]
    if missing:
        raise ValueError(f"colonnes VizieR manquantes : {', '.join(missing)}")
    rows = []
    for line in data[3:]:                                 # header, units, dashes
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) != len(header):
            raise ValueError(f"ligne VizieR illisible : {line[:80]!r}")
        row = dict(zip(header, cells))
        rows.append({ours: row.get(theirs, "") for theirs, ours in VIZIER_COLUMNS.items()})
    for r in rows:
        r["vsx_min_is_amplitude"] = "true" if r["vsx_min_is_amplitude"] else "false"
    return rows


def rows_to_csv(rows: Sequence[Mapping[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_COLUMNS, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: "" if r.get(c) is None else r.get(c) for c in CSV_COLUMNS})
    return buf.getvalue()


def parse_csv(text: str, source: str = "") -> VsxStars:
    """Known variables of a CSV file with the columns of ``CSV_COLUMNS`` (``vsx_name``, ``ra`` and ``dec``
    required). Rows without a readable position are dropped; ``ValueError`` without the required columns."""
    reader = csv.DictReader(io.StringIO(text))
    names = set(reader.fieldnames or [])
    missing = [c for c in ("vsx_name", "ra", "dec") if c not in names]
    if missing:
        raise ValueError(f"colonnes attendues : {', '.join(missing)}")
    return VsxStars.from_rows(list(reader), source)


def _cone(stars: VsxStars, ra: float, dec: float, radius_deg: float, source: str) -> VsxStars:
    keep = angular_sep_arcsec(stars.ra, stars.dec, ra, dec) / 3600 <= radius_deg
    return stars.select(keep, source)


class CsvVariableCatalog:
    """Known variables from a local CSV file (tests, offline use, a VSX export)."""

    def __init__(self, path: Path):
        self.path = Path(path).expanduser()

    def describe(self) -> str:
        return f"fichier {self.path.name}"

    def cone(self, ra: float, dec: float, radius_deg: float) -> VsxStars:
        try:
            stars = parse_csv(self.path.read_text(encoding="utf-8"), self.describe())
        except (OSError, ValueError) as exc:
            raise PipelineError(f"liste de variables connues {self.path} illisible : {exc}") from None
        return _cone(stars, ra, dec, radius_deg, self.describe())


class VizierVsxCatalog:
    """VSX on the VizieR servers ``urls`` (tried in order), cached in ``cache_dir``.

    ``fetch(url, ra, dec, radius_deg)`` returns the text of the ASU answer; it is injectable so that the
    tests need no network."""

    def __init__(self, cache_dir: Path, urls: Sequence[str], timeout_s: float = 120.0,
                 fetch: Callable[[str, float, float, float], str] | None = None, pad_deg: float = 0.1):
        self.cache_dir = Path(cache_dir).expanduser()
        self.urls = list(urls)
        self.timeout_s = timeout_s
        self.pad_deg = pad_deg
        self._fetch = fetch or self._http

    def describe(self) -> str:
        return f"VSX (VizieR {TABLE})"

    # ------------------------------------------------------------------ cache

    @staticmethod
    def _meta(path: Path) -> dict[str, Any] | None:
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(meta, dict) or meta.get("version") != CACHE_VERSION:
            return None
        try:
            out = {k: float(meta[k]) for k in ("ra", "dec", "radius_deg")}
        except (KeyError, TypeError, ValueError):
            return None
        if not all(math.isfinite(v) for v in out.values()):
            return None
        return {**out, "service": str(meta.get("service", "?")), "date": str(meta.get("date", "?"))}

    def _cached(self, ra: float, dec: float, radius_deg: float) -> VsxStars | None:
        """A cached cone containing the requested one; unreadable entries are skipped (downloaded again)."""
        if not self.cache_dir.exists():
            return None
        for meta_path in sorted(self.cache_dir.glob("vsx_*.json")):
            meta = self._meta(meta_path)
            if meta is None:
                log.warning("Cache VSX : entrée %s illisible, ignorée", meta_path.name)
                continue
            sep = float(angular_sep_arcsec(meta["ra"], meta["dec"], ra, dec)) / 3600
            if sep + radius_deg > meta["radius_deg"] + 1e-6:
                continue
            csv_path = meta_path.with_suffix(".csv")
            try:
                stars = parse_csv(csv_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                log.warning("Cache VSX : %s illisible (%s), ignoré", csv_path.name, exc)
                continue
            log.info("Variables connues VSX en cache : %s (téléchargées le %s)", csv_path.name, meta["date"])
            return _cone(stars, ra, dec, radius_deg, f"VSX (cache du {meta['date']}, {meta['service']})")
        return None

    def _store(self, text: str, ra: float, dec: float, radius_deg: float, service: str) -> None:
        """Cache a downloaded cone (CSV first, then the metadata, both atomic); a failure is only logged."""
        key = hashlib.sha256(f"{ra:.4f}|{dec:.4f}|{radius_deg:.3f}".encode()).hexdigest()[:12]
        base = self.cache_dir / f"vsx_{key}"
        meta = {"version": CACHE_VERSION, "ra": ra, "dec": dec, "radius_deg": radius_deg, "service": service,
                "date": dt.date.today().isoformat(), "table": TABLE}
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            atomic_write(base.with_suffix(".csv"), text)
            atomic_write(base.with_suffix(".json"), json.dumps(meta, indent=2))
        except OSError as exc:
            log.warning("Cache VSX : écriture impossible dans %s (%s) — liste utilisée sans cache", self.cache_dir, exc)

    # ------------------------------------------------------------------ network

    def _http(self, url: str, ra: float, dec: float, radius_deg: float) -> str:
        params = {"-source": TABLE, "-c": f"{ra:.6f} {dec:+.6f}", "-c.rd": f"{radius_deg:.4f}",
                  "-out.max": "unlimited", "-out": ",".join(VIZIER_COLUMNS)}
        r = requests.get(url.rstrip("/") + "/viz-bin/asu-tsv", params=params, timeout=self.timeout_s,
                         headers={"User-Agent": "varstar-pipeline"})
        r.raise_for_status()
        return r.text

    def _download(self, url: str, ra: float, dec: float, radius_deg: float) -> list[dict[str, str]]:
        """Cone asked to one server; ``PipelineError`` (French reason) when it fails."""
        try:
            return parse_asu_tsv(self._fetch(url, ra, dec, radius_deg))
        except requests.Timeout:
            problem = f"pas de réponse en {self.timeout_s:g} s"
        except requests.HTTPError as exc:
            problem = f"erreur HTTP {exc.response.status_code if exc.response is not None else '?'}"
        except requests.RequestException:
            problem = "injoignable (réseau ou serveur arrêté)"
        except ValueError as exc:
            problem = str(exc)
        raise PipelineError(problem)

    def query(self, url: str, ra: float, dec: float, radius_deg: float) -> VsxStars:
        """Cone asked to this server only, without the cache (« varstar doctor »); ``PipelineError`` when it
        fails."""
        return parse_csv(rows_to_csv(self._download(url, ra, dec, radius_deg)))

    def cone(self, ra: float, dec: float, radius_deg: float) -> VsxStars:
        cached = self._cached(ra, dec, radius_deg)
        if cached is not None:
            return cached
        wide = radius_deg + self.pad_deg
        problems = []
        for url in self.urls:
            host = urllib.parse.urlparse(url).netloc or url
            try:
                rows = self._download(url, ra, dec, wide)
            except PipelineError as exc:
                problems.append(f"{host} : {exc}")
                continue
            text = rows_to_csv(rows)
            self._store(text, ra, dec, wide, host)
            log.info("Variables connues VSX téléchargées depuis %s (%d entrées)", host, len(rows))
            return _cone(parse_csv(text), ra, dec, radius_deg, f"VSX ({host})")
        raise PipelineError("liste VSX inaccessible — " + " ; ".join(problems or ["aucun serveur configuré"])
                            + ". Réessayer plus tard, ou fournir un fichier CSV (catalog.vsx_source).")
