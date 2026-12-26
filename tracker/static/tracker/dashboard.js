/**
 * Gambling Finance Tracker — Dashboard Frontend Controller
 *
 * Supports both:
 *   1. Public read-only mode (renders stats, proportional time-scale graph,
 *      location stats, and expandable recent sessions).
 *   2. Authenticated owner mode (additionally loads Data Change History and
 *      enables manual entry, CSV bulk import, and atomic batch Undo).
 */

(function () {
  'use strict';

  const API_URLS = {
    stats: '/api/stats/',
    graph: '/api/graph/',
    sessions: '/api/sessions/',
    importCsv: '/api/import-csv/',
    changes: '/api/changes/',
  };

  const RECENT_SESSIONS_LIMIT = 10;

  let profitChart = null;
  let allSessions = [];
  let showAllSessions = false;
  let isAuthenticated = false;
  let activeQuickFilter = 'all';
  let startingValueDebounceTimer = null;

  // Server-provided date metadata used by quick-filter buttons.
  const dateMeta = {
    firstSessionDate: null,
    todayDate: '',
    yearStartDate: '',
    semesterStartDate: '',
  };

  /**
   * Read Django's `csrftoken` cookie (falling back to any hidden CSRF input).
   */
  function getCsrfToken() {
    const cookieName = 'csrftoken=';
    const cookies = document.cookie ? document.cookie.split(';') : [];
    for (const rawCookie of cookies) {
      const cookie = rawCookie.trim();
      if (cookie.startsWith(cookieName)) {
        return decodeURIComponent(cookie.substring(cookieName.length));
      }
    }
    const hiddenInput = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return hiddenInput ? hiddenInput.value : '';
  }

  /**
   * Subtract N days from a YYYY-MM-DD calendar date string without UTC drift.
   */
  function subtractDaysFromIso(isoDate, days) {
    const [year, month, day] = isoDate.split('-').map(Number);
    const localDate = new Date(year, month - 1, day);
    localDate.setDate(localDate.getDate() - days);
    const y = localDate.getFullYear();
    const m = String(localDate.getMonth() + 1).padStart(2, '0');
    const d = String(localDate.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }

  /**
   * Format a YYYY-MM-DD ISO date string as MM/DD/YYYY for tooltips.
   */
  function formatIsoToUsDate(isoDate) {
    if (!isoDate || typeof isoDate !== 'string') {
      return '';
    }
    const parts = isoDate.split('-');
    if (parts.length !== 3) {
      return isoDate;
    }
    return `${parts[1]}/${parts[2]}/${parts[0]}`;
  }

  /**
   * Format an ISO-8601 timestamp string into a readable local date/time.
   */
  function formatChangeTimestamp(isoTimestamp) {
    const parsed = new Date(isoTimestamp);
    if (Number.isNaN(parsed.getTime())) {
      return isoTimestamp || '';
    }
    return parsed.toLocaleString('en-US', {
      month: '2-digit',
      day: '2-digit',
      year: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    });
  }

  /**
   * Format a numeric dollar value with sign and thousands separators.
   * Examples: 1250.5 -> "+$1,250.50", -40 -> "-$40.00", 0 -> "$0.00"
   */
  function formatCurrency(amount) {
    const numeric = Number(amount) || 0;
    const absFormatted = Math.abs(numeric).toLocaleString('en-US', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    if (numeric > 0) {
      return `+$${absFormatted}`;
    }
    if (numeric < 0) {
      return `-$${absFormatted}`;
    }
    return `$${absFormatted}`;
  }

  /**
   * Return Bootstrap text color class for a dollar profit/loss value.
   */
  function getAmountColorClass(amount) {
    const numeric = Number(amount) || 0;
    if (numeric > 0) {
      return 'text-success';
    }
    if (numeric < 0) {
      return 'text-danger';
    }
    return 'text-secondary';
  }

  /**
   * Format a percentage number to 2 decimal places (e.g. "54.55%").
   */
  function formatPercentage(value) {
    const numeric = Number(value) || 0;
    return `${numeric.toFixed(2)}%`;
  }

  /**
   * Display or hide an inline Bootstrap alert safely using textContent.
   */
  function showAlert(element, message, variant = 'success', detailItems = []) {
    if (!element) {
      return;
    }
    element.className = `alert alert-${variant} py-2 small`;
    element.replaceChildren();

    const summaryEl = document.createElement('div');
    summaryEl.textContent = message;
    element.appendChild(summaryEl);

    if (detailItems.length > 0) {
      const listEl = document.createElement('ul');
      listEl.className = 'mb-0 mt-2 ps-3';
      detailItems.forEach((itemText) => {
        const li = document.createElement('li');
        li.textContent = itemText;
        listEl.appendChild(li);
      });
      element.appendChild(listEl);
    }
  }

  function hideAlert(element) {
    if (!element) {
      return;
    }
    element.classList.add('d-none');
    element.replaceChildren();
  }

  /**
   * Extract a readable error message from a DRF JSON error payload.
   */
  function extractApiError(payload, fallbackMessage) {
    if (!payload || typeof payload !== 'object') {
      return fallbackMessage;
    }
    if (typeof payload.detail === 'string') {
      return payload.detail;
    }
    const fieldMessages = Object.entries(payload).map(([field, messages]) => {
      const joined = Array.isArray(messages) ? messages.join(' ') : String(messages);
      return `${field}: ${joined}`;
    });
    return fieldMessages.length > 0 ? fieldMessages.join(' | ') : fallbackMessage;
  }

  /**
   * Apply formatted dollar text and green/red styling to a summary card.
   */
  function updateCurrencyCard(elementId, amount) {
    const el = document.getElementById(elementId);
    if (!el) {
      return;
    }
    el.textContent = formatCurrency(amount);
    el.classList.remove('text-success', 'text-danger', 'text-secondary');
    el.classList.add(getAmountColorClass(amount));
  }

  /**
   * Render the 4 summary cards, update date metadata, and render Location Stats.
   */
  function renderDashboardStats(data) {
    const totals = data.totals || {};
    const locationStats = Array.isArray(data.location_stats) ? data.location_stats : [];

    // Store earliest session date & server today date for quick-filter calculations.
    dateMeta.firstSessionDate = data.first_session_date || null;
    if (data.today_date) {
      dateMeta.todayDate = data.today_date;
      const year = Number(data.today_date.slice(0, 4));
      dateMeta.yearStartDate = `${year}-01-01`;
      dateMeta.semesterStartDate = computeSemesterStartIso(data.today_date);
    }

    updateCurrencyCard('stat-all-time-net', totals.all_time_net);
    updateCurrencyCard('stat-ytd-net', totals.ytd_net);
    updateCurrencyCard('stat-semester-net', totals.semester_net);

    const gamblingCount = Number(
      totals.total_gambling_sessions ?? totals.session_count ?? 0
    );
    const sessionCountEl = document.getElementById('stat-session-count');
    if (sessionCountEl) {
      sessionCountEl.textContent = `${gamblingCount} gambling ${gamblingCount === 1 ? 'session' : 'sessions'}`;
    }

    const winPct = Number(totals.win_percentage) || 0;
    const winPctEl = document.getElementById('stat-win-percentage');
    if (winPctEl) {
      winPctEl.textContent = formatPercentage(winPct);
      winPctEl.classList.remove('text-success', 'text-danger', 'text-secondary');
      if (gamblingCount === 0) {
        winPctEl.classList.add('text-secondary');
      } else if (winPct >= 50) {
        winPctEl.classList.add('text-success');
      } else {
        winPctEl.classList.add('text-danger');
      }
    }

    renderLocationTable(locationStats);
  }

  /**
   * Compute the current semester start date (Jan 1, May 16, or Aug 16) matching backend rules.
   */
  function computeSemesterStartIso(isoDate) {
    const [year, month, day] = isoDate.split('-').map(Number);
    if (month < 5 || (month === 5 && day <= 15)) {
      return `${year}-01-01`;
    }
    if (month < 8 || (month === 8 && day <= 15)) {
      return `${year}-05-16`;
    }
    return `${year}-08-16`;
  }

  /**
   * Render the Stats by Location table using safe DOM node construction.
   */
  function renderLocationTable(locationStats) {
    const tbody = document.getElementById('location-stats-tbody');
    if (!tbody) {
      return;
    }
    tbody.replaceChildren();

    if (locationStats.length === 0) {
      const emptyRow = document.createElement('tr');
      const emptyCell = document.createElement('td');
      emptyCell.colSpan = 6;
      emptyCell.className = 'text-center text-muted py-4';
      emptyCell.textContent = 'No gambling location data recorded yet.';
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
      return;
    }

    locationStats.forEach((row) => {
      const tr = document.createElement('tr');

      const locationTd = document.createElement('td');
      locationTd.className = 'fw-medium';
      locationTd.textContent = row.location;

      const countTd = document.createElement('td');
      countTd.className = 'text-end numeric-cell';
      countTd.textContent = String(row.session_count);

      const winTd = document.createElement('td');
      winTd.className = 'text-end numeric-cell';
      winTd.textContent = formatPercentage(row.win_percentage);

      const semesterTd = document.createElement('td');
      semesterTd.className = `text-end numeric-cell fw-semibold ${getAmountColorClass(row.semester_net)}`;
      semesterTd.textContent = formatCurrency(row.semester_net);

      const ytdTd = document.createElement('td');
      ytdTd.className = `text-end numeric-cell fw-semibold ${getAmountColorClass(row.ytd_net)}`;
      ytdTd.textContent = formatCurrency(row.ytd_net);

      const allTimeTd = document.createElement('td');
      allTimeTd.className = `text-end numeric-cell fw-bold ${getAmountColorClass(row.all_time_net)}`;
      allTimeTd.textContent = formatCurrency(row.all_time_net);

      tr.append(locationTd, countTd, winTd, semesterTd, ytdTd, allTimeTd);
      tbody.appendChild(tr);
    });
  }

  /**
   * Render the expandable Recent Sessions table (10 by default, or all when expanded).
   */
  function renderSessionsTable() {
    const tbody = document.getElementById('sessions-tbody');
    const badge = document.getElementById('sessions-table-badge');
    const toggleWrapper = document.getElementById('sessions-toggle-wrapper');
    const toggleBtn = document.getElementById('toggle-sessions-btn');
    if (!tbody) {
      return;
    }

    const totalCount = allSessions.length;
    if (badge) {
      badge.textContent = `${totalCount} total`;
    }

    const visibleSessions = showAllSessions
      ? allSessions
      : allSessions.slice(0, RECENT_SESSIONS_LIMIT);

    tbody.replaceChildren();

    if (visibleSessions.length === 0) {
      const emptyRow = document.createElement('tr');
      const emptyCell = document.createElement('td');
      emptyCell.colSpan = 4;
      emptyCell.className = 'text-center text-muted py-4';
      emptyCell.textContent = 'No gambling sessions recorded yet.';
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
    } else {
      visibleSessions.forEach((session) => {
        const tr = document.createElement('tr');

        const dateTd = document.createElement('td');
        dateTd.className = 'numeric-cell text-muted';
        dateTd.textContent = session.date;

        const gameTd = document.createElement('td');
        gameTd.className = 'fw-medium';
        gameTd.textContent = session.game;

        const locationTd = document.createElement('td');
        locationTd.textContent = session.location;

        const resultValue = Number(session.result);
        const resultTd = document.createElement('td');
        resultTd.className = `text-end numeric-cell fw-semibold ${getAmountColorClass(resultValue)}`;
        resultTd.textContent = formatCurrency(resultValue);

        tr.append(dateTd, gameTd, locationTd, resultTd);
        tbody.appendChild(tr);
      });
    }

    // Show the expand/collapse button only when there are more than 10 sessions.
    if (toggleWrapper && toggleBtn) {
      if (totalCount > RECENT_SESSIONS_LIMIT) {
        toggleWrapper.classList.remove('d-none');
        toggleBtn.textContent = showAllSessions
          ? 'Show 10 Most Recent'
          : `Show All Sessions (${totalCount} total)`;
      } else {
        toggleWrapper.classList.add('d-none');
      }
    }
  }

  /**
   * Render the Data Change History table (authenticated users only).
   */
  function renderChangeHistoryTable(batches) {
    const tbody = document.getElementById('change-history-tbody');
    if (!tbody) {
      return;
    }

    const list = Array.isArray(batches) ? batches : [];
    tbody.replaceChildren();

    if (list.length === 0) {
      const emptyRow = document.createElement('tr');
      const emptyCell = document.createElement('td');
      emptyCell.colSpan = 4;
      emptyCell.className = 'text-center text-muted py-4';
      emptyCell.textContent = 'No data changes recorded yet.';
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
      return;
    }

    list.forEach((batch) => {
      const tr = document.createElement('tr');

      const dateTd = document.createElement('td');
      const timestampEl = document.createElement('div');
      timestampEl.className = 'fw-medium numeric-cell';
      timestampEl.textContent = formatChangeTimestamp(batch.created_at);
      dateTd.appendChild(timestampEl);

      if (batch.description) {
        const descEl = document.createElement('div');
        descEl.className = 'small text-muted';
        descEl.textContent = batch.description;
        dateTd.appendChild(descEl);
      }

      const countTd = document.createElement('td');
      countTd.className = 'text-end numeric-cell';
      countTd.textContent = String(batch.change_count);

      const netValue = Number(batch.net_result) || 0;
      const netTd = document.createElement('td');
      netTd.className = `text-end numeric-cell fw-semibold ${getAmountColorClass(netValue)}`;
      netTd.textContent = formatCurrency(netValue);

      const actionTd = document.createElement('td');
      actionTd.className = 'text-end';

      const undoBtn = document.createElement('button');
      undoBtn.type = 'button';
      undoBtn.className = 'btn btn-outline-danger btn-sm';
      undoBtn.textContent = 'Undo';
      undoBtn.addEventListener('click', () => handleUndoBatch(batch, undoBtn));

      actionTd.appendChild(undoBtn);
      tr.append(dateTd, countTd, netTd, actionTd);
      tbody.appendChild(tr);
    });
  }

  const GRAPH_COLORS = {
    positiveLine: '#198754',
    negativeLine: '#dc3545',
    positiveFill: 'rgba(25, 135, 84, 0.15)',
    negativeFill: 'rgba(220, 53, 69, 0.15)',
  };

  /**
   * Build a vertical CanvasGradient pinned exactly to the $0.00 pixel on the Y-axis.
   *
   * Because CanvasGradient stops are evaluated in pixel space along the vertical
   * chart area, placing two hard color stops at `zeroRatio` (green -> red) makes
   * every line segment crossing y = 0 switch colors at the exact zero-crossing
   * pixel without inserting any synthetic zero-crossing data points.
   */
  function buildZeroSplitLineStroke(context) {
    const { ctx, chartArea, scales } = context.chart;
    const yScale = scales?.y;

    // Chart.js invokes scriptable options once before layout completes.
    if (!chartArea || !yScale) {
      return GRAPH_COLORS.positiveLine;
    }

    const chartHeight = chartArea.bottom - chartArea.top;
    if (chartHeight <= 0) {
      return GRAPH_COLORS.positiveLine;
    }

    const zeroPixel = yScale.getPixelForValue(0);
    const zeroRatio = (zeroPixel - chartArea.top) / chartHeight;

    // Entire visible Y-axis is below $0.00 -> solid red stroke.
    if (zeroRatio <= 0) {
      return GRAPH_COLORS.negativeLine;
    }
    // Entire visible Y-axis is at or above $0.00 -> solid green stroke.
    if (zeroRatio >= 1) {
      return GRAPH_COLORS.positiveLine;
    }

    // Hard stop pair at `zeroRatio` creates an instantaneous green/red split at $0.00.
    const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
    gradient.addColorStop(0, GRAPH_COLORS.positiveLine);
    gradient.addColorStop(zeroRatio, GRAPH_COLORS.positiveLine);
    gradient.addColorStop(zeroRatio, GRAPH_COLORS.negativeLine);
    gradient.addColorStop(1, GRAPH_COLORS.negativeLine);
    return gradient;
  }

  /**
   * Color individual session dots strictly relative to $0.00 (red below 0, green at/above 0).
   */
  function getZeroSplitPointColor(context) {
    const raw = context.raw;
    if (raw && Number(raw.y) < 0) {
      return GRAPH_COLORS.negativeLine;
    }
    return GRAPH_COLORS.positiveLine;
  }

  /**
   * Render the Chart.js cumulative profit graph on a true proportional time X-axis.
   */
  function renderCumulativeGraph(graphData) {
    const canvas = document.getElementById('profit-chart');
    const emptyState = document.getElementById('graph-empty-state');
    if (!canvas) {
      return;
    }

    const points = Array.isArray(graphData?.points) ? graphData.points : [];

    if (profitChart) {
      profitChart.destroy();
      profitChart = null;
    }

    if (points.length === 0) {
      if (emptyState) {
        emptyState.classList.remove('d-none');
      }
      return;
    }

    if (emptyState) {
      emptyState.classList.add('d-none');
    }

    const realSessionCount = points.filter((pt) => !pt.is_anchor).length;

    // Preserve each point's { x: 'YYYY-MM-DD', y: number } plus metadata for tooltips.
    const chartPoints = points.map((pt) => ({
      x: pt.x,
      y: pt.y,
      session_result: pt.session_result,
      game: pt.game,
      location: pt.location,
      is_anchor: Boolean(pt.is_anchor),
    }));

    const ctx = canvas.getContext('2d');
    profitChart = new Chart(ctx, {
      type: 'line',
      data: {
        datasets: [
          {
            label: 'Cumulative Net ($)',
            data: chartPoints,
            // Split line stroke and origin-targeted area fill cleanly at y = 0 ($0.00)
            // without injecting extra data points into the dataset.
            borderColor: buildZeroSplitLineStroke,
            borderWidth: 2.5,
            fill: {
              target: 'origin',
              above: GRAPH_COLORS.positiveFill,
              below: GRAPH_COLORS.negativeFill,
            },
            tension: 0,
            // Hide dot markers on synthetic boundary anchors so only real sessions show dots.
            pointRadius: (context) => {
              const raw = context.raw;
              if (!raw || raw.is_anchor) {
                return 0;
              }
              return realSessionCount > 75 ? 2 : 3.5;
            },
            pointHoverRadius: (context) => (context.raw?.is_anchor ? 5 : 6),
            pointHitRadius: 10,
            pointBackgroundColor: getZeroSplitPointColor,
            pointBorderColor: getZeroSplitPointColor,
            pointHoverBackgroundColor: getZeroSplitPointColor,
            pointHoverBorderColor: getZeroSplitPointColor,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: 'nearest',
          axis: 'xy',
          intersect: false,
        },
        plugins: {
          legend: {
            display: false,
          },
          tooltip: {
            callbacks: {
              title: (items) => {
                if (!items.length) {
                  return '';
                }
                const raw = items[0].raw;
                return `Date: ${formatIsoToUsDate(raw.x)}`;
              },
              label: (context) => {
                const raw = context.raw;
                if (raw.is_anchor) {
                  return [`Cumulative Total: ${formatCurrency(raw.y)}`];
                }
                return [
                  `Game: ${raw.game}`,
                  `Location: ${raw.location}`,
                  `Session Result: ${formatCurrency(raw.session_result)}`,
                  `Cumulative Total: ${formatCurrency(raw.y)}`,
                ];
              },
            },
          },
        },
        scales: {
          x: {
            type: 'time',
            min: graphData.start_date,
            max: graphData.end_date,
            time: {
              unit: 'day',
              // date-fns tokens use lowercase dd/yyyy to display MM/DD/YYYY.
              tooltipFormat: 'MM/dd/yyyy',
              displayFormats: {
                day: 'MM/dd/yyyy',
              },
            },
            grid: {
              display: false,
            },
            ticks: {
              maxRotation: 45,
              autoSkip: true,
              maxTicksLimit: 10,
            },
          },
          y: {
            grid: {
              color: (context) =>
                context.tick && context.tick.value === 0
                  ? 'rgba(15, 23, 42, 0.4)'
                  : 'rgba(148, 163, 184, 0.2)',
              lineWidth: (context) =>
                context.tick && context.tick.value === 0 ? 1.5 : 1,
            },
            ticks: {
              callback: (value) => formatCurrency(value),
            },
          },
        },
      },
    });
  }

  /**
   * Read the current Starting Value ($) input, defaulting cleanly to 0.
   */
  function getStartingValueParam() {
    const input = document.getElementById('graph-starting-value');
    if (!input || input.value.trim() === '') {
      return '0';
    }
    return input.value.trim();
  }

  /**
   * Fetch /api/stats/ and update summary cards + location stats table.
   */
  async function loadStats() {
    const response = await fetch(API_URLS.stats, { credentials: 'same-origin' });
    if (!response.ok) {
      throw new Error('Failed to load dashboard statistics.');
    }
    const data = await response.json();
    renderDashboardStats(data);
    return data;
  }

  /**
   * Fetch /api/sessions/ and render the expandable Recent Sessions table.
   */
  async function loadSessions() {
    const response = await fetch(API_URLS.sessions, { credentials: 'same-origin' });
    if (!response.ok) {
      throw new Error('Failed to load gambling sessions.');
    }
    const data = await response.json();
    allSessions = Array.isArray(data) ? data : [];
    renderSessionsTable();
  }

  /**
   * Fetch /api/changes/ and render the Data Change History table (logged-in only).
   */
  async function loadChangeHistory() {
    if (!isAuthenticated) {
      return;
    }
    const response = await fetch(API_URLS.changes, { credentials: 'same-origin' });
    if (!response.ok) {
      throw new Error('Failed to load data change history.');
    }
    const data = await response.json();
    renderChangeHistoryTable(data);
  }

  /**
   * Fetch /api/graph/ with optional start_date, end_date, and starting_value.
   * When `syncInputsFromResponse` is true (e.g. initial All Time load), populates
   * the Start Date and End Date inputs from the API's effective bounds.
   */
  async function loadGraph({ syncInputsFromResponse = false } = {}) {
    const startInput = document.getElementById('graph-start-date');
    const endInput = document.getElementById('graph-end-date');
    const graphErrorEl = document.getElementById('graph-error');
    hideAlert(graphErrorEl);

    const params = new URLSearchParams();
    if (!syncInputsFromResponse) {
      if (startInput && startInput.value) {
        params.set('start_date', startInput.value);
      }
      if (endInput && endInput.value) {
        params.set('end_date', endInput.value);
      }
    }
    params.set('starting_value', getStartingValueParam());

    const url = `${API_URLS.graph}?${params.toString()}`;
    const response = await fetch(url, { credentials: 'same-origin' });
    const payload = await response.json().catch(() => null);

    if (!response.ok) {
      const errorMsg = extractApiError(payload, 'Unable to load profit graph for those settings.');
      showAlert(graphErrorEl, errorMsg, 'warning');
      return;
    }

    if (syncInputsFromResponse && startInput && endInput) {
      startInput.value = payload.start_date || '';
      endInput.value = payload.end_date || '';
    }

    renderCumulativeGraph(payload);
  }

  /**
   * Sync the Start/End date inputs for the active quick filter (if one is selected).
   */
  function applyQuickFilterDates(filterName) {
    const startInput = document.getElementById('graph-start-date');
    const endInput = document.getElementById('graph-end-date');
    if (!startInput || !endInput) {
      return;
    }

    const today = dateMeta.todayDate;
    if (filterName === 'all') {
      startInput.value = dateMeta.firstSessionDate
        ? subtractDaysFromIso(dateMeta.firstSessionDate, 1)
        : today;
      endInput.value = today;
    } else if (filterName === 'year') {
      startInput.value = dateMeta.yearStartDate;
      endInput.value = today;
    } else if (filterName === 'semester') {
      startInput.value = dateMeta.semesterStartDate;
      endInput.value = today;
    }
  }

  /**
   * Refresh all visible dashboard widgets.
   */
  async function refreshAllDashboardData({ initialLoad = false } = {}) {
    const globalAlert = document.getElementById('global-alert');
    hideAlert(globalAlert);

    try {
      // Load stats first (or concurrently with sessions/history) so All Time dates stay accurate.
      const tasks = [loadStats(), loadSessions()];
      if (isAuthenticated) {
        tasks.push(loadChangeHistory());
      }
      await Promise.all(tasks);

      if (initialLoad) {
        await loadGraph({ syncInputsFromResponse: true });
      } else {
        if (activeQuickFilter === 'all') {
          applyQuickFilterDates('all');
        }
        await loadGraph();
      }
    } catch (error) {
      showAlert(
        globalAlert,
        error.message || 'An error occurred while loading dashboard data.',
        'danger'
      );
    }
  }

  /**
   * Handle Manual Session Entry form submission (POST /api/sessions/).
   */
  async function handleManualSessionSubmit(event) {
    event.preventDefault();

    const alertEl = document.getElementById('manual-entry-alert');
    const submitBtn = document.getElementById('manual-submit-btn');
    hideAlert(alertEl);

    const dateVal = document.getElementById('session-date').value.trim();
    const gameVal = document.getElementById('session-game').value.trim();
    const locationVal = document.getElementById('session-location').value.trim();
    const resultVal = document.getElementById('session-result').value.trim();

    if (!dateVal || !gameVal || !locationVal || resultVal === '') {
      showAlert(alertEl, 'Please fill out Date, Game, Where, and Result.', 'warning');
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = 'Saving...';

    try {
      const response = await fetch(API_URLS.sessions, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': getCsrfToken(),
        },
        body: JSON.stringify({
          date: dateVal,
          game: gameVal,
          location: locationVal,
          result: resultVal,
        }),
      });

      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        const errorMsg = extractApiError(payload, 'Could not save session. Please check your inputs.');
        showAlert(alertEl, errorMsg, 'danger');
        return;
      }

      // Preserve Date for fast sequential entries; clear the remaining fields.
      document.getElementById('session-game').value = '';
      document.getElementById('session-location').value = '';
      document.getElementById('session-result').value = '';

      showAlert(
        alertEl,
        `Saved ${payload.game} entry (${formatCurrency(payload.result)}).`,
        'success'
      );
      await refreshAllDashboardData();
    } catch (error) {
      showAlert(alertEl, 'Network error while saving session. Please try again.', 'danger');
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Add Session';
    }
  }

  /**
   * Handle CSV Bulk Upload form submission (POST /api/import-csv/).
   */
  async function handleCsvUploadSubmit(event) {
    event.preventDefault();

    const fileInput = document.getElementById('csv-file-input');
    const alertEl = document.getElementById('csv-upload-alert');
    const submitBtn = document.getElementById('csv-submit-btn');
    hideAlert(alertEl);

    if (!fileInput.files || fileInput.files.length === 0) {
      showAlert(alertEl, 'Please choose a .csv file to upload.', 'warning');
      return;
    }

    const formData = new FormData();
    formData.append('file', fileInput.files[0]);

    submitBtn.disabled = true;
    submitBtn.textContent = 'Importing...';

    try {
      const response = await fetch(API_URLS.importCsv, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-CSRFToken': getCsrfToken(),
        },
        body: formData,
      });

      const payload = await response.json().catch(() => null);

      if (!response.ok && (!payload || typeof payload.imported_count !== 'number')) {
        const errorMsg = extractApiError(payload, 'Failed to import CSV file.');
        showAlert(alertEl, errorMsg, 'danger');
        return;
      }

      const importedCount = payload.imported_count || 0;
      const errorCount = payload.error_count || 0;
      const rowErrors = Array.isArray(payload.errors)
        ? payload.errors.map((err) => `Row ${err.row}: ${err.error}`)
        : [];

      if (importedCount > 0 && errorCount === 0) {
        showAlert(
          alertEl,
          `Successfully imported ${importedCount} ${importedCount === 1 ? 'session' : 'sessions'}.`,
          'success'
        );
      } else if (importedCount > 0 && errorCount > 0) {
        showAlert(
          alertEl,
          `Imported ${importedCount} ${importedCount === 1 ? 'session' : 'sessions'}, with ${errorCount} skipped row(s):`,
          'warning',
          rowErrors
        );
      } else if (errorCount > 0) {
        showAlert(
          alertEl,
          `No rows were imported. Found ${errorCount} row error(s):`,
          'danger',
          rowErrors
        );
      } else {
        showAlert(alertEl, 'The CSV file contained no data rows to import.', 'info');
      }

      fileInput.value = '';
      if (importedCount > 0) {
        await refreshAllDashboardData();
      }
    } catch (error) {
      showAlert(alertEl, 'Network error while uploading CSV. Please try again.', 'danger');
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Import CSV';
    }
  }

  /**
   * Handle Undo button click on a Data Change History row (DELETE /api/changes/<id>/).
   */
  async function handleUndoBatch(batch, buttonEl) {
    const label = batch.description || 'this change';
    const sessionWord = batch.change_count === 1 ? 'session' : 'sessions';
    const confirmed = window.confirm(
      `Undo "${label}"? This will permanently delete ${batch.change_count} ${sessionWord} (${formatCurrency(batch.net_result)}).`
    );
    if (!confirmed) {
      return;
    }

    const changesAlert = document.getElementById('changes-alert');
    hideAlert(changesAlert);

    buttonEl.disabled = true;
    buttonEl.textContent = 'Undoing...';

    try {
      const response = await fetch(`${API_URLS.changes}${batch.id}/`, {
        method: 'DELETE',
        credentials: 'same-origin',
        headers: {
          'X-CSRFToken': getCsrfToken(),
        },
      });

      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new Error(extractApiError(payload, 'Unable to undo this data change.'));
      }

      showAlert(
        changesAlert,
        `Undid "${label}" (${batch.change_count} ${sessionWord} removed).`,
        'success'
      );
      await refreshAllDashboardData();
    } catch (error) {
      showAlert(changesAlert, error.message || 'Failed to undo data change.', 'danger');
      buttonEl.disabled = false;
      buttonEl.textContent = 'Undo';
    }
  }

  /**
   * Wire up graph controls: quick-filter buttons, Start/End dates, and Starting Value.
   */
  function initGraphControls() {
    const controls = document.getElementById('graph-filter-controls');
    const startInput = document.getElementById('graph-start-date');
    const endInput = document.getElementById('graph-end-date');
    const startingValueInput = document.getElementById('graph-starting-value');
    if (!controls || !startInput || !endInput || !startingValueInput) {
      return;
    }

    const filterButtons = Array.from(controls.querySelectorAll('.quick-filter-btn'));

    function setActiveFilterButton(filterName) {
      activeQuickFilter = filterName;
      filterButtons.forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.filter === filterName);
      });
    }

    filterButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        const filterType = btn.dataset.filter;
        setActiveFilterButton(filterType);
        applyQuickFilterDates(filterType);
        // Preserves current Starting Value ($) while updating the date range.
        loadGraph();
      });
    });

    const handleCustomDateChange = () => {
      setActiveFilterButton('');
      loadGraph();
    };

    startInput.addEventListener('change', handleCustomDateChange);
    endInput.addEventListener('change', handleCustomDateChange);

    // Re-fetch graph when Starting Value changes (debounced for smooth typing).
    startingValueInput.addEventListener('input', () => {
      window.clearTimeout(startingValueDebounceTimer);
      startingValueDebounceTimer = window.setTimeout(() => {
        const raw = startingValueInput.value.trim();
        if (raw === '' || raw === '-' || raw === '.' || raw === '-.') {
          return;
        }
        loadGraph();
      }, 250);
    });

    startingValueInput.addEventListener('change', () => {
      window.clearTimeout(startingValueDebounceTimer);
      loadGraph();
    });
  }

  /**
   * Wire up the Recent Sessions "Show All" / "Show 10 Most Recent" toggle button.
   */
  function initSessionsToggle() {
    const toggleBtn = document.getElementById('toggle-sessions-btn');
    if (!toggleBtn) {
      return;
    }
    toggleBtn.addEventListener('click', () => {
      showAllSessions = !showAllSessions;
      renderSessionsTable();
    });
  }

  /**
   * Bootstrap event listeners and initial data loading once the DOM is ready.
   */
  document.addEventListener('DOMContentLoaded', () => {
    const rootEl = document.getElementById('dashboard-root');
    isAuthenticated =
      (rootEl && rootEl.dataset.authenticated === 'true') ||
      document.body.dataset.authenticated === 'true';

    if (rootEl) {
      dateMeta.todayDate = rootEl.dataset.today || '';
      dateMeta.yearStartDate = rootEl.dataset.yearStart || '';
      dateMeta.semesterStartDate = rootEl.dataset.semesterStart || '';
    }

    initGraphControls();
    initSessionsToggle();

    // Only attach write/undo listeners when authenticated.
    if (isAuthenticated) {
      const manualForm = document.getElementById('manual-session-form');
      if (manualForm) {
        manualForm.addEventListener('submit', handleManualSessionSubmit);
      }

      const csvForm = document.getElementById('csv-upload-form');
      if (csvForm) {
        csvForm.addEventListener('submit', handleCsvUploadSubmit);
      }
    }

    refreshAllDashboardData({ initialLoad: true });
  });
})();
