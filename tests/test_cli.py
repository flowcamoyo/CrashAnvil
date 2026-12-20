from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import crashanvil_cli
from src.core.models import ActionGenerator, ActionRecord, RunConfig, RunReport


class FixtureButtonParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.style = None
        self.onclick = None

    def handle_starttag(self, tag, attrs):
        if tag == "button" and dict(attrs).get("id") == "trigger-error":
            attributes = dict(attrs)
            self.style = attributes.get("style")
            self.onclick = attributes.get("onclick")


def _installed_edge_path():
    candidates = [shutil.which("msedge.exe"), shutil.which("msedge")]
    for environment_name in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(environment_name)
        if base:
            candidates.append(
                str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            )
    return next(
        (Path(candidate) for candidate in candidates if candidate and Path(candidate).is_file()),
        None,
    )


def assert_seeded_click_hits_fixture_button():
    config = RunConfig(seed=36, weights={"click": 1})
    assert config.viewport == (1280, 800)
    first_kind, first_params = ActionGenerator(config.seed, config.weights).next_action(0)
    assert first_kind == "click"
    assert 0 <= first_params["x"] < config.viewport[0]
    assert 0 <= first_params["y"] < config.viewport[1]
    assert (first_params["x"], first_params["y"]) == (119, 21)

    fixture_path = Path(__file__).parent / "fixtures" / "buggy_target.html"
    fixture_html = fixture_path.read_text(encoding="utf-8")
    button_parser = FixtureButtonParser()
    button_parser.feed(fixture_html)
    assert button_parser.style is not None
    assert button_parser.onclick == 'throw new Error("deliberate fixture failure")'
    button_style = {
        name.strip(): value.strip()
        for declaration in button_parser.style.split(";")
        if ":" in declaration
        for name, value in [declaration.split(":", 1)]
    }
    assert button_style["position"] == "fixed"
    assert button_style["left"] == "0px"
    assert button_style["top"] == "0px"
    assert button_style["width"] == "240px"
    assert button_style["height"] == "48px"
    assert button_style["box-sizing"] == "border-box"
    button_left = int(button_style["left"].removesuffix("px"))
    button_top = int(button_style["top"].removesuffix("px"))
    button_width = int(button_style["width"].removesuffix("px"))
    button_height = int(button_style["height"].removesuffix("px"))
    assert button_left <= first_params["x"] < button_left + button_width
    assert button_top <= first_params["y"] < button_top + button_height
    return config


def test_seeded_click_hits_explicit_fixture_button_bounds():
    assert_seeded_click_hits_fixture_button()


def test_cli_browser_integration_detects_fixture_exception_and_saves_artifacts(tmp_path):
    config = assert_seeded_click_hits_fixture_button()

    project_root = Path(__file__).resolve().parents[1]
    fixture_dir = Path(__file__).parent / "fixtures"
    handler = lambda *args, **kwargs: SimpleHTTPRequestHandler(
        *args, directory=str(fixture_dir), **kwargs
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server_thread = Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    report_dir = tmp_path / f"reports-{uuid.uuid4().hex}"
    # Isolated Python builds ignore PYTHONPATH and skip script-directory insertion.
    edge_path = _installed_edge_path()
    launcher = f"""
import runpy, sys
sys.argv.pop(0)
project_root = sys.argv.pop(0)
script = sys.argv.pop(0)
sys.path.insert(0, project_root)
edge_path = {str(edge_path) if edge_path else ""!r}
if edge_path:
    from playwright.async_api._generated import BrowserType
    original_launch = BrowserType.launch
    async def launch_with_edge(self, *args, **kwargs):
        kwargs.setdefault("executable_path", edge_path)
        return await original_launch(self, *args, **kwargs)
    BrowserType.launch = launch_with_edge
sys.argv = [script] + sys.argv
runpy.run_path(script, run_name="__main__")
"""
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-X", "utf8",
                "-c",
                launcher,
                str(project_root),
                str(project_root / "crashanvil_cli.py"),
                "--target", f"http://127.0.0.1:{server.server_port}/buggy_target.html",
                "--actions", "50",
                "--delay-ms", "5",
                "--seed", str(config.seed),
                "--weights", json.dumps(config.weights),
                "--json-stdout",
                "--report-dir", str(report_dir),
            ],
            cwd=project_root,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)

    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "CRASHED"
    assert report["config"]["seed"] == config.seed
    assert report["config"]["weights"] == {"click": 1}
    assert len(report["actions"]) >= 1
    assert all(action["kind"] == "click" for action in report["actions"])
    assert any(
        error["type"] == "PageError" and "deliberate fixture failure" in error["message"]
        for error in report["errors"]
    )
    assert report["screenshot_path"]
    assert (report_dir / report["screenshot_path"]).is_file()


def make_report(config=None, status="PASSED", **overrides):
    values = {
        "schema_version": 1,
        "run_id": "run-123",
        "started_at": "2026-12-19T12:34:56.123456+00:00",
        "finished_at": "2026-12-19T12:35:01.123456+00:00",
        "config": config or RunConfig(target="https://example.test/app", seed=73),
        "status": status,
        "reason": "page error" if status == "CRASHED" else None,
        "actions": [ActionRecord(0, "click", {"x": 10, "y": 20}, "2026-12-19T12:34:57Z", "ok", None)],
        "errors": [{"kind": "PageError", "message": "page error"}] if status == "CRASHED" else [],
        "metrics": {"duration_ms": 5000, "completed_actions": 1},
        "screenshot_path": None,
    }
    values.update(overrides)
    return RunReport(**values)


def test_parser_uses_run_config_defaults_and_cli_defaults():
    args = crashanvil_cli.build_parser().parse_args([])

    assert args.target == "http://localhost:5173"
    assert args.mode == "web"
    assert args.actions == 50
    assert args.delay_ms == 20
    assert args.seed == 0
    assert args.weights is None
    assert args.exclude == []
    assert crashanvil_cli.build_parser().parse_args(["--exclude", ".private", "#secret"]).exclude == [".private", "#secret"]
    assert crashanvil_cli.build_parser().parse_args(["--exclude", ".private", "--exclude", "#secret"]).exclude == [".private", "#secret"]
    assert args.continue_on_error is False
    assert args.report_dir == Path("reports")
    assert args.json_stdout is False
    assert args.replay is None
    electron_args = crashanvil_cli.build_parser().parse_args(["--mode", "electron"])
    electron_config = crashanvil_cli._config_from_args(electron_args, {"--mode"})
    assert electron_config.target == "http://localhost:9222"


def test_cli_success_emits_json_summary_and_persists_report_and_history(tmp_path, monkeypatch, capsys):
    config = RunConfig(
        target="https://example.test/app",
        action_count=75,
        delay_ms=10,
        seed=73,
        weights={"click": 2},
        exclude_selectors=[".private", "#secret"],
        continue_on_error=True,
    )
    report = make_report(config)
    invocation = {}
    persisted = {}

    async def fake_run_test(actual_config, *, report_dir):
        invocation["config"] = actual_config
        invocation["report_dir"] = report_dir
        return report

    def fake_save_report(actual_report, report_dir):
        persisted["report"] = actual_report
        persisted["report_dir"] = report_dir
        report_dir.mkdir(parents=True, exist_ok=True)
        path = report_dir / "run-123.json"
        path.write_text("{}", encoding="utf-8")
        return path

    class FakeRunStore:
        def __init__(self, db_path):
            persisted["db_path"] = db_path

        def initialize(self):
            persisted["initialized"] = True

        def upsert_report(self, actual_report, report_path):
            persisted["history"] = (actual_report, report_path)

    monkeypatch.setattr(crashanvil_cli, "run_test", fake_run_test)
    monkeypatch.setattr(crashanvil_cli, "save_report", fake_save_report)
    monkeypatch.setattr(crashanvil_cli, "RunStore", FakeRunStore)

    exit_code = crashanvil_cli.main(
        [
            "--target", "https://example.test/app", "--actions", "75", "--delay-ms", "10", "--seed", "73",
            "--weights", '{"click": 2}', "--exclude", ".private", "#secret", "--continue-on-error",
            "--report-dir", str(tmp_path),
        ]
    )

    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert exit_code == 0
    assert summary == {
        "status": "PASSED",
        "run_id": "run-123",
        "target": "https://example.test/app",
        "seed": 73,
        "report_path": str(tmp_path / "run-123.json"),
        "error_count": 0,
    }
    assert captured.err == ""
    assert invocation["config"] == config
    assert invocation["report_dir"] == tmp_path
    assert persisted["report"] is report
    assert persisted["report_dir"] == tmp_path
    assert persisted["db_path"] == tmp_path / "crashanvil.sqlite3"
    assert persisted["initialized"] is True
    assert persisted["history"] == (report, tmp_path / "run-123.json")


def test_json_stdout_emits_complete_report_on_crash_and_returns_one(tmp_path, monkeypatch, capsys):
    report = make_report(status="CRASHED")

    async def fake_run_test(config, *, report_dir):
        return report

    monkeypatch.setattr(crashanvil_cli, "run_test", fake_run_test)
    monkeypatch.setattr(crashanvil_cli, "save_report", lambda report, report_dir: report_dir / "run.json")

    class FakeRunStore:
        def __init__(self, db_path):
            pass

        def initialize(self):
            pass

        def upsert_report(self, report, report_path):
            pass

    monkeypatch.setattr(crashanvil_cli, "RunStore", FakeRunStore)

    exit_code = crashanvil_cli.main(["--target", "https://example.test/app", "--json-stdout", "--report-dir", str(tmp_path)])

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert exit_code == 1
    assert payload["status"] == "CRASHED"
    assert payload["run_id"] == "run-123"
    assert payload["config"]["seed"] == 73
    assert payload["actions"][0]["params"] == {"x": 10, "y": 20}
    assert payload["errors"] == [{"kind": "PageError", "message": "page error"}]
    assert captured.err == ""


def test_replay_uses_saved_config_and_seed_without_changing_generated_action_stream(tmp_path, monkeypatch, capsys):
    saved_config = {
        "target_mode": "web",
        "target": "https://example.test/app",
        "action_count": 50,
        "delay_ms": 20,
        "seed": 731,
        "weights": {"click": 3, "keyboard": 1},
        "exclude_selectors": [".private"],
        "continue_on_error": True,
        "viewport": [1024, 768],
    }
    replay_path = tmp_path / "saved.json"
    replay_path.write_text(json.dumps({"config": saved_config}), encoding="utf-8")
    received = {}
    report = make_report(RunConfig(**{**saved_config, "viewport": (1024, 768)}))

    async def fake_run_test(config, *, report_dir):
        received["config"] = config
        return report

    monkeypatch.setattr(crashanvil_cli, "run_test", fake_run_test)
    monkeypatch.setattr(crashanvil_cli, "save_report", lambda report, report_dir: report_dir / "run.json")

    class FakeRunStore:
        def __init__(self, db_path):
            pass

        def initialize(self):
            pass

        def upsert_report(self, report, report_path):
            pass

    monkeypatch.setattr(crashanvil_cli, "RunStore", FakeRunStore)

    exit_code = crashanvil_cli.main(["--replay", str(replay_path), "--report-dir", str(tmp_path)])

    assert exit_code == 0
    assert received["config"] == RunConfig(
        target_mode="web",
        target="https://example.test/app",
        action_count=50,
        delay_ms=20,
        seed=731,
        weights={"click": 3, "keyboard": 1},
        exclude_selectors=[".private"],
        continue_on_error=True,
        viewport=(1024, 768),
    )
    assert json.loads(capsys.readouterr().out)["seed"] == 731


def test_replay_rejects_incomplete_config_without_starting_engine(tmp_path, monkeypatch, capsys):
    report_path = tmp_path / "saved.json"
    report_path.write_text(json.dumps({"config": {"seed": 9}}), encoding="utf-8")

    def unexpected_run_test(*args, **kwargs):
        pytest.fail("incomplete replay config must not start the engine")

    monkeypatch.setattr(crashanvil_cli, "run_test", unexpected_run_test)

    exit_code = crashanvil_cli.main(["--replay", str(report_path)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert json.loads(captured.out)["status"] == "ERROR"
    assert "missing" in json.loads(captured.out)["error"].lower()
    assert captured.err


def test_replay_rejects_abbreviated_config_override(tmp_path, monkeypatch, capsys):
    replay_config = {
        "target_mode": "web",
        "target": "https://saved.example/app",
        "action_count": 50,
        "delay_ms": 20,
        "seed": 9,
        "weights": {"click": 1},
        "exclude_selectors": [],
        "continue_on_error": False,
        "viewport": [1280, 800],
    }
    report_path = tmp_path / "saved.json"
    report_path.write_text(json.dumps({"config": replay_config}), encoding="utf-8")

    def unexpected_run_test(*args, **kwargs):
        pytest.fail("abbreviated replay override must be rejected before starting the engine")

    monkeypatch.setattr(crashanvil_cli, "run_test", unexpected_run_test)

    exit_code = crashanvil_cli.main(
        ["--replay", str(report_path), "--tar", "https://override.example/app"]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert json.loads(captured.out) == {"status": "ERROR", "error": "invalid CLI arguments"}
    assert "unrecognized arguments" in captured.err


def test_replay_rejects_config_overrides_with_json_error(tmp_path, capsys):
    report_path = tmp_path / "saved.json"
    report_path.write_text(json.dumps({"config": {}}), encoding="utf-8")

    exit_code = crashanvil_cli.main(["--replay", str(report_path), "--seed", "7"])

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert exit_code == 2
    assert payload["status"] == "ERROR"
    assert "overrides" in payload["error"].lower()
    assert captured.err


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--target", "file:///etc/passwd"], "safe URL"),
        (["--target", "https://example.test", "--weights", "{"], "JSON"),
        (["--target", "https://example.test", "--weights", "{}"], "weight"),
        (["--target", "https://example.test", "--actions", "49"], "action_count"),
    ],
)
def test_invalid_target_or_config_emits_json_error_and_exit_two(options, message, capsys, monkeypatch):
    def unexpected_run_test(*args, **kwargs):
        pytest.fail("invalid CLI configuration must not start the engine")

    monkeypatch.setattr(crashanvil_cli, "run_test", unexpected_run_test)

    exit_code = crashanvil_cli.main(options)

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert exit_code == 2
    assert payload["status"] == "ERROR"
    assert message.lower() in payload["error"].lower()
    assert captured.err


def test_engine_setup_error_emits_json_error_and_exit_two(monkeypatch, capsys):
    async def fail_run_test(config, *, report_dir):
        raise ConnectionError("browser connection refused")

    monkeypatch.setattr(crashanvil_cli, "run_test", fail_run_test)

    exit_code = crashanvil_cli.main(["--target", "https://example.test"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert json.loads(captured.out) == {"status": "ERROR", "error": "browser connection refused"}
    assert "browser connection refused" in captured.err


def test_interrupt_emits_json_error_and_exit_130(monkeypatch, capsys):
    async def interrupt(config, *, report_dir):
        raise KeyboardInterrupt

    monkeypatch.setattr(crashanvil_cli, "run_test", interrupt)

    exit_code = crashanvil_cli.main(["--target", "https://example.test"])

    captured = capsys.readouterr()
    assert exit_code == 130
    assert json.loads(captured.out) == {"status": "ERROR", "error": "interrupted"}
    assert "interrupted" in captured.err.lower()


def test_engine_setup_error_report_returns_two(monkeypatch, tmp_path, capsys):
    async def setup_failure(config, *, report_dir):
        return make_report(config=config, status="CRASHED", errors=[{"type": "EngineError", "message": "CDP unavailable"}])

    class FakeRunStore:
        def __init__(self, db_path):
            pass

        def initialize(self):
            pass

        def upsert_report(self, report, report_path):
            pass

    monkeypatch.setattr(crashanvil_cli, "RunStore", FakeRunStore)
    monkeypatch.setattr(crashanvil_cli, "save_report", lambda report, report_dir: report_dir / "run.json")
    monkeypatch.setattr(crashanvil_cli, "run_test", setup_failure)

    exit_code = crashanvil_cli.main(["--target", "https://example.test", "--report-dir", str(tmp_path)])

    assert exit_code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "CRASHED"


def test_cli_exit_status_maps_crash_and_pass(monkeypatch, tmp_path, capsys):
    async def passed(config, *, report_dir):
        return make_report(config=config, status="PASSED")

    async def crashed(config, *, report_dir):
        return make_report(config=config, status="CRASHED")

    class FakeRunStore:
        def __init__(self, db_path):
            pass

        def initialize(self):
            pass

        def upsert_report(self, report, report_path):
            pass

    monkeypatch.setattr(crashanvil_cli, "RunStore", FakeRunStore)
    monkeypatch.setattr(crashanvil_cli, "save_report", lambda report, report_dir: report_dir / "run.json")

    monkeypatch.setattr(crashanvil_cli, "run_test", passed)
    assert crashanvil_cli.main(["--target", "https://example.test", "--report-dir", str(tmp_path)]) == 0
    passed_output = capsys.readouterr()
    assert json.loads(passed_output.out)["status"] == "PASSED"

    monkeypatch.setattr(crashanvil_cli, "run_test", crashed)
    assert crashanvil_cli.main(["--target", "https://example.test", "--report-dir", str(tmp_path)]) == 1
    crashed_output = capsys.readouterr()
    assert json.loads(crashed_output.out)["status"] == "CRASHED"
    assert crashed_output.err == ""
