"""Responsive web dashboard served at ``/`` by the MediaVault server."""

from __future__ import annotations

DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MediaVault Dashboard</title>
<style>
:root { --bg:#f5f7fb; --card:#fff; --text:#172033; --muted:#5d6879; --line:#dde3ee; --accent:#3557d6; --ok:#1a7f4b; --bad:#b3261e; }
@media (prefers-color-scheme: dark) { :root { --bg:#0f1420; --card:#171e2e; --text:#e7edf8; --muted:#9aa8c0; --line:#2a3549; --accent:#7d9bff; --ok:#59d18c; --bad:#ff7b72; } }
* { box-sizing: border-box; }
body { margin:0; font-family: system-ui, -apple-system, "Segoe UI", Tahoma, sans-serif; background:var(--bg); color:var(--text); }
header { display:flex; flex-wrap:wrap; gap:.5rem; align-items:center; padding:.75rem 1rem; background:var(--card); border-bottom:1px solid var(--line); position:sticky; top:0; z-index:5; }
header h1 { font-size:1.1rem; margin:0 .8rem 0 0; }
nav { display:flex; flex-wrap:wrap; gap:.25rem; flex:1; }
nav button { background:none; border:1px solid transparent; color:var(--text); padding:.45rem .7rem; border-radius:8px; cursor:pointer; font-size:.9rem; }
nav button.active { border-color:var(--accent); color:var(--accent); }
main { max-width:1200px; margin:0 auto; padding:1rem; }
section.page { display:none; }
section.page.active { display:block; }
.card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:1rem; margin-bottom:1rem; }
h2 { margin:.1rem 0 .8rem; font-size:1rem; }
h3 { margin:.8rem 0 .4rem; font-size:.95rem; }
.grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:.75rem; }
.stat { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:.75rem; }
.stat b { display:block; font-size:1.35rem; }
.stat span { color:var(--muted); font-size:.8rem; }
label { display:block; margin:.4rem 0 .15rem; font-size:.82rem; color:var(--muted); }
input, select, textarea { width:100%; padding:.5rem; border:1px solid var(--line); border-radius:8px; background:var(--bg); color:var(--text); font:inherit; }
textarea { min-height:90px; font-family: ui-monospace, monospace; font-size:.82rem; }
button.primary, button.secondary, button.danger { padding:.5rem .9rem; border-radius:8px; border:1px solid var(--line); cursor:pointer; margin:.25rem .25rem .25rem 0; font:inherit; }
button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
button.secondary { background:var(--card); color:var(--text); }
button.danger { background:var(--card); color:var(--bad); border-color:var(--bad); }
.row { display:flex; flex-wrap:wrap; gap:.5rem; align-items:end; }
.row > div { flex:1 1 160px; min-width:0; }
table { width:100%; border-collapse:collapse; font-size:.85rem; }
th, td { text-align:left; padding:.4rem .45rem; border-bottom:1px solid var(--line); vertical-align:top; word-break:break-word; }
th { color:var(--muted); font-weight:600; }
.table-wrap { overflow-x:auto; }
.bar { height:.55rem; background:var(--line); border-radius:99px; overflow:hidden; }
.bar > i { display:block; height:100%; background:var(--accent); }
.chart { display:flex; align-items:end; gap:2px; height:90px; margin-top:.5rem; }
.chart > div { flex:1; background:var(--accent); min-height:1px; border-radius:2px 2px 0 0; opacity:.75; }
.badge { display:inline-block; padding:.1rem .45rem; border-radius:99px; border:1px solid var(--line); font-size:.72rem; }
.ok { color:var(--ok); } .bad { color:var(--bad); }
.muted { color:var(--muted); font-size:.82rem; }
.libgrid { display:grid; grid-template-columns:repeat(auto-fill, minmax(230px, 1fr)); gap:.75rem; }
.libitem { border:1px solid var(--line); border-radius:10px; overflow:hidden; background:var(--card); }
.libitem img { width:100%; height:130px; object-fit:cover; background:#0002; display:block; }
.libitem .body { padding:.6rem; font-size:.82rem; }
.libitem .name { font-weight:600; overflow-wrap:anywhere; }
.msg { position:fixed; right:1rem; bottom:1rem; padding:.6rem .9rem; border-radius:8px; background:var(--card); border:1px solid var(--line); max-width:340px; display:none; z-index:20; font-size:.85rem; }
#login { max-width:420px; margin:3rem auto; }
@media (max-width:600px) { header h1 { width:100%; } main { padding:.6rem; } .row > div { flex-basis:100%; } }
</style>
</head>
<body>
<header>
  <h1>MediaVault <span class="muted" style="font-weight:400">by MrAmirRezaie &middot; <a href="https://github.com/MrAmirR3zaie" target="_blank" rel="noopener">GitHub</a></span></h1>
  <nav id="nav">
    <button data-page="dashboard" class="active">Dashboard</button>
    <button data-page="downloads">Downloads</button>
    <button data-page="library">Library</button>
    <button data-page="history">History</button>
    <button data-page="settings">Settings</button>
    <button data-page="users">Users</button>
    <button data-page="devices">Devices</button>
    <button data-page="backups">Backups</button>
    <button data-page="workers">Workers</button>
    <button id="logout" class="secondary">Logout</button>
  </nav>
</header>
<main>
  <div id="login" class="card">
    <h2>Sign in</h2>
    <p class="muted" id="login-hint">Use your MediaVault account, a device token or the legacy API key.</p>
    <label for="username">Username</label>
    <input id="username" autocomplete="username">
    <label for="password">Password</label>
    <input id="password" type="password" autocomplete="current-password">
    <button class="primary" id="login-btn">Sign in</button>
    <details style="margin-top:.8rem"><summary class="muted">Use an API key or device token</summary>
      <label for="apikey">Token</label>
      <input id="apikey" placeholder="mvd_... or MVD_API_KEY">
      <button class="secondary" id="key-btn">Use token</button>
    </details>
    <p id="login-msg" class="bad"></p>
  </div>

  <section class="page active" id="page-dashboard">
    <div class="card"><h2>Overview</h2><div class="grid" id="stats"></div></div>
    <div class="card"><h2>Daily downloads (last 30 days)</h2><div class="chart" id="chart"></div><div class="muted" id="chart-note"></div>
      <p><a id="export-csv" href="#" target="_blank">Export daily CSV</a> &middot; <a id="export-json" href="#" target="_blank">Export daily JSON</a></p></div>
    <div class="card"><h2>Live progress (WebSocket)</h2><div id="progress" class="muted">No active downloads.</div></div>
    <div class="card"><h2>Top errors</h2><div class="table-wrap"><table id="errors"></table></div></div>
  </section>

  <section class="page" id="page-downloads">
    <div class="card"><h2>Add download</h2>
      <div class="row">
        <div><label for="dl-url">URL</label><input id="dl-url" placeholder="https://..."></div>
        <div><label for="dl-type">Type</label><select id="dl-type"><option>video</option><option>music</option><option>audio</option><option>playlist</option><option>subtitles</option></select></div>
        <div><label for="dl-quality">Quality</label><select id="dl-quality"><option>best</option><option>balanced</option><option>fast</option><option>low_storage</option><option>mobile</option><option>audio_only</option></select></div>
        <div><label for="dl-prio">Priority</label><input id="dl-prio" type="number" value="0"></div>
      </div>
      <button class="primary" id="add-btn">Add to queue</button>
      <button class="secondary" id="run-btn">Run queue</button>
      <button class="secondary" id="retry-btn">Retry failed</button>
      <button class="secondary" id="clear-btn">Clear finished</button>
      <button class="danger" id="pause-all">Pause all</button>
      <button class="secondary" id="resume-all">Resume all</button>
      <p id="dl-msg" class="muted"></p>
    </div>
    <div class="card"><h2>Queue</h2><div class="table-wrap"><table id="queue"></table></div></div>
  </section>

  <section class="page" id="page-library">
    <div class="card"><h2>Media library</h2>
      <div class="row">
        <div><label for="lib-q">Search</label><input id="lib-q" placeholder="Name or path"></div>
        <div><label for="lib-fmt">Format</label><select id="lib-fmt"><option value="">All</option></select></div>
        <div><label for="lib-src">Source</label><select id="lib-src"><option value="">All</option></select></div>
        <div><label for="lib-sort">Sort</label><select id="lib-sort"><option value="date">Date</option><option value="name">Name</option><option value="size">Size</option><option value="duration">Duration</option></select></div>
      </div>
      <button class="primary" id="lib-search">Search</button>
      <button class="secondary" id="lib-scan">Scan folder</button>
      <button class="secondary" id="lib-refresh">Refresh</button>
      <button class="secondary" id="lib-view">Grid / List</button>
      <p id="lib-msg" class="muted"></p>
    </div>
    <div id="lib-results" class="libgrid"></div>
  </section>

  <section class="page" id="page-history">
    <div class="card"><h2>Download history</h2><div class="table-wrap"><table id="history"></table></div></div>
    <div class="card"><h2>Conversion history</h2><div class="table-wrap"><table id="conv-history"></table></div></div>
    <div class="card"><h2>Audit log</h2><div class="table-wrap"><table id="audit"></table></div></div>
  </section>

  <section class="page" id="page-settings">
    <div class="card"><h2>Settings</h2>
      <label for="cfg">Settings JSON</label><textarea id="cfg" rows="16"></textarea>
      <button class="primary" id="cfg-save">Save settings</button>
      <button class="secondary" id="cfg-reload">Reload</button>
      <p id="cfg-msg" class="muted"></p>
    </div>
    <div class="card"><h2>Schedule</h2>
      <label for="sched">Windows, for example: mon,tue,wed,thu,fri,sat,sun 02:00-06:00</label>
      <input id="sched" placeholder="02:00-06:00">
      <label for="sched-tz">Time zone (optional)</label><input id="sched-tz" placeholder="Asia/Tehran">
      <button class="secondary" id="sched-save">Save schedule</button>
      <p id="sched-msg" class="muted"></p>
    </div>
  </section>

  <section class="page" id="page-users">
    <div class="card"><h2>Create user</h2>
      <div class="row">
        <div><label for="u-name">Username</label><input id="u-name"></div>
        <div><label for="u-pass">Password (8+ characters)</label><input id="u-pass" type="password"></div>
        <div><label for="u-role">Role</label><select id="u-role"><option value="user">Standard user</option><option value="admin">Administrator</option><option value="readonly">Read only</option></select></div>
      </div>
      <button class="primary" id="u-create">Create user</button>
      <p id="u-msg" class="muted"></p>
    </div>
    <div class="card"><h2>Users</h2><div class="table-wrap"><table id="users"></table></div></div>
    <div class="card"><h2>API tokens</h2>
      <div class="row"><div><label for="t-name">Token name</label><input id="t-name"></div></div>
      <button class="secondary" id="t-create">Create token</button>
      <p id="t-msg" class="muted"></p>
      <div class="table-wrap"><table id="tokens"></table></div>
    </div>
  </section>

  <section class="page" id="page-devices">
    <div class="card"><h2>Remote download devices</h2>
      <p class="muted">A device token can add links to the queue and watch progress. It cannot change settings or users. Private and local network URLs are blocked for device tokens.</p>
      <div class="row"><div><label for="d-name">Device name</label><input id="d-name" placeholder="My phone"></div></div>
      <button class="primary" id="d-create">Create device token</button>
      <p id="d-msg" class="muted"></p>
      <div class="table-wrap"><table id="devices"></table></div>
    </div>
  </section>

  <section class="page" id="page-backups">
    <div class="card"><h2>Backups</h2>
      <button class="primary" id="b-create">Create backup</button>
      <button class="secondary" id="b-prune">Prune old backups</button>
      <p id="b-msg" class="muted"></p>
      <div class="table-wrap"><table id="backups"></table></div>
    </div>
  </section>

  <section class="page" id="page-workers">
    <div class="card"><h2>Workers</h2>
      <div class="row"><div><label for="w-name">Worker name</label><input id="w-name" placeholder="laptop-2"></div><div><label for="w-url">Worker URL (optional)</label><input id="w-url"></div></div>
      <button class="primary" id="w-create">Register worker</button>
      <p id="w-msg" class="muted"></p>
      <div class="table-wrap"><table id="workers"></table></div>
      <h3>Submit worker job</h3>
      <div class="row"><div><label for="wj-url">URL</label><input id="wj-url"></div><div><label for="wj-type">Type</label><select id="wj-type"><option>video</option><option>music</option><option>audio</option></select></div></div>
      <button class="secondary" id="wj-add">Submit</button>
      <div class="table-wrap"><table id="worker-jobs"></table></div>
    </div>
  </section>
</main>
<div id="msg" class="msg"></div>
<script>
const $ = (id) => document.getElementById(id);
let token = localStorage.getItem('mvd_token') || '';
let authRequired = true;
let dv = 'grid';

function notify(text, bad) {
  const box = $('msg');
  box.textContent = text;
  box.style.borderColor = bad ? 'var(--bad)' : 'var(--line)';
  box.style.display = 'block';
  setTimeout(() => { box.style.display = 'none'; }, 4500);
}
function headers(extra) {
  const h = Object.assign({'Content-Type': 'application/json'}, extra || {});
  if (token) h['Authorization'] = 'Bearer ' + token;
  return h;
}
async function api(path, body, method) {
  const options = {headers: headers(), method: method || (body === undefined ? 'GET' : 'POST')};
  if (body !== undefined) options.body = JSON.stringify(body);
  const res = await fetch(path, options);
  let data = {};
  try { data = await res.json(); } catch (e) { data = {ok: false, error: 'Bad response'}; }
  if (res.status === 401) showLogin();
  if (!res.ok && data.error) data.ok = false;
  return data;
}
function showLogin() { $('login').style.display = 'block'; $('nav').style.opacity = '.4'; }
function hideLogin() { $('login').style.display = 'none'; $('nav').style.opacity = '1'; }
function esc(value) {
  return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function bytes(n) {
  n = Number(n || 0);
  const units = ['B','KB','MB','GB','TB']; let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return n.toFixed(i ? 1 : 0) + ' ' + units[i];
}
function table(el, columns, rows) {
  let html = '<tr>' + columns.map(c => '<th>' + esc(c[0]) + '</th>').join('') + '</tr>';
  for (const row of rows) html += '<tr>' + columns.map(c => '<td>' + (c[1] ? c[1](row) : esc(row[c[2]])) + '</td>').join('') + '</tr>';
  if (!rows.length) html += '<tr><td colspan="' + columns.length + '" class="muted">Nothing here yet.</td></tr>';
  el.innerHTML = html;
}

async function loadDashboard() {
  const s = await api('/api/analytics/summary');
  if (s.ok === false) return;
  const cards = [
    ['Downloads', s.downloads_total], ['Successful', s.downloads_ok], ['Failed', s.downloads_failed],
    ['Active', s.active_downloads], ['Queued', s.queue_pending], ['Downloaded', bytes(s.bandwidth_bytes)],
    ['Library files', s.media_files], ['Library size', bytes(s.media_bytes)], ['Conversions', s.conversions_total],
  ];
  if (s.disk && s.disk.free !== undefined) cards.push(['Disk free', bytes(s.disk.free)]);
  $('stats').innerHTML = cards.map(c => '<div class="stat"><b>' + esc(c[1]) + '</b><span>' + esc(c[0]) + '</span></div>').join('');
  const daily = await api('/api/analytics/daily?days=30');
  if (Array.isArray(daily)) {
    const max = Math.max(1, ...daily.map(d => d.downloads || 0));
    $('chart').innerHTML = daily.map(d => '<div title="' + esc(d.date) + ': ' + esc(d.downloads) + '"></div>').join('');
    [...$('chart').children].forEach((el, i) => { el.style.height = Math.max(2, (daily[i].downloads || 0) * 100 / max) + '%'; });
    const total = daily.reduce((a, d) => a + (d.downloads || 0), 0);
    $('chart-note').textContent = total + ' downloads in 30 days. Bars show daily count.';
  }
  const errors = await api('/api/analytics/errors?limit=8');
  table($('errors'), [['Error', null, 'error'], ['Count', null, 'count']], Array.isArray(errors) ? errors : []);
  const link = (fmt) => '/api/analytics/export?report=daily&format=' + fmt + '&days=30&token=' + encodeURIComponent(token);
  $('export-csv').href = link('csv'); $('export-json').href = link('json');
}

async function loadProgress() {
  const data = await api('/api/progress');
  const files = data.files || {};
  const keys = Object.keys(files);
  if (!keys.length) { $('progress').innerHTML = '<span class="muted">No active downloads.</span>'; return; }
  $('progress').innerHTML = keys.map(k => {
    const f = files[k];
    const total = f.total_bytes || f.total_bytes_estimate || 0;
    const pct = total ? Math.min(100, (f.downloaded_bytes || 0) * 100 / total) : 0;
    return '<div style="margin:.4rem 0"><div class="muted">' + esc(f.filename || k) + ' &middot; ' + pct.toFixed(1) + '%</div><div class="bar"><i style="width:' + pct + '%"></i></div></div>';
  }).join('');
}

async function loadQueue() {
  const data = await api('/api/queue?limit=200');
  const rows = data.items || [];
  table($('queue'), [
    ['URL', null, 'url'], ['Status', r => '<span class="badge">' + esc(r.status) + '</span>'],
    ['Priority', null, 'priority'], ['Scheduled', null, 'scheduled_for'], ['Tries', null, 'attempts'],
    ['Error', null, 'error'],
    ['', r => '<button class="danger" onclick="queueDelete(\'' + esc(r.id) + '\')">Remove</button>'],
  ], rows);
}
async function addDownload() {
  const data = await api('/api/queue/add', {url: $('dl-url').value.trim(), media_type: $('dl-type').value, quality: $('dl-quality').value, priority: Number($('dl-prio').value || 0)});
  $('dl-msg').textContent = data.ok === false ? (data.error || 'Failed') : 'Added to queue.';
  if (data.ok !== false) $('dl-url').value = '';
  loadQueue();
}
async function queueDelete(id) { await api('/api/queue/' + encodeURIComponent(id), undefined, 'DELETE'); loadQueue(); }
async function control(action) {
  const path = action === 'pause' || action === 'resume' ? '/api/download/' + action : '/api/queue/' + action;
  const data = await api(path, {});
  $('dl-msg').textContent = data.ok === false ? (data.error || 'Failed') : 'Done: ' + action;
  loadQueue();
}

async function loadLibrary() {
  const params = new URLSearchParams({limit: '200', sort: $('lib-sort').value});
  if ($('lib-q').value.trim()) params.set('query', $('lib-q').value.trim());
  if ($('lib-fmt').value) params.set('fmt', $('lib-fmt').value);
  if ($('lib-src').value) params.set('source', $('lib-src').value);
  const data = await api('/api/library?' + params.toString());
  if (data.ok === false) { $('lib-msg').textContent = data.error || 'Could not load library'; return; }
  $('lib-msg').textContent = (data.total || 0) + ' item(s). ' + bytes((data.stats || {}).total_size || 0) + ' on disk.';
  for (const key of ['fmt', 'source']) {
    const select = key === 'fmt' ? $('lib-fmt') : $('lib-src');
    const values = (data.facets || {})[key === 'fmt' ? 'formats' : 'sources'] || [];
    const current = select.value;
    select.innerHTML = '<option value="">All</option>' + values.map(v => '<option' + (v === current ? ' selected' : '') + '>' + esc(v) + '</option>').join('');
  }
  const items = data.items || [];
  if (dv === 'grid') {
    $('lib-results').className = 'libgrid';
    $('lib-results').innerHTML = items.map(item => {
      const img = item.thumbnail ? '/api/library/' + item.id + '/thumbnail?token=' + encodeURIComponent(token) : '';
      return '<div class="libitem">' + (img ? '<img loading="lazy" src="' + img + '" alt="">' : '') +
        '<div class="body"><div class="name">' + esc(item.name) + '</div>' +
        '<div class="muted">' + esc(item.fmt || '') + (item.width ? ' &middot; ' + item.width + 'x' + item.height : '') +
        (item.duration ? ' &middot; ' + Math.round(item.duration) + 's' : '') + ' &middot; ' + bytes(item.size) + '</div>' +
        '<div class="muted">' + esc(item.source || 'local') + (item.status === 'missing' ? ' &middot; <span class="bad">missing</span>' : '') + '</div>' +
        '<button class="secondary" onclick="openItem(' + item.id + ')">Open</button>' +
        '<button class="secondary" onclick="renameItem(' + item.id + ',\'' + esc(item.name).replace(/'/g, '') + '\')">Rename</button>' +
        '<button class="danger" onclick="deleteItem(' + item.id + ')">Delete</button></div></div>';
    }).join('');
    if (!items.length) $('lib-results').innerHTML = '<p class="muted">No media files yet. Press "Scan folder" to add files.</p>';
  } else {
    $('lib-results').className = '';
    $('lib-results').innerHTML = '<div class="card table-wrap"><table id="lib-table"></table></div>';
    table($('lib-table'), [
      ['Name', null, 'name'], ['Format', null, 'fmt'], ['Size', r => bytes(r.size)],
      ['Duration', r => r.duration ? Math.round(r.duration) + 's' : ''], ['Source', null, 'source'],
      ['Date', null, 'downloaded_at'], ['Status', null, 'status'],
      ['', r => '<button class="secondary" onclick="openItem(' + r.id + ')">Open</button> <button class="secondary" onclick="renameItem(' + r.id + ')">Rename</button> <button class="danger" onclick="deleteItem(' + r.id + ')">Delete</button>'],
    ], items);
  }
}
function openItem(id) { window.open('/api/library/' + id + '/file?token=' + encodeURIComponent(token), '_blank'); }
async function renameItem(id) {
  const name = prompt('New file name:');
  if (!name) return;
  const data = await api('/api/library/' + id + '/rename', {name: name});
  notify(data.ok === false ? (data.error || 'Rename failed') : 'Renamed', data.ok === false);
  loadLibrary();
}
async function deleteItem(id) {
  if (!confirm('Delete this file from disk? This cannot be undone.')) return;
  const data = await api('/api/library/' + id + '?confirm=1', undefined, 'DELETE');
  notify(data.ok === false ? (data.error || 'Delete failed') : 'Deleted', data.ok === false);
  loadLibrary();
}
async function scanLibrary() {
  $('lib-msg').textContent = 'Scanning...';
  const data = await api('/api/library/scan', {thumbnails: false});
  $('lib-msg').textContent = data.ok === false ? (data.error || 'Scan failed') : ('Added ' + data.added + ', updated ' + data.updated + ', missing ' + data.missing + '.');
  loadLibrary();
}

async function loadHistory() {
  const data = await api('/api/history?limit=100');
  table($('history'), [
    ['Time', null, 'timestamp'], ['State', r => '<span class="' + (r.ok ? 'ok' : 'bad') + '">' + (r.ok ? 'OK' : 'FAILED') + '</span>'],
    ['Title / URL', r => esc(r.title || r.url)], ['Path / Error', r => esc(r.path || r.error)],
  ], data.items || []);
  const conv = await api('/api/conversions/jobs?limit=100');
  table($('conv-history'), [
    ['Created', null, 'created_at'], ['Source', null, 'source'], ['Preset', null, 'preset'],
    ['Status', null, 'status'], ['Output / Error', r => esc(r.output || r.error)],
  ], conv.items || []);
  const audit = await api('/api/audit?limit=100');
  table($('audit'), [
    ['Time', null, 'created_at'], ['User', null, 'username'], ['Action', null, 'action'],
    ['Target', null, 'target'], ['IP', null, 'ip'], ['Detail', null, 'detail'],
  ], audit.items || []);
}

async function loadConfig() {
  const data = await api('/api/config');
  $('cfg').value = JSON.stringify(data, null, 2);
}
async function saveConfig() {
  let values;
  try { values = JSON.parse($('cfg').value); } catch (e) { $('cfg-msg').textContent = 'Bad JSON: ' + e; return; }
  const data = await api('/api/config', values);
  $('cfg-msg').textContent = data.ok === false ? (data.error || 'Failed') : 'Saved.';
}
async function loadSchedule() {
  const data = await api('/api/scheduler');
  if (data.ok === false) return;
  $('sched').value = (data.windows || []).map(w => (w.days || []).join(',') + ' ' + w.start + '-' + w.end).join('; ');
  $('sched-tz').value = data.timezone || '';
  $('sched-msg').textContent = data.active ? 'Inside an allowed window now.' : ('Closed now. Next start: ' + (data.next_start || '-'));
}
async function saveSchedule() {
  const text = $('sched').value.trim();
  const data = await api('/api/scheduler', {windows: text, timezone: $('sched-tz').value.trim() || null, enabled: true});
  $('sched-msg').textContent = data.ok === false ? (data.error || 'Failed') : ('Saved. ' + (data.description || ''));
}

async function loadUsers() {
  const data = await api('/api/users');
  if (data.ok === false) { $('u-msg').textContent = data.error || 'Admin access needed.'; }
  table($('users'), [
    ['User', null, 'username'], ['Role', null, 'role'], ['Active', r => r.active ? 'yes' : 'no'], ['Created', null, 'created_at'],
    ['', r => '<button class="secondary" onclick="userRole(\'' + esc(r.username) + '\')">Change role</button>' +
      '<button class="secondary" onclick="userToggle(\'' + esc(r.username) + '\',' + (r.active ? 'false' : 'true') + ')">' + (r.active ? 'Disable' : 'Enable') + '</button>' +
      '<button class="secondary" onclick="userPass(\'' + esc(r.username) + '\')">Set password</button>' +
      '<button class="danger" onclick="userDelete(\'' + esc(r.username) + '\')">Delete</button>'],
  ], data.items || []);
  const tokens = await api('/api/tokens');
  table($('tokens'), [
    ['Name', null, 'name'], ['Created', null, 'created_at'], ['Last used', null, 'last_used_at'], ['Revoked', r => r.revoked ? 'yes' : 'no'],
    ['', r => r.revoked ? '' : '<button class="danger" onclick="revokeToken(' + r.id + ')">Revoke</button>'],
  ], tokens.items || []);
}
async function createUser() {
  const data = await api('/api/users', {username: $('u-name').value.trim(), password: $('u-pass').value, role: $('u-role').value});
  $('u-msg').textContent = data.ok === false ? (data.error || 'Failed') : 'User created.';
  if (data.ok !== false) { $('u-name').value = ''; $('u-pass').value = ''; loadUsers(); }
}
async function userToggle(name, active) { const d = await api('/api/users/' + encodeURIComponent(name), {active: active}, 'PATCH'); if (d.ok === false) notify(d.error, true); loadUsers(); }
async function userRole(name) { const role = prompt('Role: admin, user or readonly'); if (!role) return; const d = await api('/api/users/' + encodeURIComponent(name), {role: role}, 'PATCH'); if (d.ok === false) notify(d.error, true); loadUsers(); }
async function userPass(name) { const password = prompt('New password (8+ characters)'); if (!password) return; const d = await api('/api/users/' + encodeURIComponent(name) + '/password', {password: password}); if (d.ok === false) notify(d.error, true); else notify('Password changed'); }
async function userDelete(name) { if (!confirm('Delete user ' + name + '?')) return; const d = await api('/api/users/' + encodeURIComponent(name), undefined, 'DELETE'); if (d.ok === false) notify(d.error, true); loadUsers(); }
async function createToken() {
  const data = await api('/api/tokens', {name: $('t-name').value.trim() || 'dashboard'});
  $('t-msg').textContent = data.ok === false ? (data.error || 'Failed') : ('Copy this token now (shown once): ' + data.token);
  if (data.ok !== false) loadUsers();
}
async function revokeToken(id) { await api('/api/tokens/' + id, undefined, 'DELETE'); loadUsers(); }

async function loadDevices() {
  const data = await api('/api/devices');
  table($('devices'), [
    ['Name', null, 'name'], ['Created', null, 'created_at'], ['Last seen', null, 'last_seen'], ['Active', r => r.active ? 'yes' : 'no'],
    ['', r => '<button class="danger" onclick="deleteDevice(' + r.id + ')">Revoke</button>'],
  ], data.items || []);
}
async function createDevice() {
  const data = await api('/api/devices', {name: $('d-name').value.trim() || 'device'});
  $('d-msg').textContent = data.ok === false ? (data.error || 'Failed') : ('Device token (shown once): ' + data.token);
  if (data.ok !== false) { $('d-name').value = ''; loadDevices(); }
}
async function deleteDevice(id) { await api('/api/devices/' + id, undefined, 'DELETE'); loadDevices(); }

async function loadBackups() {
  const data = await api('/api/backups');
  if (data.ok === false) { $('b-msg').textContent = data.error || 'Admin access needed.'; }
  table($('backups'), [
    ['Created', null, 'created_at'], ['Kind', null, 'kind'], ['Size', r => bytes(r.size)], ['OK', r => r.ok ? 'yes' : 'no'],
    ['Path', null, 'path'],
    ['', r => '<button class="secondary" onclick="verifyBackup(\'' + esc(r.path) + '\')">Verify</button>' +
      (r.kind !== 'restore' ? '<button class="danger" onclick="restoreBackup(\'' + esc(r.path) + '\')">Restore</button>' : '')],
  ], data.items || []);
}
async function createBackup() {
  $('b-msg').textContent = 'Creating backup...';
  const data = await api('/api/backups', {kind: 'manual'});
  $('b-msg').textContent = data.ok === false ? (data.error || 'Failed') : ('Backup saved: ' + data.path);
  loadBackups();
}
async function pruneBackups() { const d = await api('/api/backups/prune', {}); $('b-msg').textContent = d.ok === false ? (d.error || 'Failed') : ('Removed ' + (d.removed || []).length + ' old backup(s).'); loadBackups(); }
async function verifyBackup(path) { const d = await api('/api/backups/verify', {path: path}); notify(d.ok ? 'Backup is valid' : ('Problem: ' + (d.errors || []).join('; ')), !d.ok); }
async function restoreBackup(path) {
  if (!confirm('Restore this backup? Current data is saved to a safety copy first.')) return;
  const d = await api('/api/backups/restore', {path: path});
  notify(d.ok === false ? (d.error || 'Restore failed') : 'Restored. Reload the page.', d.ok === false);
  loadBackups();
}

async function loadWorkers() {
  const data = await api('/api/workers');
  if (data.ok === false) { $('w-msg').textContent = data.error || 'Admin access needed.'; }
  table($('workers'), [
    ['Name', null, 'name'], ['Status', null, 'status'], ['Online', r => r.online ? 'yes' : 'no'], ['URL', null, 'url'],
    ['Last seen', r => r.last_seen ? new Date(r.last_seen * 1000).toLocaleString() : ''],
    ['', r => '<button class="danger" onclick="removeWorker(\'' + esc(r.id) + '\')">Remove</button>'],
  ], data.items || []);
  const jobs = await api('/api/workers/jobs?limit=100');
  table($('worker-jobs'), [
    ['URL', null, 'url'], ['Status', null, 'status'], ['Worker', null, 'worker_id'], ['Tries', null, 'attempts'], ['Error', null, 'error'],
    ['', r => (r.status === 'pending' || r.status === 'running') ? '<button class="danger" onclick="cancelWorkerJob(\'' + esc(r.id) + '\')">Cancel</button>' : ''],
  ], jobs.items || []);
}
async function createWorker() {
  const data = await api('/api/workers/register', {name: $('w-name').value.trim() || 'worker', url: $('w-url').value.trim() || null});
  $('w-msg').textContent = data.ok === false ? (data.error || 'Failed') : ('Worker token (shown once): ' + data.token + '  |  id: ' + data.id);
  if (data.ok !== false) loadWorkers();
}
async function removeWorker(id) { if (!confirm('Remove this worker?')) return; await api('/api/workers/' + id, undefined, 'DELETE'); loadWorkers(); }
async function submitWorkerJob() {
  const data = await api('/api/workers/jobs', {url: $('wj-url').value.trim(), media_type: $('wj-type').value});
  $('w-msg').textContent = data.ok === false ? (data.error || 'Failed') : 'Job submitted.';
  if (data.ok !== false) { $('wj-url').value = ''; loadWorkers(); }
}
async function cancelWorkerJob(id) { await api('/api/workers/jobs/' + id + '/cancel', {}); loadWorkers(); }

const loaders = {dashboard: loadDashboard, downloads: loadQueue, library: loadLibrary, history: loadHistory, settings: () => { loadConfig(); loadSchedule(); }, users: loadUsers, devices: loadDevices, backups: loadBackups, workers: loadWorkers};
function show(page) {
  document.querySelectorAll('section.page').forEach(el => el.classList.toggle('active', el.id === 'page-' + page));
  document.querySelectorAll('#nav button[data-page]').forEach(el => el.classList.toggle('active', el.dataset.page === page));
  if (loaders[page]) loaders[page]();
}
document.querySelectorAll('#nav button[data-page]').forEach(btn => btn.addEventListener('click', () => show(btn.dataset.page)));
$('login-btn').addEventListener('click', async () => {
  const res = await fetch('/api/auth/login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({username: $('username').value.trim(), password: $('password').value})});
  const data = await res.json().catch(() => ({}));
  if (data.token) { token = data.token; localStorage.setItem('mvd_token', token); $('login-msg').textContent = ''; hideLogin(); show('dashboard'); }
  else { $('login-msg').textContent = data.error || 'Login failed'; }
});
$('key-btn').addEventListener('click', () => { token = $('apikey').value.trim(); localStorage.setItem('mvd_token', token); hideLogin(); show('dashboard'); });
$('logout').addEventListener('click', async () => { try { await api('/api/auth/logout', {}); } catch (e) {} token = ''; localStorage.removeItem('mvd_token'); showLogin(); });
$('add-btn').addEventListener('click', addDownload);
$('run-btn').addEventListener('click', () => control('run'));
$('retry-btn').addEventListener('click', () => control('retry'));
$('clear-btn').addEventListener('click', () => control('clear'));
$('pause-all').addEventListener('click', () => control('pause'));
$('resume-all').addEventListener('click', () => control('resume'));
$('lib-search').addEventListener('click', loadLibrary);
$('lib-scan').addEventListener('click', scanLibrary);
$('lib-refresh').addEventListener('click', loadLibrary);
$('lib-view').addEventListener('click', () => { dv = dv === 'grid' ? 'list' : 'grid'; loadLibrary(); });
$('cfg-save').addEventListener('click', saveConfig);
$('cfg-reload').addEventListener('click', loadConfig);
$('sched-save').addEventListener('click', saveSchedule);
$('u-create').addEventListener('click', createUser);
$('t-create').addEventListener('click', createToken);
$('d-create').addEventListener('click', createDevice);
$('b-create').addEventListener('click', createBackup);
$('b-prune').addEventListener('click', pruneBackups);
$('w-create').addEventListener('click', createWorker);
$('wj-add').addEventListener('click', submitWorkerJob);

async function boot() {
  if (!token) {
    const health = await fetch('/api/auth/status').then(r => r.json()).catch(() => ({auth_required: false}));
    authRequired = !!health.auth_required;
    if (authRequired) { $('login-hint').textContent = health.initialized ? 'Sign in with your account.' : 'No account exists yet. Create the first admin with: mediavault users create admin --role admin'; showLogin(); }
    else hideLogin();
  } else hideLogin();
  show('dashboard');
  setInterval(() => { if ($('page-dashboard').classList.contains('active')) { loadProgress(); loadDashboard(); } if ($('page-downloads').classList.contains('active')) loadQueue(); }, 3000);
}
boot();
</script>
</body>
</html>
"""


def dashboard_html() -> str:
    """Return the dashboard page."""
    return DASHBOARD_HTML


__all__ = ["DASHBOARD_HTML", "dashboard_html"]
