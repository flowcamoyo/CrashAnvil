import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
DATA_MODULE = ROOT / "src" / "ui" / "dashboard-data.js"


def run_node_assertions(source: str) -> None:
    node_source = f"const d = require({json.dumps(str(DATA_MODULE))});\n{source}"
    result = subprocess.run(
        ["node", "-e", node_source],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_stability_score_ignores_stopped_runs_and_handles_empty_history():
    run_node_assertions("""
const score = d.deriveStability([
  { status: 'PASSED' }, { status: 'CRASHED' }, { status: 'STOPPED' },
  { status: 'PASSED' }, { status: 'UNKNOWN' },
]);
if (score.percentage !== 67 || score.passed !== 2 || score.crashed !== 1 || score.total !== 3) {
  throw new Error(JSON.stringify(score));
}
const empty = d.deriveStability([]);
if (empty.percentage !== null || empty.total !== 0) throw new Error(JSON.stringify(empty));
const failed = d.deriveStability([{ status: 'CRASHED' }, { status: 'CRASHED' }]);
if (failed.percentage !== 0) throw new Error(JSON.stringify(failed));
""")


def test_history_chart_and_recent_crash_list_use_history_reports():
    run_node_assertions("""
const runs = [
  { run_id: 'old', status: 'CRASHED', progress: 20, action_count: 50 },
  { run_id: 'pass', status: 'PASSED', progress: 50, action_count: 50 },
  { run_id: 'stop', status: 'STOPPED', progress: 12, action_count: 50 },
];
const bars = d.historyChartData(runs);
if (bars.length !== 3 || bars[2].value !== 40 || !bars[2].label.includes('old')) {
  throw new Error(JSON.stringify(bars));
}
const crashes = d.recentCrashRuns(runs);
if (crashes.length !== 1 || crashes[0].run_id !== 'old') throw new Error(JSON.stringify(crashes));
""")
    app = (ROOT / "src" / "ui" / "app.js").read_text(encoding="utf-8")
    assert "request(`/api/history/${encodeURIComponent(run.run_id)}`)" in app
    assert "recentCrashRuns(runs).slice(0, 5)" in app
    assert "report.actions.slice(-25)" in app


def test_crash_inspector_keeps_steps_when_screenshot_is_missing():
    run_node_assertions("""
const actions = d.crashActionEntries({ actions: Array.from({ length: 31 }, (_, index) => ({ index })) });
if (actions.length !== 25 || actions[0].index !== 6 || actions[24].index !== 30) {
  throw new Error(JSON.stringify(actions));
}
if (d.screenshotAvailable({ screenshot_path: null })) throw new Error('unexpected screenshot');
""")
    html = (ROOT / "src" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'id="screenshot-placeholder"' in html
    assert "No screenshot available" in html
    assert 'id="crash-actions"' in html


def test_ui_error_messages_are_short_and_escape_target_content():
    run_node_assertions("""
const refused = d.normalizeErrorMessage('net::ERR_CONNECTION_REFUSED', 'http://localhost:5173');
if (refused !== 'Target server localhost:5173 is not running.') throw new Error(refused);
const generic = d.normalizeErrorMessage('Traceback (most recent call last):\\n  File \\\"engine.py\\\"', 'http://localhost:5173');
if (generic.includes('Traceback') || generic.length > 120) throw new Error(generic);
""")
    app = (ROOT / "src" / "ui" / "app.js").read_text(encoding="utf-8")
    assert "message.textContent = isError ? normalizeErrorMessage(rawMessage, elements.target.value) : rawMessage" in app
    assert "item.textContent =" in app
    assert "innerHTML = `${escapeHtml(latency)}" in app
