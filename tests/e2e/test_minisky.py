"""End-to-end tests through the CLI on the minisky dataset (tests/e2e/minisky.py).

Two kinds of assertions:
- explicit ones, one per planted defect (readable, they document the expected behaviour);
- golden comparisons of the normalised outputs (tests/e2e/golden/), which catch any other
  change of behaviour during the refactoring. Update them on purpose only:
  `pytest --update-golden`, and explain why in the commit message.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from typer.testing import CliRunner

import minisky as M
from compare_outputs import image_signature, master_aliases
from varstar.cli.app import app
from varstar.domain.masks import BIT_NAMES

runner = CliRunner()
BIT = {name: bit for bit, name in BIT_NAMES.items()}
EXPECTED_LEVELS = {("s1", "H"): "A", ("s1", "S"): "A", ("s2", "H"): "B", ("s3", "S"): "C"}
TRAILED = ("s1", "S", 1)          # the light crossed by the planted satellite trail (issue #29)
FLAT_FIELDED = {"s1", "s2"}


def invoke(*args: str):
    res = runner.invoke(app, [str(a) for a in args])
    assert res.exception is None or isinstance(res.exception, SystemExit), res.output
    return res


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def local_median(img: np.ndarray, yx: tuple[int, int], r: int = 3) -> float:
    y, x = yx
    win = img[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1].astype(float).copy()
    win[min(y, r), min(x, r)] = np.nan
    return float(np.nanmedian(win))


def star_flux_ratios(img: np.ndarray, curved: bool = False) -> list[float]:
    """Aperture flux / injected flux of each planted star (background from an annulus r 6–9 px).

    ``curved``: quadratic background fitted on the annulus — the median is biased by the curvature
    of a vignetted sky (level C, no flat); on a flat background the median is less noisy.
    """
    y, x = np.indices(img.shape)
    out = []
    for (yc, xc), flux in M.STARS:
        r = np.hypot(y - yc, x - xc)
        ring, ap = (r > 6) & (r < 9), r < 5
        dy, dx = y - yc, x - xc
        basis = lambda m: np.column_stack([np.ones(m.sum()), dx[m], dy[m], dx[m] ** 2, dy[m] ** 2])  # noqa: E731
        if curved:
            coef, *_ = np.linalg.lstsq(basis(ring), img[ring].astype(float), rcond=None)
            out.append(float((img[ap] - basis(ap) @ coef).sum() / flux))
        else:
            out.append(float((img[ap] - np.median(img[ring])).sum() / flux))
    return out


# =========================================================================== without Siril


@pytest.fixture(scope="module")
def inventory_run(minisky):
    wd = minisky.workdir("work_inventory")
    res = invoke("inventory", minisky.root, "-c", minisky.config, "-w", wd)
    return res, wd


@pytest.fixture(scope="module")
def check_run(minisky):
    wd = minisky.workdir("work_check")
    res = invoke("check", minisky.root, "-c", minisky.config, "-w", wd)
    return res, wd


def test_inventory_levels(inventory_run):
    res, wd = inventory_run
    assert res.exit_code == 0, res.output
    inv = load(wd / "inventory.json")
    levels = {(g["label"], g["filter"]): g["level"] for g in inv["light_groups"]}
    assert levels == EXPECTED_LEVELS
    # No silent degradation: every component below A says why.
    for g in inv["light_groups"]:
        for part in ("dark", "flat", "darkflat"):
            m = g[part]
            if m and m["level"] != "A":
                assert m["reasons"], (g["label"], g["filter"], part)


def test_inventory_traps(inventory_run):
    _, wd = inventory_run
    inv = load(wd / "inventory.json")
    by_code = {a["code"]: a for a in inv["anomalies"]}
    # A flat misfiled in a dark folder is classified by its header, and reported.
    assert by_code["folder_type"]["files"] == ["dark/oops/2021-09-07_06-00-08_NGC 1499_H_1.13s_120_0000.fits"]
    # The s2 darks taken at −5 °C are not used (ΔT > tolerance): s2 borrows the s1 darks (level B).
    assert "DARK-300s-20210910" in by_code["unused_sets"]["message"]
    s2 = next(g for g in inv["light_groups"] if g["label"] == "s2")
    assert s2["dark"]["sets"] == ["DARK-300s-20210907"]
    # s3 has no flat within 7 days.
    s3 = next(g for g in inv["light_groups"] if g["label"] == "s3")
    assert s3["flat"]["level"] == "C" and not s3["flat"]["sets"]
    # The ×4 ADU scale is detected from the pixels, not hard-coded.
    (sensor,) = inv["sensors"]
    assert sensor["adu_scale"] == 4 and abs(sensor["effective_gain_e_per_adu"] - 0.25056) < 1e-4
    md = (wd / "inventory.md").read_text(encoding="utf-8")
    assert "s3" in md and "Niveaux de calibration" in md


def test_check_command(check_run, minisky):
    res, wd = check_run
    assert res.exit_code == 0, res.output
    qa = load(wd / "qa" / "qa.json")
    items = qa["header"] + qa["raw"]
    checks = {(i["check"], i["severity"]) for i in items}
    assert ("H1", "warning") in checks          # misfiled flat
    # The s2 darks (sensor at −5 °C instead of −12 °C) are a temperature change, not a light leak:
    # https://github.com/splanquart/varstar-pipeline/issues/3
    warm = [i for i in items if i["check"] in ("P1", "P2", "P9") and i["severity"] == "warning"
            and any("2021-09-10" in f for f in i["files"])]
    assert [i["check"] for i in warm] == ["P9"] and warm[0]["data"]["delta_temp_c"] == 7.0
    assert (wd / "qa" / "qa.md").exists()
    assert M.file_state(minisky.root) == minisky.raw_state


def test_darks_todo_command(minisky):
    res = invoke("darks-todo", minisky.root, "-c", minisky.config)
    assert res.exit_code == 0, res.output
    assert "Aucun dark manquant" in res.output


def test_golden_inventory(inventory_run, minisky, golden):
    res, wd = inventory_run
    repl = minisky.replacements()
    golden.check("inventory", {"exit_code": res.exit_code, "stdout": golden.text(res.output, repl),
                               "inventory.json": load(wd / "inventory.json"),
                               "inventory.md": golden.text((wd / "inventory.md").read_text(encoding="utf-8"), repl)},
                 repl)


def test_golden_check(check_run, minisky, golden):
    res, wd = check_run
    repl = minisky.replacements()
    golden.check("check", {"exit_code": res.exit_code, "stdout": golden.text(res.output, repl),
                           "qa.json": load(wd / "qa" / "qa.json"),
                           "qa.md": golden.text((wd / "qa" / "qa.md").read_text(encoding="utf-8"), repl)},
                 repl)


def test_golden_darks_todo(minisky, golden):
    res = invoke("darks-todo", minisky.root, "-c", minisky.config)
    repl = minisky.replacements()
    golden.check("darks_todo", {"exit_code": res.exit_code, "stdout": golden.text(res.output, repl)}, repl)


# =========================================================================== with Siril


@pytest.fixture(scope="module")
def siril_run(minisky):
    wd = minisky.workdir("work_run")
    res = invoke("run", minisky.root, "-c", minisky.config, "-w", wd)
    plan = load(wd / "masters" / "plan.json")
    groups = {(g["label"], g["filter"]): g for g in plan["groups"].values()}
    return res, wd, plan, groups


def calibrated(wd: Path, group: dict) -> list[Path]:
    prov = load(wd / "provenance.json")
    images = prov["steps"]["calibrate"]["images"]
    return [Path(images[f]) for f in group["files"]]


@pytest.mark.siril
def test_run_levels_and_masters(siril_run):
    res, _, plan, groups = siril_run
    assert res.exit_code == 0, res.output
    assert {k: g["level"] for k, g in groups.items()} == EXPECTED_LEVELS
    assert all(g["dark"] and g["dark"]["mode"] == "direct" for g in groups.values())
    assert groups[("s3", "S")]["flat"] is None
    assert all(groups[k]["flat"] for k in groups if k[0] in FLAT_FIELDED)
    kinds = sorted(m["kind"] for m in plan["masters"].values())
    assert kinds == ["dark", "dark", "darkflat", "darkflat", "flat", "flat", "flat"]


@pytest.mark.siril
def test_run_bad_pixel_mask(siril_run):
    _, _, _, groups = siril_run
    for (label, _), g in groups.items():
        bpm = fits.getdata(g["bpm"])
        assert bpm[M.HOT] & BIT["very_hot"], label
        assert bpm[M.COSMIC] == 0, label               # a light-only event is not a sensor defect
        if label in FLAT_FIELDED:
            assert bpm[M.DEAD] & BIT["dead"], label
        else:
            assert bpm[M.DEAD] & BIT["dead"] == 0, label   # no flat → low response cannot be seen


@pytest.mark.siril
def test_run_amp_glow_mask(siril_run):
    _, _, _, groups = siril_run
    for g in groups.values():
        mask = fits.getdata(g["ampglow"])
        assert mask[M.AMP_GLOW].all()
        outside = mask.copy()
        outside[M.AMP_GLOW] = 0
        assert not outside.any()


@pytest.mark.siril
def test_run_calibrated_images(siril_run):
    _, wd, _, groups = siril_run
    for (label, _), g in groups.items():
        outs = calibrated(wd, g)
        assert len(outs) == 3
        for i, out in enumerate(outs):
            assert " " not in out.name
            with fits.open(out) as hdul:
                data, h = hdul[0].data, hdul[0].header
            assert h["BITPIX"] == -32 and data.dtype.kind == "f" and data.dtype.itemsize == 4
            assert h["VSLEVEL"] == g["level"] and h["BUNIT"] == "ADU" and h["VSADUSC"] == 4
            # Hot pixel removed by the dark, but no cosmetic correction: the cosmic ray of the
            # first s1/H light is still there.
            assert abs(data[M.HOT] - local_median(data, M.HOT)) < 30
            excess = data[M.COSMIC] - local_median(data, M.COSMIC)
            if (label, g["filter"], i) == ("s1", "H", 0):
                assert excess > 0.75 * M.COSMIC_ADU
            else:
                assert abs(excess) < 30
            if (label, i) == ("s3", 2):
                continue        # the blurred light: its stars overflow the apertures (see test_run_quality)
            if (label, g["filter"], i) == TRAILED:
                continue        # the trail adds flux to the stars it crosses (see test_run_trails)
            ratios = star_flux_ratios(data, curved=label not in FLAT_FIELDED)
            if label in FLAT_FIELDED:
                # Vignetting corrected: flat background, same star flux everywhere in the field.
                cols = np.median(data, axis=0)
                assert cols.max() - cols.min() < 15
                # The three bright stars of M2 within 2 %; the fainter M3 stars (photon noise ≈ 1.7 %) within
                # 5 % — without the flat, the vignetting alone spreads them by 15 %.
                assert max(ratios[:3]) - min(ratios[:3]) < 0.02
                assert max(ratios) - min(ratios) < 0.05
                assert abs(np.median(data[M.AMP_GLOW]) - np.median(data[16:32, 80:96])) < 5
            else:
                # Level C (no flat): the vignetting is left in the image, star by star.
                # Expected: the vignetting averaged over each star's profile (steep near the edges).
                yy, xx = np.indices(M.SHAPE)
                vig = M.vignetting()
                expected = []
                for (yc, xc), _ in M.STARS:
                    psf = np.exp(-((yy - yc) ** 2 + (xx - xc) ** 2) / (2 * M.STAR_SIGMA ** 2))
                    expected.append(float((psf * vig).sum() / psf.sum()))
                assert np.allclose(ratios, expected, atol=0.02), (ratios, expected)


@pytest.mark.siril
def test_run_astrometry(siril_run):
    """M3: every light is solved against the minisky catalogue; the WCS is the planted one."""
    from varstar.domain.astrometry import WcsSolution
    res, wd, _, groups = siril_run
    assert "Astrométrie : 12/12 image(s) résolue(s)" in res.output
    truth = M.true_wcs()
    h, w = M.SHAPE
    corners = np.array([[0, 0], [w - 1, 0], [0, h - 1], [w - 1, h - 1], [w / 2, h / 2]], float)
    ra, dec = truth.pixel_to_world(corners[:, 0], corners[:, 1])
    for g in groups.values():
        sol = load(wd / "astrometry" / f"{g['key']}.json")
        assert len(sol["images"]) == 3
        for raw, row in sol["images"].items():
            assert row["ok"], row["reason"]
            # The blurred light of s3 loses its faintest stars (still solved, rejected by the quality step).
            blurred = g["label"] == "s3" and row["time"] == max(r["time"] for r in sol["images"].values())
            assert row["n_matched"] >= (6 if blurred else len(M.STARS)) and row["rms_arcsec"] < 0.5
            wcs = WcsSolution.from_dict(row["wcs"])
            x, y = wcs.world_to_pixel(ra, dec)
            assert np.hypot(x - corners[:, 0], y - corners[:, 1]).max() < 0.3     # pixels
            assert abs(row["orientation_deg"] - M.TRUE_ORIENTATION_DEG) < 0.2 and row["parity"] == 1
            assert row["segment"] == 1 and row["header"]["CTYPE1"] == "RA---TAN"
    # The calibrated images are not modified: no WCS keyword added.
    out = calibrated(wd, next(iter(groups.values())))[0]
    assert "CRVAL1" not in fits.getheader(out)
    assert (wd / "astrometry" / "astrometry.md").exists()
    qa = load(wd / "qa" / "qa.json")
    assert qa["astrometry"] == [] and len(qa["tables"]["astrometry"]) == 4


@pytest.mark.siril
def test_run_quality(siril_run):
    """SPEC §4.5: FWHM of the planted stars; the blurred light of s3 is rejected (P6), the others kept."""
    res, wd, _, groups = siril_run
    assert "Qualité : 11/12 image(s) retenue(s), 1 écartée(s), 0 sans astrométrie" in res.output
    sharp, blurred = 2.3548 * M.STAR_SIGMA, 2.3548 * M.BLURRED_SIGMA
    for (label, _), g in groups.items():
        q = load(wd / "quality" / f"{g['key']}.json")
        rows = sorted(q["images"].values(), key=lambda r: r["time"])
        assert len(rows) == 3
        for i, r in enumerate(rows):
            if (label, i) == ("s3", 2):
                assert r["status"] == "rejected" and r["rejected_by"] == ["fwhm"]
                assert abs(r["fwhm_px"] - blurred) < 0.3, r
                continue
            assert r["status"] == "ok", r["reasons"]
            assert abs(r["fwhm_px"] - sharp) < 0.15 and r["ellipticity"] < 0.1, r
            assert abs(r["fwhm_arcsec"] - sharp * M.TRUE_SCALE_ARCSEC) < 0.6
            # The trail is also cut into a few faint « stars » by the detection (counts only, never a rejection).
            trailed = (label, g["filter"], i) == TRAILED
            assert (r["n_stars"] > len(M.STARS)) if trailed else (r["n_stars"] == len(M.STARS))
            assert r["segment_id"].endswith("/1")
            assert abs(r["background_adu"] - M.SKY) < 0.25 * M.SKY        # level C keeps the vignetting
    qa = load(wd / "qa" / "qa.json")
    p6 = next(i for i in qa["quality"] if "écartée(s)" in i["message"])
    assert p6["check"] == "P6" and p6["severity"] == "warning" and "1/3 image(s) écartée(s)" in p6["message"]
    (rej,) = qa["tables"]["quality_rejected"]
    assert rej["label"] == "s3 / S" and "FWHM" in rej["reasons"][0]
    qa_md = (wd / "qa" / "qa.md").read_text(encoding="utf-8")
    assert "## Images écartées avant la photométrie" in qa_md and "## 5. Qualité des images" in qa_md
    prov = load(wd / "provenance.json")["steps"]["quality"]
    assert sum(1 for i in prov["images"].values() if i["status"] == "rejected") == 1


@pytest.mark.siril
def test_run_catalog(siril_run):
    """SPEC §4.6: the planted stars at the epoch of the lights; field = the 11 kept lights; neighbours."""
    import csv
    from varstar.domain.astrometry import angular_sep_arcsec
    res, wd, _, _ = siril_run
    summary = load(wd / "catalog" / "catalog.json")
    assert summary["n_images"] == 11 and summary["n_stars"] == len(M.STARS) == summary["n_in_every_image"]
    assert summary["epoch"] == pytest.approx(M.EPOCH, abs=1e-3) and summary["with_proper_motion"]
    assert summary["source"] == f"fichier {M.CATALOG_NAME}" and summary["cone"]["mag_limit"] == 17.0
    assert f"Catalogue : {len(M.STARS)} étoile(s) G < 14.5" in res.output
    with open(wd / "catalog" / "stars.csv", encoding="utf-8") as fh:
        stars = {r["source_id"]: r for r in csv.DictReader(fh)}
    assert set(stars) == {str(1000 + i) for i in range(len(M.STARS))}       # no distractor (all outside)
    wcs = M.true_wcs()
    for i, ((yc, xc), _) in enumerate(M.STARS):
        ra, dec = wcs.pixel_to_world(xc, yc)
        row = stars[str(1000 + i)]
        # Moved to the epoch of the lights, the moving star falls back on its planted position.
        assert float(angular_sep_arcsec(float(row["ra"]), float(row["dec"]), ra, dec)) < 0.01, row
        assert row["n_images"] == "11"
    assert stars["1000"]["pmra"] == "60.0" and stars["1001"]["bp_rp"] == ""
    # Planted stars are ≥ 14 px (49″) apart: some fall in the sky annulus of their neighbours.
    assert summary["fwhm_median_arcsec"] == pytest.approx(2.3548 * M.STAR_SIGMA * M.TRUE_SCALE_ARCSEC, abs=0.6)
    with open(wd / "catalog" / "neighbors.csv", encoding="utf-8") as fh:
        pairs = list(csv.DictReader(fh))
    assert pairs and all(float(p["sep_arcsec"]) <= summary["neighbor_reach_arcsec"] for p in pairs)
    flagged = {s for s, r in stars.items() if r["contaminated"] == "true"}
    assert len(flagged) == summary["n_contaminated"]
    prov = load(wd / "provenance.json")["steps"]["catalog"]
    assert prov["n_stars"] == len(M.STARS) and prov["n_images"] == 11


@pytest.mark.siril
def test_run_known_variables(siril_run):
    """Issue #24: the VSX list of the field (local CSV here), matched to the catalogue stars."""
    import csv
    res, wd, _, _ = siril_run
    summary = load(wd / "catalog" / "vsx.json")
    assert summary["status"] == "ok" and summary["source"] == f"fichier {M.VSX_NAME}"
    assert (summary["n_entries"], summary["by_gaia_id"], summary["by_position"]) == (3, 1, 1)
    with open(wd / "catalog" / "vsx.csv", encoding="utf-8") as fh:
        rows = {r["vsx_name"]: r for r in csv.DictReader(fh)}
    assert rows["Gaia DR3 1003"]["source_id"] == "1003" and float(rows["Gaia DR3 1003"]["sep_arcsec"]) > 9
    assert rows["NSV 99999"]["match"] == "position" and rows["NSV 88888"]["source_id"] == ""
    assert "Variables connues : 2 étoile(s) du catalogue dans VSX (1 par identifiant Gaia, 1 par position" in res.output
    dif = load(wd / "photometry" / "differential.json")["known_variables"]
    assert dif["excluded"] == sorted([rows["Gaia DR3 1003"]["source_id"], rows["NSV 99999"]["source_id"]])
    assert dif["note"] == "" and "variables connues VSX non exclues" not in res.output


@pytest.mark.siril
def test_run_photometry(siril_run):
    """SPEC §4.7: forced photometry of the planted stars on the 11 kept lights; the blurred one is excluded."""
    import pyarrow.parquet as pq
    res, wd, _, groups = siril_run
    t = pq.read_table(wd / "photometry" / "raw_measurements.parquet").to_pandas()
    assert len(t) == 11 * len(M.STARS) and t["source_id"].nunique() == len(M.STARS)
    assert "Photométrie : 110 mesure(s) sur 11 image(s), 1 image(s) exclue(s)" in res.output
    summary = load(wd / "photometry" / "photometry.json")
    (excluded,) = [e for g in summary["groups"].values() for e in g["excluded"]]
    assert "écartée par l'étape « quality »" in excluded["reason"] and "FWHM" in excluded["reason"]
    truth = {str(1000 + i): flux for i, (_, flux) in enumerate(M.STARS)}
    t["ratio"] = t["flux"] / t["source_id"].map(truth)
    wcs = M.true_wcs()
    # The trail pulls the centroid of the star it crosses: see test_run_trails.
    t = t[t["trail_zone"] != "aperture"]
    for _, r in t.iterrows():
        yc, xc = M.STARS[int(r["source_id"]) - 1000][0]
        assert abs(r["x"] - xc) < 0.3 and abs(r["y"] - yc) < 0.3, r          # WCS position (+ recentring)
    # Gain detected from the data (EGAIN / 4), never hard-coded; error from the CCD equation.
    assert np.allclose(t["gain_e_per_adu"], 0.25056, atol=1e-4)
    flat = t[t["session"] != "2021-09-20"]
    # Flat-fielded: the aperture (1.5 × FWHM) holds 99.8 % of a Gaussian star. Siril normalises the flat:
    # star and sky are scaled alike, so the flux is compared with the injected one × (sky / injected sky).
    norm = flat["ratio"] / (flat["sky_adu"] / M.SKY)
    assert norm.median() == pytest.approx(0.998, abs=0.005) and norm.std() < 0.005
    # minisky has no photon noise on the sky: the CCD equation (sky × gain) dominates the measured scatter.
    assert (flat["sky_noise_model_adu"] > flat["sky_sigma_adu"]).all()
    assert (flat["snr"] > 20).all() and not t["low_snr"].any() and not t["saturated"].any()
    # 2 × FWHM holds more light than 1 × FWHM (on a flat background: level C keeps the vignetting).
    assert (flat["flux_k2"] > flat["flux_k1"]).all()
    # Flags: a frame of the planted defects; never a modified pixel.
    assert not t["amp_glow"].any() and set(t["level"]) == {"A", "B", "C"}
    assert (t["contaminated"] == t["contamination_zone"].notna()).all()
    assert (t["flagged"] == t[["saturated", "edge", "bad_pixel", "amp_glow", "contaminated", "low_snr",
                               "trail"]].any(axis=1)).all()
    prov = load(wd / "provenance.json")["steps"]["photometry"]
    assert sum(g["n_measured"] for g in prov["groups"].values()) == 11
    # Time (issue #21): JD (UTC) of the mid-exposure; BJD_TDB per star, at the site of the headers (astropy).
    from varstar.domain.headers import parse_date_obs
    from varstar.domain.timing import julian_date, mid_exposure
    jd = [julian_date(mid_exposure(parse_date_obs(d), e)) for d, e in zip(t["date_obs"], t["exptime"])]
    assert np.allclose(t["jd_utc"], jd, rtol=0, atol=1e-9)
    delay_s = (t["bjd_tdb"] - t["jd_utc"]) * 86400 - 69.184             # light travel time (TDB − UTC removed)
    assert t["bjd_tdb"].notna().all() and delay_s.between(-510, 510).all()
    assert all(g["time"]["site_sources"] == {"header": g["n_measured"], "config": 0, "geocenter": 0}
               for g in summary["groups"].values())
    assert prov["clock"].startswith("astropy ")


@pytest.mark.siril
def test_run_trails(siril_run):
    """Issue #29: the planted satellite trail is found on its light only (P6, kept), and the photometry flags
    the measures it touches: ``aperture`` for the star it crosses (flux too high), ``annulus`` further away."""
    import pyarrow.parquet as pq
    from varstar.domain.trails import Trail, distance_to_segment
    res, wd, _, groups = siril_run
    assert "Qualité : 11/12 image(s) retenue(s), 1 écartée(s), 0 sans astrométrie, traînées sur 1 image(s)" \
        in res.output
    found = {}
    for (label, filt), g in groups.items():
        rows = sorted(load(wd / "quality" / f"{g['key']}.json")["images"].values(), key=lambda r: r["time"])
        for i, r in enumerate(rows):
            search = r["trail_search"]
            if r["status"] != "ok":                   # the blurred light is not searched, nor a neighbour
                assert search is None and (label, i) == ("s3", 2)
                continue
            assert search["error"] is None and search["n_neighbours"] == (1 if label == "s3" else 2), search
            if search["trails"]:
                found[(label, filt, i)] = [Trail.from_dict(t) for t in search["trails"]]
    assert list(found) == [TRAILED]
    (trail,) = found[TRAILED]
    # Along the planted segment, within a pixel, over the frame less its 16-px margins.
    (x0, y0), (x1, y1) = M.TRAIL
    planted = Trail(x0, y0, x1, y1, 0.0)
    ends = distance_to_segment(np.array([trail.x0, trail.x1]), np.array([trail.y0, trail.y1]), planted)
    assert (ends < 1.0).all() and trail.length_px > 50 and 1.5 <= trail.half_width_px <= 3.5
    qa = load(wd / "qa" / "qa.json")
    (item,) = [i for i in qa["quality"] if i["data"].get("criterion") == "trail"]
    assert item["severity"] == "warning" and "1/3 image(s)" in item["message"] and "s1 / S" in item["message"]
    # Photometry: the frame is measured, the crossed star flagged « aperture » with too much flux.
    t = pq.read_table(wd / "photometry" / "raw_measurements.parquet").to_pandas()
    hit = t[t["trail"]]
    assert set(hit["raw"].map(lambda p: Path(p).name)) == {item["files"][0].split("/")[-1]}
    star = hit[hit["source_id"] == "1000"]
    assert list(star["trail_zone"]) == ["aperture"]
    others = t[(t["source_id"] == "1000") & ~t["trail"] & (t["session"] == "2021-09-06")
               & (t["filter"] == "S")]
    assert float(star["flux"].iloc[0]) > 1.1 * float(others["flux"].median())
    assert set(hit["trail_zone"]) == {"aperture", "annulus"} and hit["flagged"].all()
    assert (t["trail"] == t["trail_zone"].notna()).all()
    assert load(wd / "photometry" / "photometry.json")["flags"]["trail"] == len(hit)


@pytest.mark.siril
def test_run_differential(siril_run):
    """SPEC §4.8 on minisky: the 10 planted stars are 14 px apart, each one lies in the sky annulus of a
    neighbour (contaminated): no comparison star, every frame is rejected and the step says why (D1)."""
    import pyarrow.parquet as pq
    res, wd, _, _ = siril_run
    summary = load(wd / "photometry" / "differential.json")
    assert set(summary["filters"]) == {"H", "S"} and summary["n_frames"] == 11 and summary["n_rejected"] == 11
    assert all(f["n_comparisons"] == 0 for f in summary["filters"].values())
    assert all("moins que differential.min_comparisons (10)" in r["reason"] for r in summary["rejected"])
    t = pq.read_table(wd / "photometry" / "lightcurves.parquet")
    assert t.num_rows == 0 and "mag" in t.column_names and "zp_segment" in t.column_names
    qa = load(wd / "qa" / "qa.json")
    assert [(i["check"], i["severity"]) for i in qa["differential"]] == [("D1", "error")] * 4
    assert "Photométrie différentielle : 0 mesure(s), 0/11 image(s) gardée(s)" in res.output
    assert load(wd / "provenance.json")["steps"]["differential"]["filters"]["H"]["n_rejected"] == 6


@pytest.mark.siril
def test_run_detect(siril_run):
    """SPEC §4.9 on minisky: no light curve (every frame rejected by D1), the step says why and goes on."""
    res, wd, _, _ = siril_run
    assert "Détection de variabilité : non faite — courbes de lumière absentes ou vides" in res.output
    assert not (wd / "results" / "candidates.csv").exists()


@pytest.mark.siril
def test_run_report(siril_run):
    """SPEC §4.10 on minisky: the report is written even without light curves, and says what is missing."""
    res, wd, _, _ = siril_run
    html = (wd / "report.html").read_text(encoding="utf-8")
    assert f"Rapport : 3 figure(s), 0 vignette(s) → {wd / 'report.html'}" in res.output
    assert "étape(s) à relancer : detect" in res.output
    assert html.count("data:image/png;base64,") == 3          # quality of the 3 nights, embedded
    assert "Relancer l'étape « detect »" in html and "s3 / S" in html


def differential_summary(wd: Path) -> dict:
    """differential.json without its fingerprint (a hash of floats)."""
    s = load(wd / "photometry" / "differential.json")
    s.pop("fingerprint", None)
    return s


def photometry_summary(wd: Path) -> dict:
    """photometry.json without the fingerprints (hashes of floats), fluxes rounded (not portable to the last bit)."""
    s = load(wd / "photometry" / "photometry.json")
    for g in s["groups"].values():
        g.pop("fingerprint", None)
    return s


@pytest.mark.siril
def test_golden_run(siril_run, minisky, golden):
    res, wd, plan, groups = siril_run
    repl = minisky.replacements()
    aliases = master_aliases(plan)
    images = {}
    for (label, filt), g in sorted(groups.items()):
        for out in calibrated(wd, g):
            sig = image_signature(out)
            images[f"{label}/{filt}/{out.name}"] = {k: v for k, v in sig.items() if k != "sha256"}
    golden.check("run", {"exit_code": res.exit_code, "stdout": golden.text(res.output, repl),
                         "plan.json": plan, "qa.json": load(wd / "qa" / "qa.json"),
                         "masters.md": golden.text((wd / "masters" / "masters.md").read_text(encoding="utf-8"),
                                                   repl),
                         "calibrated": images, "catalog.json": {k: v for k, v in load(wd / "catalog" / "catalog.json").items()
                                          if k != "fingerprint"},        # a hash of floats: not portable
                         "photometry.json": photometry_summary(wd),
                         "vsx.json": {k: v for k, v in load(wd / "catalog" / "vsx.json").items() if k != "fingerprint"},
                         "differential.json": differential_summary(wd)},
                  repl, aliases)


@pytest.mark.siril
def test_inject(siril_run, minisky):
    """« varstar inject » (issue #26) on minisky: copies under injection/frames/, the main outputs untouched. The
    frames are too small (96 × 64 px, a star every 14 px) to leave room for an artificial star, and there is no
    comparison star (D1): the detection cannot conclude and says so."""
    _, wd, _, _ = siril_run
    before = (wd / "photometry" / "photometry.json").read_bytes()
    res = invoke("inject", wd)
    assert res.exit_code == 1 and "ERREUR : détection impossible sur les copies" in res.output
    copies = sorted((wd / "injection" / "frames").rglob("*.fits"))
    assert len(copies) == 11
    with fits.open(copies[0]) as h:
        assert h[0].header["VSINJECT"] == 0
    assert load(wd / "injection" / "fakes.json")["stars"] == []
    assert (wd / "injection" / "photometry" / "raw_measurements.parquet").exists()
    assert (wd / "photometry" / "photometry.json").read_bytes() == before
    assert (wd / "injection" / "logs" / "inject.log").exists()
    assert M.file_state(minisky.root) == minisky.raw_state


@pytest.mark.siril
def test_run_raw_untouched_and_idempotent(siril_run, minisky):
    # Last test of the module: it rewrites the outputs of the first run.
    _, wd, _, _ = siril_run
    assert M.file_state(minisky.root) == minisky.raw_state
    again = invoke("run", minisky.root, "-c", minisky.config, "-w", wd)
    assert again.exit_code == 0, again.output
    assert "4 groupe(s) déjà à jour" in again.output
    pho = load(wd / "photometry" / "photometry.json")
    assert pho["n_measures"] == 110
    assert M.file_state(minisky.root) == minisky.raw_state
