---
name: crashanvil
description: Run seeded browser stress tests with CrashAnvil and interpret their JSON reports without making assumptions about target-app behavior.
---

# CrashAnvil stress testing

Use CrashAnvil to exercise an authorized web or Electron target, then inspect its run report and relevant target context before proposing any diagnosis or change. CrashAnvil tests a target; it does not inspect or edit target project source code and never automatically fixes a target.

## Safe workflow

1. Confirm the target, test authorization, and acceptable load with the user or project instructions. Do not target systems without authorization.
2. Inspect relevant target context when available (for example, the local URL, user-provided reproduction notes, or known controls to exclude). Do not infer that a report alone fully explains the target's behavior.
3. For an Electron run, ask the user to start the application with a loopback-only CDP endpoint, and warn that CDP access grants substantial control. Do not expose or forward the CDP port.
4. Run the CLI with a chosen seed and conservative action count, delay, and weights. Exclude sensitive controls. Increase stress only when appropriate and authorized.
5. Read the complete JSON report, note its `config`, `seed`, `status`, `actions`, `errors`, and `metrics`, and inspect any screenshot. Consider whether errors are caused by the target, network, setup, or test interactions before drawing conclusions.
6. Present findings with supporting report details and target context. Suggest changes only after inspecting the target project and explaining the evidence; make no source changes unless separately requested and approved.

## CLI

From the CrashAnvil project directory:

```console
python crashanvil_cli.py --target http://localhost:5173 --actions 100 --delay-ms 20 --seed 73 --weights '{"click": 3, "keyboard": 1}' --exclude ".do-not-touch, [data-private]" --report-dir reports
```

CLI options are `--target URL`, `--mode {web,electron}`, `--actions N`, `--delay-ms N`, `--seed N`, `--weights JSON`, `--exclude CSS [CSS ...]`, `--continue-on-error`, `--report-dir DIR`, `--json-stdout`, and `--replay REPORT.json`. See `python crashanvil_cli.py --help` for current usage. Target configuration allows 50–5000 actions and 5–200 ms delay. Weights map action names (`click`, `double_click`, `drag`, `keyboard`, `form_input`, `resize`, `offline`) to non-negative integer weights; at least one must be positive. The CLI prints a JSON summary by default; `--json-stdout` prints the full report, with diagnostics on stderr. Exit codes: 0 `PASSED`, 1 `CRASHED`, 2 invalid configuration/setup or connection error, 130 interrupted.

For an Electron target, connect only to an already-running application with its loopback CDP endpoint enabled:

```console
python crashanvil_cli.py --mode electron --target http://localhost:9222 --actions 100 --seed 73 --report-dir reports
```

A saved report can be replayed without CLI config overrides:

```console
python crashanvil_cli.py --replay reports/20261219T123456_seed_73.json --report-dir reports
```

`--replay` loads the saved `config` including its seed, and rejects overrides such as `--target` or `--seed`. It repeats CrashAnvil's generated action sequence/configuration; target state, network, timers, scheduling, and other external conditions can vary, so the target's behavior or outcome is not guaranteed to be identical.

## Report schema

Reports are versioned JSON (`schema_version`). The top-level `RunReport` fields are:

- `schema_version`: report schema version.
- `run_id`: identifier for this run.
- `started_at`, `finished_at`: start and finish timestamps; `finished_at` may be null if not yet set.
- `config`: the recorded `RunConfig`.
- `status`: run result, commonly `PASSED`, `CRASHED`, or `STOPPED`.
- `reason`: summary of why the run stopped or failed, or null.
- `actions`: ordered `ActionRecord` entries, each with `index`, `kind`, `params`, `timestamp`, `result`, and `error`.
- `errors`: detected issue records. Their `type`, `message`, and `timestamp` identify the classification and context; additional details may be present.
- `metrics`: measurements including `evaluate_latency_ms`, `completed_actions`, and `duration_ms` when available.
- `screenshot_path`: relative screenshot path when captured, otherwise null.

The recorded `config` fields are `target_mode`, `target`, `action_count`, `delay_ms`, `seed`, `weights`, `exclude_selectors`, `continue_on_error`, and `viewport`. `RunConfig` defaults include web mode, `http://localhost:5173`, 50 actions, 20 ms delay, seed 0, and all supported action weights set to 1. The configured viewport is a width/height pair.

Example report shape:

```json
{
  "schema_version": 1,
  "run_id": "example-run-id",
  "started_at": "2026-12-19T12:34:56+00:00",
  "finished_at": "2026-12-19T12:35:01+00:00",
  "config": {
    "target_mode": "web",
    "target": "http://localhost:5173",
    "action_count": 50,
    "delay_ms": 20,
    "seed": 73,
    "weights": {"click": 1},
    "exclude_selectors": [],
    "continue_on_error": false,
    "viewport": [1280, 800]
  },
  "status": "PASSED",
  "reason": null,
  "actions": [],
  "errors": [],
  "metrics": {"completed_actions": 50, "duration_ms": 1200.0},
  "screenshot_path": null
}
```

Each action records `index`, `kind`, `params`, `timestamp`, `result`, and `error`. A result can indicate a performed, skipped, or failed action; a skipped action is not necessarily a target defect. Error objects commonly include `type`, `message`, and `timestamp`, with fields such as `action_index`, `action`, `selector`, `latency_ms`, or `url` where relevant. The report's `screenshot_path` is best-effort: a screenshot may be unavailable even when the JSON report was saved.

CLI reports and the SQLite history database (`crashanvil.sqlite3`) are stored under `reports/` by default, or under the `--report-dir` directory. The report JSON is authoritative; SQLite contains searchable history metadata and a report path.

## Interpreting error types

- `MainThreadFreeze`: the `page.evaluate("1")` latency exceeded the 2000 ms threshold, or its bounded probe timed out. This indicates a slow/unresponsive page probe, not by itself a diagnosis of its cause.
- `PageError`: an uncaught page exception was observed.
- `ConsoleError`: the browser emitted a console message at error level.
- `RequestFailed`: a browser request failed; inspect its details and target/network context before attributing it to target code.
- `PageCrash` or `PageClosed`: the page crashed or closed unexpectedly.
- `ActionError` or `EvaluateError`: a generated interaction or page-evaluation probe raised an error.
- `InvalidSelector`: an exclusion selector could not be parsed; validate it before interpreting hit-target coverage.
- `EngineError`: an error occurred while connecting to or running the browser engine.
- `ScreenshotError`, `CleanupError`, `OfflineRestoreError`, or `EventCallbackError`: artifact capture, cleanup, offline-state restoration, or event delivery encountered an error; inspect the accompanying message and report contents.

Error categories are signals for investigation, not proof of a root cause. Look at the exact message, preceding actions, target context, and whether errors continue with a narrower run. An `ActionRecord` with a skipped result may simply mean no actionable element was under generated coordinates or the hit target was excluded. `continue_on_error` controls continuing after some errors; it cannot make an unavailable browser/page usable.

## Safety reminders

- Run only on authorized targets and account for the effect of stress actions.
- Keep the UI service and Electron CDP endpoint on loopback; never expose CDP publicly.
- Treat reports as potentially sensitive because they may contain URLs, page messages, action parameters, and local artifact paths.
- A seed makes generated choices repeatable for the same configuration. It does not guarantee deterministic target-app outcomes.
- Inspect the report and target context before suggesting or making target-project changes. CrashAnvil itself does not auto-edit target projects.
