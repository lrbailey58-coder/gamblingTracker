/**
 * Gambling Finance Tracker — Dashboard Frontend Controller
 *
 * Fetches financial stats, cumulative profit graph points, and session history
 * from the Django REST Framework API, renders all UI widgets, and handles
 * manual session entry, CSV bulk upload, session deletion, and date filtering.
 */

(function () {
  'use strict';

  const API_URLS = {
    stats: '/api/stats/',
    graph: '/api/graph/',
    sessions: '/api/sessions/',
    importCsv: '/api/import-csv/',
  };

  let profitChart = null;

  /**
   * Read a cookie value by name (used to retrieve Django's `csrftoken` cookie).
   * Falls back to a hidden `csrfmiddlewaretoken` input if the cookie is absent.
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
   * Display or hide an inline Bootstrap alert box safely using textContent.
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
   * Extract a human-readable error message from a DRF JSON error payload.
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
   * Apply text and profit/loss color coding to a summary metric card element.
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
   * Render the 4 summary cards and the Stats by Location table.
   */
  function renderDashboardStats(data) {
    const totals = data.totals || {};
    const locationStats = Array.isArray(data.location_stats) ? data.location_stats : [];

    updateCurrencyCard('stat-all-time-net', totals.all_time_net);
    updateCurrencyCard('stat-ytd-net', totals.ytd_net);
    updateCurrencyCard('stat-semester-net', totals.semester_net);

    const sessionCount = Number(totals.session_count) || 0;
    const sessionCountEl = document.getElementById('stat-session-count');
    if (sessionCountEl) {
      sessionCountEl.textContent = `${sessionCount} ${sessionCount === 1 ? 'session' : 'sessions'} logged`;
    }

    const winPct = Number(totals.win_percentage) || 0;
    const winPctEl = document.getElementById('stat-win-percentage');
    if (winPctEl) {
      winPctEl.textContent = formatPercentage(winPct);
      winPctEl.classList.remove('text-success', 'text-danger', 'text-secondary');
      if (sessionCount === 0) {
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
   * Populate the Stats by Location table using safe DOM node creation.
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
      emptyCell.textContent = 'No location data yet. Log a session or import a CSV to get started.';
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
   * Populate the Recent Sessions table with a Delete button on each row.
   */
  function renderSessionsTable(sessions) {
    const tbody = document.getElementById('sessions-tbody');
    const badge = document.getElementById('sessions-table-badge');
    if (!tbody) {
      return;
    }

    const list = Array.isArray(sessions) ? sessions : [];
    if (badge) {
      badge.textContent = `${list.length} total`;
    }

    tbody.replaceChildren();

    if (list.length === 0) {
      const emptyRow = document.createElement('tr');
      const emptyCell = document.createElement('td');
      emptyCell.colSpan = 5;
      emptyCell.className = 'text-center text-muted py-4';
      emptyCell.textContent = 'No sessions recorded yet.';
      emptyRow.appendChild(emptyCell);
      tbody.appendChild(emptyRow);
      return;
    }

    list.forEach((session) => {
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

      const actionTd = document.createElement('td');
      actionTd.className = 'text-end';

      const deleteBtn = document.createElement('button');
      deleteBtn.type = 'button';
      deleteBtn.className = 'btn btn-outline-danger btn-sm';
      deleteBtn.textContent = 'Delete';
      deleteBtn.addEventListener('click', () => handleDeleteSession(session, deleteBtn));

      actionTd.appendChild(deleteBtn);
      tr.append(dateTd, gameTd, locationTd, resultTd, actionTd);
      tbody.appendChild(tr);
    });
  }

  /**
   * Render or refresh the Chart.js cumulative profit line graph.
   */
  function renderCumulativeGraph(points) {
    const canvas = document.getElementById('profit-chart');
    const emptyState = document.getElementById('graph-empty-state');
    if (!canvas) {
      return;
    }

    const dataPoints = Array.isArray(points) ? points : [];

    if (profitChart) {
      profitChart.destroy();
      profitChart = null;
    }

    if (dataPoints.length === 0) {
      if (emptyState) {
        emptyState.classList.remove('d-none');
      }
      return;
    }

    if (emptyState) {
      emptyState.classList.add('d-none');
    }

    const labels = dataPoints.map((pt) => pt.date);
    const cumulativeValues = dataPoints.map((pt) => pt.cumulative_total);
    const finalTotal = cumulativeValues[cumulativeValues.length - 1] || 0;

    // Color the curve emerald green when net profit >= 0, crimson red when < 0.
    const lineColor = finalTotal >= 0 ? '#198754' : '#dc3545';
    const fillColor = finalTotal >= 0 ? 'rgba(25, 135, 84, 0.12)' : 'rgba(220, 53, 69, 0.12)';

    const ctx = canvas.getContext('2d');
    profitChart = new Chart(ctx, {
      type: 'line',
      data: {
        labels,
        datasets: [
          {
            label: 'Cumulative Net ($)',
            data: cumulativeValues,
            borderColor: lineColor,
            backgroundColor: fillColor,
            borderWidth: 2.5,
            fill: true,
            tension: 0.2,
            pointRadius: dataPoints.length > 60 ? 0 : 3.5,
            pointHoverRadius: 6,
            pointBackgroundColor: lineColor,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: 'index',
          intersect: false,
        },
        plugins: {
          legend: {
            display: false,
          },
          tooltip: {
            callbacks: {
              title: (items) => (items.length ? `Date: ${items[0].label}` : ''),
              label: (context) => {
                const point = dataPoints[context.dataIndex];
                return [
                  `Cumulative Total: ${formatCurrency(point.cumulative_total)}`,
                  `Session Result: ${formatCurrency(point.session_result)}`,
                ];
              },
            },
          },
        },
        scales: {
          x: {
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
                  ? 'rgba(15, 23, 42, 0.35)'
                  : 'rgba(148, 163, 184, 0.2)',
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
   * Fetch /api/stats/ and update summary cards + location stats table.
   */
  async function loadStats() {
    const response = await fetch(API_URLS.stats, { credentials: 'same-origin' });
    if (!response.ok) {
      throw new Error('Failed to load dashboard statistics.');
    }
    const data = await response.json();
    renderDashboardStats(data);
  }

  /**
   * Fetch /api/sessions/ and update the recent sessions table.
   */
  async function loadSessions() {
    const response = await fetch(API_URLS.sessions, { credentials: 'same-origin' });
    if (!response.ok) {
      throw new Error('Failed to load gambling sessions.');
    }
    const data = await response.json();
    renderSessionsTable(data);
  }

  /**
   * Fetch /api/graph/ using the currently selected start/end date inputs.
   */
  async function loadGraph() {
    const startInput = document.getElementById('graph-start-date');
    const endInput = document.getElementById('graph-end-date');
    const graphErrorEl = document.getElementById('graph-error');
    hideAlert(graphErrorEl);

    const params = new URLSearchParams();
    if (startInput && startInput.value) {
      params.set('start_date', startInput.value);
    }
    if (endInput && endInput.value) {
      params.set('end_date', endInput.value);
    }

    const queryString = params.toString();
    const url = queryString ? `${API_URLS.graph}?${queryString}` : API_URLS.graph;

    const response = await fetch(url, { credentials: 'same-origin' });
    const payload = await response.json().catch(() => null);

    if (!response.ok) {
      const errorMsg = extractApiError(payload, 'Unable to load profit graph for those dates.');
      showAlert(graphErrorEl, errorMsg, 'warning');
      return;
    }

    renderCumulativeGraph(payload);
  }

  /**
   * Refresh all dashboard widgets concurrently.
   */
  async function refreshAllDashboardData() {
    const globalAlert = document.getElementById('global-alert');
    hideAlert(globalAlert);

    try {
      await Promise.all([loadStats(), loadGraph(), loadSessions()]);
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

    const form = event.currentTarget;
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

      // Preserve the date input for convenient back-to-back logging, clear other fields.
      document.getElementById('session-game').value = '';
      document.getElementById('session-location').value = '';
      document.getElementById('session-result').value = '';

      showAlert(
        alertEl,
        `Saved ${payload.game} session (${formatCurrency(payload.result)}).`,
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
   * Handle session deletion (DELETE /api/sessions/<id>/).
   */
  async function handleDeleteSession(session, buttonEl) {
    const confirmed = window.confirm(
      `Delete ${session.game} at ${session.location} on ${session.date} (${formatCurrency(session.result)})?`
    );
    if (!confirmed) {
      return;
    }

    buttonEl.disabled = true;
    buttonEl.textContent = 'Deleting...';

    try {
      const response = await fetch(`${API_URLS.sessions}${session.id}/`, {
        method: 'DELETE',
        credentials: 'same-origin',
        headers: {
          'X-CSRFToken': getCsrfToken(),
        },
      });

      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new Error(extractApiError(payload, 'Unable to delete session.'));
      }

      await refreshAllDashboardData();
    } catch (error) {
      const globalAlert = document.getElementById('global-alert');
      showAlert(globalAlert, error.message || 'Failed to delete session.', 'danger');
      buttonEl.disabled = false;
      buttonEl.textContent = 'Delete';
    }
  }

  /**
   * Wire up the graph quick-filter buttons (All Time, This Year, This Semester)
   * and the custom Start/End date inputs.
   */
  function initGraphFilters() {
    const controls = document.getElementById('graph-filter-controls');
    const startInput = document.getElementById('graph-start-date');
    const endInput = document.getElementById('graph-end-date');
    if (!controls || !startInput || !endInput) {
      return;
    }

    const filterButtons = Array.from(controls.querySelectorAll('.quick-filter-btn'));

    function setActiveButton(activeFilterName) {
      filterButtons.forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.filter === activeFilterName);
      });
    }

    filterButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        const filterType = btn.dataset.filter;
        setActiveButton(filterType);

        if (filterType === 'all') {
          startInput.value = '';
          endInput.value = '';
        } else if (filterType === 'year') {
          startInput.value = controls.dataset.yearStart || '';
          endInput.value = controls.dataset.yearEnd || '';
        } else if (filterType === 'semester') {
          startInput.value = controls.dataset.semesterStart || '';
          endInput.value = controls.dataset.semesterEnd || '';
        }

        loadGraph();
      });
    });

    const handleCustomDateChange = () => {
      // Clear quick-filter active highlight when user selects custom dates.
      setActiveButton('');
      loadGraph();
    };

    startInput.addEventListener('change', handleCustomDateChange);
    endInput.addEventListener('change', handleCustomDateChange);
  }

  /**
   * Initialize event listeners and trigger initial data fetch on DOM ready.
   */
  document.addEventListener('DOMContentLoaded', () => {
    const manualForm = document.getElementById('manual-session-form');
    if (manualForm) {
      manualForm.addEventListener('submit', handleManualSessionSubmit);
    }

    const csvForm = document.getElementById('csv-upload-form');
    if (csvForm) {
      csvForm.addEventListener('submit', handleCsvUploadSubmit);
    }

    initGraphFilters();
    refreshAllDashboardData();
  });
})();
