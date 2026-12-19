"""Ports: what the use cases need from the outside world (implemented in ``varstar.adapters``).

Plain ``typing.Protocol`` classes: any object with these methods fits (adapters, test fakes).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

import numpy as np

from ..domain.astrometry import CatalogStars, SolveJob, SolveResult, SolveSettings
from ..domain.calibration import CalibrationSensor, FileStat, MasterRecord, Rejection
from ..domain.doctor import FolderProbe, ServerProbe, SirilProbe
from ..domain.injection import InjectionJob
from ..domain.model import Frame, Inventory, SourceScan
from ..domain.periods import CurvePlot
from ..domain.photometry import ApertureSettings, FrameJob, FramePhotometry
from ..domain.plan import GroupPlan
from ..domain.quality import ImageMeasure, MeasureSettings
from ..domain.report import Cutout, NightQuality, Report, RmsMagPlot
from ..domain.settings import Settings
from ..domain.timing import Epoch, ObserverState
from ..domain.trails import TrailJob, TrailSearch, TrailSettings
from ..domain.vsx import VsxStars


class FrameSource(Protocol):
    """Raw frames of a source folder (read-only)."""

    def files(self, root: Path, cfg: Settings, exclude: list[Path] | None = None) -> list[Path]:
        """FITS files to consider (no file is opened)."""

    def scan(self, root: Path, cfg: Settings, exclude: list[Path] | None = None) -> SourceScan:
        """Headers of every FITS file, unreadable files and folder facts."""

    def file_stat(self, path: str | Path) -> FileStat:
        """Resolved path, size and modification time of a raw file (identity for the caches)."""


class PixelReader(Protocol):
    """Pixel-level measurements on raw frames (read-only)."""

    def adu_scale(self, frame: Frame) -> int:
        """Largest power of two dividing every pixel value (×4 for 14-bit data stored on 16 bits)."""


class PixelStats(Protocol):
    """Pixel measurements of the quality checks (raw files read-only; results may be cached)."""

    def frame_stats(self, frames: list[Frame], saturation: float,
                    progress: str | None = None) -> dict[str, dict[str, Any]]:
        """``str(frame.path)`` → ``domain.qa.pixels.frame_quick_stats`` of that frame."""

    def quick_flat(self, set_id: str, frames: list[Frame], bin_px: int, dark_level: float) -> np.ndarray:
        """Binned flats combined by ``domain.qa.pixels.combine_quick_flat`` (median 1)."""

    def read_image(self, path: str | Path) -> np.ndarray:
        """Image of a work file (calibrated frame, mask) in float32; ``FileNotFoundError`` if absent."""


Progress = Callable[[str], None]
"""Receives one-line progress messages for the user (French), e.g. ``Reporter.progress``."""


class Reporter(Protocol):
    """Where the use cases tell the user what they are doing (replaces ``print``)."""

    def progress(self, message: str) -> None: ...


class ArtifactStore(Protocol):
    """The work directory. Paths are relative to ``root``."""

    root: Path

    def exists(self, rel: str) -> bool: ...

    def read_json(self, rel: str) -> Any | None: ...

    def write_json(self, rel: str, data: Any) -> None: ...

    def write_text(self, rel: str, text: str) -> None: ...

    def write_yaml(self, rel: str, data: Any) -> None: ...

    def write_csv(self, rel: str, columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> None:
        """CSV table: one row per mapping, ``columns`` in that order; None → empty, booleans → true/false."""

    def read_csv(self, rel: str) -> list[dict[str, str]] | None:
        """Rows of a CSV table (values as text, empty for None), or None when the file is absent."""

    def write_table(self, rel: str, columns: Mapping[str, Sequence[Any] | np.ndarray]) -> None:
        """Columnar table (Parquet): name → values, every column of the same length; None/NaN kept as null."""

    def read_table(self, rel: str) -> dict[str, np.ndarray] | None:
        """Columns of a table written by ``write_table`` (text as object arrays), or None when absent."""

    def concat_tables(self, sources: Sequence[str], rel: str) -> int:
        """Write the tables ``sources`` one after the other into ``rel`` (same columns); returns the row count."""

    def write_image(self, rel: str, data: np.ndarray) -> None:
        """FITS image (float32), e.g. the flat ratios of the P4 check."""

    def write_mask(self, rel: str, mask: np.ndarray, header: dict[str, Any] | None = None) -> None:
        """FITS mask (uint8) with optional header keywords."""

    def write_bytes(self, rel: str, data: bytes) -> None:
        """Binary file as is, e.g. a PNG figure."""

    def read_bytes(self, rel: str) -> bytes | None:
        """Binary file written by ``write_bytes`` (e.g. a figure), or None when absent."""


class ProvenanceRecorder(Protocol):
    """Fingerprints for idempotence, step manifests and provenance.json."""

    def files_fingerprint(self, paths: Iterable[Path]) -> str: ...

    def code_fingerprint(self) -> str: ...

    def config_fingerprint(self, cfg: Settings, sections: Iterable[str]) -> str: ...

    def read_manifest(self, step: str) -> dict[str, Any] | None: ...

    def write_manifest(self, step: str, data: dict[str, Any]) -> None: ...

    def record(self, step: str, cfg: Settings, details: dict[str, Any]) -> None: ...


class InventoryReport(Protocol):
    """inventory.json content and inventory.md text."""

    def to_dict(self, inv: Inventory) -> dict[str, Any]: ...

    def markdown(self, inv: Inventory, qa_items: list[Any]) -> str: ...


class QAReport(Protocol):
    """qa.md text of a qa.json report."""

    def markdown(self, report: dict[str, Any]) -> str: ...


class MasterRepository(Protocol):
    """Library of masters shared between targets, keyed by master id."""

    root: Path

    def find(self, kind: str, master_id: str) -> MasterRecord | None: ...

    def load_adu(self, rec: MasterRecord) -> np.ndarray:
        """Master image in ADU16 (float32)."""

    def load_unstable(self, rec: MasterRecord) -> np.ndarray | None:
        """Unstable-pixel mask of a light dark (None when absent)."""


class MasterBuilder(Protocol):
    """Builds masters from raw frames and stores them in the library (Siril)."""

    def version(self) -> str: ...

    def status(self) -> dict[str, Any]:
        """State of the tool (e.g. Siril workarounds), for provenance.json."""

    def build_dark(self, frames: list[Frame], kind: str, rejection: Rejection, master_id: str, label: str,
                   sources_root: Path) -> MasterRecord:
        """Master dark / dark of flat: mean with rejection, no normalisation."""

    def build_flat(self, frames: list[Frame], darkflat: MasterRecord, rejection: Rejection, master_id: str,
                   label: str, sources_root: Path) -> MasterRecord:
        """Master flat: each flat minus the dark of flat, multiplicative normalisation, rejection."""


class ReferenceMasters(Protocol):
    """Masters made by another tool (PixInsight), for cross-validation."""

    def find(self, rec: MasterRecord, folder_labels: list[str]) -> str | None: ...

    def load_adu(self, path: str) -> np.ndarray:
        """Reference master in ADU16; ``ValueError`` when it cannot be read."""


class Calibrator(Protocol):
    """Calibrates the lights of a group: (light − dark) / flat, float32, ADU16, provenance header."""

    def calibrate(self, group: GroupPlan, outputs: dict[str, Path], sensor: CalibrationSensor) -> None:
        """Write one calibrated image per raw light (``outputs``: raw path → output path)."""

    def status(self) -> dict[str, Any]:
        """State of the tool (e.g. Siril workarounds), for provenance.json."""


class MastersReport(Protocol):
    """masters.md text."""

    def markdown(self, plan: dict[str, Any], qa_items: list[Any] | None,
                 masks: dict[str, dict[str, Any]]) -> str:
        """``masks``: mask path → its counts/info (bad pixel map, amp glow)."""


class StarCatalog(Protocol):
    """Reference stars for the astrometry (Gaia DR3 online with a disk cache, or a local file)."""

    def describe(self) -> str:
        """Short French description for the reports, e.g. « Gaia DR3 (ARI Heidelberg) »."""

    def cone(self, ra: float, dec: float, radius_deg: float, mag_limit: float) -> CatalogStars:
        """Stars within ``radius_deg`` of (ra, dec), brighter than ``mag_limit``, brightest first.

        Raises ``PipelineError`` (French message) when no source can answer.
        """


class VariableCatalog(Protocol):
    """Known variable stars (AAVSO VSX through VizieR with a disk cache, or a local file)."""

    def describe(self) -> str:
        """Short French description for the reports, e.g. « VSX (VizieR B/vsx/vsx) »."""

    def cone(self, ra: float, dec: float, radius_deg: float) -> VsxStars:
        """Every entry within ``radius_deg`` of (ra, dec).

        Raises ``PipelineError`` (French message) when no source can answer.
        """


class LightCurvePlotter(Protocol):
    """Figures of the light curves (folded at the period of the Lomb–Scargle periodogram)."""

    def png(self, plot: CurvePlot) -> bytes: ...


class ReportPlotter(Protocol):
    """Figures of the final report (PNG)."""

    def quality_png(self, night: NightQuality) -> bytes:
        """FWHM, sky background and zero point of the images of one night against time."""

    def rms_mag_png(self, plot: RmsMagPlot) -> bytes:
        """Scatter and range of every star of one filter against its magnitude, with the envelope."""

    def cutout_png(self, cutout: Cutout) -> bytes:
        """Vignette of a star with its aperture and sky annulus."""


class ReportRenderer(Protocol):
    """Layout of the final report: one self-contained document (report.html)."""

    def html(self, report: Report, images: Mapping[str, bytes]) -> str:
        """The document; ``images`` maps the path of each figure of ``report`` to its PNG bytes (embedded)."""


class PlateSolver(Protocol):
    """Finds the WCS of calibrated images (never modifies them)."""

    def name(self) -> str: ...

    def solve(self, series: list[list[SolveJob]], catalog: CatalogStars, settings: SolveSettings,
              progress: Progress | None = None) -> dict[str, SolveResult]:
        """Each inner list is one time-ordered series (a light group); result per ``SolveJob.path``."""


class AstrometryReport(Protocol):
    """astrometry/astrometry.md text."""

    def markdown(self, summary: dict[str, Any], qa_items: list[Any]) -> str: ...


class ImageMeasurer(Protocol):
    """Quality measures of calibrated images: stars, FWHM, ellipticity, background (never modifies them)."""

    def name(self) -> str: ...

    def measure(self, paths: list[str], settings: MeasureSettings,
                progress: Progress | None = None) -> dict[str, ImageMeasure]:
        """One ``ImageMeasure`` per path; an unreadable image gives ``ImageMeasure.failed`` (never raises)."""


class TrailDetector(Protocol):
    """Satellite and aircraft trails on calibrated frames, against their neighbours (never modifies them)."""

    def name(self) -> str: ...

    def detect(self, jobs: list[TrailJob], settings: TrailSettings,
               progress: Progress | None = None) -> dict[str, TrailSearch]:
        """One ``TrailSearch`` per ``TrailJob.calibrated``; an unreadable frame gives ``TrailSearch.failed``,
        an unreadable neighbour is left out with a note (never raises)."""


class Photometer(Protocol):
    """Forced aperture photometry of calibrated frames (never modifies them, nor the raw lights)."""

    def name(self) -> str: ...

    def measure(self, jobs: list[FrameJob], settings: ApertureSettings,
                progress: Progress | None = None) -> dict[str, FramePhotometry]:
        """One ``FramePhotometry`` per ``FrameJob.calibrated``; an unreadable frame gives
        ``FramePhotometry.failed`` (never raises)."""


class FrameInjector(Protocol):
    """Copies of calibrated frames with artificial stars (injection test, issue #26); the source frames are
    never modified."""

    def name(self) -> str: ...

    def inject(self, jobs: list[InjectionJob], progress: Progress | None = None) -> dict[str, str | None]:
        """``InjectionJob.target`` → None when the copy is written, else the reason (never raises)."""


class BarycentricClock(Protocol):
    """Time scales and solar-system ephemeris: UTC → TDB and barycentric position of the observer."""

    def name(self) -> str:
        """Short description for the provenance, e.g. « astropy 8.0.3, éphéméride builtin »."""

    def observe(self, epochs: Sequence[Epoch]) -> list[ObserverState]:
        """One ``ObserverState`` per epoch, in order (works offline; a geocentric ``Site`` is the Earth's centre)."""


class InstallationProbe(Protocol):
    """Facts about this computer and the catalogue servers, for « varstar doctor ». Never raises."""

    def python_version(self) -> tuple[int, int, int]: ...

    def packages(self) -> dict[str, str | None]:
        """Libraries required by varstar → installed version (None when absent); empty when varstar itself is
        not an installed package."""

    def siril(self, path: str) -> SirilProbe:
        """siril-cli at ``path`` (``~`` allowed): present, runs, version."""

    def folder(self, path: str) -> FolderProbe:
        """Whether files can be written in ``path``, or the folder created (it is not)."""

    def star_file(self, path: str) -> str | None:
        """Why this CSV star catalogue cannot be used (French), or None."""

    def variable_file(self, path: str) -> str | None:
        """Why this CSV list of known variables cannot be used (French), or None."""

    def gaia_server(self, url: str) -> ServerProbe:
        """A small real query to a Gaia TAP service."""

    def vsx_server(self, url: str) -> ServerProbe:
        """A small real query to a VizieR server."""
