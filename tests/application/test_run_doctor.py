"""« varstar doctor » use case, on an imaginary computer (``FakeInstallation``)."""

from builders import make_settings
from fakes import FakeInstallation
from varstar.application.doctor import run_doctor
from varstar.domain.doctor import ERROR, INFO, OK, WARNING, FolderProbe, SirilProbe
from varstar.domain.settings import SettingsError

GAIA = ["https://gaia1.org/tap", "https://gaia2.org/tap"]
VSX = ["https://vsx1.org", "https://vsx2.org"]


def settings(**catalog):
    return make_settings(paths={"siril_cli": "/siril", "library": "/lib"}, astrometry={"tap_urls": GAIA},
                         catalog={"vsx_urls": VSX, **catalog})


def doctor(probe, cfg=None, **kw):
    return list(run_doctor(lambda: cfg or settings(), probe, **kw))


def failing(error):
    def load():
        raise error
    return load


def messages(items, severity):
    return [d.message for d in items if d.severity == severity]


def test_everything_works():
    probe = FakeInstallation()
    items = doctor(probe, config="config.yaml")
    assert {d.severity for d in items} == {OK}
    assert probe.asked == ["/siril", "/lib", *GAIA, *VSX]


def test_one_line_per_server():
    items = doctor(FakeInstallation(problems={GAIA[0]: "erreur HTTP 500", VSX[1]: "pas de réponse en 15 s"}))
    down = messages(items, WARNING)
    assert len(down) == 2 and "gaia1.org" in down[0] and "500" in down[0] and "vsx2.org" in down[1]
    up = messages(items, OK)
    assert any("gaia2.org : fonctionne" in m for m in up) and any("vsx1.org : fonctionne" in m for m in up)
    assert not messages(items, ERROR)


def test_no_server_at_all():
    items = doctor(FakeInstallation(problems={u: "injoignable" for u in GAIA + VSX}))
    error, = messages(items, ERROR)
    assert "Gaia" in error
    assert len(messages(items, WARNING)) == 5          # four servers, and the VSX summary


def test_siril_and_library_problems_do_not_stop_the_checks():
    probe = FakeInstallation(sirils={"/siril": SirilProbe("/siril", False)},
                             folders={"/lib": FolderProbe("/lib", True, "lecture seule")})
    assert len(messages(doctor(probe), ERROR)) == 2
    assert VSX[-1] in probe.asked


def test_offline_asks_no_server():
    probe = FakeInstallation()
    items = doctor(probe, offline=True)
    assert len(messages(items, INFO)) == 2 and probe.asked == ["/siril", "/lib"]


def test_invalid_or_unreadable_configuration_skips_what_depends_on_it():
    for error, text in ((SettingsError("Configuration invalide : a.b"), "a.b"),
                        (PermissionError("refusé"), "c.yaml"),
                        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalide"), "c.yaml")):
        probe = FakeInstallation()
        items = list(run_doctor(failing(error), probe, config="c.yaml"))
        message, = messages(items, ERROR)
        assert text in message and "non vérifiés" in items[-1].message and probe.asked == []


def test_ignored_config_is_reported():
    assert "config.yaml" in messages(doctor(FakeInstallation(), ignored_config="config.yaml"), WARNING)[0]


def test_local_catalogues_replace_the_servers():
    cfg = make_settings(astrometry={"catalog": "a.csv"}, catalog={"source": "b.csv", "vsx_source": "v.csv"})
    probe = FakeInstallation(problems={"b.csv": "illisible", "v.csv": "illisible"})
    items = doctor(probe, cfg, offline=True)
    assert probe.asked[-3:] == ["a.csv", "b.csv", "v.csv"] and not messages(items, INFO)
    assert "catalog.source" in messages(items, ERROR)[0] and "catalog.vsx_source" in messages(items, WARNING)[0]


def test_one_local_catalogue_still_needs_gaia():
    probe = FakeInstallation()
    doctor(probe, make_settings(astrometry={"catalog": "a.csv", "tap_urls": GAIA}, catalog={"vsx_source": "none"}))
    assert probe.asked[-3:] == ["a.csv", *GAIA]
