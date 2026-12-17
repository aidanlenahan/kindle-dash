// kindle-dash web simulator: the page side. The renderer itself runs in worker.js (Pyodide).
(() => {
  "use strict";
  const W = 600, H = 800, N = W * H;
  const INK = [36, 35, 33], PAPER = [212, 211, 204];      // 16 grays between these, like the K4 panel
  const GHOST = 0.05;                                         // what a partial refresh leaves of the old image
  const PHOTO = { w: 746, h: 1076 };
  const PREFS = (() => {
    const d = { flash: true, ghost: true, haptics: true, plugged: true, battery: 86 };
    try { return { ...d, ...JSON.parse(localStorage.getItem("kd-prefs") || "{}") }; } catch { return d; }
  })();

  const $ = (s) => document.querySelector(s);
  const canvas = $("#panel"), ctx = canvas.getContext("2d", { alpha: false });
  const device = $("#device"), stage = $("#stage");
  const img = ctx.createImageData(W, H);
  const shown = new Float32Array(N).fill(255);               // what the panel shows (with ghosting), 0-255
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---- palette: 256 renderer grays -> 16 panel levels -> ink..paper
  // frames are quantized to the panel's 16 levels as they arrive (quant); the LUT stays continuous so a
  // partial refresh's ghost is a faint tint rather than a whole gray step
  const LUT = new Uint8ClampedArray(256 * 3);
  for (let v = 0; v < 256; v++) {
    for (let c = 0; c < 3; c++) LUT[v * 3 + c] = INK[c] + (PAPER[c] - INK[c]) * (v / 255);
  }
  const quant = (px) => { for (let i = 0; i < px.length; i++) px[i] = Math.round(px[i] / 17) * 17; return px; };
  function blit(src) {                                       // src: Float32Array or Uint8Array of grays
    const d = img.data;
    for (let i = 0, j = 0; i < N; i++, j += 4) {
      const v = src[i] | 0, k = (v < 0 ? 0 : v > 255 ? 255 : v) * 3;
      d[j] = LUT[k]; d[j + 1] = LUT[k + 1]; d[j + 2] = LUT[k + 2]; d[j + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
  }
  const fill = (v) => blit(new Uint8Array(N).fill(v));
  const wait = (ms) => new Promise((r) => setTimeout(r, reduced ? Math.min(ms, 30) : ms));

  // ---- refresh styles
  let drawing = Promise.resolve();
  function draw(px, refresh) {
    drawing = drawing.then(() => (refresh === "partial" ? partial(px) : full(px)));
    return drawing;
  }

  async function partial(px) {
    // the changed area goes dark for a moment, then settles with a faint ghost of what was there
    let x0 = W, y0 = H, x1 = -1, y1 = -1;
    for (let i = 0; i < N; i++) {
      if (Math.abs(px[i] - shown[i]) > 24) {
        const x = i % W, y = (i / W) | 0;
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      }
    }
    const ghost = PREFS.ghost ? GHOST : 0;
    if (x1 < 0 || !PREFS.flash) {                             // nothing visible changed, or no flashing wanted
      for (let i = 0; i < N; i++) shown[i] = px[i] + (shown[i] - px[i]) * ghost;
      return blit(shown);
    }
    const mid = new Float32Array(shown);
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) {
      const i = y * W + x;
      mid[i] = Math.min(shown[i], px[i]) * 0.55;
    }
    blit(mid);
    await wait(90);
    for (let i = 0; i < N; i++) shown[i] = px[i] + (shown[i] - px[i]) * ghost;
    blit(shown);
  }

  async function full(px) {
    // the K4's full refresh: the old image inverts, the panel goes black, then white, then the new image
    if (!PREFS.flash) { for (let i = 0; i < N; i++) shown[i] = px[i]; return blit(shown); }
    const inv = new Float32Array(N);
    for (let i = 0; i < N; i++) inv[i] = 255 - shown[i];
    blit(inv); await wait(110);
    fill(0); await wait(120);
    fill(255); await wait(110);
    for (let i = 0; i < N; i++) shown[i] = px[i];
    blit(shown);
  }

  async function flash(frames, final) {                      // timer done: show.sh flash
    for (let n = 0; n < 3; n++) for (const f of frames) await full(f).then(() => wait(450));
    await full(final);
  }

  // ---- the worker
  const worker = new Worker("worker.js");
  let seq = 0, ready = false, orientation = null;
  const pending = new Map();
  worker.onmessage = (ev) => {
    const m = ev.data;
    if (m.type === "progress") return bootScreen(m.pct, m.text);
    if (m.type === "error") return bootScreen(100, "Couldn't start: " + m.message);
    if (m.type === "state") { try { localStorage.setItem("kd-state", m.text); } catch { /* full or blocked */ } return; }
    const p = pending.get(m.id);
    pending.delete(m.id);
    if (m.error) console.error(m.error);
    if (p) p(m.frame);
  };
  const call = (op, arg) => new Promise((ok) => { const id = ++seq; pending.set(id, ok); worker.postMessage({ id, op, arg }); });

  async function show(fr) {
    if (!fr) return;
    if (fr.orientation && fr.orientation !== orientation) {
      // the Kindle's own menu changed the orientation; phones held upright stay in portrait
      if (forcedPortrait() && fr.orientation !== "portrait") return show(await call("orient", "portrait"));
      if (!forcedPortrait()) { localStorage.setItem("kd-orient", fr.orientation); syncSeg(fr.orientation); }
      setOrientation(fr.orientation);
    }
    if (fr.action === "reboot") return reboot();
    if (!fr.px) return;
    quant(fr.px);
    if (fr.flash) return (drawing = drawing.then(() => flash(fr.flash.map(quant), fr.px)));
    return draw(fr.px, fr.refresh);
  }

  async function reboot() {
    await draw(quant((await call("restarting")).px), "full");
    await wait(1600);
    for (const pct of [10, 45, 80, 100]) { await draw(quant((await call("boot", pct)).px), pct === 10 ? "full" : "partial"); await wait(550); }
    await show(await call("frame", "full"));
  }

  // first screen while Python loads, drawn here in the same style as the sim's boot screen
  function bootScreen(pct, text) {
    if (ready) return;
    ctx.fillStyle = `rgb(${PAPER})`; ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = `rgb(${INK})`; ctx.strokeStyle = `rgb(${INK})`;
    ctx.textAlign = "center";
    ctx.font = "bold 44px Georgia, serif"; ctx.fillText("kindle-dash", W / 2, 355);
    ctx.font = "20px system-ui, sans-serif"; ctx.fillStyle = "rgb(110,109,104)"; ctx.fillText(text, W / 2, 400);
    ctx.lineWidth = 2; ctx.strokeRect(150, 440, 300, 18);
    ctx.fillStyle = `rgb(${INK})`; ctx.fillRect(154, 444, 292 * pct / 100, 10);
    ctx.font = "16px system-ui, sans-serif"; ctx.fillStyle = "rgb(110,109,104)";
    ctx.fillText("The first visit downloads Python (about 12 MB)", W / 2, 520);
  }
  bootScreen(1, "Starting");

  // ---- orientation and layout
  const phonePortrait = matchMedia("(orientation: portrait) and (max-width: 820px)");
  const forcedPortrait = () => phonePortrait.matches;
  // landscape = turned clockwise, 5-way on the left: the way the Kindle sits on its stand
  const wanted = () => (forcedPortrait() ? "portrait" : localStorage.getItem("kd-orient") || "land_left");

  function syncSeg(o) {
    for (const b of document.querySelectorAll("#orient button"))
      b.setAttribute("aria-checked", String((o === "portrait") === (b.dataset.o === "portrait")));
    $("#orient").hidden = forcedPortrait();
    $("#locked").hidden = !forcedPortrait();
  }

  function setOrientation(o) {
    orientation = o;
    device.dataset.o = o;
    fit();
  }

  function fit() {
    const land = orientation && orientation !== "portrait";
    const vw = land ? PHOTO.h : PHOTO.w, vh = land ? PHOTO.w : PHOTO.h;
    const pad = innerWidth < 700 ? 6 : 12;                 // as big as the stage allows, just clear of the bars
    const s = Math.min((stage.clientWidth - 2 * pad) / vw, (stage.clientHeight - 2 * pad) / vh);
    device.style.setProperty("--s", Math.max(0.3, s).toFixed(4));
    device.style.setProperty("--rot", orientation === "land_right" ? "-90deg" : orientation === "land_left" ? "90deg" : "0deg");
  }
  addEventListener("resize", fit);

  async function applyWanted() {
    const o = wanted();
    syncSeg(o);
    if (!ready) { setOrientation(o); return; }
    if (o !== orientation) { setOrientation(o); await show(await call("orient", o)); }
  }
  phonePortrait.addEventListener("change", applyWanted);
  $("#orient").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    localStorage.setItem("kd-orient", b.dataset.o);
    b.blur();                                             // keys go to the Kindle, not the toggle
    applyWanted();
  });
  device.classList.add("instant");
  applyWanted();
  requestAnimationFrame(() => device.classList.remove("instant"));

  // ---- buttons
  const BY_KEY = {};
  for (const b of document.querySelectorAll("[data-key]")) BY_KEY[b.dataset.key] = b;

  let queue = Promise.resolve();
  function press(key) {
    const el = BY_KEY[key];
    if (el) { el.classList.add("pressed"); setTimeout(() => el.classList.remove("pressed"), 140); }
    if (PREFS.haptics && navigator.vibrate && navigator.userActivation && navigator.userActivation.hasBeenActive) navigator.vibrate(8);
    if (!ready) return;
    queue = queue.then(async () => show(await call("press", key)));
  }
  for (const [key, el] of Object.entries(BY_KEY)) {
    el.addEventListener("pointerdown", (e) => { e.preventDefault(); press(key); });
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); press(key); } });
  }

  // ---- keyboard shortcuts (rebindable in Settings). Directions follow the screen: in landscape they map
  // back to the physical 5-way and page buttons, so "page right" is whichever page button goes forward.
  const ACTIONS = [
    ["pageLeft", "Page left (back)", ["[", "PageUp"]],
    ["pageRight", "Page right (forward)", ["]", "PageDown"]],
    ["up", "5-way up", ["ArrowUp"]],
    ["down", "5-way down", ["ArrowDown"]],
    ["left", "5-way left", ["ArrowLeft"]],
    ["right", "5-way right", ["ArrowRight"]],
    ["select", "5-way press (select)", ["Enter", " "]],
    ["back", "Back", ["Escape", "Backspace"]],
    ["menu", "Menu", ["m"]],
    ["home", "Home", ["h", "Home"]],
    ["kbd", "Keyboard", ["k"]],
    ["settings", "Open or close settings", ["/", "?", ","]],
  ];
  const DEFAULT_KEYS = Object.fromEntries(ACTIONS.map(([a, , k]) => [a, k]));
  const norm = (k) => (k.length === 1 ? k.toLowerCase() : k);
  let KEYS = load("kd-keys", DEFAULT_KEYS);
  if (JSON.stringify(KEYS.settings) === '["?",","]') KEYS.settings = [...DEFAULT_KEYS.settings];   // saved before / was added
  const actionFor = (k) => Object.keys(KEYS).find((a) => (KEYS[a] || []).some((x) => norm(x) === norm(k)));

  const INV = {
    land_right: { left: "up", down: "left", right: "down", up: "right" },
    land_left: { right: "up", down: "right", left: "down", up: "left" },
  };
  function physical(action) {
    if (action === "pageLeft") return orientation === "land_left" ? "pg_ll" : "pg_ul";
    if (action === "pageRight") return orientation === "land_left" ? "pg_ur" : "pg_lr";
    if (["up", "down", "left", "right"].includes(action)) return (INV[orientation] || {})[action] || action;
    return action;
  }

  addEventListener("keydown", (e) => {
    if (dialog.open || e.metaKey || e.ctrlKey || e.altKey) return;
    if ((e.key === "Enter" || e.key === " ") && e.target.closest && e.target.closest("a, button:not([data-key])")) return;
    const action = actionFor(e.key);
    if (!action) return;
    e.preventDefault();
    if (action === "settings") return openSettings();
    if (e.repeat && !["up", "down", "left", "right"].includes(action)) return;   // only the 5-way repeats
    press(physical(action));
  });

  // ---- preferences
  function load(name, fallback) {
    try { return { ...fallback, ...JSON.parse(localStorage.getItem(name) || "{}") }; } catch { return { ...fallback }; }
  }
  function save(name, value) {
    try { localStorage.setItem(name, JSON.stringify(value)); } catch { /* storage full or blocked */ }
  }

  // ---- settings dialog
  const dialog = $("#settings");
  const label = (k) => ({ " ": "Space", ArrowUp: "↑", ArrowDown: "↓", ArrowLeft: "←", ArrowRight: "→", Escape: "Esc" }[k]
    || (k.length === 1 ? k.toUpperCase() : k));
  let capturing = null;

  function renderKeys() {
    const list = $("#keylist");
    list.textContent = "";
    for (const [a, name] of ACTIONS) {
      const row = document.createElement("div");
      row.className = "keyrow";
      const n = document.createElement("span");
      n.textContent = name;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "keybtn" + (capturing === a ? " capturing" : "");
      b.dataset.action = a;
      if (capturing === a) b.textContent = "Press a key…";
      else for (const k of KEYS[a] || []) { const kb = document.createElement("kbd"); kb.textContent = label(k); b.append(kb); }
      if (!(KEYS[a] || []).length && capturing !== a) b.textContent = "none";
      b.setAttribute("aria-label", `${name}: change shortcut`);
      row.append(n, b);
      list.append(row);
    }
  }
  $("#keylist").addEventListener("click", (e) => {
    const b = e.target.closest(".keybtn");
    if (!b) return;
    capturing = capturing === b.dataset.action ? null : b.dataset.action;
    renderKeys();
  });
  dialog.addEventListener("keydown", (e) => {
    if (!capturing) {                                     // the settings shortcut closes it again
      if (!e.metaKey && !e.ctrlKey && !e.altKey && actionFor(e.key) === "settings") { e.preventDefault(); e.stopPropagation(); dialog.close(); }
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    if (["Shift", "Control", "Alt", "Meta", "Tab"].includes(e.key)) return;
    if (e.key === "Escape" && capturing !== "back") { capturing = null; return renderKeys(); }
    for (const a of Object.keys(KEYS)) KEYS[a] = (KEYS[a] || []).filter((x) => norm(x) !== norm(e.key));
    KEYS[capturing] = [e.key];
    capturing = null;
    save("kd-keys", KEYS);
    renderKeys();
  }, true);
  $("#keys-reset").addEventListener("click", () => {
    KEYS = { ...DEFAULT_KEYS };
    save("kd-keys", {});
    renderKeys();
  });

  function syncForm() {
    for (const el of dialog.querySelectorAll("[data-pref]")) {
      const v = PREFS[el.dataset.pref];
      if (el.type === "checkbox") el.checked = !!v; else el.value = String(v);
    }
    for (const el of dialog.querySelectorAll("input[name=orient]")) el.checked = (el.value === "portrait") === (wanted() === "portrait");
    $("#orient-field").disabled = forcedPortrait();
    $("#batt-val").textContent = PREFS.battery + "%";
    $("#battery").disabled = PREFS.plugged;
  }
  dialog.addEventListener("input", (e) => {
    const el = e.target;
    if (el.name === "orient") {
      localStorage.setItem("kd-orient", el.value);
      return applyWanted();
    }
    if (!el.dataset.pref) return;
    PREFS[el.dataset.pref] = el.type === "checkbox" ? el.checked : el.type === "range" ? Number(el.value) : el.value;
    save("kd-prefs", PREFS);
    syncForm();
    if (el.dataset.pref === "plugged" || el.dataset.pref === "battery") sendPower();
  });
  let powerTimer = null;
  function sendPower() {
    clearTimeout(powerTimer);
    powerTimer = setTimeout(() => {
      if (ready) queue = queue.then(async () => show(await call("power", { battery: PREFS.battery, plugged: PREFS.plugged })));
    }, 250);
  }

  function openSettings() {
    capturing = null;
    renderKeys();
    syncForm();
    dialog.showModal();
  }
  $("#open-settings").addEventListener("click", (e) => { e.currentTarget.blur(); openSettings(); });
  dialog.addEventListener("close", () => { capturing = null; });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });   // click outside

  async function resetSim() {
    if (!ready || !confirm("Reset the simulator? Timers, settings, habits and tallies go back to the start.")) return;
    localStorage.removeItem("kd-state");
    queue = queue.then(async () => show(await call("reset")));
    if (dialog.open) dialog.close();
  }
  $("#reset").addEventListener("click", resetSim);
  $("#sim-reset").addEventListener("click", resetSim);

  // ---- start: saved state in, first frame, then the renderer's watcher/minute loop every 5 s
  const tick = () => { if (!document.hidden && ready) queue = queue.then(async () => show(await call("tick"))); };
  call("init", { state: localStorage.getItem("kd-state"), power: { battery: PREFS.battery, plugged: PREFS.plugged } })
    .then(() => call("orient", wanted()))
    .then(async (fr) => {
      ready = true;
      orientation = null;                                   // let show() apply whatever the frame says
      await show(fr);
      setInterval(tick, 5000);
    });
  document.addEventListener("visibilitychange", tick);
})();
