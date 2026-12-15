"""« varstar doctor »: check the installation before the first run (issue #50). Nothing is written."""

from __future__ import annotations

from typing import Callable, Iterator

from ..domain import doctor as rules
from ..domain.doctor import INFO, Diagnostic
from ..domain.settings import Settings, SettingsError
from .ports import InstallationProbe


def run_doctor(load: Callable[[], Settings], probe: InstallationProbe, config: str | None = None,
               ignored_config: str | None = None, offline: bool = False) -> Iterator[Diagnostic]:
    """Diagnostics one by one, as soon as each is known (a silent server takes several seconds).

    ``load`` reads the configuration (file ``config``, or the defaults); when it is invalid, what depends
    on it is reported as not checked."""
    yield rules.check_python(probe.python_version())
    yield rules.check_packages(probe.packages())
    cfg, error = None, None
    try:
        cfg = load()
    except SettingsError as exc:
        error = str(exc)
    except (OSError, UnicodeDecodeError) as exc:
        error = f"Fichier de configuration illisible ({config}) : {exc}"
    yield from rules.check_config(config, error, ignored_config)
    if cfg is None:
        yield Diagnostic(INFO, "Siril, bibliothèque de masters et catalogues : non vérifiés (corriger d'abord la "
                               "configuration)")
        return
    yield rules.check_siril(probe.siril(cfg.paths.siril_cli))
    yield rules.check_library(probe.folder(cfg.paths.library))
    yield from _gaia(cfg, probe, offline)
    yield from _vsx(cfg, probe, offline)


def _gaia(cfg: Settings, probe: InstallationProbe, offline: bool) -> Iterator[Diagnostic]:
    """Stars of the steps « astrometry » and « catalog »: the same Gaia servers, or a CSV file each."""
    files = [(key, path) for key, path, online in (("astrometry.catalog", cfg.astrometry.catalog, "gaia"),
                                                   ("catalog.source", cfg.catalog.source, "gaia_dr3"))
             if path != online]
    for key, path in files:
        yield rules.check_catalog_file(key, path, probe.star_file(path))
    if len(files) == 2:
        return
    if offline:
        yield Diagnostic(INFO, "Gaia DR3 : serveurs non vérifiés (--offline)")
        return
    answers = []
    for url in cfg.astrometry.tap_urls:
        answers.append(probe.gaia_server(url))
        yield rules.check_server("Gaia DR3", answers[-1])
    yield rules.summarize_gaia(answers)


def _vsx(cfg: Settings, probe: InstallationProbe, offline: bool) -> Iterator[Diagnostic]:
    source = cfg.catalog.vsx_source
    if source == "none":
        yield Diagnostic(INFO, "VSX : variables connues désactivées (catalog.vsx_source: none)")
    elif source != "vizier":
        yield rules.check_catalog_file("catalog.vsx_source", source, probe.variable_file(source), required=False)
    elif offline:
        yield Diagnostic(INFO, "VSX : serveurs non vérifiés (--offline)")
    else:
        answers = []
        for url in cfg.catalog.vsx_urls:
            answers.append(probe.vsx_server(url))
            yield rules.check_server("VSX", answers[-1])
        yield rules.summarize_vsx(answers)
