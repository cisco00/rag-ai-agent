"""
Unit tests for RecommendationsEngine.

Uses the in-memory SQLite engine from conftest.py — no live backend required.
"""
import pytest


# ---------------------------------------------------------------------------
# Import engine (conftest patches models.get_db before this runs)
# ---------------------------------------------------------------------------
from recommendations_engine import RecommendationsEngine  # noqa: E402

ORG = 1


def engine():
    return RecommendationsEngine(org_id=ORG)


# ---------------------------------------------------------------------------
# create()
# ---------------------------------------------------------------------------

class TestCreate:
    def test_returns_dict_with_id(self):
        rec = engine().create(action="Run cohort analysis")
        assert isinstance(rec["id"], int)
        assert rec["id"] > 0

    def test_default_status_is_new(self):
        rec = engine().create(action="Something")
        assert rec["status"] == "new"

    def test_default_priority_is_medium(self):
        rec = engine().create(action="Something")
        assert rec["priority"] == "medium"

    def test_explicit_priority_stored(self):
        rec = engine().create(action="Urgent thing", priority="high")
        assert rec["priority"] == "high"

    def test_invalid_priority_coerced_to_medium(self):
        rec = engine().create(action="x", priority="banana")
        assert rec["priority"] == "medium"

    def test_source_and_source_id_stored(self):
        rec = engine().create(action="x", source="investigation", source_id="inv-001")
        assert rec["source"] == "investigation"
        assert rec["source_id"] == "inv-001"

    def test_rationale_stored(self):
        rec = engine().create(action="x", rationale="Because of Y")
        assert rec["rationale"] == "Because of Y"


# ---------------------------------------------------------------------------
# update_status()
# ---------------------------------------------------------------------------

class TestUpdateStatus:
    def _make(self):
        return engine().create(action="Status test")

    def test_accepted_transition(self):
        rec = self._make()
        updated = engine().update_status(rec["id"], "accepted")
        assert updated["status"] == "accepted"

    def test_in_progress_transition(self):
        rec = self._make()
        updated = engine().update_status(rec["id"], "in_progress")
        assert updated["status"] == "in_progress"

    def test_completed_transition(self):
        rec = self._make()
        updated = engine().update_status(rec["id"], "completed")
        assert updated["status"] == "completed"
        assert updated["completed_at"] is not None

    def test_dismissed_transition(self):
        rec = self._make()
        updated = engine().update_status(rec["id"], "dismissed", dismissed_reason="Not relevant")
        assert updated["status"] == "dismissed"
        assert updated["dismissed_reason"] == "Not relevant"

    def test_invalid_status_raises_value_error(self):
        rec = self._make()
        with pytest.raises(ValueError, match="Invalid status"):
            engine().update_status(rec["id"], "blah")

    def test_nonexistent_raises_lookup_error(self):
        with pytest.raises(LookupError):
            engine().update_status(99999, "accepted")


# ---------------------------------------------------------------------------
# list_recommendations()
# ---------------------------------------------------------------------------

class TestList:
    def test_returns_dict_with_recommendations_and_total(self):
        result = engine().list_recommendations()
        assert "recommendations" in result
        assert "total" in result

    def test_filter_by_status(self):
        eng = engine()
        rec = eng.create(action="Filter status test")
        eng.update_status(rec["id"], "accepted")

        accepted = eng.list_recommendations(status="accepted")
        ids = [r["id"] for r in accepted["recommendations"]]
        assert rec["id"] in ids

    def test_filter_by_priority(self):
        eng = engine()
        eng.create(action="High pri thing", priority="high")
        result = eng.list_recommendations(priority="high")
        for r in result["recommendations"]:
            assert r["priority"] == "high"

    def test_filter_by_source(self):
        eng = engine()
        eng.create(action="Manual rec", source="manual")
        result = eng.list_recommendations(source="manual")
        for r in result["recommendations"]:
            assert r["source"] == "manual"

    def test_pagination(self):
        eng = engine()
        # Create 3 more records
        for i in range(3):
            eng.create(action=f"Pagination rec {i}")
        page = eng.list_recommendations(limit=2, offset=0)
        assert len(page["recommendations"]) <= 2
        assert page["limit"] == 2


# ---------------------------------------------------------------------------
# create_from_investigation()
# ---------------------------------------------------------------------------

class TestCreateFromInvestigation:
    def test_creates_records_for_each_recommendation(self):
        eng = engine()
        inv_id = "inv-unit-test-001"
        recs = eng.create_from_investigation(inv_id, [
            {"action": "Review pricing strategy", "priority": "high"},
            {"action": "Audit top accounts", "rationale": "Churn risk"},
        ])
        assert len(recs) == 2
        for r in recs:
            assert r["source"] == "investigation"
            assert r["source_id"] == inv_id

    def test_deduplication_on_second_import(self):
        eng = engine()
        inv_id = "inv-dedup-002"
        eng.create_from_investigation(inv_id, [{"action": "Action A"}])
        second = eng.create_from_investigation(inv_id, [{"action": "Action A"}])
        # Second call should return empty — already imported
        assert second == []

    def test_empty_list_is_no_op(self):
        eng = engine()
        result = eng.create_from_investigation("inv-empty-003", [])
        assert result == []

    def test_items_without_action_are_skipped(self):
        eng = engine()
        result = eng.create_from_investigation("inv-skip-004", [
            {"rationale": "no action here"},
            {"action": "real action"},
        ])
        assert len(result) == 1
        assert result[0]["action"] == "real action"


# ---------------------------------------------------------------------------
# create_from_insight()
# ---------------------------------------------------------------------------

class TestCreateFromInsight:
    def test_creates_record(self):
        eng = engine()
        rec = eng.create_from_insight("insight-001", "Increase budget by 10%")
        assert rec is not None
        assert rec["source"] == "insight"
        assert rec["source_id"] == "insight-001"

    def test_deduplication(self):
        eng = engine()
        eng.create_from_insight("insight-dup", "action x")
        second = eng.create_from_insight("insight-dup", "action x")
        assert second is None

    def test_empty_action_returns_none(self):
        eng = engine()
        result = eng.create_from_insight("insight-empty", "")
        assert result is None


# ---------------------------------------------------------------------------
# get()
# ---------------------------------------------------------------------------

class TestGet:
    def test_returns_matching_record(self):
        eng = engine()
        rec = eng.create(action="Get me by id")
        fetched = eng.get(rec["id"])
        assert fetched["id"] == rec["id"]
        assert fetched["action"] == "Get me by id"

    def test_nonexistent_returns_none(self):
        assert engine().get(99999) is None


# ---------------------------------------------------------------------------
# assign()
# ---------------------------------------------------------------------------

class TestAssign:
    def test_sets_assignee(self):
        eng = engine()
        rec = eng.create(action="Assign test")
        updated = eng.assign(rec["id"], assigned_to=42)
        assert updated["assigned_to"] == 42

    def test_new_status_becomes_accepted_on_assign(self):
        eng = engine()
        rec = eng.create(action="Auto-accept on assign")
        updated = eng.assign(rec["id"], assigned_to=7)
        assert updated["status"] == "accepted"

    def test_nonexistent_raises(self):
        with pytest.raises(LookupError):
            engine().assign(99999, assigned_to=1)


# ---------------------------------------------------------------------------
# update()
# ---------------------------------------------------------------------------

class TestUpdate:
    def test_updates_action(self):
        eng = engine()
        rec = eng.create(action="Old action")
        updated = eng.update(rec["id"], action="New action")
        assert updated["action"] == "New action"

    def test_updates_priority(self):
        eng = engine()
        rec = eng.create(action="x")
        updated = eng.update(rec["id"], priority="low")
        assert updated["priority"] == "low"

    def test_nonexistent_raises(self):
        with pytest.raises(LookupError):
            engine().update(99999, action="anything")


# ---------------------------------------------------------------------------
# delete()
# ---------------------------------------------------------------------------

class TestDelete:
    def test_delete_removes_record(self):
        eng = engine()
        rec = eng.create(action="Delete me")
        result = eng.delete(rec["id"])
        assert result is True
        assert eng.get(rec["id"]) is None

    def test_delete_nonexistent_returns_false(self):
        result = engine().delete(99999)
        assert result is False
