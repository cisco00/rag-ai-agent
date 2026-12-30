"""
file_backup.py: off-server copy of each organization's uploaded-data file (S3-compatible: Backblaze B2,
Cloudflare R2, AWS S3, MinIO).

Uploads live in one SQLite file per organization on the server's disk. A Railway redeploy without a
Volume wipes that disk, so after every upload (and once a day) the file is copied to a bucket, compressed
and encrypted with ENCRYPTION_KEY. If a file is missing when someone queries, it is restored from there.

Configured by server variables (not per organization):
  BACKUP_S3_BUCKET, BACKUP_S3_KEY_ID, BACKUP_S3_SECRET        required
  BACKUP_S3_ENDPOINT   e.g. https://s3.us-west-004.backblazeb2.com
  BACKUP_S3_REGION     e.g. us-west-004
  BACKUP_S3_PREFIX     default "vela-files/"
  BACKUP_MAX_MB        files bigger than this are skipped (default 100)
"""
import glob
import gzip
import hashlib
import logging
import os
import re
import sqlite3
import tempfile
import time
from typing import Optional

logger = logging.getLogger(__name__)

_status = {"last_ok": None, "last_error": None, "files": {}}


def _cfg() -> dict:
    return {
        "bucket": os.getenv("BACKUP_S3_BUCKET", "").strip(),
        "key_id": os.getenv("BACKUP_S3_KEY_ID", "").strip(),
        "secret": os.getenv("BACKUP_S3_SECRET", "").strip(),
        "endpoint": os.getenv("BACKUP_S3_ENDPOINT", "").strip() or None,
        "region": os.getenv("BACKUP_S3_REGION", "").strip() or "us-east-1",
        "prefix": os.getenv("BACKUP_S3_PREFIX", "vela-files/"),
        "max_mb": float(os.getenv("BACKUP_MAX_MB", "100")),
    }


def enabled() -> bool:
    c = _cfg()
    if not (c["bucket"] and c["key_id"] and c["secret"]):
        return False
    if not os.getenv("ENCRYPTION_KEY"):
        # a random per-run key would make every backup unreadable after a restart
        logger.warning("File backup is off: set ENCRYPTION_KEY so backups can be decrypted later.")
        return False
    return True


def _client():
    import boto3
    from botocore.config import Config
    c = _cfg()
    opts = dict(signature_version="s3v4", retries={"max_attempts": 3}, connect_timeout=10, read_timeout=60)
    try:
        # boto3 >= 1.36 adds checksum headers that Backblaze B2, R2 and MinIO reject; only send when required
        cfg = Config(request_checksum_calculation="when_required",
                     response_checksum_validation="when_required", **opts)
    except TypeError:          # older botocore doesn't know these options (and doesn't send the headers)
        cfg = Config(**opts)
    kw = dict(aws_access_key_id=c["key_id"], aws_secret_access_key=c["secret"], region_name=c["region"], config=cfg)
    if c["endpoint"]:
        kw["endpoint_url"] = c["endpoint"]
    return boto3.client("s3", **kw)


def _fernet():
    from cryptography.fernet import Fernet
    from config import get_security_config
    return Fernet(get_security_config().encryption_key.encode())


def _describe(e: Exception) -> str:
    """Short, secret-free description of a storage error (provider code + message)."""
    resp = getattr(e, "response", None) or {}
    err = resp.get("Error", {}) if isinstance(resp, dict) else {}
    if err.get("Code"):
        return f"{err['Code']}: {str(err.get('Message', ''))[:140]}"
    return f"{type(e).__name__}: {str(e)[:140]}"


def missing_settings() -> list:
    c = _cfg()
    out = [n for n, v in (("BACKUP_S3_BUCKET", c["bucket"]), ("BACKUP_S3_KEY_ID", c["key_id"]),
                          ("BACKUP_S3_SECRET", c["secret"])) if not v]
    if not os.getenv("ENCRYPTION_KEY"):
        out.append("ENCRYPTION_KEY")
    return out


def diagnose(client=None) -> dict:
    """Try a tiny write, read and delete in the bucket and say in plain words what is wrong, if anything."""
    miss = missing_settings()
    if miss:
        return {"ok": False, "problem": "These variables are not set on the server: " + ", ".join(miss) + "."}
    c = _cfg()
    key = f"{c['prefix']}connection-test.txt"
    try:
        cl = client or _client()
        cl.put_object(Bucket=c["bucket"], Key=key, Body=b"ok")
        cl.get_object(Bucket=c["bucket"], Key=key)["Body"].read()
        cl.delete_object(Bucket=c["bucket"], Key=key)
        return {"ok": True, "problem": None}
    except Exception as e:
        d = _describe(e)
        code = d.split(":")[0]
        hints = {
            "InvalidAccessKeyId": "The key ID isn't recognised. Check BACKUP_S3_KEY_ID is the Backblaze keyID (not the key name).",
            "SignatureDoesNotMatch": "The secret doesn't match the key ID, or the region doesn't match the endpoint. Check BACKUP_S3_SECRET and BACKUP_S3_REGION.",
            "AccessDenied": "The key isn't allowed to write to this bucket. Create a key with read and write access to this bucket.",
            "NoSuchBucket": "The bucket name wasn't found for this key. Check BACKUP_S3_BUCKET and that the key isn't limited to another bucket.",
            "InvalidBucketName": "The bucket name isn't valid. Check BACKUP_S3_BUCKET.",
        }
        if "EndpointConnection" in d or "Could not connect" in d or "Invalid endpoint" in d or "InvalidURL" in d:
            hint = "The server can't reach the endpoint. Check BACKUP_S3_ENDPOINT starts with https:// and matches your bucket's region."
        else:
            hint = hints.get(code, "The storage provider refused the request.")
        return {"ok": False, "problem": hint, "detail": d}


def _object_key(file_name: str) -> str:
    # hashed, so the bucket never shows the organization's API key
    return f"{_cfg()['prefix']}{hashlib.sha256(file_name.encode()).hexdigest()[:40]}.enc"


def _local_path(api_key: str) -> str:
    from platform_store import platform_store_conn
    return platform_store_conn(api_key).replace("sqlite:///", "", 1)


def backup_path(path: str, client=None) -> bool:
    """Copy one SQLite file to the bucket. Returns True when stored."""
    if not enabled() or not os.path.exists(path):
        return False
    name = os.path.basename(path)
    if os.path.getsize(path) > _cfg()["max_mb"] * 1024 * 1024:
        logger.warning("File backup skipped for %s: larger than %s MB", name[:12], _cfg()["max_mb"])
        _status["files"][name] = "skipped: too large"
        return False
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".sqlite"); os.close(fd)
        src = sqlite3.connect(path); dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)          # consistent copy even while the file is being written
        finally:
            dst.close(); src.close()
        with open(tmp, "rb") as f:
            blob = _fernet().encrypt(gzip.compress(f.read(), compresslevel=6))
        (client or _client()).put_object(Bucket=_cfg()["bucket"], Key=_object_key(name), Body=blob)
        _status["files"][name] = "ok"
        _status["last_ok"] = time.time()
        return True
    except Exception as e:
        _status["last_error"] = _describe(e)
        _status["files"][name] = "error"
        logger.warning("File backup failed for %s: %s", name[:12], _status["last_error"])
        return False
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def backup_org_file(api_key: str) -> bool:
    return backup_path(_local_path(api_key))


def restore_if_missing(api_key: str, client=None) -> Optional[str]:
    """If the org's file is gone from disk but a backup exists, bring it back. Returns the path or None."""
    if not enabled():
        return None
    path = _local_path(api_key)
    if os.path.exists(path):
        return path
    name = os.path.basename(path)
    try:
        obj = (client or _client()).get_object(Bucket=_cfg()["bucket"], Key=_object_key(name))
        data = gzip.decompress(_fernet().decrypt(obj["Body"].read()))
    except Exception as e:
        code = getattr(e, "response", {}).get("Error", {}).get("Code", "") if hasattr(e, "response") else ""
        if code not in ("NoSuchKey", "404"):
            logger.warning("File restore failed for %s: %s", name[:12], type(e).__name__)
        return None
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".restoring"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    logger.info("Restored uploaded data file %s from backup", name[:12])
    return path


def backup_all() -> dict:
    """Daily sweep: back up every uploaded-data file on this server."""
    if not enabled():
        return {"enabled": False}
    from platform_store import platform_store_conn
    base = os.path.dirname(platform_store_conn("x").replace("sqlite:///", "", 1)) or "."
    done = failed = 0
    client = _client()
    for p in glob.glob(os.path.join(base, "file_db_*.sqlite")):
        if backup_path(p, client):
            done += 1
        else:
            failed += 1
    return {"enabled": True, "backed_up": done, "not_backed_up": failed}


def status() -> dict:
    c = _cfg()
    return {
        "enabled": enabled(),
        "missing_settings": missing_settings(),
        "bucket": c["bucket"] or None,
        "endpoint": c["endpoint"],
        "last_success": _status["last_ok"],
        "last_error": _status["last_error"],
        "files": len(_status["files"]),
    }
