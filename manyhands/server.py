"""The local server: a page for people, and an OpenAI-style interface for other programs.

It listens on this computer only. Requests that a foreign web site makes through the browser are
refused, so no page on the internet can use the model or read answers.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import http.client
import json
import os
import queue
import re
import secrets
import select
import socket
import socketserver
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import fetch, fit
from .client import Cancel, EngineError, Stopped
from .engine import StartError
from .files import CannotRead, read_text
from .ready import Ready
from .recipes import Task, run, show
from .recipes.base import ROLE, shown
from .work import Answer, AskFirst, Job, Label, OutOfTime, spoken

PAGE = Path(__file__).with_name("page")
KINDS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
MOST_BODY = 96 * 1024 ** 2
MODES = ("auto", "quick", "careful", "think")
GOALS = ("", "find", "every", "summary", "skim", "rewrite")
API_SECONDS = 600                 # nobody can be asked there: work that must be split ends after this time with what it has
# Requests with one of these go to the engine unchanged: they want the bare model.
BARE = ("tools", "tool_choice", "response_format", "json_schema", "grammar", "logprobs", "n", "n_cmpl", "stop", "functions", "logit_bias")


class Refused(Exception):
    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code = code


class App:
    """What the page can do. One long piece of work (download, start) and one request run at a time."""

    def __init__(self, ready: Ready):
        self.ready = ready
        self.secret = secrets.token_hex(32)                  # only for this person's own next start, see Server.note
        self.turn = threading.Lock()
        self.busy: Dict[str, Any] = {}                       # {"what", "key", "text", "done", "total"} while working
        self.problem = ""
        self.jobs: Dict[str, Job] = {}                       # running requests by their number
        self.texts = Texts()
        self._gate = threading.Lock()
        self._stop: Callable[[], None] = lambda: None
        self._thread: Optional[threading.Thread] = None

    def finish(self, number: Any) -> None:
        """The person wants the result of this request now, as far as it is."""
        job = self.jobs.get(str(number))
        if job:
            job.finish()

    def state(self) -> Dict[str, Any]:
        ready, c = self.ready, self.ready.computer
        advice = fit.advise(c, list(ready.entries.values()), ready.measured(), ready.missing())
        models = [{**fit.to_dict(f), "installed": ready.installed(f.entry), "begun": ready.begun(f.entry), "best": f is advice.best, "start": f is advice.start} for f in advice.all]
        gpu = c.best_gpu
        out: Dict[str, Any] = {
            "computer": {"system": c.system, "cpu": c.cpu, "cores": c.cores, "memory": c.memory, "available": c.available, "disk_free": c.disk_free,
                         "graphics": gpu.name if gpu else "", "notes": c.notes},
            "models": models, "busy": self.busy, "problem": self.problem or ready.no_engine(), "running": None}
        entry, speed = ready.entry, ready.speed
        if entry and not ready.client and not self.busy and not self.problem:
            out["problem"] = f"{ready.ending()} Start it again: your conversation is still here."
        if ready.client and entry and speed:
            out["running"] = {"key": entry.key, "name": entry.name, "read": round(speed.read, 1), "write": round(speed.write, 1), "can_think": entry.can_think,
                              "graphics": bool(ready.engine and ready.engine.settings and ready.engine.settings.graphics), "notes": ready.hints,
                              "slow": speed.write < 8}
        return out

    def entry(self, key: Any) -> fit.Entry:
        if key not in self.ready.entries:
            raise Refused(404, "There is no such model.")
        return self.ready.entries[key]

    def to_fetch(self, key: str) -> Dict[str, Any]:
        files = [{"file": f, "size": s, "from": urllib.parse.urlsplit(u).hostname, "url": u} for f, s, u in self.ready.to_fetch(self.entry(key))]
        return {"files": files, "total": sum(f["size"] for f in files)}

    def get(self, key: str) -> None:
        """The person pressed the download button of this model."""
        entry, stop = self.entry(key), threading.Event()

        def work() -> None:
            self.busy = {"what": "download", "key": key, "text": f"Downloading {entry.name}", "done": 0, "total": 1}

            def progress(done: int, total: int) -> None:
                self.busy.update(done=done, total=total)
            self.ready.fetch(entry, progress, stop)
            self._start(entry, Cancel())
        self._begin(work, stop.set)

    def start(self, key: str) -> None:
        entry, cancel = self.entry(key), Cancel()
        self._begin(lambda: self._start(entry, cancel), cancel.stop)

    def _start(self, entry: fit.Entry, cancel: Cancel) -> None:
        self._stop = cancel.stop
        self.busy = {"what": "start", "key": entry.key, "text": f"Starting {entry.name}"}
        self.ready.start(entry, lambda text: self.busy.update(text=text), cancel)

    def _begin(self, work: Callable[[], None], stop: Callable[[], None]) -> None:
        with self._gate:
            if self._thread and self._thread.is_alive():
                raise Refused(409, "Something else is still running. Wait for it or stop it first.")
            self.problem, self._stop = "", stop

            def go() -> None:
                try:
                    work()
                except (fetch.Cancelled, Stopped):
                    self.problem = ""
                except Exception as problem:                 # noqa: BLE001 - whatever it was, the page must say so
                    self.problem = str(problem) or type(problem).__name__
                finally:
                    self.busy = {}
            self._thread = threading.Thread(target=go, daemon=True)
            self._thread.start()

    def halt(self) -> None:
        self._stop()

    def remove(self, key: str) -> int:
        if self.busy:
            raise Refused(409, "Something else is still running. Wait for it or stop it first.")
        try:
            return self.ready.remove(self.entry(key))
        except OSError:                                      # Windows does not delete what is open somewhere
            raise Refused(409, "This could not be deleted. Another program may be using the file. Try again in a moment.") from None

    def close(self) -> None:
        self.halt()
        if self._thread:
            self._thread.join(30)
        self.ready.stop()


def for_a_person(answer: Answer) -> Answer:
    """For a person: nobody should look at an empty page. For another program an empty reply can be the right one."""
    if not answer.text.strip():
        answer.text = "The model gave an empty reply. Try to ask it differently."
    return answer


def answer_dict(answer: Answer) -> Dict[str, Any]:
    details = []
    for part in answer.details:
        part = dict(part)
        if part["kind"] == "table":
            rows = part["rows"]
            part = {"kind": "table", "columns": list(rows[0]) if rows else [], "rows": [[show(v) if v is not None else "" for v in r.values()] for r in rows], "trouble": part["trouble"], "whole": part["whole"],
                    "data": [{k: v if v is None or isinstance(v, (str, int, float)) else show(v) for k, v in r.items()} for r in rows]}
        elif "result" in part:
            part["result"] = show(part["result"])
        details.append(part)
    return {**{k: v for k, v in asdict(answer).items() if k not in ("details", "offers")}, "details": details, "offers": [o.to_dict() for o in answer.offers]}


class Texts:
    """The text of each file, read once: the page sends the files of a conversation with every message."""

    def __init__(self) -> None:
        self.known: Dict[Tuple[str, str], str] = {}

    def of(self, items: Any) -> List[Tuple[str, str]]:
        out = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                raise Refused(400, "This request is not understood.")
            name = re.sub(r"\s+", " ", str(item.get("name") or "file"))[:120].replace('"', "'").replace("<", "(").replace(">", ")")
            out.append((name, item["text"] if isinstance(item.get("text"), str) else self._read(name, item.get("data") or "")))
        return out

    def _read(self, name: str, data: Any) -> str:
        key = (name, hashlib.sha256(str(data).encode("utf-8", "replace")).hexdigest())
        if key not in self.known:
            try:
                raw = base64.b64decode(data, validate=True)
            except (binascii.Error, TypeError, ValueError):
                raise Refused(400, f"{name} did not arrive in one piece.") from None
            try:
                text = read_text(name, raw)
            except CannotRead as problem:
                words = str(problem)
                raise Refused(422, words if words.startswith(name) else f"{name}: {words}") from None
            except Exception:                                # noqa: BLE001 - with a 500 the page would keep the file and send it again with every message
                raise Refused(422, f"{name}: this file could not be read.") from None
            while len(self.known) >= 40 or self.known and sum(map(len, self.known.values())) + len(text) > 60_000_000:
                del self.known[next(iter(self.known))]
            self.known[key] = text
        return self.known[key]


def task_from(body: Dict[str, Any], texts: Texts) -> Task:
    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        raise Refused(400, "The message is empty.")
    past = [m for m in body.get("history") or [] if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
    # A message that never got an answer comes empty, only with its files: what was attached stays attached.
    files, history, at, table, table_at = texts.of(body.get("files")), [], 0, [], 0
    # The newest files are what the messages are about. Older ones stay in the conversation, where they came in.
    newest = len(past) if files else max((i for i, m in enumerate(past) if m.get("files")), default=-1)
    for i, m in enumerate(past):
        if i == newest:
            files, at = texts.of(m["files"]), len(history)
        elif m.get("files"):
            history += shown(texts.of(m["files"]))
        if i > newest and m["role"] == "assistant" and isinstance(m.get("table"), list):       # it serves the questions after it, until something new is attached
            table, table_at = m["table"] if len(m["table"]) <= 50_000 else [], len(history)
        if m["content"].strip():
            history.append({"role": m["role"], "content": m["content"]})
    if newest == len(past):
        at = len(history)
    goal, first, so_far = body.get("goal") or "", body.get("first") or 0, body.get("so_far") or ""
    if goal not in GOALS or not isinstance(first, int) or first < 0 or not isinstance(so_far, str):
        raise Refused(400, "This request is not understood.")
    return Task(message, files, history, goal=goal, first=first, so_far=so_far, at=at, every_file=body.get("every_file") is True, table=table, table_at=table_at)


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version = "manyhands", "", "HTTP/1.1"
    timeout = 120
    unread = True                                            # there may be more of this request than was read
    app: App

    def log_message(self, *_: Any) -> None:
        pass                                                 # nobody's questions end up in a log

    # ------------------------------------------------------------------------------ safety

    def check(self, change: bool) -> None:
        """Is this request really meant for us? A foreign page can send requests, but not hide its name."""
        port = self.server.server_address[1]
        ours = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").lower() not in ours:
            raise Refused(403, "This address is not allowed.")
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() not in {f"http://{o}" for o in ours}:
            raise Refused(403, "Other web sites may not use this program.")
        if (self.headers.get("Sec-Fetch-Site") or "none") not in ("none", "same-origin"):
            raise Refused(403, "Other web sites may not use this program.")
        if change and (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise Refused(415, "Send JSON.")
        lengths = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") is not None or len(lengths) > 1 or not change and (lengths or ["0"])[0].strip() != "0":
            raise Refused(400, "This request is not understood.")
        self.unread = change

    def body(self) -> Dict[str, Any]:
        said = self.headers.get("Content-Length")
        if said is not None and not re.fullmatch("[0-9]+", said.strip()):
            raise Refused(400, "The length is not a number.")
        if said and len(said) > 15 or int(said or 0) > MOST_BODY:
            raise Refused(413, "This is too much at once. The limit is about 70 MB of files.")
        raw = self.rfile.read(int(said or 0))
        self.unread = said is None                           # without a length nobody knows whether more is coming
        try:
            data = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            raise Refused(400, "This is not valid JSON.") from None
        if not isinstance(data, dict):
            raise Refused(400, "This is not a JSON object.")
        return data

    # ----------------------------------------------------------------------------- answering

    def send(self, code: int, raw: bytes, kind: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.unread:
            self.send_header("Connection", "close")
        if kind.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
                                                        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def json(self, data: Any, code: int = 200) -> None:
        self.send(code, json.dumps(data, ensure_ascii=False).encode())

    def do(self, work: Callable[[], None]) -> None:
        self.unread = True
        try:
            self.answer(work)
        finally:
            if self.unread:
                self.hang_up()

    def hang_up(self) -> None:
        """The rest of a refused request would count as the next one, and a foreign page can write into it what it likes.
        It is thrown away for a moment, because many programs only look at the reply after they have sent everything."""
        self.close_connection, end = True, time.monotonic() + 1
        try:
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(0.5)
            while time.monotonic() < end and self.rfile.read1(65536):
                pass
        except OSError:
            pass

    def answer(self, work: Callable[[], None]) -> None:
        try:
            work()
        except (ConnectionError, TimeoutError, socket.timeout):      # Windows has its own kind for a page that was closed, Python 3.9 one for waiting too long
            self.close_connection = True
        except Refused as no:
            self.json({"error": {"message": str(no), "code": no.code}}, no.code)
        except (StartError, EngineError) as problem:
            self.json({"error": {"message": str(problem), "code": 503}}, 503)
        except Exception as problem:                         # noqa: BLE001 - one bad request must not end the program
            self.close_connection = True
            self.json({"error": {"message": f"Something went wrong here ({type(problem).__name__}).", "code": 500}}, 500)

    def do_GET(self) -> None:
        self.do(self.get)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self.do(self.post)

    def get(self) -> None:
        self.check(False)
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/state":
            return self.json(self.app.state())
        if path == "/v1/models":
            return self.json({"object": "list", "data": [{"id": i, "object": "model", "created": 0, "owned_by": "manyhands"}
                                                         for i in ("manyhands", "manyhands-careful", "manyhands-quick")]})
        file = {"/": "index.html", "/page.js": "page.js", "/page.css": "page.css"}.get(path)
        if file is None:
            raise Refused(404, "There is nothing here.")
        self.send(200, (PAGE / file).read_bytes(), KINDS[os.path.splitext(file)[1]])

    def post(self) -> None:
        self.check(True)
        path, body, app = urllib.parse.urlsplit(self.path).path, self.body(), self.app
        if path == "/api/ask":
            return self.ask(body)
        if path == "/v1/chat/completions":
            return self.completions(body)
        key = body.get("key")
        if path == "/api/who":
            return self.json({"proof": _proof(app.secret, self.server.server_address[1], body.get("number"))})
        if path == "/api/to-fetch":
            return self.json(app.to_fetch(key))
        if path == "/api/get":
            app.get(key)
        elif path == "/api/start":
            app.start(key)
        elif path == "/api/halt":
            app.halt()
        elif path == "/api/finish":
            app.finish(body.get("id"))
        elif path == "/api/remove":
            return self.json({"freed": app.remove(key)})
        else:
            raise Refused(404, "There is nothing here.")
        self.json({"ok": True})

    # ------------------------------------------------------------------------------- asking

    def work(self, task: Task, mode: str, tell: Callable[[Optional[Dict[str, Any]]], None], allowed: bool = True, number: str = "", asked_by_program: bool = False) -> None:
        """Run one request in its own thread and hand its events to `tell`, which gets None every second as a sign of life.

        `tell` fails when the other side has gone. Then the work stops at once: nobody computes for nobody.
        """
        app, events, cancel = self.app, queue.Queue(), Cancel()  # type: ignore[var-annotated]
        if not app.ready.client:
            raise StartError("No model is running yet.")

        def result() -> Answer:
            job = app.ready.job(events.put, cancel, API_SECONDS if asked_by_program else None, allowed=allowed and not asked_by_program)
            if number:
                app.jobs[number] = job
            try:
                return within(job, task, run(job, task, mode))
            except AskFirst as question:
                if not asked_by_program:
                    raise
                fits = job.tokens(task.full) + 900 < job.model.context
                job = app.ready.job(events.put, cancel, None if fits else API_SECONDS)
                answer = run(job, task, "quick" if fits else mode)
                if fits:
                    answer.label = Label(answer.label.kind, f"Not split into steps, because that would have taken about {spoken(question.seconds)}. {answer.label.text}")
                return within(job, task, answer)

        def go() -> None:
            if not app.turn.acquire(blocking=False):
                events.put({"type": "waiting"})
                while not app.turn.acquire(timeout=0.5):
                    if cancel.stopped:
                        return events.put({"type": "end"})
            try:
                events.put({"type": "answer", "answer": answer_dict(result() if asked_by_program else for_a_person(result()))})
            except Stopped:
                pass
            except AskFirst as question:
                events.put({"type": "ask", "what": question.what, "time": spoken(question.seconds),
                            "offers": [{"words": f"Start (about {spoken(question.seconds)})", "send": {"allowed": True}}] + [o.to_dict() for o in question.offers]})
            except (EngineError, StartError, OutOfTime) as problem:
                events.put({"type": "error", "text": str(problem)})
            except Exception as problem:                     # noqa: BLE001
                events.put({"type": "error", "text": f"Something went wrong here ({type(problem).__name__}: {problem})."})
            finally:
                app.jobs.pop(number, None)
                app.turn.release()
                events.put({"type": "end"})

        worker = threading.Thread(target=go, daemon=True)
        worker.start()
        try:
            while True:
                try:
                    event = events.get(timeout=1.0)
                except queue.Empty:
                    tell(None)
                    continue
                if event["type"] == "end":
                    return
                tell(event)
        finally:
            cancel.stop()
            worker.join(30)

    def stream(self) -> Callable[[Optional[Dict[str, Any]]], None]:
        """Begin a stream of events; returns the function that sends one."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()

        def send(event: Optional[Dict[str, Any]]) -> None:
            self.wfile.write(b": working\n\n" if event is None else b"data: " + json.dumps(event, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
        return send

    def ask(self, body: Dict[str, Any]) -> None:
        mode = body.get("mode") or "auto"
        if mode not in MODES:
            raise Refused(400, "There is no such mode.")
        task = task_from(body, self.app.texts)
        if not self.app.ready.client:
            raise StartError("No model is running yet.")
        self.work(task, mode, self.stream(), bool(body.get("allowed")), str(body.get("id") or "")[:40])

    # ----------------------------------------------------------------- for other programs

    def completions(self, body: Dict[str, Any]) -> None:
        messages, name = body.get("messages"), str(body.get("model") or "manyhands")
        if not isinstance(messages, list) or not messages:
            raise Refused(400, "messages is missing.")
        last = messages[-1] if isinstance(messages[-1], dict) else {}
        plain = all(isinstance(m, dict) and isinstance(m.get("content"), str) and m.get("role") in ("system", "developer", "user", "assistant") for m in messages)
        if name.endswith("quick") or not plain or last.get("role") != "user" or any(body.get(k) not in (None, [], 1) for k in BARE):
            return self.pass_on(body)
        role = "\n\n".join(m["content"] for m in messages if m["role"] in ("system", "developer"))
        history = [{"role": m["role"], "content": m["content"]} for m in messages[:-1] if m["role"] in ("user", "assistant")]
        most = body.get("max_completion_tokens") or body.get("max_tokens") or 0
        if not isinstance(most, int) or most < 0:
            raise Refused(400, "max_tokens is not a number of tokens.")
        task = Task(last["content"], [], history, role or ROLE, most=most)
        head = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": name}
        done: Dict[str, Any] = {}

        def keep(event: Optional[Dict[str, Any]]) -> None:
            if event and event["type"] in ("answer", "error"):
                done.update(event)

        def wait(event: Optional[Dict[str, Any]]) -> None:
            """Without a stream nothing is written until the end, where one would notice that nobody is there any more."""
            keep(event)
            if self.gone():
                raise ConnectionAbortedError()

        mode = "careful" if name.endswith("careful") else "auto"
        if not body.get("stream"):
            self.work(task, mode, wait, asked_by_program=True)
            if "answer" not in done:
                raise EngineError(done.get("text") or "stopped")
            answer = done["answer"]
            return self.json({**head, "object": "chat.completion", "choices": [{"index": 0, "finish_reason": _finish(answer), "message": {"role": "assistant", "content": answer["text"]}}],
                              "usage": _usage(answer), "manyhands": {k: answer[k] for k in ("recipe", "label", "details", "calls", "seconds")}})
        if not self.app.ready.client:
            raise StartError("No model is running yet.")
        send = self.stream()

        def tell(event: Optional[Dict[str, Any]]) -> None:
            keep(event)                                      # steps may be written twice, so only the finished answer is sent
            if event is None or event["type"] in ("progress", "recipe"):
                send(None)
        self.work(task, mode, tell, asked_by_program=True)
        if "answer" in done:
            answer, chunk = done["answer"], {**head, "object": "chat.completion.chunk"}
            send({**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", "content": answer["text"]}, "finish_reason": None}]})
            send({**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": _finish(answer)}], "usage": _usage(answer),
                  "manyhands": {k: answer[k] for k in ("recipe", "label", "calls", "seconds")}})
        else:
            send({"error": {"message": done.get("text") or "stopped", "code": 503}})
        self.wfile.write(b"data: [DONE]\n\n")

    def gone(self) -> bool:
        """Has the other side hung up? Nobody says so, one has to look."""
        try:
            return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
        except OSError:
            return True

    def pass_on(self, body: Dict[str, Any]) -> None:
        """Hand a request to the engine unchanged and its reply back, byte by byte."""
        client = self.app.ready.client
        if client is None:
            raise StartError("No model is running yet.")
        link = http.client.HTTPConnection(client.host, client.port, timeout=client.timeout)
        try:
            try:
                link.request("POST", "/v1/chat/completions", json.dumps({**body, "model": "local"}).encode(),
                             {"Content-Type": "application/json", "Authorization": f"Bearer {client.key}"})
                while not select.select([link.sock], [], [], 0.5)[0]:
                    if self.gone():                          # closing the link ends the engine's work
                        self.close_connection = True
                        return
                answer = link.getresponse()
            except (OSError, http.client.HTTPException):
                raise EngineError("the engine stopped answering", True) from None
            self.close_connection = True
            self.send_response(answer.status)
            self.send_header("Content-Type", answer.getheader("Content-Type") or "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                piece = answer.read1(65536)
                if not piece:
                    return
                self.wfile.write(piece)
                self.wfile.flush()
        except http.client.HTTPException:                    # in the middle of the reply: all that can be done is to break it off, too
            raise ConnectionAbortedError() from None
        finally:
            link.close()


def within(job: Job, task: Task, answer: Answer) -> Answer:
    """Keep to the length another program asked for. One plain pass did so while writing, steps do not count their words."""
    letters = job.letters(task.most)
    if task.most and answer.recipe != "direct" and len(answer.text) > letters:
        answer.text, answer.cut = answer.text[:letters], True
    return answer


def _finish(answer: Dict[str, Any]) -> str:
    return "length" if answer["cut"] else "stop"


def _usage(answer: Dict[str, Any]) -> Dict[str, int]:
    return {"prompt_tokens": answer["tokens_in"], "completion_tokens": answer["tokens_out"], "total_tokens": answer["tokens_in"] + answer["tokens_out"]}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"                    # on Windows this would let two programs share a port

    def server_bind(self) -> None:
        """Python would look up this computer's name in the network here. Nobody needs it, and on some Macs that took 35 seconds."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), int(self.server_address[1])

    @property
    def app(self) -> App:
        return self.RequestHandlerClass.app  # type: ignore[attr-defined]

    def note(self) -> None:
        """Write down for this person's next start where we are, in a file nobody else can read. When that fails, the next start just does not find us."""
        file = _noted(self.app.ready.home)
        fresh = file.with_name(file.name + ".new")
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            fresh.unlink(missing_ok=True)
            with open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
                json.dump({"port": self.server_address[1], "secret": self.app.secret}, out)
            os.replace(fresh, file)
        except OSError:
            pass

    def server_close(self) -> None:
        super().server_close()
        file = _noted(self.app.ready.home)
        try:
            if json.loads(file.read_text(encoding="utf-8"))["secret"] == self.app.secret:      # else a later start has written its own
                file.unlink()
        except (OSError, ValueError, LookupError, TypeError):
            pass

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A browser that ends also ends its waiting connections. That is no error to fill the window with."""
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class Running(Exception):
    """This person's Manyhands runs already."""

    def __init__(self, port: int):
        self.address = f"http://127.0.0.1:{port}/"
        super().__init__(f"Manyhands is already running at {self.address}")


def _noted(home: Path) -> Path:
    return home / "running.json"


def _proof(secret: str, port: int, number: Any) -> str:
    """Only who knows the secret can say this. The port is in it, so that nobody can pass on the reply of the real one."""
    return hmac.new(secret.encode(), f"{port} {number}".encode("utf-8", "replace"), hashlib.sha256).hexdigest()


def running(home: Path) -> Optional[Running]:
    """This person's Manyhands, when one runs already. Any account on this computer can listen on a port and claim to be it, so it has to prove it."""
    link = None
    try:
        noted, number = json.loads(_noted(home).read_text(encoding="utf-8")), secrets.token_hex(16)
        port, secret = int(noted["port"]), str(noted["secret"])
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        link.request("POST", "/api/who", json.dumps({"number": number}), {"Content-Type": "application/json"})
        said = str(json.loads(link.getresponse().read(1000))["proof"])
        return Running(port) if hmac.compare_digest(said.encode("utf-8", "replace"), _proof(secret, port, number).encode()) else None
    except (OSError, ValueError, LookupError, TypeError, OverflowError, http.client.HTTPException):
        return None
    finally:
        if link:
            link.close()


def serve(app: App, port: int = 7717) -> Server:
    """A server on this computer only. When the port is taken, the next free one is used. But when this person's own Manyhands
    runs already, one more would load the same model into memory a second time: then this ends with Running."""
    handler = type("OurHandler", (Handler,), {"app": app})
    first = running(app.ready.home) if port else None
    for number in list(range(port, port + 20)) + [0] if port else [0]:
        if first:
            raise first
        try:
            server = Server(("127.0.0.1", number), handler)
        except OSError:
            end = time.monotonic() + 1
            while number == port and not first and time.monotonic() < end:       # clicked twice: the other one may be about to write down where it is
                first = running(app.ready.home)
                time.sleep(0 if first else 0.05)
            continue
        server.note()
        return server
    raise StartError("no free network port was found")
