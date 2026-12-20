from __future__ import annotations

import asyncio
from dataclasses import asdict, is_dataclass
import json
import secrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from src.core import storage
from src.core.models import RunConfig, RunEvent
from src.paths import resource_path


_LOOPBACK_HOST = "127.0.0.1"
_EVENT_QUEUE_SIZE = 1000


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def create_app(
    report_dir: Path = Path("reports"),
    db_path: Path = Path("crashanvil.sqlite3"),
    control_token: str | None = None,
) -> FastAPI:
    """Create the local CrashAnvil API and its single-run coordinator."""
    app = FastAPI()
    store = storage.RunStore(db_path)
    store.initialize()
    token = control_token or secrets.token_urlsafe(32)

    app.state.server_host = _LOOPBACK_HOST
    app.state.control_token = token
    app.state.store = store
    app.state.report_dir = Path(report_dir)
    app.state.static_dir = resource_path("src", "ui")
    app.state.active_task = None
    app.state.stop_event = None
    app.state.clients = set()
    app.state.run_lock = asyncio.Lock()

    def token_matches(value: str | None) -> bool:
        return isinstance(value, str) and secrets.compare_digest(
            value.encode("utf-8"), app.state.control_token.encode("utf-8")
        )

    def require_token(value: str | None) -> None:
        if not token_matches(value):
            raise HTTPException(status_code=401, detail="Invalid or missing control token")

    async def fan_out(event: RunEvent) -> None:
        message = json.dumps(_jsonable(event), separators=(",", ":"))
        for queue in tuple(app.state.clients):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                continue

    async def execute_run(config: RunConfig, stop_event: asyncio.Event) -> None:
        try:
            from src.core.engine import run_test

            report = await run_test(
                config,
                on_event=fan_out,
                stop_event=stop_event,
                report_dir=app.state.report_dir,
            )
            report_path = storage.save_report(report, app.state.report_dir)
            app.state.store.upsert_report(report, report_path)
            await fan_out(
                RunEvent(
                    event_type="run_finished",
                    timestamp=report.finished_at or report.started_at,
                    payload={"run_id": report.run_id, "status": report.status},
                )
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await fan_out(
                RunEvent(
                    event_type="error",
                    timestamp="",
                    payload={"message": str(exc)},
                )
            )
        finally:
            async with app.state.run_lock:
                if app.state.active_task is asyncio.current_task():
                    app.state.active_task = None
                    app.state.stop_event = None

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(app.state.static_dir / "index.html", media_type="text/html")

    @app.get("/styles.css")
    async def styles() -> FileResponse:
        return FileResponse(app.state.static_dir / "styles.css", media_type="text/css")

    @app.get("/app.js")
    async def script() -> FileResponse:
        return FileResponse(app.state.static_dir / "app.js", media_type="text/javascript")

    @app.get("/dashboard-data.js")
    async def dashboard_data_script() -> FileResponse:
        return FileResponse(app.state.static_dir / "dashboard-data.js", media_type="text/javascript")

    @app.get("/demo", include_in_schema=False)
    async def demo_target() -> FileResponse:
        return FileResponse(app.state.static_dir / "demo_target.html", media_type="text/html")

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    async def get_config(x_control_token: str | None = Header(default=None)) -> dict[str, Any]:
        require_token(x_control_token)
        return _jsonable(RunConfig())

    @app.get("/api/history")
    async def get_history(
        limit: int = Query(default=100, ge=1, le=1000),
        x_control_token: str | None = Header(default=None),
    ) -> list[dict[str, Any]]:
        require_token(x_control_token)
        return app.state.store.list_runs(limit=limit)

    @app.get("/api/history/summary")
    async def get_history_summary(x_control_token: str | None = Header(default=None)) -> dict[str, int]:
        require_token(x_control_token)
        return app.state.store.stability_summary()

    @app.get("/api/history/{run_id}")
    async def get_history_item(run_id: str, x_control_token: str | None = Header(default=None)) -> Any:
        require_token(x_control_token)
        run = app.state.store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        report_path = Path(run["report_path"])
        try:
            return json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=404, detail="Run report not found") from exc

    @app.post("/api/runs", status_code=202)
    async def start_run(request: Request, x_control_token: str | None = Header(default=None)) -> dict[str, Any]:
        require_token(x_control_token)
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("Run configuration must be a JSON object")
            if isinstance(payload.get("viewport"), list):
                payload["viewport"] = tuple(payload["viewport"])
            config = RunConfig(**payload)
            config.validate()
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        async with app.state.run_lock:
            active_task = app.state.active_task
            if active_task is not None and not active_task.done():
                raise HTTPException(status_code=409, detail="A run is already active")
            stop_event = asyncio.Event()
            app.state.stop_event = stop_event
            app.state.active_task = asyncio.create_task(execute_run(config, stop_event))
        return {"status": "RUNNING"}

    @app.post("/api/runs/stop")
    async def stop_run(x_control_token: str | None = Header(default=None)) -> dict[str, bool]:
        require_token(x_control_token)
        async with app.state.run_lock:
            active_task = app.state.active_task
            stop_event = app.state.stop_event
            if active_task is None or active_task.done() or stop_event is None:
                return {"stopped": False}
            stop_event.set()
        return {"stopped": True}

    @app.websocket("/ws")
    async def websocket_events(websocket: WebSocket, token: str | None = Query(default=None)) -> None:
        if not token_matches(token):
            await websocket.close(code=4401)
            return

        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=_EVENT_QUEUE_SIZE)
        app.state.clients.add(queue)
        await websocket.accept()
        try:
            while True:
                next_event = asyncio.create_task(queue.get())
                next_message = asyncio.create_task(websocket.receive())
                done, pending = await asyncio.wait(
                    (next_event, next_message),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

                if next_message in done:
                    message = next_message.result()
                    if message["type"] == "websocket.disconnect":
                        break
                    if message["type"] == "websocket.receive" and message.get("text") is None:
                        continue
                if next_event in done:
                    await websocket.send_text(next_event.result())
        except WebSocketDisconnect:
            pass
        finally:
            app.state.clients.discard(queue)

    return app
