"""Terminal layout of « varstar doctor »."""

import io
from pathlib import Path

import pytest
from rich.console import Console

from varstar.adapters.reporting.doctor_console import PIPE_W, DoctorView, console, short_path
from varstar.domain.doctor import CATALOGS, ERROR, OK, TOOLS, WARNING, Diagnostic, verdict

ITEMS = [Diagnostic(OK, TOOLS, "Siril", "1.4.5", "/Applications/Siril.app/Contents/MacOS/siril-cli"),
         Diagnostic(OK, TOOLS, "Masters", "accessible", "/lib"),
         Diagnostic(WARNING, CATALOGS, "VSX", "0 serveur sur 1", "", "VSX injoignable : rien ne sera reconnu",
                    "réessayer plus tard"),
         Diagnostic(WARNING, CATALOGS, "vizier.org", "en panne", "erreur HTTP 404", level=1)]


def render(items, terminal=False, width=100):
    out = Console(file=io.StringIO(), width=width, force_terminal=terminal, highlight=False,
                  color_system="standard" if terminal else None)
    with DoctorView(out) as view:
        view.progress("VSX : vizier.org…")
        for d in items:
            view.add(d)
        view.finish(verdict(items), "varstar inventory <dossier>")
    return out.file.getvalue()


def test_lines_are_indented_under_their_section():
    lines = [line.rstrip() for line in render(ITEMS).splitlines()]
    assert lines.count("🔭 Outils") == 1 and "🌐 Catalogues" in lines
    siril, vsx, server = (next(ln for ln in lines if f"  {n} " in ln) for n in ("Siril", "VSX", "vizier.org"))
    assert siril.startswith("     ✅  Siril") and vsx.startswith("     🟠  VSX")
    assert server.startswith("          🟠  vizier.org")
    assert vsx.index("0 serveur") == server.index("en panne") == siril.index("1.4.5")


def test_verdict_comes_last_with_the_fixes():
    text = render(ITEMS)
    end = text[text.index("╭"):]
    assert "🟠 Prêt à lancer, 1 point à surveiller" in end and "→ réessayer plus tard" in end
    assert "vizier.org" not in end and text.rstrip().endswith("╯")
    assert "varstar inventory" in render(ITEMS[:2]) and "varstar inventory" not in end


def test_colours_and_animation_only_in_a_terminal():
    plain, coloured = render(ITEMS), render(ITEMS, terminal=True)
    assert "\x1b" not in plain and "vizier.org…" not in plain
    assert "\x1b[32m" in coloured and "vizier.org…" in coloured


@pytest.mark.parametrize("width", [60, 80, 120])
def test_frame_fits_the_terminal(width):
    frame = [ln for ln in render(ITEMS, width=width).splitlines() if ln.startswith("╰")]
    assert len(frame) == 1 and len(frame[0]) <= width


def test_markup_in_a_message_is_printed_as_is():
    d = Diagnostic(ERROR, TOOLS, "x", "[l.1 c.8]", "[bold]a", "[red]y : z", "[/]")
    text = render([d])
    assert all(part in text for part in ("[l.1 c.8]", "[bold]a", "[red]y : z", "[/]"))


def test_short_path():
    assert short_path(str(Path.home() / "lib"), 40) == "~/lib" and short_path("3,7 s", 1) == "3,7 s"
    siril = "/Applications/Siril.app/Contents/MacOS/siril-cli"
    assert short_path(siril, 60) == siril and short_path(siril, 22) == "…/MacOS/siril-cli"
    assert short_path(siril, 5) == "…/siril-cli"


def test_one_line_per_check_in_80_columns():
    long = Diagnostic(WARNING, CATALOGS, "gaia.ari.uni-heidelberg.de", "en panne", "Incorrect ADQL query: " + "x " * 20,
                      level=1)
    slow = Diagnostic(WARNING, CATALOGS, "gea.esac.esa.int", "en panne", "pas de réponse en 60 s", level=1)
    text = render([long, slow], width=80)
    lines = text[text.index("🌐"):text.index("╭")].strip().splitlines()
    assert len(lines) == 3 and "heidelberg.de en panne" in lines[1]
    assert lines[1].rstrip().endswith("…") and lines[2].rstrip().endswith("pas de réponse en 60 s")


def test_outside_a_terminal_lines_are_not_cut(monkeypatch):
    monkeypatch.setattr("sys.stdout", io.StringIO())
    assert console().width == PIPE_W
