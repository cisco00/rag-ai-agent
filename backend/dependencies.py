"""
dependencies.py — Shared FastAPI dependencies and in-process caches.

All routers import from here to share auth, connection helpers, and caches
instead of each redefining them.

Fixes applied
─────────────
Bug #7  — Removed duplicate get_current_user, decode_access_token, and
           require_min_role. auth.py is the single source of truth. Importing
           both would cause silent shadowing depending on import order.
Bug #8  — JWT_SECRET now fails loudly at startup in production when not set.
           The old hardcoded default (committed to source) allowed anyone who
           read the repo to forge valid tokens for any user.
Bug #10 — schema_cache import is now wrapped in a try/except with stub
           fallbacks so startup does not crash with ModuleNotFoundError when
           schema_cache.py is not present.
"""

import os
import secrets
import threading
import logging
from typing import Optional

from fastapi import Header, HTTPException, Depends
import jwt as jwt_lib
JWTError = jwt_lib.PyJWTError
from slowapi import Limiter
from slowapi.util import get_remote_address

from models import get_org_by_api_key
from database import DatabaseManager

logger = logging.getLogger(__name__)

# ── Bug #10: safe import of schema_cache ──────────────────────────────────────
# schema_cache.py is a project file not included in this upload set.
# Provide stub fallbacks so the server starts even if the file is missing.
try:
    from schema_cache import get_cached_schema_summary, invalidate_schema_cache
except ImportError:
    logger.warning(
        "schema_cache module not found — schema caching disabled. "
        "Add schema_cache.py to enable it."
    )
    def get_cached_schema_summary(*args, **kwargs):
        return None
    def invalidate_schema_cache(*args, **kwargs):
        pass

# ── Rate Limiter ──────────────────────────────────────────────────────────────
limiter = Limiter(key_func=get_remote_address)

# ── Caches ────────────────────────────────────────────────────────────────────
FILE_DB_CACHE: dict = {}
FILE_DB_CACHE_LOCK = threading.Lock()


def get_org_connection_string(org, prefer_file_db: bool = True) -> Optional[str]:
    """
    Get the connection string for an organization.
    If prefer_file_db is True and a file-based DB is cached, returns that.
    Otherwise returns the org's configured db_connection_string.
    """
    if prefer_file_db:
        with FILE_DB_CACHE_LOCK:
            if org.api_key in FILE_DB_CACHE:
                return FILE_DB_CACHE[org.api_key]

        # Sanitize api_key to prevent directory traversal
        import re
        safe_api_key = re.sub(r'[^a-zA-Z0-9_]', '', org.api_key)

        # After a restart the in-memory note is gone: look where uploads are actually stored
        # (the same place platform_store writes them: VELA_DATA_DIR, /data, or the working folder).
        candidates = []
        try:
            from platform_store import platform_store_conn
            candidates.append(platform_store_conn(org.api_key).replace("sqlite:///", "", 1))
        except Exception:
            pass
        candidates.append(f"/data/file_db_{safe_api_key}.sqlite")
        for temp_db_path in candidates:
            if os.path.exists(temp_db_path):
                conn_str = f"sqlite:///{temp_db_path}"
                with FILE_DB_CACHE_LOCK:
                    FILE_DB_CACHE[org.api_key] = conn_str
                return conn_str

    if prefer_file_db:
        # the disk may have been wiped by a redeploy: bring the file back from the off-server backup
        try:
            import file_backup
            restored = file_backup.restore_if_missing(org.api_key)
            if restored:
                conn_str = f"sqlite:///{restored}"
                with FILE_DB_CACHE_LOCK:
                    FILE_DB_CACHE[org.api_key] = conn_str
                return conn_str
        except Exception:
            pass
    return org.db_connection_string


def resolve_query_connection(org, use_file: Optional[bool] = None) -> Optional[str]:
    """Pick the data to query. use_file=True forces the uploaded files, False forces the connected
    database; by default (None) a connected database wins, otherwise the uploaded files are used."""
    if use_file is True:
        return get_org_connection_string(org, prefer_file_db=True)
    if use_file is False:
        return get_org_connection_string(org, prefer_file_db=False)
    return org.db_connection_string or get_org_connection_string(org, prefer_file_db=True)


async def get_current_org(x_api_key: str = Header(None)):
    """Dependency to get the current organization from the X-API-KEY header."""
    # Desktop mode: a single local user. Prefer the key the app sends; otherwise
    # fall back to the local organisation (created on first use).
    if _ENVIRONMENT == "desktop":
        if x_api_key:
            org = get_org_by_api_key(x_api_key)
            if org:
                return org
        from models import get_db, Organization
        import secrets as _sec
        with get_db() as db:
            first = db.query(Organization).order_by(Organization.id).first()
            key = first.api_key if first else "desktop-" + _sec.token_hex(8)
            if not first:
                db.add(Organization(name="Desktop User", api_key=key))
                db.commit()
        org = get_org_by_api_key(key)
        if org:
            return org
        raise HTTPException(status_code=500, detail="Could not initialise the local workspace.")

    if not x_api_key:
        raise HTTPException(status_code=401, detail="Valid X-API-KEY required")
    org = get_org_by_api_key(x_api_key)
    if not org:
        raise HTTPException(status_code=401, detail="Valid X-API-KEY required")
    return org


# ── Auth constants ────────────────────────────────────────────────────────────
#
# Bug #8: JWT_SECRET no longer has a hardcoded fallback in production.
# A known-public secret in source code lets anyone forge tokens.
#
# Behaviour:
#   ENVIRONMENT=production and JWT_SECRET unset → hard startup failure.
#   Other environments and JWT_SECRET unset      → random ephemeral secret
#                                                   with a warning (dev only).
#
_ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
JWT_SECRET   = os.getenv("JWT_SECRET")

if not JWT_SECRET:
    if _ENVIRONMENT == "production":
        raise RuntimeError(
            "[Auth] JWT_SECRET must be set explicitly in production.\n"
            "Example: JWT_SECRET=$(openssl rand -hex 32)\n"
            "A hardcoded or missing secret allows token forgery for every user."
        )
    # Development/staging: generate a random secret per process.
    # Tokens are invalidated on every restart, which is acceptable for dev.
    JWT_SECRET = secrets.token_hex(32)
    logger.warning(
        "[Auth] JWT_SECRET not set — using a random ephemeral secret. "
        "All sessions will be invalidated on restart. "
        "Set JWT_SECRET in your .env for stable development sessions."
    )

JWT_ALGORITHM     = "HS256"
ACCESS_TOKEN_TTL  = int(os.getenv("ACCESS_TOKEN_TTL_MINUTES", "480"))
REFRESH_TOKEN_TTL = int(os.getenv("REFRESH_TOKEN_TTL_DAYS",   "30"))

ROLES: tuple[str, ...] = (
    "owner", "admin", "business_owner", "product_manager",
    "operation_manager", "analyst", "sales_team", "marketing_team", "viewer",
    "employee",          # invited org users — restricted to non-admin features
)
ROLE_RANK: dict[str, int] = {r: i for i, r in enumerate(ROLES)}

# ── Org admin gate ────────────────────────────────────────────────────────────
# Roles that carry full organization administration privileges.
# "owner"  — the user who created / first registered the org.
# "admin"  — promoted via transfer_admin().
# Individual accounts (org_id = None, role = "owner") are outside this gate.
ORG_ADMIN_ROLES: frozenset = frozenset({"owner", "admin"})

# Permission groups (SET of roles that may perform those actions)
_P: dict[str, frozenset] = {
    "WRITE_DATA":        frozenset({"owner", "admin", "analyst"}),
    "MUTATE_TABLES":     frozenset({"owner", "admin", "analyst"}),
    "MANAGE_SYNCS":      frozenset({"owner", "admin", "analyst"}),
    "MANAGE_ALERTS":     frozenset({"owner", "admin", "operation_manager", "analyst"}),
    "MANAGE_DASHBOARDS": frozenset({"owner", "admin", "business_owner", "product_manager",
                                    "operation_manager", "analyst"}),
    "MANAGE_ORG":        frozenset({"owner", "admin", "business_owner"}),
    "MANAGE_USERS":      frozenset({"owner", "admin", "business_owner"}),
    "EXPORT":            frozenset({"owner", "admin", "business_owner", "product_manager",
                                    "operation_manager", "analyst", "sales_team", "marketing_team"}),
    "VIEW_ADVANCED":     frozenset({"owner", "admin", "business_owner", "product_manager",
                                    "operation_manager", "analyst"}),
    "VIEW_REPORTS":      frozenset({"owner", "admin", "business_owner", "product_manager",
                                    "operation_manager", "analyst", "sales_team", "marketing_team"}),
}

_P_LABELS: dict[str, str] = {
    "WRITE_DATA":        "import or modify data",
    "MUTATE_TABLES":     "delete or structurally edit tables",
    "MANAGE_SYNCS":      "manage scheduled syncs",
    "MANAGE_ALERTS":     "create or edit alert rules",
    "MANAGE_DASHBOARDS": "create or edit dashboards",
    "MANAGE_ORG":        "manage org configuration",
    "MANAGE_USERS":      "manage users",
    "EXPORT":            "export reports",
    "VIEW_ADVANCED":     "use advanced analytics",
    "VIEW_REPORTS":      "view scheduled reports",
}

# ── Permission helpers ────────────────────────────────────────────────────────
# NOTE: get_current_user, decode_access_token, and require_min_role have been
# removed from this module (Bug #7).  Import them from auth.py:
#
#   from auth import get_current_user, decode_access_token, require_min_role
#
# Keeping duplicates here caused routers that imported from different modules
# to behave inconsistently.

def has_permission(user: dict, permission: str) -> bool:
    group = _P.get(permission)
    return group is not None and user.get("role") in group


def require_permission(permission: str):
    """
    FastAPI dependency that enforces a named permission.
    Import get_current_user from auth.py for the inner dependency.
    """
    from auth import get_current_user as _get_current_user
    async def _dep(user: dict = Depends(_get_current_user)):
        if not has_permission(user, permission):
            label = _P_LABELS.get(permission, permission)
            raise HTTPException(
                status_code=403,
                detail=f"Your role '{user['role']}' does not have permission to {label}."
            )
        return user
    return _dep


def require_org_admin():
    """
    Factory dependency — use as: ``Depends(require_org_admin())``

    Guards the ten organization-administration-only features:
      Business Profile, Access Requests, Audit Trail, SSO/SAML,
      Cloud Storage, Scheduled Reports, Usage & Billing, Branding,
      Invite Members, Admin Console.

    Rules (spec §4):
    1. User must be authenticated (401 if not — handled by get_current_user).
    2. User must belong to an organisation (403 for individual accounts).
    3. User's role must be in ORG_ADMIN_ROLES — {"owner", "admin"} (403 otherwise).
    4. Unauthorized attempts are written to the audit log and returned as 403.

    Individual accounts (org_id=None, role="owner") are correctly rejected
    because rule 2 fires before rule 3.
    """
    from auth import get_current_user as _gcu
    async def _dep(user: dict = Depends(_gcu)):
        org_id = user.get("org_id")

        # Rule 2 — must be an org member
        if not org_id:
            raise HTTPException(
                status_code=403,
                detail="This feature is only available to organisation administrators.",
            )

        # Rule 3 — must hold an admin role
        if user.get("role") not in ORG_ADMIN_ROLES:
            # Audit the unauthorized attempt (best-effort — never raise here)
            try:
                from auth import log_activity
                log_activity(
                    user.get("id"), org_id,
                    "Unauthorized Admin Access Attempt",
                    {"role": user.get("role"), "email": user.get("email")},
                )
            except Exception:
                pass
            raise HTTPException(
                status_code=403,
                detail=(
                    "Organisation administrator access required. "
                    "Contact your administrator if you need access to this feature."
                ),
            )

        return user
    return _dep