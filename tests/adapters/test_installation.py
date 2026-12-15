"""``SystemInstallation``: real files and programs, catalogue servers faked."""

import os
import sys

import pytest

from varstar.adapters.installation import EMPTY, SystemInstallation


def script(path, body):
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return str(path)


def test_python_and_packages():
    probe = SystemInstallation()
    assert probe.python_version() == tuple(sys.version_info[:3])
    packages = probe.packages()
    assert packages["numpy"] and "pytest" not in packages


def test_packages_when_varstar_or_a_library_is_not_installed(monkeypatch):
    from importlib import metadata

    def absent(name):
        raise metadata.PackageNotFoundError(name)
    monkeypatch.setattr(metadata, "requires", lambda name: ["numpy>=1", 'pytest; extra == "dev"'])
    monkeypatch.setattr(metadata, "version", absent)
    assert SystemInstallation().packages() == {"numpy": None}
    monkeypatch.setattr(metadata, "requires", absent)
    assert SystemInstallation().packages() == {}


def test_siril_versions(tmp_path):
    probe = SystemInstallation()
    old = probe.siril(script(tmp_path / "old", "echo siril 1.2.6"))
    assert (old.found, old.version, old.release, old.problem) == (True, "1.2.6", (1, 2, 6), None)
    odd = probe.siril(script(tmp_path / "odd", "echo bonjour"))
    assert odd.found and odd.version is None and odd.release is None and odd.problem is None
    assert sorted(p.name for p in tmp_path.iterdir()) == ["odd", "old"]      # nothing written


def test_siril_that_cannot_run(tmp_path):
    plain = tmp_path / "plain"
    plain.write_text("x")
    for path in (plain, tmp_path):
        p = SystemInstallation().siril(str(path))
        assert p.found and p.problem


def test_missing_siril_looks_in_the_path(tmp_path, monkeypatch):
    found = script(tmp_path / "siril-cli", "echo siril 1.4.5")
    monkeypatch.setenv("PATH", str(tmp_path))
    real = os.access
    monkeypatch.setattr(os, "access", lambda p, m: str(p).startswith(str(tmp_path)) and real(p, m))
    p = SystemInstallation().siril(str(tmp_path / "absent"))
    assert not p.found and p.alternative == found


def test_folder_is_neither_created_nor_changed(tmp_path):
    probe = SystemInstallation()
    here, new = probe.folder(str(tmp_path)), probe.folder(str(tmp_path / "a" / "b"))
    assert here.exists and here.problem is None
    assert not new.exists and new.problem is None
    assert list(tmp_path.iterdir()) == []


def test_folder_problems(tmp_path):
    (tmp_path / "file").write_text("")
    probe = SystemInstallation()
    assert "pas un dossier" in probe.folder(str(tmp_path / "file")).problem
    assert probe.folder(str(tmp_path / "file" / "sub")).problem


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
def test_read_only_folder(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        assert SystemInstallation().folder(str(locked)).problem
        assert "locked" in SystemInstallation().folder(str(locked / "new")).problem
    finally:
        locked.chmod(0o755)


def test_servers_receive_a_real_query_and_an_empty_answer_is_a_failure():
    asked = []

    def gaia(url, query):
        asked.append((url, query))
        return {"source_id": [], "ra": [], "dec": [], "phot_g_mean_mag": []}, False
    probe = SystemInstallation(gaia_fetch=gaia, vsx_fetch=lambda *a: "#Table\tB_vsx_vsx:\n")
    assert probe.gaia_server("https://g.org/tap").problem == EMPTY
    assert probe.vsx_server("https://v.org").problem == EMPTY
    assert asked[0][0] == "https://g.org/tap" and "gaiadr3.gaia_source" in asked[0][1]


def test_each_catalogue_has_its_own_timeout(monkeypatch):
    """60 s for Gaia (limit of the ESA archive), 15 s for VSX, down to the HTTP request and the message."""
    import requests
    waited = []

    def silent(self, *args, **kwargs):
        waited.append(kwargs["timeout"])
        raise requests.ReadTimeout("silence")
    monkeypatch.setattr(requests.Session, "request", silent)
    probe = SystemInstallation()
    assert probe.gaia_server("https://g.org/tap").problem == "pas de réponse en 60 s"
    assert probe.vsx_server("https://v.org").problem == "pas de réponse en 15 s"
    assert waited == [60, 15]


@pytest.mark.network
def test_real_unreachable_servers():
    probe = SystemInstallation(gaia_timeout_s=10, vsx_timeout_s=10)
    assert "injoignable" in probe.gaia_server("https://nonexistent.invalid/tap").problem
    assert "injoignable" in probe.vsx_server("https://nonexistent.invalid").problem


@pytest.mark.network
def test_the_witness_star_is_found_by_a_real_gaia_server():
    from varstar.adapters.config_loader import load_settings
    probe = SystemInstallation()
    assert any(probe.gaia_server(u).problem is None for u in load_settings().astrometry.tap_urls)
