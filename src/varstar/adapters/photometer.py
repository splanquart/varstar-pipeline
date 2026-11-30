"""``Photometer`` adapter: ``domain.photometry.measure_frame`` on calibrated FITS files, in parallel.

Each worker reads the calibrated frame, its raw light (saturation test on the raw peak) and the
masks of its group; nothing is written. The raw lights are opened read-only.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from typing import Callable

import numpy as np

from ..domain.photometry import PHOTOMETRY_VERSION, ApertureSettings, FrameJob, FramePhotometry, measure_frame
from .pixel_stats import read_image


@lru_cache(maxsize=4)
def _mask(path: str) -> np.ndarray:
    """Masks are shared by every frame of a group: read once per worker."""
    return read_image(path)


def measure_job(job: FrameJob, settings: ApertureSettings) -> FramePhotometry:
    """Top-level (runs in worker processes); a file that cannot be read gives a failed measure."""
    try:
        img = read_image(job.calibrated)
    except FileNotFoundError:
        return FramePhotometry.failed("image calibrée introuvable")
    except (OSError, ValueError, TypeError) as exc:
        return FramePhotometry.failed(f"image calibrée illisible ({exc})")
    notes: list[str] = []
    raw = None
    if job.raw:
        try:
            raw = read_image(job.raw)
        except (OSError, ValueError, TypeError) as exc:
            notes.append(f"image brute illisible ({exc}) : saturation estimée sur l'image calibrée")
    masks = {}
    for name, path in (("bpm", job.bpm), ("ampglow", job.ampglow)):
        if path:
            try:
                masks[name] = _mask(path)
            except (OSError, ValueError, TypeError) as exc:
                return FramePhotometry.failed(f"masque illisible {path} ({exc})")
    out = measure_frame(img, job.x, job.y, job.fwhm_px, job.gain, settings, raw=raw, **masks)
    if notes and out.ok:
        return FramePhotometry(out.columns, notes=tuple(notes))
    return out


class InternalPhotometer:
    def __init__(self, processes: int = 1):
        self.processes = max(1, int(processes))

    def name(self) -> str:
        return f"interne v{PHOTOMETRY_VERSION}"

    def measure(self, jobs: list[FrameJob], settings: ApertureSettings,
                progress: Callable[[str], None] | None = None) -> dict[str, FramePhotometry]:
        if self.processes > 1 and len(jobs) > 2:
            with ProcessPoolExecutor(min(self.processes, len(jobs))) as ex:
                results = list(ex.map(measure_job, jobs, [settings] * len(jobs), chunksize=1))
        else:
            results = [measure_job(j, settings) for j in jobs]
        return {j.calibrated: r for j, r in zip(jobs, results)}
