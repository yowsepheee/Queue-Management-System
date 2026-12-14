/**
 * Smart Queue - browser data layer.
 *
 * All queue state now lives on the server (SQLite) so that a phone scanning
 * the QR code and the staff dashboard on a computer see the same queue.
 *
 * This file keeps the same global name (window.SmartQueue) and the same
 * read-only helper functions as the original localStorage version, so the
 * existing pages keep their structure and styling.
 */
(function () {
  'use strict';

  const TICKET_KEY = 'smartqueue_ticket_v2';
  const IDEM_KEY = 'smartqueue_join_idempotency';
  const DEFAULT_AVG_SERVICE_MIN = 4;

  // ------------------------------------------------------------------
  // Errors
  // ------------------------------------------------------------------

  function ApiError(message, code, status, field) {
    this.name = 'ApiError';
    this.message = message;
    this.code = code || 'error';
    this.status = status || 0;
    this.field = field || null;
  }
  ApiError.prototype = Object.create(Error.prototype);
  ApiError.prototype.constructor = ApiError;

  // ------------------------------------------------------------------
  // HTTP
  // ------------------------------------------------------------------

  let staticWarningShown = false;

  function showStaticHostingWarning() {
    if (staticWarningShown || !document.body) return;
    staticWarningShown = true;

    const box = document.createElement('div');
    box.className = 'sq-setup-warning';
    box.setAttribute('role', 'alert');
    box.innerHTML =
      '<strong>This site is being opened as static files.</strong> ' +
      'The queue needs the Flask backend. Stop Live Server, run ' +
      '<code>python app.py</code> in the project folder, then open ' +
      '<a href="http://localhost:5000">http://localhost:5000</a>. ' +
      'See <code>README.md</code> for details.';
    document.body.appendChild(box);
  }

  function isStaticHostingError(path, status) {
    // A static file server (Live Server, npx serve, python -m http.server)
    // cannot answer API POST/GET requests. 405/501 are its usual replies.
    return path.indexOf('/api/') === 0 && (status === 405 || status === 501);
  }

  async function request(path, options) {
    const opts = Object.assign(
      { method: 'GET', credentials: 'same-origin', headers: {} },
      options || {}
    );
    opts.headers = Object.assign({ Accept: 'application/json' }, opts.headers);
    if (opts.body && typeof opts.body !== 'string') {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }

    let response;
    try {
      response = await fetch(path, opts);
    } catch (err) {
      throw new ApiError(
        'Cannot reach the queue server. Check your internet connection and try again.',
        'network_error',
        0
      );
    }

    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = null;
    }

    if (!response.ok) {
      if (isStaticHostingError(path, response.status)) {
        showStaticHostingWarning();
        throw new ApiError(
          'Static file server detected. Run python app.py and open http://localhost:5000 instead of Live Server.',
          'static_hosting',
          response.status
        );
      }
      throw new ApiError(
        (data && data.error) || 'Request failed (' + response.status + ').',
        (data && data.code) || 'http_error',
        response.status,
        data && data.field
      );
    }
    return data || {};
  }

  // ------------------------------------------------------------------
  // Ticket storage on this device (id + secret token, never the name)
  // ------------------------------------------------------------------

  function readTicket() {
    try {
      const raw = localStorage.getItem(TICKET_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed && parsed.id && parsed.token) return parsed;
    } catch (err) {}
    return null;
  }

  function saveTicket(ticket) {
    try {
      localStorage.setItem(
        TICKET_KEY,
        JSON.stringify({
          id: ticket.id,
          token: ticket.token,
          ticket: ticket.ticket || null
        })
      );
    } catch (err) {}
  }

  function clearTicket() {
    try {
      localStorage.removeItem(TICKET_KEY);
    } catch (err) {}
    try {
      localStorage.removeItem('smartqueue_my_ticket');
    } catch (err) {}
  }

  // ------------------------------------------------------------------
  // Idempotency key (prevents double tickets on double-click / retry)
  // ------------------------------------------------------------------

  function randomKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return window.crypto.randomUUID().replace(/-/g, '');
    }
    return (
      Date.now().toString(36) +
      Math.random().toString(36).slice(2) +
      Math.random().toString(36).slice(2)
    );
  }

  function idempotencyKey() {
    try {
      let key = sessionStorage.getItem(IDEM_KEY);
      if (!key) {
        key = randomKey();
        sessionStorage.setItem(IDEM_KEY, key);
      }
      return key;
    } catch (err) {
      return randomKey();
    }
  }

  function clearIdempotencyKey() {
    try {
      sessionStorage.removeItem(IDEM_KEY);
    } catch (err) {}
  }

  // ------------------------------------------------------------------
  // Public API
  // ------------------------------------------------------------------

  async function getPublicStatus() {
    return request('/api/public/status');
  }

  async function join(details) {
    const payload = {
      name: details.name,
      partySize: details.partySize,
      phone: details.phone,
      notes: details.notes
    };
    const result = await request('/api/public/join', {
      method: 'POST',
      headers: { 'Idempotency-Key': idempotencyKey() },
      body: payload
    });
    clearIdempotencyKey();
    saveTicket({ id: result.id, token: result.token, ticket: result.ticket });
    return result;
  }

  async function getTicket(id, token) {
    const saved = readTicket();
    const ticketId = id || (saved && saved.id);
    const ticketToken = token || (saved && saved.token);
    if (!ticketId || !ticketToken) return null;
    return request('/api/public/ticket/' + encodeURIComponent(ticketId), {
      headers: { 'X-Ticket-Token': ticketToken }
    });
  }

  async function leaveTicket(id, token) {
    const saved = readTicket();
    const ticketId = id || (saved && saved.id);
    const ticketToken = token || (saved && saved.token);
    if (!ticketId || !ticketToken) return null;
    const result = await request(
      '/api/public/ticket/' + encodeURIComponent(ticketId) + '/leave',
      {
        method: 'POST',
        headers: { 'X-Ticket-Token': ticketToken }
      }
    );
    clearTicket();
    return result;
  }

  async function sendFeedback(id, token, rating, comment) {
    const saved = readTicket();
    const ticketId = id || (saved && saved.id);
    const ticketToken = token || (saved && saved.token);
    if (!ticketId || !ticketToken) throw new ApiError('Ticket not found.', 'not_found', 404);
    return request(
      '/api/public/ticket/' + encodeURIComponent(ticketId) + '/feedback',
      {
        method: 'POST',
        headers: { 'X-Ticket-Token': ticketToken },
        body: { rating: rating, comment: comment }
      }
    );
  }

  // ------------------------------------------------------------------
  // Admin API
  // ------------------------------------------------------------------

  let csrfToken = '';
  let adminAuthed = false;

  function adminHeaders() {
    return csrfToken ? { 'X-CSRF-Token': csrfToken } : {};
  }

  const admin = {
    isAuthenticated: function () {
      return adminAuthed;
    },

    session: async function () {
      const data = await request('/api/admin/session');
      adminAuthed = !!data.authenticated;
      csrfToken = data.csrf || '';
      return data;
    },

    login: async function (pin) {
      const data = await request('/api/admin/login', {
        method: 'POST',
        body: { pin: pin }
      });
      adminAuthed = !!data.authenticated;
      csrfToken = data.csrf || '';
      return data;
    },

    logout: async function () {
      try {
        await request('/api/admin/logout', {
          method: 'POST',
          headers: adminHeaders()
        });
      } finally {
        adminAuthed = false;
        csrfToken = '';
      }
    },

    state: async function () {
      return request('/api/admin/state');
    },

    action: function (name, id) {
      return request('/api/admin/action/' + encodeURIComponent(name), {
        method: 'POST',
        headers: adminHeaders(),
        body: { id: id || '' }
      });
    },

    reset: function (demo) {
      return request('/api/admin/reset', {
        method: 'POST',
        headers: adminHeaders(),
        body: { demo: !!demo }
      });
    },

    setOccupancy: function (count, source) {
      return request('/api/admin/occupancy', {
        method: 'POST',
        headers: adminHeaders(),
        body: { count: count, source: source || 'manual' }
      });
    }
  };

  // ------------------------------------------------------------------
  // Read-only helpers (same behaviour as the original store.js)
  // ------------------------------------------------------------------

  function ticketLabel(num) {
    return 'Q-' + String(num);
  }

  function getWaiting(state) {
    return (state.queue || [])
      .filter(function (q) {
        return q.status === 'waiting';
      })
      .sort(function (a, b) {
        return a.joinedAt - b.joinedAt;
      });
  }

  function getServing(state) {
    return (
      (state.queue || []).find(function (q) {
        return q.id === state.currentlyServing && q.status === 'serving';
      }) || null
    );
  }

  function getEntry(state, id) {
    return (
      (state.queue || []).find(function (q) {
        return q.id === id;
      }) || null
    );
  }

  function getPosition(state, id) {
    const waiting = getWaiting(state);
    const index = waiting.findIndex(function (q) {
      return q.id === id;
    });
    return index === -1 ? null : index + 1;
  }

  function peopleAhead(state, id) {
    const entry = getEntry(state, id);
    if (!entry) return null;
    if (entry.status === 'serving') return 0;
    if (entry.status !== 'waiting') return 0;
    const position = getPosition(state, id);
    if (position === null) return null;
    const serving = getServing(state);
    return (serving ? 1 : 0) + (position - 1);
  }

  function estimateWaitMin(state, id) {
    const ahead = peopleAhead(state, id);
    if (ahead === null) return null;
    const avg = state.avgServiceMin || DEFAULT_AVG_SERVICE_MIN;
    const serving = getServing(state);
    let wait = 0;
    if (serving) {
      const elapsed = (Date.now() - (serving.calledAt || Date.now())) / 60000;
      const remaining = Math.max(0.5, avg - elapsed);
      if (ahead === 0) return Math.max(1, Math.round(remaining));
      wait += remaining + (ahead - 1) * avg;
    } else {
      wait = ahead * avg;
    }
    return Math.max(1, Math.round(wait));
  }

  function getStats(state) {
    const waiting = getWaiting(state);
    const serving = getServing(state);
    return {
      waitingCount: waiting.length,
      serving: serving,
      servedCount: (state.queue || []).filter(function (q) {
        return q.status === 'served';
      }).length,
      skippedCount: (state.queue || []).filter(function (q) {
        return q.status === 'skipped';
      }).length,
      avgServiceMin: state.avgServiceMin || DEFAULT_AVG_SERVICE_MIN,
      totalToday: (state.queue || []).length,
      occupancy: state.occupancy || { physicalCount: 0, lastUpdated: null, source: 'manual' }
    };
  }

  function formatTime(ts) {
    if (!ts) return '—';
    return new Date(ts).toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit'
    });
  }

  function timeAgo(ts) {
    if (!ts) return '—';
    const diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diff < 60) return 'just now';
    const minutes = Math.floor(diff / 60);
    if (minutes < 60) return minutes + ' min ago';
    const hours = Math.floor(minutes / 60);
    return hours + 'h ' + (minutes % 60) + 'm ago';
  }

  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function errorMessage(err) {
    if (err && err.message) return err.message;
    return 'Something went wrong. Please try again.';
  }

  function isAuthError(err) {
    return !!err && (err.status === 401 || err.code === 'not_authenticated' || err.code === 'invalid_csrf');
  }

  /**
   * Run an async render function immediately, then on an interval, but only
   * while the tab is visible. Returns a stop() function.
   */
  function poll(render, intervalMs) {
    let stopped = false;
    let timer = null;
    let running = false;

    async function tick() {
      if (stopped || running) return;
      if (document.hidden) return;
      running = true;
      try {
        await render();
      } catch (err) {
        if (window.console && window.console.error) {
          window.console.error('Smart Queue refresh failed', err);
        }
      } finally {
        running = false;
      }
    }

    function start() {
      if (timer) clearInterval(timer);
      timer = setInterval(tick, intervalMs);
    }

    start();
    tick();

    function onVisible() {
      if (!document.hidden) tick();
    }
    document.addEventListener('visibilitychange', onVisible);

    return function stop() {
      stopped = true;
      if (timer) clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }

  // ------------------------------------------------------------------
  // Public surface
  // ------------------------------------------------------------------

  window.SmartQueue = {
    ApiError: ApiError,

    // public
    getPublicStatus: getPublicStatus,
    join: join,
    getTicket: getTicket,
    leaveTicket: leaveTicket,
    sendFeedback: sendFeedback,
    qrUrl: function (kind) {
      const suffix = kind === 'png' ? 'png' : 'svg';
      return '/api/public/qr.' + suffix + '?v=' + Date.now();
    },

    // this device's ticket
    savedTicket: readTicket,
    saveTicket: saveTicket,
    clearTicket: clearTicket,

    // admin
    admin: admin,

    // state helpers
    ticketLabel: ticketLabel,
    getWaiting: getWaiting,
    getServing: getServing,
    getEntry: getEntry,
    getPosition: getPosition,
    peopleAhead: peopleAhead,
    estimateWaitMin: estimateWaitMin,
    getStats: getStats,
    formatTime: formatTime,
    timeAgo: timeAgo,
    escapeHtml: escapeHtml,
    errorMessage: errorMessage,
    isAuthError: isAuthError,
    poll: poll
  };
})();
