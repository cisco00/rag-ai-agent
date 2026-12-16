from datetime import datetime, timedelta, timezone

import pytest

from tests.kb_env import kbenv, run  # noqa: F401
from routers import knowledge as r
import knowledge as kbm


@pytest.fixture
def env(kbenv, monkeypatch):
    from models import QueryHistory
    QueryHistory.__table__.create(kbenv.kb.admin_engine, checkfirst=True)
    import data_permissions
    monkeypatch.setattr(data_permissions, "ensure_permission_tables", lambda: None)
    monkeypatch.setattr(data_permissions, "_get_active_rules", lambda *a, **k: [])
    with kbenv.kb.session() as db:
        db.add(QueryHistory(id=1, org_id=1, query="What was revenue last month?", response="It was 590.",
                            sql_query="SELECT 1", visualization='{"type":"table","data":[]}'))
    run(r.verify_answer(1, r.VerifyIn(note="ok"), org=kbenv.org, user=kbenv.user))
    return kbenv


def _ask(env, q="what was REVENUE last month ?", **kw):
    args = dict(has_history=False, verify_only=False, confirmed_sql=None, force_refresh=False)
    args.update(kw)
    return kbm.cached_answer_for(env.org, env.user, q, **args)


def test_normalisation():
    assert kbm.normalize_question("  What was   Revenue?? ") == "what was revenue"


def test_repeat_of_verified_question_is_reused_and_labelled(env):
    hit = _ask(env)
    assert hit["text"] == "It was 590." and hit["history_id"] == 1
    assert hit["visualization"] == {"type": "table", "data": []}
    assert hit["provenance"]["reused"] and hit["provenance"]["verification"]["verified_by"] == "boss@acme.test"


@pytest.mark.parametrize("kw", [dict(force_refresh=True), dict(has_history=True),
                                dict(verify_only=True), dict(confirmed_sql="SELECT 1")])
def test_skipped_when_user_asks_for_fresh_or_it_is_a_follow_up(env, kw):
    assert _ask(env, **kw) is None


def test_different_question_or_other_org_gets_nothing(env):
    assert _ask(env, "what was revenue last year") is None
    other = kbm.find_verified_answer(2, "what was revenue last month")
    assert other is None


def test_expires_after_ttl_and_can_be_switched_off(env, monkeypatch):
    with env.kb.session() as db:
        v = db.query(env.kb.AnswerVerification).first()
        v.verified_at = datetime.now(timezone.utc) - timedelta(hours=30)
    assert _ask(env) is None
    with env.kb.session() as db:
        db.query(env.kb.AnswerVerification).first().verified_at = datetime.now(timezone.utc)
    assert _ask(env) is not None
    monkeypatch.setenv("VERIFIED_ANSWER_TTL_HOURS", "0")
    assert _ask(env) is None


def test_changing_a_definition_invalidates_earlier_verification(env):
    assert _ask(env) is not None
    run(r.create_term(r.TermIn(term="Revenue", definition="Now excludes refunds"), org=env.org, user=env.user))
    assert _ask(env) is None


def test_never_reused_for_users_with_access_rules(env, monkeypatch):
    import data_permissions
    monkeypatch.setattr(data_permissions, "_get_active_rules", lambda *a, **k: [{"rule_type": "row"}])
    assert _ask(env) is None


def test_lookup_failure_falls_back_to_a_fresh_run(env, monkeypatch):
    import data_permissions
    def boom(*a, **k): raise RuntimeError("db down")
    monkeypatch.setattr(data_permissions, "_get_active_rules", boom)
    assert _ask(env) is None
