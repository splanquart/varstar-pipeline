"""Light-curve figures (matplotlib): a PNG, with or without the folded panel."""

import io

import numpy as np
from matplotlib import image

from varstar.adapters.curve_plot import MatplotlibCurvePlotter
from varstar.domain.periods import CurvePlot

PNG = b"\x89PNG\r\n\x1a\n"


def curve(period=np.nan):
    t = 2459464.45 + np.arange(30) * 5 / 1440
    band = np.array([("H", "S", "S")[i % 3] for i in range(30)])
    mag = 0.1 * np.sin(2 * np.pi * t / 0.04)
    freq = np.linspace(10, 48, 50)
    return CurvePlot("Gaia DR3 1 — candidate", "période 0,96 h", t, band, mag, np.full(30, 0.01), period,
                     float(t[0]), freq, np.exp(-((freq - 25) ** 2)))


def test_png_with_and_without_folding():
    plotter = MatplotlibCurvePlotter(dpi=50)
    plain = plotter.png(curve())
    folded = plotter.png(curve(0.04))
    assert plain.startswith(PNG) and folded.startswith(PNG)
    h_plain = image.imread(io.BytesIO(plain)).shape[0]
    h_folded = image.imread(io.BytesIO(folded)).shape[0]
    assert h_folded > 2.5 * h_plain                    # three panels instead of one
