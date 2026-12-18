import sqlite3


def test_real_profile_roundtrips_through_snapshot_and_drift(tmp_path):
    db = tmp_path / "d.db"
    con = sqlite3.connect(db)
    con.execute("create table t (id integer, amount real, note text)")
    con.executemany("insert into t values (?,?,?)", [(i, i * 1.5, None if i % 2 else "x") for i in range(1, 21)])
    con.commit(); con.close()
    from profiler import profile_table
    from routers.data_quality import normalize_profile, _drift_alerts

    raw = profile_table(f"sqlite:///{db}", "t", True)
    snap = normalize_profile(raw)
    assert snap["row_count"] == 20
    assert isinstance(snap["columns"], list) and {c["name"] for c in snap["columns"]} == {"id", "amount", "note"}
    note = next(c for c in snap["columns"] if c["name"] == "note")
    assert 0.4 <= note["null_pct"] <= 0.6                       # fraction, not percent
    assert normalize_profile(snap) == snap                      # idempotent for stored snapshots

    # second snapshot after the data changed: drift runs without error and notices the rows
    con = sqlite3.connect(db)
    con.executemany("insert into t values (?,?,?)", [(i, 1.0, "y") for i in range(100, 140)])
    con.commit(); con.close()
    snap2 = normalize_profile(profile_table(f"sqlite:///{db}", "t", True))
    kinds = {a["type"] for a in _drift_alerts(snap, snap2)}
    assert "row_count" in kinds
