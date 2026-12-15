"""The user documentation follows the code: every configuration key and every command option is
described (docs/CONFIGURATION.md, docs/CLI.md), and the README links resolve.

https://github.com/splanquart/varstar-pipeline/issues/48
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import typer
import yaml

from varstar.adapters.config_loader import load_defaults
from varstar.cli.app import app

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"


def sections(markdown: str) -> dict[str, str]:
    """Text of each ``## `name` `` (or ``## `varstar name` ``) section, keyed by name."""
    out: dict[str, str] = {}
    for block in re.split(r"^## ", markdown, flags=re.M)[1:]:
        title, _, body = block.partition("\n")
        m = re.fullmatch(r"`(?:varstar )?([\w-]+)`", title.strip())
        if m:
            out[m.group(1)] = body
    return out


def test_every_configuration_key_is_documented():
    doc = sections((DOCS / "CONFIGURATION.md").read_text(encoding="utf-8"))
    missing = [f"{section}.{key}" for section, keys in load_defaults().items() for key in keys
               if f"`{key}`" not in doc.get(section, "")]
    assert not missing, f"clés absentes de docs/CONFIGURATION.md : {missing}"


def test_configuration_doc_has_no_unknown_section():
    doc = sections((DOCS / "CONFIGURATION.md").read_text(encoding="utf-8"))
    assert set(doc) == set(load_defaults())


def test_example_config_matches_the_defaults():
    example = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    assert example == load_defaults()


def commands() -> dict[str, list[str]]:
    group = typer.main.get_command(app)
    return {name: [opt for p in cmd.params for opt in p.opts if opt.startswith("-")]
            for name, cmd in group.commands.items()}


def test_every_command_and_option_is_documented():
    doc = sections((DOCS / "CLI.md").read_text(encoding="utf-8"))
    missing = [f"{name} {opt}" for name, opts in commands().items() for opt in opts
               if opt != "--help" and f"`{opt}`" not in doc.get(name, "")]
    assert set(commands()) <= set(doc), f"commandes absentes de docs/CLI.md : {set(commands()) - set(doc)}"
    assert not missing, f"options absentes de docs/CLI.md : {missing}"


def test_every_pipeline_step_is_documented():
    from varstar.application.pipeline import STEPS
    run = sections((DOCS / "CLI.md").read_text(encoding="utf-8"))["run"]
    assert [s for s in STEPS if f"| `{s}` |" not in run] == []


@pytest.mark.parametrize("page", ["README.md", "docs/CLI.md", "docs/CONFIGURATION.md"])
def test_relative_links_resolve(page):
    path = ROOT / page
    links = re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", path.read_text(encoding="utf-8"))
    broken = [link for link in links if not link.startswith("http") and not (path.parent / link).exists()]
    assert not broken, f"liens cassés dans {page} : {broken}"


def test_setup_script_is_executable():
    script = ROOT / "tools" / "setup.sh"
    assert script.exists() and script.stat().st_mode & 0o111
