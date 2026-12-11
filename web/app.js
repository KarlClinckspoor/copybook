// The page: a form built from copybook's own options, a Make PDF button,
// downloads and a preview. The work happens in worker.js.

const worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
const $ = (id) => document.getElementById(id);

const LABELS = { practice: "Practice sheets", dense: "Reference book", rows: "Row copybook" };
let forms = {};
let command = "practice";
let font = "";
let fonts = {};
let defaultFont = "";
let nextId = 1;
const urls = [];

// The user's own fonts stay in this browser (IndexedDB) and are never uploaded.
const OWN_PREFIX = "Your font: ";
const fontStore = {
  open() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open("copybook", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("fonts");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  },
  async run(mode, action) {
    const db = await this.open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("fonts", mode);
      const request = action(tx.objectStore("fonts"));
      tx.oncomplete = () => { db.close(); resolve(request && request.result); };
      tx.onerror = () => { db.close(); reject(tx.error); };
    });
  },
  all() {
    return this.run("readonly", (store) => store.getAll()).catch(() => []);
  },
  put(name, bytes) {
    return this.run("readwrite", (store) => store.put({ name, bytes }, name)).catch(() => {});
  },
  remove(name) {
    return this.run("readwrite", (store) => store.delete(name)).catch(() => {});
  },
};
const pendingFonts = new Map(); // request id -> {name, bytes, save}

function setStatus(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}

function fieldElement(field) {
  const wrap = document.createElement("div");
  wrap.className = `field ${field.kind === "check" ? "check" : ""}`;
  const id = `f-${field.name}`;
  const label = document.createElement("label");
  label.htmlFor = id;
  label.textContent = field.label;
  let input;
  if (field.kind === "choice") {
    input = document.createElement("select");
    for (const choice of field.choices) {
      const option = document.createElement("option");
      option.value = option.textContent = choice;
      input.append(option);
    }
    input.value = field.default;
  } else if (field.kind === "check") {
    input = document.createElement("input");
    input.type = "checkbox";
    input.checked = field.default;
  } else if (field.kind === "number") {
    input = document.createElement("input");
    input.type = "number";
    input.step = field.integer ? "1" : "any";
    input.value = field.default ?? "";
  } else if (field.long) {
    input = document.createElement("textarea");
    input.rows = 4;
    input.value = field.default ?? "";
  } else {
    input = document.createElement("input");
    input.type = "text";
    input.value = field.default ?? "";
  }
  input.id = id;
  input.name = field.name;
  input.dataset.kind = field.kind;
  if (field.invert) input.dataset.invert = "1";
  if (field.kind === "check") wrap.append(input, label);
  else wrap.append(label, input);
  if (field.long) wrap.append(textFileButton(input));
  if (field.help) {
    const help = document.createElement("div");
    help.className = "help";
    help.textContent = field.help;
    wrap.append(help);
  }
  return wrap;
}

// "Add a text file" next to the characters box: its text is added to the box.
function textFileButton(target) {
  const label = document.createElement("label");
  label.className = "file-button";
  label.textContent = "Add characters from a text file";
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".txt,text/plain";
  input.onchange = async () => {
    const file = input.files[0];
    if (!file) return;
    const text = (await file.text()).trim();
    target.value = target.value.trim() ? `${target.value.trim()}\n${text}` : text;
    input.value = "";
  };
  label.append(input);
  return label;
}

function fontFieldset() {
  const set = document.createElement("fieldset");
  set.innerHTML = "<legend>Chinese font</legend>";
  set.append(fieldElement({ name: "_font", label: "Font", kind: "choice", choices: Object.keys(fonts), default: font,
    help: "Used for Chinese text: the cover, the index and, when Glyphs is set to font, the characters in the grid." }));
  set.querySelector("select").onchange = (event) => { font = event.target.value; renderForm(); };

  const own = document.createElement("div");
  own.className = "field";
  const pick = document.createElement("label");
  pick.className = "file-button";
  pick.textContent = "Use my own font file";
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".ttf,.otf,.ttc,font/ttf,font/otf,font/collection";
  input.onchange = async () => {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    const name = OWN_PREFIX + file.name.replace(/\.[^.]+$/, "");
    addOwnFont(name, new Uint8Array(await file.arrayBuffer()), true);
  };
  pick.append(input);
  own.append(pick);
  if (font.startsWith(OWN_PREFIX)) {
    const forget = document.createElement("button");
    forget.type = "button";
    forget.className = "link";
    forget.textContent = "Forget this font";
    forget.onclick = async () => {
      await fontStore.remove(font);
      delete fonts[font];
      font = defaultFont;
      renderForm();
    };
    own.append(" ", forget);
  }
  const help = document.createElement("div");
  help.className = "help";
  help.textContent = "A TrueType or OpenType file from your computer, such as a Kai font you have a licence for. "
    + "It stays in this browser and is never uploaded.";
  own.append(help);
  set.append(own);
  return set;
}

function addOwnFont(name, bytes, save) {
  const id = nextId++;
  pendingFonts.set(id, { name, bytes, save });
  setStatus(`Reading ${name.slice(OWN_PREFIX.length)}…`);
  // Keep a copy for IndexedDB: the worker takes the original.
  worker.postMessage({ type: "font", id, name, bytes: bytes.slice() }, []);
}

function renderForm() {
  const form = $("form");
  form.replaceChildren();
  const spec = forms[command];
  form.append(fontFieldset());
  for (const group of spec.groups) {
    const set = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = group.title;
    set.append(legend);
    const more = document.createElement("details");
    more.className = "more";
    more.innerHTML = "<summary>More options</summary>";
    for (const field of group.fields) {
      (field.advanced ? more : set).append(fieldElement(field));
    }
    if (more.children.length > 1) set.append(more);
    form.append(set);
  }
}

function values() {
  const out = {};
  for (const input of $("form").querySelectorAll("[name]")) {
    if (input.name.startsWith("_")) continue;
    const kind = input.dataset.kind;
    if (kind === "check") {
      out[input.name] = input.dataset.invert ? !input.checked : input.checked;
    } else if (kind === "number") {
      if (input.value !== "") out[input.name] = Number(input.value);
    } else if (input.value !== "") {
      out[input.name] = input.value;
    }
  }
  return out;
}

function renderCommands() {
  const nav = $("commands");
  nav.replaceChildren();
  for (const name of Object.keys(forms)) {
    const button = document.createElement("button");
    button.type = "button";
    button.role = "tab";
    button.textContent = LABELS[name] ?? name;
    button.setAttribute("aria-selected", String(name === command));
    button.onclick = () => { command = name; renderCommands(); renderForm(); };
    nav.append(button);
  }
}



function showFiles(files) {
  // Free the last build's files once the preview has moved on to the new one.
  const stale = urls.splice(0);
  setTimeout(() => stale.forEach((u) => URL.revokeObjectURL(u)), 5000);
  const list = $("downloads");
  list.replaceChildren();
  let first = null;
  for (const file of files) {
    const type = file.name.endsWith(".json") ? "application/json" : "application/pdf";
    const href = URL.createObjectURL(new Blob([file.bytes], { type }));
    urls.push(href);
    const item = document.createElement("li");
    const link = document.createElement("a");
    link.href = href;
    link.download = file.name;
    link.textContent = `Download ${file.name}`;
    item.append(link, ` (${Math.round(file.bytes.byteLength / 1024)} KB)`);
    list.append(item);
    if (!first && type === "application/pdf") first = href;
  }
  if (first) {
    $("preview").src = first;
    $("preview").style.display = "block";
    $("preview-empty").hidden = true;
  }
}

worker.onmessage = (event) => {
  const message = event.data;
  if (message.type === "status") {
    setStatus(message.text);
  } else if (message.type === "ready") {
    forms = message.forms;
    fonts = Object.fromEntries(message.fonts.map((f) => [f, f]));
    font = defaultFont = message.defaultFont;
    renderCommands();
    renderForm();
    $("build").disabled = false;
    setStatus("Ready.");
    fontStore.all().then((saved) => {
      for (const { name, bytes } of saved) addOwnFont(name, new Uint8Array(bytes), false);
    });
  } else if (message.type === "font-added") {
    const pending = pendingFonts.get(message.id);
    pendingFonts.delete(message.id);
    fonts[message.name] = message.name;
    if (pending && pending.save) {
      fontStore.put(message.name, pending.bytes);
      font = message.name;
    }
    renderForm();
    setStatus(message.ideographs > 0 ? "Ready." : `${message.name.slice(OWN_PREFIX.length)} has no Chinese characters; `
      + "Chinese text will be missing.", message.ideographs === 0);
  } else if (message.type === "result") {
    $("build").disabled = false;
    $("log").textContent = message.log;
    $("log-box").hidden = !message.log.trim();
    if (message.ok) {
      showFiles(message.files);
      setStatus("Done.");
    } else {
      $("log-box").open = true;
      setStatus("Could not make the PDF; see the build log.", true);
    }
  } else if (message.type === "error") {
    $("build").disabled = false;
    if (message.request === "font") {
      const pending = pendingFonts.get(message.id);
      pendingFonts.delete(message.id);
      if (pending && !pending.save) fontStore.remove(pending.name); // a stored font that no longer reads
    }
    setStatus(message.message, true);
  }
};

$("build").onclick = () => {
  $("build").disabled = true;
  setStatus("Making the PDF…");
  worker.postMessage({ type: "build", id: nextId++, command, values: values(), font });
};

worker.postMessage({ type: "init" });
