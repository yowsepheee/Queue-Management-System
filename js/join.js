(function () {
  'use strict';

  const SQ = window.SmartQueue;

  const form = document.getElementById('join-form');
  const nameInput = document.getElementById('name');
  const errName = document.getElementById('err-name');
  const errForm = document.getElementById('err-form');
  const joinBtn = document.getElementById('join-btn');
  const existingBox = document.getElementById('join-existing');
  const note = document.getElementById('join-note');
  const statusFields = {
    nowServing: document.getElementById('join-now-serving'),
    waiting: document.getElementById('join-waiting'),
    estWait: document.getElementById('join-est-wait')
  };

  let submitting = false;
  let queueFull = false;
  const defaultButtonText = joinBtn ? joinBtn.textContent : 'Join Queue';

  // ------------------------------------------------------------------
  // Existing ticket on this device
  // ------------------------------------------------------------------

  function renderExistingTicket() {
    const saved = SQ.savedTicket();
    if (!saved || !existingBox) return;
    existingBox.style.display = 'block';
    existingBox.innerHTML =
      '<strong>You already joined on this phone.</strong> ' +
      '<a class="inline-link" href="/ticket?id=' +
      encodeURIComponent(saved.id) +
      '#token=' +
      encodeURIComponent(saved.token) +
      '">View my ticket' +
      (saved.ticket ? ' (' + SQ.escapeHtml(saved.ticket) + ')' : '') +
      '</a>. Joining again will create a second ticket.';
  }

  // ------------------------------------------------------------------
  // Live status
  // ------------------------------------------------------------------

  function setText(el, value) {
    if (el) el.textContent = value;
  }

  function renderStatusData(data) {
    const serving = data.nowServing;
    setText(statusFields.nowServing, serving ? serving.ticket : '—');
    setText(statusFields.waiting, String(data.waitingCount));
    setText(statusFields.estWait, '~' + data.estimatedWaitForNew + ' min');

    queueFull = !!data.queueFull;
    if (queueFull) {
      joinBtn.disabled = true;
      joinBtn.textContent = 'Queue is full';
      setText(note, 'The queue is temporarily full. Please try again in a few minutes.');
    } else if (!submitting) {
      joinBtn.disabled = false;
      joinBtn.textContent = defaultButtonText;
    }

    if (data.isLocalhost) {
      setText(
        note,
        'Development mode: this link points to localhost, which only works on this computer. ' +
          'Deploy the app (see DEPLOYMENT.md) and set APP_BASE_URL to create a QR code that phones can use.'
      );
    } else {
      setText(
        note,
        'Average service time is ' +
          data.avgServiceMin +
          ' min. Your estimate updates live as the queue moves.'
      );
    }
  }

  async function renderStatus() {
    try {
      const data = await SQ.getPublicStatus();
      renderStatusData(data);
      renderQr(data);
    } catch (err) {
      setText(note, 'Cannot reach the queue server right now. Retrying…');
    }
  }

  // ------------------------------------------------------------------
  // QR code
  // ------------------------------------------------------------------

  let qrRendered = false;

  function renderQr(data) {
    if (qrRendered) return;
    const img = document.getElementById('join-qr-img');
    const text = document.getElementById('join-link-text');
    if (!img || !text) return;

    const url = data.joinUrl;
    text.textContent = url;
    img.src = SQ.qrUrl('svg');
    img.alt = 'QR code linking to ' + url;
    img.style.display = 'block';
    qrRendered = true;
  }

  // ------------------------------------------------------------------
  // Validation and submit
  // ------------------------------------------------------------------

  function showError(message) {
    if (errForm) {
      errForm.textContent = message || '';
      errForm.classList.toggle('visible', !!message);
    }
  }

  function showNameError(message) {
    if (!errName) return;
    errName.textContent = message || '';
    errName.classList.toggle('visible', !!message);
    nameInput.classList.toggle('input-error', !!message);
  }

  function setSubmitting(value) {
    submitting = value;
    joinBtn.disabled = value || queueFull;
    joinBtn.textContent = value ? 'Joining…' : defaultButtonText;
    joinBtn.setAttribute('aria-busy', value ? 'true' : 'false');
  }

  nameInput.addEventListener('input', function () {
    showNameError('');
    showError('');
  });

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    if (submitting) return;

    const name = nameInput.value.trim().replace(/\s+/g, ' ');
    if (!name) {
      showNameError('Please enter your name so staff can call your ticket.');
      nameInput.focus();
      return;
    }
    if (name.length < 2) {
      showNameError('Please enter a name with at least 2 characters.');
      nameInput.focus();
      return;
    }
    showNameError('');
    showError('');

    const partySize = parseInt(document.getElementById('partySize').value, 10) || 1;
    const phone = document.getElementById('phone').value.trim();
    const notes = document.getElementById('notes').value.trim();

    setSubmitting(true);
    try {
      const result = await SQ.join({
        name: name,
        partySize: partySize,
        phone: phone,
        notes: notes
      });

      // The secret token is sent in the URL fragment, which is never
      // transmitted to the server or written to access logs.
      window.location.href =
        '/ticket?id=' +
        encodeURIComponent(result.id) +
        '#token=' +
        encodeURIComponent(result.token);
    } catch (err) {
      if (err && err.field === 'name') {
        showNameError(SQ.errorMessage(err));
        nameInput.focus();
      } else {
        showError(SQ.errorMessage(err));
      }
      // Keep the same idempotency key: if the request actually reached the
      // server, a retry returns the original ticket instead of a duplicate.
      setSubmitting(false);
    }
  });

  // ------------------------------------------------------------------
  // Start
  // ------------------------------------------------------------------

  renderExistingTicket();
  SQ.poll(renderStatus, 10000);
})();
