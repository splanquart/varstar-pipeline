"""Start-up when the installation is incomplete: a clear report, never a traceback.

Real processes: a virtual environment without any library, or one library hidden from the current one.
https://github.com/splanquart/varstar-pipeline/issues/50
"""

import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HIDE = """
import sys
class Hide:
    def find_spec(self, name, path=None, target=None):
        if name == {name!r}:
            raise ModuleNotFoundError("No module named " + {name!r}, name={name!r})
sys.meta_path.insert(0, Hide())
sys.argv = ["varstar", "doctor", "--offline"]
from varstar.cli import app
app()
"""


def run(*cmd, **env):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1", **env}
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=env, timeout=120)


@pytest.fixture(scope="module")
def bare(tmp_path_factory):
    """A copy of the project (what the start-up needs) whose .venv contains no library."""
    root = tmp_path_factory.mktemp("project")
    (root / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "doctor.py", root / "tools")
    shutil.copy(ROOT / "pyproject.toml", root)
    shutil.copytree(ROOT / "src" / "varstar", root / "src" / "varstar", ignore=shutil.ignore_patterns("__pycache__"))
    venv.create(root / ".venv", with_pip=False)
    return root


def failed(p, *texts):
    assert p.returncode == 1
    assert "Traceback" not in p.stderr
    assert "varstar ne peut pas démarrer" in p.stderr and "tools/setup.sh" in p.stderr
    for text in texts:
        assert text in p.stderr


def test_command_without_any_library(bare):
    p = run(bare / ".venv/bin/python", "-c", "from varstar.cli import app; app()", PYTHONPATH=str(bare / "src"))
    failed(p, "manquantes", "numpy", "typer", "rich")


@pytest.mark.parametrize("name", ["typer", "yaml", "numpy"])
def test_library_that_does_not_load(name):
    failed(run(sys.executable, "-c", HIDE.format(name=name)), "Bibliothèques", "inutilisable", name)


def test_a_bug_of_varstar_is_not_hidden():
    p = run(sys.executable, "-c", HIDE.format(name="varstar.cli.app"))
    assert p.returncode == 1 and "Traceback" in p.stderr


def test_python_too_old(monkeypatch, capsys):
    from varstar.cli import launcher
    monkeypatch.setattr(sys, "version_info", (3, 9, 6))
    with pytest.raises(SystemExit):
        launcher.main()
    err = capsys.readouterr().err
    assert "3.9.6" in err and "Bibliothèques" not in err


def doctor(root, python=sys.executable):
    return run(python, root / "tools" / "doctor.py", "--offline", PYTHONPATH="")


def test_script_without_venv(bare, tmp_path):
    root = tmp_path / "fresh"
    shutil.copytree(bare, root, ignore=shutil.ignore_patterns(".venv"))
    p = doctor(root)
    failed(p, ".venv", "pas créé", "lancer tools/setup.sh")
    assert not (root / ".venv").exists()


def test_script_with_an_empty_venv(bare):
    failed(doctor(bare), ".venv", "incomplet", "manquantes", "numpy")


def test_script_with_a_broken_venv(bare, tmp_path):
    root = tmp_path / "broken"
    shutil.copytree(bare, root, ignore=shutil.ignore_patterns(".venv"))
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "pyvenv.cfg").write_text("")
    (root / ".venv" / "bin" / "python").symlink_to(tmp_path / "python-removed")
    failed(doctor(root), ".venv", "inutilisable", "rm -rf .venv")


@pytest.mark.skipif(not os.access("/usr/bin/python3", os.X_OK), reason="no system Python")
def test_script_with_the_system_python(bare, tmp_path):
    root = tmp_path / "fresh"
    shutil.copytree(bare, root, ignore=shutil.ignore_patterns(".venv"))
    failed(doctor(root, "/usr/bin/python3"), "pas créé")


@pytest.mark.skipif(not (Path(sys.prefix) / "bin" / "varstar").exists(), reason="varstar is not installed here")
def test_script_hands_over_to_the_full_doctor(bare, tmp_path):
    root = tmp_path / "complete"
    shutil.copytree(bare, root, ignore=shutil.ignore_patterns(".venv"))
    (root / ".venv").symlink_to(sys.prefix)
    p = doctor(root, "/usr/bin/python3" if os.access("/usr/bin/python3", os.X_OK) else sys.executable)
    assert "varstar doctor" in p.stdout and "Catalogues" in p.stdout and "Traceback" not in p.stderr
