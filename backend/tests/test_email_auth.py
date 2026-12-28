"""Email/auth behaviour: links match the app, verification, reset, invites."""
import json, os, subprocess, sys, pytest


@pytest.fixture(scope="module")
def res(tmp_path_factory):
    d = tmp_path_factory.mktemp("emailflow")
    env = dict(os.environ, ADMIN_DB_URL=f"sqlite:///{d}/a.db", VELA_DATA_DIR=str(d), PYTHONPATH=".")
    env.pop("REQUIRE_EMAIL_VERIFICATION", None)
    p = subprocess.run([sys.executable, "tests/email_flow.py"], env=env, capture_output=True, text=True, timeout=240)
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT=")), None)
    assert line, p.stdout[-800:] + p.stderr[-2000:]
    return json.loads(line[7:])


def test_app_url_strips_trailing_slash(res):
    assert res["app_url"] == "https://app.example.test"


def test_verification_lifecycle(res):
    assert res["register"] == 200
    assert res["verify_mail_link"] and "verify_token=" in res["verify_mail_link"]
    assert res["verify_bad"] == 400 and res["verify_ok"] == 200 and res["verify_reuse"] == 400


def test_login_gate_is_opt_in_and_honoured(res):
    assert res["gate_blocks"] == 403 and res["gate_ok_verified"] == 200


def test_forgot_password_same_reply_and_no_mail_for_unknown(res):
    assert res["forgot_unknown"] == res["forgot_known"]
    assert res["ghost_mail_count"] == 0


def test_reset_signs_out_other_sessions_and_notifies(res):
    assert res["reset"] == 200
    assert res["old_refresh_after"] == 401
    assert res["changed_mail"] is True


def test_invite_links_match_frontend_and_failures_reported(res):
    assert res["invite_status"] == 200
    assert res["invite_link"].startswith("https://app.example.test/?invite_token=")
    assert res["invite_sent"] is True and res["invite_failed_flag"] is False


def test_weak_password_does_not_burn_invite(res):
    assert res["invite_weak"] == 400 and res["invite_ok"] == 200


def test_change_password_route(res):
    assert res["cp_wrong"] == 401 and res["cp_same"] == 400 and res["cp_weak"] == 400
    assert res["cp_ok"] == 200 and res["cp_mail"] is True and res["cp_login"] == 200
