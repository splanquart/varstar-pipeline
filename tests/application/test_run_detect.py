"""Use case « detect » with fakes: outputs, candidates with positions, cache, missing light curves."""

import numpy as np

from builders import LC_JD0, make_settings, simulate_lightcurves
from fakes import FakeCurvePlotter, FakeProvenance, InMemoryArtifactStore, RecordingReporter
from varstar.application.catalog import STARS_REL
from varstar.application.detect import (CANDIDATE_COLUMNS, CANDIDATES_REL, KNOWN_REL, MANIFEST_REL, SUMMARY_REL,
                                        VARIABILITY_REL, load_variability, period_text, run_detect)
from varstar.application.differential import LIGHTCURVES_REL
from varstar.application.differential import MANIFEST_REL as DIFFERENTIAL_MANIFEST_REL
from varstar.application.vsx import SUMMARY_REL as VSX_SUMMARY_REL
from varstar.application.vsx import VSX_REL
from varstar.domain.detection import VARIABILITY_COLUMNS
from varstar.domain.periods import PeriodResult
from varstar.domain.vsx import KNOWN_COLUMNS, VSX_COLUMNS


def sinusoid(t, night, band):
    return 0.1 * np.sin(2 * np.pi * (t - LC_JD0) / 0.1)


SIGNALS = {0: sinusoid, 3: sinusoid}            # star 3 is contaminated: to confirm


class Env:
    def __init__(self, cfg=None, table=None):
        self.cfg = cfg or make_settings()
        self.store, self.prov, self.reporter = InMemoryArtifactStore(), FakeProvenance(), RecordingReporter()
        self.store.write_table(LIGHTCURVES_REL, table if table is not None else
                               simulate_lightcurves(signal=SIGNALS, contaminated=(3,)))
        self.store.write_json(DIFFERENTIAL_MANIFEST_REL, {"fingerprint": "dif-1"})
        self.store.write_csv(STARS_REL, ["source_id", "ra", "dec"], [{"source_id": "1000", "ra": 60.1, "dec": 36.2}])

    def vsx(self, rows, status="ok"):
        """catalog/vsx.json and catalog/vsx.csv, as the step « catalog » writes them."""
        self.store.write_json(VSX_SUMMARY_REL, {"status": status, "source": "VSX fake", "fingerprint": "vsx-1",
                                                "reason": "" if status == "ok" else "serveurs muets"})
        self.store.write_csv(VSX_REL, VSX_COLUMNS, rows)

    def run(self, **kw):
        return run_detect(self.cfg, store=self.store, provenance=self.prov, progress=self.reporter.progress, **kw)


def vsx_row(sid, name, amp, period, **kw):
    return {"vsx_oid": "1", "vsx_name": name, "ra": 60.0, "dec": 36.0, "vsx_type": kw.get("type", "EW"),
            "vsx_max": 11.0, "vsx_band": "V", "vsx_amplitude": amp, "vsx_period": period, "source_id": sid,
            "match": "gaia_id", "sep_arcsec": 0.1}


def test_outputs():
    env = Env()
    res = env.run()
    assert not res["skipped"] and res["n_candidates"] == 1 and res["n_to_confirm"] == 1
    assert res["n_unconfirmed"] == 0 and res["to_confirm_reasons"] == {"contamination": 1, "level_c": 0}
    assert res["n_measures"] == res["n_valid"] == 200 * 30 and res["n_star_filters"] == 400
    assert set(res["filters"]) == {"H", "S"} and res["filters"]["S"]["n_candidate"] == 1
    assert res["settings"]["n_sigma"] == 5.0 and "pending" not in res
    t = load_variability(env.store)
    assert list(t) == [*VARIABILITY_COLUMNS, "identification", "vsx_name", "vsx_type"] and len(t["source_id"]) == 400
    rows = env.store.read_csv(CANDIDATES_REL)
    assert list(rows[0]) == list(CANDIDATE_COLUMNS)
    # Candidates first, one row per filter; RA/Dec from the catalogue when known.
    assert [(r["source_id"], r["filter"], r["status"]) for r in rows] == [
        ("1000", "H", "candidate"), ("1000", "S", "candidate"), ("1003", "H", "to_confirm"),
        ("1003", "S", "to_confirm")]
    assert (rows[0]["ra"], rows[0]["dec"]) == ("60.1", "36.2") and rows[2]["ra"] == ""
    assert rows[2]["doubts"] == "contamination" and "contaminée" in rows[2]["reason"]
    assert float(rows[0]["stetson_j"]) > 3 and rows[0]["confirmations"] == "filters;stetson"
    # Without the VSX list (step « catalog » not run again): never « new ».
    assert {r["identification"] for r in rows} == {"unchecked"} and rows[0]["vsx_name"] == ""
    assert "VSX non consulté : identification impossible" in rows[0]["reason"]
    assert res["vsx"]["status"] == "absent" and "relancer l'étape « catalog »" in res["vsx"]["note"]
    assert any("candidates « VSX non consulté »" in n for n in res["notes"])
    assert env.store.read_csv(KNOWN_REL) == []
    # Periodogram of the candidate and of the star to confirm: a 0.1 d sinusoid over 0.1 d, said to be unsure.
    per = {p["source_id"]: p for p in res["periods"]["stars"]}
    assert set(per) == {"1000", "1003"} and res["periods"]["n_searched"] == 2
    assert abs(per["1000"]["period_days"] - 0.1) < 0.01 and per["1000"]["significant"]
    assert per["1000"]["warnings"][0].startswith("moins de deux cycles")
    assert rows[0]["period_significant"] == "true" and abs(float(rows[0]["period_days"]) - 0.1) < 0.01
    assert "période 2,4" in rows[0]["reason"] and rows[0]["figure"] == "" and res["figures"] == []
    assert env.store.read_json(SUMMARY_REL)["fingerprint"] == env.store.read_json(MANIFEST_REL)["fingerprint"]
    assert env.reporter.lines == ["  indices de variabilité : 6000/6000 mesure(s) valide(s), 200 étoile(s) …",
                                  "  périodogrammes de Lomb–Scargle : 2 étoile(s) …",
                                  f"  1 candidate(s), 1 à confirmer, 0 sans confirmation → {CANDIDATES_REL}",
                                  "  périodogrammes : 2/2 période(s) significative(s)"]
    rec = env.prov.records["detect"]
    assert rec["differential"] == "dif-1" and rec["n_candidates"] == 1


def test_cache_force_and_changes():
    env = Env()
    env.run()
    again = env.run()
    assert again["skipped"] and again["n_candidates"] == 1
    assert env.reporter.lines[-1] == "  détection de variabilité inchangée"
    assert not env.run(force=True)["skipped"]
    env.store.write_json(DIFFERENTIAL_MANIFEST_REL, {"fingerprint": "dif-2"})       # new light curves
    assert not env.run()["skipped"]
    env.cfg = make_settings(detection={"n_sigma_envelope": 4.0})                   # new settings
    assert not env.run()["skipped"]


def test_missing_or_old_light_curves():
    env = Env()
    env.store.tables.pop(LIGHTCURVES_REL)
    res = env.run()
    assert "courbes de lumière absentes" in res["error"] and res["n_candidates"] == 0
    assert not env.store.exists(VARIABILITY_REL)
    old = simulate_lightcurves()
    old.pop("trail")
    res = Env(table=old).run()
    assert "version antérieure, sans trail" in res["error"]


def test_no_star_with_enough_points():
    env = Env(cfg=make_settings(detection={"min_points": 100}))
    res = env.run()
    assert res["n_star_filters"] == 0 and "detection.min_points" in res["notes"][0]
    assert env.store.read_csv(CANDIDATES_REL) == []


def test_known_variables_labels_coherence_and_figures():
    env = Env()
    env.vsx([vsx_row("1000", "V1000 Per", 0.2, 0.1), vsx_row("1010", "Faint ROT", 0.005, "", type="ROT"),
             vsx_row("1020", "Long SR", 0.5, 300.0, type="SR"), vsx_row("999", "Outside", 0.3, 1.0),
             vsx_row("", "Unmatched", 0.3, 1.0)])
    plotter = FakeCurvePlotter()
    res = env.run(plotter=plotter)
    rows = env.store.read_csv(CANDIDATES_REL)
    by = {(r["source_id"], r["filter"]): r for r in rows}
    known, new = by[("1000", "H")], by[("1003", "H")]
    assert known["identification"] == "known" and known["vsx_name"] == "V1000 Per" and known["vsx_type"] == "EW"
    assert known["vsx_period"] == "0.1" and known["vsx_amplitude"] == "0.2" and known["vsx_band"] == "V"
    assert "variable connue VSX : V1000 Per (EW, P = 0,1 j, ampl. 0,2 V)" in known["reason"]
    assert new["identification"] == "new" and "absente de VSX : nouvelle candidate" in new["reason"]
    t = load_variability(env.store)
    assert t["vsx_name"][t["source_id"] == "1010"].tolist() == ["Faint ROT", "Faint ROT"]
    kv = {r["vsx_name"]: r for r in env.store.read_csv(KNOWN_REL)}
    assert list(next(iter(kv.values()))) == list(KNOWN_COLUMNS) and set(kv) == {"V1000 Per", "Faint ROT", "Long SR",
                                                                                "Outside"}
    assert kv["V1000 Per"]["outcome"] == "detected" and kv["V1000 Per"]["expected"] == "true"
    assert kv["Faint ROT"]["outcome"] == "below" and "sous le seuil" in kv["Faint ROT"]["reason"]
    assert kv["Long SR"]["expected"] == "false" and "plus longue que la durée couverte" in kv["Long SR"]["reason"]
    assert kv["Outside"]["outcome"] == "not_measured"
    v = res["vsx"]
    assert (v["status"], v["n_known_candidates"], v["n_new_candidates"]) == ("ok", 1, 1)
    assert (v["n_measured"], v["n_detected"], v["n_expected"], v["n_expected_missed"]) == (3, 1, 1, 0)
    assert v["outcomes"] == {"below": 2, "detected": 1, "not_measured": 1}
    # One figure per candidate and star to confirm, folded at the significant period.
    assert res["figures"] == ["results/folded/1000.png", "results/folded/1003.png"]
    assert env.store.blobs["results/folded/1000.png"].startswith(b"\x89PNG")
    plot = next(p for p in plotter.plots if p.title.startswith("Gaia DR3 1000"))
    assert plot.title == "Gaia DR3 1000 = V1000 Per (EW, P = 0,1 j, ampl. 0,2 V) — candidate"
    assert plot.folded and plot.frequency.size
    assert known["figure"] == "results/folded/1000.png"
    assert any(line.startswith("  VSX : 1 connue(s) et 1 nouvelle(s)") for line in env.reporter.lines)
    assert env.reporter.lines[-1] == "  périodogrammes : 2/2 période(s) significative(s) → results/folded/"
    # A new VSX list changes the result: computed again.
    assert env.run(plotter=plotter)["skipped"]
    env.vsx([vsx_row("1003", "V1003", 0.2, 0.1)])
    env.store.write_json(VSX_SUMMARY_REL, {"status": "ok", "fingerprint": "vsx-2"})
    assert env.run(plotter=plotter)["vsx"]["n_known_candidates"] == 1


def test_unreachable_vsx_and_no_periodogram():
    env = Env(cfg=make_settings(detection={"lomb_scargle": False}))
    env.vsx([vsx_row("1000", "V1000 Per", 0.2, 0.1)], status="unavailable")
    res = env.run(plotter=FakeCurvePlotter())
    rows = env.store.read_csv(CANDIDATES_REL)
    assert {r["identification"] for r in rows} == {"unchecked"} and rows[0]["vsx_name"] == ""
    assert "liste VSX inaccessible (serveurs muets)" in res["vsx"]["note"]
    assert res["periods"] == {"settings": None, "n_searched": 0, "n_significant": 0, "stars": []}
    assert rows[0]["period_days"] == "" and rows[0]["period_significant"] == ""
    assert res["figures"] == ["results/folded/1000.png", "results/folded/1003.png"]


def test_period_texts():
    none = PeriodResult("1", 5, 1, 0.01, warnings=["trop peu de mesures"])
    assert period_text(none) == "pas de périodogramme (trop peu de mesures)"
    weak = PeriodResult("1", 30, 1, 0.1, period_days=2.5, power=0.1, fap=0.3)
    assert period_text(weak) == "pas de période significative (meilleure : 2,50000 j, fausse alarme 0.3)"
    good = PeriodResult("1", 30, 1, 0.1, period_days=0.04, fap=1e-9, significant=True, warnings=["alias"])
    assert period_text(good) == "période 0,960 h (fausse alarme 1e-09) — alias"
