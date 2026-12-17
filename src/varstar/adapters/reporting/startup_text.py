"""Plain-text version of the « varstar doctor » report, for when ``rich`` itself may be missing.

Standard library only (see ``cli.launcher``). Same look as ``doctor_console``, without colours.
"""

from __future__ import annotations

from typing import Sequence

from ...domain.doctor import ERROR, OK, Diagnostic

ICONS = {OK: "✅", ERROR: "❌"}


def startup_text(diagnostics: Sequence[Diagnostic]) -> str:
    lines = ["", "💻 Environnement"]
    for d in diagnostics:
        lines.append(f"     {ICONS[d.severity]}  {d.name:<16}{d.state:<17}{d.detail}".rstrip())
    lines += ["", "❌ varstar ne peut pas démarrer"]
    advice = dict.fromkeys(d.advice for d in diagnostics if d.advice)      # the same fix only once
    lines += [f"   → {a}" for a in advice]
    return "\n".join(lines) + "\n"
