import decimal, json, os, subprocess, sys, datetime
import pytest


@pytest.fixture(scope="module")
def res(tmp_path_factory):
    d = tmp_path_factory.mktemp("sheets")
    env = dict(os.environ, ADMIN_DB_URL=f"sqlite:///{d}/a.db", VELA_DATA_DIR=str(d), PYTHONPATH=".")
    p = subprocess.run([sys.executable, "tests/sheets_flow.py"], env=env, capture_output=True, text=True, timeout=240)
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT=")), None)
    assert line, p.stdout[-800:] + p.stderr[-2000:]
    return json.loads(line[7:])


def test_only_read_only_single_selects_and_valid_schedules(res):
    assert res["drop_rejected"] == 400 and res["multi_rejected"] == 400 and res["bad_cron"] == 400
    assert res["create"] == 200


def test_tokens_are_encrypted_at_rest_and_never_returned(res):
    assert res["tokens_encrypted_at_rest"] and res["tokens_roundtrip"] and res["create_hides_tokens"]


def test_run_works_and_keeps_numbers_as_numbers(res):
    assert res["run"] == 200 and res["status_saved"]
    assert res["rows"][0] == ["a", "b", "c"]
    assert res["rows"][1] == [1, "x", 1.5]          # real numbers, not '1' / '1.5'
    assert res["rows"][2][1] == ""                  # NULL -> empty cell


def test_row_cap(res):
    assert res["capped_rows"] == 3 and res["capped_flag"] is True


def test_scheduling_is_registered_and_removed(res):
    assert res["job_scheduled"] and res["delete"] == 200 and res["job_removed"]


def test_sign_in_state_is_bound_to_the_org(res):
    assert res["state_ok"] and not res["state_other_org"] and not res["state_tampered"]
    assert res["exchange_bad_state"] == 400


def test_cell_conversion_unit():
    code = ("import sys; sys.path.insert(0,'.'); import decimal, datetime, os; "
            "os.environ['ADMIN_DB_URL']='sqlite:///:memory:'; import google_sheets as g; "
            "assert g._cell(None)==''; assert g._cell(True) is True; assert g._cell(3)==3; "
            "assert g._cell(decimal.Decimal('2.50'))==2.5; assert g._cell(float('nan'))==''; "
            "assert g._cell(datetime.date(2026,1,2))=='2026-01-02'; "
            "assert g._cell(datetime.datetime(2026,1,2,3,4,5))=='2026-01-02 03:04:05'")
    p = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, PYTHONPATH="."), capture_output=True, text=True)
    assert p.returncode == 0, p.stderr[-800:]
