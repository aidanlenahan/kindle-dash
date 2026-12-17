// Runs the kindle-dash renderer (Python + Pillow, via Pyodide) off the page's main thread.
// Messages in:  {id, op: "press"|"tick"|"frame"|"orient"|"power"|"reset", arg}
// Messages out: {type: "progress", pct, text} while loading, then {type: "result", id, frame}.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/";
importScripts(PYODIDE + "pyodide.js");

let py = null, sim = null, ready = null, saveTimer = null;
const progress = (pct, text) => postMessage({ type: "progress", pct, text });

async function fetchBytes(path, tries = 3) {
  for (let n = 1; ; n++) {
    try {
      const r = await fetch(path);
      if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
      return new Uint8Array(await r.arrayBuffer());
    } catch (e) {
      if (n >= tries) throw e;
      await new Promise((ok) => setTimeout(ok, 400 * n));
    }
  }
}

function untar(bytes, dir) {
  py.FS.writeFile("/tmp/in.tar", bytes);
  py.runPython(`import tarfile\nwith tarfile.open("/tmp/in.tar") as t: t.extractall("${dir}", filter="data")`);
  py.FS.unlink("/tmp/in.tar");
}

function syncfs(populate) {
  return new Promise((ok) => py.FS.syncfs(populate, (err) => { if (err) console.warn("syncfs", err); ok(); }));
}

function saveSoon() {                       // keep the state folder in IndexedDB (timers, settings, habits...)
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => syncfs(false), 800);
}

async function boot() {
  progress(4, "Loading Python");
  py = await loadPyodide({ indexURL: PYODIDE });
  progress(40, "Loading Pillow");
  await py.loadPackage(["pillow", "tzdata"]);
  progress(62, "Loading the renderer");
  py.FS.mkdirTree("/kdash/state");
  py.FS.mount(py.FS.filesystems.IDBFS, {}, "/kdash/state");
  await syncfs(true);
  const [code, data] = await Promise.all([
    fetchBytes("kdash.tar"),
    fetchBytes("data.tar").catch((e) => { console.warn("no news/stocks snapshot", e); return null; }),
  ]);
  progress(80, "Unpacking news and stocks");
  untar(code, "/kdash");
  if (data) untar(data, "/kdash/snap");
  progress(92, "Starting the dashboard");
  py.runPython("import sys; sys.path.insert(0, '/kdash/py')");
  sim = py.pyimport("sim");
  sim.setup("/kdash/snap");
  await syncfs(false);
  progress(100, "Ready");
}

function toJs(res) {
  if (res === undefined || res === null) return null;
  const o = res.toJs({ dict_converter: Object.fromEntries });
  res.destroy();
  return o;
}

function run(op, arg) {
  switch (op) {
    case "press": return toJs(sim.press(arg));
    case "tick": return toJs(sim.tick());
    case "frame": return toJs(sim.frame(arg || "full"));
    case "orient": return toJs(sim.set_orientation(arg));
    case "power": sim.set_power(arg.battery, arg.plugged); return toJs(sim.frame("partial"));
    case "boot": return toJs(sim.boot_screen(arg));
    case "restarting": return toJs(sim.restarting());
    case "reset": sim.reset(); sim.setup("/kdash/snap"); return toJs(sim.frame("full"));
  }
  throw new Error("unknown op " + op);
}

ready = boot().catch((e) => postMessage({ type: "error", message: String(e && e.message || e) }));

onmessage = async (ev) => {
  const { id, op, arg } = ev.data;
  await ready;
  let frame = null, error = null;
  try {
    frame = run(op, arg);
  } catch (e) {
    error = String(e && e.message || e).split("\n").slice(-3).join(" ");
    console.error(e);
  }
  const transfer = [];
  if (frame && frame.px) transfer.push(frame.px.buffer);
  if (frame && frame.flash) frame.flash.forEach((b) => transfer.push(b.buffer));
  postMessage({ type: "result", id, frame, error }, transfer);
  if (op !== "frame") saveSoon();
};
