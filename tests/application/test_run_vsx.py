"""Known variables at the end of the step « catalog » (issue #24): matching, cache, list disabled or unreachable."""

from builders import make_settings
from fakes import FakeProvenance, FakeVariableCatalog, InMemoryArtifactStore, RecordingReporter
from varstar.application.catalog import STARS_REL
from varstar.application.catalog import SUMMARY_REL as CATALOG_SUMMARY_REL
from varstar.application.vsx import (ABSENT, DISABLED, MANIFEST_REL, OK, UNAVAILABLE, VSX_REL,
                                     KnownVariables, load_known_variables, run_vsx)
from varstar.domain.vsx import VsxStars

STARS = [{"source_id": "100", "ra": 60.44, "dec": 36.11}, {"source_id": "200", "ra": 60.5, "dec": 36.2}]
ENTRIES = [{"vsx_oid": "1", "vsx_name": "Gaia DR3 100", "ra": 60.44, "dec": 36.11, "vsx_type": "EW", "vsx_max": 11.0,
            "vsx_band": "V", "vsx_min": 11.4, "vsx_min_band": "V", "vsx_period": 0.3},
           {"vsx_oid": "2", "vsx_name": "NSV 9", "ra": 60.5 + 2 / 3600, "dec": 36.2, "vsx_type": "SR"},
           {"vsx_oid": "3", "vsx_name": "Gaia DR3 999", "ra": 60.5, "dec": 36.2, "vsx_type": "ROT"}]


class Env:
    def __init__(self, catalog=None, cfg=None):
        self.cfg = cfg or make_settings()
        self.store, self.prov, self.reporter = InMemoryArtifactStore(), FakeProvenance(), RecordingReporter()
        self.catalog = catalog if catalog is not None else FakeVariableCatalog(VsxStars.from_rows(ENTRIES))
        self.store.write_json(CATALOG_SUMMARY_REL, {"fingerprint": "cat-1",
                                                    "cone": {"ra": 60.45, "dec": 36.15, "radius_deg": 0.5}})
        self.store.write_csv(STARS_REL, ["source_id", "ra", "dec"], STARS)

    def run(self, catalog="default", **kw):
        cat = self.catalog if catalog == "default" else catalog
        return run_vsx(self.cfg, catalog=cat, store=self.store, provenance=self.prov,
                       progress=self.reporter.progress, **kw)


def test_matches_and_outputs():
    env = Env()
    res = env.run()
    assert res["status"] == OK and not res["skipped"] and res["n_entries"] == 3 and res["n_gaia_named"] == 2
    assert (res["n_matched"], res["by_gaia_id"], res["by_position"], res["n_stars"]) == (2, 1, 1, 2)
    assert env.catalog.calls == [(60.45, 36.15, 0.5)]
    rows = env.store.read_csv(VSX_REL)
    assert [(r["vsx_name"], r["source_id"], r["match"]) for r in rows] == [
        ("Gaia DR3 100", "100", "gaia_id"), ("NSV 9", "200", "position"), ("Gaia DR3 999", "", "")]
    assert rows[0]["vsx_amplitude"] == "0.4" and rows[0]["vsx_period"] == "0.3"
    assert env.store.read_json(MANIFEST_REL)["fingerprint"] == res["fingerprint"]
    assert env.reporter.lines[-1].startswith("  2 variable(s) connue(s) VSX parmi les étoiles du catalogue (3 entrée(s)")
    assert env.prov.records["vsx"]["by_gaia_id"] == 1
    known = load_known_variables(env.store)
    assert known.checked and known.ids == ["100", "200"] and known.note() == "" and known.missing() == ""
    assert known.to_dict() == {"status": OK, "source": "VSX fake", "reason": "", "n_known": 2}


def test_cache_and_changes():
    env = Env()
    env.run()
    again = env.run()
    assert again["skipped"] and len(env.catalog.calls) == 1
    assert not env.run(force=True)["skipped"]
    env.cfg = make_settings(detection={"vsx_match_radius_arcsec": 1.0})          # NSV 9 is 1.6″ away: lost
    res = env.run()
    assert not res["skipped"] and res["by_position"] == 0


def test_disabled_list():
    env = Env()
    res = env.run(catalog=None)
    assert res["status"] == DISABLED and env.store.read_csv(VSX_REL) == []
    known = load_known_variables(env.store)
    assert not known.checked and known.ids == []
    assert known.note().startswith("liste VSX non consultée (catalog.vsx_source: none) : variables connues non exclues")
    assert env.run(catalog=None)["skipped"]                     # nothing to ask again


def test_unreachable_list_is_asked_again():
    env = Env(FakeVariableCatalog(error="liste VSX inaccessible — vizier : erreur HTTP 404"))
    res = env.run()
    assert res["status"] == UNAVAILABLE and "erreur HTTP 404" in res["reason"]
    assert env.store.read_csv(VSX_REL) == [] and not env.store.exists(MANIFEST_REL)
    assert not env.run()["skipped"] and len(env.catalog.calls) == 2
    known = load_known_variables(env.store)
    assert known.status == UNAVAILABLE and "inaccessible (liste VSX inaccessible" in known.note()


def test_without_catalogue_or_summary():
    env = Env()
    env.store.files.pop(CATALOG_SUMMARY_REL)
    res = env.run()
    assert res["status"] == UNAVAILABLE and "catalogue absent" in res["reason"] and env.catalog.calls == []
    assert load_known_variables(InMemoryArtifactStore()).status == ABSENT
    assert "relancer l'étape « catalog »" in KnownVariables(ABSENT).note()
    assert KnownVariables("other").missing() == "liste VSX : other"
