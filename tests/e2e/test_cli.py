import json

from typer.testing import CliRunner

from varstar.cli import app

runner = CliRunner()


def test_inventory_command_writes_outputs_and_caches(complete_session, tmp_path):
    wd = tmp_path / "work"
    raw_before = sorted((p, p.stat().st_mtime_ns) for p in complete_session.rglob("*"))
    res = runner.invoke(app, ["inventory", str(complete_session), "-w", str(wd)])
    assert res.exit_code == 0, res.output
    assert "2021-09-06" in res.output
    for name in ("inventory.md", "inventory.json", "provenance.json", "config.used.yaml", "logs/inventory.log"):
        assert (wd / name).exists(), name
    data = json.loads((wd / "inventory.json").read_text())
    assert {lv["level"] for lv in data["levels"]} == {"A"}
    prov = json.loads((wd / "provenance.json").read_text())
    assert "astropy" in prov["software"] and "inventory" in prov["steps"]
    md = (wd / "inventory.md").read_text()
    assert "Niveaux de calibration" in md

    res2 = runner.invoke(app, ["inventory", str(complete_session), "-w", str(wd)])
    assert "inchangé" in res2.output
    # Raw files untouched.
    assert sorted((p, p.stat().st_mtime_ns) for p in complete_session.rglob("*")) == raw_before


def test_inventory_reruns_when_files_change(complete_session, tmp_path):
    from fitsgen import write_frame
    wd = tmp_path / "work"
    runner.invoke(app, ["inventory", str(complete_session), "-w", str(wd)])
    write_frame(complete_session / "light/H/new.fits", "LIGHT", 300, "2021-09-07T01:30:00", filt="H")
    res = runner.invoke(app, ["inventory", str(complete_session), "-w", str(wd)])
    assert "inchangé" not in res.output


def test_darks_todo_command(complete_session):
    res = runner.invoke(app, ["darks-todo", str(complete_session)])
    assert res.exit_code == 0
    assert "Aucun dark manquant" in res.output


def test_check_command(tmp_path):
    from fitsgen import two_nights

    root = two_nights(tmp_path / "Y", level2=541.0)
    res = runner.invoke(app, ["check", str(root), "-w", str(tmp_path / "w")])
    assert res.exit_code == 0, res.output
    assert "P1" in res.output and "offset" in res.output
    md = (tmp_path / "w" / "qa" / "qa.md").read_text()
    assert "Niveau des darks par nuit" in md and "Conseil pour la prochaine séance" in md
    res = runner.invoke(app, ["check", str(root), "-w", str(tmp_path / "w"), "--headers-only"])
    assert res.exit_code == 0 and "[P1" not in res.output


def test_invalid_config_is_explained(complete_session, tmp_path):
    bad = tmp_path / "config.yaml"
    bad.write_text("matching:\n  temp_tolerance_c: chaud\n", encoding="utf-8")
    for cmd in ("inventory", "check", "darks-todo", "run"):
        res = runner.invoke(app, [cmd, str(complete_session), "-c", str(bad)])
        assert res.exit_code == 1, cmd
        assert "ERREUR : Configuration invalide : matching.temp_tolerance_c = 'chaud' (nombre attendu)" in res.output


def test_report_command(tmp_path):
    """« varstar report » rewrites report.html from the outputs already in the work directory."""
    from astropy.io import fits

    from builders import report_files, report_images, write_report_files
    from varstar.adapters.workspace import Workspace

    wd = tmp_path / "work"
    files = report_files()
    images = report_images()
    # The calibrated images of the outputs live under /work: point them to the temporary work directory.
    text = json.dumps(files["quality/2021-09-06_H_300s.json"]).replace("/work/", f"{wd}/")
    files["quality/2021-09-06_H_300s.json"] = json.loads(text)
    files["photometry/lightcurves.parquet"]["calibrated"] = [c.replace("/work/", f"{wd}/")
                                                            for c in files["photometry/lightcurves.parquet"]["calibrated"]]
    write_report_files(Workspace(wd), files)
    for path, img in images.items():
        p = wd / path.removeprefix("/work/")
        p.parent.mkdir(parents=True, exist_ok=True)
        fits.writeto(p, img)
    res = runner.invoke(app, ["report", str(wd)])
    assert res.exit_code == 0, res.output
    assert f"Rapport : 6 figure(s), 2 vignette(s) → {wd / 'report.html'}" in res.output
    assert "Vignette absente pour Gaia DR3 1004 : étoile non mesurée sur l'image H retenue" in res.output
    html = (wd / "report.html").read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>") and "Gaia DR3 1000 — candidate" in html
    assert (wd / "results" / "plots" / "cutouts" / "1000.png").exists()
    assert (wd / "logs" / "report.log").exists()


def test_report_command_on_a_partial_or_wrong_folder(tmp_path):
    res = runner.invoke(app, ["report", str(tmp_path)])
    assert res.exit_code == 1 and "n'est pas un dossier de travail de varstar" in res.output
    (tmp_path / "inventory.json").write_text('{"root": "/raw/x", "light_groups": []}', encoding="utf-8")
    res = runner.invoke(app, ["report", str(tmp_path)])
    assert res.exit_code == 0, res.output
    assert "Sections incomplètes (données absentes) : " in res.output
    assert "étape(s) à relancer : check, detect, differential, quality" in res.output
    (tmp_path / "config.used.yaml").write_text("matching:\n  temp_tolerance_c: chaud\n", encoding="utf-8")
    res = runner.invoke(app, ["report", str(tmp_path)])
    assert res.exit_code == 1 and "ERREUR : Configuration invalide" in res.output


def test_inject_command_needs_a_complete_run(tmp_path):
    res = runner.invoke(app, ["inject", str(tmp_path)])
    assert res.exit_code == 1 and "n'est pas un dossier de travail de varstar" in res.output
    (tmp_path / "inventory.json").write_text('{"root": "/nulle/part"}', encoding="utf-8")
    res = runner.invoke(app, ["inject", str(tmp_path)])
    assert res.exit_code == 1 and "dossier source /nulle/part introuvable" in res.output


def doctor_config(tmp_path, siril_version="1.4.5"):
    cli = tmp_path / "siril-cli"
    cli.write_text(f"#!/bin/sh\necho siril {siril_version}\n")
    cli.chmod(0o755)
    cfg = tmp_path / "my.yaml"
    cfg.write_text(f"paths:\n  siril_cli: {cli}\n  library: {tmp_path / 'library'}\n", encoding="utf-8")
    return cfg


def test_doctor_command(tmp_path, monkeypatch):
    cfg = doctor_config(tmp_path)
    res = runner.invoke(app, ["doctor", "-c", str(cfg), "--offline"])
    assert res.exit_code == 0, res.output
    assert "[OK] Siril 1.4.5" in res.output and "--offline" in res.output and "aucune erreur" in res.output
    assert not (tmp_path / "library").exists()

    old = doctor_config(tmp_path, "1.2.6")
    res = runner.invoke(app, ["doctor", "-c", str(old), "--offline"])
    assert res.exit_code == 1 and "[ERREUR] Siril 1.2.6" in res.output and "      → " in res.output
    assert "1 erreur(s)" in res.output

    old.write_text("paths:\n  inconnu: 1\n", encoding="utf-8")
    res = runner.invoke(app, ["doctor", "-c", str(old), "--offline"])
    assert res.exit_code == 1 and "inconnu" in res.output and "non vérifiés" in res.output

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("")
    assert "config.yaml existe mais n'est pas lu" in runner.invoke(app, ["doctor", "--offline"]).output
