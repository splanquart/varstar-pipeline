"""« varstar doctor »: what the installation must provide, and how to fix what is missing (issue #50).

Pure rules: the facts (``*Probe``) are gathered by an ``InstallationProbe`` adapter, each rule turns
them into ``Diagnostic`` lines (French messages). The layout belongs to ``adapters.reporting.doctor_console``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

OK, INFO, SKIPPED, WARNING, ERROR = "ok", "info", "skipped", "warning", "error"
SEVERITIES = (OK, INFO, SKIPPED, WARNING, ERROR)

ENVIRONMENT, TOOLS, CATALOGS = "environment", "tools", "catalogs"      # sections of the report, in order

PYTHON_MIN = (3, 11)
REASON_MAX = 60                  # characters of a server error: some services answer a whole paragraph
SIRIL_MIN = (1, 4, 0)            # oldest version the pipeline is documented for (README)


@dataclass(frozen=True)
class Diagnostic:
    """One line of the report: « name  state  detail ».

    ``problem`` and ``advice`` (what is wrong, how to fix it) go to the conclusion. A line without
    ``problem`` never appears there: a server down while another one answers is shown, not counted."""

    severity: str                 # SEVERITIES; "info" = nothing to check, "skipped" = not checked
    section: str
    name: str
    state: str
    detail: str = ""
    problem: str = ""
    advice: str = ""
    level: int = 0                # 1: belongs to the line above (a server of a catalogue)


@dataclass(frozen=True)
class SirilProbe:
    path: str
    found: bool
    version: str | None = None                      # as printed by Siril; None when unreadable
    release: tuple[int, int, int] | None = None     # the same, comparable
    problem: str | None = None                      # why it could not be run
    alternative: str | None = None                  # another siril-cli found on this computer


@dataclass(frozen=True)
class FolderProbe:
    path: str
    exists: bool
    problem: str | None = None                      # why nothing can be written there (None: writable)


@dataclass(frozen=True)
class ServerProbe:
    """Answer of one catalogue server to a small real query."""

    host: str
    problem: str | None = None                      # None: it answered correctly
    seconds: float | None = None


@dataclass(frozen=True)
class Verdict:
    severity: str                 # ERROR, WARNING or OK
    title: str
    problems: tuple[Diagnostic, ...]      # errors first


def _dotted(version: Sequence[int]) -> str:
    return ".".join(str(v) for v in version)


def _shorten(reason: str) -> str:
    return reason if len(reason) <= REASON_MAX else reason[:REASON_MAX - 1].rstrip() + "…"


def check_python(version: Sequence[int]) -> Diagnostic:
    if tuple(version[:2]) < PYTHON_MIN:
        return Diagnostic(ERROR, ENVIRONMENT, "Python", _dotted(version), f"{_dotted(PYTHON_MIN)} ou plus récent attendu",
                          f"Python {_dotted(version)} trop ancien",
                          "installer un Python récent (ex. « brew install python@3.13 »), supprimer .venv, puis "
                          "relancer tools/setup.sh")
    return Diagnostic(OK, ENVIRONMENT, "Python", _dotted(version))


def check_packages(packages: Mapping[str, str | None]) -> Diagnostic:
    """``packages``: required library → installed version (None when absent)."""
    name, fix = "Bibliothèques", "relancer tools/setup.sh"
    if not packages:
        return Diagnostic(WARNING, ENVIRONMENT, name, "liste absente", "",
                          "Bibliothèques Python non vérifiées : le paquet varstar n'est pas installé", fix)
    missing = sorted(n for n, version in packages.items() if version is None)
    if missing:
        names = ", ".join(missing)
        return Diagnostic(ERROR, ENVIRONMENT, name, plural(len(missing), "manquante"), names,
                          f"Bibliothèques Python manquantes : {names}", fix)
    return Diagnostic(OK, ENVIRONMENT, name, plural(len(packages), "installée"))


def check_import(name: str | None, reason: str) -> Diagnostic:
    """A library that is installed (or needed by another one) but cannot be loaded."""
    return Diagnostic(ERROR, ENVIRONMENT, "Bibliothèques", "inutilisable", _shorten(name or reason),
                      f"Bibliothèque Python inutilisable : {name or reason}",
                      "supprimer .venv (rm -rf .venv), puis relancer tools/setup.sh")


VENV_ABSENT, VENV_BROKEN, VENV_EMPTY = "pas créé", "inutilisable", "incomplet"


def check_venv(path: str, state: str) -> Diagnostic:
    """The .venv folder of the project, when varstar cannot run from it (``state``: VENV_*)."""
    advice = "lancer tools/setup.sh" if state == VENV_ABSENT else "relancer tools/setup.sh"
    detail = path
    if state == VENV_BROKEN:
        advice = "supprimer .venv (rm -rf .venv), puis relancer tools/setup.sh"
    elif state == VENV_EMPTY:
        detail = "la commande varstar n'y est pas installée"
    return Diagnostic(ERROR, ENVIRONMENT, ".venv", state, detail, f"Environnement .venv {state} : {path}", advice)


def check_config(path: str | None, error: str | None, ignored: str | None) -> list[Diagnostic]:
    """``path``: file given with -c; ``ignored``: a config.yaml of the current folder that no command reads
    without -c (issue #49)."""
    name = "Configuration"
    if error is not None:
        return [Diagnostic(ERROR, ENVIRONMENT, name, "invalide", path or "", error,
                           "corriger la clé ou le fichier cité ; toutes les clés : docs/CONFIGURATION.md")]
    if path is not None:
        return [Diagnostic(OK, ENVIRONMENT, name, "valide", path)]
    out = [Diagnostic(OK, ENVIRONMENT, name, "par défaut", "pas d'option -c")]
    if ignored is not None:
        out.append(Diagnostic(WARNING, ENVIRONMENT, ignored, "pas lu", "option -c absente",
                              f"{ignored} ignoré : il n'est pas lu sans l'option -c",
                              f"ajouter « -c {ignored} » à chaque commande, y compris celle-ci", level=1))
    return out


def config_blocks() -> list[Diagnostic]:
    """Lines that cannot be checked with an invalid configuration."""
    return [Diagnostic(SKIPPED, section, name, "non vérifié", "configuration invalide")
            for section, name in ((TOOLS, "Siril"), (TOOLS, "Masters"), (CATALOGS, "Gaia DR3"), (CATALOGS, "VSX"))]


def check_siril(p: SirilProbe) -> Diagnostic:
    def line(severity: str, state: str, problem: str, advice: str, detail: str = p.path) -> Diagnostic:
        return Diagnostic(severity, TOOLS, "Siril", state, detail, problem, advice)

    impact = "run ne peut pas fonctionner (inventory et check se passent de lui)"
    need = f"version {_dotted(SIRIL_MIN[:2])} ou plus récente"
    if not p.found:
        return line(ERROR, "introuvable", f"Siril introuvable : {impact}",
                    f"indiquer dans la configuration paths.siril_cli: {p.alternative}" if p.alternative else
                    f"l'installer ({need}, https://siril.org) ou indiquer son chemin dans paths.siril_cli")
    if p.problem is not None:
        return line(ERROR, "ne démarre pas", f"Siril ne démarre pas ({p.problem}) : {impact}",
                    "paths.siril_cli doit désigner le programme siril-cli")
    if p.release is None:
        return line(WARNING, "illisible", "Version de Siril illisible",
                    f"vérifier avec « siril-cli --version » ({need} attendue)")
    if p.release < SIRIL_MIN:
        return line(ERROR, str(p.version), f"Siril {p.version} trop ancien : {need} attendue",
                    "mettre Siril à jour (https://siril.org)", "trop ancien")
    return Diagnostic(OK, TOOLS, "Siril", str(p.version), p.path)


def check_library(p: FolderProbe) -> Diagnostic:
    if p.problem is not None:
        return Diagnostic(ERROR, TOOLS, "Masters", "inaccessible", p.path,
                          f"Bibliothèque de masters inaccessible : {p.path} ({p.problem})",
                          "corriger les droits du dossier, ou en choisir un autre dans paths.library")
    return Diagnostic(OK, TOOLS, "Masters", "accessible" if p.exists else "à créer", p.path)


def check_server(p: ServerProbe) -> Diagnostic:
    """One line per server: it answers, or why it does not. Never counted as a problem by itself."""
    if p.problem is not None:
        reason = _shorten(p.problem)
        return Diagnostic(WARNING, CATALOGS, p.host, "en panne", reason, level=1)
    took = f"{p.seconds:.1f} s".replace(".", ",") if p.seconds is not None else ""
    return Diagnostic(OK, CATALOGS, p.host, "répond", took, level=1)


def _summary(name: str, probes: Sequence[ServerProbe], severity: str, problem: str, advice: str) -> Diagnostic:
    n = sum(p.problem is None for p in probes)
    state = f"{plural(n, 'serveur')} sur {len(probes)}"
    if n:
        return Diagnostic(OK, CATALOGS, name, state, "un seul suffit" if n < len(probes) else "")
    return Diagnostic(severity, CATALOGS, name, state, "", problem, advice)


def summarize_gaia(probes: Sequence[ServerProbe]) -> Diagnostic:
    return _summary("Gaia DR3", probes, ERROR,
                    "Gaia injoignable : run échouera, sauf si le champ est déjà en cache",
                    "vérifier la connexion internet, réessayer plus tard, ou fournir un CSV (astrometry.catalog, "
                    "catalog.source)")


def summarize_vsx(probes: Sequence[ServerProbe]) -> Diagnostic:
    return _summary("VSX", probes, WARNING,
                    "VSX injoignable : les variables déjà connues ne seront pas reconnues, sauf si le champ est "
                    "déjà en cache",
                    "vérifier la connexion internet, réessayer plus tard, ou fournir un CSV (catalog.vsx_source)")


def skipped_servers(name: str) -> Diagnostic:
    return Diagnostic(SKIPPED, CATALOGS, name, "non vérifié", "option --offline")


def vsx_disabled() -> Diagnostic:
    return Diagnostic(INFO, CATALOGS, "VSX", "désactivé", "catalog.vsx_source: none")


def check_catalog_file(key: str, path: str, problem: str | None, required: bool = True) -> Diagnostic:
    """Local CSV used instead of an online service (``key``: the configuration key naming it)."""
    if problem is not None:
        return Diagnostic(ERROR if required else WARNING, CATALOGS, key, "inutilisable", path,
                          f"{key} inutilisable : {problem}", "corriger le chemin ou le contenu de ce fichier")
    return Diagnostic(OK, CATALOGS, key, "lisible", path)


def plural(n: int, text: str) -> str:
    """« 1 serveur », « 2 serveurs » (every word of ``text`` before « à » takes an s)."""
    head, sep, tail = text.partition(" à ")
    if n > 1:
        head = " ".join(word + "s" for word in head.split())
    return f"{n} {head}{sep}{tail}"


def verdict(items: Iterable[Diagnostic]) -> Verdict:
    items = list(items)
    errors, warnings = ([d for d in items if d.problem and d.severity == s] for s in (ERROR, WARNING))
    skipped = sum(d.severity == SKIPPED for d in items)
    watch = plural(len(warnings), "point à surveiller")
    if errors:
        title = f"Pas prêt : {plural(len(errors), 'erreur à corriger')}" + (f", {watch}" if warnings else "")
    elif warnings:
        title = f"Prêt à lancer, {watch}"
    else:
        title = "Aucun problème trouvé" if skipped else "Tout est prêt"
    if skipped:
        title += f" ({plural(skipped, 'contrôle')} non fait{'s' if skipped > 1 else ''})"
    return Verdict(ERROR if errors else WARNING if warnings else OK, title, (*errors, *warnings))
