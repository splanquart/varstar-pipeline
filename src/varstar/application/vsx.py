"""Known variables of the field (AAVSO VSX), looked up at the end of the step « catalog » (issue #24, DECISIONS D27).

The list must be ready before the step « differential », which removes the known variables from the comparison
ensemble; the step « detect » then labels its candidates (known or new) and checks that the bright known
variables come out (``results/known_variables.csv``).

Inputs: the cone and the stars of the catalogue (catalog/catalog.json, catalog/stars.csv). Outputs:
- catalog/vsx.csv: every VSX entry of the cone, with its catalogue star (Gaia identifier for the ``Gaia DR3 n``
  entries, else the nearest star within ``detection.vsx_match_radius_arcsec``);
- catalog/vsx.json: status (``ok``, ``disabled`` with ``catalog.vsx_source: none``, ``unavailable`` when no
  server answered and nothing is cached), counts.

Never a silent degradation: without the list, the candidates are « VSX non consulté », never « nouvelle », and
the steps say so. An unavailable list is asked again at the next run (no manifest written).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..domain.calibration import PipelineError
from ..domain.settings import Settings
from ..domain.vsx import (MATCH_GAIA, MATCH_POSITION, VSX_COLUMNS, VSX_VERSION, KnownVariable, gaia_dr3_id,
                          match_vsx, vsx_rows)
from .catalog import STARS_REL
from .catalog import SUMMARY_REL as CATALOG_SUMMARY_REL
from .ports import ArtifactStore, Progress, ProvenanceRecorder, VariableCatalog

log = logging.getLogger("varstar")

VSX_REL = "catalog/vsx.csv"
SUMMARY_REL = "catalog/vsx.json"
MANIFEST_REL = "manifests/vsx.json"
OK, DISABLED, UNAVAILABLE, ABSENT = "ok", "disabled", "unavailable", "absent"
FALLBACK = "une variable qui varie dans les données sort de l'ensemble par sa dispersion anormale"


def _silent(_: str) -> None:
    pass


def fingerprint(catalog_fp: str | None, source: str, radius_arcsec: float) -> str:
    h = hashlib.sha256()
    h.update(json.dumps({"v": VSX_VERSION, "catalog": catalog_fp, "source": source, "radius": radius_arcsec},
                        sort_keys=True).encode())
    return h.hexdigest()


def run_vsx(cfg: Settings, *, catalog: VariableCatalog | None, store: ArtifactStore, provenance: ProvenanceRecorder,
            progress: Progress = _silent, force: bool = False) -> dict[str, Any]:
    """Known variables of the catalogue field; returns the summary (catalog/vsx.json)."""
    radius = cfg.detection.vsx_match_radius_arcsec
    cat = store.read_json(CATALOG_SUMMARY_REL)
    stars = store.read_csv(STARS_REL)
    if not cat or cat.get("error") or stars is None or "cone" not in cat:
        summary = {"status": UNAVAILABLE, "reason": "catalogue absent (étape « catalog »)", "n_entries": 0,
                   "n_matched": 0}
        store.write_json(SUMMARY_REL, summary)
        return {**summary, "skipped": False}
    source = catalog.describe() if catalog is not None else "aucune (catalog.vsx_source: none)"
    fp = fingerprint(cat.get("fingerprint"), source, radius)
    prev = None if force else store.read_json(MANIFEST_REL)
    stored = store.read_json(SUMMARY_REL)
    if prev and prev.get("fingerprint") == fp and stored and store.exists(VSX_REL):
        log.info("Variables connues VSX inchangées, sautées")
        progress(f"  variables connues VSX inchangées : {stored.get('n_matched', 0)} étoile(s) du catalogue")
        return {**stored, "skipped": True}

    if catalog is None:
        summary = {"status": DISABLED, "source": source, "reason": "catalog.vsx_source: none", "n_entries": 0,
                   "n_matched": 0, "fingerprint": fp}
        log.warning("Variables connues : liste VSX non consultée (catalog.vsx_source: none)")
        progress("  variables connues : liste VSX non consultée (catalog.vsx_source: none)")
        _publish(store, [], summary, fp)
        return {**summary, "skipped": False}

    cone = cat["cone"]
    progress(f"  variables connues : {source}, cône de {cone['radius_deg']:g}° …")
    try:
        vsx = catalog.cone(float(cone["ra"]), float(cone["dec"]), float(cone["radius_deg"]))
    except PipelineError as exc:
        summary = {"status": UNAVAILABLE, "source": source, "reason": str(exc), "n_entries": 0, "n_matched": 0}
        log.warning("Variables connues : %s — les candidates seront « VSX non consulté »", exc)
        progress(f"  variables connues : {exc}")
        store.write_csv(VSX_REL, VSX_COLUMNS, [])
        store.write_json(SUMMARY_REL, summary)          # no manifest: asked again at the next run
        return {**summary, "skipped": False}

    ids = [r["source_id"] for r in stars]
    ra = np.array([float(r["ra"]) for r in stars])
    dec = np.array([float(r["dec"]) for r in stars])
    match = match_vsx(vsx, ids, ra, dec, radius)
    rows = vsx_rows(vsx, match)
    gaia_named = sum(1 for n in vsx.name if gaia_dr3_id(n) is not None)
    matched = int(np.count_nonzero(match.method != ""))
    summary = {"status": OK, "source": vsx.source or source, "n_entries": vsx.n, "n_gaia_named": gaia_named,
               "n_matched": matched, "n_stars": len({s for s in match.source_id if s}),
               "by_gaia_id": match.count(MATCH_GAIA), "by_position": match.count(MATCH_POSITION),
               "radius_arcsec": radius, "fingerprint": fp}
    _publish(store, rows, summary, fp)
    log.info("Variables connues VSX : %d entrée(s) dans le cône, %d étoile(s) du catalogue reconnue(s) (%d par "
             "identifiant Gaia, %d par position à moins de %g″)", vsx.n, summary["n_stars"], summary["by_gaia_id"],
             summary["by_position"], radius)
    progress(f"  {summary['n_stars']} variable(s) connue(s) VSX parmi les étoiles du catalogue ({vsx.n} entrée(s) "
             f"dans le cône) → {VSX_REL}")
    provenance.record("vsx", cfg, {k: summary[k] for k in ("source", "n_entries", "n_matched", "by_gaia_id",
                                                             "by_position", "radius_arcsec")})
    return {**summary, "skipped": False}


def _publish(store: ArtifactStore, rows: list[dict[str, Any]], summary: dict[str, Any], fp: str) -> None:
    store.write_csv(VSX_REL, VSX_COLUMNS, rows)
    store.write_json(SUMMARY_REL, summary)
    store.write_json(MANIFEST_REL, {"fingerprint": fp})


@dataclass
class KnownVariables:
    """What the next steps know of the VSX list."""

    status: str                                  # OK, DISABLED, UNAVAILABLE or ABSENT
    source: str = ""
    reason: str = ""
    rows: list[KnownVariable] = field(default_factory=list)   # matched entries only
    fingerprint: str | None = None

    @property
    def checked(self) -> bool:
        return self.status == OK

    @property
    def ids(self) -> list[str]:
        return sorted({k.source_id for k in self.rows if k.source_id})

    def missing(self) -> str:
        """Why the VSX list is missing (empty when it was read)."""
        return {OK: "", DISABLED: "liste VSX non consultée (catalog.vsx_source: none)",
                UNAVAILABLE: f"liste VSX inaccessible ({self.reason})",
                ABSENT: "liste VSX absente (relancer l'étape « catalog »)"}.get(self.status, f"liste VSX : {self.status}")

    def note(self) -> str:
        """Why the known variables are not excluded (empty when the list was read)."""
        if self.status == OK:
            return ""
        return f"{self.missing()} : variables connues non exclues de l'ensemble ; {FALLBACK}"

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "source": self.source, "reason": self.reason, "n_known": len(self.ids)}


def load_known_variables(store: ArtifactStore) -> KnownVariables:
    """catalog/vsx.json and the matched rows of catalog/vsx.csv."""
    summary = store.read_json(SUMMARY_REL)
    if not summary:
        return KnownVariables(ABSENT)
    status = str(summary.get("status", ABSENT))
    rows = [KnownVariable.of(r) for r in store.read_csv(VSX_REL) or [] if r.get("source_id")] if status == OK else []
    return KnownVariables(status, str(summary.get("source", "")), str(summary.get("reason", "")), rows,
                          summary.get("fingerprint"))
