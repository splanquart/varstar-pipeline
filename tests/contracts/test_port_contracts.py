"""Contracts of the ports: the same tests run on the in-memory fake and on the real adapter.

If a fake drifts from the real behaviour, these tests fail, so the use-case tests (which use the
fakes) stay meaningful.
"""

import datetime as dt
from pathlib import Path

import numpy as np
import pytest

from astropy.io import fits

from builders import make_frame, make_frame_stats, make_settings
from fakes import (FakeCalibrator, FakeMasterBuilder, FakePixelReader, FakePixelStats, FakeProvenance,
                   InMemoryArtifactStore, InMemoryFrameSource, InMemoryMasterRepository)
from fitsgen import noise, series, write_frame
from varstar.adapters.discovery import FilesystemFrameSource
from varstar.adapters.fits_io import FitsPixelReader, read_frame
from varstar.adapters.images import NORM_SCALE
from varstar.adapters.library import DiskMasterRepository
from varstar.adapters.pixel_stats import PixelStatsCache
from varstar.adapters.siril import Siril
from varstar.adapters.siril_calibrator import SirilCalibrator
from varstar.adapters.siril_masters import SirilMasterBuilder
from varstar.adapters.provenance import ProvenanceStore
from varstar.adapters.workspace import Workspace
from varstar.domain.calibration import CalibrationSensor, MasterRecord, choose_rejection
from varstar.domain.headers import folder_label_from_path
from varstar.domain.plan import DarkRef, GroupPlan
from varstar.domain.model import DARK, LIGHT

FILES = [  # (relative path, type, filter)
    ("light/H/SESSION_s1/2021-09-06_23-00-00_NGC 1499_H.fits", LIGHT, "H"),
    ("light/H/SESSION_s1/2021-09-06_23-10-00_NGC 1499_H.fits", LIGHT, "H"),
    ("dark/300s/2021-09-07_02-00-00_Dark.fits", DARK, "Dark"),   # N.I.N.A. writes FILTER = Dark
    ("removed/2021-09-06_23-20-00_NGC 1499_H.fits", LIGHT, "H"),       # read by default (Q4, issue #27)
    ("output/2021-09-06_23-30-00_NGC 1499_H.fits", LIGHT, "H"),        # ignored folder
    ("work/calibrated/x.fits", LIGHT, "H"),                            # excluded (work directory)
]


# --------------------------------------------------------------------------- FrameSource


@pytest.fixture(params=["fake", "real"])
def frame_source(request, tmp_path):
    root = tmp_path / "raw"
    if request.param == "real":
        for i, (rel, kind, filt) in enumerate(FILES):
            write_frame(root / rel, kind, 300, f"2021-09-06T23:{i:02d}:00", filt=filt)
        return FilesystemFrameSource(), root
    frames = []
    for rel, kind, filt in FILES:
        f = make_frame(kind, filter=filt, rel_path=rel, folder_label=folder_label_from_path(rel))
        f.path = root / rel
        frames.append(f)
    return InMemoryFrameSource(frames), root


def test_frame_source_files_skip_ignored_and_excluded(frame_source):
    source, root = frame_source
    files = source.files(root, make_settings(), exclude=[root / "work"])
    assert sorted(str(p.relative_to(root)) for p in files) == sorted(r for r, _, _ in FILES[:4])
    files = source.files(root, make_settings(inventory={"include_removed": False}), exclude=[root / "work"])
    assert sorted(str(p.relative_to(root)) for p in files) == sorted(r for r, _, _ in FILES[:3])


def test_frame_source_scan_matches_files(frame_source):
    source, root = frame_source
    cfg = make_settings()
    scan = source.scan(root, cfg, exclude=[root / "work"])
    assert scan.root == root
    assert [f.rel_path for f in scan.frames] == sorted(r for r, _, _ in FILES[:4])
    assert {f.rel_path: (f.imagetyp, f.filter, f.folder_label) for f in scan.frames} == {
        r: (k, flt, folder_label_from_path(r)) for r, k, flt in FILES[:4]}
    assert scan.unreadable == []


def test_frame_source_scans_are_independent(frame_source):
    source, root = frame_source
    cfg = make_settings()
    first = source.scan(root, cfg)
    first.frames[0].filter = "changed"
    assert source.scan(root, cfg).frames[0].filter != "changed"


# --------------------------------------------------------------------------- ArtifactStore


@pytest.fixture(params=["fake", "real"])
def store(request, tmp_path):
    return InMemoryArtifactStore(tmp_path / "work") if request.param == "fake" else Workspace(tmp_path / "work")


def test_artifact_store_round_trips(store):
    assert not store.exists("inventory.json") and store.read_json("inventory.json") is None
    data = {"message": "Généré — niveau B", "n": 3, "items": [1.5, None, True]}
    store.write_json("qa/qa.json", data)
    assert store.exists("qa/qa.json") and store.read_json("qa/qa.json") == data
    store.write_text("inventory.md", "v1")
    store.write_text("inventory.md", "v2")
    assert store.exists("inventory.md")
    store.write_yaml("config.used.yaml", {"masks": {"hot_pixel_sigma": 5.0}})
    assert store.exists("config.used.yaml")
    assert isinstance(store.root, Path)


def test_artifact_store_csv_round_trip(store):
    assert store.read_csv("catalog/stars.csv") is None
    rows = [{"source_id": "1", "g": 9.5, "bp_rp": None, "contaminated": True, "extra": "ignorée"},
            {"source_id": "2", "g": 12.25, "bp_rp": 0.8, "contaminated": False}]
    store.write_csv("catalog/stars.csv", ["source_id", "g", "bp_rp", "contaminated"], rows)
    assert store.exists("catalog/stars.csv")
    assert store.read_csv("catalog/stars.csv") == [
        {"source_id": "1", "g": "9.5", "bp_rp": "", "contaminated": "true"},
        {"source_id": "2", "g": "12.25", "bp_rp": "0.8", "contaminated": "false"}]
    store.write_csv("catalog/empty.csv", ["a", "b"], [])
    assert store.read_csv("catalog/empty.csv") == []


def test_artifact_store_writes_images_and_tolerates_dates(store):
    store.write_image("qa/flats/ratio.fits", np.ones((4, 6), dtype=np.float64))
    store.write_json("qa/x.json", {"night": dt.date(2021, 9, 6)})
    assert store.read_json("qa/x.json") == {"night": "2021-09-06"}


def test_artifact_store_writes_bytes(store):
    assert not store.exists("results/folded/1.png") and store.read_bytes("results/folded/1.png") is None
    store.write_bytes("results/folded/1.png", b"\x89PNG")
    store.write_bytes("results/folded/1.png", b"\x89PNG again")
    assert store.exists("results/folded/1.png") and store.read_bytes("results/folded/1.png") == b"\x89PNG again"


# --------------------------------------------------------------------------- ProvenanceRecorder


@pytest.fixture(params=["fake", "real"])
def provenance(request, tmp_path):
    return FakeProvenance() if request.param == "fake" else ProvenanceStore(tmp_path / "work")


def test_provenance_manifests_round_trip(provenance):
    assert provenance.read_manifest("inventory") is None
    provenance.write_manifest("inventory", {"fingerprint": {"files": "x"}, "n_files": 2})
    assert provenance.read_manifest("inventory") == {"fingerprint": {"files": "x"}, "n_files": 2}
    provenance.record("inventory", make_settings(), {"n_files": 2})


def test_provenance_fingerprints(provenance, tmp_path):
    a, b = tmp_path / "a.fits", tmp_path / "b.fits"
    a.write_bytes(b"a")
    b.write_bytes(b"bb")
    assert provenance.files_fingerprint([a]) == provenance.files_fingerprint([a])
    assert provenance.files_fingerprint([a]) != provenance.files_fingerprint([a, b])
    assert provenance.code_fingerprint() == provenance.code_fingerprint()
    cfg = make_settings()
    other_section = make_settings(runtime={"processes": 1})
    other_matching = make_settings(matching={"temp_tolerance_c": 3.0})
    sections = ["inventory", "matching"]
    assert provenance.config_fingerprint(cfg, sections) == provenance.config_fingerprint(other_section, sections)
    assert provenance.config_fingerprint(cfg, sections) != provenance.config_fingerprint(other_matching, sections)


# --------------------------------------------------------------------------- PixelReader


@pytest.fixture(params=["fake", "real"])
def pixel_reader(request, tmp_path):
    path = write_frame(tmp_path / "a.fits", "LIGHT", 300, "2021-09-06T23:00:00", filt="H", scale=4)
    frame = make_frame(LIGHT, rel_path="a.fits")
    frame.path = path
    return (FakePixelReader(4) if request.param == "fake" else FitsPixelReader()), frame


def test_pixel_reader_adu_scale(pixel_reader):
    reader, frame = pixel_reader
    assert reader.adu_scale(frame) == 4


# --------------------------------------------------------------------------- PixelStats

LEVEL, SIGMA = 1000.0, 12.0


@pytest.fixture(params=["fake", "real"])
def pixel_stats(request, tmp_path):
    """Three dark frames around LEVEL ADU (×4 data), and an image of the work directory."""
    frames = []
    for i in range(3):
        f = make_frame(DARK, rel_path=f"dark/{i}.fits")
        f.path = tmp_path / "raw" / f.rel_path
        frames.append(f)
    image = tmp_path / "work" / "calibrated" / "a.fit"
    if request.param == "real":
        for i, f in enumerate(frames):
            write_frame(f.path, "DARK", 300, "2021-09-07T02:00:00", data=noise(LEVEL, SIGMA, i, shape=(64, 96)))
        Workspace(tmp_path / "work").write_image("calibrated/a.fit", np.full((8, 8), 3.5))
        return PixelStatsCache(tmp_path / "work", step=1), frames, image
    stats = {f.rel_path: make_frame_stats(LEVEL, SIGMA) for f in frames}
    return FakePixelStats(stats, images={image: np.full((8, 8), 3.5)}), frames, image


def test_pixel_stats_frame_stats(pixel_stats):
    pixels, frames, _ = pixel_stats
    stats = pixels.frame_stats(frames, 65532.0)
    assert list(stats) == [str(f.path) for f in frames]
    for st in stats.values():
        assert set(st) >= set(make_frame_stats())
        assert st["median"] == pytest.approx(LEVEL, abs=2) and st["robust_sigma"] == pytest.approx(SIGMA, rel=0.15)
        assert st["adu_scale"] == 4 and st["frac_saturated"] == 0


def test_pixel_stats_quick_flat_is_normalised(pixel_stats):
    pixels, frames, _ = pixel_stats
    flat = pixels.quick_flat("FLAT-x", frames, 8, 0.0)
    assert flat.dtype == np.float32 and flat.ndim == 2 and np.median(flat) == pytest.approx(1)


def test_pixel_stats_read_image(pixel_stats, tmp_path):
    pixels, _, image = pixel_stats
    img = pixels.read_image(image)
    assert img.dtype == np.float32 and img.shape == (8, 8) and np.all(img == 3.5)
    with pytest.raises(FileNotFoundError):
        pixels.read_image(tmp_path / "work" / "absent.fits")


# --------------------------------------------------------------------------- FrameSource.file_stat


def test_frame_source_file_stat(frame_source):
    source, root = frame_source
    path = root / FILES[0][0]
    st = source.file_stat(path)
    assert st == source.file_stat(path) and st.resolved.endswith(FILES[0][0]) and st.size > 0


def test_artifact_store_writes_masks(store):
    store.write_mask("masks/bpm_x.fits", np.array([[0, 1], [4, 0]]), {"VSDARK": "d1", "VSBIT1": "hot"})
    store.write_mask("masks/ampglow_x.fits", np.zeros((2, 2)))
    assert store.exists("masks/bpm_x.fits") and store.exists("masks/ampglow_x.fits")


# --------------------------------------------------------------------------- MasterRepository

MASTER_META = {"id": "abc", "kind": "dark", "label": "DARK_g120", "rejection": {"name": "sigma clipping"},
               "siril_version": "1.4.5", "created": "2026-11-26T09:00:00", "n_frames": 3, "exptime": 300.0,
               "median_adu": 500.0}


@pytest.fixture(params=["fake", "real"])
def master_repo(request, tmp_path):
    image = np.full((4, 6), 500.0, np.float32)
    if request.param == "fake":
        repo = InMemoryMasterRepository(tmp_path / "lib")
        repo.add(MasterRecord("abc", "dark", tmp_path / "lib" / "darks" / "DARK_g120_abc", dict(MASTER_META)), image)
        return repo
    repo = DiskMasterRepository(tmp_path / "lib")
    d = repo.new_dir("dark", "DARK_g120", "abc")
    repo.publish(d, image / NORM_SCALE, fits.Header(), dict(MASTER_META), [make_frame(DARK, rel_path="d.fits")])
    return repo


def test_master_repository(master_repo):
    assert master_repo.find("dark", "unknown") is None and master_repo.find("flat", "abc") is None
    rec = master_repo.find("dark", "abc")
    assert (rec.id, rec.kind, rec.meta["median_adu"]) == ("abc", "dark", 500.0)
    adu = master_repo.load_adu(rec)
    assert adu.dtype == np.float32 and np.allclose(adu, 500.0, atol=1e-3)
    assert master_repo.load_unstable(rec) is None
    assert isinstance(master_repo.root, Path)


# --------------------------------------------------------------------------- MasterBuilder, Calibrator (Siril)


def _raw_darks(tmp_path, n=3, level=500.0, exptime=300.0, kind="DARK"):
    paths = series(tmp_path / "raw", f"dark/{exptime:g}s", kind, exptime, "2021-09-07T02:00:00", n, step_s=310,
                   prefix="", shape=(64, 96), make=lambda i: noise(level, 12, 70 + i, shape=(64, 96)))
    return [read_frame(p, tmp_path / "raw") for p in paths]


@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.siril)])
def master_builder(request, tmp_path):
    if request.param == "fake":
        repo = InMemoryMasterRepository(tmp_path / "lib")
        return FakeMasterBuilder(repo), repo
    repo = DiskMasterRepository(tmp_path / "lib")
    siril = Siril.from_config(make_settings(), tmp_path / "work")
    return SirilMasterBuilder(siril, repo, tmp_path / "work" / "siril", make_settings()), repo


def test_master_builder_dark_then_flat(master_builder, tmp_path):
    builder, repo = master_builder
    cfg = make_settings()
    darks = _raw_darks(tmp_path)
    rej = choose_rejection(len(darks), cfg.masters)
    dark = builder.build_dark(darks, "dark", rej, "d1", "DARK_g120_ox_b2_300s_T-12", tmp_path / "raw")
    assert (dark.id, dark.kind) == ("d1", "dark") and repo.find("dark", "d1") is not None
    for key in ("label", "n_frames", "exptime", "median_adu", "sources", "frame_stats", "sigma_single_frame_adu"):
        assert key in dark.meta, key
    assert dark.meta["n_frames"] == 3 and dark.meta["rejection"]["name"] == rej.name
    assert np.median(repo.load_adu(dark)) == pytest.approx(dark.meta["median_adu"], abs=2)
    assert abs(dark.meta["median_adu"] - 500) < 5
    assert isinstance(builder.version(), str) and isinstance(builder.status(), dict)

    darkflats = _raw_darks(tmp_path, exptime=1.13, kind="DARKFLAT")
    df = builder.build_dark(darkflats, "darkflat", rej, "df1", "DARKFLAT_g120", tmp_path / "raw")
    flats_paths = series(tmp_path / "raw", "flat", "FLAT", 1.13, "2021-09-07T13:00:00", 3, step_s=2, filt="H",
                         shape=(64, 96), make=lambda i: noise(30000, 100, 80 + i, shape=(64, 96)))
    flats = [read_frame(p, tmp_path / "raw") for p in flats_paths]
    flat = builder.build_flat(flats, df, rej, "f1", "FLAT_H", tmp_path / "raw")
    assert flat.kind == "flat" and repo.find("flat", "f1") is not None and flat.meta["darkflat_id"] == "df1"
    for key in ("level_min_frac", "level_max_frac", "level_warnings", "filter"):
        assert key in flat.meta, key


@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.siril)])
def calibrator(request, tmp_path):
    if request.param == "fake":
        store = InMemoryArtifactStore(tmp_path / "work")
        return FakeCalibrator(store), (lambda p: store.exists(str(Path(p).relative_to(store.root))))
    siril = Siril.from_config(make_settings(), tmp_path / "work")
    return SirilCalibrator(siril, tmp_path / "work"), (lambda p: Path(p).exists())


def test_calibrator_writes_one_output_per_light(calibrator, tmp_path):
    calib, exists = calibrator
    lights = series(tmp_path / "raw", "light/H/SESSION_s1", "LIGHT", 300, "2021-09-06T23:00:00", 2, step_s=600,
                    filt="H", shape=(64, 96), make=lambda i: noise(800, 12, 90 + i, shape=(64, 96)))
    dark = tmp_path / "lib" / "dark.fits"
    dark.parent.mkdir(parents=True)
    hdu = fits.PrimaryHDU(np.full((64, 96), 500 / NORM_SCALE, np.float32))
    hdu.header["VSNORM"] = NORM_SCALE
    hdu.writeto(dark)
    group = GroupPlan("2021-09-06_H_300s", "2021-09-06", "s1", "H", 300.0, "B", [], [str(p) for p in lights],
                      DarkRef("d1", str(dark), "direct", 3, 300.0))
    outputs = {str(p): tmp_path / "work" / "calibrated" / f"{i}.fits" for i, p in enumerate(lights)}
    calib.calibrate(group, outputs, CalibrationSensor(4, 0.25))
    assert all(exists(p) for p in outputs.values())


# --------------------------------------------------------------------------- StarCatalog


CATALOG_ROWS = [("1", 60.44, 36.11, 9.5), ("2", 60.50, 36.10, 8.0), ("3", 60.44, 36.60, 10.0),
                ("4", 60.45, 36.12, 14.5), ("5", 61.40, 36.11, 7.0)]


@pytest.fixture(params=["fake", "csv", "gaia-cache"])
def star_catalog(request, tmp_path):
    from fakes import FakeStarCatalog
    from varstar.adapters.star_catalog import CsvStarCatalog, GaiaTapCatalog
    from varstar.domain.astrometry import CatalogStars
    text = "source_id,ra,dec,phot_g_mean_mag\n" + "".join(f"{i},{r},{d},{m}\n" for i, r, d, m in CATALOG_ROWS)
    if request.param == "fake":
        return FakeStarCatalog(CatalogStars(np.array([r[1] for r in CATALOG_ROWS]), np.array([r[2] for r in CATALOG_ROWS]),
                                            np.array([r[3] for r in CATALOG_ROWS])))
    if request.param == "csv":
        p = tmp_path / "cat.csv"
        p.write_text(text)
        return CsvStarCatalog(p)
    table = {"source_id": np.array([int(r[0]) for r in CATALOG_ROWS]), "ra": np.array([r[1] for r in CATALOG_ROWS]),
             "dec": np.array([r[2] for r in CATALOG_ROWS]), "phot_g_mean_mag": np.array([r[3] for r in CATALOG_ROWS])}
    return GaiaTapCatalog(tmp_path / "catalogs", ["https://tap.example/tap"], fetch=lambda url, q: (table, False))


def test_star_catalog_contract(star_catalog):
    st = star_catalog.cone(60.44, 36.11, 0.3, 13.0)
    # In the cone, brighter than the limit, brightest first.
    assert list(st.mag) == [8.0, 9.5]
    assert np.all(np.diff(st.mag) >= 0) and st.source
    assert star_catalog.describe()
    assert star_catalog.cone(60.44, 36.11, 0.3, 9.0).n == 1


@pytest.fixture(params=["fake", "csv", "gaia-cache"])
def moving_catalog(request, tmp_path):
    """The same stars with proper motions and colours (BP−RP missing for star 1, motion for star 2)."""
    from fakes import FakeStarCatalog
    from varstar.adapters.star_catalog import CsvStarCatalog, GaiaTapCatalog
    from varstar.domain.astrometry import CatalogStars
    pm = {"1": (5.0, -2.0, None), "2": (None, None, 1.2), "3": (0.0, 0.0, 0.5), "4": (1.0, 1.0, 0.7),
          "5": (0.0, 0.0, 0.1)}
    if request.param == "fake":
        def arr(k):
            return np.array([np.nan if pm[r[0]][k] is None else pm[r[0]][k] for r in CATALOG_ROWS])
        return FakeStarCatalog(CatalogStars(np.array([r[1] for r in CATALOG_ROWS]), np.array([r[2] for r in CATALOG_ROWS]),
                                            np.array([r[3] for r in CATALOG_ROWS]), ids=tuple(r[0] for r in CATALOG_ROWS),
                                            pmra=arr(0), pmdec=arr(1), bp_rp=arr(2)))
    if request.param == "csv":
        def cell(v):
            return "" if v is None else str(v)
        p = tmp_path / "cat.csv"
        p.write_text("source_id,ra,dec,phot_g_mean_mag,pmra,pmdec,bp_rp\n" + "".join(
            f"{i},{r},{d},{m},{','.join(cell(v) for v in pm[i])}\n" for i, r, d, m in CATALOG_ROWS))
        return CsvStarCatalog(p)
    def col(k):
        return np.ma.masked_array([0.0 if pm[r[0]][k] is None else pm[r[0]][k] for r in CATALOG_ROWS],
                                  mask=[pm[r[0]][k] is None for r in CATALOG_ROWS])
    table = {"source_id": np.array([int(r[0]) for r in CATALOG_ROWS]), "ra": np.array([r[1] for r in CATALOG_ROWS]),
             "dec": np.array([r[2] for r in CATALOG_ROWS]), "phot_g_mean_mag": np.array([r[3] for r in CATALOG_ROWS]),
             "pmra": col(0), "pmdec": col(1), "bp_rp": col(2)}
    return GaiaTapCatalog(tmp_path / "catalogs", ["https://tap.example/tap"], fetch=lambda url, q: (table, False))


def test_star_catalog_keeps_proper_motions_and_colours(moving_catalog):
    st = moving_catalog.cone(60.44, 36.11, 0.3, 13.0)
    assert list(st.ids) == ["2", "1"]                     # brightest first: the columns follow
    assert np.isnan(st.pmra[0]) and np.isnan(st.pmdec[0]) and st.bp_rp[0] == 1.2
    assert (st.pmra[1], st.pmdec[1]) == (5.0, -2.0) and np.isnan(st.bp_rp[1])


# --------------------------------------------------------------------------- VariableCatalog


VSX_ROWS = [("Gaia DR3 1", 60.44, 36.11, "EW", 12.0, "V", 12.4, "V", "false", 0.35),
            ("NSV 2", 60.50, 36.10, "SR", 10.0, "V", 0.8, "V", "true", ""),
            ("NSV 3", 61.40, 36.11, "L", 9.0, "V", 9.5, "V", "false", "")]


@pytest.fixture(params=["fake", "csv", "vizier-cache"])
def variable_catalog(request, tmp_path):
    from fakes import FakeVariableCatalog
    from varstar.adapters.vsx_catalog import CsvVariableCatalog, VizierVsxCatalog
    from varstar.domain.vsx import VsxStars
    keys = ("vsx_name", "ra", "dec", "vsx_type", "vsx_max", "vsx_band", "vsx_min", "vsx_min_band",
            "vsx_min_is_amplitude", "vsx_period")
    rows = [dict(zip(keys, r), vsx_oid=str(i)) for i, r in enumerate(VSX_ROWS)]
    if request.param == "fake":
        return FakeVariableCatalog(VsxStars.from_rows(rows))
    if request.param == "csv":
        p = tmp_path / "vsx.csv"
        p.write_text(",".join(["vsx_oid", *keys]) + "\n" + "".join(
            ",".join(str(r[k]) for k in ["vsx_oid", *keys]) + "\n" for r in rows))
        return CsvVariableCatalog(p)
    flag = {"true": "Y", "false": " "}
    answer = ("#Table\tB_vsx_vsx:\n\nOID\tName\tRAJ2000\tDEJ2000\tType\tmax\tn_max\tf_min\tmin\tn_min\tPeriod\n"
              "units\n---\n" + "".join(f"{i}\t{n}\t{ra}\t{de}\t{t}\t{mx}\t{b}\t{flag[f]}\t{mn}\t{mb}\t{p}\n"
                                       for i, (n, ra, de, t, mx, b, mn, mb, f, p) in enumerate(VSX_ROWS)))
    return VizierVsxCatalog(tmp_path / "catalogs", ["https://vizier.example"], fetch=lambda *a: answer)


def test_variable_catalog_contract(variable_catalog):
    v = variable_catalog.cone(60.44, 36.11, 0.3)
    assert sorted(v.name) == ["Gaia DR3 1", "NSV 2"] and v.source and variable_catalog.describe()
    amp = dict(zip(v.name, v.amplitude()))
    assert amp["Gaia DR3 1"] == pytest.approx(0.4) and amp["NSV 2"] == pytest.approx(0.8)
    period = dict(zip(v.name, v.period))
    assert period["Gaia DR3 1"] == 0.35 and np.isnan(period["NSV 2"])
    assert variable_catalog.cone(62.0, 36.11, 0.1).n == 0


# --------------------------------------------------------------------------- ReportPlotter, ReportRenderer


@pytest.fixture(params=["fake", "real"])
def report_plotter(request):
    from fakes import FakeReportPlotter
    from varstar.adapters.report_plots import MatplotlibReportPlotter
    return FakeReportPlotter() if request.param == "fake" else MatplotlibReportPlotter(dpi=30)


def test_report_plotter_contract(report_plotter):
    from builders import report_inputs
    from varstar.domain.report import cutout_frames, make_cutout, night_quality, rms_mag_plots
    inp = report_inputs()
    cut = make_cutout("1", cutout_frames(inp)["H"], np.ones((70, 70)), 30, 30, np.empty(0), np.empty(0), {})
    for png in (report_plotter.quality_png(night_quality(inp)[0]),
                report_plotter.rms_mag_png(rms_mag_plots(inp.variability, 5.0)[0]), report_plotter.cutout_png(cut)):
        assert isinstance(png, bytes) and png.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.fixture(params=["fake", "real"])
def report_renderer(request):
    from fakes import RecordingReportRenderer
    from varstar.adapters.reporting.html_report import HtmlReportAdapter
    return RecordingReportRenderer() if request.param == "fake" else HtmlReportAdapter()


def test_report_renderer_contract(report_renderer):
    """The document names every section and uses every figure it is given."""
    from builders import report_inputs
    from varstar.domain.report import build_report
    figures = {"results/folded/1000.png": b"\x89PNG folded"}
    report = build_report(report_inputs(figures=frozenset(figures)))
    doc = report_renderer.html(report, figures)
    assert isinstance(doc, str) and all(s.title in doc for s in report.sections)
    assert report.figures() == list(figures)


# --------------------------------------------------------------------------- LightCurvePlotter


@pytest.fixture(params=["fake", "real"])
def plotter(request):
    from fakes import FakeCurvePlotter
    from varstar.adapters.curve_plot import MatplotlibCurvePlotter
    return FakeCurvePlotter() if request.param == "fake" else MatplotlibCurvePlotter(dpi=40)


def test_light_curve_plotter_contract(plotter):
    from varstar.domain.periods import CurvePlot
    t = np.linspace(0, 0.1, 20)
    plot = CurvePlot("Gaia DR3 1", "", t, np.array(["H", "S"] * 10), np.sin(t * 60), np.full(20, 0.01), 0.05, 0.0)
    assert plotter.png(plot).startswith(b"\x89PNG\r\n\x1a\n")


# --------------------------------------------------------------------------- PlateSolver


@pytest.fixture(params=["fake", "real"])
def plate_solver(request, tmp_path):
    from builders import make_solution, synthetic_sky
    from fakes import FakePlateSolver
    from varstar.adapters.plate_solver import InternalPlateSolver
    from varstar.domain.astrometry import SolveHint, SolveJob
    shape = (300, 450)
    truth = make_solution(60.44, 36.11, scale_arcsec=3.4877, width=shape[1], height=shape[0])
    img, cat = synthetic_sky(truth, shape, n=700)
    p = tmp_path / "img.fits"
    fits.writeto(p, img)
    hint = SolveHint(60.44, 36.11, 3.4877, shape[1], shape[0])
    jobs = [SolveJob(str(p), hint, "2021-09-06T23:00:00"), SolveJob(str(tmp_path / "nohint.fits"), None, None,
                                                                    "RA/DEC absents")]
    solver = FakePlateSolver() if request.param == "fake" else InternalPlateSolver(1)
    return solver, jobs, cat, truth


def test_plate_solver_contract(plate_solver):
    from varstar.domain.astrometry import SolveSettings
    solver, jobs, cat, truth = plate_solver
    out = solver.solve([jobs], cat, SolveSettings(sip_order=0, min_matches=15))
    assert set(out) == {j.path for j in jobs}
    ok = out[jobs[0].path]
    assert ok.ok and ok.rms_arcsec is not None and ok.n_matched > 0
    x, y = ok.solution.world_to_pixel(*truth.crval)
    assert abs(x - 224.5) < 0.5 and abs(y - 149.5) < 0.5
    assert abs(ok.solution.scale_arcsec - 3.4877) < 0.01
    no = out[jobs[1].path]
    assert not no.ok and no.reason == "RA/DEC absents" and no.solution is None
    assert solver.name()


# --------------------------------------------------------------------------- ImageMeasurer


@pytest.fixture(params=["fake", "real"])
def image_measurer(request, tmp_path):
    import math

    from fakes import FakeImageMeasurer
    from varstar.adapters.image_quality import InternalImageMeasurer
    from varstar.domain.quality import ImageMeasure
    shape, sigma = (120, 180), 1.5
    rng = np.random.default_rng(5)
    img = rng.normal(1000.0, 5.0, shape)
    yy, xx = np.indices(shape, dtype=float)
    for y in range(20, 101, 30):
        for x in range(20, 161, 35):
            img += 25000 / (2 * math.pi * sigma ** 2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))
    p = tmp_path / "cal.fits"
    fits.writeto(p, img.astype(np.float32))
    missing = str(tmp_path / "absent.fits")
    fwhm = 2.3548 * sigma
    if request.param == "fake":
        truth = ImageMeasure(n_stars=15, n_shape=15, fwhm_px=fwhm, ellipticity=0.01, background_adu=1000.0,
                             noise_adu=5.0)
        measurer = FakeImageMeasurer(truth, {"absent": ImageMeasure.failed("image calibrée introuvable")})
    else:
        measurer = InternalImageMeasurer(1)
    return measurer, [str(p), missing], fwhm


def test_image_measurer_contract(image_measurer):
    from varstar.domain.quality import MeasureSettings
    measurer, (path, missing), fwhm = image_measurer
    out = measurer.measure([path, missing], MeasureSettings())
    assert list(out) == [path, missing]
    m = out[path]
    assert m.ok and m.n_stars == 15 and abs(m.fwhm_px - fwhm) < 0.05 and m.ellipticity < 0.05
    assert abs(m.background_adu - 1000.0) < 2
    no = out[missing]
    assert not no.ok and no.error == "image calibrée introuvable" and no.fwhm_px is None
    assert measurer.name()


# --------------------------------------------------------------------------- TrailDetector


@pytest.fixture(params=["fake", "real"])
def trail_detector(request, tmp_path):
    """Three frames of the same field (dithered by whole pixels), the first crossed by a trail."""
    import dataclasses
    import math

    from builders import make_solution
    from fakes import FakeTrailDetector
    from varstar.adapters.trail_detector import InternalTrailDetector
    from varstar.domain.trails import Trail, distance_to_segment
    shape, ends = (160, 240), (10.0, 20.0, 230.0, 140.0)
    rng = np.random.default_rng(9)
    canvas = np.full((shape[0] + 20, shape[1] + 20), 1000.0)
    yy, xx = np.indices(canvas.shape, dtype=float)
    for x, y in zip(rng.uniform(0, canvas.shape[1], 80), rng.uniform(0, canvas.shape[0], 80)):
        canvas += 8000 / (2 * math.pi * 1.7) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * 1.7))
    base = make_solution(width=shape[1], height=shape[0])
    y, x = np.indices(shape, dtype=float)
    paths = []
    for k, (ox, oy) in enumerate([(0, 0), (3, -2), (-4, 3)]):
        img = canvas[10 + oy:10 + oy + shape[0], 10 + ox:10 + ox + shape[1]] + rng.normal(0, 12, shape)
        if k == 0:
            img = img + 250.0 * np.exp(-0.5 * distance_to_segment(x.ravel(), y.ravel(), Trail(*ends, 0))
                                       .reshape(shape) ** 2)
        p = tmp_path / f"cal{k}.fits"
        fits.writeto(p, img.astype(np.float32))
        paths.append((str(p), dataclasses.replace(base, crpix=(base.crpix[0] - ox, base.crpix[1] - oy))))
    if request.param == "fake":
        detector = FakeTrailDetector({"cal0": [Trail(*ends, 2.0, 20.0)]}, {"absent": "image calibrée introuvable"})
    else:
        detector = InternalTrailDetector(1)
    return detector, paths, ends


def test_trail_detector_contract(trail_detector):
    from varstar.domain.trails import Trail, TrailJob, TrailSettings, distance_to_segment
    detector, paths, ends = trail_detector
    jobs = [TrailJob(p, w, tuple(o for o in paths if o[0] != p)) for p, w in paths]
    missing = TrailJob(str(Path(paths[0][0]).with_name("absent.fits")), paths[0][1], tuple(paths[1:]))
    out = detector.detect([*jobs, missing], TrailSettings(min_length_px=60))
    assert list(out) == [j.calibrated for j in jobs] + [missing.calibrated]
    (t,) = out[jobs[0].calibrated].trails
    mid = distance_to_segment(np.array([(t.x0 + t.x1) / 2]), np.array([(t.y0 + t.y1) / 2]), Trail(*ends, 0))
    assert mid[0] < 2 and t.length_px > 150 and t.half_width_px >= 1.5
    for j in jobs[1:]:
        assert out[j.calibrated].checked and out[j.calibrated].n_neighbours == 2 and not out[j.calibrated].trails
    no = out[missing.calibrated]
    assert not no.checked and no.error == "image calibrée introuvable" and no.trails == ()
    assert detector.name()


# --------------------------------------------------------------------------- Photometer


@pytest.fixture(params=["fake", "real"])
def photometer(request, tmp_path):
    import math

    from fakes import FakePhotometer
    from varstar.adapters.photometer import InternalPhotometer
    shape, sigma, flux = (120, 180), 1.5, 25000.0
    rng = np.random.default_rng(5)
    img = rng.normal(1000.0, 5.0, shape)
    yy, xx = np.indices(shape, dtype=float)
    stars = [(x, y) for y in range(30, 91, 30) for x in range(30, 151, 40)]
    for x, y in stars:
        img += flux / (2 * math.pi * sigma ** 2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))
    p = tmp_path / "cal.fits"
    fits.writeto(p, img.astype(np.float32))
    expected = flux * (1 - math.exp(-(1.5 * 2.3548) ** 2 / 2))
    measurer = (FakePhotometer(flux=expected, failing={"absent": "image calibrée introuvable"})
                if request.param == "fake" else InternalPhotometer(1))
    return measurer, str(p), str(tmp_path / "absent.fits"), stars, expected


def test_photometer_contract(photometer):
    from varstar.domain.photometry import ApertureSettings, FrameJob, measure_columns
    measurer, path, missing, stars, expected = photometer
    x, y = np.array([s[0] for s in stars], float), np.array([s[1] for s in stars], float)
    jobs = [FrameJob(path, x, y, 2.3548 * 1.5, 0.25), FrameJob(missing, x, y, 3.5, 0.25)]
    s = ApertureSettings()
    out = measurer.measure(jobs, s)
    assert list(out) == [path, missing]
    ok = out[path]
    assert ok.ok and list(ok.columns) == list(measure_columns(s))
    assert all(len(v) == len(stars) for v in ok.columns.values())
    assert np.allclose(ok.columns["flux"], expected, rtol=0.01) and np.allclose(ok.columns["x"], x, atol=0.1)
    assert not ok.columns["saturated"].any() and (ok.columns["snr"] > 20).all()
    no = out[missing]
    assert not no.ok and no.error == "image calibrée introuvable" and no.columns == {}
    assert measurer.name()


# --------------------------------------------------------------------------- FrameInjector


@pytest.fixture(params=["fake", "real"])
def frame_injector(request, tmp_path):
    from fakes import FakeFrameInjector
    from varstar.adapters.injector import InternalFrameInjector
    src = tmp_path / "calibrated" / "cal.fits"
    src.parent.mkdir()
    fits.writeto(src, np.full((40, 50), 100.0, dtype=np.float32))
    work = tmp_path / "work"
    injector = (FakeFrameInjector(Workspace(work), failing={"absent": "image calibrée introuvable"})
                if request.param == "fake" else InternalFrameInjector(1))
    return injector, src, work


def test_frame_injector_contract(frame_injector):
    """Copies written under the target path, the source never modified; a missing source or a target equal to
    the source give a reason (never raise)."""
    from varstar.domain.injection import InjectionJob
    injector, src, work = frame_injector
    before = src.read_bytes()
    star = dict(x=np.array([20.0]), y=np.array([15.0]), flux=np.array([5000.0]), fwhm_px=2.5, gain=0.25, seed=1)
    jobs = [InjectionJob(str(src), str(work / "frames" / "g" / "cal.fits"), **star),
            InjectionJob(str(src.parent / "absent.fits"), str(work / "frames" / "g" / "absent.fits"), **star),
            InjectionJob(str(src), str(src), **star)]
    out = injector.inject(jobs)
    assert list(out) == [j.target for j in jobs]
    assert out[jobs[0].target] is None and (work / "frames" / "g" / "cal.fits").exists()
    assert out[jobs[1].target] == "image calibrée introuvable"
    assert "remplacerait" in out[jobs[2].target]
    assert src.read_bytes() == before
    assert injector.name()


# --------------------------------------------------------------------------- BarycentricClock


@pytest.fixture(params=["fake", "real"])
def clock(request):
    from fakes import FakeClock
    from varstar.adapters.clock import AstropyClock
    return FakeClock() if request.param == "fake" else AstropyClock()


def test_clock_contract(clock):
    """TDB − UTC ≈ 69.18 s (2017–2026); the observer is about 1 AU from the barycentre, on the side opposite
    the Sun (September: the Sun near RA 165°); the site moves it by at most R⊕/c; order kept; empty → []."""
    from varstar.domain.timing import Epoch, Site, julian_date
    paris = Site(48.8164, 2.2658, 0.0, "header")
    utcs = [dt.datetime(2021, 9, 6, 23, 6, 30), dt.datetime(2021, 9, 7, 1, 0), dt.datetime(2022, 3, 20, 21, 0)]
    epochs = [Epoch(u, paris) for u in utcs] + [Epoch(utcs[0], Site.geocentre())]
    states = clock.observe(epochs)
    assert clock.observe([]) == [] and isinstance(clock.name(), str) and clock.name()
    assert len(states) == 4
    for e, s in zip(epochs, states):
        assert (s.jd_tdb - julian_date(e.utc)) * 86400 == pytest.approx(69.184, abs=0.01)
        assert 485 < np.linalg.norm(s.position_ls) < 515
    sept, mar = np.array(states[0].position_ls), np.array(states[2].position_ls)
    assert np.degrees(np.arctan2(sept[1], sept[0])) % 360 == pytest.approx(345, abs=5)   # anti-Sun RA
    assert np.dot(sept, mar) < 0                                       # six months later: other side
    site_shift = np.linalg.norm(sept - np.array(states[3].position_ls))
    assert 0 < site_shift <= 0.0213


# --------------------------------------------------------------------------- InstallationProbe

@pytest.fixture(params=["fake", "real"])
def installation(request, tmp_path):
    """A computer with Siril 1.4.5, a library, a good and a bad CSV, one server up and one down."""
    import requests

    from fakes import FakeInstallation
    from varstar.adapters.installation import SystemInstallation
    from varstar.domain.doctor import FolderProbe, SirilProbe
    path = {name: str(tmp_path / name) for name in ("siril-cli", "no-siril", "lib", "new", "good.csv", "bad.csv")}
    if request.param == "fake":
        return path, FakeInstallation(
            sirils={path["no-siril"]: SirilProbe(path["no-siril"], False)},
            folders={path["new"]: FolderProbe(path["new"], False),
                     path["bad.csv"]: FolderProbe(path["bad.csv"], True, "ce n'est pas un dossier")},
            problems={path["bad.csv"]: "illisible", "https://down.org/tap": "injoignable"})
    (tmp_path / "siril-cli").write_text("#!/bin/sh\necho siril 1.4.5\n")
    (tmp_path / "siril-cli").chmod(0o755)
    (tmp_path / "lib").mkdir()
    (tmp_path / "good.csv").write_text("vsx_name,ra,dec,mag\nRR Lyr,291.3663,42.7844,7.6\n")
    (tmp_path / "bad.csv").write_text("x\n1\n")

    def vsx(url, *cone):
        if "down" in url:
            raise requests.ConnectionError("down")
        return ("#Table\tB_vsx_vsx:\n\nOID\tName\tRAJ2000\tDEJ2000\tf_min\nunits\n---\n"
                "1\tRR Lyr\t291.3663\t42.7844\t \n")

    def gaia(url, query):
        if "down" in url:
            import pyvo
            raise pyvo.dal.DALFormatError(requests.ConnectionError("down"), url)
        return {"source_id": [1], "ra": [291.3663], "dec": [42.7844], "phot_g_mean_mag": [7.6]}, False
    return path, SystemInstallation(gaia_fetch=gaia, vsx_fetch=vsx)


def test_installation_probe_contract(installation):
    path, probe = installation
    assert probe.python_version() >= (3, 11) and probe.packages()["numpy"]
    siril = probe.siril(path["siril-cli"])
    assert siril.found and siril.release == (1, 4, 5) and siril.problem is None
    assert not probe.siril(path["no-siril"]).found
    assert probe.folder(path["lib"]).exists and probe.folder(path["lib"]).problem is None
    assert not probe.folder(path["new"]).exists and probe.folder(path["new"]).problem is None
    assert probe.folder(path["bad.csv"]).problem
    for check in (probe.star_file, probe.variable_file):
        assert check(path["good.csv"]) is None and check(path["bad.csv"])
    for ask in (probe.gaia_server, probe.vsx_server):
        up, down = ask("https://up.org/tap"), ask("https://down.org/tap")
        assert (up.host, up.problem) == ("up.org", None) and up.seconds >= 0
        assert down.host == "down.org" and "injoignable" in down.problem
