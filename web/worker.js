// Runs copybook in Pyodide, off the page's main thread.
//
// Messages in:  {type: "init"}
//               {type: "build", id, command, values, font}
//               {type: "font", id, name, bytes}   (the user's own font file)
// Messages out: {type: "ready", forms, fonts, defaultFont}
//               {type: "status", text}
//               {type: "result", id, ok, files: [{name, bytes}], log}
//               {type: "font-added", id, name, ideographs}
//               {type: "error", id, message}

import { loadPyodide } from "./pyodide/pyodide.mjs";

const COMMANDS = ["practice", "dense", "rows"];
let web = null;

function url(path) {
  return new URL(path, self.location.href).href;
}

// Font pieces are fetched while Python is running, so the fetch has to be
// synchronous. Workers may do that; the page itself never waits on it.
function fetchBytes(address) {
  const request = new XMLHttpRequest();
  request.open("GET", address, false);
  request.responseType = "arraybuffer";
  request.send();
  if (request.status !== 200) {
    throw new Error(`Could not load ${address} (HTTP ${request.status})`);
  }
  return new Uint8Array(request.response);
}

async function init() {
  const status = (text) => self.postMessage({ type: "status", text });
  status("Loading Python (about 8 MB the first time)…");
  const manifest = await (await fetch(url("manifest.json"))).json();
  const pyodide = await loadPyodide({ indexURL: url(manifest.pyodide) });
  status("Loading copybook…");
  await pyodide.loadPackage(manifest.wheels.map(url));
  web = pyodide.pyimport("copybook.web");
  for (const [family, base] of Object.entries(manifest.fonts)) {
    const index = await (await fetch(url(base + "index.json"))).text();
    web.use_font_pieces(family, index, (file) => fetchBytes(url(base + file)));
  }
  // Readings and stroke outlines, cut into shards that load as a book needs them.
  const dataIndex = await (await fetch(url(manifest.data + "index.json"))).text();
  web.use_data_shards(dataIndex, (file) => fetchBytes(url(manifest.data + file)));
  const forms = {};
  for (const command of COMMANDS) {
    forms[command] = JSON.parse(web.form(command));
  }
  self.postMessage({ type: "ready", forms, fonts: Object.keys(manifest.fonts), defaultFont: manifest.default_font });
}

function build({ id, command, values, font }) {
  const result = web.build(command, JSON.stringify(values), font);
  try {
    const files = [];
    const pyFiles = result.get("files");
    for (const name of pyFiles.keys()) {
      const proxy = pyFiles.get(name);
      files.push({ name, bytes: proxy.toJs() });
      proxy.destroy?.();
    }
    pyFiles.destroy();
    const message = { type: "result", id, ok: result.get("ok"), files, log: result.get("log") };
    self.postMessage(message, files.map((f) => f.bytes.buffer));
  } finally {
    result.destroy();
  }
}

// A Python error arrives with its whole traceback; the last line says what went wrong.
function errorText(error) {
  const text = String(error && error.message ? error.message : error);
  if (error && error.type) {
    const last = text.trim().split("\n").pop();
    return last.replace(/^[\w.]*(Error|Exception): /, "");
  }
  return text;
}

function addFont({ id, name, bytes }) {
  const ideographs = web.use_font_file(name, bytes);
  self.postMessage({ type: "font-added", id, name, ideographs });
}

self.onmessage = async (event) => {
  const message = event.data;
  try {
    if (message.type === "init") {
      await init();
    } else if (message.type === "build") {
      build(message);
    } else if (message.type === "font") {
      addFont(message);
    }
  } catch (error) {
    self.postMessage({
      type: "error", id: message.id, request: message.type,
      message: errorText(error),
    });
  }
};
