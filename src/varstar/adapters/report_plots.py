"""``ReportPlotter`` with matplotlib (Agg, no display): figures of the final report.

- quality over one night: FWHM, sky background and zero point against the UTC hour, one colour per filter,
  rejected images as crosses;
- scatter–magnitude diagram of one filter: scatter (left) and range (right) of every star, envelope and
  threshold, candidates, stars to confirm and VSX variables marked;
- vignette of a star: asinh stretch, aperture, sky annulus and the other catalogue stars.
"""

from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import Circle  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from ..domain.report import Cutout, NightQuality, RmsMagPlot  # noqa: E402
from .curve_plot import COLOURS  # noqa: E402

STATUS_STYLE = {"candidate": ("tab:red", "candidates", 5), "to_confirm": ("tab:orange", "à confirmer", 4)}


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _hour_label(h: float, _pos: object = None) -> str:
    h = h % 24.0
    return f"{int(h):02d}:{int(round((h - int(h)) * 60)) % 60:02d}"


class MatplotlibReportPlotter:
    def __init__(self, dpi: int = 100):
        self.dpi = dpi

    def quality_png(self, night: NightQuality) -> bytes:
        fig, axes = plt.subplots(3, 1, figsize=(9, 6.6), sharex=True, dpi=self.dpi)
        panels = ((night.fwhm_arcsec, "FWHM (″)"), (night.background_adu, "fond (ADU)"),
                  (night.zp_mag, "point zéro (mag)\n↑ perte de flux"))
        for ax, (values, label) in zip(axes, panels):
            for b in sorted(set(night.band.tolist())):
                sel = night.band == b
                for kept, marker in ((True, "o"), (False, "x")):
                    s = sel & (night.kept == kept)
                    if np.any(s & np.isfinite(values)):
                        ax.plot(night.hours[s], values[s], marker, ms=4 if kept else 7, color=COLOURS.get(b),
                                label=(b if kept else f"{b} écartée"), ls="none")
            ax.set_ylabel(label, fontsize=8)
            ax.grid(alpha=0.3)
            if not np.any(np.isfinite(values)):
                ax.text(0.5, 0.5, "non disponible", transform=ax.transAxes, ha="center", va="center", color="gray")
        axes[0].legend(fontsize=7, loc="best", ncol=4)
        axes[0].set_title(f"Nuit du {night.night} ({night.label})", fontsize=9)
        axes[-1].xaxis.set_major_formatter(FuncFormatter(_hour_label))
        axes[-1].set_xlabel("heure UTC")
        fig.tight_layout()
        return _png(fig)

    def rms_mag_png(self, plot: RmsMagPlot) -> bytes:
        fig, axes = plt.subplots(1, 2, figsize=(11, 4.4), dpi=self.dpi)
        panels = ((axes[0], plot.scatter, plot.scatter_envelope, plot.scatter_threshold, "dispersion robuste (mag)"),
                  (axes[1], plot.spread, plot.spread_envelope, plot.spread_threshold, "plage 5–95 % (mag)"))
        for ax, values, env, thr, label in panels:
            ok = np.isfinite(values) & (values > 0) & np.isfinite(plot.mag)
            ax.plot(plot.mag[ok & ~plot.known], values[ok & ~plot.known], ".", ms=2, color="0.65", label="étoiles",
                    zorder=1)
            k = ok & plot.known
            if np.any(k):
                ax.plot(plot.mag[k], values[k], ".", ms=3, color="tab:blue", label=f"variables VSX ({k.sum()})",
                        zorder=2)
            if plot.curve_mag.size:
                ax.plot(plot.curve_mag, env, "-", color="black", lw=1, label="enveloppe", zorder=3)
                ax.plot(plot.curve_mag, thr, "--", color="black", lw=1, label=f"seuil ({plot.n_sigma:g} σ)",
                        zorder=3)
            for status, (colour, words, size) in STATUS_STYLE.items():
                s = ok & (plot.status == status)
                if np.any(s):
                    ax.plot(plot.mag[s], values[s], "o", ms=size, color=colour, label=words, zorder=4)
                    sk = s & plot.known
                    if np.any(sk):
                        ax.plot(plot.mag[sk], values[sk], "o", ms=size + 4, mfc="none", mec="black", mew=0.9,
                                zorder=5)
            ax.set_yscale("log")
            ax.set_xlabel("magnitude instrumentale médiane")
            ax.set_ylabel(label)
            ax.grid(alpha=0.3, which="both")
        axes[0].legend(fontsize=7, loc="upper left")
        fig.suptitle(f"Filtre {plot.band} : {plot.mag.size} étoile(s)", fontsize=9)
        fig.tight_layout()
        return _png(fig)

    def cutout_png(self, cutout: Cutout) -> bytes:
        fig, ax = plt.subplots(figsize=(3.4, 3.6), dpi=self.dpi)
        img = np.asarray(cutout.image, float)
        finite = img[np.isfinite(img)]
        if finite.size:
            lo, hi = np.percentile(finite, [50.0, 99.9])     # sky at zero, faint stars still visible
            scale = max(hi - lo, 1e-6)
            shown = np.arcsinh(np.clip((img - lo) / scale, 0, None) * 30.0) / np.arcsinh(30.0)
        else:
            shown = np.zeros_like(img)
        ax.imshow(np.nan_to_num(shown, nan=0.0), origin="lower", cmap="gray_r", interpolation="nearest")
        for r, style in ((cutout.r_aperture, "-"), (cutout.r_in, "--"), (cutout.r_out, "--")):
            if np.isfinite(r) and r > 0:
                ax.add_patch(Circle((cutout.x, cutout.y), r, fill=False, ls=style, lw=0.9, color="tab:red"))
        if cutout.others_x.size:
            ax.plot(cutout.others_x, cutout.others_y, "+", color="tab:blue", ms=6, mew=0.8)
        ax.set_xlim(-0.5, img.shape[1] - 0.5)
        ax.set_ylim(-0.5, img.shape[0] - 0.5)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(cutout.title, fontsize=6)
        fig.tight_layout()
        return _png(fig)
