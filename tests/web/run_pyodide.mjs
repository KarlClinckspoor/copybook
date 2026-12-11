// Build the cases in tests/web/cases.json with copybook running in Pyodide (Node),
// from a site folder made by tools/build_web.py. Writes the files to <out>/<case>/.
//
//   node tests/web/run_pyodide.mjs _site output/web-pyodide

import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [site, out] = process.argv.slice(2).map((p) => path.resolve(p));
const manifest = JSON.parse(fs.readFileSync(path.join(site, "manifest.json"), "utf8"));
const { loadPyodide } = await import(pathToFileURL(path.join(site, "pyodide", "pyodide.mjs")).href);

const started = Date.now();
const pyodide = await loadPyodide({ indexURL: path.join(site, manifest.pyodide) + "/" });
await pyodide.loadPackage(manifest.wheels.map((w) => path.join(site, w)));
pyodide.runPython("import os; os.environ['SOURCE_DATE_EPOCH'] = '1767312000'");
const web = pyodide.pyimport("copybook.web");
for (const [family, base] of Object.entries(manifest.fonts)) {
  const dir = path.join(site, base);
  web.use_font_pieces(family, fs.readFileSync(path.join(dir, "index.json"), "utf8"),
    (file) => new Uint8Array(fs.readFileSync(path.join(dir, file))));
}
console.log(`Pyodide and copybook loaded in ${((Date.now() - started) / 1000).toFixed(1)} s`);

const cases = JSON.parse(fs.readFileSync(new URL("./cases.json", import.meta.url), "utf8"));
let failed = 0;
for (const c of cases) {
  const t = Date.now();
  const result = web.build.callKwargs(c.command, JSON.stringify(c.values), manifest.default_font, { book_id: "web001" });
  const ok = result.get("ok");
  const dir = path.join(out, c.name);
  fs.mkdirSync(dir, { recursive: true });
  const files = result.get("files");
  for (const name of files.keys()) {
    fs.writeFileSync(path.join(dir, name), files.get(name).toJs());
  }
  console.log(`${c.name}: ${ok ? "ok" : "FAILED"} in ${((Date.now() - t) / 1000).toFixed(2)} s, ${[...files.keys()].join(", ")}`);
  if (!ok) {
    console.log(result.get("log"));
    failed++;
  }
  result.destroy();
}
process.exit(failed ? 1 : 0);
