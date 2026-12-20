"""Desktop launcher and loopback UI server lifecycle."""

from __future__ import annotations

import ctypes
import os
import secrets
import shutil
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from fastapi import Header, HTTPException
from fastapi.responses import FileResponse

from src.paths import resource_path, writable_data_root


HOST = "127.0.0.1"
STARTUP_TIMEOUT_SECONDS = 15.0
SHUTDOWN_TIMEOUT_SECONDS = 5.0
APP_WINDOW_SIZE = (1280, 820)
APP_MINIMUM_SIZE = (1024, 680)
APP_DIR = Path(__file__).resolve().parents[2]
UI_DIR = resource_path("src", "ui")
ICON_PATH = resource_path("assets", "icon.ico")
_TASKBAR_ICON_HANDLES: list[int] = []
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def _attach_frontend_routes(app, control_token: str, report_dir: Path) -> None:
    @app.get("/", include_in_schema=False)
    async def index_page():
        return FileResponse(UI_DIR / "index.html")

    @app.get("/styles.css", include_in_schema=False)
    async def styles_file():
        return FileResponse(UI_DIR / "styles.css", media_type="text/css")

    @app.get("/app.js", include_in_schema=False)
    async def app_script():
        return FileResponse(UI_DIR / "app.js", media_type="text/javascript")

    @app.get("/dashboard-data.js", include_in_schema=False)
    async def dashboard_data_script():
        return FileResponse(UI_DIR / "dashboard-data.js", media_type="text/javascript")

    @app.get("/api/reports/{report_name:path}", include_in_schema=False)
    async def report_file(report_name: str, x_control_token: str | None = Header(default=None)):
        if x_control_token is None or not secrets.compare_digest(x_control_token, control_token):
            raise HTTPException(status_code=401, detail="Invalid or missing control token")
        if report_name != Path(report_name).name:
            raise HTTPException(status_code=404, detail="Report not found")
        report_root = report_dir.resolve()
        report_path = (report_root / report_name).resolve()
        if not report_path.is_relative_to(report_root) or not report_path.is_file():
            raise HTTPException(status_code=404, detail="Report not found")
        return FileResponse(report_path)


def _legacy_user_data_roots(executable_dir: Path) -> tuple[Path, ...]:
    if executable_dir.name.lower() == "crashanvil":
        return executable_dir / "dist" / "CrashAnvil", executable_dir
    return (executable_dir,)


def _migrate_legacy_user_data(sources: Path | tuple[Path, ...], destination: Path) -> None:
    if isinstance(sources, Path):
        sources = (sources,)

    existing_sources = tuple(
        source for source in sources if source.resolve() != destination.resolve() and source.exists()
    )
    if not existing_sources:
        return

    destination_database = destination / "crashanvil.sqlite3"
    if not destination_database.exists():
        for source in existing_sources:
            database = source / "crashanvil.sqlite3"
            if database.is_file():
                destination.mkdir(parents=True, exist_ok=True)
                with sqlite3.connect(database) as source_connection:
                    with sqlite3.connect(destination_database) as destination_connection:
                        source_connection.backup(destination_connection)
                break

    for source in existing_sources:
        source_directory = source / "reports"
        if not source_directory.is_dir():
            continue
        for source_file in source_directory.rglob("*"):
            if not source_file.is_file():
                continue
            relative_path = source_file.relative_to(source_directory)
            destination_file = destination / "reports" / relative_path
            if destination_file.exists():
                continue
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination_file)

    destination_profile = destination / "webview"
    if destination_profile.exists():
        return
    for source in existing_sources:
        source_profile = source / "webview"
        if source_profile.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source_profile, destination_profile)
            break


def _available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((HOST, 0))
        return listener.getsockname()[1]


def _wait_until_ready(base_url: str, server, timeout: float = STARTUP_TIMEOUT_SECONDS) -> None:
    deadline = time.monotonic() + timeout
    health_url = f"{base_url}/api/health"
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if getattr(server, "started", False):
            try:
                with urlopen(health_url, timeout=0.5) as response:
                    if response.status == 200:
                        return
            except (OSError, URLError) as error:
                last_error = error
        if server.should_exit and getattr(server, "started", False):
            raise RuntimeError("Local server stopped before becoming ready")
        time.sleep(0.1)
    raise RuntimeError(f"Local server did not become ready at {health_url}: {last_error}")


def _stop_active_run(base_url: str, token: str) -> None:
    request = Request(
        f"{base_url}/api/runs/stop",
        data=b"{}",
        headers={"X-Control-Token": token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=1.0):
            pass
    except (OSError, URLError):
        pass


def _set_windows_taskbar_icon(window, icon_path: Path) -> None:
    if sys.platform != "win32" or window.native is None:
        return
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        load_image = user32.LoadImageW
        load_image.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        load_image.restype = wintypes.HANDLE
        icon_handle = load_image(None, str(icon_path), 1, 0, 0, 0x00000010 | 0x00000040)
        if not icon_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        send_message = user32.SendMessageW
        send_message.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        send_message.restype = wintypes.LPARAM
        hwnd = int(window.native.Handle.ToInt64())
        send_message(hwnd, 0x0080, 0, icon_handle)
        send_message(hwnd, 0x0080, 1, icon_handle)
        _TASKBAR_ICON_HANDLES.append(icon_handle)
    except (AttributeError, OSError, TypeError, ValueError) as error:
        raise RuntimeError("Could not set the CrashAnvil Windows taskbar icon") from error


def _server_config(app, port: int):
    import uvicorn

    return uvicorn.Config(
        app,
        host=HOST,
        port=port,
        log_level="warning",
        log_config=None,
        access_log=False,
    )


def _configure_windows_webview_runtime() -> None:
    if sys.platform != "win32":
        return
    arguments = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    if "--disable-gpu" not in arguments.split():
        arguments = f"{arguments} --disable-gpu".strip()
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = arguments


def _open_desktop_or_browser(url: str) -> bool:
    _configure_windows_webview_runtime()
    try:
        import webview
    except ImportError as error:
        raise RuntimeError("Install pywebview to open the CrashAnvil desktop window") from error

    window = webview.create_window(
        "CrashAnvil",
        url,
        width=APP_WINDOW_SIZE[0],
        height=APP_WINDOW_SIZE[1],
        min_size=APP_MINIMUM_SIZE,
        background_color="#181715",
        text_select=True,
    )
    if sys.platform == "win32":
        window.events.shown += lambda: _set_windows_taskbar_icon(window, ICON_PATH)
    webview.start(
        debug=False,
        icon=str(ICON_PATH),
        private_mode=False,
        storage_path=str(writable_data_root() / "webview"),
    )
    return True


def main() -> int:
    try:
        import uvicorn
        from src.api.server import create_app
    except ImportError as error:
        print(f"CrashAnvil dependencies are unavailable: {error}")
        return 1

    port = _available_port()
    base_url = f"http://{HOST}:{port}"
    token = secrets.token_urlsafe(32)
    data_root = writable_data_root()
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        _migrate_legacy_user_data(_legacy_user_data_roots(executable_dir), data_root)
    data_root.mkdir(parents=True, exist_ok=True)
    report_dir = data_root / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    app = create_app(
        report_dir=report_dir,
        db_path=data_root / "crashanvil.sqlite3",
        control_token=token,
    )
    _attach_frontend_routes(app, token, report_dir)
    server = uvicorn.Server(_server_config(app, port))
    server_thread = threading.Thread(target=server.run, name="crashanvil-uvicorn", daemon=True)
    server_thread.start()

    try:
        _wait_until_ready(base_url, server)
        launch_url = f"{base_url}/#token={token}"
        if not _open_desktop_or_browser(launch_url):
            raise RuntimeError("Could not open the CrashAnvil desktop window")
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        print(f"Could not start CrashAnvil UI: {error}")
        return 1
    finally:
        _stop_active_run(base_url, token)
        server.should_exit = True
        server_thread.join(timeout=SHUTDOWN_TIMEOUT_SECONDS)
        if server_thread.is_alive():
            print("Warning: local server did not stop within the shutdown timeout")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
