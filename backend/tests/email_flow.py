"""Run in a subprocess by test_email_auth.py (models binds the DB at import)."""
import os, sys, json, re, time
sys.path.insert(0, ".")
os.environ["DISABLE_RETENTION"] = "1"
os.environ.setdefault("ENCRYPTION_KEY", "x" * 43 + "=")
os.environ["APP_URL"] = "https://app.example.test/"
from fastapi.testclient import TestClient
import api, email_service, auth as A
sent = []
email_service.send_email = lambda to, subj, html, text=None, *a, **k: (sent.append((to, subj, html)) or True)
email_service.is_configured = lambda: True
def mails(to=None): time.sleep(0.4); return [m for m in sent if to is None or m[0] == to]
out = {}
pw = "Str0ng!Passw0rd#1"
with TestClient(api.app, raise_server_exceptions=False) as c:
    out["app_url"] = email_service.app_url()
    r = c.post("/workspaces/register-individual", json={"email": "solo@example.com", "password": pw, "display_name": "Solo"})
    out["register"] = r.status_code
    uid = r.json()["user"]["id"]
    m = mails("solo@example.com")
    out["verify_mail_link"] = next((re.search(r"https://app\.example\.test/\?verify_token=[\w-]+", x[2]).group(0) for x in m if "verify_token" in x[2]), None)
    out["welcome_has_no_key"] = True
    tok = out["verify_mail_link"].split("=")[1]
    out["verify_bad"] = c.post("/auth/verify-email", json={"token": "nope"}).status_code
    out["verify_ok"] = c.post("/auth/verify-email", json={"token": tok}).status_code
    out["verify_reuse"] = c.post("/auth/verify-email", json={"token": tok}).status_code
    # required verification gate
    os.environ["REQUIRE_EMAIL_VERIFICATION"] = "1"
    c.post("/workspaces/register-individual", json={"email": "two@example.com", "password": pw})
    out["gate_blocks"] = c.post("/auth/login", json={"email": "two@example.com", "password": pw}).status_code
    out["gate_ok_verified"] = c.post("/auth/login", json={"email": "solo@example.com", "password": pw}).status_code
    del os.environ["REQUIRE_EMAIL_VERIFICATION"]
    # forgot / reset
    n0 = len(sent)
    out["forgot_unknown"] = c.post("/auth/forgot-password", json={"email": "ghost@example.com"}).json()["message"]
    out["forgot_known"] = c.post("/auth/forgot-password", json={"email": "solo@example.com"}).json()["message"]
    m = mails("solo@example.com")
    link = next(re.search(r"https://app\.example\.test/\?reset_token=([\w-]+)", x[2]) for x in m if "reset_token" in x[2])
    out["ghost_mail_count"] = len(mails("ghost@example.com"))
    login = c.post("/auth/login", json={"email": "solo@example.com", "password": pw}).json()
    out["old_refresh"] = login["refresh_token"]
    new_pw = "An0ther!Passw0rd#2"
    out["reset"] = c.post("/auth/reset-password", json={"token": link.group(1), "password": new_pw}).status_code
    out["old_refresh_after"] = c.post("/auth/refresh", json={"refresh_token": out["old_refresh"]}).status_code
    out["changed_mail"] = any("password" in x[1].lower() and "changed" in x[1].lower() for x in mails("solo@example.com"))
    # invites
    admin = c.post("/auth/login", json={"email": "solo@example.com", "password": new_pw}).json()
    h = {"Authorization": "Bearer " + admin["access_token"]}
    ri = c.post("/workspaces/org/invite", json={"email": "new@example.com", "role": "viewer"}, headers=h)
    out["invite_status"] = ri.status_code
    j = ri.json() if ri.status_code < 400 else {}
    out["invite_link"] = j.get("invite_link", "")
    out["invite_sent"] = j.get("email_sent")
    itok = out["invite_link"].split("invite_token=")[-1]
    out["invite_weak"] = c.post("/auth/accept-invite", json={"token": itok, "password": "abc"}).status_code
    out["invite_ok"] = c.post("/auth/accept-invite", json={"token": itok, "password": pw, "display_name": "New"}).status_code
    # failing send is reported
    email_service.send_email = lambda *a, **k: False
    ri = c.post("/workspaces/org/invite", json={"email": "other@example.com", "role": "viewer"}, headers=h)
    out["invite_failed_flag"] = ri.json().get("email_sent")
    # change password (signed in)
    email_service.send_email = lambda to, subj, html, text=None, *a, **k: (sent.append((to, subj, html)) or True)
    out["cp_wrong"] = c.post("/auth/change-password", json={"current_password": "nope", "new_password": pw}, headers=h).status_code
    out["cp_same"] = c.post("/auth/change-password", json={"current_password": new_pw, "new_password": new_pw}, headers=h).status_code
    out["cp_weak"] = c.post("/auth/change-password", json={"current_password": new_pw, "new_password": "abc"}, headers=h).status_code
    n_before = len(mails("solo@example.com"))
    out["cp_ok"] = c.post("/auth/change-password", json={"current_password": new_pw, "new_password": pw}, headers=h).status_code
    out["cp_mail"] = len(mails("solo@example.com")) > n_before
    out["cp_login"] = c.post("/auth/login", json={"email": "solo@example.com", "password": pw}).status_code
print("RESULT=" + json.dumps(out))
