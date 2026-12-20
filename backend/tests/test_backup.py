import os
import sqlite3

import pytest

import backup


@pytest.fixture
def live(tmp_path, monkeypatch):
    db = tmp_path / "admin.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE goals (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO goals (name) VALUES ('Monthly revenue')")
    con.commit(); con.close()
    monkeypatch.setenv("ADMIN_DB_URL", f"sqlite:///{db}")
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "bk"))
    return db


def test_backup_is_readable_and_restore_brings_data_back(live, tmp_path):
    path = backup.create()
    assert path.endswith(".sqlite") and backup.verify(path)["tables"] == 1
    con = sqlite3.connect(live); con.execute("DELETE FROM goals"); con.commit(); con.close()   # disaster
    backup.restore_sqlite(path)
    con = sqlite3.connect(live)
    assert con.execute("SELECT name FROM goals").fetchone()[0] == "Monthly revenue"
    con.close()
    assert os.path.exists(str(live) + ".before-restore")            # the pre-restore file is kept


def test_rotation_keeps_the_newest(live, monkeypatch):
    monkeypatch.setenv("BACKUP_KEEP", "2")
    d = backup.backup_dir()
    for stamp in ("20260101-000000", "20260102-000000", "20260103-000000"):
        p = os.path.join(d, f"{backup.PREFIX}{stamp}.sqlite")
        sqlite3.connect(p).execute("CREATE TABLE t (a)").connection.close()
        os.utime(p, (int(stamp[:8]), int(stamp[:8])))
    assert len(backup.rotate()) == 1 and len(backup.list_backups()) == 2


def test_damaged_and_unknown_files_are_rejected(tmp_path):
    bad = tmp_path / "x.sqlite"; bad.write_bytes(b"this is not a database" * 50)
    with pytest.raises(backup.BackupError):
        backup.verify(str(bad))
    with pytest.raises(backup.BackupError):
        backup.verify(str(tmp_path / "nope.sqlite"))
    other = tmp_path / "x.zip"; other.write_bytes(b"1")
    with pytest.raises(backup.BackupError):
        backup.verify(str(other))


def test_restore_refuses_a_bad_backup_and_leaves_live_data_alone(live, tmp_path):
    bad = tmp_path / "bad.sqlite"; bad.write_bytes(b"garbage" * 100)
    with pytest.raises(backup.BackupError):
        backup.restore_sqlite(str(bad))
    assert sqlite3.connect(live).execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 1


@pytest.mark.skipif(not os.getenv("TEST_PG_URL"), reason="TEST_PG_URL not set")
def test_postgres_backup_roundtrip(tmp_path, monkeypatch):
    import shutil
    if not shutil.which("pg_dump"):
        pytest.skip("pg_dump not installed")
    monkeypatch.setenv("ADMIN_DB_URL", os.environ["TEST_PG_URL"])
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    path = backup.create()
    assert path.endswith(".dump") and backup.verify(path)["ok"]
