"""Run in a subprocess by test_org_flow.py (models binds the DB at import)."""
import os, sys, json, re, time
sys.path.insert(0, ".")
os.environ["DISABLE_RETENTION"] = "1"
os.environ.setdefault("ENCRYPTION_KEY", "x" * 43 + "=")
from fastapi.testclient import TestClient
import api, email_service, auth as A
from dependencies import limiter
limiter.enabled = False
email_service.send_email = lambda *a, **k: True
email_service.is_configured = lambda: True
pw = "Str0ng!Passw0rd#1"
out = {}

with TestClient(api.app, raise_server_exceptions=False) as c:
    def reg(email):
        r = c.post("/workspaces/register-individual", json={"email": email, "password": pw})
        return {"Authorization": "Bearer " + r.json()["access_token"]}, r.json()["user"]["id"]
    def login(email):
        r = c.post("/auth/login", json={"email": email, "password": pw})
        return r, ({"Authorization": "Bearer " + r.json()["access_token"]} if r.status_code == 200 else None)
    def invite(h, email, role="employee"):
        r = c.post("/workspaces/org/invite", json={"email": email, "role": role}, headers=h)
        return r
    def accept(resp):
        tok = re.search(r"invite_token=([\w-]+)", resp.json()["invite_link"]).group(1)
        return c.post("/auth/accept-invite", json={"token": tok, "password": pw})

    hA, idA = reg("a@acme.com")
    hB, idB = reg("b@other.com")
    hC, idC = reg("c@solo.com")

    # --- domain ownership ---
    body = {"org_name": "Acme", "domain": "acme.com"}
    out["create_no_init"] = c.post("/workspaces/org/create", json=body, headers=hA).status_code
    out["bad_domain"] = c.post("/workspaces/org/initiate-domain", json={"domain": "http://x y"}, headers=hA).status_code
    c.post("/workspaces/org/initiate-domain", json={"domain": "acme.com"}, headers=hA)
    out["create_unverified"] = c.post("/workspaces/org/create", json=body, headers=hA).status_code
    # B initiated the same domain but cannot use A's record
    c.post("/workspaces/org/initiate-domain", json={"domain": "acme.com"}, headers=hB)
    os.environ["DOMAIN_VERIFY_SKIP"] = "1"
    out["verify_a"] = c.post("/workspaces/org/verify-domain", json={"domain": "acme.com"}, headers=hA).json()["verified"]
    del os.environ["DOMAIN_VERIFY_SKIP"]
    out["b_cannot_use_a_verification"] = c.post("/workspaces/org/create", json={"org_name": "Fake", "domain": "acme.com"}, headers=hB).status_code
    r = c.post("/workspaces/org/create", json=body, headers=hA)
    out["create_ok"] = r.status_code
    out["create_role_owner"] = A.get_user_by_id(idA)["role"] == "owner"
    out["domain_taken_init"] = c.post("/workspaces/org/initiate-domain", json={"domain": "acme.com"}, headers=hB).status_code
    out["already_in_org"] = c.post("/workspaces/org/initiate-domain", json={"domain": "acme2.com"}, headers=hA).status_code

    hA, _ = login("a@acme.com")[1], 0
    # --- invites ---
    out["invite_admin_rejected"] = invite(hA, "e@acme.com", "admin").status_code
    out["invite_existing_account"] = invite(hA, "c@solo.com").status_code
    rE = invite(hA, "e@acme.com"); out["invite_e"] = rE.status_code
    aE = accept(rE); out["accept_e"] = aE.status_code
    idE = aE.json()["user"]["id"]
    with A.admin_engine.connect() as conn:
        out["e_in_org_workspace"] = conn.execute(A.text(
            "SELECT COUNT(*) FROM workspace_memberships wm JOIN workspaces w ON w.id=wm.workspace_id "
            "WHERE wm.user_id=:u AND w.type='organization' AND wm.status='active'"), {"u": idE}).scalar()
    rF = invite(hA, "f@acme.com"); idF = accept(rF).json()["user"]["id"]
    _, hE = login("e@acme.com"); _, hF = login("f@acme.com")

    # --- permissions ---
    out["employee_cannot_remove"] = c.delete("/workspaces/org/members/f@acme.com", headers=hE).status_code
    out["admin_grant_by_admin_blocked"] = c.put("/auth/users/f@acme.com/role", json={"role": "admin"}, headers=hE).status_code
    out["owner_grants_admin"] = c.put("/auth/users/e@acme.com/role", json={"role": "admin"}, headers=hA).status_code
    with A.admin_engine.connect() as conn:
        out["membership_synced"] = conn.execute(A.text(
            "SELECT role FROM org_memberships WHERE user_id=:u"), {"u": idE}).scalar()
    _, hE = login("e@acme.com")
    out["admin_cannot_remove_owner"] = c.delete("/workspaces/org/members/a@acme.com", headers=hE).status_code
    out["admin_cannot_demote_owner"] = c.put("/auth/users/a@acme.com/role", json={"role": "viewer"}, headers=hE).status_code
    out["cannot_remove_self"] = c.delete("/workspaces/org/members/a@acme.com", headers=hA).status_code
    out["remove_unknown"] = c.delete("/workspaces/org/members/nobody@acme.com", headers=hA).status_code

    # --- removal is a soft delete, case-insensitive, and re-invite works ---
    out["owner_removes_admin"] = c.delete("/workspaces/org/members/E@Acme.com", headers=hA).status_code
    out["removed_cannot_login"] = login("e@acme.com")[0].status_code
    out["removed_user_row_kept"] = A._get_user_any("e@acme.com") is not None
    members = c.get("/workspaces/org/members", headers=hA).json()
    out["removed_not_listed"] = "e@acme.com" not in [m["email"] for m in members]
    rE2 = invite(hA, "e@acme.com"); out["reinvite"] = rE2.status_code
    out["reaccept"] = accept(rE2).status_code
    out["reinvited_can_login"] = login("e@acme.com")[0].status_code

    # --- admin transfer ---
    out["transfer_outsider"] = c.post("/workspaces/org/transfer-admin", json={"new_admin_email": "c@solo.com"}, headers=hA).status_code
    out["transfer_ok"] = c.post("/workspaces/org/transfer-admin", json={"new_admin_email": "f@acme.com"}, headers=hA).status_code
    out["roles_after"] = [A.get_user_by_id(idA)["role"], A.get_user_by_id(idF)["role"]]
    out["new_admin_has_access"] = c.get("/workspaces/org/members", headers=hF).status_code
    out["old_admin_blocked"] = c.get("/workspaces/org/members", headers=hA).status_code

    # --- switch: token matches what the server enforces ---
    ws = c.get("/workspaces/", headers=hF).json()
    orgws = next(w for w in ws if w["type"] == "organization")["id"]
    r = c.post("/workspaces/switch", json={"workspace_id": orgws}, headers=hF)
    out["switch_ok"] = r.status_code
    out["switch_org_id"] = r.json()["org_id"] == A.get_user_by_id(idF)["org_id"]
    hS = {"Authorization": "Bearer " + r.json()["access_token"]}
    out["me_after_org_switch"] = c.get("/auth/me", headers=hS).json()["org_id"] == r.json()["org_id"]
    wsA = c.get("/workspaces/", headers=hA).json()
    pw_ws = next(w for w in wsA if w["type"] == "personal")["id"]
    orgA = next(w for w in wsA if w["type"] == "organization")["id"]
    ro = c.post("/workspaces/switch", json={"workspace_id": orgA}, headers=hA).json()
    rp = c.post("/workspaces/switch", json={"workspace_id": pw_ws}, headers=hA)
    out["personal_switch"] = rp.status_code
    out["personal_org_differs"] = rp.json()["org_id"] != ro["org_id"] and rp.json()["api_key"] != ro["api_key"]
    hP = {"Authorization": "Bearer " + rp.json()["access_token"]}
    out["me_after_personal_switch"] = c.get("/auth/me", headers=hP).json()["org_id"] == rp.json()["org_id"]
    out["other_ws_blocked"] = c.post("/workspaces/switch", json={"workspace_id": pw_ws + 1000}, headers=hA).status_code
    out["switch_other_ws"] = c.post("/workspaces/switch", json={"workspace_id": 99999}, headers=hF).status_code
print("RESULT=" + json.dumps(out))
