"""« varstar doctor »: check the installation before the first run (issue #50). Nothing is written."""

from __future__ import annotations

from typing import Callable, Iterator, Sequence
from urllib.parse import urlparse

from ..domain import doctor as rules
from ..domain.doctor import Diagnostic, ServerProbe
from ..domain.settings import Settings, SettingsError
from .ports import InstallationProbe, Progress


def run_doctor(load: Callable[[], Settings], probe: InstallationProbe, config: str | None = None,
               ignored_config: str | None = None, offline: bool = False,
               progress: Progress = lambda message: None) -> Iterator[Diagnostic]:
    """Diagnostics one by one. ``progress`` names the server being asked: a silent one takes several seconds.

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
        yield from rules.config_blocks()
        return
    yield rules.check_siril(probe.siril(cfg.paths.siril_cli))
    yield rules.check_library(probe.folder(cfg.paths.library))
    yield from _gaia(cfg, probe, offline, progress)
    yield from _vsx(cfg, probe, offline, progress)


def _ask(name: str, ask: Callable[[str], ServerProbe], urls: Sequence[str], progress: Progress) -> list[ServerProbe]:
    answers = []
    for url in urls:
        progress(f"{name} : {urlparse(url).netloc or url}…")
        answers.append(ask(url))
    return answers


def _gaia(cfg: Settings, probe: InstallationProbe, offline: bool, progress: Progress) -> Iterator[Diagnostic]:
    """Stars of the steps « astrometry » and « catalog »: the same Gaia servers, or a CSV file each."""
    files = [(key, path) for key, path, online in (("astrometry.catalog", cfg.astrometry.catalog, "gaia"),
                                                   ("catalog.source", cfg.catalog.source, "gaia_dr3"))
             if path != online]
    for key, path in files:
        yield rules.check_catalog_file(key, path, probe.star_file(path))
    if len(files) == 2:
        return
    if offline:
        yield rules.skipped_servers("Gaia DR3")
        return
    answers = _ask("Gaia DR3", probe.gaia_server, cfg.astrometry.tap_urls, progress)
    yield rules.summarize_gaia(answers)
    yield from map(rules.check_server, answers)


def _vsx(cfg: Settings, probe: InstallationProbe, offline: bool, progress: Progress) -> Iterator[Diagnostic]:
    source = cfg.catalog.vsx_source
    if source == "none":
        yield rules.vsx_disabled()
    elif source != "vizier":
        yield rules.check_catalog_file("catalog.vsx_source", source, probe.variable_file(source), required=False)
    elif offline:
        yield rules.skipped_servers("VSX")
    else:
        answers = _ask("VSX", probe.vsx_server, cfg.catalog.vsx_urls, progress)
        yield rules.summarize_vsx(answers)
        yield from map(rules.check_server, answers)
