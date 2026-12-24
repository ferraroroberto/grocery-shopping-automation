"""The order watch: pending orders, the confirmation rule and the alert, with fakes only.

No test reads a mailbox, sends a message or reaches a speaker: the mailbox is a list of
invented headers, the HTTP call and the notifier are stand-ins.
"""

from __future__ import annotations

import json
import ssl
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import app.email_poller as email_poller
from src.automation.orders import order_alert, order_watch
from src.automation.orders.order_watch import OrderState, PendingOrder, order_state
from src.notify import NotifierError

FILLED = datetime(2026, 10, 7, 17, 0, tzinfo=timezone.utc)
# Each store's confirmation, from a subdomain of the domain it sends from.
PLACED = {
    store: (f"shop@mail.{order_watch.STORE_DOMAINS[store][0]}", subject)
    for store, subject in {
        "ametller": "Comanda confirmada!",
        "carrefour": "Hemos recibido tu pedido 12345",
        "mercadona": "Confirmed order in Mercadona",
    }.items()
}


def at(minutes: float) -> datetime:
    return FILLED + timedelta(minutes=minutes)


def mail(minutes: float, sender: str, subject: str) -> SimpleNamespace:
    return SimpleNamespace(timestamp=at(minutes).isoformat(), sender_address=sender, subject=subject)


class Watch:
    """The watch over a temp folder: a fake mailbox and two recording channels."""

    def __init__(self, logs_dir):
        self.logs_dir = logs_dir
        self.mails: list = []
        self.error: Exception | None = None
        self.opened = 0
        self.sent: list = []
        self.channels = {"home": self._channel("home"), "telegram": self._channel("telegram")}

    def _channel(self, name):
        def send(order, state, now):
            self.sent.append((name, order.store, state.value))
            return {"ok": True, "detail": ""}

        return send

    def _open(self):
        self.opened += 1
        if self.error:
            raise self.error
        return SimpleNamespace(metadata=lambda search, limit: self.mails, close=lambda: None)

    def fill(self, *stores, minutes=0, wait=60):
        order_watch.record_pending_orders(stores, self.logs_dir, wait, now=at(minutes))

    def tick(self, minutes):
        order_watch.tick(self.logs_dir, self.channels, now=at(minutes), open_mailbox=self._open)

    def status(self, minutes):
        return {o["store"]: o for o in order_watch.orders_status(self.logs_dir, now=at(minutes))}


@pytest.fixture()
def watch(tmp_path):
    return Watch(tmp_path)


# --- the state ----------------------------------------------------------------


# state-machine-proof: cart-order
@pytest.mark.parametrize(("minutes", "facts", "state"), [
    (59, {}, OrderState.PENDING),
    (59, {"checked_at": at(50).isoformat(), "check_ok": False}, OrderState.PENDING),
    (60, {"checked_at": at(60).isoformat(), "check_ok": True}, OrderState.OVERDUE),
    (60, {"checked_at": at(60).isoformat(), "check_ok": False}, OrderState.UNKNOWN),
    (60, {"checked_at": at(58).isoformat(), "check_ok": True}, OrderState.UNKNOWN),  # a read from before proves nothing
    (60, {}, OrderState.UNKNOWN),
    (90, {"confirmed_at": at(70).isoformat(), "check_ok": False}, OrderState.CONFIRMED),
])
def test_order_state(tmp_path, minutes, facts, state):
    order = PendingOrder("mercadona", at(0).isoformat(), at(60).isoformat(), tmp_path / "o.json", **facts)
    assert order_state(order, at(minutes)) is state


# --- the confirmation ---------------------------------------------------------


@pytest.mark.parametrize(("subject", "placed"), [
    ("Comanda confirmada!", True),
    ("Hemos recibido tu pedido", True),
    ("Tu pedido 12345 está confirmado", True),
    ("Confirmación de tu pedido", True),
    ("Confirmed order in Mercadona", True),
    ("Your order is confirmed", True),
    ("We have received your order", True),
    ("We've received your order", True),
    ("Your order is not confirmed", False),
    ("Your order isn't confirmed yet", False),
    ("Order pending, not yet confirmed", False),
    ("Confirmed order cancelled", False),
    ("Confirm your order before it sells out", False),
    ("Your order has been delivered", False),
    ("Your order is being prepared", False),
    ("La comanda està preparada! 🛍️", False),
    ("La comanda ha sigut entregada!", False),
    ("Aviso de pedido 12345 preparado. Carrefour.", False),
    ("Confirma tu pedido antes de que se agote", False),
    ("Tu pedido no está confirmado", False),
    ("Confirmación de pedido cancelado", False),
    ("Factura 12345", False),
    ("", False),
])
def test_only_an_order_placed_subject_confirms(subject, placed):
    assert order_watch.is_order_confirmation(subject) is placed


@pytest.mark.parametrize("store", sorted(PLACED))
def test_a_confirmation_after_the_fill_clears_the_order(watch, store):
    watch.fill(store)
    watch.mails = [mail(20, *PLACED[store])]
    watch.tick(30)
    row = watch.status(30)[store]
    assert (row["state"], row["confirmed_at"]) == ("confirmed", at(20).isoformat())
    watch.tick(120)
    assert watch.sent == [] and watch.opened == 1


@pytest.mark.parametrize("wrong", [
    mail(-1, *PLACED["carrefour"]),  # an earlier order's
    mail(20, *PLACED["ametller"]),  # another store's
    mail(20, "shop@carrefour.es.example.invalid", PLACED["carrefour"][1]),  # not the store's domain
])
def test_an_email_that_is_not_this_orders_leaves_it_pending(watch, wrong):
    watch.fill("carrefour")
    watch.mails = [wrong]
    watch.tick(30)
    assert watch.status(30)["carrefour"]["state"] == "pending"


# --- the deadline -------------------------------------------------------------


def test_no_confirmation_by_the_deadline_alerts_once_on_each_channel(watch):
    watch.fill("carrefour", "ametller")
    watch.mails = [mail(20, *PLACED["ametller"])]
    watch.tick(59)
    assert watch.sent == []
    for minutes in (60, 61, 80, 300):
        watch.tick(minutes)
    assert watch.sent == [("home", "carrefour", "overdue"), ("telegram", "carrefour", "overdue")]
    assert watch.status(300)["carrefour"]["alert"] == {"home": True, "telegram": True}


def test_an_order_placed_after_the_alert_still_turns_confirmed(watch):
    watch.fill("carrefour")
    watch.tick(60)
    watch.mails = [mail(70, *PLACED["carrefour"])]
    watch.tick(76)
    assert watch.status(76)["carrefour"]["state"] == "confirmed"
    assert len(watch.sent) == 2


def test_an_unreadable_mailbox_is_unknown_and_alerts_after_the_grace(watch):
    watch.fill("carrefour")
    watch.error = RuntimeError("secret account detail")
    watch.tick(30)
    row = watch.status(30)["carrefour"]
    assert (row["state"], row["mailbox_ok"]) == ("pending", False)
    watch.tick(60)
    assert watch.status(60)["carrefour"]["state"] == "unknown" and watch.sent == []
    watch.tick(65)
    watch.tick(66)
    assert watch.sent == [("home", "carrefour", "unknown"), ("telegram", "carrefour", "unknown")]


def test_a_store_with_no_known_sender_is_unknown_never_silent(watch):
    watch.fill("corner-shop")
    watch.tick(65)
    assert [sent[2] for sent in watch.sent] == ["unknown", "unknown"]


def test_a_mailbox_error_never_reaches_the_log(watch, caplog):
    watch.fill("carrefour")
    watch.error = RuntimeError("secret account detail")
    watch.mails = [mail(20, PLACED["carrefour"][0], "Invented private subject")]
    with caplog.at_level("INFO"):
        watch.tick(65)
        watch.error = None
        watch.tick(90)
    assert "RuntimeError" in caplog.text
    assert not any(text in caplog.text for text in ("secret", "private", "shop@"))


def test_the_mailbox_is_read_more_often_near_the_deadline(watch):
    watch.fill("carrefour")

    def reads(start, stop):
        before = watch.opened
        for minutes in range(start, stop):
            watch.tick(minutes)
        return watch.opened - before

    assert reads(0, 40) == 4
    assert reads(46, 60) == 7


def test_filling_the_same_store_again_watches_only_the_newer_order(watch):
    watch.fill("carrefour")
    watch.fill("carrefour", minutes=40)
    watch.tick(70)
    assert watch.sent == []
    watch.tick(100)
    assert len(watch.sent) == 2


def test_an_app_that_was_off_at_the_deadline_alerts_when_it_returns(watch):
    watch.fill("carrefour")
    watch.tick(60 * 24 * 4)
    assert len(watch.sent) == 2


def test_an_alert_cut_short_resumes_with_the_channel_left(watch):
    def crash(order, state, now):
        raise KeyboardInterrupt

    watch.fill("carrefour")
    real, watch.channels["telegram"] = watch.channels["telegram"], crash
    with pytest.raises(KeyboardInterrupt):
        watch.tick(60)
    watch.channels["telegram"] = real
    watch.tick(61)
    assert [sent[0] for sent in watch.sent] == ["home", "telegram"]


# --- the channels -------------------------------------------------------------


@pytest.fixture()
def order(tmp_path):
    return PendingOrder("carrefour", at(0).isoformat(), at(60).isoformat(), tmp_path / "o.json")


@pytest.fixture()
def home(monkeypatch):
    """The home app's API: two speakers online, one offline; ``broken`` ones refuse."""
    fake = SimpleNamespace(calls=[], broken=set(), online=["kitchen", "hall"], down=False)

    def fetch(url, *, method, body, tls_context, allow_loopback, **_):
        assert allow_loopback
        if fake.down:
            raise ConnectionError("no answer")
        fake.calls.append((method, url, json.loads(body) if body else None, tls_context))
        rows = [{"entity_id": f"assist_satellite.{n}", "online": True} for n in fake.online]
        rows.append({"entity_id": "assist_satellite.attic", "online": False})
        refused = any(f"satellite.{name}/" in url for name in fake.broken)
        return SimpleNamespace(status=409 if refused else 200, body=json.dumps({"satellites": rows}).encode())

    monkeypatch.setattr(order_alert, "fetch", fetch)
    monkeypatch.setattr(order_alert, "home_announce_url", lambda: "https://127.0.0.1:1")
    return fake


def test_the_announcement_goes_to_every_online_speaker(order, home):
    result = order_alert.announce_at_home(order, OrderState.OVERDUE, at(60))
    assert result == {"ok": True, "detail": "2 of 2 speaker(s) announced"}
    posts = [call for call in home.calls if call[0] == "POST"]
    assert [url for _, url, _, _ in posts] == [
        f"https://127.0.0.1:1/api/ha/satellites/assist_satellite.{name}/announce" for name in ("kitchen", "hall")
    ]
    assert "Carrefour" in posts[0][2]["text"] and "60 minutos" in posts[0][2]["text"]


def test_a_certificate_is_only_skipped_on_this_pc(order, home, monkeypatch):
    order_alert.announce_at_home(order, OrderState.OVERDUE, at(60))
    assert all(tls.verify_mode is ssl.CERT_NONE for *_, tls in home.calls)
    home.calls.clear()
    monkeypatch.setattr(order_alert, "home_announce_url", lambda: "https://home.example.invalid")
    order_alert.announce_at_home(order, OrderState.OVERDUE, at(60))
    assert home.calls and all(tls is None for *_, tls in home.calls)  # None: the full default check


@pytest.mark.parametrize("break_it", [
    lambda home: home.broken.add("hall"),
    lambda home: home.online.clear(),
    lambda home: setattr(home, "down", True),
])
def test_a_failed_announcement_is_reported_as_failed(order, home, break_it):
    break_it(home)
    result = order_alert.announce_at_home(order, OrderState.OVERDUE, at(60))
    assert result["ok"] is False and result["detail"]


@pytest.fixture()
def telegram(monkeypatch):
    fake = SimpleNamespace(texts=[], failures=0)

    def send_text(text):
        if fake.failures:
            fake.failures -= 1
            raise NotifierError("refused")
        fake.texts.append(text)

    monkeypatch.setattr(order_alert, "build_notify_notifier", lambda: SimpleNamespace(send_text=send_text))
    monkeypatch.setattr(order_alert.time, "sleep", lambda _: None)
    return fake


def test_the_telegram_message_is_urgent_and_says_what_the_speakers_did(order, telegram):
    order.alert["home"] = {"ok": False, "detail": "no speaker online"}
    telegram.failures = 2
    assert order_alert.send_telegram(order, OrderState.OVERDUE, at(61))["ok"] is True
    [text] = telegram.texts
    assert "URGENT" in text and "Carrefour" in text and "61 min ago" in text
    assert text.endswith("Home announcement: FAILED.")


def test_an_unknown_order_is_never_worded_as_not_confirmed(order, telegram):
    order_alert.send_telegram(order, OrderState.UNKNOWN, at(65))
    assert "could not check" in telegram.texts[0] and "not confirmed" not in telegram.texts[0]
    assert "no se ha podido comprobar" in order_alert.voice_text(order, OrderState.UNKNOWN, at(65))


def test_a_telegram_that_cannot_be_sent_is_reported_as_failed(order, telegram, monkeypatch):
    telegram.failures = 99
    assert order_alert.send_telegram(order, OrderState.OVERDUE, at(60)) == {"ok": False, "detail": "NotifierError"}
    monkeypatch.setattr(order_alert, "build_notify_notifier", lambda: None)
    assert order_alert.send_telegram(order, OrderState.OVERDUE, at(60))["ok"] is False


# --- the app ------------------------------------------------------------------


def test_the_fills_route_carries_each_stores_order(client, temp_env):
    order_watch.record_pending_orders(["carrefour"], temp_env / "purchase_logs", 60)
    [row] = client.get("/api/automation/fills").json()["orders"]
    assert (row["store"], row["state"], row["alert"]) == ("carrefour", "pending", {})


def test_the_poller_watches_orders_with_polling_off_and_survives_a_failure(monkeypatch):
    passes = []

    def tick(*_):
        passes.append(1)
        raise RuntimeError("invented")

    monkeypatch.setattr(order_watch, "tick", tick)
    monkeypatch.setattr(email_poller, "load_poller_settings", lambda: SimpleNamespace(enabled=False))
    waits = iter([False, False, True])
    monkeypatch.setattr(email_poller, "_stop", SimpleNamespace(wait=lambda _: next(waits)))
    email_poller._poll_loop()
    assert len(passes) == 2
