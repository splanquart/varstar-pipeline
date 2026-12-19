"""Terminal layout of « varstar doctor »: one line per check under its section, then the verdict in a frame.

Every state has its own emoji, so the result is also readable without colours. Only emoji that terminals
draw two cells wide are used (« ⚠️ » is not one of them: it shifts the columns). Outside a terminal (file,
pipe), rich drops the colours and no animation is shown.
"""

from __future__ import annotations

from pathlib import Path

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.status import Status
from rich.table import Table
from rich.text import Text

from ...domain.doctor import CATALOGS, ENVIRONMENT, ERROR, INFO, OK, SKIPPED, TOOLS, WARNING, Diagnostic, Verdict

ICONS = {OK: "✅", INFO: "⚪", SKIPPED: "⚪", WARNING: "🟠", ERROR: "❌"}
STYLES = {OK: "green", INFO: "dim", SKIPPED: "dim", WARNING: "yellow", ERROR: "bold red"}
SECTIONS = {ENVIRONMENT: "💻 Environnement", TOOLS: "🔭 Outils", CATALOGS: "🌐 Catalogues"}

INDENT = 5                        # spaces before the lines of a section, and more for each sub-level
ICON_W, NAME_W, STATE_W = 4, 32, 17      # leaves 22 characters of detail in an 80-column terminal
PANEL_W = 88
PIPE_W = 200                      # outside a terminal: never cut a line


def console() -> Console:
    out = Console(highlight=False)
    return out if out.is_terminal else Console(highlight=False, width=PIPE_W)


def short_path(text: str, width: int) -> str:
    """A path with « ~ », reduced to its last folders (« …/MacOS/siril-cli ») when it is wider than ``width``;
    any other text as is."""
    if not text.startswith("/"):
        return text
    home = str(Path.home())
    if text == home or text.startswith(home + "/"):
        text = "~" + text[len(home):]
    if len(text) <= width:
        return text
    parts = text.split("/")
    tails = ("…/" + "/".join(parts[i:]) for i in range(1, len(parts)))
    return next((t for t in tails if len(t) <= width), "…/" + parts[-1])


class DoctorView:
    """Prints the diagnostics as they come; use it as a context manager (the animation is always stopped)."""

    def __init__(self, out: Console | None = None):
        self.out = out or console()
        self._section: str | None = None
        self._status: Status | None = None

    def __enter__(self) -> "DoctorView":
        self.out.print(Text("\n🩺 varstar doctor", style="bold"))
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop()

    def _stop(self) -> None:
        if self._status is not None:
            self._status.stop()
            self._status = None

    def progress(self, message: str) -> None:
        """What is being waited for (animated line, terminal only)."""
        if not self.out.is_terminal:
            return
        if self._status is None:
            self._status = self.out.status("")
            self._status.start()
        self._status.update(Text(message, style="dim"))

    def add(self, d: Diagnostic) -> None:
        self._stop()
        if d.section != self._section:
            self._section = d.section
            self.out.print(Text("\n" + SECTIONS[d.section], style="bold cyan"))
        left = INDENT * (1 + d.level)
        name_w = NAME_W - INDENT * d.level
        row = Table.grid()
        for width in (left, ICON_W, name_w, STATE_W):
            row.add_column(width=width)
        row.add_column()
        room = max(self.out.width - left - ICON_W - name_w - STATE_W, 1)
        detail = Text(short_path(d.detail, room), style="dim")
        detail.truncate(room, overflow="ellipsis")      # one line per check; rich would squeeze the other columns
        row.add_row("", ICONS[d.severity], Text(d.name, style="dim" if d.level else "bold"),
                    Text(d.state, style=STYLES[d.severity]), detail)
        self.out.print(row)

    def finish(self, v: Verdict, next_step: str) -> None:
        """Verdict and fixes; ``next_step`` is the command to type when there is nothing to fix."""
        self._stop()
        body = Table.grid()
        body.add_column(width=ICON_W - 1)
        body.add_column(overflow="fold")
        for i, d in enumerate(v.problems):
            if i:
                body.add_row("", "")
            subject, sep, rest = d.problem.partition(" : ")
            body.add_row(ICONS[d.severity], Text.assemble((subject, "bold"), sep, rest))
            if d.advice:
                body.add_row("", Text.assemble(("→ ", "cyan"), d.advice))
        if not v.problems:
            body.add_row("🚀", Text.assemble("Pour commencer : ", (next_step, "bold")))
        self.out.print()
        self.out.print(Panel(body, title=Text(f"{ICONS[v.severity]} {v.title}", style="bold"), title_align="left",
                             border_style={OK: "green", WARNING: "yellow", ERROR: "red"}[v.severity],
                             box=box.ROUNDED, padding=(1, 2), width=min(PANEL_W, self.out.width)))
