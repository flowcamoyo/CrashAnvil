import asyncio
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_runtime_modules_live_under_requested_src_packages():
    expected = {
        "src/core/models.py",
        "src/core/engine.py",
        "src/core/storage.py",
        "src/api/server.py",
        "src/ui/index.html",
        "src/ui/styles.css",
        "src/ui/app.js",
        "src/ui/demo_target.html",
        "src/paths.py",
        "src/__init__.py",
        "src/core/__init__.py",
        "src/api/__init__.py",
        "src/ui/__init__.py",
    }

    missing = sorted(path for path in expected if not (ROOT / path).is_file())
    assert not missing, f"Missing requested package files: {missing}"


def test_root_entry_points_resolve_packages_in_isolated_python():
    main_check = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            f"import runpy; runpy.run_path(r'{ROOT / 'main.py'}', run_name='package_import_check'); "
            "import src.api.server",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    cli_check = subprocess.run(
        [sys.executable, "-I", str(ROOT / "crashanvil_cli.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert main_check.returncode == 0, main_check.stderr
    assert cli_check.returncode == 0, cli_check.stderr
    assert "--target" in cli_check.stdout


def test_resource_path_supports_source_tree_and_pyinstaller_bundle(tmp_path, monkeypatch):
    from src.paths import resource_path

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert resource_path("src", "ui", "index.html") == ROOT / "src" / "ui" / "index.html"

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert resource_path("src", "ui", "index.html") == tmp_path / "src" / "ui" / "index.html"


def test_writable_data_root_uses_local_app_data_when_frozen(tmp_path, monkeypatch):
    from src.paths import writable_data_root

    executable_dir = tmp_path / "application"
    local_app_data = tmp_path / "profile" / "AppData" / "Local"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable_dir / "CrashAnvil.exe"))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))

    assert writable_data_root() == local_app_data / "CrashAnvil"


def test_writable_data_root_falls_back_to_executable_directory_without_local_app_data(tmp_path, monkeypatch):
    from src.paths import writable_data_root

    executable_dir = tmp_path / "application"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable_dir / "CrashAnvil.exe"))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    assert writable_data_root() == executable_dir.resolve()


def test_writable_data_root_fallback_stays_outside_executable_directory(tmp_path, monkeypatch):
    from src.paths import writable_data_root

    user_profile = tmp_path / "user"
    executable_dir = user_profile / "AppData" / "Local" / "CrashAnvil"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable_dir / "CrashAnvil.exe"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_profile))
    monkeypatch.setenv("LOCALAPPDATA", str(executable_dir / "nested"))

    result = writable_data_root().resolve()

    assert not result.is_relative_to(executable_dir.resolve())


def test_writable_data_root_fallback_uses_alternate_location_when_default_is_inside_executable(tmp_path, monkeypatch):
    from src.paths import writable_data_root

    user_profile = tmp_path / "user"
    executable_dir = user_profile / "AppData" / "Local" / "CrashAnvil"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable_dir / "CrashAnvil.exe"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_profile))
    monkeypatch.setenv("LOCALAPPDATA", str(executable_dir / "nested"))

    assert writable_data_root() == user_profile / "AppData" / "Local" / "CrashAnvilData"


def test_writable_data_root_ignores_local_app_data_inside_executable_directory(tmp_path, monkeypatch):
    from src.paths import writable_data_root

    executable_dir = tmp_path / "CrashAnvil"
    user_profile = tmp_path / "user"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable_dir / "CrashAnvil.exe"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_profile))
    monkeypatch.setenv("LOCALAPPDATA", str(executable_dir / "nested"))

    assert writable_data_root() == (user_profile / "AppData" / "Local" / "CrashAnvil").resolve()


def test_writable_data_root_stays_in_project_for_source_runs(monkeypatch):
    from src.paths import writable_data_root

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert writable_data_root() == ROOT


def test_server_static_routes_use_src_ui_assets(tmp_path):
    pytest.importorskip("fastapi")
    from src.api.server import create_app

    app = create_app(report_dir=tmp_path / "reports", db_path=tmp_path / "history.sqlite3")

    assert app.state.static_dir == ROOT / "src" / "ui"
    static_routes = {
        route.path: route.endpoint
        for route in app.routes
        if route.path in {"/", "/styles.css", "/app.js", "/dashboard-data.js", "/demo"}
    }
    assert "/dashboard-data.js" in static_routes

    async def check_assets():
        responses = {path: await endpoint() for path, endpoint in static_routes.items()}
        assert {path: Path(response.path) for path, response in responses.items()} == {
            "/": app.state.static_dir / "index.html",
            "/styles.css": app.state.static_dir / "styles.css",
            "/app.js": app.state.static_dir / "app.js",
            "/dashboard-data.js": app.state.static_dir / "dashboard-data.js",
            "/demo": app.state.static_dir / "demo_target.html",
        }

    asyncio.run(check_assets())
