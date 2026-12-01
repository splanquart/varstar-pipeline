"""``TrailDetector`` adapter: ``domain.trails.search_frame`` on calibrated FITS files, in parallel.

Each worker reads the frame and its neighbours; the domain puts each neighbour on the pixel grid of the
frame by a whole-pixel shift (only to build the reference of the mask) and searches the residual.
Nothing is written.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable

from ..domain.trails import TRAILS_VERSION, TrailJob, TrailSearch, TrailSettings, search_frame
from .pixel_stats import read_image


def detect_job(job: TrailJob, settings: TrailSettings) -> TrailSearch:
    """Top-level (runs in worker processes); a frame that cannot be read gives a failed search, a
    neighbour that cannot be read is left out with a note."""
    try:
        img = read_image(job.calibrated)
    except FileNotFoundError:
        return TrailSearch.failed("image calibrée introuvable")
    except (OSError, ValueError, TypeError) as exc:
        return TrailSearch.failed(f"image calibrée illisible ({exc})")
    neighbours, notes = [], []
    for path, wcs in job.neighbours:
        name = Path(path).name
        try:
            neighbours.append((name, read_image(path), wcs))
        except (OSError, ValueError, TypeError) as exc:
            notes.append(f"voisine {name} illisible ({exc}) : laissée de côté")
    out = search_frame(img, job.wcs, neighbours, settings)
    if notes:
        return TrailSearch(out.trails, out.n_neighbours, out.noise_adu, out.error, (*notes, *out.notes))
    return out


class InternalTrailDetector:
    def __init__(self, processes: int = 1):
        self.processes = max(1, int(processes))

    def name(self) -> str:
        return f"interne v{TRAILS_VERSION}"

    def detect(self, jobs: list[TrailJob], settings: TrailSettings,
               progress: Callable[[str], None] | None = None) -> dict[str, TrailSearch]:
        if self.processes > 1 and len(jobs) > 2:
            with ProcessPoolExecutor(min(self.processes, len(jobs))) as ex:
                results = list(ex.map(detect_job, jobs, [settings] * len(jobs), chunksize=1))
        else:
            results = [detect_job(j, settings) for j in jobs]
        return {j.calibrated: r for j, r in zip(jobs, results)}
