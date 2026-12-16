import importlib
import json
import os


def test_boot_creates_stable_secrets_and_paths(monkeypatch, tmp_path):
    for k in ("ENCRYPTION_KEY", "JWT_SECRET", "ADMIN_DB_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "desktop")
    monkeypatch.setenv("VELA_DATA_DIR", str(tmp_path))
    import desktop_boot
    importlib.reload(desktop_boot)
    first = json.load(open(tmp_path / "desktop_secrets.json"))
    assert os.environ["JWT_SECRET"] == first["JWT_SECRET"]
    assert os.environ["ADMIN_DB_URL"].endswith("/admin.db")
    # second start reuses the same secrets
    for k in ("ENCRYPTION_KEY", "JWT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    importlib.reload(desktop_boot)
    assert json.load(open(tmp_path / "desktop_secrets.json")) == first
    assert os.environ["ENCRYPTION_KEY"] == first["ENCRYPTION_KEY"]
    assert desktop_boot.env_file() == str(tmp_path / ".env")
    for k in ("ENCRYPTION_KEY", "JWT_SECRET", "ADMIN_DB_URL", "VELA_DATA_DIR"):
        os.environ.pop(k, None)       # do not leak into other tests
