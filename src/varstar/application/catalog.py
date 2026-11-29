"""Use case « catalog » (SPEC §4.6): the Gaia stars to measure, at the epoch of the observations.

Inputs: the WCS of each image (step « astrometry ») and the images kept by the step « quality »
(status ``ok``, with their FWHM). The field is the union of those images. One Gaia cone covers it,
down to G = ``mag_limit_g`` + ``contamination_delta_mag`` (the faintest neighbour that counts).
Outputs:
- catalog/stars.csv: the stars to measure, brightest first;
- catalog/neighbors.csv: their neighbours (the photometry judges the contamination image by image);
- catalog/catalog.json: summary.
The step is skipped when its inputs (WCS, kept images, FWHM, settings, catalogue source) are unchanged.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from typing import Any

from ..domain.astrometry import WcsSolution
from ..domain.catalog import (CATALOG_VERSION, GAIA_EPOCH, NEIGHBOR_COLUMNS, STAR_COLUMNS, Footprint, Radii,
                              build_catalog, field_cone, mean_epoch)
from ..domain.model import Inventory
from ..domain.plan import MastersPlan
from ..domain.settings import Settings
from .astrometry import load_solutions
from .ports import ArtifactStore, Progress, ProvenanceRecorder, StarCatalog
from .quality import load_quality

log = logging.getLogger("varstar")

STARS_REL = "catalog/stars.csv"
NEIGHBORS_REL = "catalog/neighbors.csv"
SUMMARY_REL = "catalog/catalog.json"
MANIFEST_REL = "manifests/catalog.json"


def _silent(_: str) -> None:
    pass


def kept_images(plan: MastersPlan, inv: Inventory, store: ArtifactStore) -> tuple[list[dict[str, Any]], list[str]]:
    """Images kept by the quality step, over every group measured so far (a run on one session must not
    shrink the field of the others); also the groups without quality results."""
    frames = {str(f.path): f for f in inv.frames}
    images, missing = [], []
    for key in sorted(plan.groups):
        quality = load_quality(store, key)
        solutions = load_solutions(store, key)
        if quality is None or solutions is None:
            missing.append(key)
            continue
        for raw, row in sorted(quality["images"].items()):
            sol = solutions["images"].get(raw, {})
            frame = frames.get(raw)
            if row.get("status") != "ok" or not sol.get("ok") or not sol.get("wcs") or frame is None:
                continue
            images.append({"group": key, "raw": raw, "wcs": sol["wcs"], "width": frame.naxis1,
                           "height": frame.naxis2, "time": sol.get("time"), "fwhm_arcsec": row.get("fwhm_arcsec")})
    return images, missing


def catalog_fingerprint(images: list[dict[str, Any]], cfg: Settings, source: str) -> str:
    p = cfg.photometry
    h = hashlib.sha256()
    h.update(json.dumps({"v": CATALOG_VERSION, "source": source, "catalog": cfg.section("catalog"),
                         "radii": [p.k_aperture, p.annulus_in, p.annulus_out], "images": images},
                        sort_keys=True, default=str).encode())
    return h.hexdigest()


def _epoch(images: list[dict[str, Any]]) -> float:
    times = []
    for im in images:
        try:
            times.append(dt.datetime.fromisoformat(im["time"]))
        except (TypeError, ValueError):
            continue
    try:
        return mean_epoch(times)
    except ValueError:
        log.warning("Catalogue : aucune date d'observation lisible, positions Gaia laissées à l'époque %.1f",
                    GAIA_EPOCH)
        return GAIA_EPOCH


def run_catalog(plan: MastersPlan, keys: list[str], cfg: Settings, inv: Inventory, *, catalog: StarCatalog,
                store: ArtifactStore, provenance: ProvenanceRecorder, progress: Progress = _silent,
                force: bool = False) -> dict[str, Any]:
    """Step « catalog »; returns the summary (catalog/catalog.json) and the groups in error.

    Without any kept image (or without any FWHM), nothing is written and the summary says why
    (``error``): the pipeline goes on, the next steps will find no catalogue.
    """
    c, p = cfg.catalog, cfg.photometry
    images, missing = kept_images(plan, inv, store)
    errors = {k: "qualité des images absente (relancer l'étape « quality »)" for k in keys if k in missing}
    fwhm = [im["fwhm_arcsec"] for im in images if im.get("fwhm_arcsec")]
    problem = ("aucune image retenue par l'étape « quality » : pas de champ pour le catalogue" if not images
               else "aucune FWHM mesurée sur les images retenues (relancer l'étape « quality »)" if not fwhm
               else None)
    if problem:
        log.error("Catalogue : %s", problem)
        progress(f"  catalogue impossible : {problem}")
        return {"error": problem, "n_stars": 0, "n_contaminated": 0, "errors": errors, "skipped": False}
    source = catalog.describe()
    fp = catalog_fingerprint(images, cfg, source)
    prev = None if force else store.read_json(MANIFEST_REL)
    stored = store.read_json(SUMMARY_REL)
    if prev and prev.get("fingerprint") == fp and stored and store.exists(STARS_REL) and store.exists(NEIGHBORS_REL):
        log.info("Catalogue inchangé, sauté")
        progress(f"  catalogue inchangé : {stored['n_stars']} étoiles (G < {stored['mag_limit_g']:g})")
        return {**stored, "errors": errors, "skipped": True}

    footprints = [Footprint(WcsSolution.from_dict(im["wcs"]), int(im["width"]), int(im["height"])) for im in images]
    reach = Radii.of(max(fwhm), p).reach
    ra, dec, radius = field_cone(footprints, reach / 3600)
    depth = c.mag_limit_g + c.contamination_delta_mag
    progress(f"  catalogue : {source}, cône de {radius:g}° autour de RA {ra:.3f}°, Dec {dec:+.3f}° "
             f"(G < {depth:g}, voisines comprises) …")
    pool = catalog.cone(ra, dec, radius, depth)
    if pool.pmra is None or pool.pmdec is None:
        log.info("Catalogue %s sans mouvements propres : positions non corrigées", pool.source)
    epoch = _epoch(images)
    ref = build_catalog(pool, footprints, epoch, fwhm, c, p)
    summary = {**ref.summary, "source": pool.source, "cone": {"ra": ra, "dec": dec, "radius_deg": radius,
                                                              "mag_limit": depth},
               "groups": sorted({im["group"] for im in images}), "fingerprint": fp}
    store.write_csv(STARS_REL, STAR_COLUMNS, ref.stars)
    store.write_csv(NEIGHBORS_REL, NEIGHBOR_COLUMNS, ref.neighbors)
    store.write_json(SUMMARY_REL, summary)
    store.write_json(MANIFEST_REL, {"fingerprint": fp})
    progress(f"  {summary['n_stars']} étoiles G < {c.mag_limit_g:g} sur {len(images)} image(s) "
             f"(époque {epoch:.3f}), {summary['n_contaminated']} contaminée(s) par une voisine")
    log.info("Catalogue : %d étoiles, %d dans toutes les images, %d contaminées (FWHM médiane %.2f″)",
             summary["n_stars"], summary["n_in_every_image"], summary["n_contaminated"],
             summary["fwhm_median_arcsec"])
    provenance.record("catalog", cfg, {
        "source": pool.source, "epoch": summary["epoch"], "cone": summary["cone"], "n_stars": summary["n_stars"],
        "n_contaminated": summary["n_contaminated"], "n_images": len(images),
        "fwhm_median_arcsec": summary["fwhm_median_arcsec"], "errors": errors})
    return {**summary, "errors": errors, "skipped": False}


def load_catalog(store: ArtifactStore) -> tuple[list[dict[str, str]], list[dict[str, str]]] | None:
    """(stars, neighbours) of catalog/*.csv for the photometry, or None when the step has not run."""
    stars, neighbors = store.read_csv(STARS_REL), store.read_csv(NEIGHBORS_REL)
    if stars is None or neighbors is None:
        return None
    return stars, neighbors
