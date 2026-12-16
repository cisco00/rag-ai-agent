"""Platform-managed per-org SQLite store: where uploads go unless the user opts in to their own DB."""
import os
import re


def platform_store_conn(api_key: str) -> str:
    safe = re.sub(r'[^a-zA-Z0-9_]', '', api_key or '')
    base = os.getenv("VELA_DATA_DIR") or ("/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else ".")
    return f"sqlite:///{base}/file_db_{safe}.sqlite"
