import asyncio
from functools import wraps
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import engine
from src.core.models import RunConfig


def async_test(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))

    return wrapped


class FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector
        self.first = self

    async def count(self):
        if self.selector in self.page.invalid_selectors:
            raise ValueError(f"Invalid selector: {self.selector}")
        return self.page.locator_counts.get(self.selector, 1)

    async def fill(self, value):
        self.page.filled.append((self.selector, value))


class FakeMouse:
    def __init__(self, page):
        self.page = page

    async def click(self, x, y):
        self.page.mouse_actions.append(("click", x, y))

    async def dblclick(self, x, y):
        self.page.mouse_actions.append(("double_click", x, y))

    async def move(self, x, y):
        self.page.mouse_actions.append(("move", x, y))

    async def down(self):
        self.page.mouse_actions.append(("down",))

    async def up(self):
        self.page.mouse_actions.append(("up",))


class FakeKeyboard:
    def __init__(self, page):
        self.page = page

    async def press(self, key):
        self.page.keys.append(key)


class FakePage:
    def __init__(self):
        self.listeners = {}
        self.goto_error = None
        self.mouse = FakeMouse(self)
        self.keyboard = FakeKeyboard(self)
        self.invalid_selectors = set()
        self.locator_counts = {}
        self.hit_test = "ok"
        self.evaluate_delay = 0
        self.hang_probe = False
        self.hang_hit_test = False
        self.probe_cancelled = False
        self.hit_test_cancelled = False
        self.goto_hook = None
        self.mouse_actions = []
        self.keys = []
        self.filled = []
        self.viewports = []
        self.screenshots = []
        self.hang_screenshot = False
        self.screenshot_cancelled = False
        self.closed = False

    def on(self, event, listener):
        self.listeners.setdefault(event, []).append(listener)

    def emit(self, event, value=None):
        for listener in self.listeners.get(event, []):
            listener(value)

    async def goto(self, target):
        if self.goto_error:
            raise self.goto_error
        if self.goto_hook:
            self.goto_hook(self)

    def locator(self, selector):
        return FakeLocator(self, selector)

    async def evaluate(self, expression, argument=None):
        if expression == "1":
            if self.hang_probe:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.probe_cancelled = True
                    raise
            if self.evaluate_delay:
                await asyncio.sleep(self.evaluate_delay)
            return 1
        if self.hang_hit_test:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.hit_test_cancelled = True
                raise
        return self.hit_test

    async def set_viewport_size(self, viewport):
        self.viewports.append(viewport)

    async def screenshot(self, *, path):
        if self.hang_screenshot:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.screenshot_cancelled = True
                raise
        self.screenshots.append(path)
        Path(path).write_bytes(b"fake screenshot")

    async def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, page):
        self.page = page
        self.offline_states = []

    async def new_page(self):
        return self.page

    async def set_offline(self, offline):
        self.offline_states.append(offline)


class FakeBrowser:
    def __init__(self, context):
        self.context = context
        self.closed = False
        self.contexts = [context]
        self.fail_launch = False
        self.fail_channels = set()

    async def new_context(self, *, viewport):
        return self.context

    async def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, browser):
        self.browser = browser
        self.launched = []
        self.connected = []

    async def launch(self, *, headless, channel=None):
        self.launched.append({"headless": headless, "channel": channel})
        if self.browser.fail_launch or channel in self.browser.fail_channels:
            raise RuntimeError(f"{channel or 'playwright'} browser unavailable")
        return self.browser

    async def connect_over_cdp(self, endpoint):
        self.connected.append(endpoint)
        return self.browser


class FakePlaywright:
    def __init__(self, browser):
        self.chromium = FakeChromium(browser)
        self.stopped = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.stopped = True


class FakePlaywrightFactory:
    def __init__(self, playwright):
        self.playwright = playwright

    def __call__(self):
        return self.playwright


@pytest.fixture
def harness(monkeypatch):
    page = FakePage()
    context = FakeContext(page)
    browser = FakeBrowser(context)
    playwright = FakePlaywright(browser)
    monkeypatch.setattr(engine, "async_playwright", FakePlaywrightFactory(playwright))
    return page, context, browser, playwright


def config(**overrides):
    values = {
        "target_mode": "web",
        "target": "http://localhost:5173",
        "action_count": 50,
        "delay_ms": 5,
        "seed": 47,
        "weights": {"keyboard": 1},
        "exclude_selectors": [],
        "continue_on_error": False,
    }
    values.update(overrides)
    return RunConfig(**values)


@async_test
async def test_same_seed_produces_same_ordered_action_records(harness, monkeypatch, tmp_path):
    first_page = harness[0]
    first = await engine.run_test(config(), report_dir=tmp_path)
    first_stream = [(action.kind, action.params) for action in first.actions]

    second_page = FakePage()
    second_context = FakeContext(second_page)
    second_browser = FakeBrowser(second_context)
    second_playwright = FakePlaywright(second_browser)
    monkeypatch.setattr(engine, "async_playwright", FakePlaywrightFactory(second_playwright))
    second = await engine.run_test(config(), report_dir=tmp_path)

    assert first.status == second.status == "PASSED"
    assert first_stream == [(action.kind, action.params) for action in second.actions]
    assert len(first.actions) == 50
    assert first_page.keys


@async_test
async def test_registers_listeners_and_classifies_browser_faults_before_navigation(harness, tmp_path):
    page = harness[0]

    def emit_faults(current_page):
        current_page.emit("pageerror", RuntimeError("uncaught"))
        current_page.emit("console", type("Message", (), {"type": lambda self: "error", "text": lambda self: "console broke"})())
        request = type("Request", (), {"failure": property(lambda self: "net::ERR_FAILED"), "url": property(lambda self: "http://bad.test")})()
        current_page.emit("requestfailed", request)
        current_page.emit("crash")
        current_page.emit("close")

    page.goto_hook = emit_faults
    events = []

    async def on_event(event):
        events.append(event)

    report = await engine.run_test(config(), on_event=on_event, report_dir=tmp_path)

    assert report.status == "CRASHED"
    assert {error["type"] for error in report.errors} >= {
        "PageError", "ConsoleError", "RequestFailed", "PageCrash", "PageClosed"
    }
    assert {event.event_type for event in events} >= {"error"}
    assert page.listeners["pageerror"] and page.listeners["console"]
    assert page.listeners["requestfailed"] and page.listeners["crash"]
    assert page.listeners["close"]


@async_test
async def test_click_and_drag_coordinates_are_clamped_to_configured_viewport(harness, tmp_path):
    page = harness[0]

    report = await engine.run_test(
        config(weights={"click": 1, "drag": 1}, viewport=(320, 240), seed=47), report_dir=tmp_path
    )

    assert {action.kind for action in report.actions} >= {"click", "drag"}
    for action in report.actions:
        if action.kind in {"click", "double_click"}:
            assert 0 <= action.params["x"] < 320
            assert 0 <= action.params["y"] < 240
        elif action.kind == "drag":
            assert all(0 <= action.params[key] < limit for key, limit in (
                ("start_x", 320), ("end_x", 320), ("start_y", 240), ("end_y", 240)
            ))
    assert all(
        0 <= action[1] < 320 and 0 <= action[2] < 240
        for action in page.mouse_actions
        if action[0] == "click"
    )


@async_test
async def test_excluded_hit_targets_are_not_clicked(harness, tmp_path):
    page = harness[0]
    page.hit_test = "excluded"

    report = await engine.run_test(
        config(weights={"click": 1}, exclude_selectors=[".protected"]), report_dir=tmp_path
    )

    assert report.actions[0].result == "skipped"
    assert "excluded" in report.actions[0].error
    assert not page.mouse_actions


@async_test
async def test_invalid_exclude_selector_is_recorded_and_skipped_not_fatal(harness, tmp_path):
    page = harness[0]
    page.invalid_selectors.add("[")

    report = await engine.run_test(
        config(weights={"click": 1}, exclude_selectors=["["]), report_dir=tmp_path
    )

    assert report.status == "PASSED"
    assert any(error["type"] == "InvalidSelector" for error in report.errors)
    assert report.actions[0].result == "ok"


@async_test
async def test_missing_actionable_element_is_recorded_as_skip(harness, tmp_path):
    page = harness[0]
    page.hit_test = "missing"

    report = await engine.run_test(config(weights={"click": 1}), report_dir=tmp_path)

    assert report.actions[0].result == "skipped"
    assert "target" in report.actions[0].error
    assert not page.mouse_actions


@async_test
async def test_probe_over_two_seconds_is_a_bounded_main_thread_freeze(harness, tmp_path):
    page = harness[0]
    page.evaluate_delay = 2.01

    report = await engine.run_test(config(), report_dir=tmp_path)

    assert report.status == "CRASHED"
    assert report.errors[0]["type"] == "MainThreadFreeze"
    assert report.metrics["evaluate_latency_ms"][0] > 2000
    assert page.screenshots


@async_test
async def test_hung_probe_is_cancelled_at_the_bound(harness, monkeypatch, tmp_path):
    page = harness[0]
    monkeypatch.setattr(engine, "EVALUATE_TIMEOUT_SECONDS", 0.04)
    page.hang_probe = True

    started = asyncio.get_running_loop().time()
    report = await engine.run_test(config(), report_dir=tmp_path)

    assert report.status == "CRASHED"
    assert report.errors[0]["type"] == "MainThreadFreeze"
    assert page.probe_cancelled
    assert asyncio.get_running_loop().time() - started < 0.15
    assert report.finished_at is not None


@async_test
async def test_hung_pre_action_hit_test_is_bounded_and_cleans_up(harness, monkeypatch, tmp_path):
    page, _context, browser, playwright = harness
    monkeypatch.setattr(engine, "EVALUATE_TIMEOUT_SECONDS", 0.04)
    page.hang_hit_test = True
    page.hang_screenshot = True

    report = await asyncio.wait_for(
        engine.run_test(config(weights={"click": 1}), report_dir=tmp_path),
        timeout=0.15,
    )

    assert report.status == "CRASHED"
    assert report.actions[0].result == "error"
    assert page.hit_test_cancelled
    assert page.screenshot_cancelled
    assert any(error["type"] == "ScreenshotError" for error in report.errors)
    assert browser.closed and playwright.stopped
    assert report.finished_at is not None


@async_test
async def test_stop_interrupts_action_delay_and_restores_offline_state(harness, tmp_path):
    page, context, browser, playwright = harness
    stop_event = asyncio.Event()
    cfg = config(weights={"offline": 1}, action_count=50, delay_ms=200, seed=1)

    async def stop_after_offline(_event):
        if context.offline_states == [True]:
            stop_event.set()

    started = asyncio.get_running_loop().time()
    report = await engine.run_test(cfg, on_event=stop_after_offline, stop_event=stop_event, report_dir=tmp_path)
    elapsed = asyncio.get_running_loop().time() - started

    assert report.status == "STOPPED"
    assert len(report.actions) == 1
    assert elapsed < 0.15
    assert context.offline_states[-1] is False
    assert browser.closed and playwright.stopped


@async_test
async def test_web_launch_falls_back_from_managed_chromium_to_chrome_then_edge(harness, tmp_path):
    _, _, browser, playwright = harness
    browser.fail_channels.update({None, "chrome"})

    report = await engine.run_test(config(), report_dir=tmp_path)

    assert report.status == "PASSED"
    assert report.metrics["browser"] == "Microsoft Edge"
    assert playwright.chromium.launched == [
        {"headless": True, "channel": None},
        {"headless": True, "channel": "chrome"},
        {"headless": True, "channel": "msedge"},
    ]


@async_test
async def test_web_launch_reports_error_after_all_browser_options_fail(harness, tmp_path):
    _, _, browser, playwright = harness
    browser.fail_launch = True

    report = await engine.run_test(config(), report_dir=tmp_path)

    assert report.status == "CRASHED"
    assert playwright.chromium.launched == [
        {"headless": True, "channel": None},
        {"headless": True, "channel": "chrome"},
        {"headless": True, "channel": "msedge"},
    ]
    assert any("msedge browser unavailable" in error["message"] for error in report.errors)


@async_test
async def test_electron_mode_connects_to_cdp_endpoint(harness, tmp_path):
    browser = harness[2]
    playwright = harness[3]
    report = await engine.run_test(
        config(target_mode="electron", target="http://localhost:9222", action_count=50),
        report_dir=tmp_path,
    )

    assert report.status == "PASSED"
    assert playwright.chromium.connected == ["http://localhost:9222"]
    assert playwright.chromium.launched == []
    assert not browser.closed
    assert harness[0].closed


def test_buggy_target_fixture_has_button_with_deliberate_uncaught_error():
    fixture = Path(__file__).parent / "fixtures" / "buggy_target.html"
    html = fixture.read_text(encoding="utf-8")

    assert '<button' in html.lower()
    assert 'throw new Error("deliberate fixture failure")' in html
    assert "onclick" in html.lower()


@async_test
async def test_emits_action_progress_and_metric_events(harness, tmp_path):
    events = []

    async def on_event(event):
        events.append(event)

    report = await engine.run_test(config(action_count=50), on_event=on_event, report_dir=tmp_path)

    assert report.status == "PASSED"
    assert {event.event_type for event in events} >= {"action", "progress", "metric"}
    assert len([event for event in events if event.event_type == "action"]) == 50


@async_test
async def test_startup_navigation_failure_still_cleans_up_browser(harness, tmp_path):
    page, context, browser, playwright = harness
    page.goto_error = RuntimeError("navigation failed")

    report = await engine.run_test(config(), report_dir=tmp_path)

    assert report.status == "CRASHED"
    assert any(error["type"] == "EngineError" for error in report.errors)
    assert browser.closed
    assert playwright.stopped
    assert report.finished_at is not None


@async_test
async def test_screenshot_failure_does_not_erase_fault_report(harness, tmp_path):
    page = harness[0]
    page.goto_hook = lambda current_page: current_page.emit("pageerror", RuntimeError("bad app"))

    async def fail_screenshot(*, path):
        raise OSError("disk unavailable")

    page.screenshot = fail_screenshot
    report = await engine.run_test(config(), report_dir=tmp_path)

    assert report.status == "CRASHED"
    assert any(error["type"] == "PageError" for error in report.errors)
    assert any(error["type"] == "ScreenshotError" for error in report.errors)
    assert report.screenshot_path is None
