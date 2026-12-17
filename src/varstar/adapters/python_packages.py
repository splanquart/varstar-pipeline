"""Which required Python libraries are installed.

Standard library only: this module also runs when nothing is installed (see ``cli.launcher``).
"""

from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[3] / "pyproject.toml"


def required_packages(pyproject: Path = PYPROJECT) -> list[str]:
    """Libraries varstar needs. The project file comes first: after a « git pull » that adds a library, the
    metadata written by the last installation do not know it yet. Empty when neither can be read."""
    requirements: list[str] = []
    if pyproject.is_file():
        import tomllib                            # Python >= 3.11: checked before by the launcher
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        if project.get("name") == "varstar":
            requirements = project.get("dependencies", [])
    if not requirements:
        try:
            requirements = metadata.requires("varstar") or []
        except metadata.PackageNotFoundError:
            return []
    return [re.match(r"[\w.-]+", r)[0] for r in requirements if "extra ==" not in r]      # extras: test tools


def installed_packages(pyproject: Path = PYPROJECT) -> dict[str, str | None]:
    """Required library → installed version, None when it is missing."""
    out: dict[str, str | None] = {}
    for name in required_packages(pyproject):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out
