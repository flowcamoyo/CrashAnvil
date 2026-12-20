import asyncio
from dataclasses import asdict
import importlib
import json
from functools import wraps
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.models import RunConfig, RunEvent, RunReport


class MemoryRunStore:
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.runs = {}
        self.saved = asyncio.Event()

    def initialize(self):
        pass

    def upsert_report(self, report, report_path):
        self.runs[report.run_id] = {
            "run_id": report.run_id,
            "started_at": report.started_at,
            "seed": report.config.seed,
            "target": report.config.target,
            "status": report.status,
            "config": asdict(report.config),
            "report_path": str(report_path),
            "error_count": len(report.errors),
            "progress": len(report.actions),
        }
        self.saved.set()

    def list_runs(self, limit=100):
        return list(self.runs.values())[:limit]

    def get_run(self, run_id):
        return self.runs.get(run_id)


@pytest.fixture
def server_dependencies(monkeypatch, tmp_path):
    storage = importlib.import_module("src.core.storage")
    if not hasattr(storage, "RunStore") or not hasattr(storage, "save_report"):
        monkeypatch.setattr(storage, "RunStore", MemoryRunStore, raising=False)

        def save_report(report, report_dir):
            report_dir = Path(report_dir)
            report_dir.mkdir(parents=True, exist_ok=True)
            path = report_dir / f"{report.run_id}.json"
            path.write_text(json.dumps(asdict(report)), encoding="utf-8")
            return path

        monkeypatch.setattr(storage, "save_report", save_report, raising=False)

    stores = []
    actual_run_store = storage.RunStore

    def capture_store(db_path):
        store = actual_run_store(db_path)
        stores.append(store)
        return store

    monkeypatch.setattr(storage, "RunStore", capture_store)
    try:
        app = importlib.import_module("src.api.server")
    except ModuleNotFoundError:
        pytest.fail("server.py must implement the authenticated run service")
    return SimpleNamespace(storage=storage, stores=stores, server=app, tmp_path=tmp_path)


def install_engine(monkeypatch, run_test):
    engine = importlib.import_module("src.core.engine") if "src.core.engine" in sys.modules else None
    if engine is None:
        engine = SimpleNamespace(run_test=run_test)
        monkeypatch.setitem(sys.modules, "src.core.engine", engine)
    else:
        monkeypatch.setattr(engine, "run_test", run_test)


def run_config_payload(**overrides):
    payload = {
        "target_mode": "web",
        "target": "http://localhost:5173",
        "action_count": 50,
        "delay_ms": 20,
        "seed": 73,
        "weights": {"click": 1},
        "exclude_selectors": [],
        "continue_on_error": False,
        "viewport": [1280, 800],
    }
    payload.update(overrides)
    return payload


def make_report(run_id="completed-run", status="STOPPED"):
    return RunReport(
        schema_version=1,
        run_id=run_id,
        started_at="2026-12-20T12:00:00+00:00",
        finished_at="2026-12-20T12:00:01+00:00",
        config=RunConfig(seed=73),
        status=status,
        reason=None,
        actions=[],
        errors=[],
        metrics={"completed_actions": 0},
        screenshot_path=None,
    )


async def asgi_request(app, method, path, *, headers=None, body=None):
    raw_body = b"" if body is None else json.dumps(body).encode("utf-8")
    request_headers = [(key.lower().encode("latin1"), value.encode("latin1")) for key, value in (headers or {}).items()]
    if body is not None:
        request_headers.append((b"content-type", b"application/json"))
    request_messages = [{"type": "http.request", "body": raw_body, "more_body": False}]
    response_messages = []

    async def receive():
        if request_messages:
            return request_messages.pop(0)
        await asyncio.Future()

    async def send(message):
        response_messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path.split("?", 1)[0],
        "raw_path": path.split("?", 1)[0].encode("ascii"),
        "query_string": path.split("?", 1)[1].encode("ascii") if "?" in path else b"",
        "root_path": "",
        "headers": request_headers,
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 8000),
    }
    await app(scope, receive, send)
    start = next(message for message in response_messages if message["type"] == "http.response.start")
    response_body = b"".join(
        message.get("body", b"") for message in response_messages if message["type"] == "http.response.body"
    )
    return SimpleNamespace(status_code=start["status"], headers=dict(start["headers"]), body=response_body,
                           json=lambda: json.loads(response_body or b"null"))


def async_test(function):
    @wraps(function)
    def run(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return run


class WebSocketSession:
    def __init__(self, app, path):
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.incoming.put_nowait({"type": "websocket.connect"})
        query = path.split("?", 1)[1] if "?" in path else ""
        self.scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": "/ws",
            "raw_path": b"/ws",
            "query_string": query.encode("ascii"),
            "root_path": "",
            "headers": [],
            "client": ("127.0.0.1", 54321),
            "server": ("127.0.0.1", 8000),
            "subprotocols": [],
        }
        self.app = app
        self.task = asyncio.create_task(self._run())

    async def _receive(self):
        return await self.incoming.get()

    async def _send(self, message):
        await self.outgoing.put(message)

    async def _run(self):
        await self.app(self.scope, self._receive, self._send)

    async def receive(self):
        return await asyncio.wait_for(self.outgoing.get(), timeout=2)

    async def close(self):
        if not self.task.done():
            self.incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(self.task, timeout=2)


@async_test
async def test_app_declares_loopback_host_for_local_server_binding(server_dependencies, tmp_path):
    app = server_dependencies.server.create_app(report_dir=tmp_path / "reports", db_path=tmp_path / "db.sqlite3",
                                               control_token="test-token")

    assert app.state.server_host == "127.0.0.1"


@async_test
async def test_generated_control_token_is_unique_per_app(server_dependencies, tmp_path):
    first = server_dependencies.server.create_app(
        report_dir=tmp_path / "reports-first", db_path=tmp_path / "first.sqlite3"
    )
    second = server_dependencies.server.create_app(
        report_dir=tmp_path / "reports-second", db_path=tmp_path / "second.sqlite3"
    )

    assert first.state.control_token
    assert second.state.control_token
    assert first.state.control_token != second.state.control_token


@async_test
async def test_control_routes_and_websocket_reject_missing_or_invalid_tokens(server_dependencies, tmp_path):
    app = server_dependencies.server.create_app(report_dir=tmp_path / "reports", db_path=tmp_path / "db.sqlite3",
                                               control_token="test-token")

    health = await asgi_request(app, "GET", "/api/health")
    missing = await asgi_request(app, "GET", "/api/config")
    invalid = await asgi_request(app, "POST", "/api/runs", headers={"X-Control-Token": "wrong"},
                                 body=run_config_payload())
    config = await asgi_request(app, "GET", "/api/config", headers={"X-Control-Token": "test-token"})

    assert health.status_code == 200
    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert config.status_code == 200
    assert config.json()["target"] == "http://localhost:5173"

    rejected_ws = WebSocketSession(app, "/ws?" + urlencode({"token": "wrong"}))
    close_message = await rejected_ws.receive()
    assert close_message["type"] == "websocket.close"
    assert close_message["code"] == 4401
    await rejected_ws.close()

    non_ascii_ws = WebSocketSession(app, "/ws?" + urlencode({"token": "🔒"}))
    non_ascii_close = await non_ascii_ws.receive()
    assert non_ascii_close["type"] == "websocket.close"
    assert non_ascii_close["code"] == 4401
    await non_ascii_ws.close()


@async_test
async def test_ui_files_are_served_without_exposing_other_project_files(server_dependencies):
    app = server_dependencies.server.create_app(
        report_dir=server_dependencies.tmp_path / "reports",
        db_path=server_dependencies.tmp_path / "db.sqlite3",
        control_token="test-token",
    )

    index = await asgi_request(app, "GET", "/")
    styles = await asgi_request(app, "GET", "/styles.css")
    script = await asgi_request(app, "GET", "/app.js")
    dashboard_data = await asgi_request(app, "GET", "/dashboard-data.js")
    demo = await asgi_request(app, "GET", "/demo")
    private = await asgi_request(app, "GET", "/server.py")

    assert index.status_code == 200
    assert b"CrashAnvil" in index.body
    assert styles.status_code == 200
    assert b"--color-bg: #181715" in styles.body
    assert b"--color-panel: #211F1D" in styles.body
    assert b"--color-bg: #0b0f14" not in styles.body
    assert script.status_code == 200
    assert b"/api/runs" in script.body
    assert dashboard_data.status_code == 200
    assert b"deriveStability" in dashboard_data.body
    assert demo.status_code == 200
    assert b"CrashAnvil Demo Target" in demo.body
    assert b"throw new Error" in demo.body
    assert private.status_code == 404


@async_test
async def test_history_routes_return_persisted_runs_and_404_for_unknown_ids(server_dependencies, tmp_path):
    app = server_dependencies.server.create_app(report_dir=tmp_path / "reports", db_path=tmp_path / "db.sqlite3",
                                               control_token="test-token")
    report_path = tmp_path / "listed-run.json"
    report_path.write_text(json.dumps({"run_id": "listed-run", "status": "PASSED"}), encoding="utf-8")
    app.state.store.upsert_report(make_report(run_id="listed-run", status="PASSED"), report_path)
    headers = {"X-Control-Token": "test-token"}

    history = await asgi_request(app, "GET", "/api/history", headers=headers)
    detail = await asgi_request(app, "GET", "/api/history/listed-run", headers=headers)
    missing = await asgi_request(app, "GET", "/api/history/missing", headers=headers)
    for index in range(105):
        status = "CRASHED" if index == 0 else "PASSED"
        app.state.store.upsert_report(make_report(run_id=f"extra-{index}", status=status), report_path)
    summary = await asgi_request(app, "GET", "/api/history/summary", headers=headers)
    unauthorized_summary = await asgi_request(app, "GET", "/api/history/summary")

    assert history.status_code == 200
    assert [run["run_id"] for run in history.json()] == ["listed-run"]
    assert summary.status_code == 200
    assert summary.json() == {"passed": 105, "crashed": 1, "total": 106}
    assert unauthorized_summary.status_code == 401
    assert detail.status_code == 200
    assert detail.json()["status"] == "PASSED"
    assert missing.status_code == 404


@async_test
async def test_start_rejects_duplicate_run_stop_signals_engine_and_persists_report(server_dependencies,
                                                                                  monkeypatch, tmp_path):
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def fake_run_test(config, *, on_event, stop_event, report_dir):
        entered.set()
        await stop_event.wait()
        stopped.set()
        return make_report()

    install_engine(monkeypatch, fake_run_test)
    app = server_dependencies.server.create_app(report_dir=tmp_path / "reports", db_path=tmp_path / "db.sqlite3",
                                                control_token="test-token")
    headers = {"X-Control-Token": "test-token"}
    first = await asgi_request(app, "POST", "/api/runs", headers=headers, body=run_config_payload())
    await asyncio.wait_for(entered.wait(), timeout=2)
    duplicate = await asgi_request(app, "POST", "/api/runs", headers=headers, body=run_config_payload())
    task = app.state.active_task
    stop = await asgi_request(app, "POST", "/api/runs/stop", headers=headers)
    await asyncio.wait_for(stopped.wait(), timeout=2)
    await asyncio.wait_for(task, timeout=2)
    store = app.state.store

    assert first.status_code == 202
    assert first.json()["status"] == "RUNNING"
    assert duplicate.status_code == 409
    assert stop.status_code == 200
    assert stop.json() == {"stopped": True}
    saved_run = store.get_run("completed-run")
    assert saved_run["status"] == "STOPPED"
    saved_report = Path(saved_run["report_path"])
    assert saved_report.is_file()
    assert json.loads(saved_report.read_text(encoding="utf-8"))["run_id"] == "completed-run"


@async_test
async def test_websocket_fanout_survives_disconnected_client_without_stopping_run(server_dependencies,
                                                                                monkeypatch, tmp_path):
    entered = asyncio.Event()
    release = asyncio.Event()
    completed = asyncio.Event()

    async def fake_run_test(config, *, on_event, stop_event, report_dir):
        entered.set()
        await on_event(RunEvent("progress", "2026-12-20T12:00:00+00:00", {"completed": 1}))
        await release.wait()
        completed.set()
        return make_report(run_id="fanout-run", status="PASSED")

    install_engine(monkeypatch, fake_run_test)
    app = server_dependencies.server.create_app(report_dir=tmp_path / "reports", db_path=tmp_path / "db.sqlite3",
                                                control_token="test-token")
    disconnected = WebSocketSession(app, "/ws?token=test-token")
    connected = WebSocketSession(app, "/ws?token=test-token")
    assert (await disconnected.receive())["type"] == "websocket.accept"
    assert (await connected.receive())["type"] == "websocket.accept"
    await disconnected.close()

    start = await asgi_request(app, "POST", "/api/runs", headers={"X-Control-Token": "test-token"},
                               body=run_config_payload())
    await asyncio.wait_for(entered.wait(), timeout=2)
    event_message = await connected.receive()
    while event_message["type"] != "websocket.send":
        event_message = await connected.receive()
    event_payload = json.loads(event_message["text"])
    duplicate = await asgi_request(app, "POST", "/api/runs", headers={"X-Control-Token": "test-token"},
                                   body=run_config_payload())

    assert start.status_code == 202
    assert event_payload == {
        "event_type": "progress",
        "timestamp": "2026-12-20T12:00:00+00:00",
        "payload": {"completed": 1},
    }
    assert duplicate.status_code == 409
    assert not completed.is_set()

    task = app.state.active_task
    release.set()
    await asyncio.wait_for(task, timeout=2)
    assert server_dependencies.stores[0].get_run("fanout-run")["status"] == "PASSED"
    await connected.close()
