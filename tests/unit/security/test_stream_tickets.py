"""Unit tests for src.web.stream_tickets: single use, path and caller binding, expiry, the cap."""

import pytest

from src.web import stream_tickets
from src.web.stream_tickets import StreamTickets, TicketStoreFull, is_stream_path

STREAM = "/api/automation/events"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_ticket_opens_its_stream_once():
    tickets = StreamTickets()
    ticket = tickets.mint(STREAM, "phone")
    assert tickets.redeem(ticket, STREAM, "phone") is True
    assert tickets.redeem(ticket, STREAM, "phone") is False


def test_an_unknown_ticket_is_refused():
    assert StreamTickets().redeem("nope", STREAM, "phone") is False


def test_a_ticket_is_bound_to_its_path_and_caller_and_a_miss_spends_it():
    tickets = StreamTickets()
    ticket = tickets.mint(STREAM, "phone")
    assert tickets.redeem(ticket, "/api/audio/session/s1/events", "phone") is False
    assert tickets.redeem(ticket, STREAM, "phone") is False

    other = tickets.mint(STREAM, "phone")
    assert tickets.redeem(other, STREAM, "someone-else") is False
    assert tickets.redeem(other, STREAM, "phone") is False


def test_a_ticket_expires():
    clock = _Clock()
    tickets = StreamTickets(ttl_s=30.0, clock=clock)
    ticket = tickets.mint(STREAM, "phone")
    clock.now += 31.0
    assert tickets.redeem(ticket, STREAM, "phone") is False


def test_a_full_store_refuses_a_new_ticket_until_some_expire(monkeypatch):
    monkeypatch.setattr(stream_tickets, "MAX_OUTSTANDING", 2)
    clock = _Clock()
    tickets = StreamTickets(ttl_s=30.0, clock=clock)
    first = tickets.mint(STREAM, "phone")
    tickets.mint(STREAM, "phone")
    with pytest.raises(TicketStoreFull):
        tickets.mint(STREAM, "phone")
    assert tickets.redeem(first, STREAM, "phone") is True
    tickets.mint(STREAM, "phone")  # the redeemed one freed its slot


def test_only_the_event_streams_are_ticketed():
    assert is_stream_path("/api/automation/events")
    assert is_stream_path("/api/audio/session/abc-123/events")
    assert not is_stream_path("/api/inventory")
    assert not is_stream_path("/api/audio/session/a/b/events")
    assert not is_stream_path("/api/automation/events/extra")
