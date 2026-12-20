from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]


def read_ui_file(name: str) -> str:
    path = ROOT / name
    if name in {"index.html", "styles.css", "app.js", "launcher.py"}:
        path = ROOT / "src" / "ui" / name
    return path.read_text(encoding="utf-8")


def test_ui_exposes_run_config_controls_and_running_lock_hooks():
    html = read_ui_file("index.html")
    app = read_ui_file("app.js")

    required_ids = {
        "target-mode",
        "target-url",
        "action-count",
        "delay-ms",
        "seed",
        "weight-click",
        "weight-double_click",
        "weight-drag",
        "weight-keyboard",
        "weight-form_input",
        "weight-resize",
        "weight-offline",
        "exclude-selectors",
        "continue-on-error",
        "start-run",
        "stop-run",
        "run-status",
        "progress-value",
        "latency-value",
        "errors-value",
        "activity-feed",
        "error-only",
        "inspector-screenshot",
        "crash-actions",
        "report-download",
        "rerun-seed",
        "history-body",
    }
    for element_id in required_ids:
        assert f'id="{element_id}"' in html

    assert 'data-lock-while-running' in html
    assert "function setRunning" in app
    assert "setControlLocked(element, running)" in app
    assert "elements.stop.disabled = !running" in app
    assert "function setControlDisabled(element, disabled)" in app


def test_navigation_remains_available_while_run_controls_are_locked():
    app = read_ui_file("app.js")
    lock_function = app.split("function setControlLocked(element, locked) {", 1)[1].split("function setRunning", 1)[0]
    assert "element === elements.stop || element.matches('.nav-item')" in lock_function


def test_running_locks_every_interactive_control_and_restores_disabled_state():
    app = read_ui_file("app.js")

    assert "const disabledBeforeRun = new WeakMap()" in app
    assert "function setControlLocked(element, locked)" in app
    assert "document.querySelectorAll('button, input, select, textarea')" in app
    assert "if (element === elements.stop || element.matches('.nav-item')) return" in app
    assert "disabledBeforeRun.set(element, { previous: element.disabled, afterRun: null })" in app
    assert "disabledBeforeRun.set(element, { previous: element.disabled, afterRun: disabled })" in app
    assert "runState.afterRun = disabled" in app
    assert "element.disabled = afterRunDisabled ?? previousDisabled" in app
    assert "disabledBeforeRun.delete(element)" in app
    assert "setControlLocked(open, state.running)" in app
    assert "setControlLocked(rerun, state.running)" in app
    assert "setControlDisabled(elements.reportDownload, !state.runId && !state.reportPath)" in app
    assert "setControlDisabled(elements.rerunSeed, !state.lastConfig)" in app
    assert 'id="error-only"' in read_ui_file("index.html")
    assert 'id="refresh-history"' in read_ui_file("index.html")


def test_replay_checks_running_state_before_reading_or_applying_config():
    app = read_ui_file("app.js")

    replay = app.split("function replayRun(run) {", 1)[1].split("async function loadAndRunConfig", 1)[0]
    assert replay.index("if (state.running)") < replay.index("const config = run.config")
    assert replay.index("if (state.running)") < replay.index("applyConfig(config)")


def test_start_run_is_disabled_until_authenticated_websocket_connection():
    html = read_ui_file("index.html")
    start_button = html.split('id="start-run"', 1)[1].split(">", 1)[0]
    assert "disabled" in start_button

    app = read_ui_file("app.js")
    opened = app.split("socket.addEventListener('open'", 1)[1].split("socket.addEventListener('message'", 1)[0]
    assert "setConnected(true" in opened
    assert "setControlDisabled(elements.start, false)" in opened


def test_ui_uses_authenticated_rest_and_websocket_contract():
    app = read_ui_file("app.js")

    for route in ("/api/config", "/api/runs", "/api/runs/stop", "/api/history"):
        assert route in app
    assert "new WebSocket" in app
    assert "/ws?token=" in app
    assert "X-Control-Token" in app
    assert "location.hash" in app
    assert "history.replaceState" in app
    assert "URLSearchParams(window.location.hash.slice(1))" in app

    for config_field in (
        "target_mode",
        "target",
        "action_count",
        "delay_ms",
        "seed",
        "exclude_selectors",
        "continue_on_error",
    ):
        assert re.search(rf"\b{config_field}\s*:", app)
    assert "weights[input.dataset.weight] = Number(input.value)" in app
    assert "weights," in app


def test_ui_includes_run_observation_replay_and_history_hooks():
    html = read_ui_file("index.html")
    app = read_ui_file("app.js")

    assert "addEventListener('message'" in app or 'addEventListener("message"' in app
    assert "run_finished" in app
    assert "addEventListener('error'" in app or 'addEventListener("error"' in app
    assert "scrollTop" in app
    assert "slice(-25)" in app
    assert "screenshot_path" in app
    assert "report_path" in app
    assert "rerun-seed" in app
    assert "history-body" in app
    assert "download" in html


def test_layout_has_fixed_sidebar_independent_log_scrolling_and_dark_palette():
    css = read_ui_file("styles.css")

    assert re.search(r"grid-template-columns\s*:\s*240px\s+minmax\(0,\s*1fr\)", css)
    assert "min-width: 0" in css
    assert "overflow-y: auto" in css
    assert "overflow-x: hidden" in css
    assert "overflow-wrap: anywhere" in css
    assert "overflow: hidden" in css
    assert "text-overflow: ellipsis" in css
    assert "--color-bg: #181715" in css
    assert "--color-panel: #211F1D" in css
    assert "--color-panel-raised: #262421" in css
    assert "--color-border: #322F2B" in css
    assert "--color-text: #F3F1ED" in css
    assert "--color-muted: #9C968E" in css
    assert "--color-accent: #F59E0B" in css
    assert "border-radius: 12px" in css
    assert "grid-template-columns: minmax(0, 1.2fr) minmax(280px, 0.8fr)" in css


def test_dashboard_contains_requested_navigation_and_sections():
    html = read_ui_file("index.html")
    for label in ("Overview", "Live Runner", "Crash Reports", "Agent Skill", "Settings"):
        assert f'>{label}<' in html
    for view in ("overview", "live-runner", "crash-reports", "agent-skill", "settings"):
        assert f'id="{view}-view"' in html
        assert f'data-view="{view}"' in html
    assert 'id="sidebar-nav"' in html
    assert 'aria-current="page"' in html
    assert 'id="engine-state">Engine Offline</strong>' in html
    assert 'class="brand-mark" aria-hidden="true">C</span>' in html
    assert "FuzzForge" not in html


def test_crash_inspector_is_visible_in_crash_reports_view():
    html = read_ui_file("index.html")
    crash_view = html.split('id="crash-reports-view"', 1)[1].split('</section>', 1)[0]
    overview_view = html.split('id="overview-view"', 1)[1].split('</section>', 1)[0]

    assert 'id="inspector-screenshot"' in crash_view
    assert 'id="crash-actions"' in crash_view
    assert 'id="report-download"' in crash_view
    assert 'id="rerun-seed"' in crash_view
    assert 'id="inspector-screenshot"' not in overview_view


def test_dashboard_exposes_target_engine_quick_run_and_stability_hooks():
    html = read_ui_file("index.html")
    for element_id in (
        "engine-state", "console-errors-value", "crashes-value", "target-info-address",
        "target-info-browser", "target-info-seed", "target-info-resolution", "quick-preset",
        "quick-action-count", "quick-progress", "stability-value", "stability-progress",
        "history-chart", "recent-crashes",
    ):
        assert f'id="{element_id}"' in html
    assert html.count('id="action-count"') == 1
    assert html.count('id="target-url"') == 1


def test_existing_run_controls_and_api_contract_survive_dashboard_relayout():
    html = read_ui_file("index.html")
    app = read_ui_file("app.js")
    for element_id in ("run-config", "start-run", "stop-run", "activity-feed", "crash-actions",
                       "history-body", "report-download", "rerun-seed", "error-only"):
        assert f'id="{element_id}"' in html
    for route in ("/api/config", "/api/runs", "/api/runs/stop", "/api/history", "/api/history/${encodeURIComponent"):
        assert route in app
    assert "function setRunning" in app
    assert "startRun(config)" in app
    assert "function replayRun(run)" in app


def test_ui_uses_all_run_summary_for_stability_and_actual_browser_metric():
    app = read_ui_file("app.js")
    server = (ROOT / "src" / "api" / "server.py").read_text(encoding="utf-8")
    assert "request('/api/history/summary')" in app
    assert "renderHistory(runs, summary)" in app
    assert "payload.name === 'browser'" in app
    assert "@app.get(\"/api/history/summary\")" in server


def test_random_seed_refreshes_target_info():
    app = read_ui_file("app.js")
    random_seed = app.split("$('random-seed').addEventListener('click', () => {", 1)[1].split("$('copy-seed')", 1)[0]
    assert "renderTargetInfo()" in random_seed


def test_native_ui_blocks_browser_context_menu_and_shortcuts():
    app = read_ui_file("app.js")
    for snippet in (
        "addEventListener('contextmenu'",
        "event.preventDefault()",
        "addEventListener('keydown'",
        "'F5'",
        "'F12'",
        "'r'",
        "'i'",
        "'u'",
        "'p'",
        "'s'",
        "event.ctrlKey",
        "event.shiftKey",
    ):
        assert snippet in app

    css = read_ui_file("styles.css")
    assert "user-select: none" in css
    assert "user-select: text" in css
    assert ".activity-feed" in css
    assert "textarea" in css


def test_demo_target_control_sits_with_target_address():
    html = read_ui_file("index.html")
    target_address = html.split('id="target-url"', 1)[1].split("</div>", 1)[0]
    assert 'id="launch-demo-target"' in target_address
    assert "Launch Demo Target" in target_address
    app = read_ui_file("app.js")
    assert "launch-demo-target" in app
    assert "window.location.origin" in app
    demo_handler = app.split("elements.demoTarget.addEventListener", 1)[1].split("});", 1)[0]
    assert "window.open" not in demo_handler


def test_status_updates_preserve_status_metric_styling():
    app = read_ui_file("app.js")
    assert "elements.status.className = `metric-status status-${normalized.toLowerCase()}`" in app
    assert "metric-status" in read_ui_file("styles.css")
    assert "kpi-value status-${normalized.toLowerCase()}" not in app


def test_target_info_tracks_current_form_values_after_a_run():
    app = read_ui_file("app.js")
    render_target_info = app.split("function renderTargetInfo(config = null) {", 1)[1].split("function currentConfig()", 1)[0]
    assert "config = config || currentConfig();" in render_target_info
    assert "config = config || state.lastConfig || currentConfig()" not in render_target_info
    assert "elements.target.addEventListener('input', () => renderTargetInfo())" in app


def test_sidebar_navigation_selects_existing_views():
    app = read_ui_file("app.js")
    assert "function selectView(viewName)" in app
    assert "aria-current" in app
    assert "data-view" in app
    assert "sidebar-nav" in app


def test_dashboard_grid_and_logs_constrain_long_content():
    css = read_ui_file("styles.css")
    assert "grid-template-columns: minmax(0, 1.2fr) minmax(280px, 0.8fr)" in css
    assert ".workspace {" in css and "overflow-y: auto" in css
    assert ".activity-feed" in css and "height: 360px" in css and "overflow-y: auto" in css
    assert ".crash-actions" in css and "overflow-y: auto" in css
    assert ".card" in css and "overflow: hidden" in css


def test_dashboard_logs_scroll_inside_fixed_height_panels():
    css = read_ui_file("styles.css")
    assert re.search(r"\.activity-feed\s*\{[^}]*height:\s*360px", css, re.S)
    assert re.search(r"\.crash-actions\s*\{[^}]*overflow-y:\s*auto", css, re.S)
    assert "max-height: 190px" in css


def test_launcher_serves_frontend_and_authenticated_report_assets():
    launcher = read_ui_file("launcher.py")
    server = read_ui_file("src/api/server.py")

    assert '@app.get("/"' in launcher
    assert '@app.get("/styles.css"' in launcher
    assert '@app.get("/app.js"' in launcher
    assert '@app.get("/dashboard-data.js"' in launcher
    assert '@app.get("/api/reports/{report_name:path}"' in launcher
    assert '@app.get("/"' in server
    assert '@app.get("/styles.css"' in server
    assert '@app.get("/app.js"' in server
    assert '@app.get("/dashboard-data.js"' in server
    assert "compare_digest" in launcher
    assert "report_name != Path(report_name).name" in launcher


def test_root_launcher_adds_project_directory_before_importing_package():
    launcher = read_ui_file("main.py")

    assert launcher.index('sys.path.insert(0, str(APP_DIR))') < launcher.index(
        "from src.ui.launcher import main"
    )


def test_launcher_binds_loopback_waits_for_health_and_stops_active_run():
    launcher = read_ui_file("launcher.py")

    assert 'HOST = "127.0.0.1"' in launcher
    assert "host=HOST" in launcher
    assert "/api/health" in launcher
    assert "/api/runs/stop" in launcher
    assert "X-Control-Token" in launcher
    assert "threading.Thread" in launcher
    assert "webview.create_window" in launcher
    assert "_open_desktop_or_browser" in launcher
    assert "subprocess.Popen" not in launcher
    assert "APP_WINDOW_SIZE = (1280, 820)" in launcher
    assert "APP_MINIMUM_SIZE = (1024, 680)" in launcher
    assert "_set_windows_taskbar_icon" in launcher
    launch_flow = launcher.split("try:", 1)[1].split("except KeyboardInterrupt:", 1)[0]
    assert "server_thread.join" not in launch_flow
    assert launcher.index("server.should_exit = True") < launcher.index("server_thread.join(timeout=")
    assert "should_exit = True" in launcher
    assert "FileResponse" in launcher
    assert '@app.get("/styles.css"' in launcher
    assert '@app.get("/app.js"' in launcher
    assert '@app.get("/dashboard-data.js"' in launcher
    assert '@app.get("/api/reports/{report_name:path}"' in launcher
