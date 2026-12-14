"""Typed settings (pure): one frozen dataclass per configuration section.

The YAML files are read by ``varstar.adapters.config_loader``. ``Settings.from_dict`` checks the
merged configuration (unknown keys, wrong types) and explains every problem in French.
Sections of milestones not built yet (detection…) stay as plain dicts in ``raw``.
``raw`` is also what is written to config.used.yaml and provenance.json, and what the cache
fingerprints hash: it is never modified.
"""

from __future__ import annotations

import copy
import datetime as dt
import types
import typing
from dataclasses import dataclass, fields
from typing import Any, Mapping


class SettingsError(ValueError):
    """Invalid configuration (French message naming the key)."""


@dataclass(frozen=True)
class PathsSettings:
    workdir: str | None
    library: str
    siril_cli: str
    astap_cli: str | None
    pixinsight_masters: str | None          # "auto" = <source>/output/master ; None = disabled


@dataclass(frozen=True)
class SirilSettings:
    python_init_guard: str                  # auto | on | off


@dataclass(frozen=True)
class InventorySettings:
    ignore_dirs: tuple[str, ...]
    include_removed: bool
    extensions: tuple[str, ...]
    session_day_offset_hours: float
    set_gap_hours: float
    read_pixels_for_units: bool


@dataclass(frozen=True)
class MatchingSettings:
    exptime_tolerance_s: float
    darkflat_exptime_tolerance_s: float
    temp_tolerance_c: float
    max_flat_age_days: float
    flat_same_session_hours: float
    trust_session_folder_flats: bool
    same_optical_setup: tuple[tuple[dt.date, dt.date], ...]   # inclusive periods
    allow_dark_scaling: bool
    dark_same_night: bool


@dataclass(frozen=True)
class MastersSettings:
    rejection_auto: bool
    sigma_low: float
    sigma_high: float
    percentile_low: float
    percentile_high: float
    flat_level_min_frac: float
    flat_level_max_frac: float


@dataclass(frozen=True)
class MasksSettings:
    hot_pixel_sigma: float
    hot_pixel_severe_sigma: float
    cold_pixel_sigma: float
    unstable_sigma_factor: float
    dead_pixel_flat_frac: float
    flat_local_block_px: int
    amp_glow_detect: bool
    amp_glow_block_px: int
    amp_glow_sigma: float
    amp_glow_min_adu: float
    bad_pixel_flags: tuple[str, ...]


@dataclass(frozen=True)
class QASettings:
    ccd_temp_delta_c: float
    focpos_tolerance_steps: float
    pointing_max_field_frac: float
    cloud_cover_max: float
    dew_margin_c: float
    min_darks: int
    min_flats: int
    pixel_step: int
    offset_jump_adu: float
    leak_frame_excess_adu: float
    flat_compare: bool
    flat_compare_max_frames: int
    flat_compare_bin: int
    flat_dust_pct: float
    flat_shape_pct: float
    dark_above_light_adu: float
    calibrated_background_min_adu: float
    site_tolerance_km: float                # H11: site that moves within a night, or far from ``site``


@dataclass(frozen=True)
class AstrometrySettings:
    engine: str
    catalog: str
    catalog_mag_limit: float
    tap_urls: tuple[str, ...]
    pixel_scale_arcsec: float | None
    pointing_tolerance_deg: float
    scale_tolerance: float
    rotation_step_deg: float
    detect_sigma: float
    max_stars: int
    match_radius_px: float
    min_matches: int
    max_rms_arcsec: float
    sip_order: int
    segment_angle_deg: float
    camera_rotation_tol_deg: float
    whole_train_rotation: bool | None          # default answer to the A5 question (None: ask)
    whole_train_rotation_nights: tuple[tuple[dt.date, bool], ...]   # answers per night (take precedence)
    scale_check_pct: float


@dataclass(frozen=True)
class QualitySettings:
    fwhm_max_factor: float
    min_star_fraction: float
    zp_drop_max_mag: float                  # used by the « differential » step (needs the photometry)
    reject_on: tuple[str, ...]              # criteria that reject an image (the others are only flagged)
    background_max_factor: float
    saturated_frac_max: float
    ellipticity_max: float                  # stars elongated above this ellipticity …
    ellipticity_max_excess: float           # … and this much above the group median: rejectable (issue #26)
    detect_sigma: float
    max_stars: int
    shape_stars: int
    trails: bool                            # look for satellite and aircraft trails (issue #29)
    trail_sigma: float                      # candidate pixels: residual > trail_sigma × noise
    trail_min_length_px: float              # shortest trail
    trail_neighbours: int                   # neighbouring frames in the reference (median)
    trail_margin_fwhm: float                # photometry: a trail reaches half-width + margin × FWHM


@dataclass(frozen=True)
class CatalogSettings:
    source: str                             # gaia_dr3 (TAP, cached in <library>/catalogs) or a CSV path
    mag_limit_g: float                      # stars measured: G < mag_limit_g (Q6, DECISIONS D20)
    contamination_delta_mag: float          # neighbour brighter than G + Δ → contaminated
    vsx_source: str                         # vizier (VizieR B/vsx/vsx, cached in <library>/catalogs), none, or a CSV
    vsx_urls: tuple[str, ...]               # VizieR servers, tried in order (issue #24)


@dataclass(frozen=True)
class PhotometrySettings:
    k_aperture: float                       # aperture radius, × FWHM
    extra_apertures: tuple[float, ...]
    annulus_in: float                       # sky annulus, × FWHM
    annulus_out: float
    saturation_frac: float
    read_noise_e: float
    recenter_max_px: float                  # recentring of the bright stars (0: none)
    min_snr: float                          # comparison stars; also the SNR above which a star is recentred
    low_snr: float                          # flag ``low_snr`` below this SNR


@dataclass(frozen=True)
class SiteSettings:
    """Fallback observing site, used only for the frames without valid SITELAT/SITELONG (issue #21)."""

    lat: float | None                       # degrees, north-positive
    lon: float | None                       # degrees, east-positive
    elev: float                             # metres

    def as_tuple(self) -> tuple[float | None, float | None, float]:
        return self.lat, self.lon, self.elev


@dataclass(frozen=True)
class DifferentialSettings:
    ensemble_iterations: int                # passes that drop the comparison stars of abnormal scatter
    field_term: str                         # auto (quadratic for level C) | none | linear | quadratic
    min_frame_fraction: float               # comparison star: usable in this fraction of its segment's frames
    min_comparisons: int                    # fewer comparison stars on a frame → frame rejected
    best_aperture: bool = True              # best aperture radius per G bin (issue #36); false: main aperture only
    aperture_bins_g: tuple[float, ...] = (6.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0)   # edges of the G bins


@dataclass(frozen=True)
class DetectionSettings:
    min_points: int                         # valid measures per star and filter
    n_sigma_envelope: float                 # above the scatter–magnitude envelope by this many σ
    stetson_pair_max_dt_min: float          # Stetson J: pairs of measures less than this apart (minutes)
    require_independent_confirmation: bool  # other filter, several nights or high Stetson J
    lomb_scargle: bool                      # periodogram of the candidates (issue #24)
    ls_fap_max: float                       # period kept when its false-alarm probability is below
    vsx_match_radius_arcsec: float          # VSX cross-match (issue #24)


@dataclass(frozen=True)
class InjectionSettings:
    """Injection test (« varstar inject », issue #26): artificial variable stars added to copies of the frames."""

    seed: int                               # random draws (positions, periods, phases, photon noise)
    g_bins: tuple[float, ...]               # bins of G; the G of each star is drawn uniformly in its bin
    amplitudes: tuple[float, ...]           # peak-to-peak amplitudes (mag); 0: constant stars (false alarms)
    stars_per_cell: int                     # artificial stars per (bin of G, amplitude)
    period_min_days: float                  # periods drawn log-uniformly between these bounds
    period_max_days: float
    bp_rp: float                            # colour of the artificial stars (flux from the stars of this colour)


@dataclass(frozen=True)
class RuntimeSettings:
    processes: int
    log_level: str


TYPED_SECTIONS = {"paths": PathsSettings, "siril": SirilSettings, "inventory": InventorySettings,
                  "matching": MatchingSettings, "masters": MastersSettings, "masks": MasksSettings,
                  "qa": QASettings, "astrometry": AstrometrySettings, "quality": QualitySettings,
                  "catalog": CatalogSettings, "photometry": PhotometrySettings, "site": SiteSettings,
                  "differential": DifferentialSettings, "detection": DetectionSettings,
                  "injection": InjectionSettings, "runtime": RuntimeSettings}


@dataclass(frozen=True, eq=False)
class Settings:
    paths: PathsSettings
    siril: SirilSettings
    inventory: InventorySettings
    matching: MatchingSettings
    masters: MastersSettings
    masks: MasksSettings
    qa: QASettings
    astrometry: AstrometrySettings
    quality: QualitySettings
    catalog: CatalogSettings
    photometry: PhotometrySettings
    site: SiteSettings
    differential: DifferentialSettings
    detection: DetectionSettings
    injection: InjectionSettings
    runtime: RuntimeSettings
    raw: Mapping[str, Any]                  # the merged configuration, as read (never modified)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Settings":
        raw = copy.deepcopy(dict(data))
        missing = [s for s in TYPED_SECTIONS if not isinstance(raw.get(s), Mapping)]
        if missing:
            raise SettingsError(f"Configuration invalide : section(s) absente(s) {', '.join(missing)}")
        sections = {name: _section(name, sc, raw[name]) for name, sc in TYPED_SECTIONS.items()}
        return cls(**sections, raw=raw)

    def section(self, name: str) -> Any:
        """Raw content of a section (fingerprints, sections not typed yet)."""
        return copy.deepcopy(self.raw.get(name))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Settings) and self.raw == other.raw

    __hash__ = None  # type: ignore[assignment]


# --------------------------------------------------------------------------- conversion


def _section(name: str, cls: type, data: Mapping[str, Any]) -> Any:
    known = {f.name: f for f in fields(cls)}
    unknown = sorted(set(data) - set(known))
    if unknown:
        raise SettingsError(f"Configuration invalide : clé(s) inconnue(s) dans « {name} » : {', '.join(unknown)}")
    hints = typing.get_type_hints(cls)
    values = {}
    for key in known:
        if key not in data:
            raise SettingsError(f"Configuration invalide : {name}.{key} absent")
        if name == "matching" and key == "same_optical_setup":
            values[key] = tuple(optical_setup_periods(data[key]))
        elif name == "astrometry" and key == "whole_train_rotation_nights":
            values[key] = _night_answers(f"{name}.{key}", data[key])
        elif name == "astrometry" and key == "engine":
            values[key] = _engine(data[key])
        elif name == "quality" and key == "reject_on":
            values[key] = _reject_on(data[key])
        elif name == "photometry" and key in ("annulus_in", "annulus_out"):
            values[key] = _convert(f"{name}.{key}", data[key], hints[key])
            if key == "annulus_out" and values[key] <= values.get("annulus_in", 0):
                raise SettingsError("Configuration invalide : photometry.annulus_out doit dépasser "
                                    "photometry.annulus_in")
        elif name == "differential" and key == "field_term":
            values[key] = _field_term(data[key])
        elif name == "siril" and key == "python_init_guard":
            values[key] = _guard_mode(data[key])
        else:
            values[key] = _convert(f"{name}.{key}", data[key], hints[key])
    if name == "site":
        _check_site(values)
    if name == "differential":
        _check_differential(values)
    if name == "detection":
        _check_detection(values)
    if name == "quality":
        _check_quality(values)
    if name == "injection":
        _check_injection(values)
    return cls(**values)


def _check_site(v: dict[str, Any]) -> None:
    lat, lon = v["lat"], v["lon"]
    if (lat is None) != (lon is None):
        raise SettingsError("Configuration invalide : site.lat et site.lon vont ensemble (les deux ou aucun)")
    if lat is not None and not -90 <= lat <= 90:
        raise SettingsError(f"Configuration invalide : site.lat = {lat:g} hors de [−90, 90]")
    if lon is not None and not -180 <= lon <= 360:
        raise SettingsError(f"Configuration invalide : site.lon = {lon:g} hors de [−180, 360] (degrés, est positif)")


def _convert(where: str, value: Any, hint: Any) -> Any:
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(hint) if a is not type(None)]
        if value is None:
            return None
        return _convert(where, value, args[0])
    if origin is tuple:
        if value is None:
            return ()
        if not isinstance(value, (list, tuple)):
            raise SettingsError(f"Configuration invalide : {where} = {value!r} (liste attendue)")
        item = typing.get_args(hint)[0]
        return tuple(_convert(f"{where}[{i}]", v, item) for i, v in enumerate(value))
    if hint is bool:
        if not isinstance(value, bool):
            raise SettingsError(f"Configuration invalide : {where} = {value!r} (true ou false attendu)")
        return value
    if hint in (int, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SettingsError(f"Configuration invalide : {where} = {value!r} (nombre attendu)")
        if hint is int and float(value) != int(value):
            raise SettingsError(f"Configuration invalide : {where} = {value!r} (nombre entier attendu)")
        return hint(value)
    if hint is str:
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise SettingsError(f"Configuration invalide : {where} = {value!r} (texte attendu)")
        return str(value)
    raise TypeError(f"type de réglage non pris en charge : {hint}")   # pragma: no cover


FIELD_TERMS = ("auto", "none", "linear", "quadratic")


def _field_term(value: Any) -> str:
    if value is None or value is False:   # YAML: « none » unquoted stays a string, « null »/« no » do not
        return "none"
    if value not in FIELD_TERMS:
        raise SettingsError(f"Configuration invalide : differential.field_term = {value!r} "
                            f"(valeurs : {', '.join(FIELD_TERMS)})")
    return str(value)


def _check_quality(v: dict[str, Any]) -> None:
    if v["trail_neighbours"] < 1:
        raise SettingsError("Configuration invalide : quality.trail_neighbours doit valoir au moins 1 (la référence "
                            "d'une image est la médiane de ses voisines)")
    for key in ("trail_sigma", "trail_min_length_px"):
        if not v[key] > 0:
            raise SettingsError(f"Configuration invalide : quality.{key} doit être positif")
    for key in ("trail_margin_fwhm", "ellipticity_max_excess"):
        if v[key] < 0:
            raise SettingsError(f"Configuration invalide : quality.{key} doit être positif ou nul")


def _check_differential(v: dict[str, Any]) -> None:
    if v["ensemble_iterations"] < 1:
        raise SettingsError("Configuration invalide : differential.ensemble_iterations doit valoir au moins 1")
    if not 0 < v["min_frame_fraction"] <= 1:
        raise SettingsError(f"Configuration invalide : differential.min_frame_fraction = {v['min_frame_fraction']:g} "
                            "hors de ]0, 1]")
    if v["min_comparisons"] < 1:
        raise SettingsError("Configuration invalide : differential.min_comparisons doit valoir au moins 1")
    edges = v["aperture_bins_g"]
    if len(edges) < 2 or any(b <= a for a, b in zip(edges, edges[1:])):
        raise SettingsError("Configuration invalide : differential.aperture_bins_g doit donner au moins deux bornes "
                            "croissantes")


def _check_detection(v: dict[str, Any]) -> None:
    if v["min_points"] < 3:
        raise SettingsError("Configuration invalide : detection.min_points doit valoir au moins 3")
    for key in ("n_sigma_envelope", "stetson_pair_max_dt_min", "vsx_match_radius_arcsec"):
        if not v[key] > 0:
            raise SettingsError(f"Configuration invalide : detection.{key} = {v[key]:g} doit être positif")
    if not 0 < v["ls_fap_max"] < 1:
        raise SettingsError(f"Configuration invalide : detection.ls_fap_max = {v['ls_fap_max']:g} doit être entre 0 "
                            "et 1 (probabilité de fausse alarme, par exemple 0.01)")


def _check_injection(v: dict[str, Any]) -> None:
    edges = v["g_bins"]
    if len(edges) < 2 or any(b <= a for a, b in zip(edges, edges[1:])):
        raise SettingsError("Configuration invalide : injection.g_bins doit donner au moins deux bornes croissantes")
    if not v["amplitudes"] or any(a < 0 for a in v["amplitudes"]):
        raise SettingsError("Configuration invalide : injection.amplitudes doit lister des amplitudes positives ou "
                            "nulles (mag)")
    if v["stars_per_cell"] < 1:
        raise SettingsError("Configuration invalide : injection.stars_per_cell doit valoir au moins 1")
    if not 0 < v["period_min_days"] <= v["period_max_days"]:
        raise SettingsError("Configuration invalide : injection.period_min_days doit être positif et au plus égal à "
                            "injection.period_max_days")


ENGINES = ("internal",)


def _engine(value: Any) -> str:
    if value not in ENGINES:
        raise SettingsError(f"Configuration invalide : astrometry.engine = {value!r} (moteurs disponibles : "
                            f"{', '.join(ENGINES)} ; Siril et ASTAP ne sont pas branchés, voir DECISIONS D17)")
    return str(value)


REJECT_CRITERIA = ("fwhm", "stars", "background", "saturation", "elongation")


def _reject_on(value: Any) -> tuple[str, ...]:
    items = _convert("quality.reject_on", value, tuple[str, ...])
    bad = [v for v in items if v not in REJECT_CRITERIA]
    if bad:
        raise SettingsError(f"Configuration invalide : quality.reject_on : critère(s) inconnu(s) {', '.join(bad)} "
                            f"(critères : {', '.join(REJECT_CRITERIA)})")
    return tuple(dict.fromkeys(items))


def _night_answers(where: str, raw: Any) -> tuple[tuple[dt.date, bool], ...]:
    """``{2021-09-02: true, …}`` → ((date, answer), …), sorted by date."""
    if raw is None:
        return ()
    if not isinstance(raw, Mapping):
        raise SettingsError(f"Configuration invalide : {where} = {raw!r} (attendu {{AAAA-MM-JJ: true/false}})")
    out = []
    for night, answer in raw.items():
        try:
            d = _as_date(night)
        except ValueError:
            raise SettingsError(f"Configuration invalide : {where} : date invalide {night!r}") from None
        if not isinstance(answer, bool):
            raise SettingsError(f"Configuration invalide : {where}.{night} = {answer!r} (true ou false attendu)")
        out.append((d, answer))
    return tuple(sorted(out))


def _guard_mode(value: Any) -> str:
    if isinstance(value, bool):  # YAML 1.1 reads unquoted on/off as booleans
        return "on" if value else "off"
    return str(value)


def optical_setup_periods(raw: Any) -> list[tuple[dt.date, dt.date]]:
    """Parse matching.same_optical_setup into a list of inclusive (start, end) dates."""
    periods = []
    for item in raw or []:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise SettingsError(f"same_optical_setup : période invalide {item!r} (attendu [début, fin])")
        try:
            start, end = (_as_date(x) for x in item)
        except ValueError as exc:
            raise SettingsError(f"same_optical_setup : date invalide dans {item!r} ({exc})") from None
        if end < start:
            start, end = end, start
        periods.append((start, end))
    return periods


def _as_date(x: Any) -> dt.date:
    if isinstance(x, dt.datetime):
        return x.date()
    if isinstance(x, dt.date):
        return x
    return dt.date.fromisoformat(str(x))


def replace(settings: Settings, **sections: Mapping[str, Any]) -> Settings:
    """A copy with some keys changed, e.g. ``replace(cfg, qa={"pixel_step": 1})`` (checked again)."""
    raw = copy.deepcopy(dict(settings.raw))
    for name, values in sections.items():
        raw[name] = {**(raw.get(name) or {}), **values}
    return Settings.from_dict(raw)


__all__ = [c.__name__ for c in TYPED_SECTIONS.values()] + ["Settings", "SettingsError", "optical_setup_periods",
                                                            "replace"]
