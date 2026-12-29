"use strict";
// What a person sees and can do on the page. tests/test_page.py runs this with node: node tests/page_cases.js
const assert = require("assert").strict, { open } = require("./page_host");
const list = p => p.$("talk").querySelector("ol").children.map((li, i) => `${li.value || i + 1}. ${li.textContent}`);
const rows = n => Array.from({ length: n }, (_, i) => ({ type: "row", item: String(i + 1), values: { mood: "good" } }));

const cases = {
  async "numbers of items and days stay as they are"() {
    const p = await open();
    for (const [text, wanted] of [["Bad:\n2. Late\n5. Broken\n9. Cold", ["2. Late", "5. Broken", "9. Cold"]], ["15. März: 300\n1. April: 900", ["15. März: 300", "1. April: 900"]], ["1. April: 300\n1. **Mai**: 300\n1. Juni: 300", ["1. April: 300", "1. Mai: 300", "1. Juni: 300"]],
      ["1. dubna 2027", ["1. dubna 2027"]], ["1. a\n1. b\n1. c", ["1. a", "2. b", "3. c"]], ["3. c\n4. d", ["3. c", "4. d"]]]) {
      p.$("new").click();
      const r = await p.say("Which ones?");
      await r.tell(p.answer(text)); await r.end();
      assert.deepEqual(list(p), wanted);
    }
  },

  async "saved tables fit the spreadsheet program of the country"() {
    const table = { kind: "table", columns: ["item", "shop", "sum"], rows: [["1", "Lidl; Iași", "3.10"], ["2", "=HYPERLINK(1)", "-1234.50"], ["3", "-5", ""]], trouble: {}, whole: true,
      data: [{ item: "1", shop: "Lidl; Iași", sum: 3.1000000000000005 }, { item: "2", shop: "=HYPERLINK(1)", sum: -1234.5 }, { item: "3", shop: "-5", sum: null }] };
    for (const [comma, wanted] of [[true, '\ufeffitem;shop;sum\r\n1;"Lidl; Iași";3,1\r\n2;\'=HYPERLINK(1);-1234,5\r\n3;-5;'], [false, '\ufeffitem,shop,sum\r\n1,"Lidl; Iași",3.1\r\n2,\'=HYPERLINK(1),-1234.5\r\n3,-5,']]) {
      const p = await open({ comma }), r = await p.say("Sort them");
      await r.tell(p.answer("Done.", { details: [table] })); await r.end();
      p.button("Save as CSV").click();
      assert.deepEqual(p.saved, [wanted]);
      const next = await p.say("How many are good?");
      assert.deepEqual(next.sent.history[1].table, table.data, "the next question need not read the items again");
    }
  },

  async "Stop after Continue gives the first part back"() {
    const p = await open(), r = await p.say("Tell me a story");
    await r.tell(p.answer("Once upon a time", { offers: [{ words: "Continue", send: { so_far: "Once upon a time" } }] })); await r.end();
    p.button("Continue").click(); await p.settle();
    const more = p.asked[1];
    assert.equal(more.sent.so_far, "Once upon a time");
    p.$("ask").requestSubmit(); await p.settle();                      // Stop, once: end with what is there
    assert.deepEqual([p.calls[0], p.$("send").textContent, more.left], [["/api/finish", { id: more.sent.id }], "Stopping…", undefined]);
    p.$("ask").requestSubmit(); await p.settle();                      // twice: end at any price
    assert.equal(more.left, true);
    assert.match(p.text(), /Once upon a time.*Stopped before there was a result/s);
    const next = await p.say("How did it begin?");
    assert.equal(next.sent.history[1].content, "Once upon a time");
  },

  async "rows that were read stay when the program does not react to Stop"() {
    const p = await open(), r = await p.say("Sort them");
    await r.tell({ type: "progress", title: "Reading", done: 40, of: 50 }, ...rows(40));
    assert.equal(p.$("talk").querySelectorAll("tr").length, 41);
    p.$("ask").requestSubmit();
    await p.pass(50000);
    assert.equal(r.left, undefined, "putting much together takes a while");
    await p.pass(11000);
    assert.equal(r.left, true);
    assert.equal(p.$("talk").querySelectorAll("tr").length, 41);
    assert.match(p.text(), /Stopped before there was a result/);
  },

  async "a broken connection keeps what was written, and Try again asks the same"() {
    const p = await open(), r = await p.say("Hello", [["a.txt", "AAA"]]);
    await r.tell({ type: "text", piece: "Half an ans" });
    await r.breaks();
    assert.match(p.text(), /Half an ans.*The connection to the program broke off/s);
    p.button("Try again").click(); await p.settle();
    const { id: a, ...first } = r.sent, { id: b, ...second } = p.asked[1].sent;
    assert.deepEqual(second, first);
  },

  async "files of a message without an answer are not lost"() {
    const p = await open(), file = [["contract.txt", "The deposit is 900 euro"]], data = [{ name: "contract.txt", data: Buffer.from("The deposit is 900 euro").toString("base64") }];
    let r = await p.say("Is it high?", file);
    assert.deepEqual(r.sent.files, data);
    await r.tell({ type: "error", text: "The model stopped answering." }); await r.end();
    r = await p.say("What does my file say?");
    assert.deepEqual([r.sent.files, r.sent.history], [[], [{ role: "user", content: "", files: data }]]);
    await r.tell({ type: "ask", what: "90 items", time: "15 minutes", offers: [{ words: "Start (about 15 minutes)", send: { allowed: true } }] }); await r.end();
    r = await p.say("Something smaller then");
    assert.match(p.text(), /Not started/);
    assert.equal(p.button("Start (about"), undefined);
    assert.deepEqual(r.sent.history, [{ role: "user", content: "", files: data }]);
  },

  async "a file that is refused does not stand in the way of later questions"() {
    const p = await open(), photo = [["photo.png", "x"]];
    p.refuse = [422, "photo.png: this is not a text file."];
    await p.say("What is on it?", photo);
    assert.match(p.text(), /photo\.png: this is not a text file/);
    p.refuse = null;
    const next = await p.say("What is the capital of France?");
    assert.deepEqual([next.sent.files, next.sent.history], [[], []]);
    await next.tell(p.answer("Paris")); await next.end();
    p.$("new").click(); p.refuse = [413, "This is too much at once."];
    await p.say("And this?", photo);
    p.button("Change the message").click();
    assert.deepEqual([p.$("message").value, p.$("files").textContent, p.text()], ["And this?", "photo.png×", ""]);
  },

  async "Not now gives the message and its files back"() {
    const p = await open(), r = await p.say("Sort them", [["a.txt", "AAA"]]);
    await r.tell({ type: "ask", what: "90 items", time: "15 minutes", offers: [{ words: "Start (about 15 minutes)", send: { allowed: true } }] }); await r.end();
    assert.equal(p.focus.textContent, "Start (about 15 minutes)");
    p.button("Not now").click();
    assert.deepEqual([p.$("message").value, p.$("files").textContent, p.text()], ["Sort them", "a.txt×", ""]);
    const again = await p.say("Sort them");
    assert.equal(again.sent.files.length, 1);
    await again.tell({ type: "ask", what: "90 items", time: "15 minutes", offers: [{ words: "Start (about 15 minutes)", send: { allowed: true } }] }); await again.end();
    p.button("Start (about").click(); await p.settle();
    assert.equal(p.asked[2].sent.allowed, true);
  },

  async "a question does not catch the space bar of somebody who writes"() {
    const p = await open(), r = await p.say("Sort them");
    p.$("message").focus(); p.$("message").value = "In the mean";
    await r.tell({ type: "ask", what: "90 items", time: "15 minutes", offers: [{ words: "Start (about 15 minutes)", send: { allowed: true } }] }); await r.end();
    assert.equal(p.focus, p.$("message"));
  },

  async "Stop can be reached with the keyboard while something is loading"() {
    const p = await open({ state: { running: null, busy: { what: "download", key: "small", text: "Downloading Small", done: 1e6, total: 1e9 } } }), stop = p.button("Stop");
    stop.focus();
    for (let i = 2; i < 6; i++) { p.state.busy = { ...p.state.busy, done: i * 1e8 }; await p.pass(700); }
    assert.deepEqual([p.focus, p.button("Stop")], [stop, stop], "the same button, not a new one");
    assert.match(p.text(p.$("setup")), /500 MB of 1\.0 GB/);
    stop.click(); await p.settle();
    assert.deepEqual([p.calls[0][0], stop.textContent], ["/api/halt", "Stopping…"]);
  },

  async "the list of models keeps the place of the keyboard"() {
    const p = await open();
    p.$("show-setup").click(); await p.settle();
    const start = p.button("Start"); start.focus();
    await p.pass(46000);
    assert.equal(p.focus, start);
    p.state.models = [{ ...p.MODEL, words: "slow" }, p.state.models[1]]; await p.pass(16000);
    assert.notEqual(p.button("Start"), start, "something changed");
  },

  async "a download is told exactly and asked about"() {
    const p = await open({ state: { running: null } });
    p.state.models = [{ ...p.MODEL, installed: false }]; p.replies = { "/api/to-fetch": { files: [{ file: "engine.zip", size: 2e7, from: "github.com" }, { file: "small.gguf", size: 1e9, from: "huggingface.co" }], total: 1.02e9 } };
    await p.pass(16000);
    p.button("Download").click(); await p.settle();
    assert.deepEqual(p.calls, [["/api/to-fetch", { key: "small" }]], "nothing was fetched yet");
    assert.match(p.text(p.$("setup")), /engine\.zip, 20 MB, from github\.com.*small\.gguf, 1\.0 GB, from huggingface\.co/s);
    await p.pass(16000);
    p.button("Yes, download 1.0 GB").click(); await p.settle();
    assert.deepEqual(p.calls[1], ["/api/get", { key: "small" }]);
  },

  async "a download that was stopped is not lost, and can be deleted"() {
    const p = await open({ state: { running: null } });
    p.state.models = [{ ...p.MODEL, installed: false, download: 9e9, begun: 8.1e9 }];
    await p.pass(16000);
    assert.match(p.text(p.$("setup")), /Download of 9\.0 GB \(8\.1 GB of it are here already\)/);
    const gone = p.button("Delete what is here"); gone.click(); await p.settle();
    assert.deepEqual([p.calls, gone.textContent], [[], "Really delete 8.1 GB?"]);
    gone.click(); await p.settle();
    assert.deepEqual(p.calls, [["/api/remove", { key: "small" }]]);
  },

  async "a button that did not work says why, until the next one is pressed"() {
    const p = await open(), setup = () => p.text(p.$("setup"));
    p.$("show-setup").click(); await p.settle();
    p.no = "Another program may be using the file.";
    for (const [words, path] of [["Delete the download", "/api/remove"], ["Start", "/api/start"]]) {
      p.button(words).click(); await p.settle();
      if (path === "/api/remove") { assert.doesNotMatch(setup(), /Another program/); p.button("Really delete").click(); await p.settle(); }
      assert.equal(p.calls[p.calls.length - 1][0], path);
      assert.match(setup(), /Another program may be using the file\./);
      await p.pass(20000);
      assert.match(setup(), /Another program may be using the file\./);
      assert.equal(p.$("setup").hidden, false, "the message is not put away");
    }
    p.no = null;
    p.button("Delete the download").click(); p.button("Really delete").click(); await p.settle();
    assert.doesNotMatch(setup(), /Another program/);
  },

  async "a question left open on another card does not hide why a button did not work"() {
    const p = await open({ state: { running: null } });
    p.state.models = [{ ...p.MODEL, installed: false }, { ...p.MODEL, key: "other", name: "Other" }];
    p.replies = { "/api/to-fetch": { files: [], total: 5 } };
    await p.pass(16000);
    p.button("Download").click(); await p.settle();
    p.no = "Something else is still running.";
    p.button("Start").click(); await p.settle();
    assert.match(p.text(p.$("setup")), /Something else is still running\./);
  },

  async "too many files at once are told before anything is sent"() {
    const p = await open(), big = name => [name, Buffer.alloc(4e7)];
    await p.say("Compare them", [big("a.pdf"), big("b.pdf")]);
    assert.equal(p.asked.length, 0);
    assert.match(p.text(), /This is too much at once: a\.pdf \(40 MB\), b\.pdf \(40 MB\)\. The limit is about 70 MB of files\.(?! Files)/);
    p.button("Change the message").click();
    p.$("files").querySelectorAll("button")[1].click();
    const r = await p.say("Read it");
    assert.deepEqual(r.sent.files.map(f => f.name), ["a.pdf"]);
    await r.tell(p.answer("Done")); await r.end();
    await p.say("And this one?", [big("c.pdf")]);
    assert.equal(p.asked.length, 1);
    assert.match(p.text(), /c\.pdf \(40 MB\), a\.pdf \(40 MB\).*Files of earlier messages count, too/s);
    const next = await p.say("What did a.pdf say?");
    assert.deepEqual(next.sent.history.flatMap(m => (m.files || []).map(f => f.name)), ["a.pdf"], "the refused one does not stand in the way");
  },

  async "another model is not started in the middle of an answer by accident"() {
    const p = await open(), r = await p.say("Hello");
    p.$("show-setup").click(); await p.settle();
    const start = p.button("Start"); start.click(); await p.settle();
    assert.deepEqual([p.calls, start.textContent], [[], "Really start? This ends the answer that is being written."]);
    start.click(); await p.settle();
    assert.deepEqual(p.calls, [["/api/start", { key: "other" }]]);
    await r.end();
  },

  async "a text of a model is only text"() {
    const p = await open(), r = await p.say("Hello"), evil = '<img src=x onerror=alert(1)> **bold** `<b>` [x](javascript:alert(1))\n\n| <script>a</script> | b |\n|---|---|\n| <i>1</i> | 2 |';
    await r.tell(p.answer(evil, { label: { kind: "nonsense", text: "<u>x</u>" } })); await r.end();
    assert.match(p.text(), /<img src=x onerror=alert\(1\)> bold <b> \[x\]\(javascript:alert\(1\)\)<script>a<\/script>b<i>1<\/i>2/);
    assert.deepEqual([...new Set([...p.$("talk").all()].map(e => e.tagName))].filter(t => !["DIV", "P", "STRONG", "CODE", "TABLE", "TR", "TH", "TD", "B", "SPAN", "BUTTON"].includes(t)), []);
  },
};

(async () => {
  let bad = 0;
  for (const [name, work] of Object.entries(cases)) {
    try { await work(); console.log("ok    " + name); } catch (e) { bad++; console.log("WRONG " + name + "\n" + (e.stack || e)); }
  }
  process.exit(bad ? 1 : 0);
})();
