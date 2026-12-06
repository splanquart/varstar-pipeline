"""``ReportRenderer``: report.html, one self-contained file (CSS inside, figures embedded in base64).

Pure layout of ``domain.report.Report``: every word comes from the domain, only the HTML is decided here.
"""

from __future__ import annotations

import base64
import html
import re
from pathlib import PurePath
from typing import Any, Mapping

from ...domain.report import (SEVERITY_FR, Bullets, Checks, Details, Figure, Link, Paragraph, Report, Section,
                              StarCard, Table, check_title)

CSS = """
body { font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; margin: 0 auto; max-width: 1180px;
       padding: 0 1.2em 2em; color: #1d1d1f; line-height: 1.45; }
header { border-bottom: 2px solid #ddd; margin-bottom: 1em; }
h1 { margin: 0.6em 0 0.1em; font-size: 1.7em; }
h2 { margin-top: 1.8em; border-bottom: 1px solid #e3e3e3; padding-bottom: 0.2em; }
h3 { margin: 0 0 0.4em; font-size: 1.05em; }
.sub { color: #666; margin: 0 0 0.6em; }
nav ol { columns: 2; margin: 0.4em 0 1em; }
p.missing { background: #fff4e5; border-left: 4px solid #f0a020; padding: 0.4em 0.7em; }
p.note { color: #555; font-style: italic; }
code { background: #f3f3f3; padding: 0 0.2em; border-radius: 3px; font-size: 0.92em; }
.table-wrap { overflow-x: auto; margin: 0.6em 0 1em; }
table { border-collapse: collapse; font-size: 0.85em; }
caption { caption-side: bottom; text-align: left; color: #666; padding-top: 0.3em; }
th, td { border: 1px solid #ddd; padding: 0.25em 0.5em; vertical-align: top; text-align: left; }
th { background: #f5f5f7; }
td.num { text-align: right; white-space: nowrap; }
tbody tr:nth-child(even) { background: #fafafa; }
figure { margin: 0.8em 0; }
figure img { max-width: 100%; height: auto; border: 1px solid #eee; }
figure.small img { width: 260px; }
figcaption { color: #666; font-size: 0.85em; }
ul.checks { list-style: none; padding-left: 0; }
ul.checks li { border-left: 4px solid #999; padding: 0.3em 0.7em; margin: 0.4em 0; background: #fafafa; }
ul.checks li.error { border-color: #d0302a; }
ul.checks li.warning { border-color: #f0a020; }
ul.checks li.info { border-color: #4a90d9; }
ul.checks .more { color: #555; font-size: 0.9em; }
article.star { border: 1px solid #ddd; border-left: 5px solid #f0a020; border-radius: 4px; padding: 0.7em 1em;
               margin: 1em 0; }
article.star.candidate { border-left-color: #d0302a; }
.card-body { display: flex; flex-wrap: wrap; gap: 1em; }
.card-body .facts { flex: 1 1 320px; font-size: 0.9em; }
.card-body .figs { flex: 2 1 560px; display: flex; flex-wrap: wrap; gap: 0.8em; align-items: flex-start; }
.card-body .figs figure { margin: 0; }
footer { margin-top: 2.5em; border-top: 1px solid #ddd; color: #666; font-size: 0.85em; }
"""

CODE = re.compile(r"`([^`]+)`")


def text(s: Any) -> str:
    """Escaped text; `back-quoted` parts become <code>."""
    return CODE.sub(r"<code>\1</code>", html.escape(str(s), quote=False))


class HtmlReportAdapter:
    def html(self, report: Report, images: Mapping[str, bytes]) -> str:
        L = ["<!DOCTYPE html>", '<html lang="fr">', "<head>", '<meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             f"<title>{text(report.title)}</title>", f"<style>{CSS}</style>", "</head>", "<body>", "<header>",
             f"<h1>{text(report.title)}</h1>", f'<p class="sub">{text(report.subtitle)}</p>', "<nav><ol>"]
        L += [f'<li><a href="#{s.anchor}">{text(s.title)}</a></li>' for s in report.sections]
        L += ["</ol></nav>", "</header>"]
        for s in report.sections:
            L += self.section(s, images)
        L += ["<footer>"] + [f"<p>{text(f)}</p>" for f in report.footer] + ["</footer>", "</body>", "</html>", ""]
        return "\n".join(L)

    def section(self, s: Section, images: Mapping[str, bytes]) -> list[str]:
        L = [f'<section id="{html.escape(s.anchor)}">', f"<h2>{text(s.title)}</h2>"]
        for b in s.blocks:
            L += self.block(b, images)
        return L + ["</section>"]

    def block(self, b: Any, images: Mapping[str, bytes]) -> list[str]:
        if isinstance(b, Paragraph):
            cls = f' class="{b.kind}"' if b.kind else ""
            return [f"<p{cls}>{text(b.text)}</p>"]
        if isinstance(b, Bullets):
            return ["<ul>"] + [f"<li>{text(i)}</li>" for i in b.items] + ["</ul>"]
        if isinstance(b, Table):
            return self.table(b)
        if isinstance(b, Figure):
            return self.figure(b, images)
        if isinstance(b, Checks):
            return self.checks(b)
        if isinstance(b, Details):
            L = [f"<details><summary>{text(b.summary)}</summary>"]
            for x in b.blocks:
                L += self.block(x, images)
            return L + ["</details>"]
        if isinstance(b, StarCard):
            L = [f'<article class="star {html.escape(b.status)}" id="{html.escape(b.anchor)}">',
                 f"<h3>{text(b.title)}</h3>", '<div class="card-body">', '<div class="facts"><ul>']
            L += [f"<li>{text(f)}</li>" for f in b.facts]
            L += ["</ul></div>", '<div class="figs">']
            for f in b.figures:
                L += self.figure(f, images)
            return L + ["</div>", "</div>", "</article>"]
        raise TypeError(f"bloc de rapport inconnu : {type(b).__name__}")

    @staticmethod
    def cell(c: Any) -> str:
        if isinstance(c, Link):
            return f'<a href="#{html.escape(c.anchor)}">{text(c.text)}</a>'
        return text(c)

    def table(self, t: Table) -> list[str]:
        L = ['<div class="table-wrap"><table>']
        if t.caption:
            L.append(f"<caption>{text(t.caption)}</caption>")
        L.append("<thead><tr>" + "".join(f"<th>{text(c)}</th>" for c in t.columns) + "</tr></thead>")
        L.append("<tbody>")
        for row in t.rows:
            L.append("<tr>" + "".join(('<td class="num">' if i in t.numeric else "<td>") + self.cell(c) + "</td>"
                                      for i, c in enumerate(row)) + "</tr>")
        return L + ["</tbody>", "</table></div>"]

    @staticmethod
    def figure(f: Figure, images: Mapping[str, bytes]) -> list[str]:
        data = images.get(f.rel)
        if data is None:
            return [f'<p class="missing">Figure absente : {text(f.rel)}</p>']
        cls = f' class="{f.width}"' if f.width else ""
        src = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
        return [f"<figure{cls}>", f'<img src="{src}" alt="{html.escape(f.caption)}">',
                f"<figcaption>{text(f.caption)} <code>{text(f.rel)}</code></figcaption>", "</figure>"]

    @staticmethod
    def checks(c: Checks) -> list[str]:
        L = ['<ul class="checks">']
        for i in c.items:
            L.append(f'<li class="{html.escape(i.severity)}"><strong>{text(i.check)} — {text(check_title(i.check))}'
                     f"</strong> ({SEVERITY_FR.get(i.severity, i.severity)}) : {text(i.message)}")
            if i.impact:
                L.append(f'<div class="more">Impact : {text(i.impact)}</div>')
            if i.advice:
                L.append(f'<div class="more">Conseil pour la prochaine séance : {text(i.advice)}</div>')
            if i.files:
                shown = ", ".join(f"<code>{text(PurePath(f).name)}</code>" for f in i.files[:3])
                more = f" (+{len(i.files) - 3})" if len(i.files) > 3 else ""
                L.append(f'<div class="more">Fichiers : {shown}{more}</div>')
            L.append("</li>")
        return L + ["</ul>"]
