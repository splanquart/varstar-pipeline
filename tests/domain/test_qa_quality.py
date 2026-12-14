"""Check P6: images set aside before the photometry, findings that only flag."""

from builders import make_settings
from varstar.domain.qa.quality import quality_checks, rejected_rows
from varstar.domain.quality import ImageMeasure, group_summary, judge_group, with_trails
from varstar.domain.trails import Trail, TrailSearch


def good(**kw):
    base = dict(n_stars=300, n_shape=50, fwhm_px=2.5, ellipticity=0.1, angle_deg=10.0, background_adu=1000.0,
                noise_adu=10.0, saturated_frac=1e-5)
    return ImageMeasure(**{**base, **kw})


def group(key, images, **quality):
    rows = {raw: {"measure": m, "solved": solved, "time": f"2021-09-06T23:{i:02d}:00"}
            for i, (raw, (m, solved)) in enumerate(images.items())}
    return {"key": key, "label": key.replace("_", " / "), "judged": judge_group(rows, make_settings(
        quality=quality).quality if quality else make_settings().quality)}


def test_nothing_to_say():
    assert quality_checks([group("sept06_H", {f"/raw/{i}.fits": (good(), True) for i in range(3)})]) == []


def test_rejections_and_flags():
    g = group("sept06_H", {"/raw/a.fits": (good(), True), "/raw/b.fits": (good(), True),
                           "/raw/c.fits": (good(fwhm_px=6.0), True),
                           "/raw/d.fits": (good(n_stars=40, background_adu=3000.0), True),
                           "/raw/e.fits": (good(ellipticity=0.45), True),
                           "/raw/f.fits": (good(fwhm_px=9.0), False)},          # no WCS: not counted here
              reject_on=["fwhm", "stars"])                                   # elongation only flagged
    items = quality_checks([g])
    assert [(i.check, i.severity) for i in items] == [("P6", "warning")] * 3
    rej, bg, trail = items
    assert rej.message == ("sept06 / H : 2/5 image(s) écartée(s) avant la photométrie — FWHM trop forte (1) ; "
                           "trop peu d'étoiles (1)")
    assert rej.files == ["/raw/c.fits", "/raw/d.fits"] and "autofocus" in rej.advice and "nuages" in rej.advice
    assert rej.data == {"group": "sept06_H", "n_rejected": 2, "criteria": {"fwhm": 1, "stars": 1}}
    assert bg.message == ("sept06 / H : fond de ciel anormal sur 1/5 image(s) (jusqu'à 3000 ADU) — gardée(s) : "
                          "ajouter « background » à quality.reject_on pour les écarter")
    assert "Lune" in bg.advice and bg.files == ["/raw/d.fits"]
    assert "ellipticité jusqu'à 0.45" in trail.message and "guidage" in trail.advice
    rows = rejected_rows([g])
    assert [(r["raw"], r["reasons"]) for r in rows] == [
        ("/raw/c.fits", ["FWHM 6.00 px > 1.8 × la médiane du groupe (2.50 px)"]),
        ("/raw/d.fits", ["40 étoiles détectées < 50 % de la meilleure image (300)"])]   # the flag is not a reason


def test_every_image_rejected_is_an_error_and_worst_values():
    g = group("oct08_S", {"/raw/a.fits": (ImageMeasure.failed("illisible"), True),
                          "/raw/b.fits": (good(fwhm_px=None, n_stars=0), True)})
    (item,) = quality_checks([g])
    assert item.severity == "error" and "2/2 image(s)" in item.message
    assert "mesure impossible (1)" in item.message and "aucune étoile mesurable (1)" in item.message
    flagged = group("x_H", {"/raw/a.fits": (good(), True), "/raw/b.fits": (good(), True),
                            "/raw/c.fits": (good(fwhm_px=6.0, n_stars=100, saturated_frac=0.02), True)},
                    reject_on=[])
    msgs = {i.data["criterion"]: i.message for i in quality_checks([flagged])}
    assert "FWHM jusqu'à 6.00 px" in msgs["fwhm"] and "jusqu'à 100 étoiles seulement" in msgs["stars"]
    assert "2.000 % de pixels" in msgs["saturation"]


def test_trails_are_reported_never_rejected():
    """Issue #29: frames crossed by a trail (warning, kept) and frames that could not be searched (info)."""
    rows = {f"/raw/{i}.fits": {"measure": good(), "solved": True, "time": f"2021-09-06T23:0{i}:00"} for i in range(4)}
    judged = judge_group(rows, make_settings().quality)
    t = Trail(0, 0, 300, 400, 2.0)
    judged = with_trails(judged, {"/raw/0.fits": TrailSearch((t, t), 3).to_dict(),
                                  "/raw/1.fits": TrailSearch(n_neighbours=3).to_dict(),
                                  "/raw/2.fits": TrailSearch.failed("image calibrée illisible").to_dict()})
    assert judged["n_trail_images"] == 1 and judged["n_trails"] == 2 and judged["n_ok"] == 4
    assert judged["images"]["/raw/3.fits"]["trail_search"] is None          # not searched (not kept, say)
    assert group_summary("g", "sept06 / H", judged)["n_trail_images"] == 1
    warn, info = quality_checks([{"key": "g", "label": "sept06 / H", "judged": judged}])
    assert warn.severity == "warning" and warn.files == ["/raw/0.fits"] and warn.data["n_trails"] == 2
    assert warn.message == ("sept06 / H : traînée(s) de satellite ou d'avion sur 1/4 image(s) (2 traînée(s), "
                            "jusqu'à 500 px) — gardée(s) : mesures touchées marquées « trail »")
    assert "comparaison" in warn.advice and "courbes de lumière" in warn.impact
    assert info.severity == "info" and info.files == ["/raw/2.fits"]
    assert "traînées non cherchées sur 1/4 image(s) — image calibrée illisible (1)" in info.message
