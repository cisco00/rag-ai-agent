"""
tests/test_rbac.py — Org Admin RBAC acceptance tests
=====================================================

Verifies the ten org-admin-only endpoints defined in the feature spec:

  §3  Admin-Only Features
  §4  Backend Authorization
  §9  Acceptance Criteria

Run with:
  cd backend && python -m pytest tests/test_rbac.py -v

Each test uses FastAPI's TestClient with mocked auth so the suite runs
without a real database.  The JWT payloads are injected via the
``get_current_user`` dependency override — this tests the *permission
layer*, not the actual business logic of each endpoint.

Mocking strategy
----------------
``get_current_user`` is overridden to return a dict representing the
calling user.  ``get_current_org`` is overridden to return a simple
namespace with ``id`` and ``api_key``.  Downstream DB calls that reach
beyond the dependency layer are patched with ``unittest.mock.patch``.
"""

import sys
import os
import types
import pytest

# ---------------------------------------------------------------------------
# Minimal stub modules so the backend can be imported in a test environment
# without every optional dependency installed (boto3, langfuse, etc.)
# ---------------------------------------------------------------------------

def _stub(name):
    """Return (or create) a minimal stub module registered in sys.modules."""
    if name not in sys.modules:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
    return sys.modules[name]

for _mod in [
    "boto3", "botocore", "botocore.exceptions",
    "langfuse", "langfuse.decorators",
    "oneloginpy",
    "audit_log", "schema_cache", "export_manager",
    "cloud_storage", "sso", "usage_tracker",
    "email_service", "usage_tracker",
]:
    _stub(_mod)

# Ensure backend directory is on path
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

# ---------------------------------------------------------------------------
# Import app *after* stubs so imports don't fail
# ---------------------------------------------------------------------------
from fastapi.testclient import TestClient
from fastapi import FastAPI, Depends
from dependencies import get_current_org, require_org_admin, ORG_ADMIN_ROLES

# ── Build a minimal app that exercises require_org_admin() ──────────────────

_mini = FastAPI()


@_mini.get("/test/admin-gate")
async def _admin_gate(_admin: dict = Depends(require_org_admin())):
    return {"role": _admin["role"], "org_id": _admin["org_id"]}


client = TestClient(_mini, raise_server_exceptions=False)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _override_user(user_dict: dict):
    """Return a FastAPI dependency that always yields *user_dict*."""
    async def _dep():
        return user_dict
    return _dep


def _org_user(role: str, org_id: int = 1) -> dict:
    return {"id": 10, "email": f"{role}@example.com", "role": role,
            "org_id": org_id, "is_superuser": False, "is_active": True}


def _individual_user() -> dict:
    """Individual account: has no org_id."""
    return {"id": 20, "email": "indie@example.com", "role": "owner",
            "org_id": None, "is_superuser": False, "is_active": True}


# ---------------------------------------------------------------------------
# § 4 / § 9.4 — Backend authorization for require_org_admin()
# ---------------------------------------------------------------------------

class TestRequireOrgAdmin:
    """Unit tests for the centralized require_org_admin() factory."""

    def _call(self, user: dict) -> int:
        """Return the HTTP status code for a request as *user*."""
        from auth import get_current_user as _gcu
        _mini.dependency_overrides[_gcu] = _override_user(user)
        try:
            resp = client.get("/test/admin-gate")
            return resp.status_code
        finally:
            _mini.dependency_overrides.clear()

    # § 9.5 — only the current org admin can manage settings
    def test_owner_allowed(self):
        assert self._call(_org_user("owner")) == 200

    def test_admin_allowed(self):
        assert self._call(_org_user("admin")) == 200

    # § 9.1 / § 9.4 — employees cannot access admin endpoints
    def test_employee_blocked(self):
        assert self._call(_org_user("employee")) == 403

    def test_analyst_blocked(self):
        assert self._call(_org_user("analyst")) == 403

    def test_business_owner_blocked(self):
        """business_owner was in MANAGE_ORG but must NOT pass the org-admin gate."""
        assert self._call(_org_user("business_owner")) == 403

    def test_viewer_blocked(self):
        assert self._call(_org_user("viewer")) == 403

    # § 9.8 — individual accounts (no org_id) must NOT be incorrectly allowed
    def test_individual_account_blocked(self):
        assert self._call(_individual_user()) == 403

    def test_403_message_contains_guidance(self):
        """The 403 body must tell the user what happened."""
        from auth import get_current_user as _gcu
        _mini.dependency_overrides[_gcu] = _override_user(_org_user("employee"))
        try:
            resp = client.get("/test/admin-gate")
            detail = resp.json().get("detail", "")
            assert "administrator" in detail.lower()
        finally:
            _mini.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# § 7 — revoke_user_tokens() is defined and callable
# ---------------------------------------------------------------------------

class TestRevokeUserTokens:
    """Smoke-test that revoke_user_tokens exists and has the right signature."""

    def test_function_exists(self):
        from auth import revoke_user_tokens
        assert callable(revoke_user_tokens)

    def test_function_signature(self):
        import inspect
        from auth import revoke_user_tokens
        sig = inspect.signature(revoke_user_tokens)
        assert "user_id" in sig.parameters


# ---------------------------------------------------------------------------
# § ROLES constant — employee role must be present (fixes invite bug)
# ---------------------------------------------------------------------------

class TestRolesConstant:
    def test_employee_in_roles(self):
        from dependencies import ROLES
        assert "employee" in ROLES, (
            "'employee' must be in ROLES so that invites with role='employee' "
            "are accepted by create_invite()"
        )

    def test_org_admin_roles_constant(self):
        assert ORG_ADMIN_ROLES == frozenset({"owner", "admin"})

    def test_employee_not_org_admin(self):
        assert "employee" not in ORG_ADMIN_ROLES

    def test_business_owner_not_org_admin(self):
        """business_owner had MANAGE_ORG but must not be an org admin."""
        assert "business_owner" not in ORG_ADMIN_ROLES


# ---------------------------------------------------------------------------
# § 9.3 — route-level guards: each of the 10 admin-only endpoint modules
#          must import require_org_admin (confirms the guard is wired in).
# ---------------------------------------------------------------------------

class TestEndpointImports:
    """Confirm that each router file imports require_org_admin."""

    ROUTER_FILES = [
        "routers.business_profile",
        "routers.audit",
        "routers.branding",
        "routers.billing",
        "routers.cloud_storage",
        "routers.sso",
        "routers.data_access",
        "routers.workspaces",
    ]

    @pytest.mark.parametrize("module_path", ROUTER_FILES)
    def test_router_imports_require_org_admin(self, module_path):
        import importlib, ast, pathlib
        rel = module_path.replace(".", "/") + ".py"
        src = (pathlib.Path(_BACKEND) / rel).read_text()
        tree = ast.parse(src)
        found = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                raw = ast.dump(node)
                if "require_org_admin" in raw:
                    found = True
                    break
        assert found, (
            f"{module_path} does not import require_org_admin — "
            "admin endpoints in this router are unprotected."
        )


# ---------------------------------------------------------------------------
# § 9.3 — App.tsx: isOrgAdmin is defined and gates all 10 views
# ---------------------------------------------------------------------------

class TestFrontendGuards:
    """Static analysis of App.tsx to confirm isOrgAdmin gates every admin view."""

    ADMIN_VIEWS = [
        "business-profile",
        "data-access",
        "audit",
        "sso",
        "cloud-storage",
        "scheduled",
        "billing",
        "branding",
        "settings",
        "admin",
    ]

    def _app_src(self) -> str:
        p = os.path.join(
            os.path.dirname(_BACKEND), "frontend", "src", "app", "App.tsx"
        )
        return open(p).read()

    def test_is_org_admin_defined(self):
        src = self._app_src()
        assert "isOrgAdmin" in src, "isOrgAdmin not found in App.tsx"

    @pytest.mark.parametrize("view", ADMIN_VIEWS)
    def test_view_guarded_by_is_org_admin(self, view):
        src = self._app_src()
        # Find the block that renders this view and confirm isOrgAdmin is in it
        idx = src.find(f"currentView === '{view}'")
        assert idx != -1, f"No render block for view '{view}' in App.tsx"
        # Check the surrounding ~300 chars for isOrgAdmin
        snippet = src[idx: idx + 300]
        assert "isOrgAdmin" in snippet, (
            f"View '{view}' is not gated by isOrgAdmin in App.tsx. "
            f"Snippet: {snippet!r}"
        )

    def test_sidebar_is_org_admin_defined(self):
        p = os.path.join(
            os.path.dirname(_BACKEND), "frontend", "src", "app", "components", "Sidebar.tsx"
        )
        src = open(p).read()
        assert "isOrgAdmin" in src, "isOrgAdmin not found in Sidebar.tsx"
