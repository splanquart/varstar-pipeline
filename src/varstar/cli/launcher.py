"""What runs before anything else: the « varstar » command, and « python3 tools/doctor.py ».

The commands (``cli.app``) import every library of the pipeline. When one is missing, Python stops with a
traceback before « varstar doctor » can say anything: here the failure becomes a short report. Standard
library only, also in what is imported here (checked by tests/cli/test_launcher.py with a bare Python).
"""

from __future__ import annotations

import sys

from ..adapters.python_packages import installed_packages
from ..adapters.reporting.startup_text import startup_text
from ..domain.doctor import ERROR, Diagnostic, check_import, check_packages, check_python


def stop(diagnostics: list[Diagnostic]) -> None:
    print(startup_text(diagnostics), file=sys.stderr)
    raise SystemExit(1)


def environment(failure: ImportError | None = None) -> list[Diagnostic]:
    """State of Python and of the libraries; ``failure``: the import that stopped the command."""
    python = check_python(sys.version_info[:3])
    if python.severity == ERROR:
        return [python]                           # the libraries depend on it
    out = [python, check_packages(installed_packages())]
    if failure is not None and out[-1].severity != ERROR:
        out[-1] = check_import(failure.name, str(failure))      # installed, but it does not load
    return out


def main() -> None:
    if check_python(sys.version_info[:3]).severity == ERROR:
        stop(environment())
    try:
        from .app import app
    except ImportError as exc:
        if (exc.name or "").split(".")[0] == "varstar":
            raise                                 # a bug of varstar, not of the installation
        stop(environment(exc))
    app()
