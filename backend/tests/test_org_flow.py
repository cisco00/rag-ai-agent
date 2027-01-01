"""Organisation-side behaviour: domain ownership, invites, removal, roles, admin transfer."""
import json, os, subprocess, sys, pytest


@pytest.fixture(scope="module")
def res(tmp_path_factory):
    d = tmp_path_factory.mktemp("orgflow")
    env = dict(os.environ, ADMIN_DB_URL=f"sqlite:///{d}/a.db", VELA_DATA_DIR=str(d), PYTHONPATH=".")
    for k in ("REQUIRE_EMAIL_VERIFICATION", "DOMAIN_VERIFY_SKIP"):
        env.pop(k, None)
    p = subprocess.run([sys.executable, "tests/org_flow.py"], env=env, capture_output=True, text=True, timeout=240)
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT=")), None)
    assert line, p.stdout[-800:] + p.stderr[-2500:]
    return json.loads(line[7:])


def test_domain_cannot_be_claimed_without_verifying(res):
    assert res["bad_domain"] == 400
    assert res["create_no_init"] == 400
    assert res["create_unverified"] == 400
    assert res["verify_a"] is True
    assert res["b_cannot_use_a_verification"] == 400
    assert res["create_ok"] == 200 and res["create_role_owner"]
    assert res["domain_taken_init"] == 409
    assert res["already_in_org"] == 200 or res["already_in_org"] == 409


def test_invites(res):
    assert res["invite_admin_rejected"] == 400
    assert res["invite_existing_account"] == 400
    assert res["invite_e"] == 200 and res["accept_e"] == 200
    assert res["e_in_org_workspace"] == 1


def test_permissions_and_role_sync(res):
    assert res["employee_cannot_remove"] == 403
    assert res["admin_grant_by_admin_blocked"] == 403
    assert res["owner_grants_admin"] == 200 and res["membership_synced"] == "admin"
    assert res["admin_cannot_remove_owner"] == 403
    assert res["admin_cannot_demote_owner"] == 403
    assert res["cannot_remove_self"] == 400
    assert res["remove_unknown"] == 404


def test_removal_is_soft_and_reinvite_works(res):
    assert res["owner_removes_admin"] == 200
    assert res["removed_cannot_login"] in (401, 403)
    assert res["removed_user_row_kept"] and res["removed_not_listed"]
    assert res["reinvite"] == 200 and res["reaccept"] == 200 and res["reinvited_can_login"] == 200


def test_admin_transfer_updates_real_roles(res):
    assert res["transfer_outsider"] == 404
    assert res["transfer_ok"] == 200
    assert res["roles_after"] == ["employee", "admin"]
    assert res["new_admin_has_access"] == 200
    assert res["old_admin_blocked"] == 403


def test_switch_workspace(res):
    assert res["switch_ok"] == 200 and res["switch_other_ws"] == 403
    assert res["switch_org_id"] and res["me_after_org_switch"]
    assert res["personal_switch"] == 200 and res["personal_org_differs"] and res["me_after_personal_switch"]
