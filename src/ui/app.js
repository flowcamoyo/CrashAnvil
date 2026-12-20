(() => {
  'use strict';

  const tokenParams = new URLSearchParams(window.location.hash.slice(1));
  const controlToken = tokenParams.get('token') || '';
  if (window.location.hash) {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
  }

  document.addEventListener('contextmenu', (event) => event.preventDefault());
  document.addEventListener('keydown', (event) => {
    const key = event.key.toLowerCase();
    const reload = event.key === 'F5' || event.ctrlKey && key === 'r';
    const devtools = event.key === 'F12' || event.ctrlKey && event.shiftKey && key === 'i';
    const browserCommand = event.ctrlKey && ['u', 'p', 's'].includes(key);
    if (reload || devtools || browserCommand) event.preventDefault();
  });

  const $ = (id) => document.getElementById(id);
  const dashboardData = window.CrashAnvilDashboardData;
  const elements = {
    pageTitle: $('page-title'),
    sidebarNav: $('sidebar-nav'),
    engineState: $('engine-state'),
    consoleErrors: $('console-errors-value'),
    crashes: $('crashes-value'),
    targetInfoAddress: $('target-info-address'),
    targetInfoBrowser: $('target-info-browser'),
    targetInfoSeed: $('target-info-seed'),
    targetInfoResolution: $('target-info-resolution'),
    quickPreset: $('quick-preset'),
    quickActionCount: $('quick-action-count'),
    quickProgress: $('quick-progress'),
    quickProgressLabel: $('quick-progress-label'),
    stability: $('stability-value'),
    stabilityProgress: $('stability-progress'),
    stabilityDetail: $('stability-detail'),
    historyChart: $('history-chart'),
    recentCrashes: $('recent-crashes'),
    recentCrashCount: $('recent-crash-count'),
    crashReportList: $('crash-report-list'),
    overview: $('overview-view'),
    liveRunner: $('live-runner-view'),
    crashReports: $('crash-reports-view'),
    agentSkill: $('agent-skill-view'),
    settings: $('settings-view'),
    workspace: document.querySelector('.workspace'),
    config: $('run-config'),
    mode: $('target-mode'),
    target: $('target-url'),
    targetHint: $('target-hint'),
    actionCount: $('action-count'),
    delay: $('delay-ms'),
    seed: $('seed'),
    continueOnError: $('continue-on-error'),
    excludes: $('exclude-selectors'),
    start: $('start-run'),
    stop: $('stop-run'),
    status: $('run-status'),
    statusDetail: $('status-detail'),
    runId: $('run-id-label'),
    progress: $('progress-value'),
    latency: $('latency-value'),
    latencyDetail: $('latency-detail'),
    errors: $('errors-value'),
    feed: $('activity-feed'),
    feedEmpty: $('activity-empty'),
    feedCount: $('feed-count'),
    errorOnly: $('error-only'),
    screenshot: $('inspector-screenshot'),
    screenshotPlaceholder: $('screenshot-placeholder'),
    inspectorState: $('inspector-state'),
    crashActions: $('crash-actions'),
    reportDownload: $('report-download'),
    rerunSeed: $('rerun-seed'),
    history: $('history-body'),
    connection: $('connection-state'),
    engineReady: document.querySelector('.engine-ready'),
    demoTarget: $('launch-demo-target'),
    toast: $('toast-region'),
  };

  const disabledBeforeRun = new WeakMap();
  const state = {
    running: false,
    connected: false,
    historyRuns: [],
    consoleErrors: 0,
    reconnectTimer: null,
    socket: null,
    runId: null,
    reportPath: null,
    latestActions: [],
    errors: 0,
    eventCount: 0,
    lastConfig: null,
    lastBrowser: null,
    reconnectAttempt: 0,
  };

  const authHeaders = (extra = {}) => ({
    'X-Control-Token': controlToken,
    ...extra,
  });

  async function request(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: authHeaders(options.headers || {}),
    });
    if (!response.ok) {
      let detail = `${response.status} ${response.statusText}`;
      try {
        const body = await response.json();
        detail = body.detail || body.message || detail;
      } catch (_) {
        // Keep the HTTP status when the server does not return JSON.
      }
      throw new Error(detail);
    }
    if (response.status === 204) return null;
    return response.json();
  }

  function showToast(message, isError = false) {
    const toast = document.createElement('div');
    toast.className = `toast${isError ? ' error' : ''}`;
    toast.textContent = isError ? normalizeErrorMessage(message, elements.target.value) : message;
    elements.toast.append(toast);
    window.setTimeout(() => toast.remove(), 5000);
  }

  function setConnected(connected, message) {
    state.connected = connected;
    elements.connection.classList.toggle('connected', connected);
    elements.connection.classList.toggle('disconnected', !connected);
    elements.connection.lastElementChild.textContent = message;
    elements.engineReady.classList.toggle('connected', connected);
    elements.engineState.textContent = connected ? 'Engine Ready' : 'Engine Offline';
    setControlDisabled(elements.start, !connected);
  }

  function setControlDisabled(element, disabled) {
    if (element === elements.stop) {
      element.disabled = disabled;
      return;
    }
    if (state.running) {
      const runState = disabledBeforeRun.get(element);
      if (runState) {
        runState.afterRun = disabled;
      } else {
        disabledBeforeRun.set(element, { previous: element.disabled, afterRun: disabled });
      }
      element.disabled = true;
      return;
    }
    element.disabled = disabled;
  }

  function setControlLocked(element, locked) {
    if (element === elements.stop || element.matches('.nav-item')) return;
    if (locked) {
      if (!disabledBeforeRun.has(element)) {
        disabledBeforeRun.set(element, { previous: element.disabled, afterRun: null });
      }
      element.disabled = true;
      return;
    }
    const runState = disabledBeforeRun.get(element);
    if (runState) {
      const { previous: previousDisabled, afterRun: afterRunDisabled } = runState;
      element.disabled = afterRunDisabled ?? previousDisabled;
      disabledBeforeRun.delete(element);
    }
  }

  function setRunning(running) {
    state.running = running;
    document.querySelectorAll('button, input, select, textarea').forEach((element) => {
      setControlLocked(element, running);
    });
    elements.stop.disabled = !running;
    if (!running) setControlDisabled(elements.start, !state.connected);
    if (!running && elements.start.textContent.includes('Starting')) {
      elements.start.innerHTML = '<span class="button-icon" aria-hidden="true">▶</span> Start run';
    }
  }

  function setStatus(status, detail = '') {
    const normalized = String(status || 'IDLE').toUpperCase();
    elements.status.textContent = normalized;
    elements.status.className = `metric-status status-${normalized.toLowerCase()}`;
    elements.statusDetail.textContent = detail || (normalized === 'RUNNING' ? 'Actions in progress' : 'Ready to test');
  }

  function updateTargetHint() {
    const electron = elements.mode.value === 'electron';
    elements.targetHint.textContent = electron ? 'Electron CDP · localhost:9222' : 'Web target · localhost:5173';
    renderTargetInfo();
  }

  function selectView(viewName) {
    const views = {
      overview: elements.overview,
      'live-runner': elements.liveRunner,
      'crash-reports': elements.crashReports,
      'agent-skill': elements.agentSkill,
      settings: elements.settings,
    };
    if (!views[viewName]) return;
    Object.entries(views).forEach(([name, section]) => {
      const active = name === viewName;
      section.hidden = !active;
      section.classList.toggle('active-view', active);
    });
    elements.sidebarNav.querySelectorAll('[data-view]').forEach((button) => {
      const selected = button.dataset.view === viewName;
      button.classList.toggle('active', selected);
      if (selected) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
    elements.pageTitle.textContent = {
      overview: 'Overview',
      'live-runner': 'Live Runner',
      'crash-reports': 'Crash Reports',
      'agent-skill': 'Agent Skill',
      settings: 'Settings',
    }[viewName];
    elements.workspace.scrollTop = 0;
  }

  function renderTargetInfo(config = null) {
    config = config || currentConfig();
    const mode = config.target_mode || elements.mode.value;
    const target = config.target || elements.target.value;
    const viewport = config.viewport || [1280, 800];
    elements.targetInfoAddress.textContent = target || 'Not configured';
    elements.targetInfoAddress.title = target || 'Not configured';
    elements.targetInfoBrowser.textContent = mode === 'electron' ? 'CDP target (browser unknown)' : (state.lastBrowser || 'Browser selected at run start');
    elements.targetInfoSeed.textContent = String(config.seed ?? elements.seed.value ?? '0');
    elements.targetInfoResolution.textContent = `${viewport[0]} × ${viewport[1]}`;
    elements.quickActionCount.textContent = String(config.action_count ?? elements.actionCount.value ?? 50);
  }

  function currentConfig() {
    const weights = {};
    document.querySelectorAll('[data-weight]').forEach((input) => {
      weights[input.dataset.weight] = Number(input.value);
    });
    return {
      target_mode: elements.mode.value,
      target: elements.target.value.trim(),
      action_count: Number(elements.actionCount.value),
      delay_ms: Number(elements.delay.value),
      seed: Number(elements.seed.value),
      weights: weights,
      exclude_selectors: elements.excludes.value.split(/\r?\n/).map((selector) => selector.trim()).filter(Boolean),
      continue_on_error: elements.continueOnError.checked,
    };
  }

  function applyConfig(config) {
    if (!config) return;
    if (config.target_mode) elements.mode.value = config.target_mode;
    if (config.target) elements.target.value = config.target;
    if (config.action_count != null) elements.actionCount.value = config.action_count;
    if (config.delay_ms != null) elements.delay.value = config.delay_ms;
    if (config.seed != null) elements.seed.value = config.seed;
    if (config.continue_on_error != null) elements.continueOnError.checked = Boolean(config.continue_on_error);
    if (Array.isArray(config.exclude_selectors)) elements.excludes.value = config.exclude_selectors.join('\n');
    if (config.weights) {
      document.querySelectorAll('[data-weight]').forEach((input) => {
        const kind = input.dataset.weight;
        if (config.weights[kind] != null) input.value = config.weights[kind];
      });
    }
    elements.targetHint.textContent = config.target_mode === 'electron' ? 'Electron CDP · localhost:9222' : 'Web target · localhost:5173';
    renderTargetInfo();
  }

  function resetRunView() {
    state.latestActions = [];
    state.errors = 0;
    state.eventCount = 0;
    state.reportPath = null;
    elements.runId.textContent = 'NO ACTIVE RUN';
    elements.progress.innerHTML = '0 <small>/ 0</small>';
    elements.latency.innerHTML = '— <small>ms</small>';
    elements.latencyDetail.textContent = 'Evaluate latency';
    elements.errors.textContent = '0';
    state.consoleErrors = 0;
    elements.consoleErrors.textContent = '0';
    elements.quickProgress.style.width = '0%';
    elements.quickProgressLabel.textContent = 'Ready';
    elements.feedCount.textContent = '0 EVENTS';
    elements.feed.replaceChildren();
    elements.feed.append(elements.feedEmpty);
    elements.feedEmpty.hidden = false;
    elements.crashActions.replaceChildren();
    const emptyAction = document.createElement('li');
    emptyAction.className = 'empty-row';
    emptyAction.textContent = 'No action history yet.';
    elements.crashActions.append(emptyAction);
    elements.screenshot.removeAttribute('src');
    elements.screenshot.hidden = true;
    elements.screenshotPlaceholder.hidden = false;
    elements.inspectorState.textContent = 'NO FAILURE';
    elements.reportDownload.disabled = true;
    elements.rerunSeed.disabled = true;
    setStatus('IDLE');
  }

  function formatTime(timestamp) {
    if (!timestamp) return new Date().toLocaleTimeString();
    const date = new Date(timestamp);
    return Number.isNaN(date.getTime()) ? String(timestamp).slice(-12) : date.toLocaleTimeString();
  }

  function eventMessage(event) {
    const payload = event.payload || event;
    return payload.message || payload.reason || payload.error || payload.kind || payload.event || event.event_type || 'Run update';
  }

  function normalizeErrorMessage(message, target) {
    return dashboardData.normalizeErrorMessage(message, target);
  }

  function isErrorEvent(event) {
    const type = String(event.event_type || event.type || '').toLowerCase();
    const payload = event.payload || event;
    return type === 'error' || type.includes('crash') || payload.level === 'error' || payload.severity === 'error' || Boolean(payload.error);
  }

  function appendActivity(event) {
    if (elements.feedEmpty.isConnected) elements.feedEmpty.remove();
    const isError = isErrorEvent(event);
    const eventType = String(event.event_type || event.type || 'event');
    const payload = event.payload || event;
    const row = document.createElement('div');
    row.className = `activity-entry${isError ? ' error' : (eventType === 'warning' ? ' warning' : '')}`;
    row.dataset.error = String(isError);

    const time = document.createElement('span');
    time.className = 'event-time';
    time.textContent = formatTime(event.timestamp);
    const kind = document.createElement('span');
    kind.className = 'event-kind';
    kind.textContent = eventType.replaceAll('_', ' ');
    const message = document.createElement('span');
    message.className = 'event-message';
    const rawMessage = String(eventMessage(event));
    message.textContent = isError ? normalizeErrorMessage(rawMessage, elements.target.value) : rawMessage;
    row.append(time, kind, message);

    const details = { ...payload };
    delete details.message;
    if (Object.keys(details).length) {
      const data = document.createElement('code');
      data.className = 'event-data';
      data.textContent = JSON.stringify(details);
      message.append(data);
    }
    elements.feed.append(row);
    state.eventCount += 1;
    if (isError) {
      state.errors += 1;
      elements.errors.textContent = String(state.errors);
      const errorType = String(payload.type || payload.error_type || '');
      if (errorType === 'ConsoleError') {
        state.consoleErrors += 1;
        elements.consoleErrors.textContent = String(state.consoleErrors);
      }
      const failureRunId = event.payload && (event.payload.run_id || event.payload.id);
      if (failureRunId) {
        state.runId = failureRunId;
        elements.runId.textContent = `RUN ${failureRunId}`;
      }
    }
    elements.feedCount.textContent = `${state.eventCount} EVENTS`;
    row.hidden = elements.errorOnly.checked && !isError;
    elements.feed.scrollTop = elements.feed.scrollHeight;

    if (eventType === 'action' || payload.action || payload.index != null && payload.kind) {
      const action = payload.action && typeof payload.action === 'object' ? payload.action : payload;
      state.latestActions.push(action);
      state.latestActions = state.latestActions.slice(-25);
      renderCrashActions();
    }
    if (eventType === 'metric' && payload.name === 'browser' && payload.value) {
      state.lastBrowser = String(payload.value);
      elements.targetInfoBrowser.textContent = state.lastBrowser;
    }
    if (eventType === 'metric' || payload.latency_ms != null || payload.evaluate_latency_ms != null) {
      const latency = payload.latency_ms ?? payload.evaluate_latency_ms ?? payload.main_thread_ms ?? (payload.name === 'evaluate_latency_ms' ? payload.value : null);
      if (latency != null) {
        elements.latency.innerHTML = `${escapeHtml(latency)} <small>ms</small>`;
        elements.latencyDetail.textContent = payload.name || 'Evaluate latency';
      }
    }
    if (payload.completed != null || payload.progress != null) {
      updateProgress(payload.completed ?? payload.progress, payload.total ?? payload.action_count);
    }
    if (isError) showFinding(event);
    const type = eventType.toLowerCase();
    if (['finished', 'complete', 'completed', 'run_finished'].includes(type)) finishRun(payload);
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[character]);
  }

  function updateProgress(completed, total) {
    const done = Number(completed) || 0;
    const count = Number(total) || Number(elements.actionCount.value) || 0;
    elements.progress.innerHTML = `${done} <small>/ ${count}</small>`;
    const percentage = count ? Math.min(100, Math.max(0, done / count * 100)) : 0;
    elements.quickProgress.style.width = `${percentage}%`;
    elements.quickProgressLabel.textContent = state.running ? `${done} / ${count}` : 'Ready';
  }

  function renderCrashActions() {
    elements.crashActions.replaceChildren();
    if (!state.latestActions.length) {
      const empty = document.createElement('li');
      empty.className = 'empty-row';
      empty.textContent = 'No action history yet.';
      elements.crashActions.append(empty);
      return;
    }
    state.latestActions.slice(-25).forEach((action) => {
      const item = document.createElement('li');
      if (action.error || action.result === 'error' || action.status === 'error') item.className = 'failed-action';
      const kind = action.kind || action.action_type || 'action';
      const params = action.params || action;
      item.textContent = `${kind} · ${JSON.stringify(params)}`;
      elements.crashActions.append(item);
    });
    elements.inspectorState.textContent = 'RUN CAPTURE';
  }

  function showFinding(event) {
    elements.inspectorState.textContent = 'FAILURE DETECTED';
    elements.inspectorState.style.color = 'var(--color-danger)';
    selectView('crash-reports');
    const payload = event.payload || event;
    const screenshotPath = payload.screenshot_path || payload.screenshot;
    const screenshotName = screenshotPath ? screenshotPath.split(/[\\/]/).pop() : '';
    if (screenshotName) {
      fetch(`/api/reports/${encodeURIComponent(screenshotName)}`, { headers: authHeaders() })
        .then((response) => {
          if (!response.ok) throw new Error('Screenshot unavailable');
          return response.blob();
        })
        .then((blob) => {
          if (elements.screenshot.dataset.objectUrl) URL.revokeObjectURL(elements.screenshot.dataset.objectUrl);
          const objectUrl = URL.createObjectURL(blob);
          elements.screenshot.dataset.objectUrl = objectUrl;
          elements.screenshot.src = objectUrl;
          elements.screenshot.hidden = false;
          elements.screenshotPlaceholder.hidden = true;
        })
        .catch(() => {
          elements.screenshot.hidden = true;
          elements.screenshotPlaceholder.hidden = false;
        });
    }
    setControlDisabled(elements.rerunSeed, !elements.seed.value);
    setControlDisabled(elements.reportDownload, !state.runId);
  }

  function connectWebSocket() {
    if (!controlToken) {
      setConnected(false, 'Missing local control token');
      showToast('No local control token was provided. Restart CrashAnvil to create a secure session.', true);
      return;
    }
    const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const socketUrl = `${scheme}//${window.location.host}/ws?token=${encodeURIComponent(controlToken)}`;
    const socket = new WebSocket(socketUrl);
    state.socket = socket;
    socket.addEventListener('open', () => {
      state.reconnectAttempt = 0;
      setConnected(true, 'Connected to local engine');
      setControlDisabled(elements.start, false);
      loadHistory();
      loadConfig();
    });
    socket.addEventListener('message', (message) => {
      try {
        appendActivity(JSON.parse(message.data));
      } catch (error) {
        appendActivity({ event_type: 'client_warning', payload: { message: `Invalid event received: ${error.message}` } });
      }
    });
    socket.addEventListener('error', () => setConnected(false, 'Local engine connection error'));
    socket.addEventListener('close', () => {
      if (state.socket !== socket) return;
      setConnected(false, 'Reconnecting to local engine…');
      elements.start.disabled = true;
      if (state.reconnectTimer) window.clearTimeout(state.reconnectTimer);
      const delay = Math.min(10000, 500 * (2 ** state.reconnectAttempt));
      state.reconnectAttempt += 1;
      state.reconnectTimer = window.setTimeout(connectWebSocket, delay);
    });
  }

  async function loadConfig() {
    try {
      const config = await request('/api/config');
      applyConfig(config.config || config);
    } catch (error) {
      showToast(`Could not load configuration: ${error.message}`, true);
    }
  }

  function reportEntries(data) {
    if (Array.isArray(data)) return data;
    if (Array.isArray(data.runs)) return data.runs;
    if (Array.isArray(data.history)) return data.history;
    return [];
  }

  async function loadHistory() {
    try {
      const [history, summary] = await Promise.all([
        request('/api/history'),
        request('/api/history/summary'),
      ]);
      const runs = reportEntries(history);
      renderHistory(runs, summary);
      if (!state.running && runs[0]?.run_id) {
        try {
          const latestReport = await request(`/api/history/${encodeURIComponent(runs[0].run_id)}`);
          state.lastBrowser = latestReport.metrics?.browser || null;
          renderTargetInfo();
        } catch (_) {
          state.lastBrowser = null;
          renderTargetInfo();
        }
      }
    } catch (error) {
      showToast(`Could not load run history: ${error.message}`, true);
    }
  }

  function renderHistoryChart(runs) {
    const bars = dashboardData.historyChartData(runs);
    elements.historyChart.replaceChildren();
    if (!bars.length) {
      const empty = document.createElement('p');
      empty.className = 'empty-copy';
      empty.textContent = 'No runs recorded yet.';
      elements.historyChart.append(empty);
      return;
    }
    bars.forEach((bar) => {
      const wrapper = document.createElement('div');
      wrapper.className = 'chart-bar-wrap';
      wrapper.setAttribute('aria-label', bar.label);
      wrapper.title = bar.label;
      const column = document.createElement('div');
      column.className = `chart-bar ${bar.status.toLowerCase()}`;
      column.style.height = `${bar.value}%`;
      column.setAttribute('aria-hidden', 'true');
      const label = document.createElement('span');
      label.textContent = bar.runId.slice(0, 7);
      wrapper.append(column, label);
      elements.historyChart.append(wrapper);
    });
  }

  function renderRecentCrashes(runs) {
    const crashes = dashboardData.recentCrashRuns(runs).slice(0, 5);
    elements.recentCrashes.replaceChildren();
    elements.crashReportList.replaceChildren();
    elements.recentCrashCount.textContent = String(crashes.length);
    if (!crashes.length) {
      const recentEmpty = document.createElement('p');
      recentEmpty.className = 'empty-copy';
      recentEmpty.textContent = 'No CRASHED runs recorded.';
      const listEmpty = recentEmpty.cloneNode(true);
      elements.recentCrashes.append(recentEmpty);
      elements.crashReportList.append(listEmpty);
      return;
    }
    crashes.forEach((run) => {
      const summary = document.createElement('button');
      summary.type = 'button';
      summary.className = 'crash-summary';
      setControlLocked(summary, state.running);
      const id = document.createElement('strong');
      id.textContent = run.run_id || 'Unknown run';
      const progress = document.createElement('span');
      progress.className = 'crash-progress';
      progress.textContent = `${run.progress ?? 0} actions`;
      const target = document.createElement('span');
      target.textContent = run.target || run.config?.target || '';
      target.title = target.textContent;
      summary.append(id, progress, target);
      summary.addEventListener('click', () => openCrashReport(run));
      elements.recentCrashes.append(summary);
      elements.crashReportList.append(summary.cloneNode(true));
      elements.crashReportList.lastElementChild.addEventListener('click', () => openCrashReport(run));
    });
  }

  async function openCrashReport(run) {
    selectView('crash-reports');
    elements.inspectorState.textContent = 'LOADING REPORT';
    elements.inspectorState.style.color = '';
    elements.screenshot.hidden = true;
    elements.screenshot.removeAttribute('src');
    elements.screenshotPlaceholder.hidden = false;
    elements.screenshotPlaceholder.querySelector('p').textContent = 'No screenshot available';
    elements.crashActions.replaceChildren();
    try {
      const report = await request(`/api/history/${encodeURIComponent(run.run_id)}`);
      const actions = dashboardData.crashActionEntries(report);
      renderReportActions(actions);
      const shotPath = dashboardData.screenshotAvailable(report) && (report.screenshot_path || report.screenshot);
      if (shotPath) {
        const name = String(shotPath).split(/[\\/]/).pop();
        try {
          const response = await fetch(`/api/reports/${encodeURIComponent(name)}`, { headers: authHeaders() });
          if (!response.ok) throw new Error('Screenshot unavailable');
          const objectUrl = URL.createObjectURL(await response.blob());
          if (elements.screenshot.dataset.objectUrl) URL.revokeObjectURL(elements.screenshot.dataset.objectUrl);
          elements.screenshot.dataset.objectUrl = objectUrl;
          elements.screenshot.src = objectUrl;
          elements.screenshot.hidden = false;
          elements.screenshotPlaceholder.hidden = true;
        } catch (_) {
          elements.screenshotPlaceholder.querySelector('p').textContent = 'Screenshot unavailable';
        }
      } else {
        elements.screenshotPlaceholder.querySelector('p').textContent = 'Screenshot unavailable';
      }
      state.runId = run.run_id;
      state.reportPath = report.report_path || null;
      state.lastConfig = report.config || run.config || null;
      elements.runId.textContent = `RUN ${run.run_id}`;
      elements.seed.value = String((report.config || run.config || {}).seed ?? run.seed ?? 0);
      elements.inspectorState.textContent = 'CRASHED RUN';
      elements.inspectorState.style.color = 'var(--color-danger)';
      setControlDisabled(elements.reportDownload, !state.runId);
      setControlDisabled(elements.rerunSeed, !state.lastConfig);
    } catch (_) {
      const unavailable = document.createElement('li');
      unavailable.className = 'empty-row';
      unavailable.textContent = 'Report unavailable.';
      elements.crashActions.replaceChildren(unavailable);
      elements.inspectorState.textContent = 'REPORT UNAVAILABLE';
    }
  }

  function renderReportActions(actions) {
    elements.crashActions.replaceChildren();
    if (!actions.length) {
      const empty = document.createElement('li');
      empty.className = 'empty-row';
      empty.textContent = 'No action history available.';
      elements.crashActions.append(empty);
      return;
    }
    actions.forEach((action) => {
      const item = document.createElement('li');
      if (action.error || action.result === 'error' || action.status === 'error') item.className = 'failed-action';
      item.textContent = `${action.kind || action.action_type || 'action'} · ${JSON.stringify(action.params || action)}`;
      elements.crashActions.append(item);
    });
  }

  function renderDashboardHistory(runs, summary = dashboardData.deriveStability(runs)) {
    const percentage = summary.total ? Math.round(summary.passed / summary.total * 100) : null;
    elements.stability.textContent = percentage == null ? '—' : `${percentage}%`;
    elements.stabilityProgress.style.width = `${percentage ?? 0}%`;
    elements.stabilityDetail.textContent = summary.total
      ? `${summary.passed} passed · ${summary.crashed} CRASHED runs · latest ${runs.length} shown`
      : 'No completed runs in history.';
    elements.crashes.textContent = String(summary.crashed);
    renderHistoryChart(runs);
    renderRecentCrashes(runs);
  }

  function renderHistory(runs, summary) {
    state.historyRuns = runs;
    elements.history.replaceChildren();
    renderDashboardHistory(runs, summary);
    renderTargetInfo();
    if (!runs.length) {
      const row = document.createElement('tr');
      row.className = 'empty-row';
      const cell = document.createElement('td');
      cell.colSpan = 6;
      cell.textContent = 'No runs recorded yet.';
      row.append(cell);
      elements.history.append(row);
      return;
    }
    runs.forEach((run) => {
      const config = run.config || {};
      const row = document.createElement('tr');
      const targetCell = document.createElement('td');
      const runName = document.createElement('span');
      runName.textContent = run.run_id || 'Unknown run';
      const target = document.createElement('span');
      target.className = 'history-target';
      target.textContent = run.target || config.target || '';
      targetCell.append(runName, target);
      const seed = document.createElement('td');
      seed.className = 'mono';
      seed.textContent = String(run.seed ?? config.seed ?? '—');
      const statusCell = document.createElement('td');
      const badge = document.createElement('span');
      const status = String(run.status || 'UNKNOWN').toLowerCase();
      badge.className = `status-pill ${status}`;
      badge.textContent = status.toUpperCase();
      statusCell.append(badge);
      const progress = document.createElement('td');
      progress.className = 'mono';
      progress.textContent = String(run.progress ?? run.action_count ?? '—');
      const errors = document.createElement('td');
      errors.className = 'mono';
      errors.textContent = String(run.error_count ?? 0);
      const report = document.createElement('td');
      const open = document.createElement('button');
      open.className = 'history-link';
      open.type = 'button';
      open.textContent = 'Open JSON';
      setControlLocked(open, state.running);
      open.addEventListener('click', () => downloadReport(run.run_id, run.report_path));
      const rerun = document.createElement('button');
      rerun.className = 'history-link';
      rerun.type = 'button';
      rerun.textContent = 'Replay';
      setControlLocked(rerun, state.running);
      rerun.addEventListener('click', () => replayRun(run));
      report.append(open, document.createTextNode(' · '), rerun);
      row.append(targetCell, seed, statusCell, progress, errors, report);
      elements.history.append(row);
    });
  }

  async function startRun(config = currentConfig()) {
    if (!state.connected) {
      showToast('The local engine is not connected yet.', true);
      return;
    }
    state.lastConfig = config;
    state.lastBrowser = null;
    renderTargetInfo(config);
    resetRunView();
    setRunning(true);
    setStatus('RUNNING');
    elements.start.innerHTML = '<span class="button-icon" aria-hidden="true">…</span> Starting';
    try {
      const result = await request('/api/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(config),
      });
      const runId = result.run_id || result.id;
      if (runId) {
        state.runId = runId;
        elements.runId.textContent = `RUN ${state.runId}`;
      } else if (!state.runId) {
        elements.runId.textContent = 'RUN IN PROGRESS';
      }
      const total = config.action_count;
      updateProgress(result.completed || 0, total);
      if (state.running) setStatus(result.status || 'RUNNING');
      showToast('Run started. Live events are streaming.');
    } catch (error) {
      setRunning(false);
      setStatus('ERROR', error.message);
      showToast(`Could not start run: ${error.message}`, true);
    }
  }

  async function finishRun(payload = {}) {
    const status = payload.status || (payload.report && payload.report.status) || 'PASSED';
    setRunning(false);
    setStatus(status, payload.reason || (status === 'PASSED' ? 'Run completed without critical errors' : status));
    if (payload.run_id || payload.id) state.runId = payload.run_id || payload.id;
    if (state.runId) elements.runId.textContent = `RUN ${state.runId}`;
    let report = payload.report || payload;
    if (state.runId) {
      try {
        report = await request(`/api/history/${encodeURIComponent(state.runId)}`);
      } catch (_) {
        // Live event data remains useful if the report endpoint is not ready yet.
      }
    }
    state.reportPath = report.report_path || report.path || null;
    if (Array.isArray(report.actions) && report.actions.length) {
      state.latestActions = report.actions.slice(-25);
      renderCrashActions();
    }
    if (report.screenshot_path) showFinding({ event_type: status === 'CRASHED' ? 'error' : 'complete', payload: report });
    if (status === 'CRASHED') showFinding({ event_type: 'error', payload: report });
    setControlDisabled(elements.reportDownload, !state.runId && !state.reportPath);
    setControlDisabled(elements.rerunSeed, !state.lastConfig);
    await loadHistory();
  }

  async function stopRun() {
    if (!state.running) return;
    elements.stop.disabled = true;
    try {
      await request('/api/runs/stop', { method: 'POST' });
      setStatus('STOPPING', 'Waiting for the active action to stop');
    } catch (error) {
      elements.stop.disabled = false;
      showToast(`Could not stop run: ${error.message}`, true);
    }
  }

  async function downloadReport(runId = state.runId, reportPath = state.reportPath) {
    if (!runId) {
      if (reportPath) {
        window.open(`/reports/${encodeURIComponent(reportPath)}`, '_blank', 'noopener');
        return;
      }
      showToast('No report is available for this run.', true);
      return;
    }
    try {
      const report = await request(`/api/history/${encodeURIComponent(runId)}`);
      const blob = new Blob([JSON.stringify(report.report || report, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${runId}.json`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      showToast(`Could not export report: ${error.message}`, true);
    }
  }

  function replayRun(run) {
    if (state.running) {
      showToast('Stop the active run before replaying history.', true);
      return;
    }
    const config = run.config || state.lastConfig;
    if (!config) {
      showToast('This history entry does not include a replay configuration.', true);
      return;
    }
    applyConfig(config);
    startRun(currentConfig());
  }

  async function loadAndRunConfig(config) {
    if (state.running) return;
    applyConfig(config);
    await startRun(currentConfig());
  }

  elements.config.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!elements.config.reportValidity()) return;
    const config = currentConfig();
    if (!Object.values(config.weights).some((weight) => weight > 0)) {
      showToast('Enable at least one action by setting its weight above 0.', true);
      return;
    }
    startRun(config);
  });
  elements.stop.addEventListener('click', stopRun);
  elements.demoTarget.addEventListener('click', () => {
    elements.mode.value = 'web';
    elements.target.value = `${window.location.origin}/demo`;
    updateTargetHint();
    renderTargetInfo();
    showToast('Demo target selected. Start a run to exercise its intentional bugs.');
  });
  elements.sidebarNav.addEventListener('click', (event) => {
    const button = event.target.closest('[data-view]');
    if (button) selectView(button.dataset.view);
  });
  document.querySelectorAll('#crash-reports-view [data-view="overview"]').forEach((button) => {
    button.addEventListener('click', () => selectView('overview'));
  });
  elements.quickPreset.addEventListener('change', () => {
    const presets = {
      balanced: { click: 1, double_click: 1, drag: 1, keyboard: 1, form_input: 1, resize: 1, offline: 1 },
      interaction: { click: 3, double_click: 2, drag: 2, keyboard: 3, form_input: 2, resize: 0, offline: 0 },
      network: { click: 1, double_click: 0, drag: 0, keyboard: 1, form_input: 1, resize: 0, offline: 4 },
      layout: { click: 1, double_click: 0, drag: 3, keyboard: 1, form_input: 1, resize: 4, offline: 0 },
    };
    const weights = presets[elements.quickPreset.value];
    document.querySelectorAll('[data-weight]').forEach((input) => {
      input.value = String(weights[input.dataset.weight] ?? 0);
    });
  });
  elements.actionCount.addEventListener('input', () => renderTargetInfo());
  elements.seed.addEventListener('input', () => renderTargetInfo());
  elements.target.addEventListener('input', () => renderTargetInfo());
  $('target-mode').addEventListener('change', updateTargetHint);
  $('random-seed').addEventListener('click', () => {
    const seed = new Uint32Array(1);
    window.crypto.getRandomValues(seed);
    elements.seed.value = String(seed[0]);
    renderTargetInfo();
  });
  $('copy-seed').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(elements.seed.value);
      showToast('Seed copied to clipboard.');
    } catch (_) {
      elements.seed.select();
      document.execCommand('copy');
      showToast('Seed copied.');
    }
  });
  elements.errorOnly.addEventListener('change', () => {
    elements.feed.querySelectorAll('.activity-entry').forEach((entry) => {
      entry.hidden = elements.errorOnly.checked && entry.dataset.error !== 'true';
    });
  });
  elements.reportDownload.addEventListener('click', () => downloadReport());
  elements.rerunSeed.addEventListener('click', () => {
    if (state.lastConfig) loadAndRunConfig({ ...state.lastConfig, seed: Number(elements.seed.value) });
  });
  $('refresh-history').addEventListener('click', loadHistory);
  window.addEventListener('online', () => { if (!state.socket || state.socket.readyState > WebSocket.OPEN) connectWebSocket(); });

  setRunning(false);
  renderTargetInfo();
  elements.sidebarNav.querySelectorAll('[data-view]').forEach((button) => {
    button.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectView(button.dataset.view);
      }
    });
  });
  if (!controlToken) {
    setConnected(false, 'Missing local control token');
    elements.start.disabled = true;
  } else {
    connectWebSocket();
  }
})();
