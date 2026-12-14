(function () {
  'use strict';

  const SQ = window.SmartQueue;

  function render(data) {
    const serving = data.nowServing;

    document.getElementById('stat-serving').textContent = serving
      ? serving.ticket
      : '—';
    document.getElementById('stat-waiting').textContent = String(
      data.waitingCount
    );
    document.getElementById('stat-avg').textContent = data.avgServiceMin + ' min';

    document.getElementById('hero-now-serving').textContent = serving
      ? serving.ticket
      : '—';

    const list = document.getElementById('hero-queue-list');
    const upcoming = data.nextTickets || [];

    if (upcoming.length === 0 && !serving) {
      list.innerHTML =
        '<div class="preview-empty">No one in the queue right now. <a href="/join">Be the first to join</a>.</div>';
    } else if (upcoming.length === 0) {
      list.innerHTML =
        '<div class="preview-empty">No one waiting. The current customer is being served.</div>';
    } else {
      list.innerHTML = upcoming
        .map(function (item, index) {
          return (
            '<div class="preview-row">' +
            '<span class="preview-ticket">' +
            SQ.escapeHtml(item.ticket) +
            '</span>' +
            '<span class="preview-name">Ticket number</span>' +
            '<span class="preview-pos">' +
            (index === 0 ? 'Next' : 'In line') +
            '</span>' +
            '</div>'
          );
        })
        .join('');
    }

    document.getElementById('hero-wait-estimate').textContent =
      'Est. wait for new ticket: ~' + data.estimatedWaitForNew + ' min';
  }

  async function refresh() {
    try {
      const data = await SQ.getPublicStatus();
      render(data);
    } catch (err) {
      const list = document.getElementById('hero-queue-list');
      if (list) {
        list.innerHTML =
          '<div class="preview-empty">Live queue is temporarily unavailable. Please try again in a moment.</div>';
      }
    }
  }

  SQ.poll(refresh, 6000);
})();
