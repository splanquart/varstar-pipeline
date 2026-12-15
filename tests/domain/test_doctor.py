"""Rules of « varstar doctor »: severity of each fact, and the fix proposed."""

import pytest

from varstar.domain.doctor import (ERROR, OK, REASON_MAX, SKIPPED, TOOLS, WARNING, Diagnostic, FolderProbe,
                                   ServerProbe, SirilProbe, check_catalog_file, check_config, check_library,
                                   check_packages, check_python, check_server, check_siril, plural, skipped_servers,
                                   summarize_gaia, summarize_vsx, verdict)

UP = ServerProbe("up.org", None, 1.25)
DOWN = ServerProbe("down.org", "erreur HTTP 500", 0.1)


@pytest.mark.parametrize("version, severity", [((3, 10, 9), ERROR), ((3, 11, 0), OK), ((3, 14, 2), OK)])
def test_python(version, severity):
    assert check_python(version).severity == severity


def test_packages():
    assert check_packages({"numpy": "2.0", "scipy": "1.0"}).severity == OK
    missing = check_packages({"numpy": "2.0", "scipy": None})
    assert missing.severity == ERROR and "scipy" in missing.problem and "numpy" not in missing.problem
    assert check_packages({}).severity == WARNING


def test_config():
    assert [d.severity for d in check_config("c.yaml", None, None)] == [OK]
    assert [d.severity for d in check_config(None, None, None)] == [OK]
    bad, = check_config("c.yaml", "Configuration invalide : x.y", None)
    assert bad.severity == ERROR and "x.y" in bad.problem and bad.advice
    ignored = check_config(None, None, "config.yaml")[-1]
    assert ignored.severity == WARNING and "-c config.yaml" in ignored.advice


@pytest.mark.parametrize("probe, severity, text", [
    (SirilProbe("/s", False), ERROR, "introuvable"),
    (SirilProbe("/s", True, problem="Permission denied"), ERROR, "Permission denied"),
    (SirilProbe("/s", True), WARNING, "illisible"),
    (SirilProbe("/s", True, "1.2.6", (1, 2, 6)), ERROR, "1.2.6"),
    (SirilProbe("/s", True, "1.4.0-beta3", (1, 4, 0)), OK, ""),
    (SirilProbe("/s", True, "1.10.0", (1, 10, 0)), OK, "")])
def test_siril(probe, severity, text):
    d = check_siril(probe)
    assert d.severity == severity and text in d.problem
    assert bool(d.advice) == bool(d.problem) == (severity != OK)
    assert severity != OK or (d.state, d.detail) == (probe.version, "/s")


def test_missing_siril_names_the_one_found_elsewhere():
    d = check_siril(SirilProbe("/s", False, alternative="/opt/siril-cli"))
    assert "paths.siril_cli: /opt/siril-cli" in d.advice


def test_library():
    assert check_library(FolderProbe("/lib", True)).state == "accessible"
    new = check_library(FolderProbe("/lib", False))
    assert new.severity == OK and new.state == "à créer"
    bad = check_library(FolderProbe("/lib", True, "Permission denied"))
    assert bad.severity == ERROR and "Permission denied" in bad.problem and "paths.library" in bad.advice


def test_server_lines_say_what_works_and_what_does_not():
    up, down = check_server(UP), check_server(DOWN)
    assert (up.severity, up.name, up.state, up.detail) == (OK, "up.org", "répond", "1,2 s")
    assert (down.severity, down.name, down.state, down.detail) == (WARNING, "down.org", "en panne", "erreur HTTP 500")
    assert check_server(ServerProbe("h")).detail == ""
    long = check_server(ServerProbe("h", "x" * 200)).detail
    assert len(long) == REASON_MAX and long.endswith("…")


def test_one_working_server_is_enough_and_vsx_never_blocks():
    for summarize in (summarize_gaia, summarize_vsx):
        d = summarize([DOWN, UP])
        assert (d.severity, d.state, d.detail, d.problem) == (OK, "1 serveur sur 2", "un seul suffit", "")
        assert summarize([UP, UP]).state == "2 serveurs sur 2"
    for down in ([DOWN, DOWN], []):
        assert summarize_gaia(down).severity == ERROR and summarize_vsx(down).severity == WARNING
        assert summarize_gaia(down).problem and summarize_vsx(down).advice


def test_catalog_file():
    assert check_catalog_file("catalog.source", "g.csv", None).severity == OK
    assert check_catalog_file("catalog.source", "g.csv", "illisible").severity == ERROR
    assert check_catalog_file("catalog.vsx_source", "v.csv", "illisible", required=False).severity == WARNING


def test_plural():
    assert [plural(n, "serveur") for n in (0, 1, 2)] == ["0 serveur", "1 serveur", "2 serveurs"]
    assert plural(1, "point à surveiller") == "1 point à surveiller"
    assert plural(3, "erreur à corriger") == "3 erreurs à corriger"


def test_verdict():
    fine = Diagnostic(OK, TOOLS, "a", "ok")
    warning = Diagnostic(WARNING, TOOLS, "b", "bof", problem="b", advice="x")
    error = Diagnostic(ERROR, TOOLS, "c", "non", problem="c", advice="y")
    assert (verdict([fine]).severity, verdict([fine]).title) == (OK, "Tout est prêt")
    assert verdict([fine, warning]).title == "Prêt à lancer, 1 point à surveiller"
    v = verdict([warning, error, fine, warning])
    assert v.severity == ERROR and v.title == "Pas prêt : 1 erreur à corriger, 2 points à surveiller"
    assert v.problems == (error, warning, warning)


def test_a_server_down_beside_a_working_one_is_not_counted():
    v = verdict([summarize_gaia([DOWN, UP]), check_server(DOWN), check_server(UP)])
    assert v.severity == OK and v.problems == ()


def test_verdict_never_says_ready_when_something_was_not_checked():
    skipped = skipped_servers("VSX")
    assert skipped.severity == SKIPPED
    assert verdict([skipped]).title == "Aucun problème trouvé (1 contrôle non fait)"
    assert verdict([skipped, skipped]).title.endswith("(2 contrôles non faits)")
