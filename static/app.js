/* Comicarr — Servarr-style Comic Book Suite powered by Mylar3 + Prowlarr + qBittorrent + Jellyfin */

const state = {
  route: 'comics',
  seriesId: null,
  series: [],
  viewMode: localStorage.getItem('comicarr_view') || 'posters',
  sortBy: localStorage.getItem('comicarr_sort') || 'title',
  filterBy: 'all',
  searchLanguage: localStorage.getItem('comicarr_lang') || 'english',
  comicsDir: '',
  queueCount: 0,
  wantedCount: 0,
  healthCount: 0,
  calDate: new Date(),
  calMode: 'month',
  selectedWanted: new Set(),
  selectedIssues: new Set(),
  queueTimer: null,
};

// SVG Icons (Servarr style)
const ICONS = {
  comics: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>`,
  calendar: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>`,
  activity: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`,
  wanted: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`,
  settings: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>`,
  system: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>`,
  refresh: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>`,
  plus: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
  search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
  userSearch: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>`,
  bookmarkOn: `<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>`,
  bookmarkOff: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>`,
  trash: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6M9 6V4h6v2"/></svg>`,
  edit: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>`,
  download: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`,
  play: `<svg viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>`,
  pause: `<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/></svg>`,
  rss: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/></svg>`,
  folder: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`,
  grid: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>`,
  list: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>`,
  save: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/></svg>`,
  back: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/></svg>`,
};

// Helpers
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
}

function jsq(s) {
  return esc(String(s ?? '').replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/\r?\n/g, ' '));
}

function fmtBytes(b) {
  const n = Number(b || 0);
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i >= 2 ? 1 : 0)} ${units[i]}`;
}

function fmtEta(sec) {
  if (sec == null || sec < 0 || sec > 8640000) return '∞';
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function statusBadge(status) {
  const s = (status || 'Skipped').toLowerCase();
  if (s === 'downloaded' || s === 'archived') return `<span class="badge badge-green">Downloaded</span>`;
  if (s === 'wanted' || s === 'monitored') return `<span class="badge badge-red">Monitored</span>`;
  if (s === 'snatched') return `<span class="badge badge-orange">Snatched</span>`;
  if (s === 'active' || s === 'continuing') return `<span class="badge badge-blue">Monitored</span>`;
  if (s === 'paused' || s === 'skipped' || s === 'unmonitored') return `<span class="badge badge-gray">Unmonitored</span>`;
  return `<span class="badge badge-gray">${esc(status || 'Unmonitored')}</span>`;
}

function toast(msg, type = 'info') {
  const stack = document.getElementById('toastStack');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  const text = await res.text();
  let data;
  try { data = JSON.parse(text); } catch { data = { raw: text }; }
  if (!res.ok) {
    throw new Error(data.detail || data.message || `HTTP ${res.status}`);
  }
  return data;
}

function openModal(html, wide = false) {
  const ov = document.getElementById('modalOverlay');
  const box = document.getElementById('modalBox');
  box.className = wide ? 'modal-box wide' : 'modal-box';
  box.innerHTML = html;
  ov.classList.remove('hidden');
}

function closeModal() {
  document.getElementById('modalOverlay').classList.add('hidden');
}

document.getElementById('modalOverlay').addEventListener('click', e => {
  if (e.target.id === 'modalOverlay') closeModal();
});

// ---------------------------------------------------------------------------
// Sidebar Navigation (Exact Servarr Hierarchy)
// ---------------------------------------------------------------------------
const NAV_SCHEMA = [
  {
    id: 'comics', label: 'Comics', icon: 'comics',
    children: [
      { id: 'comics/add', label: 'Add New' },
    ],
  },
  { id: 'calendar', label: 'Calendar', icon: 'calendar', children: [] },
  {
    id: 'activity/queue', group: 'activity', label: 'Activity', icon: 'activity', badgeKey: 'queueCount', badgeCls: '',
    children: [
      { id: 'activity/queue', label: 'Queue' },
      { id: 'activity/history', label: 'History' },
      { id: 'activity/blocklist', label: 'Blocklist' },
    ],
  },
  {
    id: 'wanted/missing', group: 'wanted', label: 'Monitored', icon: 'wanted', badgeKey: 'wantedCount', badgeCls: 'danger',
    children: [
      { id: 'wanted/missing', label: 'Missing' },
      { id: 'wanted/cutoff', label: 'Cutoff Unmet' },
    ],
  },
  {
    id: 'settings', group: 'settings', label: 'Settings', icon: 'settings',
    children: [
      { id: 'settings/media', label: 'Media Management' },
      { id: 'settings/profiles', label: 'Profiles' },
      { id: 'settings/indexers', label: 'Indexers' },
      { id: 'settings/clients', label: 'Download Clients' },
      { id: 'settings/connect', label: 'Connect' },
      { id: 'settings/metadata', label: 'Metadata' },
      { id: 'settings/general', label: 'General' },
    ],
  },
  {
    id: 'system/status', group: 'system', label: 'System', icon: 'system', badgeKey: 'healthCount', badgeCls: 'warn',
    children: [
      { id: 'system/status', label: 'Status' },
      { id: 'system/tasks', label: 'Tasks' },
      { id: 'system/backup', label: 'Backup' },
      { id: 'system/logs', label: 'Logs' },
    ],
  },
];

function renderSidebar() {
  const nav = document.getElementById('sidebarNav');
  const r = state.route;
  nav.innerHTML = NAV_SCHEMA.map(g => {
    const grp = g.group || g.id;
    const isGroupActive = r === g.id || r.startsWith(grp + '/') || (grp === 'comics' && r.startsWith('series/'));
    const badgeVal = g.badgeKey ? state[g.badgeKey] : 0;
    const badgeHtml = badgeVal > 0 ? `<span class="nav-badge ${g.badgeCls}">${badgeVal}</span>` : '';
    const subHtml = isGroupActive && g.children.length
      ? `<div class="nav-sublist">${g.children.map(c =>
          `<a class="nav-subitem ${r === c.id ? 'active' : ''}" onclick="navigate('${c.id}')">${c.label}</a>`
        ).join('')}</div>`
      : '';
    return `
      <div class="nav-group">
        <div class="nav-item ${isGroupActive ? 'active' : ''}" onclick="navigate('${g.id}')">
          ${ICONS[g.icon]}
          <span>${g.label}</span>
          ${badgeHtml}
        </div>
        ${subHtml}
      </div>
    `;
  }).join('');
}

async function refreshBadges() {
  try {
    const [q, w, st] = await Promise.all([
      api('/api/v1/queue'),
      api('/api/v1/wanted/missing'),
      api('/api/v1/system/status'),
    ]);
    state.queueCount = q.length;
    state.wantedCount = w.length;
    state.healthCount = (st.health || []).length;
    if (st.comicsDir) state.comicsDir = st.comicsDir;
    renderSidebar();
  } catch {}
}

function navigate(route, extra = null) {
  if (state.queueTimer) { clearInterval(state.queueTimer); state.queueTimer = null; }
  state.route = route;
  if (route.startsWith('series/')) state.seriesId = route.split('/')[1];
  window.location.hash = '#' + route;
  renderSidebar();
  renderCurrentRoute(extra);
}

async function renderCurrentRoute(extra = null) {
  const r = state.route;
  if (r === 'comics') return renderComicsLibrary();
  if (r === 'comics/add') return renderAddComicPage(extra);
  if (r.startsWith('series/')) return renderSeriesDetail(state.seriesId);
  if (r === 'calendar') return renderCalendar();
  if (r === 'activity/queue') return renderActivityQueue();
  if (r === 'activity/history') return renderActivityHistory();
  if (r === 'activity/blocklist') return renderActivityBlocklist();
  if (r === 'wanted/missing') return renderWantedMissing();
  if (r === 'wanted/cutoff') return renderWantedCutoff();
  if (r === 'settings') return renderSettingsHome();
  if (r.startsWith('settings/')) return renderSettingsSection(r.split('/')[1]);
  if (r === 'system/status') return renderSystemStatus();
  if (r === 'system/tasks') return renderSystemTasks();
  if (r === 'system/backup') return renderSystemBackup();
  if (r === 'system/logs') return renderSystemLogs();
  return renderComicsLibrary();
}

// ---------------------------------------------------------------------------
// Global Header Search (Sonarr-style instant jump + ComicVine Add)
// ---------------------------------------------------------------------------
const globalSearchEl = document.getElementById('globalSearch');
const globalDropdownEl = document.getElementById('globalSearchDropdown');

globalSearchEl.addEventListener('input', () => {
  const q = globalSearchEl.value.trim().toLowerCase();
  if (!q) { globalDropdownEl.classList.add('hidden'); return; }
  const matches = state.series.filter(s => s.title.toLowerCase().includes(q) || s.publisher.toLowerCase().includes(q)).slice(0, 6);
  let html = matches.map(s => `
    <div class="search-dd-item" onclick="globalDropdownEl.classList.add('hidden'); globalSearchEl.value=''; navigate('series/${esc(s.id)}')">
      <img src="${esc(s.coverUrl)}" />
      <div>
        <div style="font-weight:600;color:#fff">${esc(s.title)} <span class="muted">(${esc(s.year)})</span></div>
        <div style="font-size:12px" class="muted">${esc(s.publisher)} · ${s.have}/${s.total} issues</div>
      </div>
    </div>
  `).join('');
  html += `
    <div class="search-dd-item" onclick="const v=globalSearchEl.value.trim(); globalDropdownEl.classList.add('hidden'); globalSearchEl.value=''; navigate('comics/add', v)">
      <div style="width:30px;height:30px;display:flex;align-items:center;justify-content:center;color:var(--accent)">${ICONS.plus}</div>
      <div><strong style="color:var(--accent-hover)">Add New Comic:</strong> Search ComicVine for "${esc(globalSearchEl.value.trim())}"</div>
    </div>
  `;
  globalDropdownEl.innerHTML = html;
  globalDropdownEl.classList.remove('hidden');
});

globalSearchEl.addEventListener('keydown', e => {
  if (e.key === 'Enter' && globalSearchEl.value.trim()) {
    const q = globalSearchEl.value.trim();
    globalDropdownEl.classList.add('hidden');
    globalSearchEl.value = '';
    navigate('comics/add', q);
  } else if (e.key === 'Escape') {
    globalDropdownEl.classList.add('hidden');
  }
});

document.addEventListener('click', e => {
  if (!e.target.closest('.topbar-search-wrap')) globalDropdownEl.classList.add('hidden');
});

// ---------------------------------------------------------------------------
// 1. COMICS LIBRARY (Posters / Overview / Table)
// ---------------------------------------------------------------------------
async function renderComicsLibrary() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');

  tb.innerHTML = `
    <button class="tb-btn" onclick="runTaskQuick('forceProcess','Post-processing downloads...')">${ICONS.refresh}<span>Update All</span></button>
    <button class="tb-btn" onclick="runTaskQuick('forceSearch','Searching all monitored issues...')">${ICONS.rss}<span>RSS Sync</span></button>
    <div class="tb-sep"></div>
    <button class="tb-btn" onclick="navigate('comics/add')">${ICONS.plus}<span>Add New</span></button>
    <div class="tb-spacer"></div>
    <select class="tb-select" onchange="state.viewMode=this.value; localStorage.setItem('comicarr_view',this.value); drawLibraryGrid()">
      <option value="posters" ${state.viewMode==='posters'?'selected':''}>View: Posters</option>
      <option value="overview" ${state.viewMode==='overview'?'selected':''}>View: Overview</option>
      <option value="table" ${state.viewMode==='table'?'selected':''}>View: Table</option>
    </select>
    <select class="tb-select" onchange="state.sortBy=this.value; localStorage.setItem('comicarr_sort',this.value); drawLibraryGrid()">
      <option value="title" ${state.sortBy==='title'?'selected':''}>Sort: Title</option>
      <option value="year" ${state.sortBy==='year'?'selected':''}>Sort: Year</option>
      <option value="publisher" ${state.sortBy==='publisher'?'selected':''}>Sort: Publisher</option>
      <option value="have" ${state.sortBy==='have'?'selected':''}>Sort: Issues</option>
      <option value="size" ${state.sortBy==='size'?'selected':''}>Sort: Size</option>
    </select>
    <select class="tb-select" onchange="state.filterBy=this.value; drawLibraryGrid()">
      <option value="all" ${state.filterBy==='all'?'selected':''}>Filter: All</option>
      <option value="downloaded" ${state.filterBy==='downloaded'?'selected':''}>Downloaded / On Disk</option>
      <option value="monitored" ${state.filterBy==='monitored'?'selected':''}>Monitored Only</option>
      <option value="unmonitored" ${state.filterBy==='unmonitored'?'selected':''}>Unmonitored</option>
      <option value="missing" ${state.filterBy==='missing'?'selected':''}>Monitored Missing</option>
      <option value="complete" ${state.filterBy==='complete'?'selected':''}>Complete</option>
    </select>
  `;

  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  try {
    state.series = await api('/api/v1/series');
    drawLibraryGrid();
  } catch (e) {
    ct.innerHTML = `<div class="empty-state"><h2>Failed to load Comics</h2><p>${esc(e.message)}</p></div>`;
  }
}

function drawLibraryGrid() {
  const ct = document.getElementById('content');
  let list = [...state.series];

  if (state.filterBy === 'downloaded') list = list.filter(s => s.have > 0 || (s.filesCount || 0) > 0);
  else if (state.filterBy === 'monitored') list = list.filter(s => s.monitored);
  else if (state.filterBy === 'unmonitored') list = list.filter(s => !s.monitored);
  else if (state.filterBy === 'missing') list = list.filter(s => s.wanted > 0);
  else if (state.filterBy === 'complete') list = list.filter(s => s.total > 0 && s.have >= s.total);

  list.sort((a, b) => {
    if (state.sortBy === 'year') return String(b.year).localeCompare(String(a.year));
    if (state.sortBy === 'publisher') return a.publisher.localeCompare(b.publisher);
    if (state.sortBy === 'have') return (b.have || 0) - (a.have || 0);
    if (state.sortBy === 'size') return (b.sizeOnDisk || 0) - (a.sizeOnDisk || 0);
    return a.sortTitle.localeCompare(b.sortTitle);
  });

  if (state.series.length === 0) {
    ct.innerHTML = `
      <div class="empty-state">
        <h2>No comic series in your library yet</h2>
        <p>Add your first comic series from ComicVine — Comicarr will automatically search GetComics &amp; your Prowlarr indexers, send torrents to qBittorrent, tag ComicInfo.xml, and organize everything into <code>E:\\MediaLibrary\\Comics</code> for Jellyfin.</p>
        <button class="btn btn-primary" onclick="navigate('comics/add')">${ICONS.plus} Add New Comic Series</button>
      </div>`;
    return;
  }

  if (list.length === 0) {
    ct.innerHTML = `<div class="empty-state"><h2>No comics match this filter</h2></div>`;
    return;
  }

  if (state.viewMode === 'posters') {
    ct.innerHTML = `<div class="poster-grid">${list.map(s => {
      const files = s.filesCount || 0;
      const pct = s.total > 0 ? Math.min(100, Math.round((s.have / s.total) * 100)) : 0;
      const hasAny = s.have > 0 || files > 0;
      const barWidth = s.have > 0 ? pct : (files > 0 ? 100 : (s.wanted > 0 ? 100 : 0));
      const barColor = !s.monitored ? 'var(--gray)' : (s.total > 0 && s.have >= s.total ? 'var(--green)' : (hasAny ? 'var(--green)' : (s.wanted > 0 ? 'var(--red)' : 'var(--blue)')));
      const countLabel = s.have > 0 ? `${s.have} / ${s.total}` : (files > 0 ? `${files} File${files>1?'s':''}` : `0 / ${s.total}`);
      return `
        <div class="poster-card" onclick="navigate('series/${jsq(s.id)}')">
          <div class="poster-img-wrap">
            <img src="${esc(s.coverUrl)}" loading="lazy" alt="${esc(s.title)}" />
            <div class="poster-overlay-actions" onclick="event.stopPropagation()">
              <button class="poster-act-btn" title="Refresh & Scan" onclick="refreshSeriesQuick('${jsq(s.id)}')">${ICONS.refresh}</button>
              <button class="poster-act-btn" title="Search Monitored Issues" onclick="searchSeriesQuick('${jsq(s.id)}')">${ICONS.search}</button>
            </div>
          </div>
          <div class="poster-progress"><div class="poster-progress-bar" style="width:${barWidth}%;background:${barColor}"></div></div>
          <div class="poster-meta">
            <div class="poster-title" title="${esc(s.title)}">${esc(s.title)}</div>
            <div class="poster-sub">
              <span>${esc(s.year || s.publisher)}</span>
              <span style="${hasAny?'color:#5ce67a;font-weight:600':''}">${countLabel}</span>
            </div>
          </div>
        </div>`;
    }).join('')}</div>`;
  } else if (state.viewMode === 'overview') {
    ct.innerHTML = `<div class="overview-list">${list.map(s => `
      <div class="overview-card" onclick="navigate('series/${jsq(s.id)}')">
        <img src="${esc(s.coverUrl)}" loading="lazy" />
        <div style="flex:1;min-width:0">
          <div class="flex-row" style="justify-content:space-between">
            <h3 style="font-size:18px;font-weight:500;color:#fff">${esc(s.title)} <span class="muted">(${esc(s.year)})</span></h3>
            ${statusBadge(s.monitored ? s.status : 'Paused')}
          </div>
          <div class="flex-row" style="margin:6px 0 8px;flex-wrap:wrap">
            <span class="badge badge-gray">${esc(s.publisher)}</span>
            <span class="badge ${s.have>0?'badge-green':'badge-blue'}">${s.have} / ${s.total} Issues</span>
            ${(s.filesCount||0) > 0 ? `<span class="badge badge-green">${s.filesCount} File${s.filesCount>1?'s':''} Downloaded</span>` : ''}
            ${s.wanted > 0 ? `<span class="badge badge-red">${s.wanted} Monitored</span>` : ''}
            <span class="badge badge-gray">${fmtBytes(s.sizeOnDisk)}</span>
          </div>
          <p class="muted" style="font-size:13px">${esc((s.description || 'No description available.').slice(0, 260))}</p>
        </div>
      </div>`).join('')}</div>`;
  } else {
    ct.innerHTML = `
      <table class="data-table">
        <thead><tr>
          <th style="width:36px"></th>
          <th>Comic Series</th>
          <th>Publisher</th>
          <th>Year</th>
          <th>Downloaded</th>
          <th>Monitored</th>
          <th>Size on Disk</th>
          <th>Status</th>
        </tr></thead>
        <tbody>
          ${list.map(s => `
            <tr style="cursor:pointer" onclick="navigate('series/${jsq(s.id)}')">
              <td onclick="event.stopPropagation()">
                <button class="monitor-btn ${s.monitored?'on':''}" title="Toggle Monitored" onclick="toggleSeriesMonitor('${jsq(s.id)}', ${!s.monitored})">
                  ${s.monitored ? ICONS.bookmarkOn : ICONS.bookmarkOff}
                </button>
              </td>
              <td><strong style="color:#fff">${esc(s.title)}</strong></td>
              <td>${esc(s.publisher)}</td>
              <td>${esc(s.year)}</td>
              <td>
                <span class="badge ${(s.have>0 || (s.filesCount||0)>0) ? 'badge-green':'badge-blue'}">${s.have} / ${s.total}</span>
                ${(s.filesCount||0)>0 ? ` <span class="badge badge-green">${s.filesCount} file${s.filesCount>1?'s':''}</span>` : ''}
              </td>
              <td>${s.wanted > 0 ? `<span class="badge badge-red">${s.wanted}</span>` : '<span class="muted">0</span>'}</td>
              <td>${fmtBytes(s.sizeOnDisk)}</td>
              <td>${statusBadge(s.monitored ? s.status : 'Paused')}</td>
            </tr>
          `).join('')}
        </tbody>
      </table>`;
  }
}

async function refreshSeriesQuick(id) {
  toast('Refreshing series metadata from ComicVine...', 'info');
  try {
    await api(`/api/v1/series/${id}/refresh`, { method: 'POST' });
    await api(`/api/v1/series/${id}/rescan`, { method: 'POST' });
    toast('Refresh & scan queued!', 'success');
  } catch (e) { toast(e.message, 'error'); }
}

async function searchSeriesQuick(id) {
  toast('Searching Prowlarr for seeded comic torrents...', 'info');
  try {
    const r = await api(`/api/v1/series/${id}/search`, { method: 'POST' });
    toast(r.message || 'Search finished', r.grabbed > 0 ? 'success' : (r.alreadyInQueue > 0 ? 'info' : 'warn'));
    refreshBadges();
    if (state.route === `series/${id}`) renderSeriesDetail(id);
  } catch (e) { toast(e.message, 'error'); }
}

async function toggleSeriesMonitor(id, monitored) {
  try {
    await api(`/api/v1/series/${id}`, { method: 'PUT', body: JSON.stringify({ monitored }) });
    toast(monitored ? 'Series monitored' : 'Series unmonitored', 'success');
    if (state.route === 'comics') renderComicsLibrary();
    else if (state.route.startsWith('series/')) renderSeriesDetail(id);
  } catch (e) { toast(e.message, 'error'); }
}

const LANGUAGE_OPTIONS = [
  ['english', 'English'],
  ['all', 'All Languages'],
  ['japanese', 'Japanese'],
  ['french', 'French'],
  ['spanish', 'Spanish'],
  ['german', 'German'],
  ['italian', 'Italian'],
  ['portuguese', 'Portuguese'],
  ['russian', 'Russian'],
  ['korean', 'Korean'],
  ['chinese', 'Chinese'],
];

function renderLanguageSelect(id, onChangeCode) {
  return `
    <select id="${id}" class="form-select" style="width:150px;flex-shrink:0" title="Search Language" onchange="${onChangeCode}">
      ${LANGUAGE_OPTIONS.map(([v, lbl]) => `<option value="${v}" ${state.searchLanguage===v?'selected':''}>${lbl}</option>`).join('')}
    </select>
  `;
}

function setSearchLanguage(val, rerunFn) {
  state.searchLanguage = val || 'english';
  localStorage.setItem('comicarr_lang', state.searchLanguage);
  if (typeof rerunFn === 'function') rerunFn();
}

// ---------------------------------------------------------------------------
// 2. ADD NEW COMIC (Sonarr-style Search + Add Modal)
// ---------------------------------------------------------------------------
function renderAddComicPage(initialQuery = '') {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  tb.innerHTML = `
    <button class="tb-btn" onclick="navigate('comics')">${ICONS.back}<span>Comics</span></button>
    <div class="tb-sep"></div>
    <span style="color:#fff;font-weight:500">Add New Comic Series</span>
  `;
  ct.innerHTML = `
    <div style="max-width:980px">
      <div class="lookup-bar">
        <input id="lookupInput" type="text" placeholder="Search ComicVine by title + optional year (e.g. X-Men First Class 2007, Batman 2016)..." value="${esc(initialQuery || '')}" />
        ${renderLanguageSelect('lookupLang', "setSearchLanguage(this.value, () => { if (document.getElementById('lookupInput').value.trim()) doComicLookup(); })")}
        <button class="btn btn-primary" onclick="doComicLookup()">${ICONS.search} Search</button>
      </div>
      <div id="lookupResults">
        <div class="empty-state">
          <h2>Search for a comic series to add</h2>
          <p>Include a year (e.g. <code>Batman 2016</code> or <code>X-Men First Class 2007</code>) to jump straight to that exact run at #1. Results are filtered to <strong>${esc(LANGUAGE_OPTIONS.find(x => x[0]===state.searchLanguage)?.[1] || 'English')}</strong> by default.</p>
        </div>
      </div>
    </div>
  `;
  const inp = document.getElementById('lookupInput');
  inp.focus();
  inp.addEventListener('keydown', e => { if (e.key === 'Enter') doComicLookup(); });
  if (initialQuery) doComicLookup();
}

let lastLookupResults = [];
async function doComicLookup() {
  const q = document.getElementById('lookupInput').value.trim();
  const lang = document.getElementById('lookupLang')?.value || state.searchLanguage || 'english';
  const box = document.getElementById('lookupResults');
  if (!q) return;
  box.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span> <span class="muted" style="margin-left:8px">Searching ComicVine (${esc(lang)})...</span></div>`;
  try {
    const items = await api(`/api/v1/lookup?term=${encodeURIComponent(q)}&language=${encodeURIComponent(lang)}`);
    lastLookupResults = items;
    if (!items.length) {
      box.innerHTML = `<div class="empty-state"><h2>No comic series found for "${esc(q)}" (${esc(lang)})</h2><p>Try switching the language dropdown to <strong>All Languages</strong> or shortening the title.</p></div>`;
      return;
    }
    box.innerHTML = items.map((c, idx) => `
      <div class="lookup-card" onclick="${c.inLibrary ? `navigate('series/${jsq(c.id)}')` : `openAddComicModal(${idx})`}">
        <img src="${esc(c.coverUrl || `/api/v1/cover/${c.id}`)}" loading="lazy" />
        <div style="flex:1;min-width:0">
          <div class="flex-row" style="justify-content:space-between;flex-wrap:wrap">
            <h3 style="font-size:19px;font-weight:500;color:#fff">${esc(c.title)} <span class="muted">(${esc(c.year || '?')})</span></h3>
            ${c.inLibrary
              ? `<span class="badge badge-green">Already in Library</span>`
              : `<button class="btn btn-primary btn-sm" onclick="event.stopPropagation(); openAddComicModal(${idx})">${ICONS.plus} Add Comic</button>`}
          </div>
          <div class="flex-row" style="margin:6px 0 8px;flex-wrap:wrap">
            <span class="badge badge-gray">${esc(c.publisher)}</span>
            <span class="badge badge-blue">${c.issues} issues</span>
            ${c.language && c.language !== 'english' ? `<span class="badge badge-orange">${esc(c.language.toUpperCase())}</span>` : `<span class="badge badge-gray">EN</span>`}
            <span class="badge badge-gray">CV #${esc(c.id)}</span>
          </div>
          <p class="muted" style="font-size:13px">${esc(c.description || 'No description available.')}</p>
        </div>
      </div>
    `).join('');
  } catch (e) {
    box.innerHTML = `<div class="empty-state"><h2>Search Error</h2><p>${esc(e.message)}</p></div>`;
  }
}

function openAddComicModal(idx) {
  const c = lastLookupResults[idx];
  if (!c) return;
  openModal(`
    <div class="modal-header">
      <h3>Add ${esc(c.title)} (${esc(c.year || '?')})</h3>
      <button class="icon-btn" onclick="closeModal()">✕</button>
    </div>
    <div class="modal-body">
      <div style="display:flex;gap:18px;margin-bottom:20px">
        <img src="${esc(c.coverUrl)}" style="width:110px;height:165px;object-fit:cover;border-radius:4px;background:#181818;flex-shrink:0" />
        <div>
          <div class="flex-row" style="margin-bottom:8px">
            <span class="badge badge-gray">${esc(c.publisher)}</span>
            <span class="badge badge-blue">${c.issues} issues</span>
          </div>
          <p class="muted" style="font-size:13px">${esc(c.description || 'No description available.')}</p>
        </div>
      </div>
      <div class="form-row">
        <label>Root Folder</label>
        <input id="addRoot" class="form-input" value="${esc(state.comicsDir || '')}" placeholder="Configured Comics root folder" />
      </div>
      <div class="form-row">
        <label>Monitor All Issues</label>
        <label class="form-check">
          <input id="addMonitorAll" type="checkbox" checked onchange="document.getElementById('addMonitor').value = this.checked ? 'all' : 'none'" />
          <span>Mark every issue in this series as Monitored on add</span>
        </label>
      </div>
      <div class="form-row">
        <label>Monitor Scope</label>
        <div>
          <select id="addMonitor" class="form-select" onchange="document.getElementById('addMonitorAll').checked = (this.value === 'all')">
            <option value="all" selected>All Issues (Monitored)</option>
            <option value="future">Future Issues Only</option>
            <option value="first">First Issue Only</option>
            <option value="latest">Latest Issue Only</option>
            <option value="none">None (Unmonitored)</option>
          </select>
          <div class="form-help">Choose which issues should be marked Monitored automatically — just like Sonarr.</div>
        </div>
      </div>
      <div class="form-row">
        <label>Book Type</label>
        <select id="addBookType" class="form-select">
          <option value="Print" selected>Print (Standard Issues)</option>
          <option value="TPB">TPB (Trade Paperback)</option>
          <option value="GN">GN (Graphic Novel)</option>
          <option value="One-Shot">One-Shot</option>
          <option value="HC">HC (Hardcover)</option>
        </select>
      </div>
      <div class="form-row">
        <label>Search on Add</label>
        <label class="form-check">
          <input id="addSearchNow" type="checkbox" checked />
          <span>Start searching for monitored missing issues immediately</span>
        </label>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button id="confirmAddBtn" class="btn btn-success" onclick="confirmAddComic('${esc(c.id)}')">Add ${esc(c.title)}</button>
    </div>
  `);
}

async function confirmAddComic(comicId) {
  const btn = document.getElementById('confirmAddBtn');
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner" style="width:14px;height:14px"></span> Adding from ComicVine...`;
  try {
    const res = await api('/api/v1/series', {
      method: 'POST',
      body: JSON.stringify({
        comicId,
        rootFolder: document.getElementById('addRoot').value.trim(),
        monitor: document.getElementById('addMonitor').value,
        monitorAll: document.getElementById('addMonitorAll').checked,
        bookType: document.getElementById('addBookType').value,
        searchOnAdd: document.getElementById('addSearchNow').checked,
      }),
    });
    closeModal();
    if (res.importing) {
      toast(
        res.autoSearchQueued
          ? 'Added series — importing all issues from ComicVine. Monitoring & automatic search will start as soon as import completes.'
          : 'Added series — importing all issues from ComicVine. Monitoring will apply automatically as soon as import completes.',
        'info'
      );
    } else {
      toast(`Added comic (${res.monitoredCount}/${res.issuesFound} monitored).`, 'success');
    }
    refreshBadges();
    navigate(`series/${comicId}`);
    if (res.searchOnAdd) {
      searchSeriesQuick(comicId);
    }
  } catch (e) {
    btn.disabled = false;
    btn.textContent = 'Retry Add';
    toast(e.message, 'error');
  }
}

// ---------------------------------------------------------------------------
// 3. SERIES DETAIL PAGE (Sonarr Hero + Collapsible Issues + Interactive Search)
// ---------------------------------------------------------------------------
async function renderSeriesDetail(comicId) {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  state.selectedIssues.clear();

  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  try {
    const s = await api(`/api/v1/series/${comicId}`);
    tb.innerHTML = `
      <button class="tb-btn" onclick="navigate('comics')">${ICONS.back}<span>Comics</span></button>
      <div class="tb-sep"></div>
      <button class="tb-btn" onclick="refreshSeriesQuick('${jsq(s.id)}').then(()=>setTimeout(()=>renderSeriesDetail('${jsq(s.id)}'), 1500))">${ICONS.refresh}<span>Refresh &amp; Scan</span></button>
      <button class="tb-btn" onclick="searchSeriesQuick('${jsq(s.id)}')">${ICONS.search}<span>Search Monitored</span></button>
      <button class="tb-btn" onclick="openInteractiveSearch('${jsq(s.title)}', null, '${jsq(s.id)}')">${ICONS.userSearch}<span>Interactive Search</span></button>
      <div class="tb-sep"></div>
      <button class="tb-btn" onclick="openEditSeriesModal('${jsq(s.id)}', '${jsq(s.title)}', ${s.monitored}, '${jsq(s.bookType)}')">${ICONS.edit}<span>Edit</span></button>
      <button class="tb-btn" onclick="openDeleteSeriesModal('${jsq(s.id)}', '${jsq(s.title)}')">${ICONS.trash}<span>Delete</span></button>
    `;

    const issues = s.issues || [];
    const filesOnDisk = s.filesOnDisk || [];
    const importingBanner = s.importing ? `
      <div class="panel" style="border-color:var(--accent);background:rgba(53,197,244,.08)">
        <div class="panel-body flex-row" style="padding:12px 18px">
          <span class="spinner"></span>
          <div>
            <strong style="color:#fff">${esc(s.pendingMessage || 'Importing issues from ComicVine...')}</strong>
            <div class="muted" style="font-size:12px">Large series can take 20–60 seconds to pull every issue. Monitoring and search will trigger automatically when finished.</div>
          </div>
        </div>
      </div>
    ` : '';
    const filesPanel = filesOnDisk.length > 0 ? `
      <div class="panel">
        <div class="panel-header">
          <div class="flex-row">
            <span>Files in Library (${filesOnDisk.length})</span>
            <span class="badge badge-green">Downloaded · ${fmtBytes(s.sizeOnDisk)}</span>
          </div>
          <span class="muted" style="font-size:12px"><code>${esc(s.path)}</code></span>
        </div>
        <table class="data-table" style="border:none">
          <thead><tr><th>Filename</th><th style="width:90px">Format</th><th style="width:105px">Size</th><th style="width:155px;text-align:right">Actions</th></tr></thead>
          <tbody>
            ${filesOnDisk.map(f => `
              <tr>
                <td><strong style="color:#fff">${esc(f.name)}</strong></td>
                <td><span class="badge badge-purple">${esc(f.format)}</span></td>
                <td class="muted">${fmtBytes(f.size)}</td>
                <td style="text-align:right;white-space:nowrap">
                  <button class="btn btn-sm" title="Mark which issue numbers this TPB/file covers" onclick="promptMapFile('${jsq(s.id)}','${jsq(f.name)}')">Link Issues</button>
                  <button class="icon-btn" title="Delete file from disk" onclick="deleteSeriesFile('${jsq(s.id)}','${jsq(f.name)}')">${ICONS.trash}</button>
                </td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>
    ` : '';

    ct.innerHTML = `
      <div class="series-hero">
        <div class="series-hero-bg" style="background-image:url('${esc(s.coverUrl)}')"></div>
        <div class="series-hero-inner">
          <img class="series-hero-poster" src="${esc(s.coverUrl)}" />
          <div class="series-hero-info">
            <div class="series-hero-title-row">
              <button class="monitor-btn ${s.monitored?'on':''}" title="Toggle Monitored" onclick="toggleSeriesMonitor('${jsq(s.id)}', ${!s.monitored})">
                ${s.monitored ? ICONS.bookmarkOn : ICONS.bookmarkOff}
              </button>
              <h1 class="series-hero-title">${esc(s.title)} <span class="muted" style="font-size:22px">(${esc(s.year)})</span></h1>
            </div>
            <div class="series-hero-pills">
              <span class="badge badge-gray">${esc(s.publisher)}</span>
              ${statusBadge(s.monitored ? s.status : 'Paused')}
              <span class="badge badge-blue">${s.have} / ${s.total} Issues</span>
              ${filesOnDisk.length > 0 ? `<span class="badge badge-green">${filesOnDisk.length} File${filesOnDisk.length>1?'s':''} on Disk</span>` : ''}
              ${s.wanted > 0 ? `<span class="badge badge-red">${s.wanted} Monitored</span>` : ''}
              <span class="badge badge-gray">${esc(s.bookType)}</span>
              <span class="badge badge-gray">${fmtBytes(s.sizeOnDisk)}</span>
              ${s.path ? `<span class="badge badge-gray" title="${esc(s.path)}">${esc(s.path)}</span>` : ''}
            </div>
            <p class="series-hero-desc">${esc(s.description || 'No description available.')}</p>
          </div>
        </div>
      </div>

      ${importingBanner}

      ${filesPanel}

      <div class="panel">
        <div class="panel-header">
          <div class="flex-row">
            <span>Issues (${issues.length})</span>
            <span class="badge badge-green">${s.have} Downloaded</span>
            ${s.wanted > 0 ? `<span class="badge badge-red">${s.wanted} Monitored</span>` : ''}
          </div>
          <div class="flex-row">
            <button class="btn btn-sm" onclick="bulkMarkSeriesIssues('${esc(s.id)}','Monitored')">Monitor All</button>
            <button class="btn btn-sm" onclick="bulkMarkSeriesIssues('${esc(s.id)}','Unmonitored')">Unmonitor All</button>
          </div>
        </div>
        <div style="overflow-x:auto">
          <table class="data-table" style="border:none;border-radius:0">
            <thead>
              <tr>
                <th style="width:36px">Mon</th>
                <th style="width:72px">#</th>
                <th>Title</th>
                <th style="width:115px">Release Date</th>
                <th style="width:120px">Status</th>
                <th style="width:90px">Format / Size</th>
                <th style="width:110px;text-align:right">Search</th>
              </tr>
            </thead>
            <tbody>
              ${issues.length === 0
                ? `<tr><td colspan="7" class="muted" style="text-align:center;padding:24px">No issues loaded yet — click Refresh &amp; Scan above.</td></tr>`
                : issues.map(i => {
                    const isMon = i.monitored;
                    const nextStatus = i.status.toLowerCase() === 'wanted' ? 'Unmonitored' : 'Monitored';
                    const qStr = `${s.title} ${String(i.issueNumber).padStart(2, '0')}`;
                    return `
                      <tr>
                        <td>
                          <button class="monitor-btn ${isMon?'on':''}" title="${isMon ? 'Monitored — click to unmonitor' : 'Unmonitored — click to monitor'}" onclick="toggleIssueStatus('${esc(i.id)}','${nextStatus}','${esc(s.id)}')">
                            ${isMon ? ICONS.bookmarkOn : ICONS.bookmarkOff}
                          </button>
                        </td>
                        <td><strong style="color:#fff">#${esc(i.issueNumber)}</strong></td>
                        <td>${esc(i.title)}</td>
                        <td class="muted">${esc((i.releaseDate || '').slice(0, 10) || '—')}</td>
                        <td>${statusBadge(i.status)}</td>
                        <td class="muted">${i.format ? `<span class="badge badge-purple">${esc(i.format)}</span> ` : ''}${i.size ? fmtBytes(i.size) : ''}</td>
                        <td style="text-align:right;white-space:nowrap">
                          <button class="icon-btn" title="Automatic Search" onclick="autoSearchIssue('${jsq(i.id)}','${jsq(s.title + ' #' + i.issueNumber)}')">${ICONS.search}</button>
                          <button class="icon-btn" title="Interactive Search (Prowlarr + GetComics)" onclick="openInteractiveSearch('${jsq(qStr)}', '${jsq(i.id)}', '${jsq(s.id)}')">${ICONS.userSearch}</button>
                        </td>
                      </tr>`;
                  }).join('')}
            </tbody>
          </table>
        </div>
      </div>
    `;
    if (s.importing && state.route === `series/${comicId}`) {
      if (state.queueTimer) clearInterval(state.queueTimer);
      state.queueTimer = setInterval(async () => {
        if (state.route !== `series/${comicId}`) { clearInterval(state.queueTimer); state.queueTimer = null; return; }
        try {
          const updated = await api(`/api/v1/series/${comicId}`);
          if (!updated.importing || (updated.issues || []).length !== issues.length || updated.wanted !== s.wanted) {
            if (!updated.importing) { clearInterval(state.queueTimer); state.queueTimer = null; refreshBadges(); }
            renderSeriesDetail(comicId);
          }
        } catch {}
      }, 3000);
    }
  } catch (e) {
    ct.innerHTML = `<div class="empty-state"><h2>Failed to load series</h2><p>${esc(e.message)}</p></div>`;
  }
}

async function toggleIssueStatus(issueId, status, seriesId) {
  try {
    await api('/api/v1/issues/status', { method: 'POST', body: JSON.stringify({ issueIds: [issueId], status }) });
    refreshBadges();
    renderSeriesDetail(seriesId);
  } catch (e) { toast(e.message, 'error'); }
}

async function promptMapFile(seriesId, filename) {
  const spec = prompt(`Which issue numbers does "${filename}" cover?\nExamples: 1-5  or  6-10  or  all`, '1-5');
  if (!spec || !spec.trim()) return;
  try {
    const r = await api(`/api/v1/series/${seriesId}/map-file`, {
      method: 'POST',
      body: JSON.stringify({ filename, issuesSpec: spec.trim() }),
    });
    toast(`Marked ${r.marked} issue(s) as Downloaded!`, 'success');
    refreshBadges();
    renderSeriesDetail(seriesId);
  } catch (e) { toast(e.message, 'error'); }
}

async function deleteSeriesFile(seriesId, filename) {
  if (!confirm(`Delete "${filename}" from your Comics library?`)) return;
  try {
    await api(`/api/v1/series/${seriesId}/file?filename=${encodeURIComponent(filename)}`, { method: 'DELETE' });
    toast(`Deleted ${filename}`, 'success');
    refreshBadges();
    renderSeriesDetail(seriesId);
  } catch (e) { toast(e.message, 'error'); }
}

async function bulkMarkSeriesIssues(seriesId, status) {
  try {
    const r = await api('/api/v1/issues/status', {
      method: 'POST',
      body: JSON.stringify({ comicId: seriesId, issueIds: [], status }),
    });
    toast(`Updated ${r.updated} issue(s) to ${status}`, 'success');
    refreshBadges();
    renderSeriesDetail(seriesId);
  } catch (e) { toast(e.message, 'error'); }
}

async function autoSearchIssue(issueId, label) {
  toast(`Searching Prowlarr for ${label}...`, 'info');
  try {
    const r = await api(`/api/v1/issues/${issueId}/search`, { method: 'POST' });
    toast(r.message || `Search complete for ${label}`, r.grabbed > 0 ? 'success' : (r.alreadyInQueue > 0 ? 'info' : 'warn'));
    refreshBadges();
    if (state.route.startsWith('series/')) renderSeriesDetail(state.seriesId);
  } catch (e) { toast(e.message, 'error'); }
}

function openEditSeriesModal(id, title, monitored, bookType) {
  openModal(`
    <div class="modal-header"><h3>Edit ${esc(title)}</h3><button class="icon-btn" onclick="closeModal()">✕</button></div>
    <div class="modal-body">
      <div class="form-row">
        <label>Monitored</label>
        <label class="form-check"><input id="editMon" type="checkbox" ${monitored?'checked':''}/><span>Monitor this series</span></label>
      </div>
      <div class="form-row">
        <label>Book Type</label>
        <select id="editBT" class="form-select">
          ${['Print','TPB','GN','One-Shot','HC'].map(t => `<option value="${t}" ${t===bookType?'selected':''}>${t}</option>`).join('')}
        </select>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button class="btn btn-primary" onclick="saveEditSeries('${esc(id)}')">Save</button>
    </div>
  `);
}

async function saveEditSeries(id) {
  try {
    await api(`/api/v1/series/${id}`, {
      method: 'PUT',
      body: JSON.stringify({
        monitored: document.getElementById('editMon').checked,
        bookType: document.getElementById('editBT').value,
      }),
    });
    closeModal();
    toast('Series updated!', 'success');
    renderSeriesDetail(id);
  } catch (e) { toast(e.message, 'error'); }
}

function openDeleteSeriesModal(id, title) {
  openModal(`
    <div class="modal-header"><h3>Delete ${esc(title)}</h3><button class="icon-btn" onclick="closeModal()">✕</button></div>
    <div class="modal-body">
      <p style="margin-bottom:14px">Are you sure you want to remove <strong>${esc(title)}</strong> from Comicarr?</p>
      <label class="form-check"><input id="delFilesChk" type="checkbox" /><span>Also delete downloaded comic files on disk</span></label>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button class="btn btn-danger" onclick="confirmDeleteSeries('${esc(id)}')">Delete</button>
    </div>
  `);
}

async function confirmDeleteSeries(id) {
  const delFiles = document.getElementById('delFilesChk').checked;
  try {
    await api(`/api/v1/series/${id}?deleteFiles=${delFiles}`, { method: 'DELETE' });
    closeModal();
    toast('Series deleted.', 'success');
    refreshBadges();
    navigate('comics');
  } catch (e) { toast(e.message, 'error'); }
}

// ---------------------------------------------------------------------------
// 4. LIVE INTERACTIVE SEARCH MODAL (Prowlarr + GetComics + One-Click Grab!)
// ---------------------------------------------------------------------------
let activeReleases = [];
let activeSearchContext = { issueId: null, comicId: null, exactOnly: true, hideLowSeeds: true, minSeeds: 4 };

async function openInteractiveSearch(query, issueId = null, comicId = null) {
  activeSearchContext = { issueId: issueId || null, comicId: comicId || null, exactOnly: true, hideLowSeeds: true, minSeeds: 4 };
  openModal(`
    <div class="modal-header">
      <h3>Interactive Search — ${esc(query)}</h3>
      <button class="icon-btn" onclick="closeModal()">✕</button>
    </div>
    <div class="modal-body">
      <div class="lookup-bar" style="margin-bottom:10px">
        <input id="intSearchInput" value="${esc(query)}" placeholder="Search title + optional year..." />
        ${renderLanguageSelect('intSearchLang', "setSearchLanguage(this.value, () => runInteractiveSearch())")}
        <button class="btn btn-primary" onclick="runInteractiveSearch()">${ICONS.search} Search</button>
      </div>
      <div id="intSearchFilterBar" class="flex-row" style="justify-content:space-between;margin-bottom:12px;font-size:12.5px"></div>
      <div id="intSearchBody" style="padding:36px;text-align:center"><span class="spinner"></span> <span class="muted" style="margin-left:8px">Querying Prowlarr &amp; GetComics...</span></div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Close</button>
    </div>
  `, true);
  document.getElementById('intSearchInput').addEventListener('keydown', e => {
    if (e.key === 'Enter') runInteractiveSearch();
  });
  runInteractiveSearch();
}

async function runInteractiveSearch() {
  const q = document.getElementById('intSearchInput').value.trim();
  const lang = document.getElementById('intSearchLang')?.value || state.searchLanguage || 'english';
  const body = document.getElementById('intSearchBody');
  const fbar = document.getElementById('intSearchFilterBar');
  if (!q) return;
  if (fbar) fbar.innerHTML = '';
  body.innerHTML = `<div style="padding:36px;text-align:center"><span class="spinner"></span> <span class="muted" style="margin-left:8px">Searching Prowlarr &amp; GetComics for "${esc(q)}" (${esc(lang)})...</span></div>`;
  try {
    const cidParam = activeSearchContext.comicId ? `&comicId=${encodeURIComponent(activeSearchContext.comicId)}` : '';
    const res = await api(`/api/v1/release?query=${encodeURIComponent(q)}${cidParam}&language=${encodeURIComponent(lang)}`);
    activeReleases = res.releases || [];
    activeSearchContext.minSeeds = res.minSeeds || 4;
    // Default to exact-only when exact matches exist; show all if 0 exact matches
    activeSearchContext.exactOnly = (res.exactCount || 0) > 0;
    drawInteractiveReleases();
  } catch (e) {
    body.innerHTML = `<div class="empty-state"><h2>Search Failed</h2><p>${esc(e.message)}</p></div>`;
  }
}

function drawInteractiveReleases() {
  const body = document.getElementById('intSearchBody');
  const fbar = document.getElementById('intSearchFilterBar');
  if (!activeReleases.length) {
    if (fbar) fbar.innerHTML = '';
    body.innerHTML = `<div class="empty-state" style="padding:30px"><h2>No releases found</h2><p>Try shortening the search query (e.g. just series name).</p></div>`;
    return;
  }

  const lowSeedCount = activeReleases.filter(r => r.lowSeeds).length;
  const seedFiltered = activeSearchContext.hideLowSeeds ? activeReleases.filter(r => !r.lowSeeds) : activeReleases;
  const exactList = seedFiltered.filter(r => r.matchType === 'exact' || r.matchType === 'tpb');
  const otherCount = seedFiltered.length - exactList.length;
  const shown = activeSearchContext.exactOnly && exactList.length > 0 ? exactList : seedFiltered;

  if (fbar) {
    fbar.innerHTML = `
      <span class="muted">Showing <strong>${shown.length}</strong> of ${activeReleases.length} results (${exactList.length} exact match${exactList.length===1?'':'es'}${lowSeedCount>0 ? `, ${lowSeedCount} low-seed &lt;${activeSearchContext.minSeeds} blocked` : ''})</span>
      <div class="flex-row" style="gap:14px">
        ${lowSeedCount > 0 ? `
          <label class="form-check" style="font-size:12.5px">
            <input type="checkbox" ${activeSearchContext.hideLowSeeds?'checked':''} onchange="activeSearchContext.hideLowSeeds=this.checked; drawInteractiveReleases()" />
            <span>Hide low-seed (&lt;${activeSearchContext.minSeeds})</span>
          </label>
        ` : ''}
        ${otherCount > 0 ? `
          <label class="form-check" style="font-size:12.5px">
            <input type="checkbox" ${activeSearchContext.exactOnly?'checked':''} onchange="activeSearchContext.exactOnly=this.checked; drawInteractiveReleases()" />
            <span>Hide spinoffs / other series</span>
          </label>
        ` : ''}
      </div>
    `;
  }

  if (!shown.length) {
    body.innerHTML = `<div class="empty-state" style="padding:30px"><h2>No healthy releases found</h2><p>All ${lowSeedCount} matching torrent(s) had fewer than ${activeSearchContext.minSeeds} seeders and were blocked.</p></div>`;
    return;
  }

  body.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th style="width:72px">Source</th>
          <th style="width:94px">Match</th>
          <th>Title</th>
          <th>Indexer</th>
          <th style="width:82px">Size</th>
          <th style="width:68px">Peers</th>
          <th style="width:82px">Format</th>
          <th style="width:88px;text-align:right">Action</th>
        </tr>
      </thead>
      <tbody>
        ${shown.map(r => {
          const i = activeReleases.indexOf(r);
          const matchBadge = r.matchType === 'exact'
            ? `<span class="badge badge-green">Exact</span>`
            : (r.matchType === 'tpb' ? `<span class="badge badge-blue">TPB / Vol</span>` : `<span class="badge badge-gray">Other</span>`);
          const warnBadges = [
            r.exactYearMatch ? `<span class="badge badge-green" title="Matches requested series year">Year Match</span>` : '',
            r.yearWarning ? `<span class="badge badge-orange" title="Release year differs from this series run">Year?</span>` : '',
            r.language && r.language !== 'english' ? `<span class="badge badge-orange">${esc(r.language.toUpperCase())}</span>` : `<span class="badge badge-gray">EN</span>`,
            r.lowSeeds ? `<span class="badge badge-red" title="Blocked: fewer than ${activeSearchContext.minSeeds} seeders">Low Seeds</span>` : '',
            r.blocklisted ? `<span class="badge badge-red" title="Previously stalled/failed">Blocklisted</span>` : '',
          ].filter(Boolean).join(' ');
          return `
            <tr>
              <td><span class="badge ${r.protocol==='ddl'?'badge-green':'badge-blue'}">${r.protocol==='ddl'?'DDL':'Torrent'}</span></td>
              <td>${matchBadge}${warnBadges ? `<div style="margin-top:3px">${warnBadges}</div>` : ''}</td>
              <td style="word-break:break-word">
                ${r.infoUrl ? `<a href="${esc(r.infoUrl)}" target="_blank" rel="noopener">${esc(r.title)}</a>` : esc(r.title)}
                ${r.description ? `<div class="muted" style="font-size:11.5px;margin-top:2px">${esc(r.description)}</div>` : ''}
              </td>
              <td class="muted">${esc(r.indexer)}</td>
              <td>${r.size ? fmtBytes(r.size) : esc(r.sizeLabel || '—')}</td>
              <td>${r.seeders != null ? `<span class="badge ${!r.lowSeeds?'badge-green':'badge-red'}">${r.seeders}/${r.leechers??0}</span>` : '<span class="muted">—</span>'}</td>
              <td><span class="badge badge-purple">${esc(r.format)}</span></td>
              <td style="text-align:right">
                <button class="btn btn-primary btn-sm" id="grabBtn_${i}" ${r.lowSeeds ? 'disabled title="Blocked: minimum 4 seeders required"' : ''} onclick="grabInteractiveRelease(${i})">${ICONS.download} Grab</button>
              </td>
            </tr>`;
        }).join('')}
      </tbody>
    </table>`;
}

async function grabInteractiveRelease(idx) {
  const r = activeReleases[idx];
  if (!r) return;
  const btn = document.getElementById(`grabBtn_${idx}`);
  btn.disabled = true;
  btn.textContent = 'Sending...';
  try {
    const resp = await api('/api/v1/release/grab', {
      method: 'POST',
      body: JSON.stringify({
        protocol: r.protocol,
        title: r.title,
        downloadUrl: r.downloadUrl,
        magnetUrl: r.magnetUrl,
        infoUrl: r.infoUrl,
        issueId: activeSearchContext.issueId,
        comicId: activeSearchContext.comicId,
        seeders: r.seeders,
      }),
    });
    btn.className = 'btn btn-success btn-sm';
    btn.textContent = 'Grabbed';
    toast(resp.message || 'Release grabbed!', 'success');
    refreshBadges();
  } catch (e) {
    btn.disabled = false;
    btn.textContent = 'Grab';
    toast(e.message, 'error');
  }
}

// ---------------------------------------------------------------------------
// 5. CALENDAR (Weekly Pull-list + Series Release Calendar)
// ---------------------------------------------------------------------------
async function renderCalendar() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  const d = state.calDate;
  const monthLabel = d.toLocaleString('default', { month: 'long', year: 'numeric' });

  tb.innerHTML = `
    <button class="tb-btn" onclick="state.calDate=new Date(state.calDate.getFullYear(),state.calDate.getMonth()-1,1); renderCalendar()">◀<span>Prev</span></button>
    <button class="tb-btn" onclick="state.calDate=new Date(); renderCalendar()">${ICONS.calendar}<span>Today</span></button>
    <button class="tb-btn" onclick="state.calDate=new Date(state.calDate.getFullYear(),state.calDate.getMonth()+1,1); renderCalendar()">▶<span>Next</span></button>
    <div class="tb-sep"></div>
    <span style="font-size:16px;font-weight:500;color:#fff">${monthLabel}</span>
    <div class="tb-spacer"></div>
    <span class="badge badge-green">Downloaded</span>
    <span class="badge badge-red">Monitored</span>
    <span class="badge badge-blue">Upcoming / Pull-List</span>
  `;

  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  try {
    const events = await api('/api/v1/calendar');
    const byDate = {};
    events.forEach(ev => {
      if (!byDate[ev.date]) byDate[ev.date] = [];
      byDate[ev.date].push(ev);
    });

    const year = d.getFullYear(), month = d.getMonth();
    const firstDay = new Date(year, month, 1);
    const startOffset = firstDay.getDay();
    const startDate = new Date(year, month, 1 - startOffset);
    const todayStr = new Date().toISOString().slice(0, 10);

    const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    let cells = days.map(dn => `<div class="cal-head">${dn}</div>`).join('');
    for (let i = 0; i < 42; i++) {
      const cur = new Date(startDate.getFullYear(), startDate.getMonth(), startDate.getDate() + i);
      const iso = `${cur.getFullYear()}-${String(cur.getMonth()+1).padStart(2,'0')}-${String(cur.getDate()).padStart(2,'0')}`;
      const evs = byDate[iso] || [];
      const cls = [
        'cal-cell',
        cur.getMonth() !== month ? 'other-month' : '',
        iso === todayStr ? 'today' : '',
      ].join(' ');
      cells += `
        <div class="${cls}">
          <div class="cal-day-num">${cur.getDate()}</div>
          ${evs.slice(0, 5).map(ev => {
            const st = (ev.status || '').toLowerCase();
            const ecls = st === 'downloaded' ? 'downloaded' : (st === 'wanted' ? 'wanted' : '');
            const action = ev.inLibrary && ev.comicId ? `navigate('series/${jsq(ev.comicId)}')` : `openInteractiveSearch('${jsq(ev.title + ' ' + ev.issueNumber)}')`;
            return `<div class="cal-event ${ecls}" title="${esc(ev.title)} #${esc(ev.issueNumber)} (${esc(ev.publisher)})" onclick="${action}">${esc(ev.title)} #${esc(ev.issueNumber)}</div>`;
          }).join('')}
          ${evs.length > 5 ? `<div class="muted" style="font-size:11px">+${evs.length - 5} more</div>` : ''}
        </div>`;
    }
    ct.innerHTML = `<div class="cal-grid">${cells}</div>`;
  } catch (e) {
    ct.innerHTML = `<div class="empty-state"><h2>Calendar Error</h2><p>${esc(e.message)}</p></div>`;
  }
}

// ---------------------------------------------------------------------------
// 6. ACTIVITY (Queue, History, Blocklist)
// ---------------------------------------------------------------------------
async function renderActivityQueue() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  tb.innerHTML = `
    <button class="tb-btn" onclick="loadQueueTable()">${ICONS.refresh}<span>Refresh</span></button>
    <button class="tb-btn" onclick="runTaskQuick('forceProcess','Post-processing completed downloads...')">${ICONS.folder}<span>Import Completed</span></button>
    <div class="tb-spacer"></div>
    <span class="muted" style="font-size:12px">Auto-refreshes every 4s · qBittorrent category: <code>mylar</code> + GetComics DDL</span>
  `;
  ct.innerHTML = `<div id="queueContainer" style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  await loadQueueTable();
  state.queueTimer = setInterval(loadQueueTable, 4000);
}

async function loadQueueTable() {
  const box = document.getElementById('queueContainer');
  if (!box) return;
  try {
    const items = await api('/api/v1/queue');
    state.queueCount = items.length;
    renderSidebar();
    if (!items.length) {
      box.innerHTML = `<div class="empty-state"><h2>Queue is empty</h2><p>Active comic torrents in qBittorrent (<code>mylar</code> category) and GetComics DDL downloads appear here in real time.</p></div>`;
      return;
    }
    box.innerHTML = `
      <table class="data-table">
        <thead><tr>
          <th style="width:76px">Protocol</th>
          <th>Title</th>
          <th style="width:120px">Status</th>
          <th style="width:180px">Progress</th>
          <th style="width:110px">Speed</th>
          <th style="width:80px">ETA</th>
          <th style="width:110px;text-align:right">Actions</th>
        </tr></thead>
        <tbody>
          ${items.map(q => {
            const rawSt = (q.status || '').toLowerCase();
            const isPaused = rawSt.includes('stopped') || rawSt.includes('paused');
            const stMap = {
              metadl: ['Fetching Metadata (No Peers)', 'badge-red'],
              stalleddl: ['Stalled (No Peers)', 'badge-orange'],
              downloading: ['Downloading', 'badge-blue'],
              forceddl: ['Downloading', 'badge-blue'],
              uploading: ['Seeding', 'badge-green'],
              stalledup: ['Seeding (Idle)', 'badge-green'],
              stoppeddl: ['Paused', 'badge-gray'],
              pauseddl: ['Paused', 'badge-gray'],
              stoppedup: ['Completed', 'badge-green'],
              pausedup: ['Completed', 'badge-green'],
            };
            const [stLabel, stCls] = stMap[rawSt] || [q.status || 'Active', q.progress >= 100 ? 'badge-green' : 'badge-orange'];
            return `
            <tr>
              <td><span class="badge ${q.protocol==='ddl'?'badge-green':'badge-blue'}">${q.protocol==='ddl'?'DDL':'Torrent'}</span></td>
              <td style="word-break:break-word"><strong style="color:#fff">${esc(q.title)}</strong><div class="muted" style="font-size:11.5px">${fmtBytes(q.downloaded)} / ${fmtBytes(q.size)}</div></td>
              <td><span class="badge ${stCls}">${esc(stLabel)}</span></td>
              <td>
                <div class="progress-track"><div class="progress-fill ${q.progress>=100?'green':''}" style="width:${q.progress}%"></div></div>
                <div class="muted" style="font-size:11px;margin-top:3px">${q.progress}%</div>
              </td>
              <td>${q.speed ? fmtBytes(q.speed) + '/s' : '—'}</td>
              <td>${fmtEta(q.eta)}</td>
              <td style="text-align:right;white-space:nowrap">
                ${q.protocol==='torrent' && (rawSt==='metadl' || rawSt==='stalleddl') ? `<button class="icon-btn" title="Blocklist dead torrent & retry next release" onclick="blocklistRetryItem('${jsq(q.id)}','${jsq(q.title)}')">${ICONS.refresh}</button>` : ''}
                ${q.protocol==='torrent' ? `<button class="icon-btn" title="${isPaused?'Resume':'Pause'}" onclick="queueAction('${jsq(q.id)}','${isPaused?'start':'stop'}')">${isPaused ? ICONS.play : ICONS.pause}</button>` : ''}
                <button class="icon-btn" title="Remove" onclick="removeQueueItem('${jsq(q.id)}')">${ICONS.trash}</button>
              </td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>`;
  } catch (e) {
    box.innerHTML = `<div class="empty-state"><h2>Queue Error</h2><p>${esc(e.message)}</p></div>`;
  }
}

async function queueAction(id, action) {
  try { await api(`/api/v1/queue/${id}/${action}`, { method: 'POST' }); loadQueueTable(); }
  catch (e) { toast(e.message, 'error'); }
}

async function removeQueueItem(id) {
  if (!confirm('Remove this download from queue?')) return;
  try { await api(`/api/v1/queue/${id}`, { method: 'DELETE' }); toast('Removed from queue', 'success'); loadQueueTable(); }
  catch (e) { toast(e.message, 'error'); }
}

async function blocklistRetryItem(id, title) {
  toast(`Blocklisting stalled torrent and searching alternative...`, 'info');
  try {
    const r = await api(`/api/v1/queue/${id}/blocklist-retry?title=${encodeURIComponent(title)}`, { method: 'POST' });
    toast(r.retry?.message || `Blocklisted "${title}"`, 'success');
    loadQueueTable();
    refreshBadges();
  } catch (e) { toast(e.message, 'error'); }
}

async function renderActivityHistory() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  tb.innerHTML = `<button class="tb-btn" onclick="renderActivityHistory()">${ICONS.refresh}<span>Refresh</span></button>`;
  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  const rows = await api('/api/v1/history');
  if (!rows.length) {
    ct.innerHTML = `<div class="empty-state"><h2>No download history yet</h2><p>Snatched and imported comic issues will be logged here.</p></div>`;
    return;
  }
  ct.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Comic</th><th>Issue</th><th>Status</th><th>Provider</th><th>Size</th><th>Date</th></tr></thead>
      <tbody>
        ${rows.map(r => `
          <tr>
            <td><a href="#series/${esc(r.comicId)}" onclick="navigate('series/${esc(r.comicId)}');return false">${esc(r.comicName)}</a></td>
            <td>#${esc(r.issueNumber)}</td>
            <td>${statusBadge(r.status)}</td>
            <td class="muted">${esc(r.provider)}</td>
            <td class="muted">${esc(r.size || '—')}</td>
            <td class="muted">${esc(r.date)}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

async function renderActivityBlocklist() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  tb.innerHTML = `
    <button class="tb-btn" onclick="renderActivityBlocklist()">${ICONS.refresh}<span>Refresh</span></button>
    <button class="tb-btn" onclick="clearBlocklistNow()">${ICONS.trash}<span>Clear Blocklist</span></button>
  `;
  const rows = await api('/api/v1/blocklist');
  if (!rows.length) {
    ct.innerHTML = `<div class="empty-state"><h2>Blocklist is empty</h2><p>Stalled (0-peer) or failed comic torrents are automatically blocklisted here so Comicarr never re-downloads them.</p></div>`;
    return;
  }
  ct.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Comic</th><th>Reason</th><th>Provider</th><th>Release</th><th>Date</th></tr></thead>
      <tbody>
        ${rows.map(r => `<tr><td>${esc(r.ComicName)}</td><td><span class="badge badge-red">${esc(r.Status || 'Failed')}</span></td><td>${esc(r.Provider)}</td><td>${esc(r.NZBName || r.ID)}</td><td class="muted">${esc(r.DateFailed)}</td></tr>`).join('')}
      </tbody>
    </table>`;
}

async function clearBlocklistNow() {
  if (!confirm('Clear all entries from the blocklist?')) return;
  try { await api('/api/v1/blocklist', { method: 'DELETE' }); toast('Blocklist cleared', 'success'); renderActivityBlocklist(); }
  catch (e) { toast(e.message, 'error'); }
}

// ---------------------------------------------------------------------------
// 7. WANTED (Missing / Cutoff Unmet)
// ---------------------------------------------------------------------------
async function renderWantedMissing() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  tb.innerHTML = `
    <button class="tb-btn" onclick="runTaskQuick('forceSearch','Searching all monitored missing issues...')">${ICONS.search}<span>Search All</span></button>
    <button class="tb-btn" onclick="renderWantedMissing()">${ICONS.refresh}<span>Refresh</span></button>
  `;
  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  const rows = await api('/api/v1/wanted/missing');
  state.wantedCount = rows.length;
  renderSidebar();
  if (!rows.length) {
    ct.innerHTML = `<div class="empty-state"><h2>No missing monitored issues!</h2><p>All monitored issues are either downloaded or no series are currently monitored.</p></div>`;
    return;
  }
  ct.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Series</th><th>Issue</th><th>Title</th><th>Publisher</th><th>Release Date</th><th style="text-align:right">Search</th></tr></thead>
      <tbody>
        ${rows.map(i => `
          <tr>
            <td><a href="#series/${esc(i.comicId)}" onclick="navigate('series/${esc(i.comicId)}');return false"><strong>${esc(i.comicName)}</strong></a> <span class="muted">(${esc(i.year)})</span></td>
            <td>#${esc(i.issueNumber)}</td>
            <td>${esc(i.title)}</td>
            <td class="muted">${esc(i.publisher)}</td>
            <td class="muted">${esc((i.releaseDate || '').slice(0,10) || '—')}</td>
            <td style="text-align:right;white-space:nowrap">
              <button class="icon-btn" title="Auto Search" onclick="autoSearchIssue('${jsq(i.id)}','${jsq(i.comicName + ' #' + i.issueNumber)}')">${ICONS.search}</button>
              <button class="icon-btn" title="Interactive Search" onclick="openInteractiveSearch('${jsq(i.comicName + ' ' + i.issueNumber)}', '${jsq(i.id)}', '${jsq(i.comicId)}')">${ICONS.userSearch}</button>
            </td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

async function renderWantedCutoff() {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  tb.innerHTML = `<button class="tb-btn" onclick="renderWantedCutoff()">${ICONS.refresh}<span>Refresh</span></button>`;
  const rows = await api('/api/v1/wanted/cutoff');
  if (!rows.length) {
    ct.innerHTML = `<div class="empty-state"><h2>All downloaded comics meet CBZ cutoff!</h2><p>Non-CBZ archives (e.g., CBR or PDF) that can be upgraded appear here.</p></div>`;
    return;
  }
  ct.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Series</th><th>Issue</th><th>Format</th><th>Size</th><th>File</th><th style="text-align:right">Search</th></tr></thead>
      <tbody>
        ${rows.map(i => `
          <tr>
            <td><a href="#series/${esc(i.comicId)}" onclick="navigate('series/${esc(i.comicId)}');return false">${esc(i.comicName)}</a></td>
            <td>#${esc(i.issueNumber)}</td>
            <td><span class="badge badge-orange">${esc(i.format)}</span></td>
            <td>${fmtBytes(i.size)}</td>
            <td class="muted">${esc(i.location)}</td>
            <td style="text-align:right"><button class="icon-btn" onclick="openInteractiveSearch('${jsq(i.comicName + ' ' + i.issueNumber)}','${jsq(i.id)}','${jsq(i.comicId)}')">${ICONS.userSearch}</button></td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

// ---------------------------------------------------------------------------
// 8. SETTINGS (Exact Servarr Cards & Subpages)
// ---------------------------------------------------------------------------
function renderSettingsHome() {
  document.getElementById('toolbar').innerHTML = `<span style="color:#fff;font-weight:500">Settings</span>`;
  document.getElementById('content').innerHTML = `
    <div class="settings-grid">
      <div class="settings-home-card" onclick="navigate('settings/media')"><h3>Media Management</h3><p>Root folders, comic naming formats, copy/move post-processing, and folder monitor.</p></div>
      <div class="settings-home-card" onclick="navigate('settings/profiles')"><h3>Profiles</h3><p>Quality preferences, HD-upscaled GetComics priority, min seeders, and ignored words.</p></div>
      <div class="settings-home-card" onclick="navigate('settings/indexers')"><h3>Indexers</h3><p>Prowlarr-synced Torznab indexers, GetComics DDL, and RSS/search intervals.</p></div>
      <div class="settings-home-card" onclick="navigate('settings/clients')"><h3>Download Clients</h3><p>qBittorrent connection, category, download paths, and DDL download folder.</p></div>
      <div class="settings-home-card" onclick="navigate('settings/connect')"><h3>Connect</h3><p>Jellyfin library refresh notifications and Discord / Telegram / Pushover alerts.</p></div>
      <div class="settings-home-card" onclick="navigate('settings/metadata')"><h3>Metadata</h3><p>ComicVine API key, ComicInfo.xml ComicTagger embedding, and local covers.</p></div>
      <div class="settings-home-card" onclick="navigate('settings/general')"><h3>General</h3><p>Ports, API key, log level, startup backups, and classic Mylar3 engine link.</p></div>
    </div>`;
}

async function renderSettingsSection(sec) {
  const tb = document.getElementById('toolbar');
  const ct = document.getElementById('content');
  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  const cfg = await api('/api/v1/settings');

  tb.innerHTML = `
    <button class="tb-btn" onclick="saveSettingsSection('${sec}')">${ICONS.save}<span>Save Changes</span></button>
    <div class="tb-sep"></div>
    <button class="tb-btn" onclick="runTaskQuick('restartEngine','Restarting Mylar3 engine...')">${ICONS.refresh}<span>Restart Engine</span></button>
  `;

  if (sec === 'media') {
    const m = cfg.mediaManagement;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">Comic Naming &amp; Post-Processing</div>
        <div class="panel-body">
          <div class="form-row"><label>Comics Root Folder</label><input id="f_destinationDir" class="form-input" value="${esc(m.destinationDir)}" /></div>
          <div class="form-row"><label>Series Folder Format</label><input id="f_folderFormat" class="form-input" value="${esc(m.folderFormat)}" /></div>
          <div class="form-row"><label>Issue File Format</label><input id="f_fileFormat" class="form-input" value="${esc(m.fileFormat)}" /></div>
          <div class="form-row"><label>Rename Comics</label><label class="form-check"><input id="f_renameFiles" type="checkbox" ${m.renameFiles?'checked':''}/><span>Automatically rename downloaded issues</span></label></div>
          <div class="form-row"><label>Post-Processing Mode</label>
            <select id="f_fileOpts" class="form-select">
              <option value="copy" ${m.fileOpts==='copy'?'selected':''}>Copy (Recommended — keeps qBittorrent seeding)</option>
              <option value="move" ${m.fileOpts==='move'?'selected':''}>Move</option>
            </select>
          </div>
          <div class="form-row"><label>Folder Monitor Path</label><input id="f_checkFolder" class="form-input" value="${esc(m.checkFolder)}" /></div>
          <div class="form-row"><label>Monitor Scan Interval (min)</label><input id="f_downloadScanInterval" type="number" class="form-input" value="${m.downloadScanInterval}" /></div>
          <div class="form-row"><label>Auto-Monitor Upcoming</label><label class="form-check"><input id="f_autowantUpcoming" type="checkbox" ${m.autowantUpcoming?'checked':''}/><span>Automatically monitor new weekly releases</span></label></div>
          <div class="form-row"><label>Auto-Monitor All Back Issues</label><label class="form-check"><input id="f_autowantAll" type="checkbox" ${m.autowantAll?'checked':''}/><span>Automatically monitor all past issues by default in engine</span></label></div>
          <div class="form-row"><label>Include Annuals</label><label class="form-check"><input id="f_annualsOn" type="checkbox" ${m.annualsOn?'checked':''}/><span>Integrate Annuals into series</span></label></div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-header">Root Folders</div>
        <div class="panel-body">
          <table class="data-table">
            <thead><tr><th>Path</th><th>Free Space</th><th>Status</th></tr></thead>
            <tbody>${m.rootFolders.map(r => `<tr><td><code>${esc(r.path)}</code></td><td>${fmtBytes(r.freeSpace)}</td><td>${r.accessible?'<span class="badge badge-green">Accessible</span>':'<span class="badge badge-red">Missing</span>'}</td></tr>`).join('')}</tbody>
          </table>
        </div>
      </div>`;
  } else if (sec === 'profiles') {
    const p = cfg.profiles;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">Quality &amp; Release Profiles</div>
        <div class="panel-body">
          <div class="form-row"><label>Prefer HD-Upscaled (GetComics)</label><label class="form-check"><input id="f_ddlPreferUpscaled" type="checkbox" ${p.ddlPreferUpscaled?'checked':''}/><span>Prefer higher-resolution digital/upscaled releases</span></label></div>
          <div class="form-row"><label>Prioritize Packs</label><label class="form-check"><input id="f_packPriority" type="checkbox" ${p.packPriority?'checked':''}/><span>Prefer full run / story arc packs when available</span></label></div>
          <div class="form-row"><label>Minimum Seeders</label><input id="f_minSeeds" type="number" class="form-input" value="${p.minSeeds}" /></div>
          <div class="form-row"><label>Ignored Words</label><input id="f_ignoreSearchWords" class="form-input" value="${esc(p.ignoreSearchWords)}" /></div>
          <div class="form-row"><label>Failed Download Handling</label><label class="form-check"><input id="f_failedDownloadHandling" type="checkbox" ${p.failedDownloadHandling?'checked':''}/><span>Blocklist failed releases and retry alternatives</span></label></div>
        </div>
      </div>`;
  } else if (sec === 'indexers') {
    const ix = cfg.indexers;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">
          <span>Active Indexers (Synced via Prowlarr + GetComics DDL)</span>
          <button class="btn btn-primary btn-sm" onclick="syncProwlarrNow()">${ICONS.refresh} Sync from Prowlarr</button>
        </div>
        <div class="panel-body">
          <div class="card-tiles">
            <div class="tile-card ${ix.enableGetcomics?'':'disabled'}">
              <div class="tile-title">GetComics (DDL)</div>
              <div class="tile-sub">Direct Download · Built-in Comic Source</div>
              <div><span class="badge ${ix.enableGetcomics?'badge-green':'badge-gray'}">${ix.enableGetcomics?'Enabled':'Disabled'}</span></div>
            </div>
            ${ix.torznabs.map(t => `
              <div class="tile-card accent ${t.enabled?'':'disabled'}">
                <div class="tile-title">${esc(t.name)}</div>
                <div class="tile-sub">${esc(t.host)}</div>
                <div><span class="badge badge-blue">Torznab · Cat ${esc(t.categories)}</span></div>
              </div>
            `).join('')}
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-header">Indexer &amp; Search Options</div>
        <div class="panel-body">
          <div class="form-row"><label>Enable Torznab (Prowlarr)</label><label class="form-check"><input id="f_enableTorznab" type="checkbox" ${ix.enableTorznab?'checked':''}/><span>Use Prowlarr synced comic indexers</span></label></div>
          <div class="form-row"><label>Enable GetComics DDL</label><label class="form-check"><input id="f_enableGetcomics" type="checkbox" ${ix.enableGetcomics?'checked':''}/><span>Search &amp; download directly from GetComics</span></label></div>
          <div class="form-row"><label>Enable RSS Sync</label><label class="form-check"><input id="f_enableRss" type="checkbox" ${ix.enableRss?'checked':''}/><span>Periodically check indexer RSS feeds</span></label></div>
          <div class="form-row"><label>RSS Interval (min)</label><input id="f_rssInterval" type="number" class="form-input" value="${ix.rssInterval}" /></div>
          <div class="form-row"><label>Monitored Search Interval (min)</label><input id="f_searchInterval" type="number" class="form-input" value="${ix.searchInterval}" /></div>
        </div>
      </div>`;
  } else if (sec === 'clients') {
    const dc = cfg.downloadClients;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">
          <span>Download Clients</span>
          <button class="btn btn-sm" onclick="testQbitNow()">Test qBittorrent</button>
        </div>
        <div class="panel-body">
          <div class="card-tiles" style="margin-bottom:20px">
            <div class="tile-card">
              <div class="tile-title">qBittorrent</div>
              <div class="tile-sub">${esc(dc.qbittorrentHost)} · Category: <strong>${esc(dc.qbittorrentLabel)}</strong></div>
              <div><span class="badge badge-green">Torrent Client</span></div>
            </div>
            <div class="tile-card accent">
              <div class="tile-title">Direct Download (DDL)</div>
              <div class="tile-sub">${esc(dc.ddlLocation)}</div>
              <div><span class="badge badge-blue">GetComics Engine</span></div>
            </div>
          </div>
          <div class="form-row"><label>qBittorrent Host</label><input id="f_qbittorrentHost" class="form-input" value="${esc(dc.qbittorrentHost)}" /></div>
          <div class="form-row"><label>Username</label><input id="f_qbittorrentUsername" class="form-input" value="${esc(dc.qbittorrentUsername)}" /></div>
          <div class="form-row"><label>Password</label><input id="f_qbittorrentPassword" type="password" class="form-input" placeholder="${dc.qbittorrentPasswordSet?'(unchanged — saved)':'Enter password'}" /></div>
          <div class="form-row"><label>Category / Label</label><input id="f_qbittorrentLabel" class="form-input" value="${esc(dc.qbittorrentLabel)}" /></div>
          <div class="form-row"><label>Torrent Download Folder</label><input id="f_qbittorrentFolder" class="form-input" value="${esc(dc.qbittorrentFolder)}" /></div>
          <div class="form-row"><label>DDL Download Folder</label><input id="f_ddlLocation" class="form-input" value="${esc(dc.ddlLocation)}" /></div>
        </div>
      </div>`;
  } else if (sec === 'connect') {
    const cn = cfg.connect;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">
          <span>Jellyfin Integration</span>
          <button class="btn btn-sm" onclick="testJellyfinNow()">Test &amp; Trigger Scan</button>
        </div>
        <div class="panel-body">
          <div class="form-row"><label>Enable Jellyfin</label><label class="form-check"><input id="f_jellyfinEnabled" type="checkbox" ${cn.jellyfinEnabled?'checked':''}/><span>Enable Jellyfin library refresh connection</span></label></div>
          <div class="form-row"><label>Jellyfin Server URL</label><input id="f_jellyfinUrl" class="form-input" value="${esc(cn.jellyfinUrl)}" /></div>
          <div class="form-row"><label>Jellyfin API Key</label>
            <div>
              <input id="f_jellyfinApiKey" type="password" class="form-input" placeholder="${cn.jellyfinApiKeySet?'(saved — leave blank to keep)':'Optional: Jellyfin Dashboard -> API Keys'}" />
              <div class="form-help">Create a key in Jellyfin Dashboard → API Keys so Comicarr can trigger library scans directly.</div>
            </div>
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-header">Discord Notifications</div>
        <div class="panel-body">
          <div class="form-row"><label>Enable Discord</label><label class="form-check"><input id="f_discordEnabled" type="checkbox" ${cn.discordEnabled?'checked':''}/><span>Send snatch &amp; download alerts to Discord</span></label></div>
          <div class="form-row"><label>Webhook URL</label><input id="f_discordWebhook" class="form-input" value="${esc(cn.discordWebhook === 'None' ? '' : cn.discordWebhook)}" /></div>
        </div>
      </div>`;
  } else if (sec === 'metadata') {
    const md = cfg.metadata;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">ComicVine &amp; ComicTagger (ComicInfo.xml for Jellyfin)</div>
        <div class="panel-body">
          <div class="form-row"><label>ComicVine API Key</label>
            <div>
              <input id="f_comicvineApi" type="password" class="form-input" placeholder="${md.comicvineKeySet?'(configured — leave blank to keep)':'Paste free key from comicvine.gamespot.com/api'}" />
              <div class="form-help">Status: ${md.comicvineKeySet?'<span class="badge badge-green">Configured</span>':'<span class="badge badge-red">Not Set</span>'}</div>
            </div>
          </div>
          <div class="form-row"><label>Embed ComicInfo.xml</label><label class="form-check"><input id="f_enableMeta" type="checkbox" ${md.enableMeta?'checked':''}/><span>Tag downloaded CBZ files with ComicInfo.xml for Jellyfin Bookshelf</span></label></div>
          <div class="form-row"><label>Save Local cover.jpg</label><label class="form-check"><input id="f_comicCoverLocal" type="checkbox" ${md.comicCoverLocal?'checked':''}/><span>Save series cover image inside comic folder</span></label></div>
          <div class="form-row"><label>Save series.json</label><label class="form-check"><input id="f_seriesMetadataLocal" type="checkbox" ${md.seriesMetadataLocal?'checked':''}/><span>Save series metadata JSON locally</span></label></div>
          <div class="form-row"><label>UnRAR Path (Optional)</label><input id="f_unrarCmd" class="form-input" value="${esc(md.unrarCmd==='None'?'':md.unrarCmd)}" placeholder="C:\\Program Files\\WinRAR\\UnRAR.exe (for CBR -> CBZ)" /></div>
        </div>
      </div>`;
  } else if (sec === 'general') {
    const g = cfg.general;
    ct.innerHTML = `
      <div class="panel">
        <div class="panel-header">Host &amp; Security</div>
        <div class="panel-body">
          <div class="form-row"><label>Comicarr Web UI Port</label><input class="form-input" value="${g.port}" disabled /></div>
          <div class="form-row"><label>Mylar3 Engine Port</label><input class="form-input" value="${g.enginePort} (loopback)" disabled /></div>
          <div class="form-row"><label>API Key (for Prowlarr)</label>
            <div class="flex-row">
              <input id="apiKeyField" class="form-input" value="${esc(g.apiKey)}" readonly />
              <button class="btn btn-sm" onclick="navigator.clipboard.writeText(document.getElementById('apiKeyField').value); toast('API key copied!','success')">Copy</button>
            </div>
          </div>
          <div class="form-row"><label>Log Level</label>
            <select id="f_logLevel" class="form-select">
              <option value="0" ${g.logLevel===0?'selected':''}>Errors Only</option>
              <option value="1" ${g.logLevel===1?'selected':''}>Info (Default)</option>
              <option value="2" ${g.logLevel===2?'selected':''}>Debug</option>
            </select>
          </div>
          <div class="form-row"><label>Backup on Startup</label><label class="form-check"><input id="f_backupOnStart" type="checkbox" ${g.backupOnStart?'checked':''}/><span>Create automatic DB backup when engine starts</span></label></div>
          <div class="form-row"><label>Classic Mylar3 UI</label><a href="${esc(g.classicUiUrl)}" target="_blank" rel="noopener">${esc(g.classicUiUrl)} ↗</a></div>
        </div>
      </div>`;
  }
}

async function saveSettingsSection(sec) {
  const map = { media: 'mediaManagement', profiles: 'profiles', indexers: 'indexers', clients: 'downloadClients', connect: 'connect', metadata: 'metadata', general: 'general' };
  const payload = {};
  document.querySelectorAll('[id^="f_"]').forEach(el => {
    const key = el.id.slice(2);
    if (el.type === 'checkbox') payload[key] = el.checked;
    else if (el.type === 'number') payload[key] = Number(el.value);
    else if (el.type === 'password') { if (el.value.trim()) payload[key] = el.value.trim(); }
    else payload[key] = el.value;
  });
  try {
    const res = await api(`/api/v1/settings/${map[sec]}`, { method: 'PUT', body: JSON.stringify(payload) });
    toast(res.message || 'Settings saved!', 'success');
    refreshBadges();
  } catch (e) { toast(e.message, 'error'); }
}

async function testQbitNow() {
  try { const r = await api('/api/v1/settings/test/qbittorrent', { method: 'POST' }); toast(r.message, 'success'); }
  catch (e) { toast(e.message, 'error'); }
}

async function syncProwlarrNow() {
  try { const r = await api('/api/v1/settings/sync/prowlarr', { method: 'POST' }); toast(r.message, 'success'); setTimeout(() => renderSettingsSection('indexers'), 2500); }
  catch (e) { toast(e.message, 'error'); }
}

async function testJellyfinNow() {
  try {
    const payload = {
      jellyfinUrl: document.getElementById('f_jellyfinUrl')?.value,
      jellyfinApiKey: document.getElementById('f_jellyfinApiKey')?.value,
    };
    const r = await api('/api/v1/settings/test/jellyfin', { method: 'POST', body: JSON.stringify(payload) });
    toast(r.message, 'success');
  } catch (e) { toast(e.message, 'error'); }
}

// ---------------------------------------------------------------------------
// 9. SYSTEM (Status, Tasks, Backup, Logs)
// ---------------------------------------------------------------------------
async function renderSystemStatus() {
  document.getElementById('toolbar').innerHTML = `<button class="tb-btn" onclick="renderSystemStatus()">${ICONS.refresh}<span>Refresh</span></button>`;
  const ct = document.getElementById('content');
  ct.innerHTML = `<div style="padding:40px;text-align:center"><span class="spinner"></span></div>`;
  const st = await api('/api/v1/system/status');
  state.healthCount = (st.health || []).length;
  renderSidebar();

  ct.innerHTML = `
    <div class="panel">
      <div class="panel-header">Health</div>
      <div class="panel-body">
        ${st.health.length === 0
          ? `<span class="badge badge-green">All systems healthy</span> <span class="muted" style="margin-left:8px">Mylar3 Engine, ComicVine, qBittorrent ${esc(st.qbittorrentVersion||'')}, Prowlarr, and Comics library folder are all online.</span>`
          : st.health.map(h => `<div style="margin-bottom:8px"><span class="badge ${h.type==='error'?'badge-red':'badge-orange'}">${esc(h.source)}</span> <span style="margin-left:8px">${esc(h.message)}</span></div>`).join('')}
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">Disk Space</div>
      <div class="panel-body">
        <table class="data-table">
          <thead><tr><th>Location</th><th>Label</th><th>Free Space</th><th>Total Space</th><th style="width:240px">Usage</th></tr></thead>
          <tbody>
            ${st.disks.map(d => {
              const usedPct = d.totalSpace ? Math.round(((d.totalSpace - d.freeSpace) / d.totalSpace) * 100) : 0;
              const cls = usedPct > 90 ? 'red' : (usedPct > 75 ? 'orange' : 'green');
              return `<tr><td><code>${esc(d.path)}</code></td><td>${esc(d.label)}</td><td>${fmtBytes(d.freeSpace)}</td><td>${fmtBytes(d.totalSpace)}</td><td><div class="progress-track"><div class="progress-fill ${cls}" style="width:${usedPct}%"></div></div></td></tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">About Comicarr</div>
      <div class="panel-body">
        <table class="data-table">
          <tbody>
            <tr><td style="width:220px" class="muted">Version</td><td>${esc(st.version)}</td></tr>
            <tr><td class="muted">Python Runtime</td><td>Python ${esc(st.pythonVersion)}</td></tr>
            <tr><td class="muted">qBittorrent</td><td>${st.qbittorrentVersion ? `<span class="badge badge-green">${esc(st.qbittorrentVersion)}</span>` : '<span class="badge badge-red">Offline</span>'}</td></tr>
            <tr><td class="muted">Prowlarr</td><td>${st.prowlarrOnline ? '<span class="badge badge-green">Connected</span>' : '<span class="badge badge-orange">Offline</span>'}</td></tr>
            <tr><td class="muted">Data Directory</td><td><code>${esc(st.dataDir)}</code></td></tr>
            <tr><td class="muted">Comics Root Folder</td><td><code>${esc(st.comicsDir)}</code></td></tr>
            <tr><td class="muted">Library Totals</td><td>${st.stats.seriesCount||0} Series · ${st.stats.downloadedCount||0} / ${st.stats.issueCount||0} Issues Downloaded · ${st.stats.wantedCount||0} Monitored</td></tr>
          </tbody>
        </table>
      </div>
    </div>`;
}

async function renderSystemTasks() {
  document.getElementById('toolbar').innerHTML = `<button class="tb-btn" onclick="renderSystemTasks()">${ICONS.refresh}<span>Refresh</span></button>`;
  const tasks = await api('/api/v1/system/tasks');
  document.getElementById('content').innerHTML = `
    <div class="panel">
      <div class="panel-header">Scheduled &amp; Manual Tasks</div>
      <table class="data-table" style="border:none">
        <thead><tr><th>Task</th><th>Interval</th><th>Description</th><th style="width:90px;text-align:right">Run</th></tr></thead>
        <tbody>
          ${tasks.map(t => `
            <tr>
              <td><strong style="color:#fff">${esc(t.name)}</strong></td>
              <td><span class="badge badge-gray">${esc(t.interval)}</span></td>
              <td class="muted">${esc(t.description)}</td>
              <td style="text-align:right"><button class="icon-btn" title="Run Now" onclick="runTaskQuick('${esc(t.id)}','Running ${esc(t.name)}...')">${ICONS.play}</button></td>
            </tr>`).join('')}
        </tbody>
      </table>
    </div>`;
}

async function runTaskQuick(taskId, startMsg) {
  toast(startMsg, 'info');
  try {
    const r = await api(`/api/v1/system/tasks/${taskId}/run`, { method: 'POST' });
    toast(r.message || 'Task completed!', 'success');
    refreshBadges();
  } catch (e) { toast(e.message, 'error'); }
}

async function renderSystemBackup() {
  document.getElementById('toolbar').innerHTML = `
    <button class="tb-btn" onclick="createBackupNow()">${ICONS.plus}<span>Backup Now</span></button>
    <button class="tb-btn" onclick="renderSystemBackup()">${ICONS.refresh}<span>Refresh</span></button>
  `;
  const rows = await api('/api/v1/system/backups');
  document.getElementById('content').innerHTML = rows.length === 0
    ? `<div class="empty-state"><h2>No backups yet</h2><p>Click <strong>Backup Now</strong> to snapshot your Mylar3 database and config.</p></div>`
    : `<table class="data-table"><thead><tr><th>Name</th><th>Size</th><th>Created</th></tr></thead><tbody>${rows.map(b => `<tr><td><code>${esc(b.name)}</code></td><td>${fmtBytes(b.size)}</td><td class="muted">${esc(b.time)}</td></tr>`).join('')}</tbody></table>`;
}

async function createBackupNow() {
  try { const r = await api('/api/v1/system/backups', { method: 'POST' }); toast(r.message, 'success'); renderSystemBackup(); }
  catch (e) { toast(e.message, 'error'); }
}

async function renderSystemLogs(level = 'ALL') {
  document.getElementById('toolbar').innerHTML = `
    <button class="tb-btn" onclick="renderSystemLogs('${level}')">${ICONS.refresh}<span>Refresh</span></button>
    <button class="tb-btn" onclick="clearLogsNow()">${ICONS.trash}<span>Clear Logs</span></button>
    <div class="tb-spacer"></div>
    <select class="tb-select" onchange="renderSystemLogs(this.value)">
      ${['ALL','INFO','WARNING','ERROR'].map(l => `<option value="${l}" ${l===level?'selected':''}>Level: ${l}</option>`).join('')}
    </select>
  `;
  const rows = await api(`/api/v1/system/logs?level=${level}`);
  document.getElementById('content').innerHTML = `
    <table class="data-table">
      <thead><tr><th style="width:165px">Time</th><th style="width:88px">Level</th><th style="width:200px">Component</th><th>Message</th></tr></thead>
      <tbody>
        ${rows.map(l => {
          const b = l.level==='ERROR'?'badge-red':(l.level==='WARNING'?'badge-orange':'badge-blue');
          return `<tr><td class="muted" style="white-space:nowrap">${esc(l.time)}</td><td><span class="badge ${b}">${esc(l.level)}</span></td><td class="muted">${esc(l.logger)}</td><td style="word-break:break-word">${esc(l.message)}</td></tr>`;
        }).join('')}
      </tbody>
    </table>`;
}

async function clearLogsNow() {
  try { await api('/api/v1/system/logs', { method: 'DELETE' }); toast('Logs cleared', 'success'); renderSystemLogs(); }
  catch (e) { toast(e.message, 'error'); }
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------
window.addEventListener('hashchange', () => {
  const h = window.location.hash.replace(/^#/, '') || 'comics';
  if (h !== state.route) navigate(h);
});

(async function init() {
  const initial = window.location.hash.replace(/^#/, '') || 'comics';
  state.route = initial;
  if (initial.startsWith('series/')) state.seriesId = initial.split('/')[1];
  renderSidebar();
  try { state.series = await api('/api/v1/series'); } catch {}
  renderCurrentRoute();
  refreshBadges();
  setInterval(refreshBadges, 20000);
})();
