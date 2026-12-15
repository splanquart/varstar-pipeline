"""``InstallationProbe`` adapter: looks at this computer and asks the catalogue servers (« varstar doctor »).

Nothing is kept: the only file written is an empty temporary one, to test the library folder.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Mapping

from ..domain.calibration import PipelineError
from ..domain.doctor import FolderProbe, ServerProbe, SirilProbe
from .siril import Siril, parse_version
from .star_catalog import CsvStarCatalog, GaiaTapCatalog
from .vsx_catalog import CsvVariableCatalog, VizierVsxCatalog

# The test query is a real one, on a tiny cone around RR Lyr, which is in both catalogues: a server that
# accepts the connection but answers an error page, or nothing, is not a working server.
WITNESS = {"ra": 291.3663, "dec": 42.7844, "radius_deg": 0.02}
WITNESS_MAG_LIMIT = 13.0
EMPTY = "réponse vide (l'étoile témoin RR Lyr manque)"
# ESA stops synchronous queries after 60 s, with or without an account: waiting longer is useless there
# (https://www.cosmos.esa.int/web/gaia-users/archive/collaborate#GaiaArchiveUserQuotas). Heidelberg allows
# 30 min by default: 60 s is our choice for it. VSX goes through VizieR, which has no such limit and is fast.
GAIA_TIMEOUT_S = 60.0
VSX_TIMEOUT_S = 15.0


class SystemInstallation:
    """``gaia_fetch`` and ``vsx_fetch`` replace the network in the tests (see the two catalogue adapters)."""

    def __init__(self, gaia_timeout_s: float = GAIA_TIMEOUT_S, vsx_timeout_s: float = VSX_TIMEOUT_S,
                 gaia_fetch: Callable[[str, str], tuple[Mapping[str, Any], bool]] | None = None,
                 vsx_fetch: Callable[[str, float, float, float], str] | None = None):
        nowhere = Path(os.devnull)            # no cache: ``query`` never touches it
        self._gaia = GaiaTapCatalog(nowhere, (), timeout_s=gaia_timeout_s, fetch=gaia_fetch)
        self._vsx = VizierVsxCatalog(nowhere, (), timeout_s=vsx_timeout_s, fetch=vsx_fetch)

    # ------------------------------------------------------------------ this computer

    def python_version(self) -> tuple[int, int, int]:
        return tuple(sys.version_info[:3])

    def packages(self) -> dict[str, str | None]:
        try:
            required = metadata.requires("varstar") or []
        except metadata.PackageNotFoundError:
            return {}
        out: dict[str, str | None] = {}
        for requirement in required:
            if "extra ==" in requirement:     # test tools
                continue
            name = re.match(r"[\w.-]+", requirement)[0]
            try:
                out[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                out[name] = None
        return out

    def siril(self, path: str) -> SirilProbe:
        cli = Path(path).expanduser()
        if not cli.exists():
            return SirilProbe(str(cli), found=False, alternative=self._other_siril())
        try:
            version = Siril(cli, cli.parent, cli.parent).version()      # « --version » writes nothing
        except subprocess.TimeoutExpired:
            return SirilProbe(str(cli), found=True, problem="pas de réponse à « --version »")
        except OSError as exc:
            return SirilProbe(str(cli), found=True, problem=exc.strerror or str(exc))
        release = parse_version(version)
        return SirilProbe(str(cli), found=True, version=version if release else None, release=release)

    @staticmethod
    def _other_siril() -> str | None:
        candidates = ["/Applications/Siril.app/Contents/MacOS/siril-cli",
                      str(Path("~/Applications/Siril.app/Contents/MacOS/siril-cli").expanduser()),
                      shutil.which("siril-cli")]
        return next((c for c in candidates if c and os.access(c, os.X_OK)), None)

    def folder(self, path: str) -> FolderProbe:
        target = Path(path).expanduser()
        try:
            if target.is_dir():
                with tempfile.TemporaryFile(dir=target):
                    pass
                return FolderProbe(str(target), exists=True)
            if target.exists():
                return FolderProbe(str(target), exists=True, problem="ce n'est pas un dossier")
            parent = next(p for p in target.absolute().parents if p.exists())
        except OSError as exc:
            return FolderProbe(str(target), exists=True, problem=exc.strerror or str(exc))
        if not parent.is_dir():
            problem = f"{parent} n'est pas un dossier"
        elif not os.access(parent, os.W_OK | os.X_OK):
            problem = f"impossible de le créer : pas de droit d'écriture dans {parent}"
        else:
            problem = None
        return FolderProbe(str(target), exists=False, problem=problem)

    def star_file(self, path: str) -> str | None:
        return self._file_problem(lambda: CsvStarCatalog(Path(path)).cone(0.0, 0.0, 180.0, 99.0).n)

    def variable_file(self, path: str) -> str | None:
        return self._file_problem(lambda: CsvVariableCatalog(Path(path)).cone(0.0, 0.0, 180.0).n)

    @staticmethod
    def _file_problem(count: Callable[[], int]) -> str | None:
        try:
            return None if count() else "le fichier ne contient aucune étoile"
        except PipelineError as exc:
            return str(exc)

    # ------------------------------------------------------------------ catalogue servers

    def gaia_server(self, url: str) -> ServerProbe:
        return self._server(url, lambda: self._gaia.query(url, **WITNESS, mag_limit=WITNESS_MAG_LIMIT).n)

    def vsx_server(self, url: str) -> ServerProbe:
        return self._server(url, lambda: self._vsx.query(url, **WITNESS).n)

    @staticmethod
    def _server(url: str, count: Callable[[], int]) -> ServerProbe:
        host = urllib.parse.urlparse(url).netloc or url
        t0 = time.monotonic()
        try:
            problem = None if count() else EMPTY
        except PipelineError as exc:
            problem = str(exc)
        return ServerProbe(host, problem, time.monotonic() - t0)
