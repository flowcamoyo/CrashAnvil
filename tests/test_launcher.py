from pathlib import Path
import os
import sqlite3
import sys
import tempfile
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.ui import launcher as main


def test_legacy_user_data_roots_include_previous_dist_bundle_before_project_root(tmp_path):
    executable_dir = tmp_path / "CrashAnvil"

    assert main._legacy_user_data_roots(executable_dir) == (
        executable_dir / "dist" / "CrashAnvil",
        executable_dir,
    )


def test_migrate_legacy_user_data_copies_missing_files_without_overwriting(tmp_path):
    source = tmp_path / "legacy"
    destination = tmp_path / "new"
    (source / "reports").mkdir(parents=True)
    (source / "webview").mkdir()
    with sqlite3.connect(source / "crashanvil.sqlite3") as connection:
        connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO runs DEFAULT VALUES")
    (source / "reports" / "old.json").write_text("legacy report")
    (source / "reports" / "collision.json").write_text("legacy report")
    (source / "webview" / "Preferences").write_text("legacy profile")
    (destination / "reports").mkdir(parents=True)
    (destination / "reports" / "collision.json").write_text("new report")

    main._migrate_legacy_user_data(source, destination)

    with sqlite3.connect(destination / "crashanvil.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone() == (1,)
    assert (destination / "reports" / "old.json").read_text() == "legacy report"
    assert (destination / "reports" / "collision.json").read_text() == "new report"
    assert (destination / "webview" / "Preferences").read_text() == "legacy profile"
    with sqlite3.connect(source / "crashanvil.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone() == (1,)
    assert (source / "reports" / "collision.json").read_text() == "legacy report"


def test_migrate_legacy_user_data_prefers_primary_database_and_webview_profile(tmp_path):
    primary = tmp_path / "previous-app"
    secondary = tmp_path / "project-root"
    destination = tmp_path / "new"
    primary.mkdir()
    secondary.mkdir()
    with sqlite3.connect(primary / "crashanvil.sqlite3") as connection:
        connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO runs DEFAULT VALUES")
    with sqlite3.connect(secondary / "crashanvil.sqlite3") as connection:
        connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
    (primary / "webview" / "Cache").mkdir(parents=True)
    (primary / "webview" / "Cache" / "entry").write_text("primary profile")
    (secondary / "webview" / "Cache").mkdir(parents=True)
    (secondary / "webview" / "Cache" / "entry").write_text("secondary profile")
    (secondary / "webview" / "Preferences").write_text("secondary settings")

    main._migrate_legacy_user_data((primary, secondary), destination)

    with sqlite3.connect(destination / "crashanvil.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone() == (1,)
    assert (destination / "webview" / "Cache" / "entry").read_text() == "primary profile"
    assert not (destination / "webview" / "Preferences").exists()


def test_migrate_legacy_user_data_never_replaces_existing_database_or_profile(tmp_path):
    source = tmp_path / "legacy"
    destination = tmp_path / "new"
    source.mkdir()
    with sqlite3.connect(source / "crashanvil.sqlite3") as connection:
        connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO runs DEFAULT VALUES")
    (source / "webview").mkdir()
    (source / "webview" / "Preferences").write_text("legacy profile")
    destination.mkdir()
    with sqlite3.connect(destination / "crashanvil.sqlite3") as connection:
        connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
    (destination / "webview").mkdir(parents=True)
    (destination / "webview" / "Preferences").write_text("existing profile")

    main._migrate_legacy_user_data(source, destination)

    with sqlite3.connect(destination / "crashanvil.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone() == (0,)
    assert (destination / "webview" / "Preferences").read_text() == "existing profile"
    assert (source / "webview" / "Preferences").read_text() == "legacy profile"


def test_migrate_legacy_user_data_preserves_sqlite_wal_transactions(tmp_path):
    source = tmp_path / "legacy"
    destination = tmp_path / "new"
    source.mkdir()
    source_database = source / "crashanvil.sqlite3"
    connection = sqlite3.connect(source_database)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
    connection.execute("INSERT INTO runs DEFAULT VALUES")
    connection.commit()
    assert Path(f"{source_database}-wal").exists()

    try:
        main._migrate_legacy_user_data(source, destination)
    finally:
        connection.close()

    with sqlite3.connect(destination / "crashanvil.sqlite3") as migrated:
        assert migrated.execute("SELECT count(*) FROM runs").fetchone() == (1,)


def test_migrate_legacy_user_data_does_not_copy_fuzzforge_database(tmp_path):
    source = tmp_path / "legacy"
    destination = tmp_path / "new"
    source.mkdir()
    (source / "fuzzforge.sqlite3").write_text("legacy fuzzforge database")

    main._migrate_legacy_user_data(source, destination)

    assert not (destination / "fuzzforge.sqlite3").exists()
    assert (source / "fuzzforge.sqlite3").read_text() == "legacy fuzzforge database"


def test_wait_until_ready_skips_health_probe_until_server_started(monkeypatch):
    calls = []

    class Response:
        def __init__(self, status):
            self.status = status

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

    server = SimpleNamespace(should_exit=True, started=False)

    def urlopen(url, timeout):
        calls.append(url)
        return Response(200)

    ticks = iter((0.0, 0.0, 0.0, 0.0))
    probes_before_start = []

    def urlopen(url, timeout):
        calls.append(url)
        probes_before_start.append(not server.started)
        return Response(200)

    monkeypatch.setattr(main, "urlopen", urlopen)
    monkeypatch.setattr(main.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(main.time, "sleep", lambda _: setattr(server, "started", True))

    main._wait_until_ready("http://127.0.0.1:1234", server, timeout=1)

    assert probes_before_start == [False]
    assert calls == ["http://127.0.0.1:1234/api/health"]


def test_windows_webview_adds_software_rendering_without_dropping_existing_args(monkeypatch):
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--disable-features=ElasticOverscroll")

    main._configure_windows_webview_runtime()

    assert os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] == "--disable-features=ElasticOverscroll --disable-gpu"


def test_non_windows_webview_runtime_keeps_browser_args_unchanged(monkeypatch):
    monkeypatch.setattr(main.sys, "platform", "linux")
    monkeypatch.setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--existing-flag")

    monkeypatch.setattr(main, "os", __import__("os"))
    main._configure_windows_webview_runtime()

    assert main.os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] == "--existing-flag"


def test_pywebview_window_uses_crashanvil_size_minimum_and_icon(monkeypatch):
    calls = {}

    class Event:
        def __iadd__(self, callback):
            calls["shown_callback"] = callback
            return self

    window = SimpleNamespace(events=SimpleNamespace(shown=Event()))

    def create_window(*args, **kwargs):
        calls.update(title=args[0], url=args[1], **kwargs)
        return window

    webview = SimpleNamespace(
        create_window=create_window,
        start=lambda **kwargs: calls.update(start=kwargs),
    )
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(main, "writable_data_root", lambda: Path("C:/CrashAnvilData"))
    set_icon_calls = []
    monkeypatch.setattr(main, "_set_windows_taskbar_icon", lambda actual_window, icon: set_icon_calls.append((actual_window, icon)))

    assert main._open_desktop_or_browser("http://127.0.0.1:1234/#token=secret")

    assert calls["title"] == "CrashAnvil"
    assert calls["width"] == 1280
    assert calls["height"] == 820
    assert calls["min_size"] == (1024, 680)
    assert calls["start"] == {
        "debug": False,
        "icon": str(main.ICON_PATH),
        "private_mode": False,
        "storage_path": str(Path("C:/CrashAnvilData") / "webview"),
    }
    calls["shown_callback"]()
    assert set_icon_calls == [(window, main.ICON_PATH)]


def test_launcher_never_falls_back_to_a_browser_window(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    with pytest.raises(RuntimeError, match="pywebview"):
        main._open_desktop_or_browser("http://127.0.0.1:1234/")


def test_launcher_propagates_pywebview_window_failure_without_fallback(monkeypatch):
    webview = SimpleNamespace(
        create_window=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("embedded view failed")),
        start=lambda **kwargs: pytest.fail("pywebview startup should not be called after window failure"),
    )
    monkeypatch.setitem(sys.modules, "webview", webview)

    with pytest.raises(RuntimeError, match="embedded view failed"):
        main._open_desktop_or_browser("http://127.0.0.1:1234/")


def test_uvicorn_configuration_skips_console_formatter_for_windowed_builds():
    from fastapi import FastAPI

    config = main._server_config(FastAPI(), 12345)

    assert config.log_config is None
    assert config.access_log is False


def test_launcher_reports_missing_pywebview(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)

    with pytest.raises(RuntimeError, match="Install pywebview"):
        main._open_desktop_or_browser("http://127.0.0.1:1234/")
