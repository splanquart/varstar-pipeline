"""The work directory: every output of the pipeline is written here (never next to the raw files)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import yaml
from astropy.io import fits

from . import images


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def csv_text(columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> str:
    """CSV of ``rows`` (``columns`` in order; None → empty, booleans → true/false, other keys ignored)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(columns)
    for r in rows:
        w.writerow([_cell(r.get(c)) for c in columns])
    return buf.getvalue()


def parse_csv_text(text: str) -> list[dict[str, str]]:
    return [dict(r) for r in csv.DictReader(io.StringIO(text))]


class Workspace:
    """``ArtifactStore`` on a local work directory (paths relative to ``root``)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def path(self, rel: str) -> Path:
        return self.root / rel

    def exists(self, rel: str) -> bool:
        return self.path(rel).exists()

    def read_json(self, rel: str) -> Any | None:
        p = self.path(rel)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def write_text(self, rel: str, text: str) -> None:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def write_json(self, rel: str, data: Any) -> None:
        self.write_text(rel, json.dumps(data, indent=2, ensure_ascii=False, default=str))

    def write_yaml(self, rel: str, data: Any) -> None:
        self.write_text(rel, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))

    def write_csv(self, rel: str, columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> None:
        self.write_text(rel, csv_text(columns, rows))

    def read_csv(self, rel: str) -> list[dict[str, str]] | None:
        p = self.path(rel)
        return parse_csv_text(p.read_text(encoding="utf-8")) if p.exists() else None

    def write_image(self, rel: str, data: np.ndarray) -> None:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        fits.writeto(p, np.asarray(data, dtype=np.float32), overwrite=True)

    def write_mask(self, rel: str, mask: np.ndarray, header: dict[str, Any] | None = None) -> None:
        hdr = fits.Header()
        for key, value in (header or {}).items():
            hdr[key] = value
        images.write_mask(self.path(rel), mask, hdr if header else None)
