'use strict';
// Advanced editing: a film put together from shots of different cameras. The player and the timeline are shared
// with the normal view (app.js); here the selection on the timeline is the shot being chosen or changed.
const editor = {
  on: false, group: null, shots: [], active: null, cam: 'front', stash: null, drafts: new Map(), plan: null, planned: 0, film: null, saving: false,

  key: (g) => g.folder + g.start,
  enter() {
    const g = viewer.group;
    if (!g) return;
    this.on = true; this.group = g; this.active = null; this.plan = null;
    this.shots = this.drafts.get(this.key(g)) || [];
    // Selections made for copying come back when leaving.
    this.stash = [...marks];
    marks.clear();
    $('main').classList.add('editing');
    $('editor').hidden = false;
    this.choose(viewer.big && g.cameras.includes(viewer.big) ? viewer.big : g.cameras.includes('front') ? 'front' : g.cameras[0]);
    syncMarks();
    viewer.layout();
    this.render(); this.replan();
  },
  leave() {
    if (!this.on) return;
    this.stopFilm();
    this.on = false;
    marks.clear();
    for (const [id, list] of this.stash) marks.set(id, list);
    $('main').classList.remove('editing');
    $('editor').hidden = true;
    $('edit-dlg').close();
    if (lib) { syncMarks(); viewer.layout(); }
  },
  choose(cam) {
    this.cam = cam;
    viewer.focus(cam);
    if (this.active != null) { this.shots[this.active].cam = cam; this.changed(); }
    this.render();
  },
  // Called by the player when a picture is clicked.
  focused(cam) { if (this.on && cam && cam !== this.cam) this.choose(cam); },

  // --- choosing shots ---
  selection() { return rangesOf(this.group); },
  marksChanged() {
    if (!this.on) return;
    if (this.active != null) {
      const list = this.selection(), s = this.shots[this.active];
      if (list.length !== 1) this.active = null;
      else if (s.a !== list[0][0] || s.b !== list[0][1]) { [s.a, s.b] = list[0]; this.changed(); }
    }
    this.render();
  },
  add() {
    if (this.active != null) return this.done();
    const list = this.selection();
    if (!list.length) return;
    for (const [a, b] of list) this.shots.push({ cam: this.cam, a, b });
    const end = viewer.placeAt(list[list.length - 1][1], true);
    marks.clear(); syncMarks();
    // The next shot usually starts where this one ended.
    viewer.pause(); viewer.goto(end.index, end.time);
    this.changed();
    $('shots').lastChild?.scrollIntoView({ block: 'nearest' });
  },
  done() { this.active = null; marks.clear(); syncMarks(); },
  edit(n) {
    this.stopFilm();
    if (this.active === n) return this.done();
    const s = this.shots[n];
    this.active = null;
    marks.clear(); setRange(this.group, s.a, s.b, true);
    this.active = n; this.cam = s.cam;
    viewer.focus(s.cam); viewer.pause();
    const from = viewer.placeAt(s.a);
    viewer.goto(from.index, from.time);
    syncMarks();
  },
  move(from, to) {
    if (to < 0 || to >= this.shots.length || from === to) return;
    const active = this.shots[this.active];
    this.shots.splice(to, 0, ...this.shots.splice(from, 1));
    this.active = active ? this.shots.indexOf(active) : null;
    this.changed();
  },
  remove(n) {
    if (this.active === n) this.done(); else if (this.active > n) this.active--;
    this.shots.splice(n, 1);
    this.changed();
  },
  copy(n) { this.shots.splice(n + 1, 0, { ...this.shots[n] }); if (this.active > n) this.active++; this.changed(); },
  changed() { this.drafts.set(this.key(this.group), this.shots); this.stopFilm(); this.render(); this.replan(); },

  seconds(a, b) {
    const from = viewer.placeAt(a), to = viewer.placeAt(b, true);
    let total = 0;
    for (let i = from.index; i <= to.index; i++) total += (i === to.index ? to.time : viewer.durations[i]) - (i === from.index ? from.time : 0);
    return total;
  },
  render() {
    if (!this.on) return;
    const grid = this.group.cameras.some((c) => c.endsWith('pillar')) ? GRID6 : GRID4;
    $('edit-cams').replaceChildren(...grid.filter((c) => this.group.cameras.includes(c)).map((c) => {
      const b = el('button', { textContent: tr(CAMS[c]), onclick: () => this.choose(c) });
      b.setAttribute('aria-pressed', c === this.cam);
      return b;
    }));
    const list = this.selection(), total = list.reduce((s, [a, b]) => s + this.seconds(a, b), 0);
    $('edit-add').disabled = !list.length;
    $('edit-add').textContent = this.active != null ? tr('Done') : tr('Add to film') + (list.length ? ` · ${tr(CAMS[this.cam])} · ${num(total, 1)} s` : '');
    $('edit-hint').textContent = this.active != null ? tr('Changing shot {n}. Drag its edges on the timeline or choose another camera.', { n: this.active + 1 })
      : tr('Choose a camera, select a part on the timeline (I, O) and add it to the film.');
    $('shots').replaceChildren(...this.shots.map((s, n) => this.item(s, n)));
    $('edit-empty').hidden = this.shots.length > 0;
    $('edit-play').disabled = !this.shots.length;
    $('edit-save').disabled = !this.shots.length || working || this.saving;
    $('edit-play').textContent = this.film ? tr('Stop') : tr('Play film');
    this.quality();
  },
  item(s, n) {
    const from = viewer.placeAt(s.a), to = viewer.placeAt(s.b, true);
    const button = (text, title, run, off) => el('button', { textContent: text, title, ariaLabel: title, disabled: !!off, onclick: (e) => { e.stopPropagation(); run(); } });
    const li = el('li', { draggable: true, className: n === this.active ? 'on' : '', onclick: () => this.edit(n) },
      el('span', { className: 'no', textContent: n + 1 }),
      el('div', { className: 'grow' }, el('button', { className: 'name', textContent: tr(CAMS[s.cam]), title: tr('Change this shot') }),
        el('div', { className: 'muted', textContent: `${hms(viewer.at(from.index, from.time))} – ${hms(viewer.at(to.index, to.time))} · ${num(this.seconds(s.a, s.b), 1)} s` })),
      button('↑', tr('Move up'), () => this.move(n, n - 1), !n), button('↓', tr('Move down'), () => this.move(n, n + 1), n === this.shots.length - 1),
      button('⧉', tr('Duplicate'), () => this.copy(n)), button('✕', tr('Remove'), () => this.remove(n)));
    li.ondragstart = (e) => { e.dataTransfer.setData('text/x-shot', n); e.dataTransfer.effectAllowed = 'move'; };
    li.ondragover = (e) => { if (e.dataTransfer.types.includes('text/x-shot')) { e.preventDefault(); li.classList.add('over'); } };
    li.ondragleave = () => li.classList.remove('over');
    li.ondrop = (e) => { e.preventDefault(); this.move(+e.dataTransfer.getData('text/x-shot'), n); };
    return li;
  },

  // --- the plan: which shots can be copied ---
  body() { return { lib: lib.id, group: this.group.id, shots: this.shots, captions: this.marked() }; },
  shown: () => ({ captions: $('edit-captions').checked, tele: $('edit-tele').checked, gps: $('edit-gps').checked }),
  marked() { return Object.values(this.shown()).some(Boolean); },
  replan() {
    clearTimeout(this.timer);
    this.plan = null; this.error = '';
    const id = ++this.planned;
    this.quality();
    if (!this.shots.length) return;
    this.timer = setTimeout(async () => {
      let plan = null, error = '';
      try { plan = await api('edit_plan', this.body()); } catch (e) { error = e.message; }
      if (id !== this.planned || !this.on) return;
      this.plan = plan; this.error = error;
      this.quality();
    }, 250);
  },
  quality() {
    const p = this.plan, box = $('edit-quality');
    $('edit-total').textContent = !this.shots.length ? '' : tr('Whole film: {time}', { time: num(p ? p.seconds : this.shots.reduce((s, x) => s + this.seconds(x.a, x.b), 0), 1) + ' s' });
    box.className = !p ? 'muted' : p.encoded ? 'warn' : 'safe';
    box.textContent = this.error || (!this.shots.length ? '' : !p ? tr('Checking the shots…')
      : !p.encoded ? '✓ ' + tr('No loss of quality: the frames are copied unchanged.')
        : this.marked() ? tr('The chosen data are part of the picture, so the whole film has to be encoded again.')
          : tr('The front camera records a larger picture than the others. You will choose how to save it.'));
    if (this.error) box.className = 'error';
  },

  // --- watching the whole film ---
  async playFilm(at = 0) {
    if (this.film) return this.stopFilm();
    if (this.active != null) this.done();
    let plan = this.plan;
    try { plan = plan || await api('edit_plan', this.body()); } catch (e) { return toast(e.message); }
    viewer.pause();
    const pieces = plan.shots.flatMap((list, shot) => list.map((p) => ({ ...p, shot })));
    const videos = [0, 1].map(() => el('video', { muted: true, playsInline: true, preload: 'auto', disablePictureInPicture: true }));
    const label = el('label'), canvas = el('canvas'), film = this.film = { pieces, videos };
    const show = this.shown();
    $('film').replaceChildren(...videos, canvas, label);
    $('film').hidden = false;
    this.render();
    const prepare = (n) => new Promise((resolve) => {
      const p = pieces[n], v = videos[n % 2];
      v.onloadedmetadata = () => { v.currentTime = p.start + 0.005; };
      v.onseeked = () => resolve(v); v.onerror = () => resolve(null);
      const ports = state.media_ports;
      v.src = `http://127.0.0.1:${ports[n % ports.length]}/clip/${lib.id}/${p.clip}?k=${KEY}&n=${n}`;
    });
    let next = prepare(at);
    for (let n = at; n < pieces.length; n++) {
      const v = await next, p = pieces[n];
      if (this.film !== film) return;
      next = n + 1 < pieces.length ? null : undefined;
      if (!v) { toast(tr('This clip cannot be played (damaged file)')); break; }
      videos.forEach((x) => x.classList.toggle('front', x === v));
      videos.forEach((x) => { if (x !== v) x.pause(); });
      label.textContent = `${p.shot + 1}/${plan.shots.length} · ${tr(CAMS[p.cam])}`;
      [...$('shots').children].forEach((li, i) => li.classList.toggle('playing', i === p.shot));
      if (next === null) next = prepare(n + 1);
      const overlay = await makeOverlay(p, show, lib.id, this.group);
      if (this.film !== film) return;
      canvas.width = v.videoWidth; canvas.height = v.videoHeight;
      const g = canvas.getContext('2d');
      let shown = '';
      await v.play().catch(() => {});
      const end = p.start + p.seconds;
      await new Promise((resolve) => {
        const check = () => {
          const marks = overlay(v.currentTime, canvas.width, canvas.height), key = marks.map((m) => m.key).join('|');
          if (key !== shown) { shown = key; g.clearRect(0, 0, canvas.width, canvas.height); for (const m of marks) g.drawImage(m.canvas, m.x, m.y); }
          if (this.film !== film || v.ended || v.error || v.currentTime >= end - 0.01) resolve(); else requestAnimationFrame(check);
        };
        check();
      });
      if (this.film !== film) return;
    }
    this.stopFilm();
  },
  stopFilm() {
    if (!this.film) return;
    for (const v of this.film.videos) { v.onseeked = v.onerror = v.onloadedmetadata = null; v.removeAttribute('src'); v.load(); }
    this.film = null;
    $('film').hidden = true; $('film').replaceChildren();
    this.render();
  },

  // --- saving ---
  openDialog() {
    this.stopFilm();
    if (!this.plan) return toast(this.error || tr('Checking the shots…'));
    viewer.pause();
    if (!$('edit-name').value || this.named !== this.group) {
      const p = (n) => String(n).padStart(2, '0'), first = this.plan.shots[0][0], d = viewer.at(first.minute, first.start);
      $('edit-name').value = `DashClip ${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}-${p(d.getMinutes())}-${p(d.getSeconds())}`;
      this.named = this.group;
    }
    $('edit-dest').value = $('edit-dest').value || state.dest;
    const mixed = this.plan.encoded > 0, captions = this.marked();
    const can = 'VideoEncoder' in window;
    $('edit-how').hidden = !mixed;
    // Never encode unless asked to: separate files are the default.
    $('how-files').checked = !captions; $('how-film').checked = captions;
    $('how-files').disabled = captions; $('how-film').disabled = !can;
    $('how-files-text').textContent = tr('Separate files, one for each shot, numbered in order. No loss of quality.');
    $('how-film-text').textContent = !can ? tr('One film: this browser cannot encode video.')
      : captions ? tr('One film with the chosen data in the picture. Everything is encoded again in high quality.')
        : tr('One film. {kept}: copied unchanged. The other shots ({time}) are enlarged and encoded again in high quality.', { kept: this.plan.kept.map((c) => tr(CAMS[c])).join(', '), time: num(this.plan.encoded, 1) + ' s' });
    $('edit-strip').checked = false;
    showError('edit-error', '');
    this.dialogText();
    $('edit-dlg').showModal();
  },
  dialogText() {
    // Encoded frames carry no hidden data, only copied ones do.
    $('edit-privacy').hidden = !this.plan.kept.length && $('how-film').checked;
    const p = this.plan, n = p.shots.length, one = !p.encoded || $('how-film').checked;
    $('edit-sum').textContent = `${num(p.seconds, 1)} s · ` + (p.encoded && !one ? files(n) : files(1)) + ` · ${p.width}×${p.height}` + (p.encoded ? '' : ' · ' + tr('no loss of quality'));
    if (p.encoded && !one) $('edit-sum').textContent = `${num(p.seconds, 1)} s · ${files(n)} · ` + tr('no loss of quality');
  },
  async save() {
    const mixed = this.plan.encoded > 0, encode = mixed && $('how-film').checked;
    showError('edit-error', '');
    $('edit-ok').disabled = true;
    try {
      let encoder = null;
      if (encode) encoder = await pickEncoder(this.plan.width, this.plan.height);
      const show = this.shown();
      const plan = await api('edit_save', { ...this.body(), dest: $('edit-dest').value, name: $('edit-name').value, separate: mixed && !encode, encode, strip: $('edit-strip').checked });
      state.dest = $('edit-dest').value;
      $('edit-dlg').close();
      if (encode) this.encodeFilm(plan, encoder, show, lib.id, this.group);
    } catch (e) { showError('edit-error', e.message); } finally { $('edit-ok').disabled = false; }
  },
  async encodeFilm(plan, config, show, library, group) {
    this.saving = true; this.render();
    try { await encodeFilm(plan, config, show, library, group); }
    catch (e) {
      // The server's own message is better, unless the problem is here.
      if (lastJobs && running(lastJobs.work) && lastJobs.work.id === plan.job) { await api('cancel', { job: 'work' }).catch(() => {}); toast(tr('The film could not be encoded: {error}', { error: e.message })); }
    } finally { this.saving = false; this.render(); }
  },
};

const BITRATE = 8;          // bits per pixel and second; about four times what the car uses
// A setup that really works here: supported on paper is not enough, so encode a few test frames.
async function pickEncoder(width, height) {
  for (const hardwareAcceleration of ['no-preference', 'prefer-software']) {
    for (const codec of ['avc1.640033', 'avc1.4D0033', 'avc1.42E033']) {
      const config = { codec, width, height, bitrate: width * height * BITRATE, framerate: 36, latencyMode: 'quality', hardwareAcceleration, avc: { format: 'avc' } };
      const r = await VideoEncoder.isConfigSupported(config).catch(() => null);
      if (r && r.supported && await tryEncoder(config)) return config;
    }
  }
  throw new Error(tr('This computer cannot encode a film of this size. Choose separate files.'));
}
async function tryEncoder(config) {
  let got = 0, described = false, encoder = null;
  const w = config.width / 2 & ~1, h = config.height / 2 & ~1;      // the encoder also has to enlarge the picture
  try {
    encoder = new VideoEncoder({ output: (c, m) => { got++; if (m && m.decoderConfig && m.decoderConfig.description) described = true; }, error: () => { got = -100; } });
    encoder.configure(config);
    for (let n = 0; n < 4; n++) {
      const frame = new VideoFrame(new Uint8Array(w * h * 3 / 2).fill(100 + n), { format: 'I420', codedWidth: w, codedHeight: h, timestamp: n * 27777, duration: 27777, colorSpace: VIDEO });
      encoder.encode(frame, { keyFrame: !n });
      frame.close();
    }
    await Promise.race([encoder.flush(), new Promise((r) => { setTimeout(r, 8000); })]);
  } catch (e) { return false; } finally { if (encoder && encoder.state !== 'closed') encoder.close(); }
  return got === 4 && described;
}
const VIDEO = { matrix: 'bt709', primaries: 'bt709', transfer: 'bt709', fullRange: false };

// The frame for the encoder. The numbers of the decoder are passed on as they are (drawing them on a canvas would
// change the brightness range); the encoder enlarges the picture itself.
async function toPicture(frame, options, marks) {
  if (!['I420', 'NV12'].includes(frame.format)) return new VideoFrame(frame, options);
  const { width, height } = frame.visibleRect, data = new Uint8Array(frame.allocationSize());
  const layout = await frame.copyTo(data);
  for (const m of marks) stamp(data, layout, frame.format, width, height, m);
  return new VideoFrame(data, { ...options, format: frame.format, codedWidth: width, codedHeight: height, layout, colorSpace: frame.colorSpace.toJSON() });
}

async function encodeFilm(plan, config, show, library, group) {
  const pieces = plan.shots.flat();
  let failed = null, waiting = [], avcc = null, sent = false;
  const lengths = new Map();        // timestamp -> how long the frame is shown
  const encoder = new VideoEncoder({
    output: (chunk, meta) => {
      if (meta && meta.decoderConfig && meta.decoderConfig.description && !avcc) avcc = new Uint8Array(meta.decoderConfig.description.slice ? meta.decoderConfig.description.slice(0) : meta.decoderConfig.description);
      const data = new Uint8Array(chunk.byteLength);
      chunk.copyTo(data);
      waiting.push({ data, seconds: lengths.get(chunk.timestamp), key: chunk.type === 'key' });
      lengths.delete(chunk.timestamp);
    },
    error: (e) => { failed = failed || e; },
  });
  encoder.configure(config);
  const send = async (piece, last) => {
    const frames = waiting; waiting = [];
    const head = new TextEncoder().encode(JSON.stringify({ piece, last, config: !sent && avcc ? btoa(String.fromCharCode(...avcc)) : '', frames: frames.map((f) => [f.data.length, f.seconds, f.key]) }));
    if (avcc) sent = true;
    const size = new Uint8Array(4);
    new DataView(size.buffer).setUint32(0, head.length);
    const r = await fetch('/film', { method: 'POST', headers: { 'X-Key': KEY }, body: new Blob([size, head, ...frames.map((f) => f.data)]) });
    if (!r.ok) throw new Error((await r.json()).error);
  };
  const pause = () => new Promise((r) => { const c = new MessageChannel(); c.port1.onmessage = r; c.port2.postMessage(0); });
  const settle = async (busy) => { while (busy() && !failed) await new Promise((r) => { setTimeout(r, 4); }); if (failed) throw failed; };
  let clock = 0;                    // microseconds
  try {
    for (const [number, p] of pieces.entries()) {
      if (p.copy) continue;
      const info = await api('edit_clip?' + q({ lib: library, clip: p.clip }));
      const overlay = await makeOverlay(p, show, library, group);
      let order = Promise.resolve(), pending = 0;
      const pass = async (frame) => {
        const i = Math.round(frame.timestamp);
        try {
          if (i < p.first || i >= p.last || failed) return;
          const duration = Math.round(info.seconds[i] * 1e6), picture = await toPicture(frame, { timestamp: clock, duration }, overlay(info.times[i], frame.visibleRect.width, frame.visibleRect.height));
          lengths.set(clock, info.seconds[i]);
          clock += duration;
          encoder.encode(picture, { keyFrame: (i - p.first) % 36 === 0 });
          picture.close();
        } catch (e) { failed = failed || e; } finally { frame.close(); pending--; }
      };
      const decoder = new VideoDecoder({
        output: (frame) => { pending++; order = order.then(() => pass(frame)); },
        error: (e) => { failed = failed || e; },
      });
      const description = Uint8Array.from(info.config.match(/../g), (h) => parseInt(h, 16));
      // The car writes too low a level in the file, so ask for a decoder that really fits.
      decoder.configure({ codec: 'avc1.' + info.config.slice(2, 6) + '33', codedWidth: info.width, codedHeight: info.height, description });
      const keys = new Set(info.keys);
      let at = info.keys.filter((k) => k <= p.first).pop() || 0;
      while (at < p.last) {
        const to = Math.min(p.last, at + 24);
        const r = await fetch(`/frames/${library}/${p.clip}/${at}/${to}`, { headers: { 'X-Key': KEY } });
        if (!r.ok) throw new Error((await r.json()).error);
        const data = await r.arrayBuffer(), view = new DataView(data);
        for (let pos = 0; pos < data.byteLength; at++) {
          const size = view.getUint32(pos);
          decoder.decode(new EncodedVideoChunk({ type: keys.has(at) ? 'key' : 'delta', timestamp: at, data: new Uint8Array(data, pos + 4, size) }));
          pos += 4 + size;
        }
        await settle(() => decoder.decodeQueueSize > 6 || pending > 6 || encoder.encodeQueueSize > 6);
        if (waiting.length > 30) await send(number, false);
        await pause();
      }
      await decoder.flush(); await order; decoder.close();
      await encoder.flush();
      if (failed) throw failed;
      await send(number, true);
    }
  } finally { if (encoder.state !== 'closed') encoder.close(); }
}
// What is written on the picture at a given second of a clip: a list of small images with their place.
async function makeOverlay(p, show, library, group) {
  const start = new Date(group.minutes[p.minute].start).getTime(), camera = tr(CAMS[p.cam]), last = {};
  let tele = null;
  if (show.tele || show.gps) {
    const clips = [p.clip, ...Object.values(group.minutes[p.minute].clips).map((c) => c.id).filter((id) => id !== p.clip)];
    for (const clip of clips.slice(0, 2)) {
      tele = await api('telemetry?' + q({ lib: library, clip })).catch(() => null);
      if (tele) break;
    }
  }
  const keep = (name, key, draw) => { if (!last[name] || last[name].key !== key) last[name] = Object.assign(draw(), { key }); return last[name]; };
  return (seconds, width, height) => {
    const out = [];
    if (show.captions) {
      const time = new Date(start + seconds * 1000), text = `${date(time)}  ${hms(time)}  ·  ${camera}`;
      out.push(keep('caption', text + height, () => drawCaption(text, height)));
    }
    const d = tele && teleAt(tele, seconds);
    if (d && show.gps && d.place) {
      const line = out.length;
      out.push(keep('gps', d.place + height, () => drawCaption(d.place, height, line)));
    }
    if (d && show.tele) {
      const { place: _, ...rest } = d, line = fitsBeside(width, height) ? 0 : out.length;
      out.push(keep('tele', [JSON.stringify(rest), line, width, height].join(), () => drawTele(d, width, height, line)));
    }
    return out;
  };
}
function teleAt(data, seconds) {
  let a = 0, b = data.t.length - 1;
  while (a < b) { const c = (a + b + 1) >> 1; if (data.t[c] <= seconds + 0.001) a = c; else b = c - 1; }
  while (a > 0 && data.version[a] == null) a--;
  if (data.version[a] == null) return null;
  const v = (k) => data[k][a] || 0;
  const lat = v('lat'), lon = v('lon');
  return { place: lat || lon ? `GPS  ${lat.toFixed(5)}, ${lon.toFixed(5)}` : '', speed: Math.round(Math.abs(v('speed')) * 3.6), gear: GEARS[v('gear')] || '?', left: !!v('blinker_left'), right: !!v('blinker_right'),
    wheel: Math.round(v('steering')), gas: Math.round(Math.max(0, Math.min(100, v('accelerator')))), brake: !!v('brake'), auto: AUTOPILOT[v('autopilot')] || '' };
}
const markFont = (size) => `600 ${size}px "Segoe UI", system-ui, sans-serif`;
// line 0 is the lowest one
function markBox(width, height, size, line) {
  const w = Math.ceil(width) + 1 & ~1, h = Math.round(size * 1.8) + 1 & ~1;
  const canvas = new OffscreenCanvas(w, h), g = canvas.getContext('2d', { willReadFrequently: true });
  g.fillStyle = 'rgba(0,0,0,.55)'; g.fillRect(0, 0, w, h);
  g.font = markFont(size); g.textBaseline = 'middle'; g.fillStyle = '#fff';
  return { canvas, g, w, h, x: size & ~1, y: height - Math.round(size * (3 + line * 1.95)) & ~1 };
}
function drawCaption(text, height, line = 0) {
  const size = Math.round(height / 32), pad = Math.round(size * 0.5), g = new OffscreenCanvas(1, 1).getContext('2d');
  g.font = markFont(size);
  const m = markBox(g.measureText(text).width + pad * 2, height, size, line);
  m.g.fillText(text, pad, m.h / 2);
  return m;
}
// Whether driving data in the right corner fit beside the texts on the left. Checked with the longest possible
// texts, so that the place stays the same in the whole film.
function fitsBeside(width, height) {
  // Measured at one size, so that large and small cameras of the same shape give the same answer.
  const s = 32, g = new OffscreenCanvas(1, 1).getContext('2d');
  g.font = markFont(s);
  const wide = (text) => g.measureText(text).width;
  const camera = Math.max(...Object.values(CAMS).map((c) => wide(tr(c))));
  const left = s * 2 + wide('28.08.2028  20:08:08  ·  ') + camera;
  return left + teleWidth(s, wide, 'Autosteer') < width / height * s * 32 - s;
}
const teleWidth = (s, wide, auto) => s * 14.4 + wide(' km/h') + wide(tr('BRAKE')) + (auto ? wide(auto) + s * 0.7 : 0);
// Everything has its own place, so nothing jumps when the numbers change.
function drawTele(d, width, height, line) {
  const s = Math.round(height / 32), brake = tr('BRAKE'), probe = new OffscreenCanvas(1, 1).getContext('2d');
  probe.font = markFont(s);
  const wide = (text) => probe.measureText(text).width, unit = wide(' km/h');
  const m = markBox(teleWidth(s, wide, d.auto), height, s, line), { g } = m, mid = m.h / 2;
  m.x = Math.max(0, width - m.w - m.x) & ~1;
  let x = s * 0.5;
  // First, so that the rest stays in place when Autopilot goes on or off.
  if (d.auto) { g.fillStyle = '#5aa9ff'; g.fillText(d.auto, x, mid); g.fillStyle = '#fff'; x += wide(d.auto) + s * 0.7; }
  g.textAlign = 'right'; g.fillText(d.speed, x + s * 1.9, mid);
  g.textAlign = 'left'; g.fillText(' km/h', x + s * 1.9, mid);
  x += s * 2.9 + unit;
  g.textAlign = 'center'; g.fillText(d.gear, x + s * 0.3, mid); g.textAlign = 'left';
  x += s * 1.4;
  const off = 'rgba(255,255,255,.25)';
  for (const [on, side] of [[d.left, -1], [d.right, 1]]) {
    g.fillStyle = on ? '#4fd37d' : off;
    g.beginPath(); g.moveTo(x + s * (0.4 + side * 0.4), mid); g.lineTo(x + s * (0.4 - side * 0.35), mid - s * 0.4); g.lineTo(x + s * (0.4 - side * 0.35), mid + s * 0.4); g.fill();
    x += s * 1.05;
  }
  x += s * 0.9;
  g.save(); g.translate(x, mid); g.rotate(d.wheel * Math.PI / 180);
  g.strokeStyle = '#fff'; g.lineWidth = s * 0.13;
  g.beginPath(); g.arc(0, 0, s * 0.5, 0, 7); g.moveTo(-s * 0.5, 0); g.lineTo(s * 0.5, 0); g.moveTo(0, 0); g.lineTo(0, s * 0.5); g.stroke();
  g.restore();
  g.fillStyle = '#fff'; g.fillText(d.wheel + '°', x + s * 0.85, mid);
  x += s * 3.7;
  g.fillStyle = off; g.fillRect(x, mid - s * 0.17, s * 2, s * 0.34);
  g.fillStyle = '#4fd37d'; g.fillRect(x, mid - s * 0.17, s * 2 * d.gas / 100, s * 0.34);
  x += s * 2.4;
  g.fillStyle = d.brake ? '#ff6b5e' : off; g.fillText(brake, x, mid);
  return m;
}
// Blends an image into the brightness and colour planes of a frame (BT.709, limited range).
function stamp(data, layout, format, width, height, m) {
  const pixels = m.data = m.data || m.g.getImageData(0, 0, m.w, m.h).data;
  const w = Math.min(m.w, width - m.x), planes = format === 'NV12' ? [[1, 2, 0], [1, 2, 1]] : [[1, 1, 0], [2, 1, 0]];
  for (let y = 0; y < m.h; y++) {
    for (let x = 0; x < w; x++) {
      const at = (y * m.w + x) * 4, cover = pixels[at + 3] / 255, r = pixels[at], v = pixels[at + 1], b = pixels[at + 2];
      const i = layout[0].offset + (m.y + y) * layout[0].stride + m.x + x;
      data[i] = data[i] * (1 - cover) + (16 + 0.1826 * r + 0.6142 * v + 0.0620 * b) * cover;
      if (y % 2 || x % 2) continue;
      const colours = [128 - 0.1006 * r - 0.3386 * v + 0.4392 * b, 128 + 0.4392 * r - 0.3989 * v - 0.0403 * b];
      for (let n = 0; n < 2; n++) {
        const [plane, step, shift] = planes[n], c = layout[plane].offset + (m.y + y >> 1) * layout[plane].stride + (m.x + x >> 1) * step + shift;
        data[c] = data[c] * (1 - cover) + colours[n] * cover;
      }
    }
  }
}

$('advanced').onclick = () => editor.enter();
$('edit-back').onclick = () => editor.leave();
$('edit-add').onclick = () => editor.add();
$('edit-captions').onchange = $('edit-tele').onchange = $('edit-gps').onchange = () => { editor.stopFilm(); editor.replan(); };
$('edit-play').onclick = () => editor.playFilm();
$('edit-save').onclick = () => editor.openDialog();
$('how-files').onchange = $('how-film').onchange = () => editor.dialogText();
$('edit-cancel').onclick = () => $('edit-dlg').close();
$('edit-pick').onclick = act(async () => {
  const r = await api('pick', { title: tr('Where to save the film'), initial: $('edit-dest').value });
  if (r.path) $('edit-dest').value = r.path;
});
$('edit-form').onsubmit = (e) => { e.preventDefault(); editor.save(); };
