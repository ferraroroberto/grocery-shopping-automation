"""Single-use tickets for the event streams a browser opens with ``EventSource``.

``EventSource`` cannot send an ``Authorization`` header, and a bearer token in the URL would sit in
logs, history and Referer headers as a reusable credential. A signed-in page instead asks for a
ticket over an authenticated request and opens the stream with that:

- random, so it cannot be guessed;
- short-lived, so a copy lifted from a log has expired before anyone can use it;
- bound to the one stream path and the caller it was minted for;
- redeemed once: the first open consumes it, so a replay is refused.

The store is in memory and bounded; a full store refuses a new ticket rather than forgetting a live one.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections.abc import Callable

TICKET_TTL_S = 30.0
MAX_OUTSTANDING = 256

# The only paths a ticket opens: the two server-sent-event streams the page reads.
_STREAM_PATHS = (
    re.compile(r"^/api/automation/events$"),
    re.compile(r"^/api/audio/session/[^/]+/events$"),
)


class TicketStoreFull(Exception):
    """Too many tickets are outstanding for a new one to be minted."""


def is_stream_path(path: str) -> bool:
    """Whether ``path`` is an event stream a ticket may open."""
    return any(pattern.match(path) for pattern in _STREAM_PATHS)


class StreamTickets:
    """The outstanding tickets: ``mint`` issues one, ``redeem`` consumes it."""

    def __init__(self, ttl_s: float = TICKET_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl_s = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        self._live: dict[str, tuple[str, str, float]] = {}

    def _drop_expired(self, now: float) -> None:
        for ticket in [t for t, (_, _, expires) in self._live.items() if expires <= now]:
            del self._live[ticket]

    def mint(self, path: str, caller: str) -> str:
        """A ticket that opens ``path`` once for ``caller``; raises ``TicketStoreFull`` at the cap."""
        now = self._clock()
        with self._lock:
            self._drop_expired(now)
            if len(self._live) >= MAX_OUTSTANDING:
                raise TicketStoreFull(f"{MAX_OUTSTANDING} tickets outstanding")
            ticket = secrets.token_urlsafe(32)
            self._live[ticket] = (path, caller, now + self._ttl_s)
            return ticket

    def redeem(self, ticket: str, path: str, caller: str) -> bool:
        """Consume ``ticket``; true only for the path and caller it was minted for, inside its lifetime.

        A wrong path or caller still consumes it: a ticket tried against the wrong target is spent.
        """
        now = self._clock()
        with self._lock:
            self._drop_expired(now)
            entry = self._live.pop(ticket, None)
        if entry is None:
            return False
        bound_path, bound_caller, _ = entry
        return bound_path == path and bound_caller == caller


TICKETS = StreamTickets()
