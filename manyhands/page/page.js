"use strict";
// The page. All text is put in with textContent, so nothing a model or a file says can become part of the page's code.

const $ = id => document.getElementById(id);
const el = (tag, text, kind) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (kind) n.className = kind; return n; };
const gb = bytes => bytes >= 1e9 ? (bytes / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(bytes / 1e6)) + " MB";
const turns = [];                                        // {message, files, mode, box, text}: the conversation, only here in this window
let waiting = [], state = null, running = null, setupOpen = false, timer = null, began = null, drawn = "", trouble = "";        // trouble: why the last button did not work

async function call(path, body) {
  const answer = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error((data.error && data.error.message) || "The program did not answer.");
  return data;
}

// ------------------------------------------------------------------ models and downloads

async function refresh() {
  clearTimeout(timer);
  try { state = await call("/api/state"); } catch { $("status").textContent = "The program is not running any more. Start it again."; timer = setTimeout(refresh, 3000); return; }
  const busy = state.busy.what, r = state.running;
  $("status").textContent = busy ? state.busy.text : r ? `${r.name} is ready` : "No model is running";
  $("ask").hidden = !r;
  $("hint").textContent = r && !turns.length ? r.notes.join(" ") : "";
  for (const o of $("mode").options) o.hidden = o.disabled = !!r && (o.value === "think" && (r.slow || !r.can_think) || o.value === "careful" && r.slow);
  if ($("mode").selectedOptions[0].disabled) $("mode").value = "auto";
  drawSetup();
  timer = setTimeout(refresh, busy ? 700 : 15000);
}

function drawSetup() {
  const box = $("setup"), open = setupOpen || !state.running;
  box.hidden = !open;
  $("talk").hidden = $("hint").hidden = open;
  $("show-setup").textContent = open && state.running ? "Back" : "Models";
  $("show-setup").hidden = open && !state.running;
  if (!open) { drawn = ""; return; }
  if (box.contains(document.activeElement) && box.dataset.asking) return;
  // Built again only when something changed: otherwise whoever uses the keyboard or a screen reader loses the place.
  const now = JSON.stringify([state.busy.what, state.busy.key, state.problem, trouble, state.running && [state.running.key, state.running.notes], state.busy.what ? 0 : state.models.map(m => [m.key, m.words, m.installed, m.begun, m.best, m.start, m.room])]);
  if (now === drawn && box.firstChild) { if (state.busy.what) showBusy(); return; }
  drawn = now;
  const c = state.computer, memory = `${Math.round(c.memory / 2 ** 30)} GB of memory`;
  box.replaceChildren(el("h2", state.running ? "Models" : "Which model should run here?"),
    el("p", `This computer: ${c.cpu}, ${memory}${c.graphics && c.graphics !== c.cpu ? ", " + c.graphics : ""}. Everything runs on this computer. Nothing you write leaves it.`));
  for (const words of new Set([trouble, state.problem])) if (words) box.append(el("p", words, "problem"));
  if (state.busy.what) { box.append(drawBusy()); return; }
  began = null;
  const order = m => (m.best ? 0 : m.start ? 1 : m.installed ? 2 : m.room === "tight" ? 4 : 3);
  const sorted = [...state.models].sort((a, b) => order(a) - order(b)), hopeless = m => m.room === "no" && !m.best && !m.installed;
  for (const m of sorted.filter(m => !hopeless(m))) box.append(drawModel(m));
  if (sorted.some(hopeless)) {
    const more = el("details");
    more.append(el("summary", `Too big for this computer (${sorted.filter(hopeless).length})`), ...sorted.filter(hopeless).map(drawModel));
    box.append(more);
  }
}

function drawBusy() {
  const card = el("div", null, "model"), stop = el("button", "Stop", "quiet"), bar = el("progress");
  began = { card, title: el("h3"), bar, small: el("p", null, "small") };
  bar.setAttribute("aria-label", "Download progress");
  stop.onclick = () => { stop.textContent = "Stopping\u2026"; call("/api/halt", {}).then(refresh); };
  card.append(began.title, bar, began.small, stop);
  showBusy();
  return card;
}

function showBusy() {                                    // the same card, only its numbers change
  const b = state.busy, now = Date.now(), loading = b.total > 1;
  if (began.title.textContent !== b.text) began.title.textContent = b.text;
  began.bar.hidden = began.small.hidden = !loading;
  if (!loading) return;
  if (began.at == null) { began.at = now; began.done = b.done; }
  const rate = (b.done - began.done) / Math.max(1, (now - began.at) / 1000), left = rate > 0 ? (b.total - b.done) / rate : 0;
  began.bar.max = b.total; began.bar.value = b.done;
  began.small.textContent = `${gb(b.done)} of ${gb(b.total)}` + (left > 0 && now - began.at > 4000 ? `, about ${left < 90 ? Math.ceil(left / 10) * 10 + " seconds" : Math.round(left / 60) + " minutes"} left` : "");
}

function drawModel(m) {
  const card = el("div", null, "model"), title = el("h3", m.name), live = state.running && state.running.key === m.key;
  if (live) title.append(el("span", "running", "tag"));
  else if (m.best) title.append(el("span", "best for this computer", "tag"));
  else if (m.start) title.append(el("span", "ready sooner", "tag"));
  const words = m.room === "no" && m.best ? "This computer has very little memory. This smallest model may still run, but slowly." : m.words[0].toUpperCase() + m.words.slice(1) + ".";
  card.append(title, el("p", words), el("p", `${m.installed ? "Downloaded" : "Download of " + gb(m.download) + (m.begun ? ` (${gb(m.begun)} of it are here already)` : "")}, licence ${m.licence}. Good for: ${m.for}.`, "small"));
  if (live) { for (const note of state.running.notes) card.append(el("p", note, "small")); return card; }
  const go = el("button", m.installed ? "Start" : "Download\u2026", m.best || m.installed ? "" : "quiet");
  const ends = running && state.running ? " This ends the answer that is being written." : "";
  go.onclick = m.installed ? () => { if (!ends || go.dataset.sure) act("/api/start", m.key); else { go.dataset.sure = 1; go.textContent = "Really start?" + ends; } } : () => ask(card, go, m);
  card.append(go);
  if (m.installed || m.begun) {
    const gone = el("button", m.installed ? "Delete the download" : "Delete what is here", "quiet");
    gone.onclick = () => { if (gone.dataset.sure) act("/api/remove", m.key); else { gone.dataset.sure = 1; gone.textContent = `Really delete ${gb(m.begun || m.download)}?`; } };
    card.append(" ", gone);
  }
  return card;
}

async function ask(card, go, m) {                       // say exactly what would be downloaded, then wait for the yes
  let plan;
  try { plan = await call("/api/to-fetch", { key: m.key }); } catch (e) { card.append(el("p", e.message, "problem")); return; }
  $("setup").dataset.asking = 1;
  const list = el("ul"), yes = el("button", `Yes, download ${gb(plan.total)}`), no = el("button", "Not now", "quiet");
  for (const f of plan.files) list.append(el("li", `${f.file}, ${gb(f.size)}, from ${f.from}`));
  const box = el("div");
  box.append(el("p", "This will be downloaded and checked against its known fingerprint:"), list, yes, " ", no);
  yes.onclick = () => { delete $("setup").dataset.asking; act("/api/get", m.key); };
  no.onclick = () => { delete $("setup").dataset.asking; $("setup").focus(); drawn = ""; drawSetup(); };
  go.replaceWith(box);
  yes.focus();
}

async function act(path, key) {
  $("setup").focus();                                    // the button that was pressed goes away: the next Tab leads to what stands there now
  setupOpen = true;
  delete $("setup").dataset.asking;                      // a question left open on another card must not hide what comes of this
  drawn = trouble = "";
  try { await call(path, { key }); } catch (e) { trouble = e.message; }
  await refresh();
  if (path !== "/api/remove" && !trouble) watch();
}

function watch() {                                       // when the model is up, go back to the conversation
  const id = setInterval(() => {
    if (state && !state.busy.what) { clearInterval(id); if (state.running && !state.problem) { setupOpen = false; drawSetup(); $("ask").hidden = false; $("message").focus(); } }
  }, 300);
}

// ------------------------------------------------------------------ showing text

function inline(node, text) {                            // `code`, **bold**, *italic*
  const pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|(?<![\w*])\*([^*\s][^*\n]*)\*(?![\w*])/g;
  let at = 0, m;
  while ((m = pattern.exec(text))) {
    node.append(text.slice(at, m.index));
    node.append(m[1] != null ? el("code", m[1]) : m[2] != null ? el("strong", m[2]) : el("em", m[3]));
    at = m.index + m[0].length;
  }
  node.append(text.slice(at));
  return node;
}

function table(head, rows, marked) {
  const t = el("table"), top = el("tr"), box = el("div", null, "wide");
  for (const h of head) top.append(inline(el("th"), h));
  t.append(top);
  rows.forEach((row, i) => { const line = el("tr", null, marked && marked(row, i) ? "look" : ""); for (const c of row) line.append(inline(el("td"), c)); t.append(line); });
  box.append(t);
  return box;
}

// "1. April" is a day in many languages, and no first item of a list.
const MONTHS = new Set(["de", "da", "nb", "fi", "cs", "sk", "sl", "hr", "sr-Latn", "et", "lv", "is", "hu"].flatMap(language => Array.from({ length: 12 }, (_, i) =>
  new Intl.DateTimeFormat(language, { day: "numeric", month: "long" }).formatToParts(new Date(2024, i, 1)).find(part => part.type === "month").value.toLowerCase())));
const isDay = text => MONTHS.has((text.match(/^[*_]*(\p{L}+)/u) || ["", ""])[1].toLowerCase());

function draw(text) {                                    // the common part of Markdown
  const out = document.createDocumentFragment(), lines = text.split("\n");
  const cells = line => line.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    let m;
    if ((m = line.match(/^\s*```(.*)$/))) {
      const body = [];
      for (i++; i < lines.length && !/^\s*```\s*$/.test(lines[i]); i++) body.push(lines[i]);
      i++;
      const pre = el("pre"); pre.append(el("code", body.join("\n"))); out.append(pre);
    } else if (/^\s*\|.*\|/.test(line) && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1] || "")) {
      const head = cells(line), rows = [];
      for (i += 2; i < lines.length && /^\s*\|/.test(lines[i]); i++) rows.push(cells(lines[i]));
      out.append(table(head, rows));
    } else if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      out.append(inline(el("h" + m[1].length), m[2])); i++;
    } else if (/^\s*([-*_]\s*){3,}$/.test(line)) {
      out.append(el("hr")); i++;
    } else if (/^\s*([-*\u2022]|\d{1,3}[.)])\s+/.test(line)) {
      const numbered = /^\s*\d/.test(line), list = el(numbered ? "ol" : "ul"), numbers = [];
      let days = false;
      for (; i < lines.length && (m = lines[i].match(/^\s*([-*\u2022]|\d{1,3}[.)])\s+(.*)/)) && /\d/.test(m[1]) === numbered; i++) { list.append(inline(el("li"), m[2])); numbers.push(parseInt(m[1], 10)); days = days || isDay(m[2]); }
      // "2, 5, 9" are the numbers of items and "15., 1., 30." days: they stay as they are. Only "1. 1. 1." means: count.
      if (numbered && (days || numbers.some(n => n !== 1))) numbers.forEach((n, k) => { list.children[k].value = n; });
      out.append(list);
    } else if (/^>\s?/.test(line)) {
      const body = [];
      for (; i < lines.length && /^>\s?/.test(lines[i]); i++) body.push(lines[i].replace(/^>\s?/, ""));
      out.append(inline(el("blockquote"), body.join("\n")));
    } else if (!line.trim()) { i++; } else {
      const body = [];
      do { body.push(lines[i++]); } while (i < lines.length && lines[i].trim() && !/^\s*(```|\||#{1,4}\s|>\s?|[-*\u2022]\s|\d{1,3}[.)]\s)/.test(lines[i]));
      out.append(inline(el("p"), body.join("\n")));
    }
  }
  return out;
}

const LABEL = { agreed: "= Two ways agree", quoted: "\u201d From your text", partly: "\u25d0 Partly checked", none: "\u25cb Not checked", open: "! Please look" };

function drawAnswer(turn, a) {
  const place = turn.reply;
  place.replaceChildren(draw(a.text));
  const check = el("div", null, "check " + a.label.kind);
  check.append(el("b", LABEL[a.label.kind] || LABEL.none), el("span", `${a.label.text} ${a.seconds < 10 ? a.seconds.toFixed(1) : Math.round(a.seconds)} seconds, ${a.calls} request${a.calls === 1 ? "" : "s"} to the model.`));
  place.append(check);
  for (const d of a.details) {
    const box = el("details");
    if (d.kind === "table") {
      box.append(el("summary", `The table (${d.rows.length} items)`), table(d.columns, d.rows, row => row[0] in d.trouble));
      const save = el("button", "Save as CSV", "quiet"); save.onclick = () => saveTable(d); box.append(save);
    } else if (d.kind === "program") {
      const pre = el("pre"); pre.append(el("code", d.program)); box.append(el("summary", "The program and its result"), pre, el("p", "Result: " + d.result));
    } else if (d.kind === "steps") { box.append(el("summary", "How it was worked out"), draw(d.text)); }
    else if (d.kind === "quotes") {
      box.append(el("summary", `The passages (${d.quotes.length})`));
      for (const q of d.quotes) { const b = el("blockquote"); if (q.where) b.append(el("p", q.where, "small")); b.append(q.text); box.append(b); }
      if (d.dropped) box.append(el("p", `${d.dropped} quote${d.dropped === 1 ? "" : "s"} did not stand in the text and ${d.dropped === 1 ? "was" : "were"} dropped.`, "small"));
    } else if (d.kind === "notes") { box.append(el("summary", `The notes (${d.notes.length})`), draw(d.notes.join("\n"))); }
    place.append(box);
  }
  const copy = el("button", "Copy", "quiet"), row = el("p", null, "row");
  copy.onclick = () => navigator.clipboard.writeText(a.text).then(() => { copy.textContent = "Copied"; });
  row.append(...offers(turn, a.offers), copy);
  place.append(row);
}

function offers(turn, list) {                            // each button sends the same request once more, a little changed
  return list.map(o => { const b = el("button", o.words, "quiet offer"); b.onclick = () => go(turn, o.send); return b; });
}

function saveTable(d) {
  // A cell that begins like a formula gets a ' so that no spreadsheet program runs it. Where people write 1,5
  // their spreadsheet program expects semicolons between the cells.
  const between = (1.5).toLocaleString().includes(",") ? ";" : ",";
  const cell = (c, raw) => {
    if (typeof raw === "number") { const n = String(+raw.toPrecision(15)); return between === ";" ? n.replace(".", ",") : n; }
    const t = /^[=+@\t\r].|^-(?![\d.,]+$)./.test(c) ? "'" + c : c;
    return /[",;\n]/.test(t) ? '"' + t.replaceAll('"', '""') + '"' : t;
  };
  const rows = d.rows.map((r, i) => r.map((c, k) => cell(c, (d.data[i] || {})[d.columns[k]])));
  const text = "\ufeff" + [d.columns.map(c => cell(c)), ...rows].map(r => r.join(between)).join("\r\n");
  const link = el("a"); link.href = URL.createObjectURL(new Blob([text], { type: "text/csv" })); link.download = "table.csv"; link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}

// ------------------------------------------------------------------ asking

const time = s => s < 55 ? `${Math.max(5, Math.ceil(s / 10) * 10)} seconds` : s < 90 ? "1 minute" : `${Math.round(s / 60)} minutes`;

function past(before) {                                  // the conversation up to this turn, every file at its message
  const out = [];
  for (const t of turns) {
    if (t === before) break;
    if (t.text != null) out.push({ role: "user", content: t.message, files: t.files }, { role: "assistant", content: t.text, table: t.table });
    else if (t.files.length && !t.refused) out.push({ role: "user", content: "", files: t.files });      // no answer came, but the files are still there
  }
  return out;
}

function tooMuch(files, before) {                        // the files of the whole conversation travel with every message
  const size = f => f.data != null ? f.data.length * 0.75 : f.text.length, all = [...files, ...before];
  if (all.reduce((n, f) => n + size(f), 0) <= 70e6) return "";
  return `This is too much at once: ${all.map(f => `${f.name} (${gb(size(f))})`).join(", ")}. The limit is about 70 MB of files.` +
    (before.length ? " Files of earlier messages count, too. A new conversation begins without them." : "");
}

function send(message) {
  for (const b of document.querySelectorAll(".offer")) b.remove();       // they belong to the message before
  const open = turns[turns.length - 1];
  if (open && open.asked) open.reply.replaceChildren(el("p", "Not started.", "small"));
  const turn = { message, files: waiting, mode: $("mode").value, box: el("div", null, "turn"), reply: el("div", null, "reply"), text: null };
  const said = el("div", null, "said");
  if (turn.files.length) said.append(el("p", "Attached: " + turn.files.map(f => f.name).join(", "), "small"));
  said.append(message);
  turn.box.append(said, turn.reply);
  waiting = []; drawFiles();
  turns.push(turn);
  $("hint").textContent = "";
  $("talk").append(turn.box);
  turn.box.scrollIntoView({ block: "start", behavior: "smooth" });
  go(turn);
}

function back(turn) {                                    // the message goes back to where it was written
  turns.splice(turns.indexOf(turn), 1); turn.box.remove();
  if (!$("message").value) $("message").value = turn.message;
  waiting = [...turn.files, ...waiting]; drawFiles(); $("message").focus();
}

async function go(turn, more = {}) {                     // run a request; `more` is what a button adds to it
  if (running) return;
  turn.asked = false;
  const me = running = { id: Math.random().toString(36).slice(2), link: new AbortController(), stopping: false, waiting: false };
  const doing = el("p", "Reading\u2026", "doing"), clock = el("p", "", "small"), bar = el("progress"), live = el("div", null, "reply");
  bar.hidden = true; bar.setAttribute("aria-label", "Progress"); doing.setAttribute("role", "status");
  const before = [...turn.reply.childNodes];             // an earlier answer stays until there is a better one
  turn.reply.replaceChildren(doing, bar, clock, live);
  $("send").textContent = "Stop";
  const began = Date.now(), rows = new Map();
  let text = more.so_far || "", due = false, end = null, about = 0, first = null, left = null;
  const show = () => { due = false; if (!end) live.replaceChildren(draw(text)); };
  const tick = setInterval(() => {
    const s = (Date.now() - began) / 1000;
    if (first && first.now > first.done && s > 8) left = (Date.now() - first.at) / 1000 / (first.now - first.done) * (first.of - first.now) - (Date.now() - first.last) / 1000;
    else if (about) left = about - s;
    clock.textContent = s < 8 ? "" : left != null && left >= 15 ? `About ${time(left)} left` : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  }, 1000);
  const line = e => {                                    // a finished item of a list
    if (!rows.size) { live.replaceChildren(table(["", ...Object.keys(e.values)], [])); }
    const fresh = el("tr"), old = rows.get(e.item);
    for (const c of [e.item, ...Object.values(e.values)]) fresh.append(el("td", c));
    if (old) old.replaceWith(fresh); else live.querySelector("table").append(fresh);
    rows.set(e.item, fresh);
    const box = live.querySelector(".wide"); box.scrollTop = box.scrollHeight;
  };
  const hear = e => {
    me.waiting = e.type === "waiting";
    if (e.type === "text") { if (rows.size) { rows.clear(); live.replaceChildren(); } text += e.piece; doing.textContent = "Writing\u2026"; if (!due) { due = true; setTimeout(show, Math.max(120, text.length / 20)); } }
    else if (e.type === "reading") { if (!first && !text) doing.textContent = `Reading\u2026 ${e.piece}%`; }
    else if (e.type === "thinking") doing.textContent = "Thinking\u2026";
    else if (e.type === "waiting") doing.textContent = "Another request is still running. Yours is next.";
    else if (e.type === "time") about = (Date.now() - began) / 1000 + e.seconds;
    else if (e.type === "row") line(e);
    else if (e.type === "restart") { text = more.so_far || ""; rows.clear(); live.replaceChildren(); bar.hidden = true; first = null; doing.textContent = e.why; }
    else if (e.type === "recipe") { text = more.so_far || ""; doing.textContent = e.name === "direct" ? "Reading\u2026" : `${e.why[0].toUpperCase()}${e.why.slice(1)}\u2026`; }
    else if (e.type === "progress") {
      if (!first || first.title !== e.title) first = { title: e.title, done: e.done, at: Date.now() };
      if (first.now !== e.done) first.last = Date.now();
      first.now = e.done; first.of = e.of;
      doing.textContent = `${e.title} (${e.done} of ${e.of})\u2026`; bar.hidden = false; bar.max = e.of; bar.value = e.done;
    } else if (e.type === "answer" || e.type === "error" || e.type === "ask") end = e;
  };
  try {
    const history = past(turn), much = tooMuch(turn.files, history.flatMap(m => m.files || []));
    turn.refused = !!much;
    if (much) throw new Error(much);
    const answer = await fetch("/api/ask", { method: "POST", signal: me.link.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: turn.message, files: turn.files, history, mode: turn.mode, id: me.id, ...more }) });
    turn.refused = answer.status >= 400 && answer.status < 500;        // a file that cannot be read, or too much at once
    if (!answer.ok) throw new Error(((await answer.json().catch(() => ({}))).error || {}).message || "The program did not answer.");
    const reader = answer.body.getReader(), decoder = new TextDecoder();
    let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      rest += decoder.decode(value, { stream: true });
      const parts = rest.split("\n\n"); rest = parts.pop();
      for (const p of parts) if (p.startsWith("data: ")) hear(JSON.parse(p.slice(6)));
    }
    if (!end) throw new Error("The answer broke off.");
  } catch (e) {
    end = { type: "error", text: e.name === "AbortError" ? "Stopped." : e instanceof TypeError ? "The connection to the program broke off." : e.message };
  }
  clearInterval(tick);
  running = null;
  $("send").textContent = "Send"; $("send").disabled = false;
  if (!turn.box.isConnected) return;                     // a new conversation was begun meanwhile
  if (end.type === "answer") {
    turn.text = end.answer.text;
    turn.table = (end.answer.details.find(d => d.kind === "table" && d.whole) || {}).data;     // the next question need not read the items again
    drawAnswer(turn, end.answer);
    // What was checked has to be seen, unless the answer is so long that its beginning would be out of sight.
    if (turn.reply.offsetHeight < 1.5 * document.querySelector("main").clientHeight) turn.reply.lastChild.scrollIntoView({ block: "nearest", behavior: "smooth" });
  } else if (end.type === "ask") {
    const no = el("button", "Not now", "quiet"), box = el("div", null, "model"), row = el("p", null, "row");
    no.onclick = () => back(turn);
    row.append(...offers(turn, end.offers), no);
    row.firstChild.classList.remove("quiet");
    box.append(el("p", `${end.what}: this will take about ${end.time} on this computer. You can stop at any time and keep what is finished.`), row);
    turn.reply.replaceChildren(box);
    turn.asked = true;
    if (!$("message").value) row.firstChild.focus();     // who is writing already must not press Start with the next space
    return;
  } else {
    const again = el("button", turn.refused ? "Change the message" : "Try again", "quiet offer"), row = el("p", null, "row");
    again.onclick = () => turn.refused ? back(turn) : go(turn, more);
    row.append(again);
    if (before.length) turn.reply.replaceChildren(...before); else turn.reply.replaceChildren(...(rows.size ? live.childNodes : text ? [draw(text)] : []));
    turn.reply.append(el("p", me.stopping ? "Stopped before there was a result." : end.text, "problem"), row);
  }
  if ([document.body, $("send")].includes(document.activeElement)) $("message").focus();
}

function stop() {                                        // once: end now and keep what is finished; twice: end at any price
  const me = running;
  if (me.stopping || me.waiting) { me.link.abort(); return; }
  me.stopping = true;
  $("send").textContent = "Stopping\u2026";
  call("/api/finish", { id: me.id }).catch(() => me.link.abort());
  setTimeout(() => { if (running === me) me.link.abort(); }, 60000);
}

$("ask").onsubmit = e => {
  e.preventDefault();
  if (running) { stop(); return; }
  let message = $("message").value.trim();
  if (!message && waiting.length === 1 && waiting[0].text) { message = waiting[0].text.trim(); waiting = []; }      // only a paste: then that is the message
  if (!message) { if (waiting.length) $("message").placeholder = "What should be done with what you attached?"; $("message").focus(); return; }
  $("message").value = "";
  send(message);
};
$("message").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!running) $("ask").requestSubmit(); } };
$("message").onpaste = e => {                            // a long text is easier to handle beside the message than in it
  const text = e.clipboardData.getData("text/plain");
  if (text.length < 1500 && text.split("\n").length < 25) return;
  e.preventDefault();
  const count = waiting.filter(f => f.text).length + turns.reduce((n, t) => n + t.files.filter(f => f.text).length, 0);
  waiting.push({ name: count ? `Pasted text ${count + 1}` : "Pasted text", text });
  drawFiles();
};
$("show-setup").onclick = () => { setupOpen = !setupOpen; drawn = trouble = ""; delete $("setup").dataset.asking; refresh(); };
$("new").onclick = () => { if (running) running.link.abort(); turns.length = 0; waiting = []; drawFiles(); $("talk").replaceChildren(); $("message").focus(); };
window.onbeforeunload = e => { if (running) e.preventDefault(); };

function drawFiles() {
  $("files").replaceChildren(...waiting.map((f, i) => {
    const item = el("li"), off = el("button", "\u00d7"); off.type = "button"; off.setAttribute("aria-label", "Remove " + f.name);
    off.onclick = () => { waiting.splice(i, 1); drawFiles(); };
    if (f.text) {
      const back = el("button", `${f.name} (${f.text.split("\n").length} lines)`); back.type = "button"; back.title = "Put this text into the message instead";
      back.onclick = () => { waiting.splice(i, 1); drawFiles(); const m = $("message"); m.setRangeText(f.text, m.selectionStart, m.selectionEnd, "end"); m.focus(); };
      item.append(back);
    } else item.append(f.name);
    item.append(off);
    return item;
  }));
}

function add(list) {
  for (const file of list) {
    if (file.size > 50e6) { $("status").textContent = `${file.name} is too big. The limit is 50 MB.`; continue; }
    const reader = new FileReader();
    reader.onload = () => { waiting.push({ name: file.name, data: String(reader.result).split(",")[1] || "" }); drawFiles(); };
    reader.onerror = () => { $("status").textContent = `${file.name} could not be read.`; };
    reader.readAsDataURL(file);
  }
}
$("file").onchange = e => { add(e.target.files); e.target.value = ""; };
document.body.ondragover = e => e.preventDefault();
document.body.ondrop = e => { e.preventDefault(); if (e.dataTransfer.files.length) add(e.dataTransfer.files); };

refresh();
