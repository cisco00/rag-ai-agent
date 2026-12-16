"""
desktop_boot.py — per-user storage for the desktop app. Import before models/config.

In a PyInstaller one-file build the code lives in a temporary folder that is deleted
on exit, so anything written next to the code (the .env saved by the setup wizard,
admin.db) would vanish on every restart. In desktop mode this module:

  * picks a per-user data folder (VELA_DATA_DIR, else %APPDATA%\\Vela,
    ~/Library/Application Support/Vela or ~/.local/share/vela),
  * points the admin database and uploaded-file store at it,
  * loads the .env the wizard saved there,
  * creates stable ENCRYPTION_KEY and JWT_SECRET once, so saved connections stay
    readable and users stay signed in across restarts.
"""
import json
import os
import secrets
import shutil
import sys

DESKTOP = os.getenv("ENVIRONMENT", "").lower() == "desktop"


def data_dir() -> str:
    d = os.getenv("VELA_DATA_DIR")
    if not d:
        if sys.platform.startswith("win"):
            d = os.path.join(os.getenv("APPDATA") or os.path.expanduser("~"), "Vela")
        elif sys.platform == "darwin":
            d = os.path.expanduser("~/Library/Application Support/Vela")
        else:
            d = os.path.join(os.getenv("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "vela")
    return d


def env_file() -> str:
    return os.path.join(data_dir(), ".env")


def setup() -> None:
    if not DESKTOP:
        return
    d = data_dir()
    os.makedirs(d, exist_ok=True)
    os.environ.setdefault("VELA_DATA_DIR", d)

    db_path = os.path.join(d, "admin.db")
    legacy = os.path.abspath("admin.db")          # older builds wrote into the working folder
    if not os.path.exists(db_path) and os.path.exists(legacy):
        try:
            shutil.copy2(legacy, db_path)
        except OSError:
            pass
    os.environ.setdefault("ADMIN_DB_URL", "sqlite:///" + db_path.replace("\\", "/"))

    try:
        from dotenv import load_dotenv
        load_dotenv(env_file(), override=False)
    except Exception:
        pass

    sec_path = os.path.join(d, "desktop_secrets.json")
    secrets_data = {}
    try:
        with open(sec_path, "r", encoding="utf-8") as f:
            secrets_data = json.load(f)
    except (OSError, ValueError):
        pass
    changed = False
    if "JWT_SECRET" not in secrets_data:
        secrets_data["JWT_SECRET"] = secrets.token_hex(32); changed = True
    if "ENCRYPTION_KEY" not in secrets_data:
        from cryptography.fernet import Fernet
        secrets_data["ENCRYPTION_KEY"] = Fernet.generate_key().decode(); changed = True
    if changed:
        with open(sec_path, "w", encoding="utf-8") as f:
            json.dump(secrets_data, f)
        try:
            os.chmod(sec_path, 0o600)
        except OSError:
            pass
    for k, v in secrets_data.items():
        os.environ.setdefault(k, v)


setup()
