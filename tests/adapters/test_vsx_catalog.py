"""Known variables: VizieR ASU answers, cache, fallback between servers, local CSV (network faked, except under the
« network » marker)."""

import json

import numpy as np
import pytest
import requests

from varstar.adapters.vsx_catalog import (CsvVariableCatalog, VizierVsxCatalog, parse_asu_tsv, parse_csv,
                                          rows_to_csv)
from varstar.domain.calibration import PipelineError

HEAD = ("#\n#   VizieR Astronomical Server vizier.cfa.harvard.edu\n#INFO\tservice_protocol=ASU\n"
        "#RESOURCE=yCat_102027\n#Table\tB_vsx_vsx:\n#Name: B/vsx/vsx\n")
COLUMNS = "OID\tName\tRAJ2000\tDEJ2000\tType\tmax\tn_max\tf_min\tmin\tn_min\tPeriod"
ROWS = [" 2966756\tGaia DR3 177282162487602816   \t 60.44000\t 36.11000\tRS      \t 12.040\tG   \t \t 12.210\tG  \t",
        " 1616078\tZTF J041045.55+361949.1       \t 60.50000\t 36.10000\tEW      \t 13.268\tr   \tY\t  0.314\tr  \t"
        "     0.351917000000",
        " 7\tFar away\t 62.00000\t 36.10000\tL\t 9.0\tV\t \t 9.5\tV\t"]


def asu(rows=ROWS) -> str:
    """A VizieR ASU tab-separated answer, as the Harvard mirror writes it (05/12/2026)."""
    if not rows:
        return HEAD
    return HEAD + "\n" + COLUMNS + "\n \t \t\tdeg\tdeg\t \tmag\t \t \tmag\t \td\n" + "-" * 40 + "\n" + "\n".join(rows) + "\n"


def test_parse_asu_answers():
    rows = parse_asu_tsv(asu())
    assert [r["vsx_name"] for r in rows] == ["Gaia DR3 177282162487602816", "ZTF J041045.55+361949.1", "Far away"]
    assert rows[1]["vsx_min_is_amplitude"] == "true" and rows[0]["vsx_min_is_amplitude"] == "false"
    assert rows[1]["vsx_period"] == "0.351917000000" and rows[0]["vsx_band"] == "G"
    assert parse_asu_tsv(asu([])) == []                                          # empty cone
    with pytest.raises(ValueError, match="erreur VizieR : Table or Catalog not found"):
        parse_asu_tsv(HEAD + "#INFO\tError=Table or Catalog not found: B/vsx/vsxXX\t\n")
    with pytest.raises(ValueError, match="page de maintenance"):
        parse_asu_tsv("<html><body>Maintenance</body></html>")
    with pytest.raises(ValueError, match="colonnes VizieR manquantes : Name"):
        parse_asu_tsv(asu().replace("\tName\t", "\tNom\t"))
    with pytest.raises(ValueError, match="ligne VizieR illisible"):
        parse_asu_tsv(asu([" 1\tx"]))


def test_csv_round_trip_and_local_file(tmp_path):
    text = rows_to_csv(parse_asu_tsv(asu()))
    v = parse_csv(text)
    assert v.n == 3 and np.allclose(v.amplitude(), [0.17, 0.314, 0.5], equal_nan=True)
    with pytest.raises(ValueError, match="colonnes attendues : vsx_name"):
        parse_csv("ra,dec\n1,2\n")
    path = tmp_path / "vsx.csv"
    path.write_text(text, encoding="utf-8")
    cat = CsvVariableCatalog(path)
    st = cat.cone(60.44, 36.11, 0.3)
    assert st.name == ("Gaia DR3 177282162487602816", "ZTF J041045.55+361949.1") and st.source == "fichier vsx.csv"
    with pytest.raises(PipelineError, match="variables connues .* illisible"):
        CsvVariableCatalog(tmp_path / "missing.csv").cone(60.44, 36.11, 0.3)


def test_downloads_once_then_uses_the_cache(tmp_path):
    calls = []

    def fetch(url, ra, dec, radius):
        calls.append((url, ra, dec, radius))
        return asu()

    cat = VizierVsxCatalog(tmp_path / "catalogs", ["https://vizier.example"], fetch=fetch)
    st = cat.cone(60.44, 36.11, 0.3)
    assert st.n == 2 and st.source == "VSX (vizier.example)" and calls[0][3] == pytest.approx(0.4)
    meta = json.loads(next((tmp_path / "catalogs").glob("vsx_*.json")).read_text())
    assert meta["service"] == "vizier.example" and meta["table"] == "B/vsx/vsx"
    again = VizierVsxCatalog(tmp_path / "catalogs", ["https://vizier.example"], fetch=fetch)
    st2 = again.cone(60.45, 36.11, 0.2)
    assert len(calls) == 1 and st2.source.startswith("VSX (cache du ") and st2.n == 2
    again.cone(60.44, 36.11, 2.0)                                    # larger: downloaded again
    assert len(calls) == 2
    assert cat.describe() == "VSX (VizieR B/vsx/vsx)"


def test_falls_back_and_explains_failures(tmp_path):
    def http_error(code):
        resp = requests.Response()
        resp.status_code = code
        return requests.HTTPError(f"{code}", response=resp)

    answers = {"https://notfound": http_error(404), "https://slow": requests.ReadTimeout("slow"),
               "https://down": requests.ConnectionError("down"), "https://html": "<html>maintenance</html>",
               "https://ok": asu()}

    def fetch(url, ra, dec, radius):
        a = answers[url]
        if isinstance(a, Exception):
            raise a
        return a

    order = ["https://notfound", "https://slow", "https://down", "https://html"]
    cat = VizierVsxCatalog(tmp_path, order + ["https://ok"], timeout_s=30, fetch=fetch)
    assert "ok" in cat.cone(60.44, 36.11, 0.3).source
    with pytest.raises(PipelineError) as exc:
        VizierVsxCatalog(tmp_path / "other", order, timeout_s=30, fetch=fetch).cone(60.44, 36.11, 0.3)
    msg = str(exc.value)
    for part in ("notfound : erreur HTTP 404", "slow : pas de réponse en 30 s", "down : injoignable",
                 "html : réponse inattendue", "catalog.vsx_source"):
        assert part in msg, part
    with pytest.raises(PipelineError, match="aucun serveur configuré"):
        VizierVsxCatalog(tmp_path / "none", [], fetch=fetch).cone(60.44, 36.11, 0.3)


def test_broken_cache_entries_are_skipped(tmp_path, caplog):
    cache = tmp_path / "catalogs"
    cache.mkdir()
    (cache / "vsx_bad.json").write_text("{not json", encoding="utf-8")
    (cache / "vsx_nocsv.json").write_text(json.dumps({"version": 1, "ra": 60.44, "dec": 36.11, "radius_deg": 5}),
                                          encoding="utf-8")
    (cache / "vsx_nan.json").write_text(json.dumps({"version": 1, "ra": "nan", "dec": 36.11, "radius_deg": 5}),
                                        encoding="utf-8")
    (cache / "vsx_keys.json").write_text(json.dumps({"version": 1, "ra": 60.44}), encoding="utf-8")
    calls = []
    cat = VizierVsxCatalog(cache, ["https://ok"], fetch=lambda *a: calls.append(a) or asu())
    assert cat.cone(60.44, 36.11, 0.3).n == 2 and len(calls) == 1
    assert "vsx_bad.json illisible" in caplog.text and "vsx_nocsv.csv illisible" in caplog.text


def test_cache_write_failure_keeps_the_list(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    cat = VizierVsxCatalog(blocker / "catalogs", ["https://ok"], fetch=lambda *a: asu())
    assert cat.cone(60.44, 36.11, 0.3).n == 2 and "écriture impossible" in caplog.text


def test_http_query(monkeypatch, tmp_path):
    seen = {}

    class Answer:
        text = asu()

        def raise_for_status(self):
            pass

    def get(url, params, timeout, headers):
        seen.update(url=url, params=params, timeout=timeout, headers=headers)
        return Answer()

    monkeypatch.setattr(requests, "get", get)
    st = VizierVsxCatalog(tmp_path, ["https://vizier.example/"], timeout_s=12).cone(60.44, 36.11, 0.3)
    assert st.n == 2 and seen["url"] == "https://vizier.example/viz-bin/asu-tsv" and seen["timeout"] == 12
    assert seen["params"]["-source"] == "B/vsx/vsx" and seen["params"]["-out.max"] == "unlimited"
    assert seen["params"]["-c"] == "60.440000 +36.110000" and seen["headers"]["User-Agent"] == "varstar-pipeline"


@pytest.mark.network
def test_real_vizier(tmp_path):
    """The real servers of the default configuration (05/12/2026: Strasbourg 404, Harvard answers)."""
    from varstar.adapters.config_loader import load_settings
    urls = load_settings().catalog.vsx_urls
    st = VizierVsxCatalog(tmp_path, urls).cone(60.43, 36.115, 0.5)
    assert st.n > 50 and any(n.startswith("Gaia DR3 ") for n in st.name)
    assert np.isfinite(st.amplitude()).mean() > 0.9
