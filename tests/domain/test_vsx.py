"""Known variables (VSX): names, amplitudes, matching to the catalogue, coherence check (issue #24)."""

import math

import numpy as np
import pytest

from varstar.domain.vsx import (BELOW, DETECTED, KNOWN, MATCH_GAIA, MATCH_POSITION, NEW, NOT_MEASURED, TOO_FEW,
                                UNCHECKED, UNCONFIRMED_OUT, KnownVariable, StarDetection, VsxStars, by_star,
                                gaia_dr3_id, identification_text, identify, known_variable_rows, match_vsx, vsx_rows)


def entry(name, ra, dec, **kw):
    row = {"vsx_oid": kw.pop("oid", "1"), "vsx_name": name, "ra": ra, "dec": dec, "vsx_type": kw.pop("type", "EW"),
           "vsx_max": kw.pop("max", 12.0), "vsx_band": kw.pop("band", "V"), "vsx_min": kw.pop("min", 12.3),
           "vsx_min_band": kw.pop("min_band", "V"), "vsx_min_is_amplitude": kw.pop("amp", "false"),
           "vsx_period": kw.pop("period", 0.4)}
    assert not kw
    return row


def test_gaia_names():
    assert gaia_dr3_id("Gaia DR3 219282377095134336") == "219282377095134336"
    assert gaia_dr3_id("  Gaia  DR3 42 ") == "42"
    assert gaia_dr3_id("Gaia DR2 42") is None and gaia_dr3_id("ASASSN-V J035934.51+351618.8") is None


def test_amplitudes():
    v = VsxStars.from_rows([
        entry("a", 60, 36, max=12.0, min=12.3),                                   # min − max, same band
        entry("b", 60, 36, max=13.9, min=0.4, amp="true", min_band="CV"),          # min is an amplitude
        entry("c", 60, 36, max=12.0, min=12.5, min_band="R"),                      # other band: unknown
        entry("d", 60, 36, max=12.0, min="", min_band=""),                          # no minimum
        entry("e", 60, 36, max=12.0, min=12.2, min_band=""),                        # min without band: same
        entry("f", "", 36),                                                         # no position: dropped
    ])
    assert v.n == 5 and v.name == ("a", "b", "c", "d", "e")
    assert np.allclose(v.amplitude(), [0.3, 0.4, np.nan, np.nan, 0.2], equal_nan=True)
    assert v.min_is_amplitude.tolist() == [False, True, False, False, False]
    assert v.select(np.array([1])).name == ("b",)


def test_match_by_gaia_id_never_by_a_neighbour():
    ids = ["100", "200", "300"]
    ra = np.array([60.0, 60.0 + 3 / 3600, 61.0])
    dec = np.array([36.0, 36.0, 36.0])
    v = VsxStars.from_rows([
        entry("Gaia DR3 200", 60.0, 36.0),                  # on star 100, but named after star 200 → 200
        entry("Gaia DR3 999", 60.0, 36.0),                  # Gaia star not in the catalogue: unmatched
        entry("NSV 1", 61.0 + 2 / 3600, 36.0),              # by position, 1.6″ from 300
        entry("NSV 2", 62.0, 36.0),                         # too far
    ])
    m = match_vsx(v, ids, ra, dec, 7.0)
    assert m.source_id.tolist() == ["200", "", "300", ""]
    assert m.method.tolist() == [MATCH_GAIA, "", MATCH_POSITION, ""]
    assert m.sep_arcsec[0] == pytest.approx(3 * math.cos(math.radians(36)), abs=0.01)
    assert m.count(MATCH_GAIA) == 1 and m.count(MATCH_POSITION) == 1
    # Empty catalogue: nothing matched.
    assert match_vsx(v, [], np.empty(0), np.empty(0), 7.0).source_id.tolist() == ["", "", "", ""]
    rows = vsx_rows(v, m)
    assert [r["vsx_name"] for r in rows] == ["Gaia DR3 200", "NSV 1", "Gaia DR3 999", "NSV 2"]
    assert rows[0]["match"] == MATCH_GAIA and rows[2]["source_id"] is None and rows[0]["vsx_amplitude"] == 0.3


def known(sid="1000", **kw):
    row = {"source_id": sid, "vsx_name": kw.pop("name", "V1"), "vsx_oid": "7", "vsx_type": kw.pop("type", "EW"),
           "vsx_max": 11.0, "vsx_band": "V", "vsx_amplitude": kw.pop("amp", 0.3), "vsx_period": kw.pop("period", 0.4),
           "match": kw.pop("match", MATCH_GAIA), "sep_arcsec": kw.pop("sep", 0.1)}
    assert not kw
    return KnownVariable.of(row)


def test_known_variable_labels_and_one_entry_per_star():
    k = known()
    assert k.label() == "V1 (EW, P = 0,4 j, ampl. 0,3 V)"
    assert known(amp="", period="", type="").label() == "V1 (type inconnu)"
    a = known("1", name="by position", match=MATCH_POSITION, sep=1.0)
    b = known("1", name="by id", match=MATCH_GAIA, sep=5.0)
    c = known("", name="unmatched")
    assert by_star([a, b, c]) == {"1": b}
    assert identify(["1", "2"], {"1": b}, True) == [KNOWN, NEW]
    assert identify(["1", "2"], {"1": b}, False) == [KNOWN, UNCHECKED]
    assert identification_text(KNOWN, b).startswith("variable connue VSX : by id")
    assert "nouvelle" in identification_text(NEW, None) and "non consulté" in identification_text(UNCHECKED, None)


def det(band="H", status="", excess=1.0, threshold=0.1, n=30):
    return StarDetection(band, n, status, excess, threshold, 11.0)


def test_coherence_outcomes_and_reasons():
    ks = [known("1", name="A detected"), known("2", name="B not measured"), known("3", name="C too few"),
          known("4", name="D unconfirmed"), known("5", name="E small", amp=0.03),
          known("6", name="F long period", period=200.0), known("7", name="G flagged"),
          known("8", name="H missed"), known("9", name="I unknown amplitude", amp="", period="")]
    dets = {"1": [det(status="to_confirm", excess=8.0), det("S", excess=2.0)],
            "3": [],
            "4": [det(status="unconfirmed", excess=6.0)],
            "5": [det(), det("S", threshold=0.08)],
            "6": [det()], "7": [det()], "8": [det()], "9": [det()]}
    measures = {"1": (60, 60), "3": (60, 5), "4": (60, 60), "5": (60, 60), "6": (60, 60), "7": (60, 20),
                "8": (60, 60), "9": (60, 60)}
    rows = {r["vsx_name"]: r for r in known_variable_rows(ks, dets, measures, 0.5, 10)}
    assert rows["A detected"]["outcome"] == DETECTED and rows["A detected"]["status"] == "to_confirm"
    assert rows["A detected"]["reason"] == "ressort (à confirmer, H 8.0 σ)" and rows["A detected"]["expected"]
    assert rows["B not measured"]["outcome"] == NOT_MEASURED and rows["B not measured"]["n_measures"] == 0
    assert rows["C too few"]["outcome"] == TOO_FEW and "92 % des mesures écartées" in rows["C too few"]["reason"]
    assert rows["D unconfirmed"]["outcome"] == UNCONFIRMED_OUT and "sans confirmation" in rows["D unconfirmed"]["reason"]
    small = rows["E small"]
    assert small["outcome"] == BELOW and small["expected"] is False and small["threshold_mag"] == 0.08
    assert small["reason"] == "amplitude VSX 0,03 mag (V) sous le seuil de détection (0,08 mag à sa magnitude)"
    long = rows["F long period"]
    assert long["expected"] is False and "période VSX 200 j plus longue que la durée couverte (0,5 j)" in long["reason"]
    assert rows["G flagged"]["reason"] == "67 % des mesures écartées par leurs marqueurs"
    assert rows["H missed"]["expected"] and "à examiner" in rows["H missed"]["reason"]
    assert rows["I unknown amplitude"]["expected"] is None and rows["I unknown amplitude"]["reason"] == \
        "amplitude VSX inconnue"
    # Detected first, then the expected ones; unmatched entries are left out.
    order = [r["vsx_name"] for r in known_variable_rows(ks + [known("", name="Z")], dets, measures, 0.5, 10)]
    assert order[0] == "A detected" and order[1] == "D unconfirmed" and "Z" not in order
    assert order[-1] == "B not measured"


def test_long_period_without_amplitude_is_not_expected():
    rows = known_variable_rows([known("1", amp="", period=50.0)], {"1": [det()]}, {"1": (30, 30)}, 0.1, 10)
    assert rows[0]["expected"] is False and "amplitude VSX inconnue" in rows[0]["reason"]


def test_no_vsx_period_is_expected_unknown():
    """Irregular or untyped variables: their VSX amplitude is measured over years, not over one night."""
    ks = [known("1", name="L big", type="L", amp=0.5, period=""), known("2", name="L small", type="L", amp=0.02,
                                                                      period=""),
          known("3", name="EW big", amp=0.5), known("4", name="L detected", type="L", amp=0.5, period="")]
    dets = {"1": [det()], "2": [det()], "3": [det()], "4": [det(status="candidate", excess=9.0)]}
    measures = {s: (60, 60) for s in dets}
    rows = known_variable_rows(ks, dets, measures, 0.5, 10)
    by = {r["vsx_name"]: r for r in rows}
    assert by["L big"]["expected"] is None and by["L big"]["outcome"] == BELOW
    assert by["L big"]["reason"].startswith("période VSX inconnue : amplitude VSX mesurée sur une durée inconnue")
    assert "à examiner" not in by["L big"]["reason"]
    assert by["L small"]["expected"] is False and "sous le seuil" in by["L small"]["reason"]
    assert "période VSX inconnue" not in by["L small"]["reason"]
    assert by["EW big"]["expected"] is True and "à examiner" in by["EW big"]["reason"]
    assert by["L detected"]["outcome"] == DETECTED and by["L detected"]["expected"] is None
    # Among those below: expected first, then unknown, then not expected.
    assert [r["vsx_name"] for r in rows] == ["L detected", "EW big", "L big", "L small"]
