// The page: a form built from copybook's own options, a Make PDF button,
// downloads and a preview. The work happens in worker.js.

const worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
const $ = (id) => document.getElementById(id);

const LABELS = { practice: "Practice sheets", dense: "Reference book", rows: "Row copybook" };
let forms = {};
let command = "practice";
let font = "";
let fonts = {};
let nextId = 1;
const urls = [];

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
  if (field.help) {
    const help = document.createElement("div");
    help.className = "help";
    help.textContent = field.help;
    wrap.append(help);
  }
  return wrap;
}

function renderForm() {
  const form = $("form");
  form.replaceChildren();
  const spec = forms[command];
  const fontSet = document.createElement("fieldset");
  fontSet.innerHTML = "<legend>Chinese font</legend>";
  const fontField = fieldElement({ name: "_font", label: "Font", kind: "choice", choices: Object.keys(fonts), default: font,
    help: "Used for Chinese text on the cover. The grid characters are drawn from stroke outlines." });
  fontSet.append(fontField);
  form.append(fontSet);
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
  for (const old of urls.splice(0)) URL.revokeObjectURL(old);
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
    font = message.defaultFont;
    renderCommands();
    renderForm();
    $("build").disabled = false;
    setStatus("Ready.");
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
    setStatus(message.message, true);
  }
};

$("build").onclick = () => {
  $("build").disabled = true;
  setStatus("Making the PDF…");
  const chosen = $("form").querySelector('[name="_font"]');
  worker.postMessage({ type: "build", id: nextId++, command, values: values(), font: chosen ? chosen.value : font });
};

worker.postMessage({ type: "init" });
