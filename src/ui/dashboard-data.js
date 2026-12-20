'use strict';

function deriveStability(runs) {
  const completed = runs.filter((run) => ['PASSED', 'CRASHED'].includes(String(run.status || '').toUpperCase()));
  const passed = completed.filter((run) => String(run.status).toUpperCase() === 'PASSED').length;
  const crashed = completed.length - passed;
  return { passed, crashed, total: completed.length, percentage: completed.length ? Math.round(passed / completed.length * 100) : null };
}

function historyChartData(runs) {
  return runs.slice(0, 20).slice().reverse().map((run, index) => {
    const progress = Number(run.progress ?? run.action_count ?? 0) || 0;
    const total = Number(run.action_count ?? run.config?.action_count ?? progress) || progress;
    const value = total ? Math.min(100, Math.max(0, progress / total * 100)) : 0;
    const status = String(run.status || 'UNKNOWN').toUpperCase();
    return { runId: String(run.run_id || `run-${index + 1}`), status, value, label: `${run.run_id || `Run ${index + 1}`} · ${status} · ${Math.round(value)}% actions` };
  });
}

function recentCrashRuns(runs) {
  return runs.filter((run) => String(run.status || '').toUpperCase() === 'CRASHED').slice(0, 5);
}

function crashActionEntries(report) {
  return Array.isArray(report.actions) ? report.actions.slice(-25) : [];
}

function screenshotAvailable(report) {
  return Boolean(report && (report.screenshot_path || report.screenshot));
}

function normalizeErrorMessage(message, target) {
  const text = String(message || 'Request failed');
  let address = 'configured target';
  try {
    const parsed = new URL(target);
    address = parsed.port ? `${parsed.hostname}:${parsed.port}` : parsed.hostname;
  } catch (_) {}
  if (/ERR_CONNECTION_REFUSED|ECONNREFUSED|failed to connect/i.test(text)) return `Target server ${address} is not running.`;
  if (/Timeout|timed out/i.test(text)) return `Target ${address} did not respond in time.`;
  if (/Traceback|File ".+", line \d+/i.test(text)) return `Could not complete request for ${address}.`;
  return text.length > 120 ? `${text.slice(0, 117)}…` : text;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { deriveStability, historyChartData, recentCrashRuns, crashActionEntries, screenshotAvailable, normalizeErrorMessage };
}
if (typeof window !== 'undefined') window.CrashAnvilDashboardData = {
  deriveStability, historyChartData, recentCrashRuns, crashActionEntries, screenshotAvailable, normalizeErrorMessage,
};
