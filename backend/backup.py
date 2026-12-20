"""Backups of the admin database (users, history, hub, catalog, audit…), for SQLite and PostgreSQL.

    python -m backup create            make a backup now (into BACKUP_DIR)
    python -m backup list              show backups
    python -m backup verify FILE       check a backup is readable
    python -m backup restore FILE      SQLite only: put a backup back (the current file is kept as *.before-restore)

SQLite uses the online backup API, so it is safe while the app is running. PostgreSQL uses pg_dump (custom format;
restore with pg_restore). On Railway, ALSO enable the platform's automatic Postgres backups: this module is the
second line of defence and what the desktop app uses.
"""
import glob
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import List, Optional
from urllib.parse import unquote, urlparse

logger = logging.getLogger(__name__)
PREFIX = "vela-admin-"


class BackupError(Exception):
    pass


def _url() -> str:
    return os.getenv("ADMIN_DB_URL", "sqlite:///./admin.db")


def _sqlite_path(url: str) -> str:
    return os.path.abspath(url.split("sqlite:///", 1)[1]) if url.startswith("sqlite:///") else ""


def backup_dir() -> str:
    d = os.getenv("BACKUP_DIR")
    if not d:
        p = _sqlite_path(_url())
        d = os.path.join(os.path.dirname(p), "backups") if p else os.path.abspath("./backups")
    os.makedirs(d, exist_ok=True)
    return d


def keep_count() -> int:
    try:
        return max(1, int(os.getenv("BACKUP_KEEP", "7")))
    except ValueError:
        return 7


def verify(path: str) -> dict:
    """Open a backup and check it. Returns {"ok", "tables", "kind"}; raises BackupError if unreadable."""
    if not os.path.isfile(path):
        raise BackupError(f"No such file: {path}")
    if path.endswith(".sqlite"):
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupError("The backup file is damaged (integrity check failed).")
                n = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            finally:
                con.close()
        except sqlite3.DatabaseError as exc:
            raise BackupError(f"The backup file cannot be read: {exc}")
        if n == 0:
            raise BackupError("The backup contains no tables.")
        return {"ok": True, "tables": n, "kind": "sqlite"}
    if path.endswith(".dump"):
        if not shutil.which("pg_restore"):
            return {"ok": True, "tables": None, "kind": "postgres", "note": "pg_restore not installed here; not inspected"}
        r = subprocess.run(["pg_restore", "--list", path], capture_output=True, text=True)
        if r.returncode != 0:
            raise BackupError(f"The backup file cannot be read: {r.stderr[-200:]}")
        return {"ok": True, "tables": sum(1 for l in r.stdout.splitlines() if " TABLE " in l), "kind": "postgres"}
    raise BackupError("Unknown backup type (expected .sqlite or .dump).")


def create(dest_dir: Optional[str] = None) -> str:
    """Make a verified backup; returns its path. Older backups beyond BACKUP_KEEP are removed."""
    url, dest_dir = _url(), dest_dir or backup_dir()
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    if url.startswith("sqlite"):
        src = _sqlite_path(url)
        if not os.path.isfile(src):
            raise BackupError(f"Database file not found: {src}")
        out = os.path.join(dest_dir, f"{PREFIX}{stamp}.sqlite")
        tmp = out + ".part"
        s = sqlite3.connect(src, timeout=30)
        d = sqlite3.connect(tmp)
        try:
            s.backup(d)                                   # consistent snapshot even while the app writes
        finally:
            d.close(); s.close()
        os.replace(tmp, out)
    elif url.startswith("postgres"):
        if not shutil.which("pg_dump"):
            raise BackupError("pg_dump is not installed on this machine, so a Postgres backup cannot be made here. "
                              "Use your host's automatic backups (Railway: enable them on the Postgres service).")
        u = urlparse(url.replace("+psycopg2", "").replace("+psycopg", "").replace("+asyncpg", ""))
        out = os.path.join(dest_dir, f"{PREFIX}{stamp}.dump")
        env = dict(os.environ, PGPASSWORD=unquote(u.password or ""))
        cmd = ["pg_dump", "--format=custom", "--no-owner", "-h", u.hostname or "localhost", "-p", str(u.port or 5432),
               "-U", unquote(u.username or "postgres"), "-f", out + ".part", u.path.lstrip("/")]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            if os.path.exists(out + ".part"):
                os.remove(out + ".part")
            raise BackupError(f"pg_dump failed: {r.stderr.strip()[-300:]}")
        os.replace(out + ".part", out)
    else:
        raise BackupError("Unsupported database type for backups.")
    verify(out)                                           # a backup nobody can read is not a backup
    rotate(dest_dir)
    logger.info("Backup written: %s", out)
    return out


def list_backups(dest_dir: Optional[str] = None) -> List[dict]:
    d = dest_dir or backup_dir()
    files = sorted(glob.glob(os.path.join(d, PREFIX + "*.sqlite")) + glob.glob(os.path.join(d, PREFIX + "*.dump")), reverse=True)
    return [{"file": f, "name": os.path.basename(f), "bytes": os.path.getsize(f),
             "created": datetime.utcfromtimestamp(os.path.getmtime(f)).isoformat() + "Z"} for f in files]


def rotate(dest_dir: Optional[str] = None, keep: Optional[int] = None) -> List[str]:
    removed = []
    for b in list_backups(dest_dir)[keep or keep_count():]:
        os.remove(b["file"])
        removed.append(b["name"])
    return removed


def restore_sqlite(backup_file: str, target: Optional[str] = None) -> str:
    """Put a SQLite backup back. Stop the app first. The file being replaced is kept next to it."""
    verify(backup_file)
    target = target or _sqlite_path(_url())
    if not target:
        raise BackupError("Restore from the command line is for SQLite. For Postgres use pg_restore.")
    if os.path.exists(target):
        shutil.copy2(target, target + ".before-restore")
    for ext in ("-wal", "-shm"):
        if os.path.exists(target + ext):
            os.remove(target + ext)
    shutil.copy2(backup_file, target)
    verify(target if target.endswith(".sqlite") else backup_file)
    return target


# ── daily backups (desktop app) ───────────────────────────────────────────────

def _loop(interval_s: int):
    while True:
        try:
            existing = list_backups()
            newest = existing[0]["created"] if existing else None
            due = True
            if newest:
                age = (datetime.utcnow() - datetime.fromisoformat(newest.rstrip("Z"))).total_seconds()
                due = age >= interval_s
            if due:
                create()
        except Exception as exc:
            logger.warning("Scheduled backup failed: %s", exc)
        time.sleep(3600)


def start_daily_backups(interval_s: int = 86400) -> None:
    """Background thread: backs up when the newest backup is older than a day. Checked hourly."""
    threading.Thread(target=_loop, args=(interval_s,), name="vela-daily-backup", daemon=True).start()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    try:
        if cmd == "create":
            print(create())
        elif cmd == "list":
            for b in list_backups():
                print(f"{b['created']}  {b['bytes']:>12,}  {b['name']}")
        elif cmd == "verify" and len(sys.argv) > 2:
            print(verify(sys.argv[2]))
        elif cmd == "restore" and len(sys.argv) > 2:
            print("restored to", restore_sqlite(sys.argv[2]))
        else:
            print(__doc__)
    except BackupError as exc:
        print("ERROR:", exc)
        sys.exit(1)
