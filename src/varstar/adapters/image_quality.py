"""``ImageMeasurer`` adapter: ``domain.quality.measure_image`` on calibrated FITS files, in parallel.

The images are read-only: only their pixels are used, the measures are returned to the use case.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from typing import Callable

from ..domain.quality import QUALITY_VERSION, ImageMeasure, MeasureSettings, measure_image
from .pixel_stats import read_image


def measure_file(path: str, settings: MeasureSettings) -> ImageMeasure:
    """Top-level (runs in worker processes); an unreadable file gives a failed measure."""
    try:
        img = read_image(path)
    except FileNotFoundError:
        return ImageMeasure.failed("image calibrée introuvable")
    except (OSError, ValueError, TypeError) as exc:
        return ImageMeasure.failed(f"image illisible ({exc})")
    if img.ndim != 2:
        return ImageMeasure.failed(f"image à {img.ndim} dimension(s), 2 attendues")
    return measure_image(img, settings)


class InternalImageMeasurer:
    def __init__(self, processes: int = 1):
        self.processes = max(1, int(processes))

    def name(self) -> str:
        return f"interne v{QUALITY_VERSION}"

    def measure(self, paths: list[str], settings: MeasureSettings,
                progress: Callable[[str], None] | None = None) -> dict[str, ImageMeasure]:
        if self.processes > 1 and len(paths) > 2:
            with ProcessPoolExecutor(min(self.processes, len(paths))) as ex:
                results = list(ex.map(measure_file, paths, [settings] * len(paths), chunksize=2))
        else:
            results = [measure_file(p, settings) for p in paths]
        return dict(zip(paths, results))
