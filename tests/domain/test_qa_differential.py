"""Check D1: frames rejected by the differential photometry (zero point drop, too few comparison stars)."""

from varstar.domain.qa.differential import differential_checks, rejected_rows


def frame(name, group="g1", status="ok", reason="", raw=None):
    return {"frame": f"/cal/{name}", "raw": raw, "group": group, "status": status, "reason": reason, "zp": 0.1}


def test_no_rejection_no_item():
    assert differential_checks([frame("a"), frame("b")], {"g1": "sept06 / H"}) == []


def test_warning_with_reasons_and_files():
    frames = [frame("a", raw="/raw/a.fits"),
              frame("b", status="rejected", reason="point zéro 1.00 mag sous la meilleure image", raw="/raw/b.fits"),
              frame("c", status="rejected", reason="3 étoile(s) de comparaison, moins que …")]
    (item,) = differential_checks(frames, {"g1": "sept06 / H"})
    assert item.check == "D1" and item.severity == "warning"
    assert item.message == ("sept06 / H : 2/3 image(s) rejetée(s) par la photométrie différentielle — chute du "
                            "point zéro (1) ; trop peu de comparaisons (1)")
    assert item.files == ["/cal/c", "/raw/b.fits"] and item.data["criteria"] == {"zp_drop": 1, "few": 1}
    assert "nuages" in item.impact and "CLOUDCVR" in item.advice
    rows = rejected_rows(frames, {"g1": "sept06 / H"})
    assert [r["raw"] for r in rows] == ["/cal/c", "/raw/b.fits"] and rows[0]["label"] == "sept06 / H"


def test_error_when_the_whole_group_is_rejected():
    frames = [frame("a", group="g2", status="rejected", reason="1 étoile(s) de comparaison")]
    (item,) = differential_checks(frames, {})
    assert item.severity == "error" and item.message.startswith("g2 : 1/1 image(s)")
