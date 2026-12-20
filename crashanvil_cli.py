from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import sys
from typing import Sequence

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from src.core.models import RunConfig, RunReport
from src.core.storage import RunStore, save_report


def _run_test(config: RunConfig, *, report_dir: Path):
    from src.core.engine import run_test

    return run_test(config, report_dir=report_dir)


run_test = _run_test


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a deterministic CrashAnvil stress test.", allow_abbrev=False)
    parser.add_argument("--target", default="http://localhost:5173", help="Web URL or Electron CDP URL")
    parser.add_argument("--mode", choices=("web", "electron"), default="web")
    parser.add_argument("--actions", type=int, default=50)
    parser.add_argument("--delay-ms", type=int, default=20)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--weights", help="Action weight mapping as a JSON object")
    parser.add_argument("--exclude", nargs="+", action="extend", default=[], metavar="CSS")
    parser.add_argument("--continue-on-error", action="store_true")
    parser.add_argument("--report-dir", type=Path, default=Path("reports"))
    parser.add_argument("--json-stdout", action="store_true", help="Write the full report JSON to stdout")
    parser.add_argument("--replay", type=Path, help="Replay configuration from a saved report JSON")
    return parser


def _provided_options(argv: Sequence[str]) -> set[str]:
    options: set[str] = set()
    for token in argv:
        if token.startswith("--"):
            options.add(token.split("=", 1)[0])
    return options


def _config_from_args(args: argparse.Namespace, options: set[str]) -> RunConfig:
    if args.replay is not None:
        config_overrides = {
            "--target",
            "--mode",
            "--actions",
            "--delay-ms",
            "--seed",
            "--weights",
            "--exclude",
            "--continue-on-error",
        }
        conflicts = sorted(options & config_overrides)
        if conflicts:
            raise ValueError("CLI config overrides are not allowed with --replay: " + ", ".join(conflicts))
        try:
            payload = json.loads(args.replay.read_text(encoding="utf-8"))
            raw_config = payload["config"]
            if not isinstance(raw_config, dict):
                raise ValueError("report config must be a JSON object")
            required_fields = {
                "target_mode",
                "target",
                "action_count",
                "delay_ms",
                "seed",
                "weights",
                "exclude_selectors",
                "continue_on_error",
                "viewport",
            }
            missing_fields = sorted(required_fields - raw_config.keys())
            if missing_fields:
                raise ValueError("report config is missing fields: " + ", ".join(missing_fields))
            raw_config = dict(raw_config)
            if isinstance(raw_config.get("viewport"), list):
                raw_config["viewport"] = tuple(raw_config["viewport"])
            config = RunConfig(**raw_config)
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ValueError(f"could not load replay config: {exc}") from exc
        config.validate()
        return config

    weights = RunConfig().weights
    if args.weights is not None:
        try:
            parsed_weights = json.loads(args.weights)
        except json.JSONDecodeError as exc:
            raise ValueError(f"weights must be valid JSON: {exc.msg}") from exc
        if not isinstance(parsed_weights, dict):
            raise ValueError("weights JSON must be an object")
        weights = parsed_weights

    exclude_selectors = list(args.exclude or [])
    target = args.target
    if args.mode == "electron" and "--target" not in options:
        target = "http://localhost:9222"
    config = RunConfig(
        target_mode=args.mode,
        target=target,
        action_count=args.actions,
        delay_ms=args.delay_ms,
        seed=args.seed,
        weights=weights,
        exclude_selectors=exclude_selectors,
        continue_on_error=args.continue_on_error,
    )
    config.validate()
    return config


def _emit_json(payload: object) -> None:
    print(json.dumps(payload, default=_json_default, ensure_ascii=False))


def _json_default(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _summary(report: RunReport, report_path: Path) -> dict[str, object]:
    return {
        "status": report.status,
        "run_id": report.run_id,
        "target": report.config.target,
        "seed": report.config.seed,
        "report_path": str(report_path),
        "error_count": len(report.errors),
    }


def _status_code(report: RunReport) -> int:
    if report.status == "PASSED":
        return 0
    if report.status == "CRASHED":
        if any(
            error.get("type", error.get("kind")) in {"EngineError", "SetupError", "ConnectionError"}
            for error in report.errors
        ):
            return 2
        return 1
    return 2


def _error(message: str, exit_code: int) -> int:
    print(message, file=sys.stderr)
    _emit_json({"status": "ERROR", "error": message})
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
        config = _config_from_args(args, _provided_options(raw_argv))
    except (SystemExit, ValueError) as exc:
        if isinstance(exc, SystemExit):
            if exc.code == 0:
                return 0
            return _error("invalid CLI arguments", 2)
        return _error(str(exc), 2)

    report_dir = args.report_dir
    try:
        report = asyncio.run(run_test(config, report_dir=report_dir))
        report_path = save_report(report, report_dir)
        store = RunStore(report_dir / "crashanvil.sqlite3")
        store.initialize()
        store.upsert_report(report, report_path)
    except KeyboardInterrupt:
        return _error("interrupted", 130)
    except Exception as exc:
        return _error(str(exc), 2)

    _emit_json(asdict(report) if args.json_stdout else _summary(report, report_path))
    return _status_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
