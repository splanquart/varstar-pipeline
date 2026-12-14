"""report.html: layout of the report (snapshot), escaping, figures embedded in base64."""

import base64

import pytest

from builders import injection_summary, report_inputs
from varstar.adapters.reporting.html_report import HtmlReportAdapter, text
from varstar.domain.report import (Figure, Paragraph, Report, Section, build_report, night_quality, rms_mag_plots)

FIGURES = {"results/plots/quality_2021-09-06.png": b"Q", "results/plots/rms_mag_H.png": b"H",
           "results/plots/rms_mag_S.png": b"S", "results/plots/cutouts/1000.png": b"C",
           "results/folded/1000.png": b"F"}


def sample_report():
    inp = report_inputs(figures=frozenset(FIGURES), injection=injection_summary())
    return build_report(inp, night_quality(inp), rms_mag_plots(inp.variability, 5.0))


def test_html_report_snapshot(snapshot):
    snapshot("report.html", HtmlReportAdapter().html(sample_report(), FIGURES))


def test_self_contained():
    html = HtmlReportAdapter().html(sample_report(), FIGURES)
    assert html.startswith("<!DOCTYPE html>") and '<html lang="fr">' in html and "<style>" in html
    assert "http" not in html and "<script" not in html and "<link" not in html     # nothing to fetch
    for data in FIGURES.values():
        assert "data:image/png;base64," + base64.b64encode(data).decode() in html
    assert '<a href="#etoile-1000">1000</a>' in html and 'id="etoile-1000"' in html


def test_escaping_and_code():
    assert text("a < b & `qa/qa.md`") == "a &lt; b &amp; <code>qa/qa.md</code>"
    html = HtmlReportAdapter().html(sample_report(), FIGURES)
    assert "mal rangé(s) &lt;dossier&gt;" in html


def test_missing_figure_and_unknown_block():
    r = Report("T", "s", (Section("a", "A", (Figure("x.png", "légende"), Paragraph("rien", "missing"))),), ())
    html = HtmlReportAdapter().html(r, {})
    assert '<p class="missing">Figure absente : x.png</p>' in html and '<p class="missing">rien</p>' in html
    with pytest.raises(TypeError, match="bloc de rapport inconnu"):
        HtmlReportAdapter().html(Report("T", "s", (Section("a", "A", (object(),)),), ()), {})
