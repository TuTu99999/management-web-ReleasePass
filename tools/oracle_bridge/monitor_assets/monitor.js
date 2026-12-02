'use strict';
const $ = id => document.getElementById(id);
let token = null, cursor = 0, rows = [], paused = false, polling = false, active = false, bufferInstance = null;
const message = value => { $('message').textContent = value; };
async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(token ? {Authorization: 'Bearer ' + token} : {}) };
  const response = await fetch('/apdu-monitor/' + path, {...options, headers, cache: 'no-store'});
  const result = response.status === 204 ? {} : await response.json();
  if (!response.ok) {
    if (response.status === 401) signOut();
    throw new Error(result.error?.message || result.detail?.code || 'Không đọc được monitor (' + response.status + ')');
  }
  return result;
}
function signOut() { token = null; active = false; rows = []; cursor = 0; bufferInstance = null; $('events').replaceChildren(); $('monitor').hidden = true; $('login-panel').hidden = false; }
function element(tag, text, className) { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (className) node.className = className; return node; }
function render() {
  const term = $('search').value.trim().toLowerCase();
  const displayed = rows.filter(row => [row.operation,row.ins,row.sw,row.status,row.tx,row.rx].join(' ').toLowerCase().includes(term));
  const fragment = document.createDocumentFragment();
  for (const row of displayed) {
    const card = element('article', undefined, 'exchange ' + row.level);
    const meta = element('div', undefined, 'meta');
    meta.append(element('span', row.operation, 'operation'), element('time', '#' + row.sequence + ' · ' + new Date(row.at).toLocaleTimeString('vi-VN')), element('span', row.format, 'tag'), element('span', row.duration_ms + ' ms'), element('strong', (row.sw || 'I/O') + ' · ' + row.status, 'status'));
    const body = element('div', undefined, 'body');
    body.append(element('p', `CLA=${row.cla ?? '?'} INS=${row.ins ?? '?'} P1=${row.p1 ?? '?'} P2=${row.p2 ?? '?'} Lc=${row.lc ?? '?'} Le=${row.le ?? '—'} · TX ${row.tx_bytes} byte / RX ${row.rx_bytes} byte`, 'fields'));
    for (const [direction,value,masked] of [['TX',row.tx,row.tx_redacted],['RX',row.rx,row.rx_redacted]]) {
      const line = element('div', undefined, 'line');
      line.append(element('span', direction, 'direction'), element('pre', value || '(không có phản hồi)', masked ? 'masked' : ''));
      body.append(line);
    }
    card.append(meta,body); fragment.append(card);
  }
  $('events').replaceChildren(fragment);
  $('empty').hidden = displayed.length > 0;
  $('summary').textContent = `${displayed.length} lượt đang hiển thị · Mốc mới nhất #${cursor}${paused ? ' · Đang tạm dừng' : ' · Đang theo dõi'}`;
}
async function poll() {
  if (!active || paused || polling || document.hidden) return;
  polling = true;
  try {
    const result = await api('events?after=' + cursor + '&limit=500');
    if (!active) return;
    $('provider').textContent = result.provider.provider + ' · ' + result.provider.transport;
    $('reader').textContent = result.provider.reader;
    $('connection').textContent = 'APDU thực tế tại transport · PIN được che';
    if (bufferInstance && bufferInstance !== result.instance_id) {
      bufferInstance = result.instance_id; rows = []; cursor = 0;
      message('Bridge đã khởi động lại. Đang đọc bộ đệm mới.'); render(); return;
    }
    bufferInstance = result.instance_id;
    if (result.history_lost) message('Một số lượt cũ đã rời bộ đệm 500 lượt.');
    if (result.latest_sequence < cursor) { rows = []; cursor = 0; message('Bridge đã khởi động lại. Đang đọc bộ đệm mới.'); return; }
    if (result.events.length) {
      const scroll = $('follow').checked;
      rows = rows.concat(result.events).slice(-500);
      cursor = result.events.at(-1).sequence;
      render();
      if (scroll) window.scrollTo({top:document.body.scrollHeight,behavior:'instant'});
    } else if (!rows.length) render();
  } catch (error) { message(error.message); }
  finally { polling = false; }
}
$('login-form').addEventListener('submit', async event => {
  event.preventDefault(); message('');
  const button = event.submitter; button.disabled = true;
  try {
    const password = $('password').value; $('password').value = '';
    const data = await api('login', {method:'POST',body:JSON.stringify({username:$('username').value,password})});
    token = data.token; active = true; paused = false; cursor = 0; rows = []; bufferInstance = null;
    $('pause').textContent = 'Tạm dừng hiển thị'; $('login-panel').hidden = true; $('monitor').hidden = false;
    render(); await poll();
  } catch (error) { message(error.message); }
  finally { button.disabled = false; }
});
$('pause').onclick = () => { paused = !paused; $('pause').textContent = paused ? 'Tiếp tục hiển thị' : 'Tạm dừng hiển thị'; render(); if (!paused) void poll(); };
$('clear').onclick = () => { rows = []; render(); };
$('search').oninput = render;
$('logout').onclick = async () => { try { await api('logout', {method:'POST'}); message('Đã đăng xuất.'); } catch (error) { message(error.message); } finally { signOut(); } };
$('download').onclick = () => {
  const contents = rows.map(r => `${r.at} #${r.sequence} ${r.transport} ${r.reader}\n${r.operation} (${r.duration_ms}ms)\nTX ${r.tx}\nRX ${r.rx}\nSW ${r.sw || 'I/O'} ${r.status}\n`).join('\n');
  const url = URL.createObjectURL(new Blob([contents], {type:'text/plain;charset=utf-8'}));
  const link = element('a'); link.href = url; link.download = 'releasepass-apdu-masked.txt'; link.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
};
setInterval(() => void poll(),1000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) void poll(); });
