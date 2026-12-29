"use strict";
// A small stand-in for a browser window and for the program behind it: just enough for page.js to run under node.
// The window is built from the real index.html. Time passes only when a test says so.
const fs = require("fs"), vm = require("vm"), path = require("path");
const PAGE = path.join(__dirname, "..", "manyhands", "page"), EMPTY = new Set(["META", "LINK", "INPUT", "HR"]);
let doc, root;

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === root; }
  get children() { return this.childNodes.filter(c => c instanceof Element); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get textContent() { return this.childNodes.map(c => c.textContent).join(""); }
  set textContent(t) { this.replaceChildren(...(t === "" ? [] : [t])); }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  remove() {
    if (!this.parentNode) return;
    if (this.contains(doc.activeElement)) doc.activeElement = doc.body;       // what is taken away loses the focus
    this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1);
    this.parentNode = null;
  }
  append(...list) { for (const n of list.flatMap(x => x instanceof Fragment ? [...x.childNodes] : [x instanceof Node ? x : new Text(x)])) { n.remove(); n.parentNode = this; this.childNodes.push(n); } }
  replaceChildren(...list) { const fresh = list.flatMap(x => x instanceof Fragment ? [...x.childNodes] : [x]); for (const c of [...this.childNodes]) c.remove(); this.append(...fresh); }
  replaceWith(n) { const p = this.parentNode, at = p.childNodes.indexOf(this); this.remove(); n.remove(); n.parentNode = p; p.childNodes.splice(at, 0, n); }
  *all() { for (const c of this.children) { yield c; yield* c.all(); } }
  querySelectorAll(words) { return [...this.all()].filter(e => words.split(",").map(w => w.trim()).some(w => w[0] === "." ? e.classList.contains(w.slice(1)) : e.tagName === w.toUpperCase())); }
  querySelector(words) { return this.querySelectorAll(words)[0] || null; }
}
class Text extends Node { constructor(t) { super(); this.data = String(t); } get textContent() { return this.data; } }
class Fragment extends Node {}
class Element extends Node {
  constructor(tag) {
    super();
    Object.assign(this, { tagName: tag.toUpperCase(), attributes: {}, dataset: {}, className: "", id: "", value: "", hidden: false, disabled: false, offsetHeight: 100, clientHeight: 800, scrollHeight: 0, scrollTop: 0, selectionStart: 0, selectionEnd: 0 });
    const words = () => this.className.split(/\s+/).filter(Boolean);
    this.classList = { contains: c => words().includes(c), add: c => { this.className = [...words(), c].join(" "); }, remove: c => { this.className = words().filter(w => w !== c).join(" "); } };
  }
  setAttribute(name, value) { this.attributes[name] = value; if (name === "class") this.className = value; else if (name === "hidden") this.hidden = true; else if (["id", "type", "value"].includes(name)) this[name] = value; }
  get seen() { for (let n = this; n; n = n.parentNode) if (n.hidden) return false; return this.isConnected; }
  get options() { return this.querySelectorAll("option"); }
  get selectedOptions() { return this.options.filter(o => o.value === this.value); }
  focus() { if (this.seen && !this.disabled) doc.activeElement = this; }
  blur() { if (doc.activeElement === this) doc.activeElement = doc.body; }
  click() { if (!this.seen && this.tagName !== "A") throw new Error("nobody can press what is not there: " + this.textContent); if (this.disabled) return; if (this.onclick) this.onclick({ preventDefault() {} }); else if (this.type === "submit") doc.getElementById("ask").requestSubmit(); }
  requestSubmit() { this.onsubmit({ preventDefault() {} }); }
  scrollIntoView() {}
  setRangeText(t, from, to) { this.value = this.value.slice(0, from) + t + this.value.slice(to); }
}

function build(html) {
  const open = [root = new Node()];
  for (const [all, end, tag, more] of html.matchAll(/<!doctype[^>]*>|<\/(\w+)>|<(\w+)((?:\s+[\w-]+(?:="[^"]*")?)*)>|[^<]+/gi)) {
    const top = open[open.length - 1];
    if (end) open.pop();
    else if (tag) {
      const e = new Element(tag);
      for (const [, name, value] of more.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) e.setAttribute(name, value === undefined ? "" : value);
      top.append(e);
      if (!EMPTY.has(e.tagName)) open.push(e);
    } else if (all[0] !== "<" && all.trim()) top.append(all.trim());
  }
  root.querySelector("select").value = root.querySelector("option").value;
}

const MODEL = { key: "small", name: "Small", words: "quick", installed: true, best: true, start: false, room: "now", download: 1e9, licence: "none", for: "tests" };
const settle = async () => { for (let i = 0; i < 12; i++) await new Promise(done => setImmediate(done)); };

exports.open = async function open({ comma = false, state = {} } = {}) {
  build(fs.readFileSync(path.join(PAGE, "index.html"), "utf8"));
  const body = root.querySelector("body"), saved = [], calls = [], asked = [], timers = new Map();
  let now = 1e12, count = 0;
  doc = { activeElement: body, body, createElement: t => new Element(t), createDocumentFragment: () => new Fragment(), getElementById: id => [...root.all()].find(e => e.id === id) || null, querySelector: w => root.querySelector(w), querySelectorAll: w => root.querySelectorAll(w) };
  const host = {
    state: { computer: { cpu: "a processor", memory: 8 * 2 ** 30, graphics: "" }, models: [MODEL, { ...MODEL, key: "other", name: "Other", best: false }], busy: {}, problem: "", running: { key: "small", name: "Small", notes: [], can_think: true, slow: false }, ...state },
    MODEL, calls, saved, asked, body, settle,
    $: id => doc.getElementById(id), get focus() { return doc.activeElement; },
    js: words => vm.runInContext(words, context),
    text: node => (node || doc.getElementById("talk")).textContent,
    button: words => [...root.all()].find(e => e.tagName === "BUTTON" && e.seen && e.textContent.includes(words)),
    pass: async ms => {                                  // let time go by
      for (const end = now + ms; ;) {
        const [id, next] = [...timers].sort((a, b) => a[1].at - b[1].at)[0] || [];
        if (!next || next.at > end) { now = end; break; }
        now = next.at;
        if (next.every) next.at += next.every; else timers.delete(id);
        next.work();
        await settle();
      }
      await settle();
    },
    say: async (message, files = []) => {                // write a message, attach files, press Send; returns what the page sent
      host.js("add")(files.map(([name, bytes]) => ({ name, bytes, size: bytes.length })));
      await host.pass(1);
      doc.getElementById("message").value = message;
      doc.getElementById("ask").requestSubmit();
      await settle();
      return asked[asked.length - 1];
    },
    answer: (text, more = {}) => ({ type: "answer", answer: { text, label: { kind: "none", text: "Not checked." }, details: [], offers: [], seconds: 1, calls: 1, ...more } }),
  };
  const timer = (work, ms, every) => { timers.set(++count, { work, at: now + (ms || 0), every }); return count; };
  const reply = (data, code = 200) => ({ ok: code < 400, status: code, json: async () => data });
  const fetch = async (place, options = {}) => {
    const sent = options.body ? JSON.parse(options.body) : null;
    if (place === "/api/state") return reply(JSON.parse(JSON.stringify(host.state)));      // a fresh one each time, as in reality
    if (place !== "/api/ask") { calls.push([place, sent]); if (host.no) return reply({ error: { message: host.no } }, 409); return reply(host.replies && host.replies[place] || { ok: true }); }
    if (host.refuse) return reply({ error: { message: host.refuse[1] } }, host.refuse[0]);
    const events = [];
    let wake = () => {}, broken = null;
    const one = { sent, over: false, tell: async (...list) => { events.push(...list.map(e => new TextEncoder().encode(`data: ${JSON.stringify(e)}\n\n`))); wake(); await settle(); },
      end: async () => { one.over = true; wake(); await settle(); }, breaks: async () => { broken = new TypeError("network error"); wake(); await settle(); } };
    options.signal.addEventListener("abort", () => { broken = new DOMException("aborted", "AbortError"); one.left = true; wake(); });
    asked.push(one);
    const read = async () => { for (;;) { if (events.length) return { value: events.shift(), done: false }; if (broken) throw broken; if (one.over) return { done: true }; await new Promise(go => { wake = go; }); } };
    return { ok: true, status: 200, body: { getReader: () => ({ read }) } };
  };
  class Clock extends Date { static now() { return now; } }
  const context = vm.createContext({ document: doc, window: {}, console, fetch, TextDecoder, AbortController, Date: Clock, TypeError, navigator: { clipboard: { writeText: async t => { host.copied = t; } } },
    setTimeout: (work, ms) => timer(work, ms), setInterval: (work, ms) => timer(work, ms, ms), clearTimeout: id => timers.delete(id), clearInterval: id => timers.delete(id),
    Blob: class { constructor(parts) { saved.push(parts.join("")); } }, URL: { createObjectURL: () => "blob:x", revokeObjectURL() {} },
    FileReader: class { readAsDataURL(f) { timer(() => { this.result = "data:x;base64," + Buffer.from(f.bytes).toString("base64"); this.onload(); }, 0); } } });
  vm.runInContext(`Number.prototype.toLocaleString = function () { return String(this).replace(".", "${comma ? "," : "."}"); }`, context);
  vm.runInContext(fs.readFileSync(path.join(PAGE, "page.js"), "utf8"), context, { filename: "page.js" });
  await settle();
  return host;
};
