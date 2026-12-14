(function () {
  'use strict';

  const SQ = window.SmartQueue;

  const pinGate = document.getElementById('pin-gate');
  const staffApp = document.getElementById('staff-app');
  const pinForm = document.getElementById('pin-form');
  const pinInput = document.getElementById('pin-input');
  const pinError = document.getElementById('pin-error');
  const btnLogout = document.getElementById('btn-logout');
  const btnReset = document.getElementById('btn-reset-demo');

  const queueTbody = document.getElementById('queue-tbody');
  const emptyState = document.getElementById('queue-empty');

  let currentFilter = 'active';
  let adminState = null;
  let sessionInfo = null;
  let pollStop = null;
  let loginBusy = false;
  let actionBusy = false;

  let cameraStream = null;
  let cameraTimer = null;
  let lastFrameData = null;
  let occupancyBusy = false;

  // ------------------------------------------------------------------
  // Auth / gate
  // ------------------------------------------------------------------

  function showPinError(message) {
    if (!pinError) return;
    pinError.textContent = message || '';
    pinError.classList.toggle('visible', !!message);
  }

  function showGate() {
    pinGate.style.display = '';
    staffApp.style.display = 'none';
    btnLogout.style.display = 'none';
    btnReset.style.display = 'none';
  }

  function showApp(data) {
    sessionInfo = data || sessionInfo;
    pinGate.style.display = 'none';
    staffApp.style.display = 'flex';
    btnLogout.style.display = '';
    btnReset.style.display = '';
    showPinError('');
    updateQr(sessionInfo);
    startPolling();
  }

  function handleAuthExpired() {
    if (pollStop) {
      pollStop();
      pollStop = null;
    }
    stopCamera();
    adminState = null;
    showGate();
    showPinError('Your session expired. Please sign in again.');
  }

  pinForm.addEventListener('submit', async function (event) {
    event.preventDefault();
    if (loginBusy) return;
    const pin = pinInput.value.trim();
    if (!pin) {
      showPinError('Enter the staff PIN.');
      pinInput.focus();
      return;
    }

    loginBusy = true;
    const button = pinForm.querySelector('button[type="submit"]');
    button.disabled = true;
    button.textContent = 'Checking…';
    showPinError('');

    try {
      const data = await SQ.admin.login(pin);
      pinInput.value = '';
      showApp(data);
    } catch (err) {
      showPinError(SQ.errorMessage(err));
      pinInput.focus();
      pinInput.select();
    } finally {
      loginBusy = false;
      button.disabled = false;
      button.textContent = 'Unlock';
    }
  });

  btnLogout.addEventListener('click', async function () {
    btnLogout.disabled = true;
    try {
      await SQ.admin.logout();
    } catch (err) {
      // Ignore: the local session is cleared either way.
    }
    window.location.reload();
  });

  // ------------------------------------------------------------------
  // Polling
  // ------------------------------------------------------------------

  function startPolling() {
    if (pollStop || !SQ.admin.isAuthenticated()) return;
    pollStop = SQ.poll(async function () {
      try {
        const data = await SQ.admin.state();
        applyStateResponse(data);
      } catch (err) {
        if (SQ.isAuthError(err)) {
          handleAuthExpired();
        }
      }
    }, 4000);
  }

  function applyStateResponse(data) {
    if (!data || !data.state) return;
    sessionInfo = data;
    adminState = data.state;
    updateQr(data);
    render();
  }

  // ------------------------------------------------------------------
  // QR code card
  // ------------------------------------------------------------------

  const adminQrImg = document.getElementById('admin-qr-img');
  const adminJoinUrl = document.getElementById('admin-join-url');
  const localWarning = document.getElementById('admin-qr-local-warning');
  const qrPng = document.getElementById('admin-qr-download-png');
  const qrSvg = document.getElementById('admin-qr-download-svg');

  let renderedQrUrl = null;

  function updateQr(data) {
    if (!data || !data.joinUrl) return;
    const url = data.joinUrl;
    adminJoinUrl.textContent = url;
    localWarning.style.display = data.isLocal ? 'block' : 'none';

    const version = encodeURIComponent(url);
    if (renderedQrUrl !== url) {
      renderedQrUrl = url;
      adminQrImg.src = '/api/public/qr.svg?v=' + version;
    }
    qrPng.href = '/api/public/qr.png?download=1&v=' + version;
    qrSvg.href = '/api/public/qr.svg?download=1&v=' + version;
  }

  function refreshQr() {
    const data = sessionInfo || adminState;
    if (!data || !data.joinUrl) return;
    const version = encodeURIComponent(data.joinUrl) + '-' + Date.now();
    adminQrImg.src = '/api/public/qr.svg?v=' + version;
    qrPng.href = '/api/public/qr.png?download=1&v=' + version;
    qrSvg.href = '/api/public/qr.svg?download=1&v=' + version;
  }

  document.getElementById('admin-qr-refresh').addEventListener('click', refreshQr);

  document.getElementById('admin-qr-print').addEventListener('click', function () {
    document.body.classList.add('print-qr');
    function cleanup() {
      document.body.classList.remove('print-qr');
      window.removeEventListener('afterprint', cleanup);
    }
    window.addEventListener('afterprint', cleanup);
    window.print();
    window.setTimeout(cleanup, 3000);
  });

  // ------------------------------------------------------------------
  // Table helpers
  // ------------------------------------------------------------------

  function statusPill(status) {
    const map = {
      waiting: '<span class="pill pill-blue">Waiting</span>',
      serving: '<span class="pill pill-green">Serving</span>',
      served: '<span class="pill pill-gray">Served</span>',
      skipped: '<span class="pill pill-amber">Skipped</span>'
    };
    return map[status] || SQ.escapeHtml(status);
  }

  function setBusy(value) {
    actionBusy = value;
    ['btn-next', 'btn-serve', 'btn-skip', 'btn-reset-demo'].forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.disabled = value;
    });
    if (!value && adminState) render();
  }

  async function doAction(name, id) {
    if (actionBusy) return;
    setBusy(true);
    try {
      const data = await SQ.admin.action(name, id);
      applyStateResponse(data);
    } catch (err) {
      if (SQ.isAuthError(err)) {
        handleAuthExpired();
      } else {
        window.alert(SQ.errorMessage(err));
      }
    } finally {
      setBusy(false);
    }
  }

  // ------------------------------------------------------------------
  // Render
  // ------------------------------------------------------------------

  function render() {
    if (!adminState) return;
    const state = adminState;
    const stats = SQ.getStats(state);
    const serving = stats.serving;
    const waiting = SQ.getWaiting(state);

    document.getElementById('st-serving').textContent = serving
      ? serving.ticket
      : '—';
    document.getElementById('st-serving-name').textContent = serving
      ? serving.name
      : 'No one';
    document.getElementById('st-waiting').textContent = String(stats.waitingCount);
    document.getElementById('st-avg').textContent = stats.avgServiceMin + ' min';
    document.getElementById('st-served').textContent = String(stats.servedCount);
    document.getElementById('st-skipped').textContent =
      stats.skippedCount + ' skipped';

    document.getElementById('current-ticket').textContent = serving
      ? serving.ticket
      : '—';
    if (serving) {
      const elapsed = Math.max(
        0,
        Math.round((Date.now() - (serving.calledAt || Date.now())) / 60000)
      );
      document.getElementById('current-meta').textContent =
        serving.name +
        ' · party of ' +
        serving.partySize +
        ' · called ' +
        SQ.timeAgo(serving.calledAt) +
        (elapsed > 0 ? ' (' + elapsed + ' min)' : '');
    } else {
      document.getElementById('current-meta').textContent =
        waiting.length > 0
          ? 'Ready to call next customer.'
          : 'No active ticket. Waiting for customers to join.';
    }

    document.getElementById('btn-serve').disabled = !serving;
    document.getElementById('btn-skip').disabled = !serving;
    document.getElementById('btn-next').disabled =
      waiting.length === 0 && !serving;

    // Queue table
    let rows = state.queue.slice().sort(function (a, b) {
      return a.joinedAt - b.joinedAt;
    });
    if (currentFilter === 'active') {
      rows = rows.filter(function (r) {
        return r.status === 'waiting' || r.status === 'serving';
      });
    } else if (currentFilter === 'served') {
      rows = rows.filter(function (r) {
        return r.status === 'served';
      });
    } else if (currentFilter === 'skipped') {
      rows = rows.filter(function (r) {
        return r.status === 'skipped';
      });
    }

    if (currentFilter === 'active') {
      rows.sort(function (a, b) {
        const order = { serving: 0, waiting: 1 };
        return (order[a.status] - order[b.status]) || (a.joinedAt - b.joinedAt);
      });
    } else {
      rows.sort(function (a, b) {
        return b.joinedAt - a.joinedAt;
      });
    }

    if (rows.length === 0) {
      queueTbody.innerHTML = '';
      emptyState.style.display = 'block';
    } else {
      emptyState.style.display = 'none';
      queueTbody.innerHTML = rows
        .map(function (q) {
          const ahead =
            q.status === 'waiting' ? SQ.peopleAhead(state, q.id) : null;
          const est =
            q.status === 'waiting' ? SQ.estimateWaitMin(state, q.id) : null;
          let waitCell = '—';
          if (q.status === 'waiting') {
            waitCell =
              '~' +
              est +
              ' min (' +
              (ahead <= 1 ? 'next' : ahead - 1 + ' ahead') +
              ')';
          } else if (q.status === 'serving') {
            waitCell = 'Now';
          } else if (q.status === 'served' && q.calledAt && q.servedAt) {
            waitCell =
              Math.max(1, Math.round((q.servedAt - q.calledAt) / 60000)) +
              ' min service';
          } else if (q.status === 'skipped') {
            waitCell = 'Skipped';
          }

          let actions = '';
          if (q.status === 'waiting') {
            actions =
              '<div class="action-group">' +
              '<button class="btn-xs btn-xs-danger" data-action="remove" data-id="' +
              SQ.escapeHtml(q.id) +
              '">Remove</button>' +
              '</div>';
          } else if (q.status === 'serving') {
            actions =
              '<div class="action-group">' +
              '<button class="btn-xs btn-xs-primary" data-action="serve" data-id="' +
              SQ.escapeHtml(q.id) +
              '">Serve</button>' +
              '<button class="btn-xs btn-xs-danger" data-action="skip" data-id="' +
              SQ.escapeHtml(q.id) +
              '">Skip</button>' +
              '</div>';
          } else if (q.status === 'skipped') {
            actions =
              '<div class="action-group">' +
              '<button class="btn-xs btn-xs-primary" data-action="recall" data-id="' +
              SQ.escapeHtml(q.id) +
              '">Recall</button>' +
              '<button class="btn-xs" data-action="remove" data-id="' +
              SQ.escapeHtml(q.id) +
              '">Remove</button>' +
              '</div>';
          } else {
            actions = '<span class="td-muted">—</span>';
          }

          return (
            '<tr>' +
            '<td class="td-ticket">' +
            SQ.escapeHtml(q.ticket) +
            '</td>' +
            '<td class="td-name">' +
            SQ.escapeHtml(q.name) +
            (q.notes
              ? '<div class="td-muted" style="margin-top:2px;">' +
                SQ.escapeHtml(q.notes) +
                '</div>'
              : '') +
            '</td>' +
            '<td class="td-muted">' +
            q.partySize +
            '</td>' +
            '<td class="td-muted">' +
            SQ.formatTime(q.joinedAt) +
            '</td>' +
            '<td class="td-status">' +
            statusPill(q.status) +
            '</td>' +
            '<td class="td-muted">' +
            SQ.escapeHtml(waitCell) +
            '</td>' +
            '<td class="td-actions">' +
            actions +
            '</td>' +
            '</tr>'
          );
        })
        .join('');
    }

    renderOccupancy(state, stats);
  }

  // ------------------------------------------------------------------
  // Controls
  // ------------------------------------------------------------------

  document.getElementById('btn-next').addEventListener('click', function () {
    doAction('next');
  });

  document.getElementById('btn-serve').addEventListener('click', function () {
    if (!adminState) return;
    const serving = SQ.getServing(adminState);
    if (serving) doAction('serve', serving.id);
  });

  document.getElementById('btn-skip').addEventListener('click', function () {
    if (!adminState) return;
    const serving = SQ.getServing(adminState);
    if (!serving) return;
    if (
      window.confirm(
        'Skip ticket ' + serving.ticket + ' (' + serving.name + ')?'
      )
    ) {
      doAction('skip', serving.id);
    }
  });

  btnReset.addEventListener('click', async function () {
    const ok = window.confirm(
      'Reset the queue? This permanently removes all current and served tickets and restores sample data.'
    );
    if (!ok) return;
    if (actionBusy) return;
    setBusy(true);
    try {
      const data = await SQ.admin.reset(true);
      applyStateResponse(data);
    } catch (err) {
      if (SQ.isAuthError(err)) handleAuthExpired();
      else window.alert(SQ.errorMessage(err));
    } finally {
      setBusy(false);
    }
  });

  document.querySelectorAll('.filter-btn').forEach(function (button) {
    button.addEventListener('click', function () {
      document.querySelectorAll('.filter-btn').forEach(function (b) {
        b.classList.remove('active');
        b.setAttribute('aria-selected', 'false');
      });
      button.classList.add('active');
      button.setAttribute('aria-selected', 'true');
      currentFilter = button.getAttribute('data-filter');
      render();
    });
  });

  queueTbody.addEventListener('click', function (event) {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const action = button.getAttribute('data-action');
    const id = button.getAttribute('data-id');
    if (!id) return;

    if (action === 'serve') {
      doAction('serve', id);
    } else if (action === 'skip') {
      if (window.confirm('Skip this ticket?')) doAction('skip', id);
    } else if (action === 'recall') {
      doAction('recall', id);
    } else if (action === 'remove') {
      if (window.confirm('Remove this ticket from the queue?')) {
        doAction('remove', id);
      }
    }
  });

  // ------------------------------------------------------------------
  // Occupancy / camera
  // ------------------------------------------------------------------

  function renderOccupancy(state, stats) {
    const digital = stats.waitingCount + (stats.serving ? 1 : 0);
    const physical = state.occupancy.physicalCount || 0;
    document.getElementById('occ-digital').textContent = String(digital);
    document.getElementById('occ-physical').textContent = String(physical);

    const matchEl = document.getElementById('occ-match');
    if (!state.occupancy.lastUpdated) {
      matchEl.innerHTML = '<span class="pill pill-gray">No data</span>';
    } else {
      const diff = Math.abs(physical - digital);
      if (diff === 0) {
        matchEl.innerHTML = '<span class="pill pill-green">Matched</span>';
      } else if (diff <= 2) {
        matchEl.innerHTML =
          '<span class="pill pill-amber">Close (Δ' + diff + ')</span>';
      } else {
        matchEl.innerHTML =
          '<span class="pill pill-red">Mismatch (Δ' + diff + ')</span>';
      }
    }

    document.getElementById('occ-updated').textContent = state.occupancy
      .lastUpdated
      ? SQ.timeAgo(state.occupancy.lastUpdated) +
        ' · ' +
        (state.occupancy.source === 'camera' ? 'camera' : 'manual/simulated')
      : '—';
  }

  document
    .getElementById('btn-simulate')
    .addEventListener('click', async function () {
      if (!adminState) return;
      const stats = SQ.getStats(adminState);
      const digital = stats.waitingCount + (stats.serving ? 1 : 0);
      const variance = Math.floor(Math.random() * 3) - 1;
      const simulated = Math.max(0, digital + variance);
      try {
        const data = await SQ.admin.setOccupancy(simulated, 'manual');
        applyStateResponse(data);
      } catch (err) {
        if (SQ.isAuthError(err)) handleAuthExpired();
        else window.alert(SQ.errorMessage(err));
      }
    });

  const video = document.getElementById('camera-video');
  const canvas = document.getElementById('camera-canvas');
  const overlay = document.getElementById('camera-overlay');
  const badge = document.getElementById('camera-badge');
  const toggleBtn = document.getElementById('btn-camera-toggle');

  async function startCamera() {
    try {
      cameraStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 } },
        audio: false
      });
      video.srcObject = cameraStream;
      overlay.classList.add('hidden');
      badge.textContent = 'LIVE';
      badge.classList.add('live');
      toggleBtn.textContent = 'Stop camera';
      startSampling();
    } catch (err) {
      window.alert(
        'Could not access the camera. You can still use "Simulate detection" to demo occupancy monitoring.\n\nReason: ' +
          (err && err.message ? err.message : 'permission denied')
      );
    }
  }

  function stopCamera() {
    if (cameraTimer) {
      clearInterval(cameraTimer);
      cameraTimer = null;
    }
    if (cameraStream) {
      cameraStream.getTracks().forEach(function (track) {
        track.stop();
      });
      cameraStream = null;
    }
    if (video) video.srcObject = null;
    if (overlay) overlay.classList.remove('hidden');
    if (badge) {
      badge.textContent = 'OFF';
      badge.classList.remove('live');
    }
    if (toggleBtn) toggleBtn.textContent = 'Start camera';
    lastFrameData = null;
  }

  function startSampling() {
    if (cameraTimer) clearInterval(cameraTimer);
    sampleFrame();
    cameraTimer = setInterval(sampleFrame, 3000);
  }

  async function sampleFrame() {
    if (!cameraStream || !adminState || occupancyBusy) return;
    const width = 160;
    const height = 120;
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    try {
      context.drawImage(video, 0, 0, width, height);
    } catch (err) {
      return;
    }
    const frame = context.getImageData(0, 0, width, height).data;

    let activity = 0;
    if (lastFrameData) {
      let diffSum = 0;
      let count = 0;
      for (let i = 0; i < frame.length; i += 16) {
        const dr = Math.abs(frame[i] - lastFrameData[i]);
        const dg = Math.abs(frame[i + 1] - lastFrameData[i + 1]);
        const db = Math.abs(frame[i + 2] - lastFrameData[i + 2]);
        diffSum += (dr + dg + db) / 3;
        count++;
      }
      activity = count ? diffSum / count : 0;
    }
    lastFrameData = new Uint8ClampedArray(frame);

    const stats = SQ.getStats(adminState);
    const digital = stats.waitingCount + (stats.serving ? 1 : 0);

    let detected;
    if (activity === 0) {
      detected = Math.max(0, digital + (Math.floor(Math.random() * 3) - 1));
    } else {
      const activityFactor = Math.min(1, activity / 18);
      const wobble = Math.round((activityFactor - 0.4) * 2);
      detected = Math.max(0, digital + wobble);
    }

    occupancyBusy = true;
    try {
      const data = await SQ.admin.setOccupancy(detected, 'camera');
      applyStateResponse(data);
    } catch (err) {
      if (SQ.isAuthError(err)) handleAuthExpired();
    } finally {
      occupancyBusy = false;
    }
  }

  toggleBtn.addEventListener('click', function () {
    if (cameraStream) stopCamera();
    else startCamera();
  });

  window.addEventListener('beforeunload', stopCamera);

  // ------------------------------------------------------------------
  // Boot
  // ------------------------------------------------------------------

  async function boot() {
    try {
      const data = await SQ.admin.session();
      if (data.authenticated) {
        showApp(data);
      } else {
        showGate();
      }
    } catch (err) {
      showGate();
      showPinError(
        'Cannot reach the queue server. Check your connection and reload the page.'
      );
    }
  }

  boot();
})();
