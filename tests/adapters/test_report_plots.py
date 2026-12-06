"""Figures of the report with matplotlib: valid PNGs, including the edge cases (empty, NaN)."""

import numpy as np

from builders import report_inputs
from varstar.adapters.report_plots import MatplotlibReportPlotter, _hour_label
from varstar.domain.report import Cutout, NightQuality, cutout_frames, make_cutout, night_quality, rms_mag_plots

PNG = b"\x89PNG\r\n\x1a\n"


def test_quality_figure():
    (nq,) = night_quality(report_inputs())
    assert MatplotlibReportPlotter(dpi=30).quality_png(nq).startswith(PNG)
    empty = NightQuality("2021-09-06", "x", nq.hours, nq.band, nq.fwhm_arcsec, nq.background_adu,
                         np.full(nq.hours.size, np.nan), nq.kept)
    assert MatplotlibReportPlotter(dpi=30).quality_png(empty).startswith(PNG)


def test_rms_mag_figure():
    for p in rms_mag_plots(report_inputs().variability, 5.0):
        assert MatplotlibReportPlotter(dpi=30).rms_mag_png(p).startswith(PNG)


def test_cutout_figure():
    frame = cutout_frames(report_inputs())["H"]
    img = np.random.default_rng(1).normal(100, 5, (80, 80)).astype(np.float32)
    c = make_cutout("1", frame, img, 40, 40, np.array([45.0]), np.array([42.0]), {})
    assert MatplotlibReportPlotter(dpi=30).cutout_png(c).startswith(PNG)
    blank = Cutout("2", "t", np.full((5, 5), np.nan), 2, 2, np.nan, 0.0, 3.0, np.empty(0), np.empty(0))
    assert MatplotlibReportPlotter(dpi=30).cutout_png(blank).startswith(PNG)


def test_hour_labels_wrap_at_midnight():
    assert _hour_label(23.5) == "23:30" and _hour_label(25.25) == "01:15"
