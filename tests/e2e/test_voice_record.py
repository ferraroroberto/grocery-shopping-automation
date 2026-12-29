"""Audit > Voice recording: the shared rec-wave strip on a synthetic mic stream."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from tests.e2e._helpers import LOADED_JS, goto_mode

# A tone through an AudioContext stands in for the mic (no hardware, no recording);
# every context the page opens is counted so a second one per take shows up.
# `__takeErrors` collects what the page swallows, so a take that never starts says why.
FAKE_MIC = """
(() => {
  window.__contexts = [];
  window.__takeErrors = [];
  addEventListener("unhandledrejection", (e) => window.__takeErrors.push(String(e.reason)));
  addEventListener("error", (e) => window.__takeErrors.push(String(e.message)));
  // An engine that leaves navigator.mediaDevices undefined still gets the fake mic.
  if (!navigator.mediaDevices) Object.defineProperty(navigator, "mediaDevices", { value: {}, configurable: true });
  const Real = window.AudioContext;
  if (Real && !window.__noAudioContext) {
    window.AudioContext = class extends Real {
      constructor(...args) { super(...args); window.__contexts.push(this); }
    };
  }
  // Defined on the object itself, so an engine whose own getUserMedia is read-only or lives on the
  // prototype still answers with the fake instead of its real (permission-gated) one. The app maps
  // every rejection to "Mic permission denied", so a throw in the fake is recorded here first.
  Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
    configurable: true,
    writable: true,
    value: async () => {
      try {
        const Ctx = Real || window.webkitAudioContext;
        const ctx = new Ctx();
        const osc = ctx.createOscillator();
        const dest = ctx.createMediaStreamDestination();
        osc.connect(dest);
        osc.start();
        return dest.stream;
      } catch (e) {
        window.__takeErrors.push("fake mic: " + String(e));
        throw e;
      }
    },
  });
  if (window.__noAudioContext) { delete window.AudioContext; delete window.webkitAudioContext; }
})();
"""


SPOKEN = "en la nevera, dos yogures."


def _fulfil(route, body) -> None:
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def _stub_voice_service(page, finish: dict | None = None) -> None:
    page.route("**/api/audio/health", lambda r: _fulfil(r, {"hub_ok": True, "whisper_ok": True, "voice_ok": True}))
    page.route("**/api/audio/session", lambda r: _fulfil(r, {"session_id": "fake"}))
    page.route("**/api/audio/session/fake/chunk", lambda r: _fulfil(r, {}))
    page.route("**/api/audio/session/fake/events", lambda r: r.abort())
    page.route("**/api/audio/session/fake/finish**", lambda r: _fulfil(r, finish or {"silent": True}))


def _grant_microphone(page) -> None:
    """Grant the app origin the microphone where the engine has the permission to give.

    macOS WebKit refuses a take with "Mic permission denied" unless the context holds the grant;
    an engine without a `microphone` permission (Playwright's Windows WebKit build) rejects the
    name, and there the fake mic alone suffices."""
    origin = "/".join(page.url.split("/", 3)[:3])
    try:
        page.context.grant_permissions(["microphone"], origin=origin)
    except PlaywrightError:
        pass


def _start_take(page, *, no_audio_context: bool = False, finish: dict | None = None) -> None:
    # A take needs MediaRecorder and AudioContext; Playwright's Windows WebKit build ships neither,
    # so there the take cannot start, which is the engine's gap and not the app's.
    if not page.evaluate("typeof MediaRecorder !== 'undefined' && typeof AudioContext !== 'undefined'"):
        pytest.skip("this browser engine has no MediaRecorder / AudioContext, so no take can start")
    if no_audio_context:
        page.add_init_script("window.__noAudioContext = true;")
    page.add_init_script(FAKE_MIC)
    _stub_voice_service(page, finish)
    _grant_microphone(page)
    page.reload()
    page.wait_for_selector("[data-tab='audit']")
    page.wait_for_function(LOADED_JS)
    goto_mode(page, "audio")
    page.locator("#record-toggle").click()
    try:
        page.locator("#voice-live").wait_for(state="visible", timeout=15000)
    except PlaywrightTimeout:
        status = page.locator("#audio-status").inner_text()
        errors = page.evaluate("window.__takeErrors")
        raise AssertionError(f"the take never started: status={status!r}, page errors={errors}") from None


def _check_waveform_on_one_audio_context(page):
    _start_take(page)
    host = page.locator("#voice-wave")
    host.locator(".rec-wave").wait_for()
    page.wait_for_function("document.querySelector('#voice-wave').dataset.recWaveState === 'live'")
    assert host.locator(".rec-wave-bars > i").count() == 40
    assert page.locator("#voice-timer").inner_text().startswith("0:00")
    # The strip reads the take's stream: the tone lifts at least one bar off its sliver.
    page.wait_for_function(
        "[...document.querySelectorAll('#voice-wave .rec-wave-bars > i')]"
        ".some((bar) => parseFloat(bar.style.transform.replace('scaleY(', '')) > 0.2)"
    )
    # The fake mic builds its context unwrapped, so the one counted is the take's own.
    assert page.evaluate("window.__contexts.length") == 1
    # A hop to Manual and back re-attaches the strip on the same context.
    page.locator("#pane-audit [data-mode='audit']").click()
    page.locator("#pane-audit [data-mode='audio']").click()
    page.locator("#voice-wave .rec-wave").wait_for()
    assert page.evaluate("window.__contexts.length") == 1

    page.locator("#record-toggle").click()
    page.wait_for_function("!document.querySelector('#voice-wave .rec-wave')")
    page.wait_for_function("window.__contexts.every((c) => c.state === 'closed')")
    assert page.locator("#voice-wave .rec-wave").count() == 0


def _check_timer_runs_without_audio_context(page):
    _start_take(page, no_audio_context=True)
    assert page.locator("#voice-wave .rec-wave").count() == 0
    first = page.locator("#voice-timer").inner_text()
    page.wait_for_function(
        "(first) => document.querySelector('#voice-timer').textContent !== first", arg=first, timeout=5000
    )
    assert "saved on the PC" in page.locator("#voice-timer").inner_text()
    page.locator("#record-toggle").click()


@pytest.mark.e2e
def test_voice_take_shows_the_waveform_and_runs_the_timer(page, browser, server):
    """A take shows the shared waveform on one audio context, and where the browser has
    no AudioContext the take still runs its timer. The second take is a fresh page:
    it carries none of the first take's init scripts."""
    _check_waveform_on_one_audio_context(page)
    no_audio = browser.new_page(viewport={"width": 1100, "height": 950})
    try:
        no_audio.goto(server.url)
        _check_timer_runs_without_audio_context(no_audio)
    finally:
        no_audio.close()



def _check_record_sits_in_the_card(page) -> None:
    """Record is the first action of the Voice audit card, in flow with it: nothing
    pinned to the pane's foot, and nothing painted over it."""
    assert page.locator("#voice-glance .voice-actions #record-toggle").count() == 1
    assert page.locator(".voice-record-bar").count() == 0
    geometry = page.evaluate(
        """() => {
          const toggle = document.querySelector('#record-toggle');
          const card = document.querySelector('#voice-glance').getBoundingClientRect();
          const r = toggle.getBoundingClientRect();
          const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          return {position: getComputedStyle(toggle.closest('.voice-take')).position,
                  inCard: r.top >= card.top && r.bottom <= card.bottom,
                  onTop: !!hit?.closest('#record-toggle')};
        }"""
    )
    assert geometry == {"position": "static", "inCard": True, "onTop": True}, geometry


@pytest.mark.e2e
def test_record_sits_in_the_card_and_stop_matches_on_its_own(browser, server):
    """On a touch phone Record sits in the Voice audit card, not pinned to the pane's
    foot; Stop transcribes the take and matches it without a Match tap."""
    phone = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    errors: list[str] = []
    phone.on("pageerror", lambda exc: errors.append(str(exc)))
    matched = []

    def match(route):
        matched.append(route.request.post_data_json)
        _fulfil(route, {"items": [], "zones_mentioned": [], "unmatched_mentions": [], "model": "gemini_pro"})

    try:
        phone.route("**/api/audio/match", match)
        phone.goto(server.url)
        _start_take(phone, finish={"transcript": SPOKEN})
        _check_record_sits_in_the_card(phone)
        phone.locator("#record-toggle").click()
        phone.locator("#voice-results").wait_for()
        assert matched and matched[0]["transcript"] == SPOKEN
        assert phone.input_value("#transcript") == SPOKEN
        assert phone.locator("#record-toggle").inner_text().strip() == "Record"
        assert errors == [], f"JS errors: {errors}"
    finally:
        phone.close()


# A recorder that emits a numbered chunk every 100 ms while recording and nothing while
# paused, as a real one does; every chunk it hands the page is also logged on `window`.
FAKE_RECORDER = """
(() => {
  window.__emitted = [];
  window.__sent = [];
  // Playwright cannot read a Blob body on every engine, so the page reports what it sends.
  const realFetch = window.fetch.bind(window);
  window.fetch = async (url, init) => {
    if (String(url).endsWith("/chunk") && init && init.body) window.__sent.push(await init.body.text());
    return realFetch(url, init);
  };
  window.__takeErrors = [];
  addEventListener("unhandledrejection", (e) => window.__takeErrors.push(String(e.reason)));
  addEventListener("error", (e) => window.__takeErrors.push(String(e.message)));
  const stream = { getTracks: () => [{ stop() {} }] };
  if (!navigator.mediaDevices) Object.defineProperty(navigator, "mediaDevices", { value: {}, configurable: true });
  Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
    configurable: true, writable: true, value: async () => { window.__takeErrors.push("fake mic asked"); return stream; },
  });
  // Redefined rather than deleted: an engine whose AudioContext is not deletable would
  // otherwise open a real context on this stream-less fake.
  for (const name of ["AudioContext", "webkitAudioContext"]) {
    Object.defineProperty(window, name, { value: undefined, configurable: true, writable: true });
  }
  window.MediaRecorder = class {
    static isTypeSupported() { return true; }
    constructor(_stream, options) {
      this.state = "inactive";
      this.mimeType = (options && options.mimeType) || "audio/webm";
    }
    _emit() {
      const chunk = "c" + (window.__emitted.length + 1);
      window.__emitted.push(chunk);
      this.ondataavailable({ data: new Blob([chunk], { type: this.mimeType }) });
    }
    start() {
      this.state = "recording";
      this._timer = setInterval(() => { if (this.state === "recording") this._emit(); }, 100);
    }
    requestData() { if (this.state !== "inactive") this._emit(); }
    pause() { this.state = "paused"; }
    resume() { this.state = "recording"; }
    stop() {
      this._emit();
      clearInterval(this._timer);
      this.state = "inactive";
      this.onstop();
    }
  };
})();
"""


def _pause_resume_take(page, calls: dict, console_lines: list[str]) -> None:
    page.add_init_script(FAKE_RECORDER)
    _stub_voice_service(page, {"transcript": SPOKEN})
    page.route("**/api/audio/session", lambda r: (calls["sessions"].append(1), _fulfil(r, {"session_id": "fake"})))
    page.route(
        "**/api/audio/session/fake/chunk",
        lambda r: _fulfil(r, {}),
    )
    page.route("**/api/audio/session/fake/finish**", lambda r: (calls["finishes"].append(1), _fulfil(r, {"transcript": SPOKEN})))
    page.route(
        "**/api/audio/match",
        lambda r: _fulfil(r, {"items": [], "zones_mentioned": [], "unmatched_mentions": [], "model": "gemini_pro"}),
    )
    page.on("console", lambda msg: console_lines.append(msg.text) if msg.type == "info" else None)
    _grant_microphone(page)
    page.reload()
    page.wait_for_selector("[data-tab='audit']")
    page.wait_for_function(LOADED_JS)
    goto_mode(page, "audio")

    page.locator("#record-toggle").click()
    try:
        page.locator("#voice-live").wait_for(state="visible", timeout=15000)
    except PlaywrightTimeout:
        status = page.locator("#audio-status").inner_text()
        errors = page.evaluate("window.__takeErrors")
        raise AssertionError(f"the take never started: status={status!r}, page notes={errors}") from None
    assert page.locator("#record-toggle").inner_text().strip() == "Stop"
    assert page.locator("#record-pause").is_visible()
    assert page.locator("#record-resume").is_hidden()
    page.wait_for_function("window.__emitted.length >= 3")

    for _ in range(2):
        page.locator("#record-pause").click()
        page.locator("#record-resume").wait_for(state="visible")
        assert page.locator("#record-pause").is_hidden()
        assert page.locator("#record-toggle").inner_text().strip() == "Stop"
        assert page.locator("#voice-timer").inner_text().startswith("Paused")
        assert "Paused" in page.locator("#audio-status").inner_text()
        frozen_clock = page.locator("#voice-timer").inner_text().split("·")[1].strip()
        emitted = page.evaluate("window.__emitted.length")
        page.wait_for_timeout(2300)
        # Nothing recorded and nothing sent while paused; the clock has not moved.
        assert page.evaluate("window.__emitted.length") == emitted
        assert page.locator("#voice-timer").inner_text().split("·")[1].strip() == frozen_clock
        page.locator("#record-resume").click()
        page.locator("#record-pause").wait_for(state="visible")
        assert page.locator("#record-resume").is_hidden()
        assert not page.locator("#voice-timer").inner_text().startswith("Paused")
        page.wait_for_function(f"window.__emitted.length >= {emitted + 2}")

    page.locator("#record-toggle").click()
    page.locator("#voice-results").wait_for()


@pytest.mark.e2e
def test_a_take_pauses_and_resumes_as_one_recording(page):
    """Pause and Resume, twice, on a fake MediaRecorder and the real chunk path: one
    session, every chunk the recorder produced (the flush at each pause included) sent
    in order, one finish, and an info line per pause and resume."""
    calls: dict = {"sessions": [], "finishes": []}
    console_lines: list[str] = []
    _pause_resume_take(page, calls, console_lines)

    emitted = page.evaluate("window.__emitted")
    assert len(calls["sessions"]) == 1 and len(calls["finishes"]) == 1
    assert page.evaluate("window.__sent") == emitted, "a chunk was lost or reordered across a pause"
    assert page.input_value("#transcript") == SPOKEN
    assert page.locator("#record-toggle").inner_text().strip() == "Record"
    assert page.locator("#record-pause").is_hidden() and page.locator("#record-resume").is_hidden()
    assert sum("voice take paused" in line for line in console_lines) == 2
    assert sum("voice take resumed" in line for line in console_lines) == 2
