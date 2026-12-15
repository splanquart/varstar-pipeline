"""Command-line interface (`varstar ...`). User-facing messages are in French.

The use cases are reached through ``bootstrap`` (composition root); only the reporting
adapters (pure formatting) are imported here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from ..adapters.reporting.markdown import todo_markdown
from ..adapters.reporting.qa_markdown import SEVERITY_FR, summary_line
from ..domain import doctor as diagnosis
from ..domain.inventory import darks_todo
from ..domain.qa.model import report_items
from ..domain.settings import Settings, SettingsError
from . import bootstrap

app = typer.Typer(add_completion=False, help="Pipeline de détection d'étoiles variables (N.I.N.A. → rapport).")

SourceArg = typer.Argument(..., exists=True, file_okay=False, dir_okay=True, help="Dossier des images brutes")
ConfigOpt = typer.Option(None, "--config", "-c", exists=True, dir_okay=False, help="Fichier de configuration YAML")
WorkdirOpt = typer.Option(None, "--workdir", "-w", help="Dossier de travail (sorties)")


def settings(config: Optional[Path]) -> Settings:
    """Checked configuration; an invalid file stops the command with a French message."""
    try:
        return bootstrap.load_settings(config)
    except SettingsError as exc:
        typer.echo(f"ERREUR : {exc}", err=True)
        raise typer.Exit(1)


@app.command()
def inventory(source: Path = SourceArg, config: Optional[Path] = ConfigOpt,
              workdir: Optional[Path] = WorkdirOpt,
              force: bool = typer.Option(False, "--force", help="Recalculer même si rien n'a changé")) -> None:
    """Inventaire des fichiers et niveaux de calibration, sans aucun calcul sur les images."""
    cfg = settings(config)
    wd = bootstrap.resolve_workdir(source, cfg, workdir)
    res = bootstrap.run_inventory(source, cfg, wd, force=force)
    data = res.data
    if res.skipped:
        typer.echo("Inventaire inchangé depuis la dernière exécution (utiliser --force pour recalculer).")
    counts = data["counts"]
    typer.echo(f"Fichiers retenus : " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    typer.echo("Niveaux de calibration (session / filtre) :")
    for item in data["levels"]:
        typer.echo(f"  {item['label']:<24} {item['filter']:<4} {item['level']}")
    n_warn = sum(1 for a in data["anomalies"] if a["severity"] in ("warning", "error"))
    typer.echo(f"Anomalies : {n_warn} avertissement(s)/erreur(s), "
               f"{len(data['anomalies']) - n_warn} info(s)")
    typer.echo(f"Darks à refaire : {len(data['darks_todo'])}")
    typer.echo(f"Rapport : {wd / 'inventory.md'}")


@app.command()
def run(source: Path = SourceArg, config: Optional[Path] = ConfigOpt, workdir: Optional[Path] = WorkdirOpt,
        from_step: str = typer.Option("inventory", "--from", help="Étape de reprise"),
        sessions: Optional[str] = typer.Option(None, "--sessions", help="ex. sept06,2021-09-12"),
        filters: Optional[str] = typer.Option(None, "--filters", help="ex. H,S"),
        force: bool = typer.Option(False, "--force", help="Ignorer les caches de l'espace de travail")) -> None:
    """Pipeline complet (étapes : inventory, check, masters, calibrate, astrometry, quality, catalog, photometry,
    differential, detect, report)."""
    cfg = settings(config)
    wd = bootstrap.resolve_workdir(source, cfg, workdir)
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()] if s else None  # noqa: E731
    typer.echo(f"Dossier de travail : {wd}")
    try:
        summary = bootstrap.run_pipeline(source, cfg, wd, from_step, split(sessions), split(filters), force=force)
    except bootstrap.USER_ERRORS as exc:
        typer.echo(f"ERREUR : {exc}", err=True)
        raise typer.Exit(1)
    plan = summary["plan"]
    typer.echo(f"Masters : {len(plan.get('masters', {}))} — rapport {wd / 'masters' / 'masters.md'}")
    cal = summary.get("calibrate")
    if cal:
        n = sum(len(r["outputs"]) for r in cal["results"].values())
        skipped = sum(1 for r in cal["results"].values() if r.get("skipped"))
        typer.echo(f"Images calibrées : {n} ({skipped} groupe(s) déjà à jour) → {wd / 'calibrated'}")
        for key, err in cal["errors"].items():
            typer.echo(f"  ÉCHEC {key} : {err}", err=True)
    ast = summary.get("astrometry")
    if ast:
        typer.echo(f"Astrométrie : {ast['n_solved']}/{ast['n_images']} image(s) résolue(s) "
                   f"(catalogue {ast.get('catalog') or '—'}) — rapport {wd / 'astrometry' / 'astrometry.md'}")
        for key, err in ast["errors"].items():
            typer.echo(f"  ÉCHEC {key} : {err}", err=True)
    qual = summary.get("quality")
    if qual:
        typer.echo(f"Qualité : {qual['n_ok']}/{qual['n_images']} image(s) retenue(s), {qual['n_rejected']} "
                   f"écartée(s), {qual['n_unsolved']} sans astrométrie, traînées sur {qual.get('n_trail_images', 0)} "
                   f"image(s) — détail {wd / 'qa' / 'qa.md'}")
        for key, err in qual["errors"].items():
            typer.echo(f"  ÉCHEC {key} : {err}", err=True)
    cat = summary.get("catalog")
    if cat and cat.get("error"):
        typer.echo(f"Catalogue : non construit — {cat['error']}", err=True)
    elif cat:
        typer.echo(f"Catalogue : {cat['n_stars']} étoile(s) G < {cat['mag_limit_g']:g} ({cat['source']}, époque "
                   f"{cat['epoch']:.2f}), {cat['n_contaminated']} contaminée(s) par une voisine → "
                   f"{wd / 'catalog' / 'stars.csv'}")
        for key, err in cat["errors"].items():
            typer.echo(f"  ÉCHEC {key} : {err}", err=True)
        vsx = cat.get("vsx") or {}
        if vsx.get("status") == "ok":
            typer.echo(f"Variables connues : {vsx.get('n_stars', 0)} étoile(s) du catalogue dans VSX "
                       f"({vsx.get('by_gaia_id', 0)} par identifiant Gaia, {vsx.get('by_position', 0)} par position ; "
                       f"{vsx['n_entries']} entrée(s) dans le cône, {vsx['source']}) → {wd / 'catalog' / 'vsx.csv'}")
        elif vsx:
            typer.echo(f"Variables connues : liste VSX non lue — {vsx.get('reason', vsx.get('status'))}", err=True)
    pho = summary.get("photometry")
    if pho and pho.get("error"):
        typer.echo(f"Photométrie : non faite — {pho['error']}", err=True)
    elif pho:
        flags = pho["flags"]
        typer.echo(f"Photométrie : {pho['n_measures']} mesure(s) sur {pho['n_frames']} image(s), "
                   f"{pho['n_excluded']} image(s) exclue(s) ; marquées : {flags['flagged']} "
                   f"(saturées {flags['saturated']}, bord {flags['edge']}, pixel défectueux {flags['bad_pixel']}, "
                   f"amp glow {flags['amp_glow']}, contaminées {flags['contaminated']}, SNR faible "
                   f"{flags['low_snr']}, traînées {flags.get('trail', 0)}) → {wd / 'photometry' / 'raw_measurements.parquet'}")
        for key, err in pho["errors"].items():
            typer.echo(f"  ÉCHEC {key} : {err}", err=True)
    dif = summary.get("differential")
    if dif and dif.get("error"):
        typer.echo(f"Photométrie différentielle : non faite — {dif['error']}", err=True)
    elif dif:
        comps = ", ".join(f"{f} {r['n_comparisons']}" for f, r in dif["filters"].items())
        typer.echo(f"Photométrie différentielle : {dif['n_measures']} mesure(s), "
                   f"{dif['n_frames'] - dif['n_rejected']}/{dif['n_frames']} image(s) gardée(s), étoiles de "
                   f"comparaison {comps or '—'} → {wd / 'photometry' / 'lightcurves.parquet'}")
        if dif["known_variables"]["note"]:
            typer.echo(f"  Note : {dif['known_variables']['note']}")
    det = summary.get("detect")
    if det and det.get("error"):
        typer.echo(f"Détection de variabilité : non faite — {det['error']}", err=True)
    elif det:
        above = ", ".join(f"{f} {r.get('n_above', 0)}/{r['n_stars']}" for f, r in det["filters"].items())
        typer.echo(f"Détection de variabilité : {det['n_candidates']} candidate(s), {det['n_to_confirm']} à "
                   f"confirmer, {det['n_unconfirmed']} sans confirmation ; au-dessus de l'enveloppe "
                   f"{above or '—'} → {wd / 'results' / 'candidates.csv'}")
        v = det.get("vsx") or {}
        if v.get("status") == "ok":
            typer.echo(f"  VSX : {v['n_known_candidates']} variable(s) connue(s) et {v['n_new_candidates']} "
                       f"nouvelle(s) parmi les candidates et à confirmer ; variables VSX mesurées : {v['n_detected']}/"
                       f"{v['n_measured']} ressortent, {v['n_expected_missed']} attendue(s) manquée(s) sur "
                       f"{v['n_expected']} → {wd / 'results' / 'known_variables.csv'}")
        per = det.get("periods") or {}
        if per.get("n_searched"):
            typer.echo(f"  Périodes : {per['n_significant']}/{per['n_searched']} significative(s) (Lomb–Scargle)"
                       + (f" ; courbes → {wd / 'results' / 'folded'}" if det.get("figures") else ""))
        for note in det["notes"]:
            typer.echo(f"  Note : {note}")
    for d in summary.get("qa", {}).get("header", []) + summary.get("qa", {}).get("raw", []) + (
            cal.get("qa", []) if cal else []) + (ast.get("qa", []) if ast else []) + (
            qual.get("qa", []) if qual else []) + (dif.get("qa", []) if dif else []):
        if d["severity"] != "info":
            typer.echo(f"  Contrôle {d['check']} : {d['message']}")
    if summary.get("qa") or any(s and s.get("qa") for s in (cal, ast, qual, dif)):
        typer.echo(f"Contrôles qualité : {wd / 'qa' / 'qa.md'}")
    for w in plan.get("warnings", []):
        typer.echo(f"  Avertissement : {w}")
    rep = summary.get("report")
    if rep:
        report_lines(rep, wd)
    if cal and cal["errors"]:
        raise typer.Exit(2)


def report_lines(rep: dict, wd: Path) -> None:
    typer.echo(f"Rapport : {rep['n_figures']} figure(s), {rep['n_cutouts']} vignette(s) → {wd / rep['path']}")
    if rep["missing_sections"]:
        typer.echo("  Sections incomplètes (données absentes) : " + ", ".join(rep["missing_sections"])
                   + (f" — étape(s) à relancer : {', '.join(rep['missing_steps'])}" if rep["missing_steps"] else ""))
    for sid, why in sorted(rep["cutout_notes"].items()):
        typer.echo(f"  Vignette absente pour Gaia DR3 {sid} : {why}")


@app.command()
def report(workdir: Path = typer.Argument(..., exists=True, file_okay=False, dir_okay=True,
                                          help="Dossier de travail d'une exécution de « varstar run »")) -> None:
    """Rapport HTML (report.html) régénéré à partir des résultats déjà écrits, sans rien recalculer."""
    try:
        rep = bootstrap.run_report(workdir.resolve())
    except (*bootstrap.USER_ERRORS, SettingsError) as exc:
        typer.echo(f"ERREUR : {exc}", err=True)
        raise typer.Exit(1)
    report_lines(rep, workdir.resolve())


@app.command()
def inject(workdir: Path = typer.Argument(..., exists=True, file_okay=False, dir_okay=True,
                                          help="Dossier de travail d'une exécution complète de « varstar run »"),
           force: bool = typer.Option(False, "--force", help="Refaire les copies et les mesures")) -> None:
    """Test d'injection : étoiles variables artificielles dans des copies des images calibrées (dossier
    injection/), puis photométrie, différentiel et détection ; amplitude minimale détectable par magnitude."""
    try:
        out = bootstrap.run_injection(workdir.resolve(), force)
    except (*bootstrap.USER_ERRORS, SettingsError) as exc:
        typer.echo(f"ERREUR : {exc}", err=True)
        raise typer.Exit(1)
    if out.get("error"):
        typer.echo(f"ERREUR : {out['error']}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Test d'injection : {out['n_stars']} étoile(s) artificielle(s) sur {out['n_frames']} image(s), "
               f"{out['seconds']:.0f} s")
    typer.echo("  Amplitude crête à crête retrouvée (1 fois sur 2 / 9 fois sur 10) :")
    for lim in out["limits"]:
        typer.echo(f"    G {lim['g_lo']:g}–{lim['g_hi']:g} : {_mag(lim['amplitude_50'])} / {_mag(lim['amplitude_90'])}")
    fa = out["false_alarms"]
    typer.echo(f"  Fausses alarmes (étoiles artificielles constantes) : {fa['n_detected']}/{fa['n_measured']}")
    typer.echo(f"Résultats : {workdir.resolve() / 'injection' / 'injection.json'}, "
               f"{workdir.resolve() / 'injection' / 'stars.csv'}")


def _mag(v: float | None) -> str:
    return "jamais" if v is None else f"{v:g} mag"


@app.command()
def check(source: Path = SourceArg, config: Optional[Path] = ConfigOpt, workdir: Optional[Path] = WorkdirOpt,
          headers_only: bool = typer.Option(False, "--headers-only", help="En-têtes seulement (aucun pixel lu)")) -> None:
    """Contrôles qualité précoces (en-têtes + pixels bruts), à lancer dès le lendemain d'une séance."""
    cfg = settings(config)
    wd = bootstrap.resolve_workdir(source, cfg, workdir)
    report = bootstrap.run_checks(source, cfg, wd, raw=not headers_only)
    items = report_items(report, ("header",) if headers_only else ("header", "raw"))
    typer.echo(f"Contrôles qualité : {summary_line(items)}")
    for i in items:
        if i.severity != "info":
            typer.echo(f"  [{i.check} {SEVERITY_FR[i.severity]}] {i.message}")
            if i.advice:
                typer.echo(f"      → {i.advice}")
    typer.echo(f"Rapport : {wd / 'qa' / 'qa.md'}")
    if any(i.severity == "error" for i in items):
        raise typer.Exit(3)


@app.command("darks-todo")
def darks_todo_cmd(source: Path = SourceArg, config: Optional[Path] = ConfigOpt) -> None:
    """Liste des darks (et darks de flat) manquants à refaire."""
    cfg = settings(config)
    inv = bootstrap.load_inventory(source, cfg)
    typer.echo("\n".join(todo_markdown(darks_todo(inv))))


DOCTOR_LABELS = {diagnosis.OK: "OK", diagnosis.INFO: "info", diagnosis.WARNING: "avertissement",
                 diagnosis.ERROR: "ERREUR"}


@app.command()
def doctor(config: Optional[Path] = ConfigOpt,
           offline: bool = typer.Option(False, "--offline", help="Ne pas interroger les serveurs Gaia et VSX")) -> None:
    """Vérifie l'installation avant la première exécution : Python, configuration, Siril, bibliothèque de masters,
    serveurs Gaia et VSX. N'écrit rien."""
    items = []
    for d in bootstrap.run_doctor(config, offline):
        items.append(d)
        typer.echo(f"  [{DOCTOR_LABELS[d.severity]}] {d.message}")
        if d.advice:
            typer.echo(f"      → {d.advice}")
    n = diagnosis.counts(items)
    if n[diagnosis.ERROR]:
        typer.echo(f"Bilan : {n[diagnosis.ERROR]} erreur(s) à corriger avant « varstar run », "
                   f"{n[diagnosis.WARNING]} avertissement(s).")
        raise typer.Exit(1)
    typer.echo(f"Bilan : aucune erreur, {n[diagnosis.WARNING]} avertissement(s).")


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
