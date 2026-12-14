"""Final report (SPEC §4.10), pure: what the report shows, built from the outputs already written.

The use case (``application.report``) reads the outputs of the steps and gives them here as plain data
(``ReportInputs``). This module decides what to show and words it in French:

- the figures to draw (``NightQuality``, ``RmsMagPlot``, ``Cutout``), drawn by the ``ReportPlotter`` port;
- the report itself (``Report``): sections made of a few generic blocks (paragraphs, lists, tables, figures,
  quality checks, star cards), laid out in HTML by the ``ReportRenderer`` port.

A section whose data are missing says so and names the step to run again: nothing is hidden silently.
Figures are referred to by their path in the work directory (``results/plots/…``, ``results/folded/…``);
the renderer receives the PNG bytes separately and embeds them.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Mapping, Sequence

import numpy as np

from .detection import CANDIDATE, TO_CONFIRM
from .qa.model import TITLES, QAItem, report_items, severity_counts
from .vsx import BELOW, DETECTED, KNOWN, NEW, NOT_MEASURED, TOO_FEW, UNCHECKED, UNCONFIRMED_OUT

PLOTS_DIR = "results/plots"
CUTOUT_HALF_PX = 30                 # vignettes of 61 × 61 px
RMS_CURVE_WINDOW = 51               # stars in the running median of the typical envelope and threshold
RMS_CURVE_POINTS = 400              # points of these curves
STATUS_FR = {CANDIDATE: "candidate", TO_CONFIRM: "à confirmer"}
IDENT_FR = {KNOWN: "connue (VSX)", NEW: "nouvelle", UNCHECKED: "VSX non consulté"}
OUTCOME_FR = {DETECTED: "ressort", UNCONFIRMED_OUT: "au-dessus du seuil, sans confirmation", BELOW: "sous le seuil",
              TOO_FEW: "trop peu de mesures", NOT_MEASURED: "non mesurée"}
SEVERITY_FR = {"error": "erreur", "warning": "avertissement", "info": "info"}
STEP_OF = {"inventory": "inventory", "qa": "check", "plan": "masters", "quality": "quality",
           "differential": "differential", "detect": "detect"}


# =========================================================================== blocks of the report


@dataclass(frozen=True)
class Paragraph:
    text: str
    kind: str = ""                  # "" | "missing" (data absent) | "note"


@dataclass(frozen=True)
class Bullets:
    items: tuple[str, ...]


@dataclass(frozen=True)
class Link:
    """A table cell linking to an anchor of the report."""

    text: str
    anchor: str


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: tuple[tuple[str | Link, ...], ...]
    numeric: tuple[int, ...] = ()   # right-aligned columns
    caption: str = ""


@dataclass(frozen=True)
class Figure:
    rel: str                        # path of the PNG in the work directory
    caption: str
    width: str = ""                 # "" (full width) | "small" (vignette)


@dataclass(frozen=True)
class Checks:
    """Quality checks (``QAItem``), errors and warnings shown, infos folded."""

    items: tuple[QAItem, ...]


@dataclass(frozen=True)
class Details:
    """Folded content (HTML ``<details>``)."""

    summary: str
    blocks: tuple[Any, ...]


@dataclass(frozen=True)
class StarCard:
    """One candidate or star to confirm: facts, the vignette and the light curve side by side."""

    anchor: str
    title: str
    status: str                     # candidate | to_confirm
    facts: tuple[str, ...]
    figures: tuple[Figure, ...]


@dataclass(frozen=True)
class Section:
    anchor: str
    title: str
    blocks: tuple[Any, ...]


@dataclass(frozen=True)
class Report:
    title: str
    subtitle: str
    sections: tuple[Section, ...]
    footer: tuple[str, ...]

    def figures(self) -> list[str]:
        """Paths of every figure of the report, in order (each once)."""
        out: list[str] = []

        def walk(blocks: Sequence[Any]) -> None:
            for b in blocks:
                if isinstance(b, Figure) and b.rel not in out:
                    out.append(b.rel)
                elif isinstance(b, StarCard):
                    walk(b.figures)
                elif isinstance(b, Details):
                    walk(b.blocks)

        for s in self.sections:
            walk(s.blocks)
        return out


# =========================================================================== figures to draw


@dataclass(frozen=True)
class NightQuality:
    """Quality of the images of one night over time: FWHM, sky background and zero point (one point per image)."""

    night: str                      # session date (evening), ISO
    label: str                      # e.g. « sept06 »
    hours: np.ndarray               # UTC hours since 00:00 of the session date (may exceed 24)
    band: np.ndarray                # filter of each image
    fwhm_arcsec: np.ndarray
    background_adu: np.ndarray
    zp_mag: np.ndarray              # zero point of the frame (NaN: no differential photometry)
    kept: np.ndarray                # False: rejected (quality, astrometry or differential photometry)

    @property
    def rel(self) -> str:
        return f"{PLOTS_DIR}/quality_{self.night}.png"


@dataclass(frozen=True)
class RmsMagPlot:
    """Scatter and range of every star of one filter against its median magnitude, with the envelope.

    The envelope and the threshold are drawn as typical curves (running median along the magnitude): the
    threshold of each star also depends on its own expected error, the curves are a guide."""

    band: str
    mag: np.ndarray
    scatter: np.ndarray
    spread: np.ndarray
    status: np.ndarray              # candidate | to_confirm | unconfirmed | ""
    known: np.ndarray               # VSX variable
    n_sigma: float
    curve_mag: np.ndarray           # typical curves, sorted by magnitude
    scatter_envelope: np.ndarray
    scatter_threshold: np.ndarray
    spread_envelope: np.ndarray
    spread_threshold: np.ndarray

    @property
    def rel(self) -> str:
        return f"{PLOTS_DIR}/rms_mag_{self.band}.png"


@dataclass(frozen=True)
class Cutout:
    """Vignette of a star on one calibrated image, with its aperture, the sky annulus and the catalogue stars."""

    source_id: str
    title: str
    image: np.ndarray
    x: float                        # star position in the vignette (0-based pixels)
    y: float
    r_aperture: float
    r_in: float
    r_out: float
    others_x: np.ndarray            # other catalogue stars in the vignette
    others_y: np.ndarray

    @property
    def rel(self) -> str:
        return f"{PLOTS_DIR}/cutouts/{self.source_id}.png"


# =========================================================================== inputs


@dataclass
class ReportInputs:
    """The outputs of the steps, already read (``None``: absent)."""

    workdir: str
    generated: str                                     # date of the report, shown as is
    inventory: Mapping[str, Any] | None = None         # inventory.json
    qa: Mapping[str, Any] | None = None                # qa/qa.json
    plan: Mapping[str, Any] | None = None              # masters/plan.json
    quality: dict[str, Mapping[str, Any]] = field(default_factory=dict)   # group key → quality/<key>.json
    photometry: Mapping[str, Any] | None = None        # photometry/photometry.json
    differential: Mapping[str, Any] | None = None      # photometry/differential.json
    detect: Mapping[str, Any] | None = None            # results/detect.json
    candidates: list[dict[str, str]] | None = None     # results/candidates.csv
    known: list[dict[str, str]] | None = None          # results/known_variables.csv
    variability: Mapping[str, np.ndarray] | None = None   # results/variability.parquet
    provenance: Mapping[str, Any] | None = None        # provenance.json
    injection: Mapping[str, Any] | None = None         # injection/injection.json (« varstar inject », issue #26)
    figures: frozenset[str] = frozenset()              # figures available (drawn, or written by « detect »)
    cutout_notes: dict[str, str] = field(default_factory=dict)   # source id → why there is no vignette

    def groups(self) -> dict[str, Mapping[str, Any]]:
        """Light groups processed by the run (masters/plan.json), by key."""
        return dict((self.plan or {}).get("groups", {}))


# =========================================================================== formatting


def num(x: Any, digits: int = 2, signed: bool = False) -> str:
    """French decimal (comma); « — » when absent or not finite."""
    v = to_float(x)
    if not math.isfinite(v):
        return "—"
    return f"{v:+.{digits}f}".replace(".", ",") if signed else f"{v:.{digits}f}".replace(".", ",")


def to_float(x: Any) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return math.nan
    return v


def mmag(x: Any) -> str:
    v = to_float(x)
    return "—" if not math.isfinite(v) else f"{1000 * v:.1f} mmag".replace(".", ",")


def sexagesimal(ra_deg: Any, dec_deg: Any) -> tuple[str, str]:
    """RA in hours (hh:mm:ss.ss) and Dec in degrees (±dd:mm:ss.s); « — » when absent."""
    ra, dec = to_float(ra_deg), to_float(dec_deg)
    if not (math.isfinite(ra) and math.isfinite(dec)):
        return "—", "—"
    h = (ra % 360.0) / 15.0
    hh, rem = divmod(round(h * 360000), 360000)
    mm, ss = divmod(rem, 6000)
    sign = "-" if dec < 0 else "+"
    d = round(abs(dec) * 36000)
    dd, rem = divmod(d, 36000)
    dm, ds = divmod(rem, 600)
    return (f"{hh % 24:02d}:{mm:02d}:{ss / 100:05.2f}", f"{sign}{dd:02d}:{dm:02d}:{ds / 10:04.1f}")


def duration(days: Any) -> str:
    """A period in days, or in hours below one day (French decimals)."""
    v = to_float(days)
    if not math.isfinite(v):
        return "—"
    return num(v, 5) + " j" if v >= 1 else num(v * 24, 3) + " h"


def file_name(path: str) -> str:
    return PurePath(str(path)).name


def missing(what: str, source: str) -> Paragraph:
    step = STEP_OF[source]
    return Paragraph(f"Non disponible : {what} absent(e). Relancer l'étape « {step} » "
                     f"(`varstar run <dossier> --from {step}`).", "missing")


def _true(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


# =========================================================================== figures: data


def _hours(time_iso: str, night: str) -> float:
    try:
        t = dt.datetime.fromisoformat(str(time_iso))
        d = dt.date.fromisoformat(night)
    except (TypeError, ValueError):
        return math.nan
    t0 = dt.datetime(d.year, d.month, d.day, tzinfo=t.tzinfo)
    return (t - t0).total_seconds() / 3600.0


def frame_zero_points(differential: Mapping[str, Any] | None) -> dict[str, tuple[float, str, str]]:
    """Raw path → (zero point, status, reason) of every frame of the differential photometry."""
    out = {}
    for f in (differential or {}).get("filters", {}).values():
        for raw, fr in f.get("frames", {}).items():
            out[raw] = (to_float(fr.get("zp")), str(fr.get("status", "ok")), str(fr.get("reason", "") or ""))
    return out


def night_quality(inp: ReportInputs) -> list[NightQuality]:
    """One figure per night of the processed groups that has quality measures."""
    zps = frame_zero_points(inp.differential)
    nights: dict[str, dict[str, list[Any]]] = {}
    labels: dict[str, str] = {}
    for key, g in sorted(inp.groups().items()):
        q = inp.quality.get(key)
        if not q:
            continue
        night = str(g.get("session", ""))
        labels[night] = str(g.get("label") or night)
        cols = nights.setdefault(night, {k: [] for k in ("hours", "band", "fwhm", "bg", "zp", "kept")})
        for raw, im in q.get("images", {}).items():
            zp, zp_status, _ = zps.get(raw, (math.nan, "ok", ""))
            cols["hours"].append(_hours(im.get("time", ""), night))
            cols["band"].append(str(g.get("filter", "")))
            cols["fwhm"].append(to_float(im.get("fwhm_arcsec")))
            cols["bg"].append(to_float(im.get("background_adu")))
            cols["zp"].append(zp)
            cols["kept"].append(im.get("status") == "ok" and zp_status == "ok")
    out = []
    for night, c in sorted(nights.items()):
        order = np.argsort(np.asarray(c["hours"], float), kind="stable")
        arr = {k: np.asarray(v, dtype=object if k == "band" else bool if k == "kept" else float)[order]
               for k, v in c.items()}
        out.append(NightQuality(night, labels[night], arr["hours"], arr["band"], arr["fwhm"], arr["bg"], arr["zp"],
                                arr["kept"]))
    return out


def running_median(values: np.ndarray, window: int) -> np.ndarray:
    """Median of ``window`` consecutive values centred on each one (shorter at the ends); NaN ignored."""
    v = np.asarray(values, float)
    half = max(int(window) // 2, 0)
    out = np.full(v.size, np.nan)
    for i in range(v.size):
        w = v[max(0, i - half):i + half + 1]
        w = w[np.isfinite(w)]
        if w.size:
            out[i] = float(np.median(w))
    return out


def typical_curves(mag: np.ndarray, centre: np.ndarray, width: np.ndarray, n_sigma: float,
                   window: int = RMS_CURVE_WINDOW, points: int = RMS_CURVE_POINTS) -> tuple[np.ndarray, ...]:
    """(magnitude, envelope, threshold) along the magnitude: running medians of the stars' own values, at most
    ``points`` points."""
    m, c, w = (np.asarray(a, float) for a in (mag, centre, width))
    ok = np.isfinite(m) & np.isfinite(c)
    order = np.argsort(m[ok], kind="stable")
    m, c, w = m[ok][order], c[ok][order], np.nan_to_num(w[ok][order])
    if not m.size:
        return np.empty(0), np.empty(0), np.empty(0)
    env, thr = running_median(c, window), running_median(c + n_sigma * w, window)
    pick = np.unique(np.linspace(0, m.size - 1, min(points, m.size)).round().astype(int))
    return m[pick], env[pick], thr[pick]


def rms_mag_plots(variability: Mapping[str, np.ndarray] | None, n_sigma: float) -> list[RmsMagPlot]:
    """One diagram per filter of results/variability.parquet."""
    if not variability or not len(variability.get("source_id", [])):
        return []
    v = variability
    band = np.asarray(v["filter"]).astype(str)
    ident = np.asarray(v["identification"]).astype(str) if "identification" in v else np.full(band.size, "")
    status = np.array(["" if s is None else str(s) for s in v["status"]], dtype=object)
    out = []
    for b in sorted(set(band.tolist())):
        sel = band == b
        col = lambda name: np.asarray(v[name], float)[sel]  # noqa: E731
        mag = col("mag_median")
        cm, se, st = typical_curves(mag, col("envelope"), col("envelope_width"), n_sigma)
        _, pe, pt = typical_curves(mag, col("spread_envelope"), col("spread_width"), n_sigma)
        out.append(RmsMagPlot(b, mag, col("scatter"), col("spread"), status[sel], ident[sel] == KNOWN,
                              float(n_sigma), cm, se, st, pe, pt))
    return out


@dataclass(frozen=True)
class CutoutFrame:
    """The image the vignettes of one filter are taken from: the sharpest image kept."""

    band: str
    raw: str
    calibrated: str
    fwhm_px: float
    label: str
    time: str


def cutout_frames(inp: ReportInputs) -> dict[str, CutoutFrame]:
    """Filter → sharpest image kept (status ok, smallest FWHM) of the processed groups, also kept by the
    differential photometry when it ran."""
    zps = frame_zero_points(inp.differential)
    best: dict[str, CutoutFrame] = {}
    for key, g in sorted(inp.groups().items()):
        band = str(g.get("filter", ""))
        for raw, im in (inp.quality.get(key) or {}).get("images", {}).items():
            fwhm = to_float(im.get("fwhm_px"))
            if im.get("status") != "ok" or not math.isfinite(fwhm) or not im.get("calibrated"):
                continue
            if zps and zps.get(raw, (0, "absent", ""))[1] != "ok":
                continue
            if band not in best or fwhm < best[band].fwhm_px:
                best[band] = CutoutFrame(band, raw, str(im["calibrated"]), fwhm, str(g.get("label") or key),
                                         str(im.get("time", "")))
    return best


def extract(image: np.ndarray, x: float, y: float, half: int = CUTOUT_HALF_PX) -> tuple[np.ndarray, int, int]:
    """Window of (2 half + 1)² pixels centred on the pixel of (x, y), padded with NaN beyond the edges;
    returns the window and the image coordinates of its first pixel."""
    xc, yc = int(round(x)), int(round(y))
    x0, y0 = xc - half, yc - half
    size = 2 * half + 1
    out = np.full((size, size), np.nan, dtype=np.float32)
    ny, nx = image.shape
    ys, ye, xs, xe = max(y0, 0), min(y0 + size, ny), max(x0, 0), min(x0 + size, nx)
    if ys < ye and xs < xe:
        out[ys - y0:ye - y0, xs - x0:xe - x0] = image[ys:ye, xs:xe]
    return out, x0, y0


def make_cutout(source_id: str, frame: CutoutFrame, image: np.ndarray, x: float, y: float,
                others_x: np.ndarray, others_y: np.ndarray, apertures: Mapping[str, Any],
                half: int = CUTOUT_HALF_PX) -> Cutout:
    """Vignette of a star: ``apertures`` holds ``k_aperture``, ``annulus_in`` and ``annulus_out`` (× FWHM)."""
    win, x0, y0 = extract(image, x, y, half)
    ox, oy = np.asarray(others_x, float) - x0, np.asarray(others_y, float) - y0
    size = 2 * half + 1
    inside = (ox >= -0.5) & (ox <= size - 0.5) & (oy >= -0.5) & (oy <= size - 0.5)
    f = frame.fwhm_px
    title = f"Gaia DR3 {source_id} — {frame.band}, {frame.label}, {frame.time[11:16]} UTC"
    return Cutout(source_id, title, win, x - x0, y - y0, to_float(apertures.get("k_aperture", 1.5)) * f,
                  to_float(apertures.get("annulus_in", 4.0)) * f, to_float(apertures.get("annulus_out", 7.0)) * f,
                  ox[inside], oy[inside])


def candidate_stars(candidates: Sequence[Mapping[str, str]] | None) -> list[tuple[str, list[Mapping[str, str]]]]:
    """Rows of candidates.csv grouped by star, in the order of the file (strongest first)."""
    out: dict[str, list[Mapping[str, str]]] = {}
    for r in candidates or []:
        out.setdefault(str(r["source_id"]), []).append(r)
    return list(out.items())


# =========================================================================== sections


def _summary(inp: ReportInputs) -> Section:
    b: list[str] = []
    inv, groups = inp.inventory, inp.groups()
    if inv:
        nights = sorted({str(g["session"]) for g in inv.get("light_groups", [])})
        filters = sorted({str(g["filter"]) for g in inv.get("light_groups", [])})
        n_light = (inv.get("counts") or {}).get("LIGHT", sum(int(g.get("n", 0)) for g in inv.get("light_groups", [])))
        span = f"du {_date_fr(nights[0])} au {_date_fr(nights[-1])}" if len(nights) > 1 else (
            f"le {_date_fr(nights[0])}" if nights else "—")
        b.append(f"Données : {len(nights)} nuit(s) {span}, filtres {', '.join(filters) or '—'}, {n_light} light(s).")
    if groups:
        levels = [str(g.get("level", "?")) for g in groups.values()]
        counts = ", ".join(f"{lv} × {levels.count(lv)}" for lv in sorted(set(levels)))
        labels = sorted({f"{g.get('label') or g.get('session')}" for g in groups.values()})
        b.append(f"Traité : {len(groups)} groupe(s) nuit × filtre ({', '.join(labels)}) ; niveaux de calibration "
                 f"{counts}.")
    if inp.quality:
        n = sum(int(q.get("n", len(q.get("images", {})))) for k, q in inp.quality.items() if k in groups)
        ok = sum(int(q.get("n_ok", 0)) for k, q in inp.quality.items() if k in groups)
        rej = sum(int(q.get("n_rejected", 0)) for k, q in inp.quality.items() if k in groups)
        uns = sum(int(q.get("n_unsolved", 0)) for k, q in inp.quality.items() if k in groups)
        dif_rej = sum(1 for zp, st, _ in frame_zero_points(inp.differential).values() if st != "ok")
        b.append(f"Images : {ok - dif_rej}/{n} gardées pour la photométrie ({rej} écartée(s) par la qualité, "
                 f"{uns} sans astrométrie, {dif_rej} par la photométrie différentielle).")
    dif = inp.differential
    if dif and not dif.get("error"):
        stars = ", ".join(f"{f} {r.get('n_stars', 0)}" for f, r in dif.get("filters", {}).items())
        b.append(f"Étoiles mesurées : {stars} ; {dif.get('n_measures', 0)} mesure(s) différentielle(s).")
        floor = []
        for f, r in dif.get("filters", {}).items():
            bins = [x for x in r.get("scatter_comparisons_by_g", []) if x.get("n_stars")]
            if bins:
                x = bins[0]
                floor.append(f"{f} {mmag(x.get('scatter_mag'))} (G {num(x['mag_min'], 0)}–{num(x['mag_max'], 0)})")
        if floor:
            b.append("Précision des étoiles de comparaison les plus brillantes (dispersion robuste) : "
                     + ", ".join(floor) + ".")
    det = inp.detect
    if det and not det.get("error"):
        v = det.get("vsx") or {}
        ident = (f" ; parmi elles : {v.get('n_known_candidates', 0)} variable(s) connue(s) et "
                 f"{v.get('n_new_candidates', 0)} absente(s) de VSX" if v.get("status") == "ok"
                 else " ; VSX non consulté : identification impossible")
        b.append(f"Détection : {det.get('n_candidates', 0)} candidate(s), {det.get('n_to_confirm', 0)} à confirmer"
                 f"{ident} ; {det.get('n_unconfirmed', 0)} étoile(s) au-dessus du seuil sans confirmation.")
    if inp.qa:
        n = severity_counts(report_items(inp.qa))
        b.append(f"Contrôles qualité : {n['error']} erreur(s), {n['warning']} avertissement(s), {n['info']} info(s).")
    blocks: list[Any] = [Bullets(tuple(b))] if b else [missing("l'inventaire", "inventory")]
    for note in (det or {}).get("notes", []):
        blocks.append(Paragraph(f"Note : {note}", "note"))
    return Section("resume", "Résumé", tuple(blocks))


def _date_fr(iso: str) -> str:
    try:
        return f"{dt.date.fromisoformat(iso):%d/%m/%Y}"
    except ValueError:
        return iso


def _inventory(inp: ReportInputs) -> Section:
    inv = inp.inventory
    if not inv:
        return Section("inventaire", "Inventaire et niveaux de calibration", (missing("l'inventaire", "inventory"),))
    processed = {(str(g.get("session")), str(g.get("filter"))) for g in inp.groups().values()}
    rows = []
    for g in sorted(inv.get("light_groups", []), key=lambda g: (str(g["session"]), str(g["filter"]))):
        reasons = [r for part in ("dark", "flat", "darkflat") for r in ((g.get(part) or {}).get("reasons") or [])
                   if (g.get(part) or {}).get("level", "A") != "A"]
        rows.append((str(g.get("label") or g["session"]), _date_fr(str(g["session"])), str(g["filter"]),
                     str(g.get("n", "")), f"{to_float(g.get('exptime')):g} s", num(g.get("mean_ccd_temp"), 1),
                     str(g.get("level", "?")), "oui" if (str(g["session"]), str(g["filter"])) in processed else "non",
                     " ; ".join(reasons) or "—"))
    blocks: list[Any] = [
        Paragraph("Niveau A : darks de la même nuit et flats du même montage ; B : repli signalé (darks d'une "
                  "autre nuit, flats d'une autre session) ; C : composant manquant (pas de flat, par exemple). "
                  "Les variations entre sessions de niveau C sont rétrogradées par la détection."),
        Table(("Session", "Nuit", "Filtre", "Lights", "Pose", "T capteur (°C)", "Niveau", "Traité", "Raisons"),
              tuple(rows), numeric=(3, 4, 5))]
    todo = inv.get("darks_todo") or []
    if todo:
        blocks.append(Paragraph(f"Darks à refaire : {len(todo)} (liste : `varstar darks-todo`)."))
    return Section("inventaire", "Inventaire et niveaux de calibration", tuple(blocks))


def _checks(inp: ReportInputs) -> Section:
    if not inp.qa:
        return Section("controles", "Contrôles qualité", (missing("le rapport des contrôles (qa/qa.json)", "qa"),))
    items = report_items(inp.qa)
    n = severity_counts(items)
    blocks: list[Any] = [Paragraph(f"{n['error']} erreur(s), {n['warning']} avertissement(s), {n['info']} info(s). "
                                   "Méthode : docs/QA_CHECKS.md ; détail complet : qa/qa.md.")]
    shown = tuple(i for i in items if i.severity != "info")
    infos = tuple(i for i in items if i.severity == "info")
    blocks.append(Checks(shown) if shown else Paragraph("Aucune erreur ni aucun avertissement."))
    if infos:
        blocks.append(Details(f"{len(infos)} information(s)", (Checks(infos),)))
    return Section("controles", "Contrôles qualité", tuple(blocks))


def check_title(code: str) -> str:
    return TITLES.get(code, code)


def _rejected(inp: ReportInputs) -> Section:
    title = "Images écartées et images signalées"
    groups = inp.groups()
    if not groups or not any(k in inp.quality for k in groups):
        return Section("images", title, (missing("la qualité des images (quality/*.json)", "quality"),))
    zps = frame_zero_points(inp.differential)
    out, flagged = [], []
    for key, g in sorted(groups.items()):
        q = inp.quality.get(key)
        if not q:
            continue
        label = f"{g.get('label') or g.get('session')} / {g.get('filter')}"
        for raw, im in sorted(q.get("images", {}).items(), key=lambda kv: str(kv[1].get("time", ""))):
            when = str(im.get("time", ""))[11:16]
            status = im.get("status")
            reasons = " ; ".join(im.get("reasons") or []) or str(im.get("error") or "")
            if status == "unsolved":
                out.append((label, file_name(raw), when, "astrométrie", reasons or "image non résolue (A1)"))
            elif status == "rejected":
                out.append((label, file_name(raw), when, "qualité", reasons))
            else:
                _, st, why = zps.get(raw, (math.nan, "ok", ""))
                if st != "ok":
                    out.append((label, file_name(raw), when, "photométrie différentielle", why or "rejetée"))
                notes = list(im.get("reasons") or [])
                trails = (im.get("trail_search") or {}).get("trails") or []
                if trails:
                    notes.append(f"{len(trails)} traînée(s) de satellite ou d'avion : mesures touchées marquées")
                if notes:
                    flagged.append((label, file_name(raw), when, " ; ".join(notes)))
    blocks: list[Any] = []
    blocks.append(Table(("Groupe", "Image", "Heure UTC", "Étape", "Raison"), tuple(out)) if out
                  else Paragraph("Aucune image écartée."))
    if flagged:
        blocks += [Paragraph(f"{len(flagged)} image(s) signalée(s) mais gardée(s) (DECISIONS D19, D24) :"),
                   Table(("Groupe", "Image", "Heure UTC", "Signalement"), tuple(flagged))]
    if not inp.differential:
        blocks.append(Paragraph("Photométrie différentielle absente : les rejets par chute du point zéro (D1) ne "
                                "sont pas connus.", "note"))
    return Section("images", title, tuple(blocks))


def _quality_over_time(inp: ReportInputs, nights: Sequence[NightQuality]) -> Section:
    title = "Qualité au fil du temps"
    if not nights:
        return Section("qualite", title, (missing("la qualité des images (quality/*.json)", "quality"),))
    blocks: list[Any] = [Paragraph(
        "Par nuit : FWHM des étoiles, fond de ciel et point zéro de chaque image en fonction de l'heure UTC, une "
        "couleur par filtre ; les croix sont les images écartées. Le point zéro est relatif (médiane des images du "
        "filtre = 0) : vers le haut, l'image a perdu du flux (nuages, brume, hauteur plus faible).")]
    if not inp.differential:
        blocks.append(missing("la photométrie différentielle (point zéro)", "differential"))
    for nq in nights:
        if nq.rel in inp.figures:
            blocks.append(Figure(nq.rel, f"Nuit du {_date_fr(nq.night)} ({nq.label}) : {len(nq.hours)} image(s)."))
    return Section("qualite", title, tuple(blocks))


def _rms_mag(inp: ReportInputs, plots: Sequence[RmsMagPlot]) -> Section:
    title = "Dispersion des étoiles en fonction de la magnitude"
    if not plots:
        return Section("rms-mag", title, (missing("les indices de variabilité (results/variability.parquet)",
                                                   "detect"),))
    n_sigma = plots[0].n_sigma
    blocks: list[Any] = [Paragraph(
        "Pour chaque filtre, à gauche la dispersion robuste de chaque étoile, à droite la plage de ses mesures "
        "(5–95 %), en fonction de sa magnitude instrumentale médiane. La courbe noire est le comportement typique "
        f"des étoiles constantes (enveloppe) ; une étoile est au-dessus du seuil à {num(n_sigma, 0)} fois la "
        "largeur de l'enveloppe. Les deux courbes sont des valeurs typiques : le seuil de chaque étoile dépend "
        "aussi de sa propre erreur attendue. Rouge : candidates ; orange : à confirmer ; points bleus : variables "
        "connues (VSX), cerclées de noir parmi les candidates et à confirmer.")]
    for p in plots:
        if p.rel in inp.figures:
            blocks.append(Figure(p.rel, f"Filtre {p.band} : {len(p.mag)} étoile(s)."))
    floor_rows = []
    for f, r in ((inp.differential or {}).get("filters") or {}).items():
        for x in r.get("scatter_comparisons_by_g", []):
            floor_rows.append((f, f"{num(x.get('mag_min'), 0)}–{num(x.get('mag_max'), 0)}", str(x.get("n_stars", 0)),
                               mmag(x.get("scatter_mag")), mmag(x.get("expected_mag"))))
    if floor_rows:
        blocks.append(Table(("Filtre", "G", "Étoiles", "Dispersion mesurée", "Erreur attendue"), tuple(floor_rows),
                            numeric=(2, 3, 4), caption="Étoiles de comparaison par tranche de magnitude G : "
                            "dispersion robuste mesurée et erreur attendue (photon, fond, lecture)."))
    return Section("rms-mag", title, tuple(blocks))


def _period(r: Mapping[str, str]) -> str:
    if r.get("period_days"):
        text = f"{duration(r['period_days'])} (fausse alarme {r.get('period_fap') or '—'})"
        return text + (" ⚠" if r.get("period_warnings") else "")
    return "—"


def _vsx(r: Mapping[str, str]) -> str:
    ident = str(r.get("identification") or "")
    if ident == KNOWN:
        extra = ", ".join(x for x in (r.get("vsx_type") or "", duration(r["vsx_period"]) if r.get("vsx_period")
                                      else "") if x)
        return f"{r.get('vsx_name')}" + (f" ({extra})" if extra else "")
    return IDENT_FR.get(ident, "—")


def _candidates(inp: ReportInputs) -> Section:
    title = "Candidates"
    det = inp.detect
    if not det or det.get("error") or inp.candidates is None:
        why = det.get("error") if det and det.get("error") else ""
        blocks: tuple[Any, ...] = (missing("le résultat de la détection (results/candidates.csv)", "detect"),)
        if why:
            blocks += (Paragraph(f"Raison donnée par l'étape : {why}", "note"),)
        return Section("candidates", title, blocks)
    stars = candidate_stars(inp.candidates)
    intro = [Paragraph(
        f"{det.get('n_candidates', 0)} candidate(s) et {det.get('n_to_confirm', 0)} étoile(s) à confirmer ; "
        f"{det.get('n_unconfirmed', 0)} étoile(s) au-dessus du seuil sans confirmation indépendante ne sont que "
        "comptées (results/variability.parquet). Une candidate est au-dessus du seuil et confirmée (autre filtre, "
        "autre nuit ou mesures successives cohérentes) ; « à confirmer » : même chose, mais avec un doute "
        "(contamination par une voisine, niveau de calibration C). Amplitude : plage 5–95 % des mesures ; excès : "
        "écart au seuil en largeurs d'enveloppe.")]
    if not stars:
        return Section("candidates", title, tuple(intro) + (Paragraph("Aucune candidate."),))
    rows = []
    for sid, rs in stars:
        ra, dec = sexagesimal(rs[0].get("ra"), rs[0].get("dec"))
        for r in rs:
            excess = max(to_float(r.get("excess")), to_float(r.get("spread_excess")), key=lambda v: (
                math.isfinite(v), v))
            rows.append((Link(sid, f"etoile-{sid}"), r.get("filter", ""), STATUS_FR.get(r.get("status", ""), "?"),
                         ra, dec, num(r.get("g"), 2), num(r.get("mag_median"), 3), num(r.get("spread"), 3),
                         num(r.get("scatter"), 3), num(excess, 1), num(r.get("chi2_red"), 1), num(r.get("inv_eta"), 2),
                         num(r.get("stetson_j"), 2), _period(r), _vsx(r)))
    table = Table(("Gaia DR3", "Filtre", "Statut", "RA", "Dec", "G", "Mag. méd.", "Amplitude", "Dispersion",
                   "Excès (σ)", "χ² réduit", "1/η", "Stetson J", "Période", "VSX"), tuple(rows),
                  numeric=(5, 6, 7, 8, 9, 10, 11, 12))
    cards = [_card(inp, sid, rs) for sid, rs in stars]
    return Section("candidates", title, tuple(intro) + (table,) + tuple(cards))


def _card(inp: ReportInputs, sid: str, rows: Sequence[Mapping[str, str]]) -> StarCard:
    r0 = rows[0]
    ra, dec = sexagesimal(r0.get("ra"), r0.get("dec"))
    status = CANDIDATE if any(r.get("status") == CANDIDATE for r in rows) else TO_CONFIRM
    facts = [f"Position : {ra} {dec} ; G = {num(r0.get('g'), 2)}, BP−RP = {num(r0.get('bp_rp'), 2)}.",
             f"Identification : {_vsx(r0)}."]
    if r0.get("identification") == KNOWN:
        facts[-1] = (f"Identification : variable connue VSX {r0.get('vsx_name')}, type {r0.get('vsx_type') or '?'}, "
                     f"période {duration(r0.get('vsx_period'))}, amplitude {num(r0.get('vsx_amplitude'), 2)} "
                     f"{r0.get('vsx_band') or ''}".rstrip() + ".")
    if r0.get("period_days"):
        facts.append(f"Période Lomb–Scargle : {duration(r0['period_days'])} (fausse alarme {r0.get('period_fap')})"
                     + (f" — {r0['period_warnings']}" if r0.get("period_warnings") else "") + ".")
    elif r0.get("period_fap"):
        facts.append(f"Pas de période significative (meilleure fausse alarme {r0['period_fap']}).")
    for r in rows:
        facts.append(f"{r.get('filter')} ({STATUS_FR.get(r.get('status', ''), '?')}, {r.get('n_points')} mesures, "
                     f"{r.get('n_nights')} nuit(s)) : {r.get('reason')}")
    figures = []
    cut = f"{PLOTS_DIR}/cutouts/{sid}.png"
    if cut in inp.figures:
        figures.append(Figure(cut, "Vignette : ouverture de mesure (cercle plein) et anneau du fond (tirets) ; "
                                   "croix : autres étoiles du catalogue.", "small"))
    elif sid in inp.cutout_notes:
        facts.append(f"Vignette indisponible : {inp.cutout_notes[sid]}.")
    fig = r0.get("figure")
    if fig and fig in inp.figures:
        figures.append(Figure(fig, "Courbe de lumière (en haut) ; repliée sur la période et périodogramme "
                                   "quand une période est retenue."))
    elif fig:
        facts.append(f"Courbe de lumière absente ({fig}) : relancer l'étape « detect ».")
    words = STATUS_FR[status]
    return StarCard(f"etoile-{sid}", f"Gaia DR3 {sid} — {words}", status, tuple(facts), tuple(figures))


def _known(inp: ReportInputs) -> Section:
    title = "Variables connues (VSX)"
    det = inp.detect
    if not det or det.get("error"):
        return Section("vsx", title, (missing("le résultat de la détection (results/detect.json)", "detect"),))
    v = det.get("vsx") or {}
    if v.get("status") != "ok":
        reason = v.get("note") or v.get("reason") or "liste VSX non lue"
        return Section("vsx", title, (Paragraph(f"Liste VSX non consultée : {reason}. Aucune candidate ne peut être "
                                                "dite « nouvelle ».", "note"),))
    outcomes = v.get("outcomes") or {}
    text = (f"{v.get('n_known', 0)} étoile(s) du catalogue sont des variables connues ({v.get('source', 'VSX')}) ; "
            f"{v.get('n_measured', 0)} mesurée(s), {v.get('n_detected', 0)} ressortent. Attendues d'après "
            f"l'amplitude et la période VSX : {v.get('n_expected', 0)}, dont {v.get('n_expected_missed', 0)} "
            "manquée(s). Répartition : "
            + ", ".join(f"{OUTCOME_FR.get(k, k)} {n}" for k, n in sorted(outcomes.items())) + ".")
    blocks: list[Any] = [Paragraph(text)]
    rows = []
    for k in inp.known or []:
        if k.get("outcome") in (DETECTED, UNCONFIRMED_OUT) or (_true(k.get("expected")) and
                                                              k.get("outcome") != DETECTED):
            rows.append((k.get("vsx_name", ""), k.get("vsx_type") or "—", duration(k.get("vsx_period")),
                         f"{num(k.get('vsx_amplitude'), 2)} {k.get('vsx_band') or ''}".strip(), k.get("source_id", ""),
                         num(k.get("g"), 2), OUTCOME_FR.get(k.get("outcome", ""), k.get("outcome", "")),
                         "oui" if _true(k.get("expected")) else "non" if k.get("expected") else "inconnu",
                         k.get("reason", "")))
    if rows:
        blocks.append(Table(("Nom VSX", "Type", "Période", "Amplitude", "Gaia DR3", "G", "Résultat", "Attendue",
                             "Raison"), tuple(rows), numeric=(5,),
                            caption="Variables connues qui ressortent, au-dessus du seuil sans confirmation, ou "
                                    "attendues mais manquées (contrôle V1). Liste complète : "
                                    "results/known_variables.csv."))
    return Section("vsx", title, tuple(blocks))


def _sensitivity(inp: ReportInputs) -> Section:
    """Injection test (issue #26): detection rate of artificial variable stars, per bin of G and amplitude."""
    title = "Sensibilité (test d'injection)"
    inj = inp.injection
    if not inj or not inj.get("cells"):
        return Section("sensibilite", title, (Paragraph(
            "Test d'injection non fait : `varstar inject <dossier de travail>` ajoute des étoiles variables "
            "artificielles d'amplitude connue à des copies des images et donne l'amplitude détectable à chaque "
            "magnitude.", "note"),))
    s = inj.get("settings") or {}
    per_filter = ", ".join(f"{b} {n}" for b, n in sorted((inj.get("measured_per_filter") or {}).items()))
    blocks: list[Any] = [Paragraph(
        f"{inj.get('n_stars', 0)} étoiles variables artificielles (sinusoïdes, période de "
        f"{num(s.get('period_min_days'), 1)} à {num(s.get('period_max_days'), 0)} j, phase au hasard ; même "
        f"amplitude dans tous les filtres) ajoutées à {inj.get('n_frames', 0)} copies des images calibrées, loin des "
        f"étoiles du catalogue (au moins {num(inj.get('min_sep_arcsec'), 0)}″), puis mesurées et analysées comme les "
        f"autres{f' (mesurées par filtre : {per_filter})' if per_filter else ''}. Une étoile est retrouvée si elle "
        "sort comme candidate. Amplitudes crête à crête.")]
    amps = sorted({c["amplitude"] for c in inj["cells"] if c["amplitude"] > 0})
    rows = []
    for lim in inj.get("limits") or []:
        cells = {c["amplitude"]: c for c in inj["cells"] if c["g_lo"] == lim["g_lo"]}
        rows.append((f"{num(lim['g_lo'], 1)}–{num(lim['g_hi'], 1)}",
                     *(f"{cells[a]['n_detected']}/{cells[a]['n_measured']}" if a in cells and cells[a]["n_measured"]
                       else "—" for a in amps),
                     _amp_fr(lim.get("amplitude_50")), _amp_fr(lim.get("amplitude_90"))))
    fa = inj.get("false_alarms") or {}
    blocks.append(Table(("G", *(f"{num(a, 2)} mag" for a in amps), "1 fois sur 2", "9 fois sur 10"),
                        tuple(rows), numeric=tuple(range(1, len(amps) + 3)),
                        caption="Étoiles retrouvées / mesurées, par amplitude ; plus petite amplitude retrouvée une "
                                "fois sur deux et neuf fois sur dix (elle et toutes les plus grandes). Fausses "
                                f"alarmes (étoiles artificielles constantes) : {fa.get('n_detected', 0)}/"
                                f"{fa.get('n_measured', 0)}."))
    blocks.append(Paragraph("Détail par étoile et par filtre : injection/stars.csv ; copies des images : "
                            "injection/frames/.", "note"))
    return Section("sensibilite", title, tuple(blocks))


def _amp_fr(v: Any) -> str:
    return "jamais" if v is None else f"{num(v, 2)} mag"


def build_report(inp: ReportInputs, nights: Sequence[NightQuality] = (),
                 plots: Sequence[RmsMagPlot] = ()) -> Report:
    """The whole report, from the outputs already read (sections in the order of SPEC §4.10)."""
    sections = (_summary(inp), _inventory(inp), _checks(inp), _rejected(inp), _quality_over_time(inp, nights),
                _rms_mag(inp, plots), _candidates(inp), _known(inp), _sensitivity(inp))
    root = str((inp.inventory or {}).get("root", "") or "")
    name = PurePath(root).name if root else PurePath(inp.workdir).name
    soft = (inp.provenance or {}).get("software") or {}
    footer = [f"Rapport généré le {inp.generated} par varstar {soft.get('varstar', '?')}.",
              f"Dossier de travail : {inp.workdir}.",
              "Provenance (configuration, versions, masters et images) : provenance.json ; configuration : "
              "config.used.yaml."]
    if soft:
        footer.append("Logiciels : " + ", ".join(f"{k} {v}" for k, v in soft.items() if k not in ("platform",))
                      + ".")
    return Report(f"Étoiles variables — {name}", f"Rapport du pipeline varstar, {inp.generated}", sections,
                  tuple(footer))
