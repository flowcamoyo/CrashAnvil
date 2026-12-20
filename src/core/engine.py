from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import time
import uuid
from typing import Awaitable, Callable

from playwright.async_api import async_playwright

from src.core.models import ActionGenerator, ActionRecord, RunConfig, RunEvent, RunReport


FREEZE_THRESHOLD_MS = 2000
EVALUATE_TIMEOUT_SECONDS = 2.2


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _error_record(kind: str, message: str, **details: object) -> dict[str, object]:
    return {"type": kind, "message": message, "timestamp": _timestamp(), **details}


async def run_test(
    config: RunConfig,
    *,
    on_event: Callable[[RunEvent], Awaitable[None]] | None = None,
    stop_event: asyncio.Event | None = None,
    report_dir: Path = Path("reports"),
) -> RunReport:
    """Execute a seeded browser stress run and return its complete report."""
    config.validate()
    stop_event = stop_event if stop_event is not None else asyncio.Event()
    started_clock = time.monotonic()
    report = RunReport(
        schema_version=1,
        run_id=str(uuid.uuid4()),
        started_at=_timestamp(),
        finished_at=None,
        config=config,
        status="PASSED",
    )
    generator = ActionGenerator(config.seed, config.weights)
    event_tasks: set[asyncio.Task] = set()
    latencies: list[float] = []
    page = context = browser = playwright_manager = None
    critical_fault = False
    offline_enabled = False
    browser_name = None
    cleaning_up = False

    async def emit(event_type: str, **payload: object) -> None:
        if on_event is None:
            return
        event = RunEvent(event_type=event_type, timestamp=_timestamp(), payload=payload)
        try:
            await on_event(event)
        except Exception as exc:
            report.errors.append(_error_record("EventCallbackError", str(exc)))

    def add_error(kind: str, message: str, *, critical: bool = False, **details: object) -> None:
        nonlocal critical_fault
        report.errors.append(_error_record(kind, message, **details))
        if critical:
            critical_fault = True
        if on_event is not None:
            task = asyncio.create_task(emit("error", type=kind, message=message, **details))
            event_tasks.add(task)
            task.add_done_callback(event_tasks.discard)

    def on_page_error(error) -> None:
        add_error("PageError", str(error), critical=True)

    def on_console(message) -> None:
        try:
            level = message.type() if callable(message.type) else message.type
            text = message.text() if callable(message.text) else message.text
        except Exception:
            level, text = "error", str(message)
        if level == "error":
            add_error("ConsoleError", str(text), critical=True)

    def on_request_failed(request) -> None:
        try:
            url = request.url() if callable(request.url) else request.url
            failure = request.failure() if callable(request.failure) else request.failure
        except Exception:
            url, failure = "", str(request)
        add_error("RequestFailed", str(failure or "request failed"), critical=True, url=str(url))

    def on_crash(*_args) -> None:
        add_error("PageCrash", "page crashed", critical=True)

    def on_close(*_args) -> None:
        if not cleaning_up:
            add_error("PageClosed", "page closed unexpectedly", critical=True)

    def subscribe(target_page) -> None:
        target_page.on("pageerror", on_page_error)
        target_page.on("console", on_console)
        target_page.on("requestfailed", on_request_failed)
        target_page.on("crash", on_crash)
        target_page.on("close", on_close)

    async def validated_selectors(target_page) -> list[str]:
        selectors = []
        for selector in config.exclude_selectors:
            try:
                await target_page.locator(selector).count()
            except Exception as exc:
                message = f"Invalid exclude selector {selector!r}: {exc}"
                report.errors.append(_error_record("InvalidSelector", message, selector=selector))
                await emit("error", type="InvalidSelector", message=message, selector=selector)
            else:
                selectors.append(selector)
        return selectors

    async def hit_test(target_page, params: dict[str, object], selectors: list[str]) -> str:
        return await target_page.evaluate(
            """({x, y, endX, endY, selectors}) => {
                const points = [[x, y]];
                if (endX !== undefined && endY !== undefined) points.push([endX, endY]);
                for (const [px, py] of points) {
                    const element = document.elementFromPoint(px, py);
                    if (!element) return 'missing';
                    const actionable = element.closest('button, a, input, select, textarea, canvas, [role="button"], [onclick]');
                    if (!actionable) return 'missing';
                    if (selectors.some(selector => actionable.matches(selector) || actionable.closest(selector))) return 'excluded';
                }
                return 'ok';
            }""",
            {
                "x": params.get("x", params.get("start_x")),
                "y": params.get("y", params.get("start_y")),
                "endX": params.get("end_x"),
                "endY": params.get("end_y"),
                "selectors": selectors,
            },
        )

    async def perform_action(target_page, target_context, kind: str, params: dict[str, object], selectors: list[str]):
        nonlocal offline_enabled
        if kind in ("click", "double_click", "drag"):
            target = await asyncio.wait_for(
                hit_test(target_page, params, selectors),
                timeout=EVALUATE_TIMEOUT_SECONDS,
            )
            if target == "excluded":
                return "skipped", "action target is excluded by a configured selector"
            if target != "ok":
                return "skipped", "no actionable target exists at the generated coordinates"
        if kind == "click":
            await target_page.mouse.click(params["x"], params["y"])
        elif kind == "double_click":
            await target_page.mouse.dblclick(params["x"], params["y"])
        elif kind == "drag":
            await target_page.mouse.move(params["start_x"], params["start_y"])
            await target_page.mouse.down()
            try:
                await target_page.mouse.move(params["end_x"], params["end_y"])
            finally:
                await target_page.mouse.up()
        elif kind == "keyboard":
            await target_page.keyboard.press(params["key"])
        elif kind == "form_input":
            locator = target_page.locator(
                'input:not([type="button"]):not([type="submit"]), textarea, [contenteditable="true"]'
            ).first
            if await locator.count() == 0:
                return "skipped", "no form input target exists"
            await locator.fill(params["value"])
        elif kind == "resize":
            await target_page.set_viewport_size({"width": params["width"], "height": params["height"]})
        elif kind == "offline":
            offline_enabled = bool(params["offline"])
            await target_context.set_offline(offline_enabled)
        return "ok", None

    try:
        playwright_manager = async_playwright()
        playwright = await playwright_manager.__aenter__()
        if config.target_mode == "electron":
            browser = await playwright.chromium.connect_over_cdp(config.target)
            if browser.contexts:
                context = browser.contexts[0]
            else:
                context = await browser.new_context(
                    viewport={"width": config.viewport[0], "height": config.viewport[1]}
                )
            page = await context.new_page()
        else:
            launch_errors = []
            for channel in (None, "chrome", "msedge"):
                try:
                    options = {"headless": True}
                    if channel is not None:
                        options["channel"] = channel
                    browser = await playwright.chromium.launch(**options)
                    browser_name = {None: "Playwright Chromium", "chrome": "Google Chrome", "msedge": "Microsoft Edge"}[channel]
                    break
                except Exception as exc:
                    launch_errors.append(f"{channel or 'Playwright Chromium'}: {exc}")
            if browser is None:
                raise RuntimeError("No supported browser could start: " + " | ".join(launch_errors))
            context = await browser.new_context(
                viewport={"width": config.viewport[0], "height": config.viewport[1]}
            )
            page = await context.new_page()
        if browser_name:
            report.metrics["browser"] = browser_name
            await emit("metric", name="browser", value=browser_name)
        subscribe(page)
        await emit("progress", completed=0, total=config.action_count)
        selectors = await validated_selectors(page)
        await page.goto(config.target)
        await emit("progress", completed=0, total=config.action_count)

        for index in range(config.action_count):
            if stop_event.is_set():
                report.status = "STOPPED"
                report.reason = "stopped by user"
                break
            if critical_fault and not config.continue_on_error:
                report.status = "CRASHED"
                report.reason = "critical page fault"
                break

            kind, params = generator.next_action(index)
            width, height = config.viewport
            if kind in ("click", "double_click"):
                params["x"] = min(max(int(params["x"]), 0), width - 1)
                params["y"] = min(max(int(params["y"]), 0), height - 1)
            elif kind == "drag":
                for coordinate, upper_bound in (
                    ("start_x", width),
                    ("end_x", width),
                    ("start_y", height),
                    ("end_y", height),
                ):
                    params[coordinate] = min(max(int(params[coordinate]), 0), upper_bound - 1)
            action_started = _timestamp()
            try:
                result, error = await perform_action(page, context, kind, params, selectors)
            except Exception as exc:
                result, error = "error", str(exc)
                add_error("ActionError", str(exc), critical=not config.continue_on_error, action_index=index, action=kind)
            record = ActionRecord(index, kind, params, action_started, result, error)
            report.actions.append(record)
            await emit("action", index=index, kind=kind, params=params, result=result, error=error)
            await emit("progress", completed=len(report.actions), total=config.action_count)

            probe_started = time.monotonic()
            try:
                await asyncio.wait_for(page.evaluate("1"), timeout=EVALUATE_TIMEOUT_SECONDS)
                latency_ms = (time.monotonic() - probe_started) * 1000
            except asyncio.TimeoutError:
                latency_ms = (time.monotonic() - probe_started) * 1000
                add_error(
                    "MainThreadFreeze",
                    f"page.evaluate('1') exceeded {EVALUATE_TIMEOUT_SECONDS:.1f} seconds",
                    critical=True,
                    latency_ms=latency_ms,
                )
            except Exception as exc:
                latency_ms = (time.monotonic() - probe_started) * 1000
                add_error("EvaluateError", str(exc), critical=True, latency_ms=latency_ms)
            latencies.append(latency_ms)
            report.metrics["evaluate_latency_ms"] = latencies
            await emit("metric", name="evaluate_latency_ms", value=latency_ms, action_index=index)
            if latency_ms > FREEZE_THRESHOLD_MS and not any(
                error["type"] == "MainThreadFreeze" for error in report.errors
            ):
                add_error(
                    "MainThreadFreeze",
                    f"page.evaluate('1') took {latency_ms:.1f} ms",
                    critical=True,
                    latency_ms=latency_ms,
                )
            if critical_fault and not config.continue_on_error:
                report.status = "CRASHED"
                report.reason = next(
                    (
                        str(error["type"])
                        for error in report.errors
                        if error["type"] in {
                            "PageError", "ConsoleError", "RequestFailed", "PageCrash", "PageClosed",
                            "MainThreadFreeze", "EvaluateError", "ActionError",
                        }
                    ),
                    "critical page fault",
                )
                break
            if index + 1 < config.action_count:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=config.delay_ms / 1000)
                    report.status = "STOPPED"
                    report.reason = "stopped by user"
                    break
                except asyncio.TimeoutError:
                    pass
        else:
            if critical_fault:
                report.status = "CRASHED"
                report.reason = "critical page fault"
        if stop_event.is_set() and report.status == "PASSED" and len(report.actions) < config.action_count:
            report.status = "STOPPED"
            report.reason = "stopped by user"
    except Exception as exc:
        add_error("EngineError", str(exc), critical=True)
        report.status = "CRASHED"
        report.reason = "engine error"
    finally:
        if offline_enabled and context is not None:
            try:
                await context.set_offline(False)
                offline_enabled = False
            except Exception as exc:
                add_error("OfflineRestoreError", str(exc), critical=True)
                if report.status == "PASSED":
                    report.status = "CRASHED"
                    report.reason = "failed to restore online state"
        if critical_fault and page is not None:
            try:
                output_dir = Path(report_dir)
                output_dir.mkdir(parents=True, exist_ok=True)
                screenshot = output_dir / f"{report.run_id}_seed_{config.seed}.png"
                await asyncio.wait_for(
                    page.screenshot(path=str(screenshot)),
                    timeout=EVALUATE_TIMEOUT_SECONDS,
                )
                report.screenshot_path = str(screenshot)
            except Exception as exc:
                report.errors.append(_error_record("ScreenshotError", str(exc)))
        cleaning_up = True
        if config.target_mode == "electron" and page is not None:
            try:
                await page.close()
            except Exception as exc:
                report.errors.append(_error_record("CleanupError", str(exc), resource="page"))
        elif browser is not None:
            try:
                await browser.close()
            except Exception as exc:
                report.errors.append(_error_record("CleanupError", str(exc), resource="browser"))
        if playwright_manager is not None:
            try:
                await playwright_manager.__aexit__(None, None, None)
            except Exception as exc:
                report.errors.append(_error_record("CleanupError", str(exc), resource="playwright"))
        if event_tasks:
            await asyncio.gather(*event_tasks, return_exceptions=True)
        report.finished_at = _timestamp()
        report.metrics["completed_actions"] = len(report.actions)
        report.metrics["duration_ms"] = (time.monotonic() - started_clock) * 1000
    return report
