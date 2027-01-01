'use strict';
const $ = (id) => document.getElementById(id);
const KEY = new URLSearchParams(location.search).get('k') || '';
const CAMS = { front: 'Front', back: 'Back', left_repeater: 'Left repeater', right_repeater: 'Right repeater', left_pillar: 'Left pillar', right_pillar: 'Right pillar' };
const CAM_KEYS = Object.keys(CAMS);
const GRID6 = ['left_pillar', 'front', 'right_pillar', 'left_repeater', 'back', 'right_repeater'];
const GRID4 = ['front', 'back', 'left_repeater', 'right_repeater'];
const TABS = { all: 'All', saved: 'Saved', sentry: 'Sentry', recent: 'Recent', other: 'Other' };
const REASONS = {
  user_interaction_dashcam_icon_tapped: 'Saved from the camera icon',
  user_interaction_dashcam_panel_save: 'Saved from the camera panel',
  user_interaction_dashcam_launcher_action_tapped: 'Saved from the menu',
  user_interaction_honk: 'Saved with the horn',
  sentry_aware_object_detection: 'Movement near the car',
  sentry_locked_handle_pulled: 'Door handle pulled',
  vehicle_auto_emergency_braking: 'Emergency braking',
};
const GEARS = ['P', 'D', 'R', 'N'], AUTOPILOT = ['', 'FSD', 'Autosteer', 'TACC'];

let state = {};          // settings from the server
let lib = null;          // the open source
let filter = { tab: 'all', day: '', text: '', archive: '' };
// Selection: recording -> separate ranges [from, to]. A position is minute * 1000 + second, and the end
// of a minute is the start of the next one, so ranges do not depend on the exact length of clips.
const marks = new Map();
const MIN = 1000;
let lastChecked = null;
let archive = { folder: '', available: false, clips: new Set() };
let reopen = null;           // what to restore after loading the same source again

// --- language ---------------------------------------------------------------
// English texts are the keys; pl.json holds the Polish ones (shared with the server).
let lang = 'en', table = {};
const tr = (text, values) => (table[text] || text).replace(/\{(\w+)\}/g, (m, k) => (values && k in values ? values[k] : m));
const pageTexts = [];     // [node or element, attribute or null, English text]
(function collect(node) {
  if (node.nodeType === 3) {
    if (node.data.trim()) pageTexts.push([node, null, node.data]);
    return;
  }
  for (const a of ['title', 'placeholder', 'aria-label']) if (node.hasAttribute(a)) pageTexts.push([node, a, node.getAttribute(a)]);
  if (!node.matches('.lang,script,svg')) node.childNodes.forEach(collect);
})(document.body);
async function setLanguage(name) {
  lang = name;
  table = name === 'en' ? {} : await (await fetch('/pl.json')).json();
  document.documentElement.lang = name;
  for (const [node, attribute, text] of pageTexts) {
    const words = text.trim();
    if (attribute) node.setAttribute(attribute, tr(words)); else if (node.isConnected) node.data = text.replace(words, tr(words));
  }
  document.querySelectorAll('.lang').forEach((s) => { s.value = name; });
}

// --- helpers ----------------------------------------------------------------
async function api(path, body) {
  const r = await fetch('/api/' + path, {
    method: body ? 'POST' : 'GET', headers: { 'X-Key': KEY }, body: body ? JSON.stringify(body) : undefined,
  }).catch(() => { throw new Error(tr('The program has been closed. Start it again.')); });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || tr('Error'));
  return data;
}
const q = (o) => new URLSearchParams(o).toString();
function el(tag, props, ...kids) {
  const e = Object.assign(document.createElement(tag), props || {});
  e.append(...kids.filter((k) => k != null));
  return e;
}
let toastTimer;
function toast(text) {
  $('toast').textContent = text; $('toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, 5000);
}
const act = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };
const num = (v, d) => v.toLocaleString(locale(), { minimumFractionDigits: d, maximumFractionDigits: d });
const size = (b) => (b >= 1e9 ? num(b / 1e9, 1) + ' GB' : num(b / 1e6, b < 1e7 ? 1 : 0) + ' MB');
const FORMS = {
  en: { file: ['file', 'files'], recording: ['recording', 'recordings'], camera: ['camera', 'cameras'] },
  pl: { file: ['plik', 'pliki', 'plików'], recording: ['nagranie', 'nagrania', 'nagrań'], camera: ['kamera', 'kamery', 'kamer'] },
};
const pluralForm = { en: (n) => (n === 1 ? 0 : 1), pl: (n) => (n === 1 ? 0 : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? 1 : 2) };
const count = (n, word) => n + ' ' + FORMS[lang][word][pluralForm[lang](n)];
const files = (n) => count(n, 'file');
const locale = () => (lang === 'pl' ? 'pl-PL' : 'en-GB');
const date = (d) => d.toLocaleDateString(locale());
const hm = (d) => d.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
const hms = (d) => d.toLocaleTimeString(locale());
const dayName = (iso) => new Date(iso).toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
const seconds = (s) => (s < 60 ? Math.round(s) + ' s' : length(Math.floor(Math.round(s) / 60)) + (Math.round(s) % 60 && s < 3600 ? ' ' + Math.round(s) % 60 + ' s' : ''));
const length = (min) => (min < 60 ? min + ' min' : Math.floor(min / 60) + ' h ' + (min % 60 ? min % 60 + ' min' : '')).trim();
const reasonText = (r) => (REASONS[r] && tr(REASONS[r])) || (r.startsWith('sentry_aware_accel') ? tr('Impact detected')
  : r.startsWith('sentry') ? tr('Sentry alarm') : r.startsWith('user_interaction') ? tr('Saved manually') : r.replace(/_/g, ' '));
const place = (g) => [g.city, g.street].filter(Boolean).join(', ');
const mapUrl = (lat, lon) => `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=17/${lat}/${lon}`;
const minuteSize = (m, cams) => Object.entries(m.clips).reduce((s, [c, k]) => s + (!cams || cams.has(c) ? k.size : 0), 0);

// --- start screen -----------------------------------------------------------
let drivesJson = '';
async function refreshDrives() {
  if ($('start').hidden) return;
  let drives;
  try { drives = await api('drives'); } catch (e) { return; }
  const json = JSON.stringify(drives);
  if (json === drivesJson) return;
  drivesJson = json;
  $('drives').replaceChildren(...(drives.length ? drives.map((d) => el('button', {
    className: 'tile', disabled: !d.tesla, onclick: () => openSource(d.path),
  }, el('b', { textContent: d.name }),
  el('span', { textContent: (d.label && d.label !== d.name ? d.label + ' · ' : '') + size(d.total) + ', ' + tr('{size} free', { size: size(d.free) }) }),
  el('em', { textContent: d.tesla ? tr('Open recordings') : tr('No TeslaCam folder') })))
    : [el('div', { className: 'empty', textContent: tr('No USB drive with a TeslaCam folder found. It will appear here once you plug it in.') })]));
}
async function showStart(error) {
  editor.leave();
  viewer.pause();
  $('main').hidden = true; $('start').hidden = false;
  $('start-back').hidden = !lib;
  $('start-error').hidden = !error; $('start-error').textContent = error || '';
  drivesJson = '';
  refreshDrives();
  loadArchive(false);
  state = await api('state');
  $('version').textContent = tr('Version {n}', { n: state.version });
  $('check-updates').checked = state.check_updates;
  checkUpdate();
  $('recent').replaceChildren(...state.recent.map((p) => el('div', { className: 'recent' },
    el('button', { textContent: p, title: p, onclick: () => openSource(p) }),
    el('button', { textContent: '✕', title: tr('Remove from the list'), ariaLabel: tr('Remove from the list') + ': ' + p, onclick: act(async (e) => { await api('forget', { path: p }); e.target.parentElement.remove(); }) }))));
}
// The newest version on GitHub. The notice at the top appears only for a newer one that has not been skipped.
async function checkUpdate() {
  const on = $('check-updates').checked, status = $('version-status');
  status.textContent = on ? tr('Checking for a new version…') : tr('Checking for new versions is off.');
  const r = on ? await api('update').catch(() => ({})) : {};
  if (on !== $('check-updates').checked) return;
  $('update').hidden = !r.notice;
  if (!on) return;
  const day = r.published ? date(new Date(r.published)) : '';
  status.className = r.version && !r.newer && !r.ahead ? 'safe' : 'muted';
  status.textContent = !r.version ? tr('Could not check for a new version.')
    : r.newer ? tr('Newest version: {new}, released {date}.', { new: r.version, date: day })
      : r.ahead ? tr('Newer than the last release ({new}, {date}).', { new: r.version, date: day })
        : '✓ ' + tr('This is the newest version, released {date}.', { date: day });
  if (!r.notice) return;
  $('update').dataset.version = r.version;
  $('update-text').textContent = tr('Version {new} is available (you have {old}).', { new: r.version, old: state.version });
  $('update-link').href = r.page;
}
$('update-skip').onclick = act(async () => { await api('update_settings', { skip: $('update').dataset.version }); $('update').hidden = true; });
$('check-updates').onchange = act(async (e) => { await api('update_settings', { check: e.target.checked }); await checkUpdate(); });
async function openSource(path) {
  $('start-error').hidden = true;
  try { await api('open', { path }); } catch (e) { showStart(e.message); }
}
$('path-form').onsubmit = (e) => { e.preventDefault(); openSource($('path').value); };
$('path-pick').onclick = act(async () => {
  const r = await api('pick', { title: tr('Folder with Tesla recordings'), initial: $('path').value });
  if (r.path) { $('path').value = r.path; openSource(r.path); }
});
$('scan-cancel').onclick = act(() => api('cancel', { job: 'scan' }));
$('start-back').onclick = () => { $('start').hidden = true; $('main').hidden = false; };
$('change').onclick = act(() => showStart());
$('refresh').onclick = () => reload();

// --- background jobs ---------------------------------------------------------
let seenScan = null, seenWork = null, seenLogin = null, workKeys = null;
const running = (j) => !!j && j.status === 'running';
let lastJobs = null;
function onJobs(jobs) {
  lastJobs = jobs;
  const s = jobs.scan;
  $('scan').hidden = !running(s);
  $('refresh').disabled = running(s) || running(jobs.work);
  if (running(s)) $('scan-text').textContent = s.phase + (s.done ? ' (' + tr('files checked: {n}', { n: s.done }) + ')' : '…');
  if (s && !running(s) && s.id !== seenScan) {
    seenScan = s.id;
    if (s.status === 'done') act(loadLibrary)();
    else if (s.status === 'error') { if ($('start').hidden) toast(s.error); else showStart(s.error); }
  }
  renderWork(jobs.work);
  renderLogin(jobs.login);
}
const WORK = { copy: 'Copying', delete: 'Deleting', install: 'Downloading the add-on', archive: 'Archiving', index: 'Reading the archive', edit: 'Saving the film' };
let working = false;
function renderWork(j) {
  $('job').hidden = !j || $('job').dataset.closed === String(j.id);
  if (working !== running(j)) { working = running(j); syncButtons(); editor.render(); if (!working) shots.next(); }
  $('sa-busy').hidden = !running(j) || j.kind !== 'index';
  if (!j) return;
  if (running(j)) {
    $('sa-text').textContent = tr('Reading the archive') + ' · ' + tr('files checked: {n}', { n: j.done });
    $('job-title').textContent = tr(WORK[j.kind]);
    const speed = j.seconds > 1 ? j.done / j.seconds : 0;
    const left = speed ? (j.total - j.done) / speed : 0;
    $('job-info').textContent = j.kind === 'index' ? tr('files checked: {n}', { n: j.done }) : j.kind !== 'copy' && j.kind !== 'archive' ? j.phase
      : tr('{done} of {total}', { done: size(j.done), total: size(j.total) }) + (speed ? ` · ${size(speed)}/s · ` + tr('{time} left', { time: left < 60 ? Math.ceil(left) + ' s' : Math.ceil(left / 60) + ' min' }) : '') + ` · ${j.phase}`;
    $('job-bar').style.width = (j.total ? 100 * j.done / j.total : 0) + '%';
    if (seenWork !== j.id + 'r') { seenWork = j.id + 'r'; $('job-actions').replaceChildren(el('button', { textContent: tr('Stop'), onclick: act(() => api('cancel', { job: 'work' })) })); }
    return;
  }
  if (seenWork === j.id + 'k') return;
  const fresh = seenWork === j.id + 'r' || (workKeys && !workKeys.done);
  seenWork = j.id + 'k';
  const close = el('button', { textContent: '✕', title: tr('Close'), ariaLabel: tr('Close'), onclick: () => { $('job').dataset.closed = j.id; $('job').hidden = true; $('job-actions').replaceChildren(); } });
  const buttons = [], res = j.result;
  if (j.status === 'done') $('job-bar').style.width = '100%';
  if (j.status === 'done' && (j.kind === 'copy' || j.kind === 'archive')) {
    const archived = j.kind === 'archive';
    $('job-title').textContent = res.failed.length ? tr('Some files were not copied') : tr(archived ? 'Archived' : 'Copied');
    $('job-info').textContent = files(res.copied) + (res.skipped ? ' · ' + tr('{files} already there', { files: files(res.skipped) }) : '') + (res.failed.length ? ' · ' + tr('errors: {n}', { n: res.failed.length }) : '') + ' · ' + res.dest;
    // After archiving the selection stays, because the next step is often deleting.
    if (!archived && !res.failed.length && workKeys && workKeys.lib === (lib && lib.id)) { workKeys.keys.forEach(([g, list]) => list.forEach(([a, b]) => setRange(lib.groups[g], a, b, false))); syncMarks(); }
    buttons.push(el('button', { textContent: tr('Open folder'), onclick: act(() => api('reveal', { path: res.dest })) }),
      archived ? '' : el('button', { textContent: tr('View the copies'), onclick: () => openSource(res.dest) }));
  } else if (j.status === 'done' && j.kind === 'delete') {
    $('job-title').textContent = res.failed.length ? tr('Some files were not deleted') : res.stopped ? tr('Deleting stopped') : tr('Deleted');
    $('job-info').textContent = tr(res.permanent ? '{files}, {size} freed' : '{files} moved to the Recycle Bin, {size}', { files: files(res.deleted), size: size(res.freed) }) + (res.failed.length ? ' · ' + tr('errors: {n}', { n: res.failed.length }) : '');
    if (fresh) afterDelete(res);
  } else if (j.status === 'done' && j.kind === 'index') {
    $('job-title').textContent = tr('The archive list is ready');
    $('job-info').textContent = files(res.count);
  } else if (j.status === 'done' && j.kind === 'edit') {
    $('job-title').textContent = tr('The film is ready');
    $('job-info').textContent = (res.files.length > 1 ? files(res.files.length) : res.files[0]) + ' · ' + size(res.size) + ' · ' + res.dest;
    buttons.push(el('button', { textContent: tr('Open folder'), onclick: act(() => api('reveal', { path: res.dest })) }));
  } else if (j.status === 'done') {
    $('job-title').textContent = tr('The add-on is ready');
    $('job-info').textContent = tr('You can sign in now.');
  } else {
    $('job-title').textContent = tr(WORK[j.kind]) + ': ' + (j.status === 'cancelled' ? tr('stopped') : tr('failed'));
    if (j.kind === 'delete' && fresh) viewer.resume();
    $('job-info').textContent = j.error || (j.kind === 'copy' || j.kind === 'archive' ? tr('Files copied so far have been kept.') : '');
  }
  if (res && res.failed && res.failed.length) buttons.unshift(el('button', { textContent: tr('Show errors'), onclick: () => alert(res.failed.slice(0, 30).map((f) => f.name + '\n   ' + f.error).join('\n')) }));
  if (j.kind === 'index' && j.status === 'error' && !$('start').hidden) toast(j.error);
  if (workKeys) workKeys.done = true;
  if (workKeys) workKeys.done = true;
  showSpace();
  loadArchive(); refreshNeeds(j.error);
  $('job-info').title = $('job-info').textContent;
  $('job-actions').replaceChildren(...buttons, close);
}
async function refreshNeeds(error) {
  state = await api('state');
  if ($('dlg').open) { dialogSummary(); if (error) showError('dlg-error', error); }
  if ($('login').open) { loginView(); if (error) showError('login-error', error); }
}
function showError(id, text) { $(id).textContent = text || ''; $(id).hidden = !text; }

// --- list of recordings -----------------------------------------------------
async function loadLibrary() {
  const keep = reopen;
  reopen = null;
  const next = await api('library');
  editor.leave();
  state = await api('state');
  viewer.close();
  shots.clear();
  // Failed ones may work now, for example after signing in.
  for (const [k, url] of shots.images) if (!url) shots.images.delete(k);
  const same = lib && keep && lib.root === next.root;
  // The selection survives a refresh: minutes are recognised by folder and time.
  const kept = same && keep.marks;
  lib = next;
  marks.clear(); lastChecked = null;
  if (kept) lib.groups.forEach((g) => g.minutes.forEach((m, i) => (kept.get(g.folder + m.start) || []).forEach(([a, b]) => setRange(g, i * MIN + a, i * MIN + b, true))));
  if (!same) { filter = { tab: 'all', day: '', text: '', archive: '' }; $('find').value = ''; }
  $('start').hidden = true; $('main').hidden = false;
  $('source').textContent = $('source').title = lib.root;
  const total = lib.groups.reduce((s, g) => s + g.minutes.reduce((t, m) => t + minuteSize(m), 0), 0);
  $('source-info').textContent = count(lib.groups.length, 'recording') + ' · ' + size(total)
    + (lib.ignored ? ' · ' + tr('skipped files with other names: {n}', { n: lib.ignored }) : '');
  $('space').hidden = true;
  showSpace();
  await loadArchive(false);
  const days = [...new Set(lib.groups.map((g) => g.start.slice(0, 10)))];
  $('day').replaceChildren(el('option', { value: '', textContent: tr('Any day') }), ...days.map((d) => el('option', { value: d, textContent: date(new Date(d + 'T00:00')) })));
  if (!days.includes(filter.day)) filter.day = '';
  $('day').value = filter.day;
  if (filter.tab !== 'all' && !lib.groups.some((g) => g.category === filter.tab)) filter.tab = 'all';
  $('tesla').hidden = !state.signed_in && !lib.groups.some((g) => g.minutes.some(isLocked));
  $('tesla').textContent = state.signed_in ? tr('Sign out of Tesla') : tr('Decrypt recordings…');
  renderTabs(); renderList(); syncMarks();
  const list = visible().length ? visible() : lib.groups;
  const near = same && list.reduce((a, g) => (Math.abs(new Date(g.start) - keep.start) < Math.abs(new Date(a.start) - keep.start) ? g : a));
  if (list.length) viewer.open(near || list[0], false);
  $('list').querySelector('.card.on')?.scrollIntoView({ block: 'nearest' });
}
// Which clips are in the archive, according to its index.
async function loadArchive(redraw = true) {
  const id = lib && lib.id, r = await api('archive').catch(() => null);
  if (!r || id !== (lib && lib.id)) return;
  archive = { ...r, clips: new Set(r.clips) };
  $('archive').textContent = !archive.folder ? tr('Set up archive…') : archive.itself ? tr('This is the archive') : archive.available ? tr('Archive…') : tr('Archive not available');
  $('archive').title = archive.folder;
  const marking = !!archive.folder && archive.available && !archive.itself;
  $('arch-filter').hidden = !marking;
  if (!marking) filter.archive = '';
  $('arch-filter').value = filter.archive;
  if ($('arch').open) archiveInfo();
  startArchive();
  if (redraw && lib) { renderList(); syncMarks(); viewer.layout(); }
}
const minuteArchived = (m) => Object.values(m.clips).every((c) => archive.clips.has(c.id));
const archivedMinutes = (g) => g.minutes.filter(minuteArchived).length;
function badge(g) {
  const n = archivedMinutes(g), all = g.minutes.length;
  if (!n) return null;
  return n === all ? el('span', { className: 'badge', textContent: '✓ ' + tr('in archive'), title: tr('Every file of this recording is in the archive') })
    : el('span', { className: 'badge part', textContent: tr('{n}/{all} min in archive', { n, all }) });
}
async function showSpace() {
  const id = lib && lib.id;
  const r = id ? await api('drive_space?' + q({ lib: id })).catch(() => ({})) : {};
  if (id !== (lib && lib.id)) return;
  $('space').hidden = r.free == null;
  if (r.free != null) $('space').textContent = tr('USB drive: {free} free of {total}', { free: size(r.free), total: size(r.total) });
}
const isLocked = (m) => Object.values(m.clips).some((c) => c.encrypted);
function reload() {
  if (!lib) return;
  remember();
  openSource(lib.root);
}
function remember() {
  const saved = new Map();
  for (const p of pieces()) { const k = p.g.folder + p.m.start; saved.set(k, [...(saved.get(k) || []), [p.a, p.b]]); }
  reopen = { marks: saved,
    start: new Date(viewer.group ? viewer.group.start : 0) };
}
function renderTabs() {
  $('tabs').replaceChildren(...Object.entries(TABS).filter(([k]) => k === 'all' || lib.groups.some((g) => g.category === k))
    .map(([k, name]) => {
      const b = el('button', { textContent: tr(name), onclick: () => { filter.tab = k; renderTabs(); renderList(); syncMarks(); } });
      b.setAttribute('aria-pressed', filter.tab === k);
      return b;
    }));
}
const visible = () => lib.groups.filter((g) => (filter.tab === 'all' || g.category === filter.tab)
  && (!filter.archive || (archivedMinutes(g) === g.minutes.length) === (filter.archive === 'yes'))
  && (!filter.day || g.start.startsWith(filter.day))
  && (!filter.text || place(g).toLocaleLowerCase('pl').includes(filter.text)));
// Thumbnails for recordings without a readable thumb.png: a frame of the film itself. The car encrypts
// thumb.png so that only the car can read it. Made one at a time, only for cards on the screen, kept in memory.
const shots = {
  images: new Map(), waiting: [], busy: false, stop: () => {},
  watch: new IntersectionObserver((list) => {
    for (const e of list) if (e.isIntersecting) { shots.watch.unobserve(e.target); shots.waiting.push(e.target); shots.next(); }
  }),
  key: (g) => g.folder + g.start,
  want(pic, g) {
    pic.textContent = length(g.minutes.length);
    const made = this.images.get(this.key(g));
    if (made) return this.put(pic, made);
    if (made === null || (g.minutes.some(isLocked) && !state.can_decrypt)) return;
    pic.group = g;
    this.watch.observe(pic);
  },
  put(pic, url) { pic.replaceChildren(el('img', { alt: '', src: url })); },
  // Before deleting: let go of the file and forget what is left to do.
  clear() { this.waiting = []; this.stop(); },
  async next() {
    if (this.busy || working || !this.waiting.length) return;
    this.busy = true;
    const pic = this.waiting.shift(), g = pic.group;
    if (pic.isConnected && lib && lib.groups[g.id] === g) {
      const url = await this.take(g);
      if (url !== undefined) this.images.set(this.key(g), url);
      if (url) this.put(pic, url);
    }
    this.busy = false;
    this.next();
  },
  take(g) {
    let index = 0, time = 1;
    if (g.event_time) {
      const at = new Date(g.event_time).getTime();
      g.minutes.forEach((m, i) => { if (new Date(m.start).getTime() <= at) { index = i; time = (at - new Date(m.start)) / 1000; } });
    }
    const clips = g.minutes[index].clips, clip = clips.front || Object.values(clips)[0];
    const video = el('video', { muted: true, preload: 'auto' });
    return new Promise((resolve) => {
      const timer = setTimeout(() => done(null), 20000);
      const done = (url) => { clearTimeout(timer); video.onerror = null; video.removeAttribute('src'); video.load(); this.stop = () => {}; resolve(url); };
      this.stop = () => done(undefined);
      video.onerror = () => done(null);
      video.onloadedmetadata = () => { video.currentTime = Math.max(0, Math.min(time, video.duration - 0.5)); };
      video.onseeked = () => {
        const canvas = el('canvas', { width: 200, height: Math.round(200 * video.videoHeight / video.videoWidth) || 150 });
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        done(canvas.toDataURL('image/jpeg', 0.75));
      };
      video.src = `/clip/${lib.id}/${clip.id}?k=${KEY}&one=1`;
    });
  },
};
function renderList() {
  shots.watch.disconnect(); shots.waiting = [];
  const out = [];
  let day = '';
  for (const g of visible()) {
    const d = g.start.slice(0, 10);
    if (d !== day) { day = d; out.push(el('h3', { textContent: dayName(g.start) })); }
    const box = el('input', { type: 'checkbox', ariaLabel: tr('Select') });
    box.onclick = (e) => { e.stopPropagation(); checkGroup(g, box.checked, e.shiftKey); };
    const pic = el('div', { className: 'pic', textContent: g.thumb ? '' : length(g.minutes.length) });
    if (g.thumb) pic.append(el('img', { loading: 'lazy', alt: '', src: `/thumb/${lib.id}/${g.id}?k=${KEY}${state.signed_in ? '&s=1' : ''}`, onerror(e) { e.target.remove(); shots.want(pic, g); } }));
    else shots.want(pic, g);
    const card = el('div', { className: 'card', onclick: () => viewer.open(g, true) }, box, pic, el('div', {}, badge(g),
      el('button', { textContent: g.event_time ? hms(new Date(g.event_time)) : hm(new Date(g.start)) + ' – ' + hm(new Date(g.end)) }),
      el('div', { textContent: place(g) || (g.reason ? '' : tr(TABS[g.category])), title: place(g) }),
      el('div', { className: g.category === 'sentry' ? 'sentry' : 'muted', textContent: length(g.minutes.length) + (g.reason ? ' · ' + reasonText(g.reason) : ''), title: g.reason && reasonText(g.reason) })));
    card.dataset.g = g.id;
    out.push(card);
  }
  $('list').replaceChildren(...(out.length ? out : [el('p', { className: 'muted', style: 'padding:16px 12px', textContent: tr('No recordings match the filters.') })]));
  highlight();
}
function highlight() {
  for (const c of $('list').querySelectorAll('.card')) c.classList.toggle('on', !!viewer.group && +c.dataset.g === viewer.group.id);
}
$('find').oninput = (e) => { filter.text = e.target.value.trim().toLocaleLowerCase('pl'); renderList(); syncMarks(); };
$('arch-filter').onchange = (e) => { filter.archive = e.target.value; renderList(); syncMarks(); };
$('day').onchange = (e) => { filter.day = e.target.value; renderList(); syncMarks(); };

// --- selecting --------------------------------------------------------------
const rangesOf = (g) => marks.get(g.id) || [];
function setRange(g, a, b, on) {
  const out = [];
  if (b <= a) return;
  if (on) {
    for (const [x, y] of [...rangesOf(g), [a, b]].sort((p, q) => p[0] - q[0])) {
      const last = out[out.length - 1];
      if (last && x <= last[1]) last[1] = Math.max(last[1], y); else out.push([x, y]);
    }
  } else {
    for (const [x, y] of rangesOf(g)) {
      if (x < Math.min(y, a)) out.push([x, Math.min(y, a)]);
      if (Math.max(x, b) < y) out.push([Math.max(x, b), y]);
    }
  }
  if (out.length) marks.set(g.id, out); else marks.delete(g.id);
}
const setGroup = (g, on) => { marks.delete(g.id); if (on) marks.set(g.id, [[0, g.minutes.length * MIN]]); };
const isFull = (g) => { const r = rangesOf(g); return r.length === 1 && r[0][0] <= 0 && r[0][1] >= g.minutes.length * MIN; };
const minuteMarked = (g, i) => rangesOf(g).some(([a, b]) => a <= i * MIN && b >= (i + 1) * MIN);
const minuteLength = (g, i) => (g.durations ? g.durations[i] : 60);
// Selected pieces of minutes: a and b in seconds, b = MIN means "to the end".
function pieces() {
  const out = [];
  for (const [id, list] of marks) {
    const g = lib.groups[id];
    for (const [a, b] of list) {
      for (let i = Math.floor(a / MIN); i < g.minutes.length && i * MIN < b; i++) {
        const p = { g, i, m: g.minutes[i], a: Math.max(0, a - i * MIN), b: Math.min(MIN, b - i * MIN) };
        const dur = minuteLength(g, i);
        if (p.a >= dur) continue;
        p.whole = p.a === 0 && p.b === MIN;
        p.seconds = Math.min(p.b, dur) - p.a;
        p.share = p.seconds / dur;
        out.push(p);
      }
    }
  }
  return out;
}
const markedSeconds = (list) => list.reduce((s, p) => s + p.seconds, 0);
function checkGroup(g, on, range) {
  const shown = visible();
  const a = shown.indexOf(lastChecked), b = shown.indexOf(g);
  if (range && a >= 0) shown.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => setGroup(x, on));
  else setGroup(g, on);
  lastChecked = g;
  syncMarks();
}
$('mark-all').onclick = (e) => { visible().forEach((g) => setGroup(g, e.target.checked)); syncMarks(); };
$('clear').onclick = () => { marks.clear(); syncMarks(); };
function syncMarks() {
  for (const c of $('list').querySelectorAll('.card')) {
    const g = lib.groups[c.dataset.g], box = c.firstChild;
    box.checked = isFull(g); box.indeterminate = marks.has(g.id) && !box.checked;
  }
  const shown = visible();
  const full = shown.filter(isFull).length;
  $('mark-all').checked = shown.length > 0 && full === shown.length;
  $('mark-all').indeterminate = full < shown.length && shown.some((g) => marks.has(g.id));
  $('mark-all').disabled = !shown.length;
  const list = pieces();
  $('sel').textContent = list.length ? tr('Selected: {time}', { time: seconds(markedSeconds(list)) }) + ' · ' + size(list.reduce((s, p) => s + minuteSize(p.m) * p.share, 0)) : tr('Select recordings, or a part on the timeline');
  $('sel').className = list.length ? '' : 'muted';
  $('clear').hidden = !list.length;
  syncButtons();
  viewer.showMarks();
  editor.marksChanged();
}

function syncButtons() {
  $('copy').disabled = $('delete').disabled = !marks.size || working;
  $('delete').hidden = !marks.size;
  $('arch-add').hidden = !marks.size || archive.itself;
  $('arch-add').disabled = working;
  $('arch-refresh').disabled = working || !archive.available;
  $('arch-ok').disabled = working;
  $('sa-refresh').disabled = $('sa-set').disabled = working;
}

// --- copying ----------------------------------------------------------------
let freeTimer;
const checkedCams = (id) => new Set([...$(id).querySelectorAll('input:checked')].map((i) => i.value));
function fillCams(id, onchange) {
  const present = new Set(pieces().flatMap((p) => Object.keys(p.m.clips)));
  $(id).replaceChildren(...CAM_KEYS.filter((c) => present.has(c)).map((c) => el('label', { className: 'check' },
    el('input', { type: 'checkbox', value: c, checked: true, onchange }), tr(CAMS[c]))));
}
const chosen = (cams) => pieces().flatMap((p) => Object.entries(p.m.clips).filter(([c]) => cams.has(c)).map(([cam, clip]) => ({ ...p, cam, clip })));
// The car writes a separate file for every minute and camera: "11 min × 6 cameras = 66 files".
function breakdown(list) {
  const minutes = new Set(list.map((p) => p.g.id + ':' + p.i)).size, cams = new Set(list.map((p) => p.cam)).size;
  return list.length > 1 && list.every((p) => p.whole) && minutes * cams === list.length ? `${length(minutes)} × ${count(cams, 'camera')} = ${files(list.length)}` : files(list.length);
}
let archiving = false;
// The archive keeps whole files, so partly selected minutes go there whole. Files it already has are left out.
function toArchive() {
  const seen = new Set();
  return chosen(checkedCams('dlg-cams')).filter((p) => !seen.has(p.clip.id) && seen.add(p.clip.id)).map((p) => ({ ...p, whole: true, share: 1 }));
}
function dialogSummary() {
  const every = archiving ? toArchive() : chosen(checkedCams('dlg-cams'));
  const list = archiving ? every.filter((p) => !archive.clips.has(p.clip.id)) : every;
  const have = every.length - list.length;
  $('dlg-sum').textContent = (list.every((p) => p.whole) ? '' : seconds(markedSeconds(pieces())) + ' · ') + breakdown(list) + ' · ' + (list.every((p) => p.whole) ? '' : '≈ ') + size(list.reduce((s, p) => s + p.clip.size * p.share, 0)) + (have ? ' · ' + tr('{files} already there', { files: files(have) }) : '');
  // Only a decrypted clip can be cut.
  const locked = list.some((p) => p.clip.encrypted), cut = list.some((p) => p.clip.encrypted && (!p.whole || (!archiving && $('dlg-strip').checked)));
  const can = state.can_decrypt;
  $('dlg-enc').hidden = !locked; $('dlg-enc-need').hidden = can;
  $('dlg-decrypt').disabled = !can || cut;
  if (!can) $('dlg-decrypt').checked = false; else if (cut) $('dlg-decrypt').checked = true;
  $('dlg-ok').disabled = !list.length || (!archiving && !$('dest').value.trim()) || working || (cut && !can);
}
function dialogFree() {
  dialogSummary();
  const path = archiving ? archive.folder : $('dest').value.trim();
  clearTimeout(freeTimer);
  freeTimer = setTimeout(async () => {
    try {
      const r = await api('free?' + q({ path }));
      $('dlg-free').textContent = r.free == null ? '' : tr('Free space: {size}', { size: size(r.free) });
    } catch (e) { $('dlg-free').textContent = ''; }
  }, 250);
}
$('copy').onclick = act(() => openCopy(false));
$('arch-add').onclick = act(() => (archive.folder && archive.available ? openCopy(true) : openArchive()));
async function openCopy(toArchiveFolder) {
  archiving = toArchiveFolder;
  viewer.pause();
  $('dlg-title').textContent = tr(archiving ? 'Archive recordings' : 'Copy recordings');
  $('dlg-ok').textContent = tr(archiving ? 'Archive now' : 'Copy');
  $('dlg-dest-title').textContent = tr(archiving ? 'Archive folder' : 'Destination folder');
  $('dlg-privacy').hidden = archiving;      // the archive always keeps everything
  $('dlg-strip').checked = false;
  $('dlg-dest').hidden = archiving; $('dlg-archive').hidden = !archiving;
  $('dlg-archive').textContent = archive.folder + (archiving && pieces().some((p) => !p.whole) ? '\n' + tr('Partly selected minutes are archived whole.') : '');
  state = await api('state');
  fillCams('dlg-cams', dialogSummary);
  $('dlg-decrypt').checked = state.can_decrypt;
  $('dest').value = $('dest').value || state.dest;
  showError('dlg-error');
  dialogFree();
  $('dlg').showModal();
}
$('dest').oninput = dialogFree;
$('dlg-strip').onchange = dialogSummary;
$('dest-pick').onclick = act(async () => {
  const r = await api('pick', { title: tr('Where should the recordings be copied?'), initial: $('dest').value });
  if (r.path) { $('dest').value = r.path; dialogFree(); }
});
$('dlg-cancel').onclick = () => $('dlg').close();
$('copy-form').onsubmit = async (e) => {
  e.preventDefault();
  const old = workKeys;
  const list = archiving ? toArchive().filter((p) => !archive.clips.has(p.clip.id)) : chosen(checkedCams('dlg-cams'));
  const clips = list.filter((p) => p.whole).map((p) => p.clip.id);
  const cuts = list.filter((p) => !p.whole).map((p) => [p.clip.id, p.a, p.b === MIN ? null : p.b]);
  try {
    workKeys = { lib: lib.id, keys: JSON.parse(JSON.stringify([...marks])) };
    if (archiving) await api('archive_add', { lib: lib.id, clips, decrypt: $('dlg-decrypt').checked });
    else await api('copy', { lib: lib.id, clips, cuts, dest: $('dest').value, decrypt: $('dlg-decrypt').checked, strip: $('dlg-strip').checked });
    $('dlg').close();
  } catch (err) { workKeys = old; showError('dlg-error', err.message); }
};
const install = (name, error) => async () => {
  showError(error);
  try { await api('install', { name }); } catch (e) { showError(error, e.message); }
};
$('get-aes').onclick = install('aes', 'login-error');

// --- deleting ---------------------------------------------------------------
let deletePermanent = null;
let verified = null;         // clips whose copies in the archive have just been compared; null = still checking
let checkRun = 0;
// Only whole files can be deleted, so partly selected minutes stay.
const toDelete = () => chosen(checkedCams('del-cams')).filter((p) => p.whole);
function deleteSummary() {
  const list = toDelete(), partial = new Set(pieces().filter((p) => !p.whole).map((p) => p.m)).size;
  const groups = [...new Set(list.map((p) => p.g))];
  // Speak of recordings when they go entirely, and of files when only some minutes or cameras do.
  const all = groups.length > 0 && !$('del-cams').querySelector('input:not(:checked)') && groups.every(isFull);
  const what = all ? count(groups.length, 'recording') : files(list.length);
  $('del-title').textContent = tr('Delete {what}?', { what });
  $('del-what').textContent = groups.slice(0, 3).map((g) => [place(g), date(new Date(g.start)) + ', ' + (g.event_time ? hms(new Date(g.event_time)) : hm(new Date(g.start)) + ' – ' + hm(new Date(g.end)))].filter(Boolean).join(' · ')).join('\n')
    + (groups.length > 3 ? '\n' + tr('and {n} more', { n: groups.length - 3 }) : '');
  $('del-sum').textContent = `${breakdown(list)} · ${size(list.reduce((s, p) => s + p.clip.size, 0))} · ${lib.root}`;
  $('del-partial').hidden = !partial;
  $('del-partial').textContent = tr('Partly selected minutes ({n}) will stay. Only whole minutes can be deleted.', { n: partial });
  const inArchive = verified && list.filter((p) => verified.has(p.clip.id)).length;
  $('del-archive').hidden = !archive.folder || !archive.available || archive.itself || !list.length;
  $('del-archive').className = verified && inArchive === list.length ? 'safe' : verified ? 'warn' : 'muted';
  $('del-archive').textContent = !verified ? tr('Comparing with the archive…')
    : inArchive === list.length ? '✓ ' + tr('All these files have a copy in the archive.')
      : tr('Not in the archive: {n} of {all}. Deleting them removes the only copy DashClip Manager knows of.', { n: list.length - inArchive, all: list.length });
  $('del-ok').textContent = tr('Delete {what}', { what });
  $('del-ok').disabled = !list.length || working;
}
$('delete').onclick = act(async () => {
  viewer.pause();
  deletePermanent = (await api('delete_info?' + q({ lib: lib.id }))).permanent;
  fillCams('del-cams', deleteSummary);
  $('del-how').textContent = deletePermanent ? tr('The files will be deleted permanently. This cannot be undone.') : tr('The files will go to the Recycle Bin, where you can restore them.');
  $('del-how').className = deletePermanent ? 'error' : 'muted';
  showError('del-error');
  verified = null;
  deleteSummary();
  $('del').showModal();
  const run = ++checkRun, clips = toDelete().map((p) => p.clip.id);
  if ($('del-archive').hidden || !clips.length) return;
  const r = await api('archive_check', { lib: lib.id, clips }).catch(() => ({ clips: [] }));
  if (run !== checkRun) return;
  verified = new Set(r.clips);
  // The index claimed more than there is: correct the marks.
  const wrong = clips.filter((c) => archive.clips.has(c) && !verified.has(c));
  if (wrong.length) { wrong.forEach((c) => archive.clips.delete(c)); renderList(); syncMarks(); viewer.layout(); }
  if ($('del').open) deleteSummary();
});
$('del-cancel').onclick = () => $('del').close();
$('del-form').onsubmit = async (e) => {
  e.preventDefault();
  const old = workKeys;
  const clips = toDelete().map((p) => p.clip.id);
  shots.clear();
  viewer.suspend();       // Windows will not delete a file that is being played
  try {
    workKeys = { lib: lib.id, keys: [] };
    await api('delete', { lib: lib.id, clips, confirmed: clips.length, permanent: deletePermanent });
    $('del').close();
  } catch (err) { workKeys = old; showError('del-error', err.message); viewer.resume(); }
};
function afterDelete(res) {
  if (res.empty) { lib = null; marks.clear(); viewer.close(); showStart(); toast(tr('All recordings in this folder have been deleted.')); } else reload();
}

// --- archive ----------------------------------------------------------------
function archiveInfo() {
  $('arch-info').textContent = archiveText();
}
function archiveText() {
  return !archive.folder ? tr('No archive folder chosen yet.')
    : !archive.available ? tr('The archive folder is not available.')
      : !archive.updated ? tr('The folder has not been read yet.')
        : tr('{files}, {size} on disk', { files: files(archive.count), size: size(archive.size) }) + (archive.free == null ? '' : ' · ' + tr('{size} free', { size: size(archive.free) }))
          + ' · ' + tr('index built {when}', { when: date(new Date(archive.updated)) + ', ' + hm(new Date(archive.updated)) });
}
// The archive on the start screen.
function startArchive() {
  const ready = !!archive.folder && archive.available;
  $('sa-title').textContent = archive.folder || tr('No archive folder chosen yet.');
  $('sa-info').textContent = archive.folder ? archiveText() : tr('Choose a folder where you keep recordings, and those already there will be marked.');
  $('sa-open').hidden = $('sa-refresh').hidden = !ready;
  $('sa-open').disabled = !archive.count;
  $('sa-refresh').disabled = $('sa-set').disabled = working;
  $('sa-set').textContent = archive.folder ? tr('Change…') : tr('Set up archive…');
}
$('sa-open').onclick = () => openSource(archive.folder);
$('sa-refresh').onclick = act(() => api('archive_refresh', {}));
$('sa-stop').onclick = act(() => api('cancel', { job: 'work' }));
function openArchive() {
  viewer.pause();
  $('arch-path').value = archive.folder;
  showError('arch-error'); archiveInfo(); syncButtons();
  $('arch').showModal();
}
$('archive').onclick = $('sa-set').onclick = openArchive;
$('arch-close').onclick = () => $('arch').close();
$('arch-pick').onclick = act(async () => {
  const r = await api('pick', { title: tr('Archive folder'), initial: $('arch-path').value });
  if (r.path) $('arch-path').value = r.path;
});
async function indexArchive(path, body) {
  showError('arch-error');
  try { await api(path, body); $('arch').close(); } catch (e) { showError('arch-error', e.message); }
}
$('arch-refresh').onclick = () => indexArchive('archive_refresh', {});
$('arch-form').onsubmit = (e) => { e.preventDefault(); indexArchive('archive_folder', { folder: $('arch-path').value }); };

// --- signing in to Tesla ----------------------------------------------------
let loginJob = null;
function loginView() {
  $('login-aes').hidden = state.aes;
  $('remember-row').hidden = !state.can_remember;
  $('login-main').hidden = !state.aes || running(loginJob);
  $('login-busy').hidden = !running(loginJob);
}
const openLogin = act(async () => { viewer.pause(); state = await api('state'); showError('login-error'); $('token').value = ''; $('remember').checked = state.remember; loginView(); $('login').showModal(); });
function renderLogin(j) {
  loginJob = j;
  if (!j) return;
  if (running(j)) { $('login-text').textContent = (j.phase || tr('Getting the keys')) + '…'; if ($('login-busy').hidden) loginView(); return; }
  if (seenLogin === j.id) return;
  seenLogin = j.id;
  loginView();
  if (j.status === 'error') showError('login-error', j.error);
  if (j.status === 'done' && $('login').open) { $('login').close(); toast(tr('Signed in. Recordings are decrypted as you watch.')); if ($('dlg').open) refreshNeeds(); else reload(); }
}
$('tesla').onclick = act(async () => {
  if (!state.signed_in) return openLogin();
  await api('logout', {}); toast(tr('Signed out. The keys and the remembered sign-in have been deleted.')); reload();
});
$('dlg-login').onclick = openLogin;
$('login-go').onclick = async () => { showError('login-error'); try { await api('login', { remember: $('remember').checked }); } catch (e) { showError('login-error', e.message); } };
$('login-stop').onclick = act(() => api('cancel', { job: 'login' }));
$('login-close').onclick = () => $('login').close();
$('token-ok').onclick = async () => {
  showError('login-error');
  try { await api('token', { token: $('token').value, remember: $('remember').checked }); } catch (e) { showError('login-error', e.message); }
  $('token').value = '';
};
$('login-form').onsubmit = (e) => { e.preventDefault(); if ($('token').value) $('token-ok').click(); };

// --- player -----------------------------------------------------------------
const viewer = {
  group: null, index: 0, gen: 0, playing: false, rate: 1, tiles: {}, durations: [], states: [], big: null, tele: null, pending: 0, clock: 0, keyframes: [], frames: null, stepBusy: false,

  close() { this.pause(); this.gen++; this.group = null; this.release(); $('videos').replaceChildren(); this.tiles = {}; },
  release() { for (const t of Object.values(this.tiles)) if (t.video) { t.video.removeAttribute('src'); t.video.load(); } },

  // Release the files for deleting, and go back to the same place if deleting did not start.
  suspend() { this.pending = this.time(); this.pause(); this.gen++; for (const t of Object.values(this.tiles)) { t.ok = false; t.video.onloadedmetadata = t.video.onerror = null; } this.release(); },
  resume() { if (this.group) this.load(this.index, this.pending); },

  open(g, play) {
    if (this.group === g) { if (play) this.play(); return; }
    this.release();
    this.group = g; this.index = 0; this.pending = 0;
    this.durations = g.durations = g.durations || g.minutes.map(() => 60);
    this.states = g.minutes.map(() => 'ok');
    const cams = g.cameras.some((c) => c.endsWith('pillar')) ? GRID6 : g.cameras.length > 1 ? GRID4 : g.cameras;
    if (!cams.includes(this.big)) this.big = null;
    this.tiles = {};
    $('videos').replaceChildren(...cams.map((cam) => {
      const video = el('video', { muted: true, playsInline: true, preload: 'auto', disablePictureInPicture: true });
      const note = el('p', { hidden: true });
      const box = el('div', { className: 'cam', onclick: () => this.focus(this.big === cam ? null : cam) }, video, note, el('label', { textContent: tr(CAMS[cam]) }));
      this.tiles[cam] = { video, note, box, ok: false };
      video.onended = () => { if (video === this.master() && !this.stepping()) this.step(1, true); };
      return box;
    }));
    $('videos').style.setProperty('--cols', cams.length === 6 ? 3 : cams.length === 1 ? 1 : 2);
    $('videos').style.setProperty('--rest', Math.max(1, cams.length - 1));
    this.focus(this.big);
    $('g-title').textContent = date(new Date(g.start)) + ', ' + hm(new Date(g.start)) + ' – ' + hm(new Date(g.end));
    $('g-info').replaceChildren([g.reason && reasonText(g.reason), place(g)].filter(Boolean).join(' · '),
      g.lat == null ? '' : ' ', g.lat == null ? '' : el('a', { href: mapUrl(g.lat, g.lon), target: '_blank', rel: 'noopener', textContent: tr('Map') }));
    $('segs').replaceChildren(...g.minutes.map((_, i) => { const s = el('div', { className: 'seg' }, el('i'), el('b')); s.dataset.i = i; return s; }));
    this.showMarks(); this.layout(); highlight();
    this.playing = play;
    const at = this.eventPosition();
    if (at) this.load(at.index, Math.max(0, at.time - 10)); else this.load(0, 0);
    api('probe?' + q({ lib: lib.id, group: g.id })).then((list) => {
      if (this.group !== g) return;
      list.forEach((p, i) => { this.states[i] = p.state; if (p.duration) this.durations[i] = p.duration; });
      this.layout(); syncMarks();
    }).catch(() => {});
  },

  // The event within the recording: which minute and second.
  eventPosition() {
    const g = this.group;
    if (!g || !g.event_time) return null;
    const t = new Date(g.event_time).getTime();
    let index = -1;
    g.minutes.forEach((m, i) => { if (new Date(m.start).getTime() <= t) index = i; });
    if (index < 0) return null;
    const time = (t - new Date(g.minutes[index].start)) / 1000;
    if (time > this.durations[index] + 5) return null;     // e.g. a part cut from before the event
    return { index, time: Math.min(time, this.durations[index]) };
  },

  load(index, time) {
    const gen = ++this.gen, m = this.group.minutes[index];
    this.index = index; this.pending = this.clock = time;
    this.keyframes = []; this.frames = null;
    if (this.stepping()) this.loadKeyframes();
    for (const [cam, t] of Object.entries(this.tiles)) {
      const clip = m.clips[cam], v = t.video;
      t.ok = false; t.failed = !clip; t.state = null;
      v.onloadedmetadata = v.onerror = null;
      t.note.hidden = !!clip; v.hidden = !clip;
      if (!clip) {
        t.note.textContent = tr('No recording from this camera');
        t.failed = true; v.removeAttribute('src'); v.load();
        continue;
      }
      v.onloadedmetadata = () => {
        if (gen !== this.gen) return;
        t.ok = true;
        const main = this.master();
        if (Math.abs(v.duration - this.durations[index]) > 0.5 && main === v) { this.durations[index] = v.duration; this.layout(); }
        const target = this.stepping() ? this.clock : main && main !== v && !main.seeking ? main.currentTime : this.pending;
        v.playbackRate = this.stepping() ? 1 : this.rate;
        if (target > 0) v.currentTime = Math.min(target, Math.max(0, v.duration - 0.01));
        if (this.playing && !this.stepping()) v.play().catch(() => {});
      };
      v.onerror = async () => {
        if (gen !== this.gen) return;
        t.ok = false; t.failed = true; v.hidden = true; t.note.hidden = false;
        t.note.textContent = '';
        const r = await api('clip_state?' + q({ lib: lib.id, clip: clip.id })).catch((e) => ({ state: 'missing', error: e.message }));
        if (gen !== this.gen) return;
        t.state = r.state;
        t.note.textContent = r.error || (r.state === 'encrypted' ? tr('Recording encrypted by the car')
          : r.state === 'missing' ? tr('Cannot read the file. Is the USB drive connected?') : tr('This clip cannot be played (damaged file)'));
        if (r.state === 'encrypted') t.note.append(el('button', { textContent: tr('Decrypt…'), onclick: (e) => { e.stopPropagation(); openLogin(); } }));
        // Skip a damaged minute; leave an encrypted or unavailable one with its message.
        const all = Object.values(this.tiles);
        if (this.playing && all.every((x) => x.failed && x.state !== 'encrypted' && x.state !== 'missing')) this.step(1, true);
      };
      const ports = state.media_ports;
      v.src = `http://127.0.0.1:${ports[Object.keys(this.tiles).indexOf(cam) % ports.length]}/clip/${lib.id}/${clip.id}?k=${KEY}`;
    }
    this.showMarks(); this.loadTele(); this.paint();
  },

  master() { const t = (this.big && this.tiles[this.big].ok && this.tiles[this.big]) || Object.values(this.tiles).find((x) => x.ok); return t && t.video; },
  videos() { return Object.values(this.tiles).filter((t) => t.ok).map((t) => t.video); },
  // Above 2x browsers cannot decode 6 cameras in time, so jump between keyframes.
  // Idea and measurements: tesla-dashcam-recovery (static/app.js, MIT).
  stepping() { return this.rate > 2; },
  async loadKeyframes() {
    const gen = this.gen, clip = Object.values(this.group.minutes[this.index].clips)[0];
    const list = await api('keyframes?' + q({ lib: lib.id, clip: clip.id })).catch(() => []);
    if (gen === this.gen) this.keyframes = list;
  },
  tick(seconds) {
    const m = this.master();
    if (!this.stepping() || !this.playing || !m) return;
    this.clock += Math.min(0.3, seconds) * this.rate;
    if (this.clock >= m.duration) return this.step(1, true);
    const at = this.keyframes.length ? this.keyframes.filter((k) => k <= this.clock).pop() || 0 : Math.floor(this.clock * 2) / 2;
    for (const v of this.videos()) if (!v.seeking && Math.abs(v.currentTime - at) > 0.01 && at < v.duration) v.currentTime = at;
  },
  time() { if (this.stepping()) return this.clock; const m = this.master(); return m && !m.seeking ? m.currentTime : this.pending; },
  play() {
    this.playing = true;
    if (this.stepping()) {
      if (this.clock >= this.durations[this.index] - 0.1 && this.index === this.group.minutes.length - 1) this.seek(0);
      return;
    }
    const m = this.master();
    if (m && m.ended) { if (this.index < this.group.minutes.length - 1) return this.step(1, true); this.seek(0); }
    this.videos().forEach((v) => v.play().catch(() => {}));
  },
  pause() { this.playing = false; this.videos().forEach((v) => v.pause()); },
  toggle() { if (this.playing) this.pause(); else this.play(); },
  step(d, auto) {
    const i = this.index + d;
    if (i < 0) return this.seek(0);
    if (i >= this.group.minutes.length) { if (auto) this.pause(); return; }
    this.load(i, 0);
  },
  seek(t) {
    this.pending = this.clock = Math.max(0, t);
    this.videos().forEach((v) => { v.currentTime = Math.min(this.pending, Math.max(0, v.duration - 0.01)); });
    if (this.playing && !this.stepping()) this.videos().forEach((v) => { if (v.paused) v.play().catch(() => {}); });
    this.paint();
  },
  goto(i, t) { if (i !== this.index) this.load(i, t); else this.seek(t); },
  skip(s) {
    const t = this.time() + s;
    if (t < 0 && this.index > 0) this.load(this.index - 1, Math.max(0, this.durations[this.index - 1] + t));
    else if (t >= this.durations[this.index] && this.index < this.group.minutes.length - 1) this.load(this.index + 1, t - this.durations[this.index]);
    else this.seek(t);
  },
  // Exactly one frame back or forward. Pauses first; steps wait for the picture instead of piling up.
  async stepFrame(d) {
    this.pause();
    if (this.stepBusy || !this.group || this.videos().some((v) => v.seeking)) return;
    const m = this.master();
    if (!m) return;
    this.stepBusy = true;
    try {
      const gen = this.gen;
      if (!this.frames) {
        const cam = Object.keys(this.tiles).find((c) => this.tiles[c].video === m);
        const list = await api('frames?' + q({ lib: lib.id, clip: this.group.minutes[this.index].clips[cam].id })).catch(() => []);
        if (gen !== this.gen) return;
        this.frames = list.length ? list : Array.from({ length: Math.round(m.duration * 36) }, (_, n) => n / 36);
      }
      const f = this.frames, now = this.time() + 0.002;
      let a = 0, b = f.length - 1;
      while (a < b) { const c = (a + b + 1) >> 1; if (f[c] <= now) a = c; else b = c - 1; }
      const n = a + d;
      if (n < 0) { if (this.index > 0) this.load(this.index - 1, this.durations[this.index - 1]); return; }
      if (n >= f.length) { if (this.index < this.group.minutes.length - 1) this.load(this.index + 1, 0); return; }
      // Aim at the middle of the frame, so that rounding never lands on its neighbour.
      this.seek((f[n] + (n + 1 < f.length ? f[n + 1] : m.duration)) / 2);
    } finally { this.stepBusy = false; }
  },
  toEvent() { const e = this.eventPosition(); if (e) this.goto(e.index, Math.max(0, e.time - 10)); },
  setRate(r) {
    const t = this.time(), was = this.stepping();
    this.rate = r;
    const now = this.stepping();
    this.videos().forEach((v) => { v.playbackRate = now ? 1 : r; if (now) v.pause(); });
    if (now && !was) { this.clock = t; if (this.group) this.loadKeyframes(); }
    if (was && !now && this.group) { this.seek(t); if (this.playing) this.play(); }
  },
  focus(cam) {
    if (cam && !this.tiles[cam]) return;
    this.big = Object.keys(this.tiles).length > 1 ? cam : null;
    editor.focused(cam);
    $('videos').classList.toggle('focus', !!this.big);
    for (const [c, t] of Object.entries(this.tiles)) t.box.classList.toggle('big', c === this.big);
  },
  toggleMark(i = this.index) { setRange(this.group, i * MIN, (i + 1) * MIN, !minuteMarked(this.group, i)); syncMarks(); },
  // Start or end the selection at the playback position.
  setEdge(start) {
    const g = this.group, p = this.place(this.index, this.time());
    const inside = rangesOf(g).find(([a, b]) => a < p && p < b);
    if (inside) setRange(g, start ? inside[0] : p, start ? p : inside[1], false);
    else if (start) setRange(g, p, (Math.floor(p / MIN) + 1) * MIN, true);
    else {
      const before = rangesOf(g).filter(([, b]) => b <= p).pop();
      setRange(g, before ? before[0] : this.index * MIN, p, true);
    }
    syncMarks();
  },
  // A timeline position as stored in the selection; the very edge of a clip is the minute boundary.
  place(i, t) {
    if (t >= this.durations[i] - 0.15) return (i + 1) * MIN;
    return i * MIN + (t < 0.15 ? 0 : Math.round(t * 100) / 100);
  },
  placeX(p, end) {
    let i = Math.floor(p / MIN), t = p - i * MIN;
    if (i >= this.group.minutes.length || (end && t === 0 && i > 0)) { i--; t = this.durations[i]; }
    return this.toX(i, t);
  },
  placeAt(p, end) {
    let i = Math.floor(p / MIN), t = p - i * MIN;
    if (i >= this.group.minutes.length || (end && t === 0 && i > 0)) { i--; t = this.durations[i]; }
    return { index: i, time: Math.min(t, this.durations[i]) };
  },
  showMarks() {
    if (!this.group) return;
    const list = rangesOf(this.group), box = $('ranges');
    while (box.children.length > list.length) box.lastChild.remove();
    while (box.children.length < list.length) {
      box.append(el('div', { className: 'range' }, el('div', { className: 'grip a', title: tr('Drag the start of the selection') }), el('div', { className: 'grip b', title: tr('Drag the end of the selection') })));
    }
    if (editor.on && edit) editor.render();
    list.forEach(([a, b], n) => {
      const x = this.placeX(a), r = box.children[n];
      r.style.left = x + 'px'; r.style.width = Math.max(2, this.placeX(b, true) - x) + 'px';
    });
    const on = minuteMarked(this.group, this.index);
    $('mark').classList.toggle('on', on); $('mark').textContent = on ? tr('Deselect minute') : tr('Select minute');
  },
  layout() {
    if (!this.group) return;
    [...$('segs').children].forEach((s, i) => {
      s.style.flexGrow = this.durations[i];
      s.className = 'seg ' + this.states[i] + (minuteArchived(this.group.minutes[i]) ? ' archived' : '');
    });
    const e = this.eventPosition();
    $('flag').hidden = !e; $('to-event').hidden = !e;
    if (e) $('flag').style.left = this.toX(e.index, e.time) + 'px';
    this.showMarks();
    this.paint();
  },
  toX(i, t) { const s = $('segs').children[i]; return s ? s.offsetLeft + s.offsetWidth * Math.min(1, t / this.durations[i]) : 0; },
  fromX(x) {
    const segs = [...$('segs').children];
    let i = segs.findIndex((s) => x < s.offsetLeft + s.offsetWidth);
    if (i < 0) i = segs.length - 1;
    const f = Math.min(0.999, Math.max(0, (x - segs[i].offsetLeft) / (segs[i].offsetWidth || 1)));
    return { index: i, time: f * this.durations[i] };
  },
  at(i, t) { return new Date(new Date(this.group.minutes[i].start).getTime() + t * 1000); },
  paint() {
    if (!this.group) return;
    const t = this.time();
    if (!scrub) $('head').style.left = this.toX(this.index, t) + 'px';
    const text = hms(this.at(this.index, t)) + ' · ' + tr('minute {n}/{all}', { n: this.index + 1, all: this.group.minutes.length });
    if ($('clock').textContent !== text) $('clock').textContent = text;
    const label = this.playing ? '⏸' : '▶';
    if ($('play').textContent !== label) { $('play').textContent = label; $('play').ariaLabel = this.playing ? tr('Pause') : tr('Play'); }
    this.paintTele(t);
  },
  // Cameras differ slightly in length; keep them in step with the main one.
  sync() {
    const m = this.master();
    if (!m || !this.playing || this.stepping() || m.seeking || m.readyState < 3) return;
    if (m.paused && !m.ended) m.play().catch(() => {});
    if (m.playbackRate !== this.rate) m.playbackRate = this.rate;
    for (const v of this.videos()) {
      if (v === m || v.seeking || v.readyState < 2 || m.currentTime >= v.duration - 0.1) continue;
      const d = v.currentTime - m.currentTime;
      if (Math.abs(d) > 0.4 * Math.max(1, this.rate)) {
        // Seeking too often only adds work for the decoders.
        if (performance.now() - (v.jumped || 0) > 1500) { v.jumped = performance.now(); v.currentTime = m.currentTime + 0.05 * this.rate; }
      } else v.playbackRate = Math.abs(d) > 0.04 ? this.rate * (1 - Math.max(-0.15, Math.min(0.15, d))) : this.rate;
      if (v.paused) v.play().catch(() => {});
    }
  },

  async loadTele() {
    this.tele = null;
    $('tele').hidden = !$('tele-on').checked;
    if ($('tele').hidden || !this.group) return;
    const gen = this.gen;
    const clip = Object.values(this.group.minutes[this.index].clips)[0];
    teleVisible(false, tr('Loading driving data…'));
    try {
      if (!clip) throw new Error(tr('No driving data.'));
      const data = await api('telemetry?' + q({ lib: lib.id, clip: clip.id }));
      if (gen === this.gen) { this.tele = data; teleVisible(true, ''); }
    } catch (e) { if (gen === this.gen) teleVisible(false, e.message); }
  },
  paintTele(t) {
    const d = this.tele;
    if (!d || $('tele').hidden) return;
    let a = 0, b = d.t.length - 1;
    while (a < b) { const c = (a + b + 1) >> 1; if (d.t[c] <= t + 0.001) a = c; else b = c - 1; }
    while (a > 0 && d.version[a] == null) a--;     // a frame without data: show the last known values
    const v = (k) => d[k][a] || 0;
    $('t-speed').textContent = Math.round(Math.abs(v('speed')) * 3.6);
    $('t-gear').textContent = GEARS[v('gear')] || '?';
    $('t-left').className = v('blinker_left') ? 'on' : ''; $('t-right').className = v('blinker_right') ? 'on' : '';
    $('t-wheel').style.transform = `rotate(${v('steering')}deg)`; $('t-steer').textContent = Math.round(v('steering')) + '°';
    $('t-gas').style.width = Math.max(0, Math.min(100, v('accelerator'))) + '%';
    $('t-brake').className = v('brake') ? 'on' : '';
    $('t-ap').textContent = AUTOPILOT[v('autopilot')] || '';
    const lat = v('lat'), lon = v('lon');
    $('t-gps').textContent = lat || lon ? `${lat.toFixed(5)}, ${lon.toFixed(5)}` : '';
    $('t-gps').href = mapUrl(lat, lon);
  },
};
function teleVisible(on, text) {
  for (const c of $('tele').children) c.hidden = !on && c.id !== 't-none';
  $('t-none').textContent = text; $('t-none').hidden = on;
}

// Timeline: the upper bar selects (click = whole minute, drag = any part, handles = change the start and
// end), the lower bar seeks.
let scrub = false, edit = null, lastSeek = 0, previewTimer;
const tl = $('timeline');
const tlX = (e) => e.clientX - tl.getBoundingClientRect().left;
function preview(p, final) {
  clearTimeout(previewTimer);
  const wait = final ? 0 : lastSeek + (p.index === viewer.index ? 150 : 400) - performance.now();
  if (wait > 0) { previewTimer = setTimeout(() => preview(p, true), wait); return; }
  lastSeek = performance.now();
  viewer.goto(p.index, p.time);
}
function tip(x, text) {
  $('tip').hidden = false; $('tip').textContent = text;
  $('tip').style.left = Math.max(40, Math.min(tl.clientWidth - 40, x)) + 'px';
}
function tlMove(e, final) {
  const x = Math.max(0, Math.min(tl.clientWidth, tlX(e) - (edit ? edit.shift : 0)));
  const p = viewer.fromX(x), g = viewer.group;
  if (edit) {
    if (!edit.moved && Math.abs(e.clientX - edit.x) < 4) { if (final && edit.minute != null) viewer.toggleMark(edit.minute); return; }
    if (!edit.moved) { edit.moved = true; viewer.pause(); }     // the preview shows the frame at the edge
    const at = x >= tl.clientWidth ? g.minutes.length * MIN : viewer.place(p.index, p.time);
    let a = Math.min(edit.fixed, at), b = Math.max(edit.fixed, at);
    if (b - a < 0.5) { if (edit.fixed <= at) b = a + 0.5; else a = b - 0.5; }
    marks.set(g.id, edit.before.map((r) => [...r]));
    setRange(g, a, b, true);
    viewer.showMarks();
    const from = viewer.placeAt(a), to = viewer.placeAt(b, true);
    let total = 0;
    for (let i = from.index; i <= to.index; i++) total += (i === to.index ? to.time : viewer.durations[i]) - (i === from.index ? from.time : 0);
    tip(x, `${hms(viewer.at(from.index, from.time))} – ${hms(viewer.at(to.index, to.time))} · ${seconds(total)}`);
    preview(viewer.placeAt(at, at === b), final);
    if (final) syncMarks();
  } else {
    tip(x, hms(viewer.at(p.index, p.time)));
    if (scrub) { $('head').style.left = x + 'px'; preview(p, final); }
  }
}
tl.onpointerdown = (e) => {
  if (!viewer.group || e.button) return;
  tl.setPointerCapture(e.pointerId);
  const grip = e.target.closest('.grip'), list = rangesOf(viewer.group);
  if (grip) {
    const n = [...$('ranges').children].indexOf(grip.parentElement), start = grip.classList.contains('a');
    const edgeX = start ? viewer.placeX(list[n][0]) : viewer.placeX(list[n][1], true);
    edit = { x: e.clientX, shift: tlX(e) - edgeX, fixed: list[n][start ? 1 : 0], before: list.filter((_, i) => i !== n), grip };
    grip.classList.add('held');
  } else if (e.clientY - tl.getBoundingClientRect().top < 23) {
    const p = viewer.fromX(tlX(e));
    edit = { x: e.clientX, shift: 0, fixed: viewer.place(p.index, p.time), before: list, minute: p.index };
  } else { scrub = true; tlMove(e, false); }
};
tl.onpointermove = (e) => { if (viewer.group) tlMove(e, false); };
tl.onpointerup = tl.onpointercancel = (e) => {
  if (scrub || edit) tlMove(e, true);
  if (edit && edit.grip) edit.grip.classList.remove('held');
  scrub = false; edit = null;
};
tl.onpointerleave = () => { if (!scrub && !edit) $('tip').hidden = true; };

$('play').onclick = () => viewer.toggle();
$('prev').onclick = () => viewer.step(-1);
$('next').onclick = () => viewer.step(1);
for (const [id, d] of [['frame-back', -1], ['frame-next', 1]]) {
  let hold;
  const stop = () => { clearTimeout(hold); clearInterval(hold); };
  $(id).onpointerdown = (e) => {
    if (e.button) return;
    $(id).setPointerCapture(e.pointerId);
    viewer.stepFrame(d);
    stop();
    hold = setTimeout(() => { hold = setInterval(() => viewer.stepFrame(d), 100); }, 400);
  };
  $(id).onpointerup = $(id).onpointercancel = $(id).onlostpointercapture = stop;
  $(id).onclick = (e) => { if (!e.detail) viewer.stepFrame(d); };      // keyboard; the mouse is handled above
}
$('to-event').onclick = () => viewer.toEvent();
$('mark').onclick = () => viewer.toggleMark();
$('set-in').onclick = () => viewer.setEdge(true);
$('set-out').onclick = () => viewer.setEdge(false);
$('rate').onchange = (e) => { viewer.setRate(+e.target.value); e.target.blur(); };
$('tele-on').onchange = (e) => { viewer.loadTele(); e.target.blur(); requestAnimationFrame(() => viewer.layout()); };
const fullscreen = () => (document.fullscreenElement ? document.exitFullscreen() : $('player').requestFullscreen());
$('full').onclick = fullscreen;
new ResizeObserver(() => { if (viewer.group) viewer.layout(); }).observe(tl);

document.addEventListener('keydown', (e) => {
  if ($('main').hidden || document.querySelector('dialog[open]') || !viewer.group || e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.target.matches('input[type=text],input[type=search],select')) return;
  // Keys work as usual on a visibly focused button or field.
  if ((e.key === ' ' || e.key === 'Enter') && e.target.matches('button:focus-visible,input:focus-visible,a:focus-visible')) return;
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const digit = '123456'.indexOf(key);
  if (editor.on && (editor.film || ['Delete', 'PageUp', 'PageDown'].includes(key))) {
    if (editor.film && (key === ' ' || key === 'Escape')) { e.preventDefault(); editor.stopFilm(); }
    return;
  }
  const run = {
    ' ': () => viewer.toggle(), ArrowLeft: () => viewer.skip(-5), ArrowRight: () => viewer.skip(5),
    ArrowUp: () => viewer.step(-1), ArrowDown: () => viewer.step(1),
    PageUp: () => sibling(-1), PageDown: () => sibling(1),
    ',': () => viewer.stepFrame(-1), '.': () => viewer.stepFrame(1),
    Enter: () => { if (editor.on) editor.add(); },
    Delete: () => { if (!$('delete').disabled) $('delete').click(); },
    i: () => viewer.setEdge(true), o: () => viewer.setEdge(false),
    x: () => viewer.toggleMark(), e: () => viewer.toEvent(), f: fullscreen, 0: () => viewer.focus(null), Escape: () => viewer.focus(null),
  }[key] || (digit >= 0 && key ? () => viewer.focus(CAM_KEYS[digit]) : null);
  if (run) { e.preventDefault(); run(); }
});
function sibling(d) {
  const shown = visible(), g = shown[shown.indexOf(viewer.group) + d];
  if (!g) return;
  viewer.open(g, viewer.playing);
  $('list').querySelector('.card.on')?.scrollIntoView({ block: 'nearest' });
}

(function frame() { viewer.paint(); requestAnimationFrame(frame); })();
setInterval(() => viewer.sync(), 250);
let ticked = performance.now();
setInterval(() => { const now = performance.now(); viewer.tick((now - ticked) / 1000); ticked = now; }, 125);
// Keep the browser menu only in text fields, where it is used for pasting.
document.addEventListener('contextmenu', (e) => { if (!e.target.matches('input[type=text],input[type=search],input[type=password]')) e.preventDefault(); });
setInterval(refreshDrives, 3000);
document.querySelectorAll('.lang').forEach((s) => {
  s.onchange = act(async () => {
    await api('language', { lang: s.value });
    await setLanguage(s.value);
    s.blur();
    if (!$('start').hidden) return showStart();
    remember();
    await loadLibrary();
    if (lastJobs) { seenWork = null; renderWork(lastJobs.work); }
  });
});

window.addEventListener('DOMContentLoaded', async () => {      // editor.js is loaded by then
  try {
    state = await api('state');
    await setLanguage(state.lang);
    if (state.library_id) await loadLibrary(); else await showStart();
  } catch (e) { $('start-error').textContent = e.message; $('start-error').hidden = false; }
  const events = new EventSource('/api/events?k=' + KEY);
  let first = true;
  events.onmessage = (e) => {
    const jobs = JSON.parse(e.data);
    if (first) {
      // Skip the scan whose result is already shown; a newer one (finished while the page loaded) must be loaded.
      if (jobs.scan && !running(jobs.scan) && lib && (jobs.scan.status !== 'done' || jobs.scan.result.library_id === lib.id)) seenScan = jobs.scan.id;
      if (jobs.login && !running(jobs.login)) seenLogin = jobs.login.id;
    }
    first = false;
    onJobs(jobs);
  };
});
