"""Use case « detect » with fakes: outputs, candidates with positions, cache, missing light curves."""

import numpy as np

from builders import LC_JD0, make_settings, simulate_lightcurves
from fakes import FakeProvenance, InMemoryArtifactStore, RecordingReporter
from varstar.application.catalog import STARS_REL
from varstar.application.detect import (CANDIDATE_COLUMNS, CANDIDATES_REL, MANIFEST_REL, SUMMARY_REL,
                                        VARIABILITY_REL, load_variability, run_detect)
from varstar.application.differential import LIGHTCURVES_REL
from varstar.application.differential import MANIFEST_REL as DIFFERENTIAL_MANIFEST_REL
from varstar.domain.detection import VARIABILITY_COLUMNS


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

    def run(self, **kw):
        return run_detect(self.cfg, store=self.store, provenance=self.prov, progress=self.reporter.progress, **kw)


def test_outputs():
    env = Env()
    res = env.run()
    assert not res["skipped"] and res["n_candidates"] == 1 and res["n_to_confirm"] == 1
    assert res["n_unconfirmed"] == 0 and res["to_confirm_reasons"] == {"contamination": 1, "level_c": 0}
    assert res["n_measures"] == res["n_valid"] == 200 * 30 and res["n_star_filters"] == 400
    assert set(res["filters"]) == {"H", "S"} and res["filters"]["S"]["n_candidate"] == 1
    assert res["settings"]["n_sigma"] == 5.0 and "#24" in res["pending"]
    t = load_variability(env.store)
    assert list(t) == list(VARIABILITY_COLUMNS) and len(t["source_id"]) == 400
    rows = env.store.read_csv(CANDIDATES_REL)
    assert list(rows[0]) == list(CANDIDATE_COLUMNS)
    # Candidates first, one row per filter; RA/Dec from the catalogue when known.
    assert [(r["source_id"], r["filter"], r["status"]) for r in rows] == [
        ("1000", "H", "candidate"), ("1000", "S", "candidate"), ("1003", "H", "to_confirm"),
        ("1003", "S", "to_confirm")]
    assert (rows[0]["ra"], rows[0]["dec"]) == ("60.1", "36.2") and rows[2]["ra"] == ""
    assert rows[2]["doubts"] == "contamination" and "contaminée" in rows[2]["reason"]
    assert float(rows[0]["stetson_j"]) > 3 and rows[0]["confirmations"] == "filters;stetson"
    assert env.store.read_json(SUMMARY_REL)["fingerprint"] == env.store.read_json(MANIFEST_REL)["fingerprint"]
    assert env.reporter.lines == ["  indices de variabilité : 6000/6000 mesure(s) valide(s), 200 étoile(s) …",
                                  f"  1 candidate(s), 1 à confirmer, 0 sans confirmation → {CANDIDATES_REL}"]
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
