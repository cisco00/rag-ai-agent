"""Tests for the SSE stream-ticket auth used by GET /investigations/{id}/stream."""
import time
import pytest
from fastapi import HTTPException

from routers import investigations as inv_router


@pytest.fixture(autouse=True)
def _clear_tickets():
    inv_router._stream_tickets.clear()
    yield
    inv_router._stream_tickets.clear()


def test_ticket_round_trip_returns_org():
    t = inv_router._issue_stream_ticket("inv-1", 7)
    assert inv_router._redeem_stream_ticket(t, "inv-1") == 7


def test_ticket_is_single_use():
    t = inv_router._issue_stream_ticket("inv-1", 7)
    inv_router._redeem_stream_ticket(t, "inv-1")
    with pytest.raises(HTTPException) as e:
        inv_router._redeem_stream_ticket(t, "inv-1")
    assert e.value.status_code == 401


def test_ticket_bound_to_investigation():
    t = inv_router._issue_stream_ticket("inv-1", 7)
    with pytest.raises(HTTPException) as e:
        inv_router._redeem_stream_ticket(t, "inv-OTHER")
    assert e.value.status_code == 401


def test_expired_ticket_rejected():
    t = inv_router._issue_stream_ticket("inv-1", 7)
    inv_router._stream_tickets[t]["exp"] = time.monotonic() - 1
    with pytest.raises(HTTPException):
        inv_router._redeem_stream_ticket(t, "inv-1")


@pytest.mark.parametrize("bad", [None, "", "nope"])
def test_missing_or_unknown_ticket_rejected(bad):
    with pytest.raises(HTTPException) as e:
        inv_router._redeem_stream_ticket(bad, "inv-1")
    assert e.value.status_code == 401


def test_expired_tickets_are_purged_on_issue():
    old = inv_router._issue_stream_ticket("a", 1)
    inv_router._stream_tickets[old]["exp"] = time.monotonic() - 1
    inv_router._issue_stream_ticket("b", 1)
    assert old not in inv_router._stream_tickets


def test_org_id_helper_handles_dict_and_object():
    class O: id = 3
    assert inv_router._org_id({"id": 5}) == 5
    assert inv_router._org_id(O()) == 3
