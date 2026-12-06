"""``LightCurvePlotter`` with matplotlib (Agg, no display): the light curve against time and, when the
periodogram found a period, folded at that period (two cycles) with the periodogram itself."""

from __future__ import annotations

import io
import textwrap

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from ..domain.periods import CurvePlot, phase  # noqa: E402

COLOURS = {"H": "tab:red", "S": "tab:purple", "O": "tab:cyan", "L": "tab:gray", "R": "tab:orange",
           "G": "tab:green", "B": "tab:blue"}


class MatplotlibCurvePlotter:
    def __init__(self, dpi: int = 110):
        self.dpi = dpi

    def png(self, plot: CurvePlot) -> bytes:
        panels = 3 if plot.folded else 1
        fig, axes = plt.subplots(panels, 1, figsize=(8, 3.2 * panels), squeeze=False)
        ax_time = axes[0, 0]
        t0_day = float(np.floor(np.min(plot.t))) if plot.t.size else 0.0
        bands = sorted(set(plot.band.tolist()))
        for b in bands:
            sel = plot.band == b
            kw = dict(fmt="o", ms=3, lw=0.6, alpha=0.8, color=COLOURS.get(b), label=b)
            ax_time.errorbar(plot.t[sel] - t0_day, plot.mag[sel], yerr=plot.err[sel], **kw)
        ax_time.invert_yaxis()
        ax_time.set_xlabel(f"BJD_TDB − {t0_day:.0f} (j)")
        ax_time.set_ylabel("magnitude différentielle")
        ax_time.legend(fontsize=8, loc="best")
        lines = textwrap.wrap(plot.title, 100) + textwrap.wrap(plot.subtitle, 110)
        ax_time.set_title("\n".join(lines), fontsize=8)
        if plot.folded:
            ax_fold = axes[1, 0]
            ph = phase(plot.t, plot.period_days, plot.t0)
            for b in bands:
                sel = plot.band == b
                for shift in (0.0, 1.0):
                    ax_fold.errorbar(ph[sel] + shift, plot.mag[sel], yerr=plot.err[sel], fmt="o", ms=3, lw=0.6,
                                     alpha=0.8, color=COLOURS.get(b), label=b if shift == 0 else None)
            ax_fold.invert_yaxis()
            ax_fold.set_xlim(0, 2)
            ax_fold.set_xlabel(f"phase (P = {plot.period_days:.6f} j = {plot.period_days * 24:.3f} h)")
            ax_fold.set_ylabel("magnitude différentielle")
            ax_ls = axes[2, 0]
            if plot.frequency.size:
                ax_ls.plot(plot.frequency, plot.power, lw=0.7, color="black")
                ax_ls.axvline(1.0 / plot.period_days, color="tab:red", lw=0.8, ls="--")
            ax_ls.set_xlabel("fréquence (cycles par jour)")
            ax_ls.set_ylabel("puissance Lomb–Scargle")
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=self.dpi)
        plt.close(fig)
        return buf.getvalue()
