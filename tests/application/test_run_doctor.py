"""« varstar doctor » use case, on an imaginary computer (``FakeInstallation``)."""

from builders import make_settings
from fakes import FakeInstallation
from varstar.application.doctor import run_doctor
from varstar.domain.doctor import ERROR, INFO, OK, SKIPPED, WARNING, FolderProbe, SirilProbe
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


def names(items, severity):
    return [d.name for d in items if d.severity == severity]


def problems(items):
    return [d.problem for d in items if d.problem]


def test_everything_works():
    probe = FakeInstallation()
    items = doctor(probe, config="config.yaml")
    assert {d.severity for d in items} == {OK}
    assert probe.asked == ["/siril", "/lib", *GAIA, *VSX]


def test_one_line_per_server_under_its_catalogue():
    items = doctor(FakeInstallation(problems={GAIA[0]: "erreur HTTP 500", VSX[1]: "pas de réponse en 15 s"}))
    assert [(d.name, d.level) for d in items[-6:]] == [("Gaia DR3", 0), ("gaia1.org", 1), ("gaia2.org", 1),
                                                       ("VSX", 0), ("vsx1.org", 1), ("vsx2.org", 1)]
    assert names(items, WARNING) == ["gaia1.org", "vsx2.org"] and problems(items) == []


def test_no_server_at_all():
    items = doctor(FakeInstallation(problems={u: "injoignable" for u in GAIA + VSX}))
    assert names(items, ERROR) == ["Gaia DR3"] and len(problems(items)) == 2


def test_progress_names_each_server():
    said = []
    doctor(FakeInstallation(), progress=said.append)
    assert said == ["Gaia DR3 : gaia1.org…", "Gaia DR3 : gaia2.org…", "VSX : vsx1.org…", "VSX : vsx2.org…"]


def test_siril_and_library_problems_do_not_stop_the_checks():
    probe = FakeInstallation(sirils={"/siril": SirilProbe("/siril", False)},
                             folders={"/lib": FolderProbe("/lib", True, "lecture seule")})
    assert names(doctor(probe), ERROR) == ["Siril", "Masters"]
    assert VSX[-1] in probe.asked


def test_offline_asks_no_server():
    probe = FakeInstallation()
    assert names(doctor(probe, offline=True), SKIPPED) == ["Gaia DR3", "VSX"] and probe.asked == ["/siril", "/lib"]


def test_invalid_or_unreadable_configuration_skips_what_depends_on_it():
    for error, text in ((SettingsError("Configuration invalide : a.b"), "a.b"),
                        (PermissionError("refusé"), "c.yaml"),
                        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalide"), "c.yaml")):
        probe = FakeInstallation()
        items = list(run_doctor(failing(error), probe, config="c.yaml"))
        problem, = problems(items)
        assert text in problem and names(items, ERROR) == ["Configuration"] and probe.asked == []
        assert names(items, SKIPPED) == ["Siril", "Masters", "Gaia DR3", "VSX"]


def test_ignored_config_is_reported():
    assert names(doctor(FakeInstallation(), ignored_config="config.yaml"), WARNING) == ["config.yaml"]


def test_local_catalogues_replace_the_servers():
    cfg = make_settings(astrometry={"catalog": "a.csv"}, catalog={"source": "b.csv", "vsx_source": "v.csv"})
    probe = FakeInstallation(problems={"b.csv": "illisible", "v.csv": "illisible"})
    items = doctor(probe, cfg, offline=True)
    assert probe.asked[-3:] == ["a.csv", "b.csv", "v.csv"] and not names(items, SKIPPED)
    assert names(items, ERROR) == ["catalog.source"] and names(items, WARNING) == ["catalog.vsx_source"]


def test_one_local_catalogue_still_needs_gaia():
    probe = FakeInstallation()
    items = doctor(probe, make_settings(astrometry={"catalog": "a.csv", "tap_urls": GAIA},
                                        catalog={"vsx_source": "none"}))
    assert probe.asked[-3:] == ["a.csv", *GAIA] and names(items, INFO) == ["VSX"]
