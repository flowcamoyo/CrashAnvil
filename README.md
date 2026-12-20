# CrashAnvil

**Find browser failures before your users do.** CrashAnvil runs seeded stress sessions against web pages and Electron apps, records page and console errors, measures evaluation latency, and keeps searchable JSON reports and run history.

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)](#tests)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## What it does

- Exercises a web page with generated clicks, double-clicks, dragging, keyboard input, form entry, resizing, and offline transitions.
- Supports web pages and already-running Electron applications over a loopback Chrome DevTools Protocol (CDP) endpoint.
- Uses a seed to repeat CrashAnvil's generated action choices and supports replaying a saved report's configuration.
- Captures browser errors, failed requests, action history, latency metrics, and JSON reports; screenshots on failed runs are best-effort.
- Includes a local demo page with intentional faults so you can try a run safely.
- Provides both a desktop dashboard and a command-line interface.

> Only test targets you own or are explicitly authorized to assess. Stress actions can affect a target and its users. Keep Electron CDP on loopback; it grants substantial control of the application.

## Requirements

- Windows 10/11 for the native desktop window and packaged app.
- Python 3.11 or later.
- Playwright-managed Chromium, or an installed Chrome/Edge browser for UI tests.

## Install

From PowerShell in the project directory:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m playwright install chromium
```

## Launch the desktop dashboard

```powershell
.\start.bat
```

Or run it directly:

```console
python main.py
```

If you want to use the project virtual environment explicitly:

```powershell
.venv\Scripts\python.exe main.py
```

The launcher prefers `.venv` when available, otherwise it uses Python on `PATH`. CrashAnvil opens a native `pywebview` window and serves its authenticated UI on loopback only. The dashboard includes a live runner, crash reports, history, and the bundled demo target.

## Run from the command line

```powershell
.venv\Scripts\python.exe crashanvil_cli.py `
  --target http://localhost:5173 `
  --actions 100 `
  --delay-ms 20 `
  --seed 73 `
  --report-dir reports
```

Use `--help` for all options. The CLI supports:

| Option | Description |
| --- | --- |
| `--target URL` | Web URL or Electron CDP URL |
| `--mode {web,electron}` | Target type; defaults to `web` |
| `--actions N` | Number of generated actions |
| `--delay-ms N` | Delay between actions |
| `--seed N` | Seed for generated action choices |
| `--weights JSON` | Non-negative integer weights for action types; at least one must be positive |
| `--exclude CSS [CSS ...]` | Selectors for elements the runner should avoid |
| `--continue-on-error` | Continue running after an action error where possible |
| `--report-dir DIR` | Report and CLI history directory; defaults to `reports` |
| `--json-stdout` | Print the complete report JSON instead of a summary |
| `--replay REPORT.json` | Load run configuration from a saved report; cannot be combined with configuration overrides |

Example with custom action weights and excluded elements:

```powershell
.venv\Scripts\python.exe crashanvil_cli.py `
  --target http://localhost:5173 `
  --actions 100 `
  --seed 73 `
  --weights '{"click": 3, "keyboard": 1}' `
  --exclude ".do-not-touch, [data-private]" `
  --report-dir reports
```

Replay a saved run configuration:

```powershell
.venv\Scripts\python.exe crashanvil_cli.py --replay reports\run-report.json --report-dir reports
```

A seed repeats CrashAnvil's generated choices for the same configuration; target state, network, timers, and browser scheduling can vary, so target outcomes are not guaranteed to match.

### Electron targets

Start the Electron app yourself with remote debugging enabled, for example:

```powershell
& "C:\Path\To\YourApp.exe" --remote-debugging-port=9222
.venv\Scripts\python.exe crashanvil_cli.py --mode electron --target http://localhost:9222 --actions 100 --seed 73
```

CrashAnvil attaches to an already running Electron target and does not launch it. Do not expose its CDP endpoint beyond loopback.

## Reports and local data

JSON reports are written to `reports/` by default; set `--report-dir` to choose another directory. The CLI history database is `crashanvil.sqlite3` inside the report directory. In source mode, the desktop history database is `crashanvil.sqlite3` in the project directory. In the frozen Windows app, the database, reports, and WebView2 profile are stored under `%LOCALAPPDATA%\CrashAnvil`, outside the application bundle. If that location resolves inside the executable directory, CrashAnvil falls back to `%USERPROFILE%\AppData\Local\CrashAnvil`; if that fallback also points into the executable directory, it uses `%USERPROFILE%\AppData\Local\CrashAnvilData`.

Reports can contain target URLs, page messages, generated action parameters, screenshots, and local paths. Treat them as potentially sensitive and do not commit real reports or databases.

## Build the Windows onedir app

With dependencies installed, run:

```powershell
.\build_exe.bat
```

The script creates `CrashAnvil.exe` and its required `_internal/` directory in the project root. Keep them together when moving the app. When data must be migrated from an older beside-executable layout, existing database, reports, and WebView2 profile are copied to the data root without overwriting destination files; originals remain recoverable. The generated executable and runtime folder are intentionally ignored by Git; this repository publishes source code, not packaged binaries.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

The browser dashboard test uses Playwright's managed Chromium, or installed Chrome/Edge if the managed browser is unavailable.

## OpenCode skill

This repository includes an OpenCode skill in [`skill/crashanvil/SKILL.md`](skill/crashanvil/SKILL.md). Copy the `skill/crashanvil/` directory into your OpenCode skills folder to use it.

## License

CrashAnvil is licensed under the [MIT License](LICENSE).
