"""« varstar doctor »: what the installation must provide, and how to fix what is missing (issue #50).

Pure rules: the facts (``*Probe``) are gathered by an ``InstallationProbe`` adapter, each rule turns
them into ``Diagnostic`` lines (French messages).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

OK, INFO, WARNING, ERROR = "ok", "info", "warning", "error"
SEVERITIES = (OK, INFO, WARNING, ERROR)

PYTHON_MIN = (3, 11)
SIRIL_MIN = (1, 4, 0)            # oldest version the pipeline is documented for (README)


@dataclass(frozen=True)
class Diagnostic:
    """One line of the report; ``advice`` says how to fix it (empty when there is nothing to do)."""

    severity: str                 # SEVERITIES; "info" = not checked, or nothing to check
    message: str
    advice: str = ""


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


def _dotted(version: Sequence[int]) -> str:
    return ".".join(str(v) for v in version)


def check_python(version: Sequence[int]) -> Diagnostic:
    if tuple(version[:2]) < PYTHON_MIN:
        return Diagnostic(ERROR, f"Python {_dotted(version)} : trop ancien ({_dotted(PYTHON_MIN)} ou plus récent attendu)",
                          "installer un Python récent (ex. « brew install python@3.13 »), supprimer .venv, puis "
                          "relancer tools/setup.sh")
    return Diagnostic(OK, f"Python {_dotted(version)}")


def check_packages(packages: Mapping[str, str | None]) -> Diagnostic:
    """``packages``: required library → installed version (None when absent)."""
    if not packages:
        return Diagnostic(WARNING, "Bibliothèques Python : liste introuvable (paquet varstar non installé)",
                          "relancer tools/setup.sh")
    missing = sorted(name for name, version in packages.items() if version is None)
    if missing:
        return Diagnostic(ERROR, f"Bibliothèques Python manquantes : {', '.join(missing)}", "relancer tools/setup.sh")
    return Diagnostic(OK, "Bibliothèques Python : " + ", ".join(f"{n} {v}" for n, v in sorted(packages.items())))


def check_config(path: str | None, error: str | None, ignored: str | None) -> list[Diagnostic]:
    """``path``: file given with -c; ``ignored``: a config.yaml of the current folder that no command reads
    without -c (issue #49)."""
    if error is not None:
        return [Diagnostic(ERROR, error, "corriger la clé ou le fichier cité ; toutes les clés sont décrites dans "
                                         "docs/CONFIGURATION.md")]
    if path is not None:
        return [Diagnostic(OK, f"Configuration valide : {path}")]
    out = [Diagnostic(OK, "Configuration : réglages par défaut (pas d'option -c)")]
    if ignored is not None:
        out.append(Diagnostic(WARNING, f"{ignored} existe mais n'est pas lu sans l'option -c",
                              f"ajouter « -c {ignored} » à chaque commande, y compris celle-ci"))
    return out


def check_siril(p: SirilProbe) -> Diagnostic:
    scope = "inventory, check et report fonctionnent sans Siril, run en a besoin"
    need = f"version {_dotted(SIRIL_MIN[:2])} ou plus récente"
    if not p.found:
        fix = (f"indiquer dans la configuration paths.siril_cli: {p.alternative}" if p.alternative
               else f"installer Siril ({need}, https://siril.org) ou indiquer son chemin dans paths.siril_cli")
        return Diagnostic(ERROR, f"Siril introuvable : {p.path}", f"{fix} ; {scope}")
    if p.problem is not None:
        return Diagnostic(ERROR, f"Siril ne s'exécute pas : {p.path} ({p.problem})",
                          f"paths.siril_cli doit désigner le programme siril-cli ; {scope}")
    if p.release is None:
        return Diagnostic(WARNING, f"Siril : version illisible ({p.path})",
                          f"vérifier avec « siril-cli --version » ({need} attendue)")
    if p.release < SIRIL_MIN:
        return Diagnostic(ERROR, f"Siril {p.version} : trop ancien, {need} attendue ({p.path})",
                          f"mettre Siril à jour (https://siril.org) ; {scope}")
    return Diagnostic(OK, f"Siril {p.version} : {p.path}")


def check_library(p: FolderProbe) -> Diagnostic:
    if p.problem is not None:
        return Diagnostic(ERROR, f"Bibliothèque de masters : écriture impossible dans {p.path} ({p.problem})",
                          "corriger les droits du dossier, ou en choisir un autre dans paths.library")
    if not p.exists:
        return Diagnostic(OK, f"Bibliothèque de masters : {p.path} (sera créée à la première exécution)")
    return Diagnostic(OK, f"Bibliothèque de masters : {p.path} (accessible en écriture)")


def check_server(service: str, p: ServerProbe) -> Diagnostic:
    """One line per server: it answers, or why it does not. Never blocking by itself."""
    if p.problem is not None:
        return Diagnostic(WARNING, f"{service} — {p.host} : ne fonctionne pas ({p.problem})")
    took = f" en {p.seconds:.1f} s".replace(".", ",") if p.seconds is not None else ""
    return Diagnostic(OK, f"{service} — {p.host} : fonctionne (réponse{took})")


def _answering(probes: Sequence[ServerProbe]) -> str:
    return f"{sum(p.problem is None for p in probes)} serveur(s) sur {len(probes)} en état de marche"


def summarize_gaia(probes: Sequence[ServerProbe]) -> Diagnostic:
    if any(p.problem is None for p in probes):
        return Diagnostic(OK, f"Gaia DR3 : {_answering(probes)}, un seul suffit")
    return Diagnostic(ERROR, f"Gaia DR3 : {_answering(probes)} ; run échouera, sauf si le champ est déjà en cache",
                      "vérifier la connexion internet et astrometry.tap_urls, réessayer plus tard, ou fournir un "
                      "fichier CSV (astrometry.catalog, catalog.source)")


def summarize_vsx(probes: Sequence[ServerProbe]) -> Diagnostic:
    if any(p.problem is None for p in probes):
        return Diagnostic(OK, f"VSX : {_answering(probes)}, un seul suffit")
    return Diagnostic(WARNING, f"VSX : {_answering(probes)} ; run continuera, mais sans reconnaître les variables "
                               "déjà connues (sauf si le champ est déjà en cache)",
                      "vérifier la connexion internet et catalog.vsx_urls, réessayer plus tard, ou fournir un "
                      "fichier CSV (catalog.vsx_source)")


def check_catalog_file(key: str, path: str, problem: str | None, required: bool = True) -> Diagnostic:
    """Local CSV used instead of an online service (``key``: the configuration key naming it)."""
    if problem is not None:
        return Diagnostic(ERROR if required else WARNING, f"{key} : {problem}",
                          f"corriger le chemin ou le contenu du fichier indiqué dans {key}")
    return Diagnostic(OK, f"{key} : fichier {path} lisible")


def counts(items: Iterable[Diagnostic]) -> dict[str, int]:
    items = list(items)
    return {s: sum(i.severity == s for i in items) for s in SEVERITIES}
