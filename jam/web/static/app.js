"use strict";
/* Jam browser UI. Talks to the local Python server:
   SSE /api/events for live state, GET /api/chart for the chart + scales,
   POST /api/... for controls. */

const $ = (id) => document.getElementById(id);
const PLAYING = ["countin", "playing", "ending"];

const ui = {
  options: null, chart: null, status: null, chartVersion: 0,
  view: "tune",                              // stopped: "tune" or a chord name to preview
  playView: load("playView", "tune"),        // while playing: tune | chords
  chordScaleIdx: {},                         // chord name -> chosen scale index
  tuneIdx: 0,
  labels: load("labels", "degree"),          // degree | name
  showTones: load("showTones3", "1") === "1",
  lowOnTop: load("lowOnTop", "0") === "1",     // false = high e on top (tab view)
  selectedBar: null,
  flash: null, flashUntil: 0,
  history: [],
  taps: [],
  lastFretKey: "",
};

function load(k, d) { try { return localStorage.getItem("jam." + k) ?? d; } catch { return d; } }
function save(k, v) { try { localStorage.setItem("jam." + k, v); } catch {} }

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) { flash(data.error || "Something went wrong"); throw new Error(data.error); }
  return data;
}
const post = (name, body = {}) => api("/api/" + name, body).then(onStatus).catch(() => {});
function flash(msg) { ui.flash = msg; ui.flashUntil = performance.now() + 5000; renderBanner(); }

/* ---------- settings panel ---------- */

function fillSelect(sel, items) {
  sel.innerHTML = "";
  for (const [value, label] of items) {
    const o = document.createElement("option");
    o.value = value; o.textContent = label; sel.appendChild(o);
  }
}

function setupSettings() {
  const o = ui.options;
  fillSelect($("set-tonic"), o.tonics.map((t) => [t, t]));
  fillSelect($("set-form"), o.forms.map((f) => [f.id, f.name]));
  fillSelect($("set-keys-sound"), o.keys_sounds.map((s) => [s, s[0].toUpperCase() + s.slice(1)]));
  fillSelect($("set-bass-sound"), o.bass_sounds.map((s) => [s, s[0].toUpperCase() + s.slice(1)]));

  const sendKey = () => {
    const minor = $("set-mode").querySelector(".on")?.dataset.v === "minor";
    post("settings", { key: $("set-tonic").value + (minor ? "m" : "") });
  };
  $("set-tonic").onchange = sendKey;
  for (const b of $("set-mode").children) b.onclick = () => { setSeg("set-mode", b.dataset.v); sendKey(); };
  $("set-form").onchange = (e) => post("settings", { form: e.target.value });
  $("set-feel").onchange = (e) => post("settings", { feel: e.target.value || null });
  $("set-keys-sound").onchange = (e) => post("settings", { keys_sound: e.target.value });
  $("set-bass-sound").onchange = (e) => post("settings", { bass_sound: e.target.value });
  $("set-input").onchange = (e) => post("settings", { input_device: +e.target.value });

  const range = $("set-tempo-range"), num = $("set-tempo");
  range.oninput = () => { num.value = range.value; };
  range.onchange = () => post("settings", { tempo: +range.value });
  num.onchange = () => { range.value = num.value; post("settings", { tempo: +num.value }); };
  $("btn-tap").onclick = tapTempo;

  for (const input of document.querySelectorAll(".mix input")) {
    input.oninput = () => post("settings", { volumes: { [input.dataset.role]: +input.value } });
  }
}

function tapTempo() {
  const now = performance.now();
  if (ui.taps.length && now - ui.taps[ui.taps.length - 1] > 2000) ui.taps = [];
  ui.taps.push(now);
  if (ui.taps.length >= 4) {
    const t = ui.taps.slice(-8);
    const avg = (t[t.length - 1] - t[0]) / (t.length - 1);
    const bpm = Math.round(60000 / avg);
    if (bpm >= 40 && bpm <= 260) {
      $("set-tempo").value = bpm; $("set-tempo-range").value = bpm;
      post("settings", { tempo: bpm });
    }
  }
  $("btn-tap").textContent = ui.taps.length >= 4 ? "Tap ✓" : `Tap ${ui.taps.length}`;
  clearTimeout(tapTempo.t);
  tapTempo.t = setTimeout(() => { $("btn-tap").textContent = "Tap"; }, 2200);
}

function setSeg(id, v) {
  for (const b of $(id).children) b.classList.toggle("on", b.dataset.v === v);
}

function syncSettings(st) {
  const s = st.settings, o = ui.options;
  const active = document.activeElement;
  const chartKey = ui.chart ? ui.chart.key : s.key;
  const minor = /m$/.test(chartKey) && !/maj$/i.test(chartKey);
  const tonicName = chartKey.replace(/m$/, "");
  const pc = o.note_pcs[tonicName.toUpperCase()];
  const tonic = o.tonics.find((t) => o.note_pcs[t.toUpperCase()] === pc) || tonicName;
  if (active !== $("set-tonic")) $("set-tonic").value = tonic;
  setSeg("set-mode", minor ? "minor" : "major");
  if (active !== $("set-tempo") && active !== $("set-tempo-range")) {
    $("set-tempo").value = Math.round(s.tempo); $("set-tempo-range").value = Math.round(s.tempo);
  }
  if (active !== $("set-form")) $("set-form").value = s.form;
  const form = o.forms.find((f) => f.id === s.form);
  fillSelectKeep($("set-feel"), [["", `Form default (${form ? form.feel : "?"})`], ["shuffle", "Shuffle"], ["straight", "Straight"]], s.feel || "");
  if (active !== $("set-keys-sound")) $("set-keys-sound").value = s.keys_sound;
  if (active !== $("set-bass-sound")) $("set-bass-sound").value = s.bass_sound;
  for (const input of document.querySelectorAll(".mix input")) {
    if (active !== input) input.value = s.volumes[input.dataset.role];
  }
  const locked = PLAYING.includes(st.mode) || st.mode === "calibrating";
  for (const id of ["set-tonic", "set-tempo", "set-tempo-range", "set-form", "set-feel", "btn-tap"]) $(id).disabled = locked;
  $("set-mode").classList.toggle("disabled", locked);
  $("locked-note").hidden = !PLAYING.includes(st.mode);
}

function fillSelectKeep(sel, items, value) {
  const sig = JSON.stringify(items);
  if (sel.dataset.sig !== sig) { fillSelect(sel, items); sel.dataset.sig = sig; }
  if (document.activeElement !== sel) sel.value = value;
}

/* ---------- chart ---------- */

async function loadChart() {
  ui.chart = await api("/api/chart");
  ui.chartVersion = ui.chart.version;
  ui.tuneIdx = Math.min(ui.tuneIdx, ui.chart.key_scales.length - 1);
  renderChart();
  setupScalePick();
  ui.lastFretKey = "";
}

function renderChart() {
  const c = ui.chart, el = $("chart");
  $("chart-title").textContent = `${c.name} · ${c.key}`;
  $("songline").textContent = `${c.name} in ${c.key} · ${Math.round(c.tempo)} BPM ${c.feel}`;
  el.innerHTML = "";
  c.bars.forEach((bar, i) => {
    const d = document.createElement("div");
    d.className = "bar";
    d.dataset.i = i;
    const names = bar.slots.map((s) => `<span>${s.chord}</span>`).join("");
    const romans = bar.slots.map((s) => c.chords[s.chord].numeral).join("  ");
    d.innerHTML = `<span class="num">${i + 1}</span><div class="chords">${names}</div>
      <div class="roman">${romans}</div><div class="beats">${"<i></i>".repeat(c.beats_per_bar)}</div>`;
    d.onclick = () => { ui.view = chordAt(i, 0); renderLive(); };
    el.appendChild(d);
  });
}

function chordAt(bar, beat) {
  let slot = ui.chart.bars[bar].slots[0];
  for (const s of ui.chart.bars[bar].slots) if (beat >= s.start) slot = s;
  return slot.chord;
}

function nextChange(bar, beat) {
  const c = ui.chart, bpb = c.beats_per_bar, n = c.bars.length, now = chordAt(bar, beat);
  for (let k = 1; k <= n * bpb; k++) {
    const b = beat + k, nb = (bar + Math.floor(b / bpb)) % n, nbeat = b % bpb;
    const ch = chordAt(nb, nbeat);
    if (ch !== now) return { chord: ch, beats: k };
  }
  return null;
}

/* ---------- scales + fretboard ---------- */

/* What the fretboard shows:
   - Stopped: the whole-tune scale, or one chord you've picked (its own scale + its notes).
   - Playing: the whole-tune scale with the current chord's notes in orange
     (or, if chosen, each chord's own scale). */

const CHORD_DEG = ["R", "b9", "9", "b3", "3", "4", "b5", "5", "#5", "6", "b7", "7"];

function setupScalePick() {
  setSeg("label-mode", ui.labels);
  $("show-tones").checked = ui.showTones;
  $("play-view").value = ui.playView;
  ui.tuneIdx = Math.min(ui.tuneIdx, ui.chart.key_scales.length - 1);
  if (ui.view !== "tune" && !ui.chart.chords[ui.view]) ui.view = "tune";
  const chips = $("chips");
  chips.innerHTML = "";
  const add = (id, label) => {
    const b = document.createElement("button");
    b.className = "chip-btn"; b.dataset.v = id; b.textContent = label;
    b.onclick = () => { ui.view = id; renderLive(); };
    chips.appendChild(b);
  };
  add("tune", "Whole tune");
  for (const id of Object.keys(ui.chart.chords)) add(id, id);
}

function stepView(dir) {
  const ids = ["tune", ...Object.keys(ui.chart.chords)];
  const i = ids.indexOf(ui.view);
  ui.view = ids[(i + dir + ids.length) % ids.length];
  renderLive();
}

function setupFretControls() {
  for (const b of $("label-mode").children) b.onclick = () => {
    ui.labels = b.dataset.v; save("labels", ui.labels); setSeg("label-mode", ui.labels); renderLive();
  };
  $("scale-pick").onchange = (e) => {
    const src = e.target.dataset.src;
    if (src === "tune") ui.tuneIdx = +e.target.value;
    else ui.chordScaleIdx[src] = +e.target.value;
    renderLive();
  };
  $("show-tones").onchange = (e) => {
    ui.showTones = e.target.checked; save("showTones3", ui.showTones ? "1" : "0"); renderLive();
  };
  $("play-view").onchange = (e) => { ui.playView = e.target.value; save("playView", ui.playView); renderLive(); };
  $("btn-flip").onclick = () => {
    ui.lowOnTop = !ui.lowOnTop; save("lowOnTop", ui.lowOnTop ? "1" : "0"); ui.lastFretKey = ""; renderLive();
  };
  $("step-prev").onclick = () => stepView(-1);
  $("step-next").onclick = () => stepView(1);
}

function tuneScale() { return ui.chart.key_scales[ui.tuneIdx] || ui.chart.key_scales[0]; }
function chordScale(id) {
  const ch = ui.chart.chords[id];
  return ch.scales[ui.chordScaleIdx[id] ?? 0] || ch.scales[0];
}

function chordTones(id) {
  const ch = ui.chart.chords[id];
  return ch.tones.map((pc, i) => ({ pc, name: ch.tone_names[i], deg: CHORD_DEG[(pc - ch.root + 12) % 12] }));
}

/* Decide the scale, the highlighted chord and the scale picker's source. */
function fretView(playing, nowId) {
  if (playing) {
    if (ui.playView === "chords") return { scale: chordScale(nowId), chord: nowId, src: nowId };
    return { scale: tuneScale(), chord: ui.showTones ? nowId : null, src: "tune" };
  }
  if (ui.view === "tune") return { scale: tuneScale(), chord: null, src: "tune" };
  return { scale: chordScale(ui.view), chord: ui.showTones ? ui.view : null, src: ui.view };
}

// High e on top, low E on the bottom (like guitar tab); the Flip button reverses it.
const STRINGS_TAB = [{ n: "e", m: 64 }, { n: "B", m: 59 }, { n: "G", m: 55 }, { n: "D", m: 50 }, { n: "A", m: 45 }, { n: "E", m: 40 }];
let STRINGS = STRINGS_TAB;
const FRETS = 15;
const NUT_X = 64, FRET_W = 56, TOP = 22, STR_H = 30;
const SVGNS = "http://www.w3.org/2000/svg";

function el(tag, attrs, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}

function drawFretboard(scale, tones) {
  STRINGS = ui.lowOnTop ? [...STRINGS_TAB].reverse() : STRINGS_TAB;
  const svg = $("fretboard");
  const W = NUT_X + FRETS * FRET_W + 16, H = TOP + STR_H * 5 + 40;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = "";
  const bottom = TOP + STR_H * 5;
  el("rect", { x: NUT_X, y: TOP - 8, width: FRETS * FRET_W, height: STR_H * 5 + 16, rx: 4, class: "wood" }, svg);
  const midY = TOP + STR_H * 2.5;
  for (const f of [3, 5, 7, 9, 15]) el("circle", { cx: NUT_X + (f - 0.5) * FRET_W, cy: midY, r: 6, class: "inlay" }, svg);
  for (const dy of [-STR_H, STR_H]) el("circle", { cx: NUT_X + 11.5 * FRET_W, cy: midY + dy, r: 6, class: "inlay" }, svg);
  for (let f = 1; f <= FRETS; f++) {
    const x = NUT_X + f * FRET_W;
    el("line", { x1: x, y1: TOP - 8, x2: x, y2: bottom + 8, class: "fret" }, svg);
    const t = el("text", { x: NUT_X + (f - 0.5) * FRET_W, y: bottom + 28, class: "fretnum" }, svg);
    t.textContent = f;
  }
  el("line", { x1: NUT_X, y1: TOP - 8, x2: NUT_X, y2: bottom + 8, class: "nut" }, svg);
  STRINGS.forEach((s, i) => {
    const y = TOP + i * STR_H;
    el("line", { x1: NUT_X, y1: y, x2: NUT_X + FRETS * FRET_W, y2: y, class: "string", "stroke-width": 1 + i * 0.35 }, svg);
    const t = el("text", { x: 10, y: y + 4, class: "strname" }, svg);
    t.textContent = s.n;
  });
  if (!scale) return;
  const byPc = new Map(scale.notes.map((n) => [n.pc, n]));
  const tonePc = new Map(tones.map((t) => [t.pc, t]));
  STRINGS.forEach((s, i) => {
    const y = TOP + i * STR_H;
    for (let f = 0; f <= FRETS; f++) {
      const pc = (s.m + f) % 12;
      const note = byPc.get(pc), tone = tonePc.get(pc);
      if (!note && !tone) continue;
      // Chord notes win (orange, labelled by their role in the chord);
      // otherwise a blue scale note, with the scale's root filled in.
      let kind, label;
      if (tone) { kind = "tone"; label = ui.labels === "degree" ? tone.deg : tone.name; }
      else { kind = pc === scale.root ? "root" : "scale"; label = ui.labels === "degree" ? note.degree : note.name; }
      const x = f === 0 ? NUT_X - 24 : NUT_X + (f - 0.5) * FRET_W;
      const g = el("g", { class: "note " + kind }, svg);
      el("circle", { cx: x, cy: y, r: 11.5 }, g);
      const t = el("text", { x, y }, g);
      t.textContent = label;
    }
  });
}

/* ---------- live rendering ---------- */

function onStatus(st) {
  ui.status = st;
  if (st.chart_version !== ui.chartVersion) loadChart().then(renderLive);
  else renderLive();
}

function renderLive() {
  const st = ui.status;
  if (!st || !ui.chart || !ui.options) return;
  syncSettings(st);
  const playing = PLAYING.includes(st.mode);

  // transport
  const mode = $("mode");
  mode.textContent = st.mode === "countin" ? "count in" : st.mode;
  mode.className = "pill " + st.mode;
  $("btn-start").disabled = st.mode !== "ready";
  $("btn-stop").disabled = !playing;
  for (const id of ["btn-ending", "btn-push", "btn-layout"]) $(id).disabled = !playing || st.mode === "ending";
  $("btn-calibrate").disabled = !(st.mode === "ready" || st.mode === "listen");
  const b = st.band;
  $("btn-layout").classList.toggle("on", !!(b && b.layout));
  $("btn-push").classList.toggle("on", !!(b && (b.push_bars || b.push_pending)));
  $("btn-ending").classList.toggle("on", !!(b && b.ending !== "none"));
  renderBanner();

  // chart position
  const pos = st.position;
  const cur = playing && pos ? pos.bar_in_form : null;
  const previewing = !playing && ui.view !== "tune";
  document.querySelectorAll(".bar").forEach((d, i) => {
    d.classList.toggle("current", i === cur);
    d.classList.toggle("selected", previewing && ui.chart.bars[i].slots.some((s) => s.chord === ui.view));
    if (i === cur) d.querySelectorAll(".beats i").forEach((x, k) => x.classList.toggle("on", k <= pos.beat));
  });
  $("where").textContent = playing && pos
    ? (b && b.counting_in ? "count in…" : `chorus ${pos.chorus + 1} · bar ${pos.bar_in_form + 1}/${ui.chart.bars.length} · beat ${pos.beat + 1}`)
    : "click a bar to see that chord";

  // fretboard
  const bar = cur ?? 0, beat = cur !== null ? pos.beat : 0;
  const nowId = chordAt(bar, beat);
  const view = fretView(playing && cur !== null, nowId);
  const sc = view.scale;
  const tones = view.chord ? chordTones(view.chord) : [];
  const toneText = (id) => chordTones(id).map((t) => t.name).join(" ");

  // the line above the board
  if (playing && cur !== null) {
    const nxt = nextChange(bar, beat);
    $("now-tag").textContent = "Now";
    $("now-chord").textContent = nowId;
    $("now-scale").textContent = view.chord ? `· aim for ${toneText(nowId)}` : "";
    $("next-tag").textContent = "Next";
    $("next-chord").textContent = nxt ? nxt.chord : "";
    $("next-when").textContent = nxt ? `in ${nxt.beats} beat${nxt.beats > 1 ? "s" : ""}` : "same chord all the way";
  } else if (ui.view === "tune") {
    $("now-tag").textContent = "Scale";
    $("now-chord").textContent = sc.name;
    $("now-scale").textContent = "· works over the whole tune";
    $("next-tag").textContent = "Tip";
    $("next-chord").textContent = "";
    $("next-when").textContent = "Step through the chords with ▶ to learn each one, then press Start.";
  } else {
    const where = ui.chart.bars.map((bb, i) => bb.slots.some((s) => s.chord === ui.view) ? i + 1 : null).filter(Boolean);
    $("now-tag").textContent = "Chord";
    $("now-chord").textContent = ui.view;
    $("now-scale").textContent = `· ${sc.name} · chord notes ${toneText(ui.view)}`;
    $("next-tag").textContent = "Bars";
    $("next-chord").textContent = "";
    $("next-when").textContent = where.join(", ");
  }

  // chord chips and the stepper
  for (const c of $("chips").children) {
    c.classList.toggle("on", playing && cur !== null ? c.dataset.v === nowId : c.dataset.v === ui.view);
  }
  $("step-prev").disabled = $("step-next").disabled = playing;
  $("chips").classList.toggle("following", playing);

  // scale picker follows whatever the board is showing
  const sel = $("scale-pick");
  const list = view.src === "tune" ? ui.chart.key_scales : ui.chart.chords[view.src].scales;
  fillSelectKeep(sel, list.map((s, i) => [i, s.name]),
    String(view.src === "tune" ? ui.tuneIdx : (ui.chordScaleIdx[view.src] ?? 0)));
  sel.dataset.src = view.src;

  $("btn-flip").textContent = ui.lowOnTop ? "⇅ High e on top" : "⇅ Low E on top";
  const fretKey = [sc.name, sc.id, view.chord, ui.labels, ui.lowOnTop].join("|");
  if (fretKey !== ui.lastFretKey) {
    drawFretboard(sc, tones);
    $("legend-tone").hidden = !view.chord;
    $("legend-tone-label").textContent = view.chord ? `notes of ${view.chord}` : "";
    $("scale-notes").textContent = `${sc.name}: ${sc.notes.map((n) => n.name).join(" ")}`;
    ui.lastFretKey = fretKey;
  }

  // meters
  const L = st.listener;
  setMeter("m-energy", L.energy); $("v-energy").textContent = L.energy.toFixed(2);
  setMeter("m-density", L.density_norm); $("v-density").textContent = L.density.toFixed(1);
  setMeter("m-mic", (L.rms_db + 80) / 80); $("v-mic").textContent = `${Math.round(L.rms_db)} dB`;
  // your soft-to-hard range, drawn on the mic meter
  const lo = Math.max(0, (L.soft_db + 80) / 80), hi = Math.min(1, (L.hard_db + 80) / 80);
  $("mic-range").style.left = `${lo * 100}%`;
  $("mic-range").style.width = `${Math.max(0, hi - lo) * 100}%`;
  $("range-note").textContent = `Green band = your soft (${Math.round(L.soft_db)} dB) to hard (${Math.round(L.hard_db)} dB) range, ` +
    (L.range.startsWith("auto") ? `learned from your last ${L.range.match(/\d+/)[0]} notes.` : "from calibration (it adjusts after ~16 notes).");
  $("chip-rest").classList.toggle("on", L.resting);
  // note strip: one tick per note heard in the last 6 s
  $("note-strip").innerHTML = (L.onset_ages || [])
    .map((a) => `<i class="${a < 0.25 ? "fresh" : ""}" style="left:${(1 - a / 6) * 100}%"></i>`).join("");
  $("notes-count").textContent = b ? `${b.bar_notes_per_beat.toFixed(1)} notes/beat last bar` : `${(L.onset_ages || []).length} in 6 s`;
  const rec = st.recording;
  $("btn-record").classList.toggle("on", !!rec);
  $("btn-record").textContent = rec ? `Recording… ${Math.ceil(rec.left)} s` : "Record 30 s for tuning";
  $("btn-record").disabled = !!rec || st.mode === "calibrating";
  $("record-note").textContent = rec ? "Play like you normally would." : "Saves your playing so the listener can be tuned to your guitar.";
  // audio routing
  const out = st.output_device;
  $("io-out").textContent = out || (st.sim ? "(silent test)" : "checking…");
  $("io-out").className = out ? (/speaker/i.test(out) ? "bad" : "good") : "";
  const inputs = st.inputs && st.inputs.length ? st.inputs.map((d) => [String(d.index), d.name]) : [["", st.input || "–"]];
  fillSelectKeep($("set-input"), inputs, st.input_index === null ? "" : String(st.input_index));
  $("set-input").disabled = !st.inputs || !st.inputs.length;
  const btMic = /airpods|bluetooth|beats|buds/i.test(st.input || "");
  $("mic-note").textContent = btMic
    ? "Earbud mics filter out guitar and drop the earbuds into low-quality call audio. Pick the laptop mic."
    : "Headphones for the band, the laptop mic for your guitar.";
  $("mic-note").classList.toggle("warn-text", btMic);
  // comping mode
  for (const m of $("comp-modes").children) m.classList.toggle("on", !!b && b.comp_mode === m.dataset.v && !b.layout);
  $("comp-reason").textContent = !b ? "Starts when the band does." : b.layout ? "Keys are laid out." : `Keys: ${b.comp_reason}.`;

  // band
  const lv = $("levels");
  if (!lv.children.length) for (let i = 0; i < 5; i++) lv.insertAdjacentHTML("beforeend", `<i><span>${i}</span></i>`);
  [...lv.children].forEach((x, i) => {
    x.classList.toggle("on", !!b && i <= b.level);
    x.classList.toggle("pending", !!b && b.pending_level !== b.base_level && i === b.pending_level);
  });
  $("level-note").textContent = !b ? (st.mode === "ready" ? "Press Start; the drummer counts you in." : "")
    : b.layout ? "Laid out: drums and bass only"
    : b.pending_level !== b.base_level ? `Moving to level ${b.pending_level} at the next bar`
    : `Level ${b.level} of 4`;
  setMeter("m-comp", b ? b.comp_amount : 0); $("v-comp").textContent = b ? b.comp_amount.toFixed(2) : "–";
  $("chip-building").classList.toggle("on", !!(b && b.building));
  $("chip-layout").classList.toggle("on", !!(b && b.layout));
  $("chip-push").classList.toggle("on", !!(b && (b.push_bars || b.push_pending)));
  $("chip-push").textContent = b && b.push_bars ? `push · ${b.push_bars} bars` : "push";
  $("chip-ending").classList.toggle("on", !!(b && b.ending !== "none"));

  // parts
  const p = st.parts;
  $("p-drums").textContent = p && p.drums ? p.drums.groove : "–";
  $("p-bass").textContent = p && p.bass ? `${p.bass.mode} · ${p.bass.note}` : "–";
  $("p-keys").textContent = p && p.keys ? `${p.keys.rhythm} · ${p.keys.voicing.join(" ") || "–"} · ${p.keys.hits_this_bar} hit${p.keys.hits_this_bar === 1 ? "" : "s"} this bar` : "–";
  const hits = (p && p.keys && p.keys.recent_hits) || [];
  $("hits").innerHTML = hits.map((h) => `<i style="height:${Math.max(4, (h / 4) * 100)}%" title="${h} hits"></i>`).join("");

  // calibration
  const c = st.calibration;
  $("calib").hidden = !c;
  if (c) {
    $("calib-step").textContent = `Step ${c.step} of ${c.steps}`;
    $("calib-label").textContent = c.label;
    $("calib-left").textContent = c.left.toFixed(1);
    setMeter("m-calib", (L.rms_db + 80) / 80);
    $("calib-db").textContent = `mic ${Math.round(L.rms_db)} dB`;
  }

  // history
  ui.history.push({ t: performance.now(), e: L.energy, d: L.density_norm, l: b ? b.level / 4 : null, c: b ? b.comp_amount : null });
  while (ui.history.length && ui.history[0].t < performance.now() - 30000) ui.history.shift();
  drawHistory();
}

function setMeter(id, v) {
  $(id).querySelector(".fill").style.width = `${Math.max(0, Math.min(1, v)) * 100}%`;
}

function renderBanner() {
  const st = ui.status, el = $("banner");
  let msg = "", warn = false;
  if (ui.flash && performance.now() < ui.flashUntil) { msg = ui.flash; warn = true; }
  else if (st && st.warning) { msg = st.warning; warn = true; }
  else if (st && !st.calibrated && st.mode !== "calibrating") msg = "Not calibrated yet. Press Calibrate (about 40 s) so the band knows your soft and hard playing.";
  else if (st && st.message) msg = st.message;
  el.hidden = !msg;
  el.textContent = msg;
  el.classList.toggle("warn", warn);
}

function drawHistory() {
  const cv = $("history"), dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = 150;
  if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const now = performance.now(), pad = 6;
  const X = (t) => w - ((now - t) / 30000) * w;
  const Y = (v) => h - pad - v * (h - 2 * pad);
  g.strokeStyle = "rgba(31,35,40,.12)"; g.lineWidth = 1; g.setLineDash([3, 4]);
  for (const th of ui.options.level_thresholds) { g.beginPath(); g.moveTo(0, Y(th)); g.lineTo(w, Y(th)); g.stroke(); }
  g.setLineDash([]);
  const css = getComputedStyle(document.documentElement);
  const line = (key, color, step) => {
    g.strokeStyle = css.getPropertyValue(color).trim(); g.lineWidth = 2; g.beginPath();
    let started = false, prev = null;
    for (const s of ui.history) {
      if (s[key] === null) { started = false; continue; }
      const x = X(s.t), y = Y(s[key]);
      if (!started) { g.moveTo(x, y); started = true; }
      else if (step) { g.lineTo(x, prev); g.lineTo(x, y); }
      else g.lineTo(x, y);
      prev = y;
    }
    g.stroke();
  };
  line("d", "--density"); line("c", "--comp"); line("e", "--energy"); line("l", "--level", true);
}

/* ---------- keys + boot ---------- */

function setupTransport() {
  $("btn-start").onclick = () => post("start");
  $("btn-stop").onclick = () => post("stop");
  $("btn-ending").onclick = () => post("ending");
  $("btn-push").onclick = () => post("push");
  $("btn-layout").onclick = () => post("layout");
  $("btn-calibrate").onclick = () => post("calibrate");
  $("btn-calib-cancel").onclick = () => post("cancel_calibration");
  $("btn-record").onclick = () => post("record");
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, select, textarea") || e.metaKey || e.ctrlKey || e.altKey) return;
    const st = ui.status; if (!st) return;
    const k = e.key.toLowerCase();
    if (k === " ") { e.preventDefault(); if (st.mode === "ready") post("start"); }
    else if (k === "escape") post(st.mode === "calibrating" ? "cancel_calibration" : "stop");
    else if ((k === "arrowright" || k === "arrowleft") && !PLAYING.includes(st.mode)) {
      e.preventDefault(); stepView(k === "arrowright" ? 1 : -1);
    }
    else if (k === "e") post("ending");
    else if (k === "p") post("push");
    else if (k === "l") post("layout");
    else if (k === "c" && (st.mode === "ready" || st.mode === "listen")) post("calibrate");
  });
}

async function boot() {
  ui.options = await api("/api/options");
  $("m-energy").querySelector(".ticks").innerHTML =
    ui.options.level_thresholds.map((t) => `<i style="left:${t * 100}%" title="level ${ui.options.level_thresholds.indexOf(t) + 1}"></i>`).join("");
  setupSettings();
  setupFretControls();
  setupTransport();
  await loadChart();
  if (new URLSearchParams(location.search).has("poll")) {
    // Fallback: plain polling (also lets headless screenshots finish loading).
    const tick = () => api("/api/state").then(onStatus).catch(() => {}).finally(() => setTimeout(tick, 100));
    tick();
  } else {
    const es = new EventSource("/api/events");
    es.onmessage = (m) => onStatus(JSON.parse(m.data));
    es.onerror = () => { $("mode").textContent = "disconnected"; $("mode").className = "pill"; };
  }
  window.addEventListener("resize", drawHistory);
}

boot().catch((e) => { $("songline").textContent = "Couldn't reach the Jam server: " + e.message; });
