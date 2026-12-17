#!/usr/bin/env python3
"""Vérifie l'installation même si rien n'est installé : « python3 tools/doctor.py -c config.yaml ».

Dit si l'environnement .venv manque ou si une bibliothèque n'y est pas installée ; sinon lance
« varstar doctor » avec les mêmes options. N'importe quel Python 3 suffit (celui de macOS convient) :
ce script n'utilise que la bibliothèque standard, et passe ensuite la main au Python de .venv.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))      # works before varstar is installed
sys.dont_write_bytecode = True

from varstar.cli import launcher  # noqa: E402
from varstar.domain.doctor import VENV_ABSENT, VENV_BROKEN, VENV_EMPTY, check_venv  # noqa: E402


def in_venv(venv: Path) -> bool:
    return venv.is_dir() and os.path.samefile(sys.prefix, venv)


def main(root: Path = ROOT) -> None:
    venv = root / ".venv"
    if not in_venv(venv):
        if not venv.is_dir():
            launcher.stop([check_venv(str(venv), VENV_ABSENT)])
        python = venv / "bin" / "python"
        if not (venv / "pyvenv.cfg").is_file() or not os.access(python, os.X_OK):
            launcher.stop([check_venv(str(venv), VENV_BROKEN)])
        os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
    if not (venv / "bin" / "varstar").exists():
        launcher.stop([check_venv(str(venv), VENV_EMPTY), *launcher.environment()])
    sys.argv = ["varstar", "doctor", *sys.argv[1:]]
    launcher.main()


if __name__ == "__main__":
    main()
