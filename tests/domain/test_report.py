"""Final report, pure part: formatting, figure data, vignettes and the sections built from the outputs."""

import math

import numpy as np
import pytest

from builders import REPORT_CAL, injection_summary, report_files, report_inputs
from varstar.domain.qa.model import QAItem
from varstar.domain.report import (Bullets, Checks, Details, Figure, Link, Paragraph, StarCard, Table, build_report,
                                   candidate_stars, cutout_frames, duration, extract, frame_zero_points, make_cutout,
                                   missing, mmag, night_quality, num, rms_mag_plots, running_median, sexagesimal,
                                   typical_curves)

ALL_FIGURES = frozenset({"results/plots/quality_2021-09-06.png", "results/plots/rms_mag_H.png",
                         "results/plots/rms_mag_S.png", "results/plots/cutouts/1000.png", "results/folded/1000.png"})


def blocks(report, anchor, kind=None):
    s = next(s for s in report.sections if s.anchor == anchor)
    return [b for b in s.blocks if kind is None or isinstance(b, kind)]


def texts(report, anchor):
    out = []
    for b in blocks(report, anchor):
        if isinstance(b, Paragraph):
            out.append(b.text)
        elif isinstance(b, Bullets):
            out += list(b.items)
    return out


# --------------------------------------------------------------------------- formatting


def test_numbers_in_french():
    assert num(0.1234) == "0,12" and num("1.5", 1) == "1,5" and num(0.02, 3, signed=True) == "+0,020"
    assert num(None) == num("") == num(float("nan")) == num("abc") == "—"
    assert mmag(0.0087) == "8,7 mmag" and mmag(None) == "—"
    assert duration(0.392379) == "9,417 h" and duration(6.2434) == "6,24340 j" and duration("") == "—"


@pytest.mark.parametrize("ra, dec, expected", [
    (59.89380821, 35.27188156, ("03:59:34.51", "+35:16:18.8")),
    (0.0, -0.5, ("00:00:00.00", "-00:30:00.0")),
    (359.9999999, -89.99999999, ("00:00:00.00", "-90:00:00.0")),       # rounding carries over
    ("", "36", ("—", "—")),
])
def test_sexagesimal(ra, dec, expected):
    assert sexagesimal(ra, dec) == expected


def test_missing_names_the_step():
    p = missing("les candidates", "detect")
    assert p.kind == "missing" and "Relancer l'étape « detect »" in p.text and "--from detect" in p.text


# --------------------------------------------------------------------------- figure data


def test_running_median():
    v = np.array([1.0, 100.0, 2.0, 3.0, np.nan, 4.0])
    assert running_median(v, 3).tolist() == [50.5, 2.0, 3.0, 2.5, 3.5, 4.0]
    assert np.isnan(running_median(np.array([np.nan]), 5)).all()
    assert running_median(v, 1).tolist()[:4] == [1.0, 100.0, 2.0, 3.0]


def test_typical_curves():
    mag = np.array([3.0, 1.0, 2.0, np.nan, 4.0])
    centre = np.array([0.3, 0.1, 0.2, 0.9, 0.4])
    m, env, thr = typical_curves(mag, centre, np.full(5, 0.01), 5.0, window=1, points=10)
    assert m.tolist() == [1.0, 2.0, 3.0, 4.0] and env.tolist() == [0.1, 0.2, 0.3, 0.4]
    assert np.allclose(thr, env + 0.05)
    m, *_ = typical_curves(np.arange(100.0), np.ones(100), np.ones(100), 5.0, window=5, points=3)
    assert m.tolist() == [0.0, 50.0, 99.0]
    assert all(a.size == 0 for a in typical_curves(np.array([np.nan]), np.array([1.0]), np.array([1.0]), 5.0))


def test_extract_pads_beyond_the_edges():
    img = np.arange(20.0).reshape(4, 5)
    win, x0, y0 = extract(img, 0.4, 3.2, half=1)
    assert (x0, y0) == (-1, 2) and win.shape == (3, 3)
    assert np.isnan(win[:, 0]).all() and np.isnan(win[2]).all()
    assert win[0, 1:].tolist() == [10.0, 11.0] and win[1, 1:].tolist() == [15.0, 16.0]
    win, *_ = extract(img, 50, 50, half=1)
    assert np.isnan(win).all()


def test_frame_zero_points():
    zps = frame_zero_points(report_files()["photometry/differential.json"])
    assert zps["/raw/light/S/SESSION_sept06/S_0.fits"] == (0.5, "rejected", "chute du point zéro (D1)")
    assert frame_zero_points(None) == {}


def test_night_quality():
    (nq,) = night_quality(report_inputs())
    assert (nq.night, nq.label, nq.rel) == ("2021-09-06", "sept06", "results/plots/quality_2021-09-06.png")
    assert np.allclose(nq.hours, 23 + np.arange(6) / 6)
    assert nq.band.tolist() == ["H", "H", "H", "S", "S", "S"]
    # Kept: quality ok and not rejected by the differential photometry (S 0), not unsolved (S 1).
    assert nq.kept.tolist() == [True, True, False, False, False, True]
    assert nq.zp_mag[0] == 0.02 and math.isnan(nq.zp_mag[2]) and nq.zp_mag[3] == 0.5
    assert math.isnan(nq.fwhm_arcsec[4])


def test_night_quality_after_midnight_and_without_quality():
    files = report_files()
    im = next(iter(files["quality/2021-09-06_H_300s.json"]["images"].values()))
    im["time"] = "2021-09-07T01:30:00"
    im2 = list(files["quality/2021-09-06_H_300s.json"]["images"].values())[1]
    im2["time"] = "pas une date"
    nq = night_quality(report_inputs(files))[0]
    assert nq.hours[-2] == 25.5 and math.isnan(nq.hours[-1])     # sorted, NaN last
    assert night_quality(report_inputs(quality={})) == []


def test_rms_mag_plots():
    inp = report_inputs()
    plots = rms_mag_plots(inp.variability, 5.0)
    assert [p.band for p in plots] == ["H", "S"] and plots[0].rel == "results/plots/rms_mag_H.png"
    h = plots[0]
    assert h.mag.size == 30 and h.known.sum() == 1 and (h.status == "candidate").sum() == 1
    assert h.curve_mag.size == 30 and np.all(h.scatter_threshold > h.scatter_envelope)
    assert rms_mag_plots(None, 5) == [] and rms_mag_plots({"source_id": np.array([])}, 5) == []
    v = dict(inp.variability)
    del v["identification"]
    v["status"] = np.array([None] * 60, dtype=object)
    p = rms_mag_plots(v, 3.0)[0]
    assert not p.known.any() and set(p.status.tolist()) == {""} and p.n_sigma == 3.0


def test_cutout_frames_take_the_sharpest_kept_image():
    files = report_files()
    files["quality/2021-09-06_S_300s.json"]["images"]["/raw/light/S/SESSION_sept06/S_0.fits"]["fwhm_px"] = 1.0
    frames = cutout_frames(report_inputs(files))
    assert frames["H"].calibrated == REPORT_CAL.format(band="H", i=1) and frames["H"].fwhm_px == 1.4
    assert frames["S"].calibrated == REPORT_CAL.format(band="S", i=2)      # S 0 rejected by D1, S 1 unsolved
    # Without differential photometry, the quality alone decides.
    assert cutout_frames(report_inputs(files, differential=None))["S"].calibrated == REPORT_CAL.format(band="S", i=0)


def test_make_cutout():
    frame = cutout_frames(report_inputs())["H"]
    img = np.zeros((50, 60), dtype=np.float32)
    c = make_cutout("7", frame, img, 10.3, 20.6, np.array([12.0, 59.0, 3.0]), np.array([21.0, 49.0, 30.0]),
                    {"k_aperture": 2.0, "annulus_in": 3, "annulus_out": 5}, half=5)
    assert c.image.shape == (11, 11) and (c.x, c.y) == pytest.approx((5.3, 4.6))
    assert c.others_x.tolist() == [7.0]          # the two others fall outside the vignette
    assert c.others_y.tolist() == [5.0] and c.r_aperture == 2.8 and c.r_out == pytest.approx(7.0)
    assert c.title == "Gaia DR3 7 — H, sept06, 23:10 UTC" and c.rel == "results/plots/cutouts/7.png"
    d = make_cutout("7", frame, img, 10, 20, np.array([]), np.array([]), {})
    assert d.r_aperture == pytest.approx(1.5 * 1.4) and d.image.shape == (61, 61)


def test_candidate_stars_keep_the_order_of_the_file():
    stars = candidate_stars(report_inputs().candidates)
    assert [s for s, _ in stars] == ["1000", "1003", "1004"] and [r["filter"] for r in stars[0][1]] == ["S", "H"]
    assert candidate_stars(None) == []


# --------------------------------------------------------------------------- sections


def test_report_sections_in_order():
    r = build_report(report_inputs(figures=ALL_FIGURES))
    assert [s.anchor for s in r.sections] == ["resume", "inventaire", "controles", "images", "qualite", "rms-mag",
                                              "candidates", "vsx", "sensibilite"]
    assert r.title == "Étoiles variables — NGC1499" and "06/12/2026 12:00" in r.subtitle
    assert r.footer[0] == "Rapport généré le 06/12/2026 12:00 par varstar 0.1.0."
    assert r.footer[-1] == "Logiciels : varstar 0.1.0, python 3.13."


def test_summary():
    r = build_report(report_inputs())
    t = texts(r, "resume")
    assert t[0] == "Données : 2 nuit(s) du 06/09/2021 au 12/09/2021, filtres H, O, S, 6 light(s)."
    assert t[1] == "Traité : 2 groupe(s) nuit × filtre (sept06) ; niveaux de calibration A × 2."
    assert t[2] == ("Images : 3/6 gardées pour la photométrie (1 écartée(s) par la qualité, 1 sans astrométrie, "
                    "1 par la photométrie différentielle).")
    assert t[3] == "Étoiles mesurées : H 5, S 5 ; 40 mesure(s) différentielle(s)."
    assert t[4] == ("Précision des étoiles de comparaison les plus brillantes (dispersion robuste) : H 12,3 mmag "
                    "(G 10–11).")
    assert t[5].startswith("Détection : 1 candidate(s), 2 à confirmer ; parmi elles : 1 variable(s) connue(s) et 2")
    assert t[6] == "Contrôles qualité : 1 erreur(s), 1 avertissement(s), 1 info(s)."
    assert t[7] == "Note : une note de la détection"


def test_summary_single_night_and_unchecked_vsx():
    files = report_files()
    files["inventory.json"]["light_groups"] = files["inventory.json"]["light_groups"][:2]
    files["results/detect.json"]["vsx"] = {"status": "unavailable"}
    t = texts(build_report(report_inputs(files)), "resume")
    assert t[0].startswith("Données : 1 nuit(s) le 06/09/2021,")
    assert "VSX non consulté : identification impossible" in t[5]


def test_inventory_table():
    (table,) = blocks(build_report(report_inputs()), "inventaire", Table)
    assert table.columns[-3:] == ("Niveau", "Traité", "Raisons")
    assert table.rows[0] == ("sept06", "06/09/2021", "H", "3", "300 s", "-12,0", "A", "oui", "—")
    # Only the reasons of the components below level A.
    assert table.rows[2][3:] == ("2", "300 s", "—", "B", "non", "darks d'une autre nuit")
    assert texts(build_report(report_inputs()), "inventaire")[-1] == ("Darks à refaire : 1 (liste : "
                                                                       "`varstar darks-todo`).")


def test_checks_section():
    b = blocks(build_report(report_inputs()), "controles")
    assert b[0].text.startswith("1 erreur(s), 1 avertissement(s), 1 info(s).")
    assert isinstance(b[1], Checks) and [i.check for i in b[1].items] == ["P6", "H1"]
    assert isinstance(b[2], Details) and b[2].summary == "1 information(s)"
    assert isinstance(b[2].blocks[0].items[0], QAItem)
    files = report_files()
    files["qa/qa.json"] = {"header": [{"check": "H11", "severity": "info", "message": "ok"}]}
    b = blocks(build_report(report_inputs(files)), "controles")
    assert b[1].text == "Aucune erreur ni aucun avertissement."


def test_rejected_and_flagged_images():
    tables = blocks(build_report(report_inputs()), "images", Table)
    assert [r[3] for r in tables[0].rows] == ["qualité", "photométrie différentielle", "astrométrie"]
    assert tables[0].rows[0] == ("sept06 / H", "H_2.fits", "23:20", "qualité", "FWHM 3.50 px > 1.5 × la médiane")
    assert tables[0].rows[1][4] == "chute du point zéro (D1)"
    assert tables[0].rows[2][4] == "image non résolue (A1)"
    assert tables[1].rows == (("sept06 / S", "S_0.fits", "23:30", "étoiles allongées ; 1 traînée(s) de satellite ou "
                                                                   "d'avion : mesures touchées marquées"),)


def test_no_rejected_image_and_no_differential():
    files = report_files()
    for key in ("quality/2021-09-06_H_300s.json", "quality/2021-09-06_S_300s.json"):
        for im in files[key]["images"].values():
            im.update(status="ok", reasons=[], trail_search={})
    del files["photometry/differential.json"]
    t = texts(build_report(report_inputs(files)), "images")
    assert t[0] == "Aucune image écartée." and t[-1].startswith("Photométrie différentielle absente")


def test_figures_only_when_drawn():
    r = build_report(report_inputs(figures=ALL_FIGURES), night_quality(report_inputs()),
                     rms_mag_plots(report_inputs().variability, 5.0))
    assert [f.rel for f in blocks(r, "qualite", Figure)] == ["results/plots/quality_2021-09-06.png"]
    assert [f.rel for f in blocks(r, "rms-mag", Figure)] == ["results/plots/rms_mag_H.png",
                                                              "results/plots/rms_mag_S.png"]
    assert r.figures() == ["results/plots/quality_2021-09-06.png", "results/plots/rms_mag_H.png",
                           "results/plots/rms_mag_S.png", "results/plots/cutouts/1000.png", "results/folded/1000.png"]
    # Not drawn (no figure given): no Figure block.
    r = build_report(report_inputs(), night_quality(report_inputs()), rms_mag_plots(report_inputs().variability, 5))
    assert r.figures() == []
    floor = blocks(r, "rms-mag", Table)[0]
    assert floor.rows[1] == ("H", "10–11", "3", "12,3 mmag", "11,0 mmag")


def test_quality_section_without_differential():
    inp = report_inputs(differential=None)
    t = texts(build_report(inp, night_quality(inp)), "qualite")
    assert "Relancer l'étape « differential »" in t[1]


def test_candidates_table():
    r = build_report(report_inputs(figures=ALL_FIGURES))
    (table,) = blocks(r, "candidates", Table)
    first = table.rows[0]
    assert first[0] == Link("1000", "etoile-1000") and first[1:5] == ("S", "candidate", "04:00:24.00", "+36:12:00.0")
    assert first[9] == "8,1"                         # the larger excess (range)
    assert first[13] == "2,782 h (fausse alarme 2e-07) ⚠" and first[14] == "V0001 Per (EW, 9,360 h)"
    assert table.rows[2][13:] == ("—", "nouvelle") and table.rows[3][3:5] == ("—", "—")
    assert table.rows[3][14] == "VSX non consulté"


def test_star_cards():
    r = build_report(report_inputs(figures=ALL_FIGURES, cutout_notes={"1004": "pas d'image"}))
    cards = blocks(r, "candidates", StarCard)
    c = cards[0]
    assert (c.anchor, c.title, c.status) == ("etoile-1000", "Gaia DR3 1000 — candidate", "candidate")
    assert c.facts[1] == "Identification : variable connue VSX V0001 Per, type EW, période 9,360 h, amplitude 0,20 V."
    assert c.facts[2].startswith("Période Lomb–Scargle : 2,782 h (fausse alarme 2e-07) — moins de deux cycles")
    assert c.facts[3].startswith("S (candidate, 12 mesures, 1 nuit(s)) : au-dessus")
    assert [f.width for f in c.figures] == ["small", ""]
    assert cards[1].facts[2] == "Pas de période significative (meilleure fausse alarme 0.4)."
    assert cards[1].title == "Gaia DR3 1003 — à confirmer" and cards[1].facts[1] == "Identification : nouvelle."
    assert cards[2].facts[-1] == "Vignette indisponible : pas d'image."


def test_candidates_missing_or_failed():
    t = texts(build_report(report_inputs(detect=None)), "candidates")
    assert "Relancer l'étape « detect »" in t[0]
    t = texts(build_report(report_inputs(detect={"error": "courbes absentes"})), "candidates")
    assert t[1] == "Raison donnée par l'étape : courbes absentes"
    files = report_files()
    files["results/candidates.csv"] = (files["results/candidates.csv"][0], [])
    assert texts(build_report(report_inputs(files)), "candidates")[-1] == "Aucune candidate."


def test_known_variables():
    r = build_report(report_inputs())
    t = texts(r, "vsx")
    assert t[0].startswith("2 étoile(s) du catalogue sont des variables connues (VSX fake) ; 2 mesurée(s), 1 ressortent.")
    assert "Attendues d'après l'amplitude et la période VSX : 1, dont 1 manquée(s)." in t[0]
    assert t[0].endswith("Répartition : sous le seuil 1, ressort 1.")
    (table,) = blocks(r, "vsx", Table)
    assert [row[0] for row in table.rows] == ["V0001 Per", "V0002 Per"]      # V0003: below, not expected
    assert table.rows[0][6:8] == ("ressort", "inconnu") and table.rows[1][6:8] == ("sous le seuil", "oui")


def test_known_variables_unchecked_or_missing():
    t = texts(build_report(report_inputs(detect={"vsx": {"status": "unavailable", "reason": "serveurs muets"}})),
              "vsx")
    assert t == ["Liste VSX non consultée : serveurs muets. Aucune candidate ne peut être dite « nouvelle »."]
    assert "Relancer l'étape « detect »" in texts(build_report(report_inputs(detect=None)), "vsx")[0]


def test_empty_workdir():
    r = build_report(report_inputs(files={}))
    assert r.title == "Étoiles variables — work" and r.figures() == []
    kinds = {s.anchor: [b.kind for b in s.blocks if isinstance(b, Paragraph)] for s in r.sections}
    assert kinds.pop("sensibilite") == ["note"]                           # « varstar inject » is not a step
    assert all("missing" in k for k in kinds.values())
    assert len(r.footer) == 3


def test_sensitivity():
    """Issue #26: detection rates of the injection test, one table per filter."""
    assert "varstar inject" in texts(build_report(report_inputs()), "sensibilite")[0]
    sec = next(s for s in build_report(report_inputs(injection=injection_summary())).sections
               if s.anchor == "sensibilite")
    assert "60 étoiles variables artificielles" in sec.blocks[0].text and "29 copies" in sec.blocks[0].text
    assert "au moins 99″" in sec.blocks[0].text and "(mesurées par filtre : H 58, S 57)" in sec.blocks[0].text
    (table,) = [b for b in sec.blocks if isinstance(b, Table)]
    assert table.columns == ("G", "0,05 mag", "0,20 mag", "1 fois sur 2", "9 fois sur 10")
    assert table.rows == (("9,0–10,0", "7/10", "10/10", "0,05 mag", "0,20 mag"),
                          ("13,0–14,0", "0/9", "—", "jamais", "jamais"))
    assert "Fausses alarmes (étoiles artificielles constantes) : 1/19" in table.caption
