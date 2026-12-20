from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import time

from src.core.models import RunReport


def _json_default(value: object) -> str:
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _timestamp_for_filename(timestamp: str) -> str:
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return re.sub(r"[^A-Za-z0-9._-]", "-", timestamp).strip(".-") or "unknown"
    return parsed.strftime("%Y%m%dT%H%M%S%f")


def _run_id_from_report(path: Path) -> str | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict) and isinstance(payload.get("run_id"), str):
        return payload["run_id"]
    return None


_report_lock_guard = threading.Lock()
_report_thread_locks: dict[str, threading.Lock] = {}


@contextmanager
def _report_directory_lock(report_dir: Path):
    lock_key = os.path.normcase(os.path.realpath(report_dir))
    with _report_lock_guard:
        thread_lock = _report_thread_locks.setdefault(lock_key, threading.Lock())

    with thread_lock:
        lock_name = hashlib.sha256(lock_key.encode("utf-8")).hexdigest()
        lock_path = Path(tempfile.gettempdir()) / f"crashanvil-report-{lock_name}.lock"
        with lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                while True:
                    lock_file.seek(0)
                    try:
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as error:
                        if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _reserve_report_stem(report: RunReport, report_dir: Path) -> str:
    base_stem = f"{_timestamp_for_filename(report.started_at)}_seed_{report.config.seed}"
    run_id_suffix = hashlib.sha256(report.run_id.encode("utf-8")).hexdigest()[:12]
    collision_stem = f"{base_stem}_run_{run_id_suffix}"
    stem = base_stem
    collision_index = 1

    while True:
        report_path = report_dir / f"{stem}.json"
        if not report_path.exists() or _run_id_from_report(report_path) == report.run_id:
            return stem
        if stem == base_stem:
            stem = collision_stem
        else:
            collision_index += 1
            stem = f"{collision_stem}_{collision_index}"


def _screenshot_path(report: RunReport, report_dir: Path, filename: str) -> str | None:
    if report.screenshot_path is None:
        return None

    original_path = str(report.screenshot_path)
    source = Path(original_path)
    if not source.is_absolute() and not source.is_file():
        source = report_dir / source

    if not source.is_file():
        return original_path if not Path(original_path).is_absolute() else filename

    destination = report_dir / filename
    try:
        if source.resolve() != destination.resolve():
            shutil.copy2(source, destination)
    except OSError:
        pass
    return filename


def save_report(report: RunReport, report_dir: Path) -> Path:
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)

    with _report_directory_lock(report_dir):
        stem = _reserve_report_stem(report, report_dir)
        payload = asdict(report)
        payload["screenshot_path"] = _screenshot_path(report, report_dir, f"{stem}.png")

        report_path = report_dir / f"{stem}.json"
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{stem}.",
                suffix=".tmp",
                dir=report_dir,
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(payload, temporary_file, default=_json_default, indent=2, ensure_ascii=False)
                temporary_file.write("\n")
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, report_path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
    return report_path


class RunStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    seed INTEGER NOT NULL,
                    target TEXT NOT NULL,
                    status TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    report_path TEXT NOT NULL,
                    error_count INTEGER NOT NULL,
                    progress INTEGER NOT NULL
                )
                """
            )
            connection.commit()

    def upsert_report(self, report: RunReport, report_path: Path) -> None:
        with closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO runs (
                    run_id, started_at, seed, target, status, config_json,
                    report_path, error_count, progress
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    started_at = excluded.started_at,
                    seed = excluded.seed,
                    target = excluded.target,
                    status = excluded.status,
                    config_json = excluded.config_json,
                    report_path = excluded.report_path,
                    error_count = excluded.error_count,
                    progress = excluded.progress
                """,
                (
                    report.run_id,
                    report.started_at,
                    report.config.seed,
                    report.config.target,
                    report.status,
                    json.dumps(asdict(report.config), default=_json_default, ensure_ascii=False),
                    str(report_path),
                    len(report.errors),
                    len(report.actions),
                ),
            )
            connection.commit()

    def list_runs(self, limit: int = 100) -> list[dict[str, object]]:
        if type(limit) is not int or limit < 0:
            raise ValueError("limit must be a non-negative integer")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM runs ORDER BY started_at DESC, run_id LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def stability_summary(self) -> dict[str, int]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT UPPER(status) AS status, COUNT(*) AS count FROM runs GROUP BY UPPER(status)"
            ).fetchall()
        counts = {row["status"]: row["count"] for row in rows}
        passed = counts.get("PASSED", 0)
        crashed = counts.get("CRASHED", 0)
        return {"passed": passed, "crashed": crashed, "total": passed + crashed}

    def get_run(self, run_id: str) -> dict[str, object] | None:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return None if row is None else self._row_to_dict(row)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, object]:
        run = dict(row)
        run["config"] = json.loads(run.pop("config_json"))
        return run
