from concurrent.futures import ThreadPoolExecutor
import errno
import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import threading
import threading

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import storage
from src.core.models import ActionRecord, RunConfig, RunReport
from src.core.storage import RunStore, save_report


def make_report(**overrides):
    values = {
        "schema_version": 1,
        "run_id": "run-123",
        "started_at": "2026-12-19T12:34:56.123456+00:00",
        "finished_at": "2026-12-19T12:35:01.123456+00:00",
        "config": RunConfig(
            target_mode="web",
            target="https://example.test/app",
            action_count=50,
            delay_ms=20,
            seed=73,
            weights={"click": 2, "drag": 0},
            exclude_selectors=[".private"],
            continue_on_error=True,
            viewport=(1024, 768),
        ),
        "status": "CRASHED",
        "reason": "page error",
        "actions": [ActionRecord(0, "click", {"x": 10, "y": 20}, "2026-12-19T12:34:57Z", "error", "page error")],
        "errors": [{"kind": "PageError", "message": "page error"}],
        "metrics": {"duration_ms": 5000, "completed_actions": 1},
        "screenshot_path": "20261219T123456_seed_73.png",
    }
    values.update(overrides)
    return RunReport(**values)


def test_save_report_round_trips_complete_report_and_keeps_screenshot_path_relative(tmp_path):
    report = make_report()

    saved_path = save_report(report, tmp_path)
    payload = json.loads(saved_path.read_text(encoding="utf-8"))

    assert saved_path.is_file()
    assert payload == {
        "schema_version": 1,
        "run_id": "run-123",
        "started_at": "2026-12-19T12:34:56.123456+00:00",
        "finished_at": "2026-12-19T12:35:01.123456+00:00",
        "config": {
            "target_mode": "web",
            "target": "https://example.test/app",
            "action_count": 50,
            "delay_ms": 20,
            "seed": 73,
            "weights": {"click": 2, "drag": 0},
            "exclude_selectors": [".private"],
            "continue_on_error": True,
            "viewport": [1024, 768],
        },
        "status": "CRASHED",
        "reason": "page error",
        "actions": [
            {
                "index": 0,
                "kind": "click",
                "params": {"x": 10, "y": 20},
                "timestamp": "2026-12-19T12:34:57Z",
                "result": "error",
                "error": "page error",
            }
        ],
        "errors": [{"kind": "PageError", "message": "page error"}],
        "metrics": {"duration_ms": 5000, "completed_actions": 1},
        "screenshot_path": "20261219T123456_seed_73.png",
    }
    assert not Path(payload["screenshot_path"]).is_absolute()


def test_save_report_uses_schema_version_from_report(tmp_path):
    saved_path = save_report(make_report(schema_version=7), tmp_path)

    assert json.loads(saved_path.read_text(encoding="utf-8"))["schema_version"] == 7


def test_save_report_saves_when_hardlinks_are_unsupported(tmp_path, monkeypatch):
    def fail_link(source, destination):
        raise OSError(errno.EOPNOTSUPP, "hardlinks are unsupported")

    monkeypatch.setattr(storage.os, "link", fail_link)

    saved_path = save_report(make_report(), tmp_path)

    assert json.loads(saved_path.read_text(encoding="utf-8"))["run_id"] == "run-123"


def test_save_report_serializes_path_values_as_strings(tmp_path):
    path_value = tmp_path / "artifact.bin"
    saved_path = save_report(make_report(metrics={"artifact": path_value}), tmp_path)

    assert json.loads(saved_path.read_text(encoding="utf-8"))["metrics"] == {
        "artifact": str(path_value)
    }


def test_save_report_copies_available_screenshot_to_timestamp_seed_name_and_stores_relative_path(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(b"png-bytes")
    report_dir = tmp_path / "reports"
    report = make_report(screenshot_path=str(source))

    saved_path = save_report(report, report_dir)
    payload = json.loads(saved_path.read_text(encoding="utf-8"))

    assert saved_path.name == "20261219T123456123456_seed_73.json"
    assert payload["screenshot_path"] == "20261219T123456123456_seed_73.png"
    assert (report_dir / payload["screenshot_path"]).read_bytes() == b"png-bytes"


def test_unavailable_absolute_screenshot_path_is_stored_as_relative_expected_name(tmp_path):
    missing_screenshot = tmp_path / "gone.png"
    saved_path = save_report(make_report(screenshot_path=str(missing_screenshot)), tmp_path / "reports")

    payload = json.loads(saved_path.read_text(encoding="utf-8"))

    assert payload["screenshot_path"] == "20261219T123456123456_seed_73.png"
    assert not Path(payload["screenshot_path"]).is_absolute()


def test_save_report_does_not_replace_existing_report_when_atomic_replace_fails(tmp_path, monkeypatch):
    report = make_report()
    saved_path = save_report(report, tmp_path)
    original_contents = saved_path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("disk unavailable")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError, match="disk unavailable"):
        save_report(make_report(status="PASSED"), tmp_path)

    assert saved_path.read_bytes() == original_contents
    assert list(tmp_path.iterdir()) == [saved_path]


def test_run_store_inserts_and_lists_searchable_report_metadata(tmp_path):
    report_path = tmp_path / "reports" / "run.json"
    store = RunStore(tmp_path / "history.sqlite3")
    store.initialize()

    store.upsert_report(make_report(), report_path)
    runs = store.list_runs()

    assert len(runs) == 1
    assert runs[0]["run_id"] == "run-123"
    assert runs[0]["started_at"] == "2026-12-19T12:34:56.123456+00:00"
    assert runs[0]["seed"] == 73
    assert runs[0]["target"] == "https://example.test/app"
    assert runs[0]["status"] == "CRASHED"
    assert runs[0]["config"]["weights"] == {"click": 2, "drag": 0}
    assert runs[0]["report_path"] == str(report_path)
    assert runs[0]["error_count"] == 1
    assert runs[0]["progress"] == 1


def test_run_store_gets_report_and_returns_none_for_unknown_run(tmp_path):
    store = RunStore(tmp_path / "history.sqlite3")
    store.initialize()
    expected_path = tmp_path / "report.json"
    store.upsert_report(make_report(), expected_path)

    found = store.get_run("run-123")

    assert found is not None
    assert found["run_id"] == "run-123"
    assert found["report_path"] == str(expected_path)
    assert found["status"] == "CRASHED"
    assert store.get_run("missing") is None


def test_run_store_upsert_updates_existing_run_without_duplicate_history_rows(tmp_path):
    store = RunStore(tmp_path / "history.sqlite3")
    store.initialize()
    report_path = tmp_path / "report.json"
    store.upsert_report(make_report(status="RUNNING", finished_at=None), report_path)
    store.upsert_report(make_report(status="PASSED", errors=[], actions=[]), report_path)

    runs = store.list_runs()

    assert len(runs) == 1
    assert runs[0]["status"] == "PASSED"
    assert runs[0]["error_count"] == 0
    assert runs[0]["progress"] == 0


def test_stability_summary_counts_all_completed_statuses_and_excludes_stopped(tmp_path):
    store = RunStore(tmp_path / "history.sqlite3")
    store.initialize()
    report_path = tmp_path / "report.json"
    for index in range(105):
        store.upsert_report(make_report(run_id=f"passed-{index}", status="PASSED"), report_path)
    store.upsert_report(make_report(run_id="crashed", status="CRASHED"), report_path)
    store.upsert_report(make_report(run_id="stopped", status="STOPPED"), report_path)

    assert store.stability_summary() == {"passed": 105, "crashed": 1, "total": 106}


def test_missing_screenshot_does_not_prevent_authoritative_json_report_save(tmp_path):
    report = make_report(screenshot_path="missing/capture.png")

    saved_path = save_report(report, tmp_path)

    assert saved_path.is_file()
    payload = json.loads(saved_path.read_text(encoding="utf-8"))
    assert payload["screenshot_path"] == "missing/capture.png"
    assert not (tmp_path / payload["screenshot_path"]).exists()


def test_save_report_keeps_distinct_runs_within_the_same_second(tmp_path):
    first_report = make_report(
        run_id="run-first",
        started_at="2026-12-19T12:34:56.100000+00:00",
    )
    second_report = make_report(
        run_id="run-second",
        started_at="2026-12-19T12:34:56.900000+00:00",
    )

    first_path = save_report(first_report, tmp_path)
    second_path = save_report(second_report, tmp_path)

    assert first_path.name == "20261219T123456100000_seed_73.json"
    assert second_path.name == "20261219T123456900000_seed_73.json"
    assert first_path != second_path
    assert json.loads(first_path.read_text(encoding="utf-8"))["run_id"] == "run-first"
    assert json.loads(second_path.read_text(encoding="utf-8"))["run_id"] == "run-second"


def test_save_report_adds_run_id_when_exact_timestamp_and_seed_collide(tmp_path):
    started_at = "2026-12-19T12:34:56.123456+00:00"

    first_path = save_report(make_report(run_id="run-first", started_at=started_at), tmp_path)
    second_path = save_report(make_report(run_id="run-second", started_at=started_at), tmp_path)

    assert first_path != second_path
    assert json.loads(first_path.read_text(encoding="utf-8"))["run_id"] == "run-first"
    assert json.loads(second_path.read_text(encoding="utf-8"))["run_id"] == "run-second"


def test_concurrent_saves_for_same_run_keep_report_and_screenshot_consistent(
    tmp_path, monkeypatch
):
    report_dir = tmp_path / "reports"
    sources = {
        "first": tmp_path / "first.png",
        "second": tmp_path / "second.png",
    }
    sources["first"].write_bytes(b"first screenshot")
    sources["second"].write_bytes(b"second screenshot")
    reports = {
        name: make_report(
            run_id="same-run",
            started_at="2026-12-19T12:34:56.123456+00:00",
            metrics={"writer": name},
            screenshot_path=str(source),
        )
        for name, source in sources.items()
    }
    original_copy = storage.shutil.copy2
    first_copy_started = threading.Event()
    second_copy_started = threading.Event()
    release_first = threading.Event()

    def coordinated_copy(source, destination):
        original_copy(source, destination)
        if Path(source) == sources["first"]:
            first_copy_started.set()
            if not release_first.wait(timeout=5):
                raise AssertionError("timed out waiting to release first report save")
        elif Path(source) == sources["second"]:
            second_copy_started.set()
        return destination

    monkeypatch.setattr(storage.shutil, "copy2", coordinated_copy)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(save_report, reports["first"], report_dir)
        assert first_copy_started.wait(timeout=5), "first save did not reach screenshot copy"
        second = executor.submit(save_report, reports["second"], report_dir)
        try:
            assert not second_copy_started.wait(timeout=0.1), (
                "same-run save copied a screenshot before the active report save completed"
            )
        finally:
            release_first.set()
        paths = [first.result(timeout=5), second.result(timeout=5)]

    assert paths[0] == paths[1]
    assert paths[0].name == "20261219T123456123456_seed_73.json"
    payload = json.loads(paths[0].read_text(encoding="utf-8"))
    assert payload["run_id"] == "same-run"
    assert payload["metrics"]["writer"] == "second"
    assert (report_dir / payload["screenshot_path"]).read_bytes() == b"second screenshot"


def test_save_report_allocates_unique_paths_for_concurrent_identical_run_keys(
    tmp_path, monkeypatch
):
    started_at = "2026-12-19T12:34:56.123456+00:00"
    sources = {}
    reports = []
    run_screenshots = (
        ("run-first", b"first screenshot"),
        ("run-second", b"second screenshot"),
    )
    for run_id, screenshot_bytes in run_screenshots:
        source = tmp_path / f"{run_id}.png"
        source.write_bytes(screenshot_bytes)
        sources[run_id] = screenshot_bytes
        reports.append(
            make_report(
                run_id=run_id,
                started_at=started_at,
                screenshot_path=str(source),
            )
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        paths = list(executor.map(lambda report: save_report(report, tmp_path), reports))

    assert len(set(paths)) == 2
    assert all(path.name.startswith("20261219T123456123456_seed_73") for path in paths)
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        run_id = payload["run_id"]
        assert run_id in sources
        assert payload["screenshot_path"]
        assert (tmp_path / payload["screenshot_path"]).read_bytes() == sources[run_id]
