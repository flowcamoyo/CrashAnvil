from dataclasses import asdict
import json
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.api.server import create_app
from src.core.models import ActionRecord, RunConfig, RunReport


CONTROL_TOKEN = "dashboard-browser-test-token"


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _wait_until_ready(url: str, server: uvicorn.Server) -> None:
    deadline = time.monotonic() + 10
    last_error = None
    while time.monotonic() < deadline:
        if server.should_exit:
            raise RuntimeError("Test API server exited before becoming ready")
        try:
            with urlopen(f"{url}/api/health", timeout=0.5) as response:
                if response.status == 200:
                    return
        except (OSError, URLError) as error:
            last_error = error
        time.sleep(0.05)
    raise RuntimeError(f"Test API server did not become ready: {last_error}")


def test_dashboard_fits_desktop_viewport_and_navigation_works(tmp_path: Path):
    report_dir = tmp_path / "reports"
    app = create_app(
        report_dir=report_dir,
        db_path=tmp_path / "history.sqlite3",
        control_token=CONTROL_TOKEN,
    )
    report_dir.mkdir(parents=True)
    crash_report = RunReport(
        schema_version=1,
        run_id="browser-test-crash",
        started_at="2026-12-20T12:00:00+00:00",
        finished_at="2026-12-20T12:01:00+00:00",
        config=RunConfig(),
        status="CRASHED",
        metrics={"browser": "Microsoft Edge"},
        actions=[
            ActionRecord(index, "click", {"x": index, "y": index}, "2026-12-20T12:00:30+00:00", "ok", None)
            for index in range(31)
        ],
        screenshot_path="missing.png",
    )
    report_path = report_dir / "browser-test-crash.json"
    report_path.write_text(json.dumps(asdict(crash_report)), encoding="utf-8")
    app.state.store.upsert_report(crash_report, report_path)
    port = _available_port()
    base_url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical", access_log=False)
    )
    server_thread = threading.Thread(target=server.run, name="dashboard-test-server", daemon=True)
    server_thread.start()

    try:
        _wait_until_ready(base_url, server)
        with sync_playwright() as playwright:
            browser = None
            try:
                launch_errors = []
                for channel in ("chrome", "msedge"):
                    try:
                        browser = playwright.chromium.launch(channel=channel, headless=True)
                        break
                    except Exception as error:
                        launch_errors.append(f"{channel}: {error}")
                assert browser is not None, "Install Chrome or Edge for the desktop UI test: " + " | ".join(launch_errors)

                page = browser.new_page(viewport={"width": 1280, "height": 820})
                page_errors = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.goto(f"{base_url}/#token={CONTROL_TOKEN}", wait_until="networkidle")
                page.locator("#sidebar-nav [data-view]").first.wait_for()
                page.wait_for_function("document.querySelector('#target-info-browser').textContent === 'Microsoft Edge'")
                page.wait_for_function("document.querySelector('#connection-state').classList.contains('connected')")
                assert page.locator("#start-run").is_enabled()
                assert page.evaluate("location.hash") == ""
                assert page.locator("#engine-state").inner_text() == "Engine Ready"
                page.get_by_role("button", name="Launch Demo Target").click()
                assert page.locator("#target-mode").input_value() == "web"
                assert page.locator("#target-url").input_value() == f"{base_url}/demo"
                page.locator("#start-run").click()
                page.wait_for_function("document.querySelector('#run-status').textContent === 'CRASHED'", timeout=30000)
                assert page.locator("#errors-value").inner_text() != "0"
                page.locator("#sidebar-nav [data-view='overview']").click()

                geometry = page.evaluate("""() => {
                  const workspace = document.querySelector('.workspace');
                  const sidebar = document.querySelector('.sidebar');
                  const cards = [...document.querySelectorAll('#overview-view .card')];
                  return {
                    viewport: [innerWidth, innerHeight],
                    sidebarWidth: sidebar.getBoundingClientRect().width,
                    sidebarColumns: getComputedStyle(document.querySelector('.app-shell')).gridTemplateColumns,
                    documentWidth: document.documentElement.scrollWidth,
                    workspaceWidth: workspace.clientWidth,
                    workspaceScrollWidth: workspace.scrollWidth,
                    background: getComputedStyle(document.body).backgroundColor,
                    panel: getComputedStyle(cards[0]).backgroundColor,
                    borderRadius: getComputedStyle(cards[0]).borderRadius,
                    cardsInsideWorkspace: cards.map((card) => {
                      const cardBounds = card.getBoundingClientRect();
                      const workspaceBounds = workspace.getBoundingClientRect();
                      return { title: card.querySelector('h2')?.innerText, left: cardBounds.left, right: cardBounds.right, workspaceLeft: workspaceBounds.left, workspaceRight: workspaceBounds.right, width: cardBounds.width };
                    }),
                  };
                }""")
                assert geometry["viewport"] == [1280, 820]
                assert geometry["sidebarWidth"] == 240
                assert geometry["sidebarColumns"].startswith("240px ")
                assert geometry["documentWidth"] == 1280
                assert geometry["workspaceScrollWidth"] == geometry["workspaceWidth"]
                assert geometry["background"] == "rgb(24, 23, 21)"
                assert geometry["panel"] == "rgb(33, 31, 29)"
                assert geometry["borderRadius"] == "12px"
                assert all(card["left"] >= card["workspaceLeft"] and card["right"] <= card["workspaceRight"] for card in geometry["cardsInsideWorkspace"]), geometry["cardsInsideWorkspace"]

                expected_views = [
                    ("overview", "Overview"),
                    ("live-runner", "Live Runner"),
                    ("crash-reports", "Crash Reports"),
                    ("agent-skill", "Agent Skill"),
                    ("settings", "Settings"),
                ]
                for view, title in expected_views:
                    page.locator(f"#sidebar-nav [data-view='{view}']").click()
                    section = page.locator(f"#{view}-view")
                    assert section.is_visible()
                    assert page.locator("#page-title").inner_text() == title
                    assert page.locator(f"#sidebar-nav [data-view='{view}']").get_attribute("aria-current") == "page"
                    assert page.evaluate("document.documentElement.scrollWidth") == 1280
                    if view == "crash-reports":
                        page.get_by_role("button", name="browser-test-crash").first.click()
                        page.wait_for_function("document.querySelector('#inspector-state').textContent === 'CRASHED RUN'")
                        assert page.locator("#crash-actions li").count() == 25
                        assert page.locator("#screenshot-placeholder").inner_text() == "Screenshot unavailable"
                    cards_fit = page.locator(f"#{view}-view .card").evaluate_all("cards => cards.every(card => { const cardBounds = card.getBoundingClientRect(); const workspaceBounds = document.querySelector('.workspace').getBoundingClientRect(); return cardBounds.left >= workspaceBounds.left && cardBounds.right <= workspaceBounds.right && card.scrollWidth <= card.clientWidth + 1; })")
                    assert cards_fit, f"Cards overflow workspace in {view}"

                assert not page_errors
            finally:
                if browser is not None:
                    browser.close()
    finally:
        server.should_exit = True
        server_thread.join(timeout=5)
