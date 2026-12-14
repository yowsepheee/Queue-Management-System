(function () {
  'use strict';

  const SQ = window.SmartQueue;
  const root = document.getElementById('ticket-root');

  let currentId = null;
  let currentToken = null;
  let currentStatus = null;
  let lastSignature = null;
  let feedbackRating = null;
  let feedbackSubmitted = false;

  // ------------------------------------------------------------------
  // Ticket id + secret token from the URL
  // ------------------------------------------------------------------

  function routeTicket() {
    const params = new URLSearchParams(window.location.search);
    const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
    const saved = SQ.savedTicket();

    const id = params.get('id') || (saved && saved.id);
    const token = hash.get('token') || params.get('token') || (saved && saved.token);
    return { id: id, token: token };
  }

  function rememberToken() {
    if (currentId && currentToken) {
      SQ.saveTicket({ id: currentId, token: currentToken });
    }
  }

  // ------------------------------------------------------------------
  // Rendering helpers
  // ------------------------------------------------------------------

  function renderNotFound(message) {
    root.innerHTML =
      '<div class="card"><div class="not-found">' +
      '<h2>No ticket found</h2>' +
      '<p>' +
      SQ.escapeHtml(
        message ||
          "We couldn't find this ticket. If you just scanned the QR code, join the queue to get a digital ticket."
      ) +
      '</p>' +
      '<a class="btn btn-primary" href="/join">Join the queue</a>' +
      '</div></div>';
  }

  function statusBadge(status) {
    const map = {
      waiting: { label: 'Waiting in queue', cls: 'status-waiting' },
      serving: { label: "You're being served", cls: 'status-serving' },
      served: { label: 'Served', cls: 'status-served' },
      skipped: { label: 'Skipped / no-show', cls: 'status-skipped' }
    };
    const item = map[status] || { label: status, cls: 'status-waiting' };
    return (
      '<span class="ticket-status-badge ' +
      item.cls +
      '">' +
      SQ.escapeHtml(item.label) +
      '</span>'
    );
  }

  function computeView(data) {
    const entry = data.ticket;
    const ahead = data.peopleAhead;
    const serving = data.nowServing;

    let progressPct = 0;
    let progressLabel = 'In line';
    let statusMain = '';
    let statusSub = '';
    let statusClass = 'waiting';
    let nearFront = false;

    if (entry.status === 'served') {
      progressPct = 100;
      progressLabel = 'Completed';
      statusMain = 'All done';
      statusSub =
        'This ticket has been served. Thank you for using Smart Queue.';
      statusClass = '';
    } else if (entry.status === 'skipped') {
      progressPct = 0;
      progressLabel = 'Skipped';
      statusMain = 'Ticket skipped';
      statusSub =
        "This ticket was marked as skipped/no-show. If you're still here, please speak to staff or take a new ticket.";
      statusClass = '';
    } else if (entry.status === 'serving') {
      progressPct = 95;
      progressLabel = 'Now';
      statusMain = "It's your turn!";
      statusSub =
        'Please proceed to the counter now. Show this ticket number to staff: <strong>' +
        SQ.escapeHtml(entry.ticket) +
        '</strong>.';
      statusClass = 'serving';
    } else {
      const peopleAheadCount = Math.max(0, ahead - (serving ? 1 : 0));
      const queueSpan = Math.max(1, peopleAheadCount + 1);
      progressPct = Math.min(
        85,
        Math.max(8, Math.round((1 - peopleAheadCount / (queueSpan + 2)) * 80))
      );
      nearFront = ahead <= 2;
      if (ahead <= 1) {
        statusMain = "You're next!";
        statusSub = "Please stay nearby — you'll be called very soon.";
        progressPct = 85;
      } else {
        statusMain = ahead + ' people ahead of you';
        statusSub =
          'Estimated wait: about <strong>' +
          (data.estimatedWaitMin == null ? '—' : data.estimatedWaitMin) +
          ' min</strong>. This updates as the queue moves.';
      }
      statusClass = 'waiting';
    }

    return {
      entry: entry,
      statusMain: statusMain,
      statusSub: statusSub,
      statusClass: statusClass,
      progressPct: progressPct,
      progressLabel: progressLabel,
      nearFront: nearFront,
      canLeave: entry.status === 'waiting' || entry.status === 'serving'
    };
  }

  function feedbackHtml(data) {
    if (data.ticket.status !== 'served') return '';

    if (data.feedback || feedbackSubmitted) {
      const fb = data.feedback || { rating: feedbackRating, comment: '' };
      return (
        '<div class="card"><div class="card-body">' +
        '<h2 class="card-title-sm">How was your experience?</h2>' +
        '<p class="small" style="color:#16803c;font-weight:600;margin-top:10px;">Thanks for your feedback!</p>' +
        '<p class="small muted" style="margin-top:4px;">Rating: ' +
        SQ.escapeHtml(fb.rating) +
        (fb.comment ? ' · &ldquo;' + SQ.escapeHtml(fb.comment) + '&rdquo;' : '') +
        '</p>' +
        '</div></div>'
      );
    }

    return (
      '<div class="card"><div class="card-body">' +
      '<h2 class="card-title-sm">How was your experience?</h2>' +
      '<p class="small muted" style="margin-bottom:12px;line-height:1.7;">Optional feedback helps improve the service.</p>' +
      '<div id="feedback-area">' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">' +
      '<button type="button" class="btn-xs fb-rate" data-rate="good">😊 Good</button>' +
      '<button type="button" class="btn-xs fb-rate" data-rate="ok">😐 Okay</button>' +
      '<button type="button" class="btn-xs fb-rate" data-rate="poor">😕 Poor</button>' +
      '</div>' +
      '<label class="label" for="fb-comment" style="font-size:0.82rem;">Comment (optional)</label>' +
      '<input class="input" id="fb-comment" type="text" maxlength="200" placeholder="Anything we can improve?" style="margin-top:6px;margin-bottom:12px;">' +
      '<button type="button" class="btn btn-secondary btn-sm" id="fb-submit">Send feedback</button>' +
      '<p id="fb-msg" class="small muted" style="margin-top:10px;display:none;"></p>' +
      '</div>' +
      '</div></div>'
    );
  }

  function fullRender(data) {
    const view = computeView(data);
    const entry = view.entry;
    const serving = data.nowServing;
    const est = data.estimatedWaitMin;
    const joinedTime = SQ.formatTime(entry.joinedAt);

    root.innerHTML =
      '<div id="ticket-connection" class="notice-banner notice-warn" style="display:none;margin-bottom:16px;"></div>' +
      '<div class="ticket-layout">' +
      '<div class="card ticket-card">' +
      '<div class="ticket-label">Your ticket number</div>' +
      '<div class="ticket-number">' +
      SQ.escapeHtml(entry.ticket) +
      '</div>' +
      '<div class="ticket-name">' +
      SQ.escapeHtml(entry.name) +
      (entry.partySize > 1
        ? ' <span class="muted" style="font-weight:500;">(' +
          entry.partySize +
          ' people)</span>'
        : '') +
      '</div>' +
      statusBadge(entry.status) +
      '<div class="ticket-meta">' +
      '<div class="ticket-meta-row"><span class="k">Joined at</span><span class="v">' +
      joinedTime +
      '</span></div>' +
      '<div class="ticket-meta-row"><span class="k">Now serving</span><span class="v" id="ticket-now-serving">' +
      (serving ? SQ.escapeHtml(serving.ticket) : '—') +
      '</span></div>' +
      '<div class="ticket-meta-row"><span class="k">People waiting</span><span class="v" id="ticket-waiting-count">' +
      data.waitingCount +
      '</span></div>' +
      (entry.status === 'waiting'
        ? '<div class="ticket-meta-row"><span class="k">Estimated wait</span><span class="v" id="ticket-est-wait">~' +
          (est == null ? '—' : est) +
          ' min</span></div>'
        : '') +
      '</div>' +
      '<div class="ticket-actions">' +
      '<a class="btn btn-secondary btn-block" href="/display">View display board</a>' +
      '<button class="btn btn-ghost btn-block" id="leave-btn" type="button">' +
      (view.canLeave ? 'Leave queue' : 'Remove this ticket from this device') +
      '</button>' +
      '</div>' +
      '</div>' +

      '<div class="ticket-side" style="display:flex;flex-direction:column;gap:20px;">' +
      '<div class="card status-big">' +
      '<div class="status-big-label">Your status</div>' +
      '<div class="status-big-main ' +
      view.statusClass +
      '" id="ticket-status-main">' +
      view.statusMain +
      '</div>' +
      '<p class="status-big-sub" id="ticket-status-sub">' +
      view.statusSub +
      '</p>' +
      '<div class="progress-track" aria-label="Queue progress">' +
      '<div class="progress-labels"><span>Joined</span><span id="ticket-progress-label">' +
      SQ.escapeHtml(view.progressLabel) +
      '</span><span>Served</span></div>' +
      '<div class="progress-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' +
      view.progressPct +
      '">' +
      '<div class="progress-fill ' +
      (entry.status === 'serving' ? 'is-serving' : '') +
      '" id="ticket-progress-fill" style="width:' +
      view.progressPct +
      '%"></div>' +
      '</div>' +
      '</div>' +
      '</div>' +

      '<div class="card"><div class="card-body">' +
      '<h2 class="card-title-sm">What to know</h2>' +
      '<ul class="info-list">' +
      '<li><span class="li-icon" aria-hidden="true"><svg width="14" height="14" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="8" stroke="currentColor" stroke-width="1.8"/><path d="M12 8v4l2.5 2.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></span><span><strong>Live updates.</strong> Your position and wait time refresh automatically as the queue moves.</span></li>' +
      '<li><span class="li-icon" aria-hidden="true"><svg width="14" height="14" viewBox="0 0 24 24" fill="none"><path d="M12 3v2m6.36.64-1.42 1.42M21 12h-2M6.34 6.34 4.93 4.93M5 12H3m3.34 5.66-1.41 1.41M12 19v2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></span><span><strong>Smarter estimates.</strong> Wait time is based on the real average service time (currently about ' +
      data.avgServiceMin +
      ' min per customer).</span></li>' +
      '<li><span class="li-icon" aria-hidden="true"><svg width="14" height="14" viewBox="0 0 24 24" fill="none"><path d="M15 17h5l-1.4-1.4A2 2 0 0118 14.2V11a6 6 0 10-12 0v3.2a2 2 0 01-.6 1.4L4 17h5m6 0a3 3 0 01-6 0" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></span><span><strong>Be ready.</strong> When you\'re next, please return to the waiting area so you don\'t miss your turn.</span></li>' +
      '</ul>' +
      '</div></div>' +

      '<div class="notice-banner notice-info" id="near-front-notice" style="display:' +
      (view.nearFront ? 'block' : 'none') +
      '"><strong>Heads up:</strong> You\'re near the front. Please make your way back to the service area.</div>' +
      feedbackHtml(data) +
      '</div>' +
      '</div>';

    wireActions(data);
  }

  function patch(data) {
    const view = computeView(data);
    const serving = data.nowServing;

    const nowServing = document.getElementById('ticket-now-serving');
    if (nowServing) nowServing.textContent = serving ? serving.ticket : '—';

    const waitingCount = document.getElementById('ticket-waiting-count');
    if (waitingCount) waitingCount.textContent = String(data.waitingCount);

    const estWait = document.getElementById('ticket-est-wait');
    if (estWait) {
      estWait.textContent =
        '~' + (data.estimatedWaitMin == null ? '—' : data.estimatedWaitMin) + ' min';
    }

    const statusMain = document.getElementById('ticket-status-main');
    if (statusMain) statusMain.textContent = view.statusMain;

    const statusSub = document.getElementById('ticket-status-sub');
    if (statusSub) statusSub.innerHTML = view.statusSub;

    const progressLabel = document.getElementById('ticket-progress-label');
    if (progressLabel) progressLabel.textContent = view.progressLabel;

    const progressFill = document.getElementById('ticket-progress-fill');
    if (progressFill) progressFill.style.width = view.progressPct + '%';

    const progressBar = progressFill && progressFill.parentElement;
    if (progressBar) progressBar.setAttribute('aria-valuenow', String(view.progressPct));

    const nearFront = document.getElementById('near-front-notice');
    if (nearFront) nearFront.style.display = view.nearFront ? 'block' : 'none';
  }

  function setConnectionNote(message) {
    const note = document.getElementById('ticket-connection');
    if (!note) return;
    note.textContent = message || '';
    note.style.display = message ? 'block' : 'none';
  }

  // ------------------------------------------------------------------
  // Actions
  // ------------------------------------------------------------------

  function wireActions() {
    const leaveBtn = document.getElementById('leave-btn');
    if (leaveBtn) {
      leaveBtn.addEventListener('click', async function () {
        const active = currentStatus === 'waiting' || currentStatus === 'serving';
        if (active) {
          const ok = window.confirm(
            'Leave the queue? Your ticket will be removed and cannot be recovered.'
          );
          if (!ok) return;
        }
        leaveBtn.disabled = true;
        leaveBtn.textContent = 'Leaving…';
        try {
          if (active) {
            await SQ.leaveTicket(currentId, currentToken);
          } else {
            SQ.clearTicket();
          }
          window.location.href = '/join';
        } catch (err) {
          leaveBtn.disabled = false;
          leaveBtn.textContent = 'Leave queue';
          setConnectionNote(SQ.errorMessage(err));
        }
      });
    }

    const feedbackArea = document.getElementById('feedback-area');
    if (feedbackArea) {
      feedbackArea.querySelectorAll('.fb-rate').forEach(function (button) {
        button.addEventListener('click', function () {
          feedbackArea.querySelectorAll('.fb-rate').forEach(function (b) {
            b.style.background = '#fff';
            b.style.color = '';
            b.style.borderColor = 'var(--line)';
          });
          button.style.background = '#e8f1ff';
          button.style.color = '#2563eb';
          button.style.borderColor = '#b9d4fb';
          feedbackRating = button.getAttribute('data-rate');
        });
      });

      const submit = document.getElementById('fb-submit');
      const message = document.getElementById('fb-msg');
      if (submit) {
        submit.addEventListener('click', async function () {
          if (!feedbackRating) {
            message.style.display = 'block';
            message.style.color = '#c03535';
            message.textContent = 'Please choose a rating first.';
            return;
          }
          const commentInput = document.getElementById('fb-comment');
          const comment = (commentInput && commentInput.value.trim().slice(0, 200)) || '';
          submit.disabled = true;
          submit.textContent = 'Sending…';
          try {
            await SQ.sendFeedback(currentId, currentToken, feedbackRating, comment);
            feedbackSubmitted = true;
            message.style.display = 'block';
            message.style.color = '#16803c';
            message.textContent = 'Feedback saved. Thank you!';
            submit.textContent = 'Sent';
            if (commentInput) commentInput.disabled = true;
          } catch (err) {
            submit.disabled = false;
            submit.textContent = 'Send feedback';
            message.style.display = 'block';
            message.style.color = '#c03535';
            message.textContent = SQ.errorMessage(err);
          }
        });
      }
    }
  }

  // ------------------------------------------------------------------
  // Main loop
  // ------------------------------------------------------------------

  async function refresh() {
    const route = routeTicket();
    if (!route.id || !route.token) {
      renderNotFound();
      return;
    }

    if (route.id !== currentId || route.token !== currentToken) {
      currentId = route.id;
      currentToken = route.token;
      rememberToken();
    }

    let data;
    try {
      data = await SQ.getTicket(currentId, currentToken);
    } catch (err) {
      if (err && (err.status === 404 || err.code === 'not_found')) {
        renderNotFound();
        return;
      }
      setConnectionNote(
        'Connection problem — retrying. Your ticket is still safe on the server.'
      );
      return;
    }

    if (!data || !data.ticket) {
      renderNotFound();
      return;
    }

    setConnectionNote('');
    currentStatus = data.ticket.status;
    const signature = data.ticket.id + '|' + data.ticket.status;
    if (signature !== lastSignature) {
      lastSignature = signature;
      fullRender(data);
    } else {
      patch(data);
    }
  }

  SQ.poll(refresh, 5000);
})();
