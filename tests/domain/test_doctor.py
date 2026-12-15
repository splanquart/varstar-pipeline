"""Rules of « varstar doctor »: severity of each fact, and the fix proposed."""

import pytest

from varstar.domain.doctor import (ERROR, INFO, OK, WARNING, Diagnostic, FolderProbe, ServerProbe, SirilProbe,
                                   check_catalog_file, check_config, check_library, check_packages, check_python,
                                   check_server, check_siril, counts, summarize_gaia, summarize_vsx)

UP = ServerProbe("up.org", None, 1.25)
DOWN = ServerProbe("down.org", "erreur HTTP 500", 0.1)


@pytest.mark.parametrize("version, severity", [((3, 10, 9), ERROR), ((3, 11, 0), OK), ((3, 14, 2), OK)])
def test_python(version, severity):
    assert check_python(version).severity == severity


def test_packages():
    assert check_packages({"numpy": "2.0", "scipy": "1.0"}).severity == OK
    missing = check_packages({"numpy": "2.0", "scipy": None})
    assert missing.severity == ERROR and "scipy" in missing.message and "numpy" not in missing.message
    assert check_packages({}).severity == WARNING


def test_config():
    assert [d.severity for d in check_config("c.yaml", None, None)] == [OK]
    assert [d.severity for d in check_config(None, None, None)] == [OK]
    bad, = check_config("c.yaml", "Configuration invalide : x.y", None)
    assert bad.severity == ERROR and "x.y" in bad.message and bad.advice
    ignored = check_config(None, None, "config.yaml")[-1]
    assert ignored.severity == WARNING and "-c config.yaml" in ignored.advice


@pytest.mark.parametrize("probe, severity, text", [
    (SirilProbe("/s", False), ERROR, "introuvable"),
    (SirilProbe("/s", True, problem="Permission denied"), ERROR, "Permission denied"),
    (SirilProbe("/s", True), WARNING, "illisible"),
    (SirilProbe("/s", True, "1.2.6", (1, 2, 6)), ERROR, "1.2.6"),
    (SirilProbe("/s", True, "1.4.0-beta3", (1, 4, 0)), OK, "1.4.0-beta3"),
    (SirilProbe("/s", True, "1.10.0", (1, 10, 0)), OK, "1.10.0")])
def test_siril(probe, severity, text):
    d = check_siril(probe)
    assert d.severity == severity and text in d.message and "/s" in d.message
    assert bool(d.advice) == (severity != OK)


def test_missing_siril_names_the_one_found_elsewhere():
    d = check_siril(SirilProbe("/s", False, alternative="/opt/siril-cli"))
    assert "paths.siril_cli: /opt/siril-cli" in d.advice


def test_library():
    assert check_library(FolderProbe("/lib", True)).severity == OK
    new = check_library(FolderProbe("/lib", False))
    assert new.severity == OK and "sera créée" in new.message
    bad = check_library(FolderProbe("/lib", True, "Permission denied"))
    assert bad.severity == ERROR and "paths.library" in bad.advice


def test_server_lines_say_what_works_and_what_does_not():
    up, down = check_server("VSX", UP), check_server("VSX", DOWN)
    assert up.severity == OK and "up.org : fonctionne" in up.message and "1,2 s" in up.message
    assert down.severity == WARNING and "down.org : ne fonctionne pas (erreur HTTP 500)" in down.message
    assert check_server("VSX", ServerProbe("h")).message.endswith("(réponse)")


def test_one_working_server_is_enough_and_vsx_never_blocks():
    for summarize in (summarize_gaia, summarize_vsx):
        d = summarize([DOWN, UP])
        assert d.severity == OK and "1 serveur(s) sur 2" in d.message
    for down in ([DOWN, DOWN], []):
        assert summarize_gaia(down).severity == ERROR and summarize_vsx(down).severity == WARNING


def test_catalog_file():
    assert check_catalog_file("catalog.source", "g.csv", None).severity == OK
    assert check_catalog_file("catalog.source", "g.csv", "illisible").severity == ERROR
    assert check_catalog_file("catalog.vsx_source", "v.csv", "illisible", required=False).severity == WARNING


def test_counts():
    assert counts([Diagnostic(OK, "a"), Diagnostic(ERROR, "b"), Diagnostic(OK, "c")]) == {
        OK: 2, INFO: 0, WARNING: 0, ERROR: 1}
