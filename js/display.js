(function () {
  'use strict';

  const SQ = window.SmartQueue;

  function render(data) {
    const serving = data.nowServing;
    const upcoming = data.nextTickets || [];

    document.getElementById('disp-now').textContent = serving
      ? serving.ticket
      : '—';
    document.getElementById('disp-now-sub').innerHTML = serving
      ? 'Ticket <strong>' +
        SQ.escapeHtml(serving.ticket) +
        '</strong>, please proceed to the counter'
      : 'Please wait for your ticket number';

    document.getElementById('disp-waiting-count').textContent =
      data.waitingCount + ' waiting';

    const list = document.getElementById('disp-list');
    if (upcoming.length === 0) {
      list.innerHTML =
        '<div class="display-list-empty">No one is waiting right now.</div>';
    } else {
      list.innerHTML = upcoming
        .slice(0, 6)
        .map(function (item, index) {
          return (
            '<div class="display-list-row">' +
            '<span class="display-list-ticket">' +
            SQ.escapeHtml(item.ticket) +
            '</span>' +
            '<span class="display-list-pos">' +
            (index === 0 ? 'Next' : 'In line') +
            '</span>' +
            '</div>'
          );
        })
        .join('');
    }

    document.getElementById('disp-stat-waiting').textContent = String(
      data.waitingCount
    );
    document.getElementById('disp-stat-avg').textContent =
      data.avgServiceMin + ' min';
    document.getElementById('disp-stat-est').textContent =
      '~' + data.estimatedWaitForNew + ' min';
  }

  async function refresh() {
    try {
      const data = await SQ.getPublicStatus();
      render(data);
    } catch (err) {
      const list = document.getElementById('disp-list');
      if (list) {
        list.innerHTML =
          '<div class="display-list-empty">Connecting to the queue…</div>';
      }
    }
  }

  SQ.poll(refresh, 5000);
})();
