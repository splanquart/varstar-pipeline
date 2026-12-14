"""``FrameInjector`` adapter: copies of calibrated FITS frames with artificial stars (issue #26), in parallel.

Each worker reads a calibrated frame (header kept), adds the artificial stars of its job
(``domain.injection.add_stars``, photon noise seeded per frame) and writes the copy as float32 under the
injection folder. The source frame is opened read-only and never modified; the raw lights are not read.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable

import numpy as np
from astropy.io import fits

from ..domain.injection import INJECTION_VERSION, InjectionJob, add_stars


def inject_job(job: InjectionJob) -> str | None:
    """Top-level (runs in worker processes): None when the copy is written, else the reason."""
    if Path(job.source).resolve() == Path(job.target).resolve():
        return "la copie remplacerait l'image calibrée : refusé"
    try:
        with fits.open(job.source, memmap=False) as hdul:
            header = hdul[0].header.copy()
            data = np.asarray(hdul[0].data, dtype=np.float32)
    except FileNotFoundError:
        return "image calibrée introuvable"
    except (OSError, ValueError, TypeError) as exc:
        return f"image calibrée illisible ({exc})"
    out = add_stars(data, job.x, job.y, job.flux, job.fwhm_px, job.gain, np.random.default_rng(job.seed))
    header["VSINJECT"] = (int(np.count_nonzero(np.isfinite(job.flux))), "artificial stars (varstar inject)")
    header["HISTORY"] = f"varstar inject v{INJECTION_VERSION}: copy of {os.path.basename(job.source)}"
    target = Path(job.target)
    tmp = target.with_name(target.name + ".part")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fits.writeto(tmp, out, header, overwrite=True)
        os.replace(tmp, target)
    except OSError as exc:
        return f"copie impossible ({exc})"
    return None


class InternalFrameInjector:
    def __init__(self, processes: int = 1):
        self.processes = max(1, int(processes))

    def name(self) -> str:
        return f"interne v{INJECTION_VERSION}"

    def inject(self, jobs: list[InjectionJob],
               progress: Callable[[str], None] | None = None) -> dict[str, str | None]:
        if self.processes > 1 and len(jobs) > 2:
            with ProcessPoolExecutor(min(self.processes, len(jobs))) as ex:
                results = list(ex.map(inject_job, jobs, chunksize=1))
        else:
            results = [inject_job(j) for j in jobs]
        return {j.target: r for j, r in zip(jobs, results)}
