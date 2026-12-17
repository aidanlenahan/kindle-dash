// Runs the kindle-dash renderer (Python + Pillow, via Pyodide) off the page's main thread.
// Messages in:  {id, op: "init"|"press"|"tick"|"frame"|"orient"|"power"|"reset", arg}; "init" comes first,
//               with the state the page saved in localStorage (a worker can't reach localStorage itself).
// Messages out: {type: "progress", pct, text} while loading, {type: "result", id, frame} per message, and
//               {type: "state", text} after anything that may have changed the state, for the page to save.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/";
importScripts(PYODIDE + "pyodide.js");

let py = null, sim = null, ready = null, gotInit;
const initArg = new Promise((ok) => { gotInit = ok; });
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


async function boot() {
  progress(4, "Loading Python");
  py = await loadPyodide({ indexURL: PYODIDE });
  progress(40, "Loading Pillow");
  await py.loadPackage(["pillow", "tzdata"]);
  progress(62, "Loading the renderer");
  py.FS.mkdirTree("/kdash/state");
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
  const init = await initArg;
  sim.import_state(init.state || null);
  sim.setup("/kdash/snap");
  if (init.power) sim.set_power(init.power.battery, init.power.plugged);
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
    case "init": return null;
  }
  throw new Error("unknown op " + op);
}

ready = boot().catch((e) => postMessage({ type: "error", message: String(e && e.message || e) }));

onmessage = async (ev) => {
  const { id, op, arg } = ev.data;
  if (op === "init") gotInit(arg || {});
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
  if (sim && !["frame", "boot", "restarting", "init"].includes(op)) {
    try { postMessage({ type: "state", text: sim.export_state() }); } catch (e) { console.warn("state", e); }
  }
};
