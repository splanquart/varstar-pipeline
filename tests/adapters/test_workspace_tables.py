"""Workspace tables (Parquet): types, nulls, concatenation."""

import numpy as np

from varstar.adapters.workspace import Workspace


def test_write_read_and_concat(tmp_path):
    ws = Workspace(tmp_path)
    ws.write_table("t/a.parquet", {"id": np.array(["1", None], dtype=object), "flux": np.array([1.5, np.nan]),
                                   "n": np.array([3, 4]), "flag": np.array([True, False])})
    t = ws.read_table("t/a.parquet")
    assert list(t) == ["id", "flux", "n", "flag"]
    assert list(t["id"]) == ["1", None] and t["flux"][0] == 1.5 and np.isnan(t["flux"][1])
    assert t["n"].tolist() == [3, 4] and t["flag"].dtype == bool
    ws.write_table("t/b.parquet", {"id": np.array(["2"], dtype=object), "flux": np.array([2.0]),
                                   "n": np.array([5]), "flag": np.array([True])})
    assert ws.concat_tables(["t/a.parquet", "t/b.parquet"], "all.parquet") == 3
    assert ws.read_table("all.parquet")["id"].tolist() == ["1", None, "2"]
    assert ws.concat_tables([], "none.parquet") == 0
    assert ws.read_table("absent.parquet") is None and ws.exists("all.parquet")
