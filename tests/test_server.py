"""The local server from the outside: people, other programs, foreign web pages, and visitors who leave."""

import base64
import http.client
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import engine, ready, server  # noqa: E402
from tests.pace import SLOW  # noqa: E402
from manyhands.engine import Speed  # noqa: E402
from tests import fake_engine  # noqa: E402
from tests.test_fit import MAC_24  # noqa: E402
from tests.test_ready import CHIP, OLD_PC, SMALL  # noqa: E402


class Serving(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = tempfile.TemporaryDirectory()
        cls.home = Path(cls.box.name)
        program = fake_engine.program(cls.home)
        (cls.home / "models").mkdir()
        (cls.home / "models" / "small.gguf").write_bytes(b"12345")
        cls.patches = [mock.patch.dict(os.environ, {"MANYHANDS_ENGINE": str(program), "FAKE_DEVICES": CHIP}), mock.patch.object(ready, "look", lambda *a, **k: OLD_PC),
                       mock.patch.object(engine, "measure", lambda client, lanes=4, cancel=None: Speed(100, 10, 20, lanes))]
        for patch in cls.patches:
            patch.start()
        cls.us = ready.Ready(cls.home, OLD_PC)
        cls.us.entries["small"] = SMALL
        cls.app = server.App(cls.us)
        cls.web = server.serve(cls.app, 0)
        cls.port = cls.web.server_address[1]
        cls.thread = threading.Thread(target=cls.web.serve_forever, daemon=True)
        cls.thread.start()
        cls.us.start(SMALL)

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()
        cls.web.server_close()
        cls.app.close()
        cls.thread.join(5)
        for patch in cls.patches:
            patch.stop()
        cls.box.cleanup()

    def send(self, method, path, body=None, headers=None, raw=None):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(link.close)
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
        link.request(method, path, data, {**({"Content-Type": "application/json"} if data is not None else {}), **(headers or {})})
        answer = link.getresponse()
        return answer, answer.read()

    def events(self, raw):
        return [json.loads(line[6:]) for line in raw.split(b"\n\n") if line.startswith(b"data: ") and b"[DONE]" not in line]

    def engine_state(self):
        return self.us.client.call("GET", "/state")

    def test_the_start_asks_nobody_in_the_network(self):
        with mock.patch("socket.getfqdn", side_effect=AssertionError("looked up a name")):
            server.Server(("127.0.0.1", 0), server.BaseHTTPRequestHandler).socket.close()

    def test_a_second_start(self):
        """Clicked twice: the same model must not lie in memory twice. A port that somebody else has is no reason to stop."""
        for port in (self.port, self.port + 30):
            with self.assertRaises(server.Running) as first:
                server.serve(server.App(self.us), port)
            self.assertEqual(first.exception.address, f"http://127.0.0.1:{self.port}/")
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        web = server.serve(server.App(ready.Ready(Path(box.name), OLD_PC)), self.port)
        self.addCleanup(web.server_close)
        self.assertNotEqual(web.server_address[1], self.port)
        real = http.client.HTTPConnection
        with socket.socket() as silent, mock.patch.object(http.client, "HTTPConnection", lambda host, port, timeout: real(host, port, timeout=0.2)):
            silent.bind(("127.0.0.1", 0))
            silent.listen(1)
            home = Path(box.name) / "silent"
            home.mkdir()
            (home / "running.json").write_text(json.dumps({"port": silent.getsockname()[1], "secret": "x"}))
            web = server.serve(server.App(ready.Ready(home, OLD_PC)), silent.getsockname()[1])
            self.addCleanup(web.server_close)

    def test_nobody_else_can_pose_as_the_first_one(self):
        """Another account on this computer has the port, knows the folder and even asks the real one for its reply."""
        noted = self.home / "running.json"
        if os.name != "nt":
            self.assertEqual(noted.stat().st_mode & 0o777, 0o600)
        real = json.loads(noted.read_text())
        self.assertEqual(real["port"], self.port)
        self.assertNotIn(real["secret"], self.send("GET", "/api/state")[1].decode() + self.send("POST", "/api/who", {"number": "1"})[1].decode())
        self.assertNotIn("place", json.loads(self.send("GET", "/api/state")[1]))
        test, asked = self, []

        class Stranger(server.BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append(self.path)
                raw = test.send("POST", self.path, raw=self.rfile.read(int(self.headers["Content-Length"])))[1]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass
        stranger = fake_engine.Server(("127.0.0.1", 0), Stranger)
        threading.Thread(target=stranger.serve_forever, daemon=True).start()
        self.addCleanup(stranger.server_close)
        self.addCleanup(stranger.shutdown)
        with tempfile.TemporaryDirectory() as box:
            (Path(box) / "running.json").write_text(json.dumps({**real, "port": stranger.server_address[1]}))      # left behind by a crash
            self.assertIsNone(server.running(Path(box)))
            self.assertEqual(asked, ["/api/who"])
            for broken in ("", "[]", "{}", '{"port": 99999999, "secret": "x"}', '{"port": null, "secret": "x"}'):
                (Path(box) / "running.json").write_text(broken)
                self.assertIsNone(server.running(Path(box)), broken)
            web = server.serve(server.App(ready.Ready(Path(box), OLD_PC)), 0)
            self.assertEqual(json.loads((Path(box) / "running.json").read_text())["port"], web.server_address[1])
            web.server_close()
            self.assertFalse((Path(box) / "running.json").exists(), "nothing stays behind")

    def test_page(self):
        for path, kind in (("/", "text/html"), ("/page.js", "text/javascript"), ("/page.css", "text/css")):
            answer, raw = self.send("GET", path)
            self.assertEqual((answer.status, answer.getheader("Content-Type").split(";")[0]), (200, kind))
            self.assertGreater(len(raw), 500)
        policy = self.send("GET", "/")[0].getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("unsafe", policy)
        for path in ("/../server.py", "/page/../../keeper.py", "/..%2fserver.py", "/profile.json", "//etc/passwd"):
            self.assertEqual(self.send("GET", path)[0].status, 404, path)

    def test_state(self):
        data = json.loads(self.send("GET", "/api/state")[1])
        self.assertEqual(data["running"]["name"], "Small")
        self.assertEqual({m["key"]: m["installed"] for m in data["models"]}["small"], True)
        self.assertEqual(sum(m["best"] for m in data["models"]), 1)
        plan = json.loads(self.send("POST", "/api/to-fetch", {"key": "minicpm5-1b"})[1])
        self.assertEqual((len(plan["files"]), plan["files"][0]["from"], plan["total"]), (1, "huggingface.co", 688065920))
        self.assertEqual(self.send("POST", "/api/to-fetch", {"key": "nonsense"})[0].status, 404)

    def test_ask(self):
        answer, raw = self.send("POST", "/api/ask", {"message": "Hello SAY(good *day* <script>)", "mode": "auto"})
        self.assertEqual((answer.status, answer.getheader("Content-Type").split(";")[0]), (200, "text/event-stream"))
        events = self.events(raw)
        self.assertEqual(events[0]["type"], "recipe")
        self.assertEqual("".join(e["piece"] for e in events if e["type"] == "text"), "good *day* <script>")
        last = events[-1]
        self.assertEqual((last["type"], last["answer"]["text"], last["answer"]["label"]["kind"]), ("answer", "good *day* <script>", "none"))

    def test_files(self):
        file = {"name": 'my "note".txt', "data": base64.b64encode("SAY(din fi\u0219ier)".encode()).decode()}
        events = self.events(self.send("POST", "/api/ask", {"message": "What does it say?", "files": [file], "mode": "quick"})[1])
        self.assertTrue(events[-1]["answer"]["text"].startswith("din fi\u0219ier"))
        for bad, code in (({"name": "x.png", "data": base64.b64encode(b"\x89PNG\x00\x00").decode()}, 422), ({"name": "x.txt", "data": "%%%"}, 400)):
            answer, raw = self.send("POST", "/api/ask", {"message": "?", "files": [bad]})
            self.assertEqual(answer.status, code)
            self.assertIn("x.", json.loads(raw)["error"]["message"])

    def test_files_keep_their_place(self):
        """A file belongs to the message it came with. The newest one is what the next messages are about."""
        texts = server.Texts()

        def file(name, text):
            return {"name": name, "data": base64.b64encode(text.encode()).decode()}
        past = [{"role": "user", "content": "First", "files": [file("a.txt", "AAA")]}, {"role": "assistant", "content": "One."},
                {"role": "user", "content": "Second", "files": [file("b.txt", "BBB")]}, {"role": "assistant", "content": "Two."}]
        third = server.task_from({"message": "Third", "history": past}, texts)
        self.assertEqual((third.files, third.at), ([("b.txt", "BBB")], 4))
        fourth = server.task_from({"message": "Fourth", "files": [file("c.txt", "CCC")], "history": past}, texts)
        self.assertEqual((fourth.files, fourth.at), ([("c.txt", "CCC")], 8))
        self.assertEqual(third.ask()[:-1], fourth.before[:len(third.ask()) - 1], "nothing is read twice")
        self.assertEqual([m["role"] for m in fourth.ask()], ["system"] + ["user", "assistant"] * 4 + ["user"])
        rows = [{"item": "1", "mood": "good"}]
        past[1]["table"] = rows
        self.assertEqual(server.task_from({"message": "Third", "history": past}, texts).table, [], "it belongs to the older file")
        past[3]["table"] = rows
        self.assertEqual(server.task_from({"message": "Third", "history": past}, texts).table, rows)
        self.assertEqual(server.task_from({"message": "Fourth", "files": [file("c.txt", "CCC")], "history": past}, texts).table, [])
        with mock.patch.object(server, "read_text", side_effect=AssertionError("read again")):
            server.task_from({"message": "Fifth", "history": past}, texts)
        self.assertEqual(server.task_from({"message": "x", "files": [{"name": "Pasted text", "text": "a, b"}]}, texts).files, [("Pasted text", "a, b")])
        for bad in ([5], [{"name": "x.txt", "data": 7}], [{"name": "x.txt", "data": "\u0219"}]):
            with self.assertRaises(server.Refused):
                server.task_from({"message": "x", "files": bad}, texts)

    def test_bad_requests(self):
        for body, code in (({}, 400), ({"message": "  "}, 400), ({"message": 5}, 400), ({"message": "x", "mode": "magic"}, 400), ({"message": "x", "goal": "world peace"}, 400), ({"message": "x", "first": -1}, 400)):
            self.assertEqual(self.send("POST", "/api/ask", body)[0].status, code, body)
        self.assertEqual(self.send("POST", "/api/ask", raw=b"{broken")[0].status, 400)
        self.assertEqual(self.send("POST", "/api/ask", raw=b"[1]")[0].status, 400)
        self.assertEqual(self.send("POST", "/api/ask", raw=b"[" * 100000)[0].status, 400)
        self.assertEqual(self.send("POST", "/api/ask", raw=b"{}", headers={"Content-Length": str(10 ** 12)})[0].status, 413)
        self.assertEqual(self.send("POST", "/nothing", {})[0].status, 404)
        self.assertEqual(self.send("GET", "/api/state")[0].status, 200, "the server is still well")

    def test_foreign_pages_are_refused(self):
        body = {"message": "SAY(secret)"}
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": f"http://127.0.0.1:{self.port + 1}"}, {"Host": f"evil.example:{self.port}"},
                        {"Host": "127.0.0.1"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            for path in ("/api/ask", "/v1/chat/completions", "/api/remove"):
                answer, raw = self.send("POST", path, body, headers)
                self.assertEqual(answer.status, 403, (headers, path))
                self.assertNotIn(b"secret", raw)
            self.assertEqual(self.send("GET", "/api/state", headers=headers)[0].status, 403, headers)
        for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            self.assertEqual(self.send("POST", "/api/ask", raw=b'{"message":"x"}', headers={"Content-Type": kind})[0].status, 415)
        self.assertEqual(self.send("OPTIONS", "/api/ask")[0].status, 501)
        self.assertEqual(self.send("POST", "/api/ask", body, {"Origin": f"http://127.0.0.1:{self.port}"})[0].status, 200)
        self.assertEqual(self.send("POST", "/api/ask", body, {"Origin": f"http://localhost:{self.port}", "Host": f"localhost:{self.port}"})[0].status, 200)

    def raw(self, text):
        """Everything that comes back on one connection."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as link:
            link.sendall(text.encode())
            out = b""
            while True:
                piece = link.recv(65536)
                if not piece:
                    return out
                out += piece

    def test_a_refused_request_hides_no_second_one(self):
        """A foreign page chooses the text it sends, so that can be a whole request with all the right names."""
        host = f"Host: 127.0.0.1:{self.port}\r\n"
        inner = f"POST /api/get HTTP/1.1\r\n{host}Content-Type: application/json\r\nContent-Length: 15\r\n\r\n" + '{"key":"small"}'
        size, json_kind = f"Content-Length: {len(inner)}\r\n", "Content-Type: application/json\r\n"
        with mock.patch.object(self.app, "get") as get:
            for first, code in ((f"POST /api/ask HTTP/1.1\r\n{host}Origin: https://other.example\r\nSec-Fetch-Site: cross-site\r\nContent-Type: text/plain\r\n{size}", 403),
                                (f"POST /api/ask HTTP/1.1\r\n{host}Content-Type: text/plain\r\n{size}", 415), (f"POST /api/ask HTTP/1.1\r\n{host}{json_kind}Content-Length: x\r\n", 400),
                                (f"POST /api/ask HTTP/1.1\r\n{host}{json_kind}Content-Length: {10 ** 12}\r\n", 413), (f"POST /api/ask HTTP/1.1\r\n{host}{json_kind}Transfer-Encoding: chunked\r\n", 400),
                                (f"GET /api/state HTTP/1.1\r\n{host}{size}", 400), (f"HEAD / HTTP/1.1\r\n{host}{size}", 400),
                                (f"POST /api/ask HTTP/1.1\r\n{host}{json_kind}", 400), (f"POST /api/ask HTTP/1.1\r\n{host}{json_kind}Content-Length: +0\r\n", 400),
                                (f"POST /api/ask HTTP/1.1\r\n{host}{json_kind}Content-Length: 0\r\n{size}", 400), (f"GET / HTTP/1.1\r\n{host}Content-Length: 0\r\n{size}", 400)):
                said = self.raw(first + "\r\n" + inner)
                self.assertTrue(said.startswith(f"HTTP/1.1 {code} ".encode()), (first, said))
                self.assertEqual((said.count(b"HTTP/1.1 "), said.count(b"Connection: close")), (1, 1), first)
            get.assert_not_called()

    def test_a_request_that_was_read_keeps_the_connection(self):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(link.close)
        link.connect()
        first = link.sock
        for path, body, code in (("/nothing", {}, 404), ("/api/ask", {"message": ""}, 400), ("/api/to-fetch", {"key": "minicpm5-1b"}, 200)):
            link.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
            answer = link.getresponse()
            answer.read()
            self.assertEqual((answer.status, link.sock), (code, first))

    def test_a_request_that_stops_in_the_middle(self):
        """Nobody waits for a reply there. Python 3.9 has an error of its own for this."""
        with mock.patch.object(self.web.RequestHandlerClass, "timeout", 0.3):
            self.assertEqual(self.raw(f"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\nContent-Length: 50\r\n\r\n{{"), b"")

    def test_two_starts_at_the_same_moment(self):
        """The first one has the port, but has not yet written down where it is."""
        with tempfile.TemporaryDirectory() as box:
            us, note = ready.Ready(Path(box), OLD_PC), server.Server.note
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                port = free.getsockname()[1]
            bound = threading.Event()

            def late(web):
                bound.set()
                time.sleep(0.3)
                note(web)

            def first():
                web = server.serve(server.App(us), port)
                self.addCleanup(web.server_close)
                self.addCleanup(web.shutdown)
                web.serve_forever()
            with mock.patch.object(server.Server, "note", late):
                threading.Thread(target=first, daemon=True).start()
                self.assertTrue(bound.wait(10))
                with self.assertRaises(server.Running) as found:
                    server.serve(server.App(us), port)
            self.assertEqual(found.exception.address, f"http://127.0.0.1:{port}/")

    def test_long_work_is_asked_about(self):
        many = {"message": "Sort these reviews into good and bad.\n" + "\n".join(f"{i + 1}. review {'good' if i % 3 else 'bad'}" for i in range(90))}
        before = self.engine_state()["asked"]
        events = self.events(self.send("POST", "/api/ask", many)[1])
        self.assertEqual((events[-1]["type"], events[-1]["what"]), ("ask", "90 items, one at a time"))
        self.assertEqual([o["send"] for o in events[-1]["offers"]], [{"allowed": True}, {"first": 5, "allowed": True}])
        self.assertRegex(events[-1]["offers"][0]["words"], r"^Start \(about \d+ minutes\)$")
        self.assertEqual(self.engine_state()["asked"], before + 2, "only the short question whether the items can be done alone")
        self.assertEqual(self.events(self.send("POST", "/api/ask", {**many, "allowed": True})[1])[-1]["type"], "answer")
        data = json.loads(self.send("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": many["message"]}]})[1])
        self.assertEqual(data["manyhands"]["recipe"], "direct", "a program cannot be asked")
        self.assertIn("Not split into steps, because that would have taken about", data["manyhands"]["label"]["text"])

    def test_split_work_for_a_program_has_a_limit(self):
        """However wrong the estimate was: a program cannot press "Finish now"."""
        many = "Sort these reviews into good and bad.\n" + "\n".join(f"{i + 1}. This review number {i} says WAIT({0.2 * SLOW}) good" for i in range(14))
        with mock.patch.object(server, "API_SECONDS", 1.5 * SLOW):
            start = time.monotonic()
            data = json.loads(self.send("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": many}]})[1])
            self.assertLess(time.monotonic() - start, 4 * SLOW)
            self.assertEqual((data["manyhands"]["recipe"], data["manyhands"]["label"]["kind"]), ("each", "open"))
            self.assertRegex(data["manyhands"]["label"]["text"], r"Only \d+ of 14 items were done when the time was up")
            data = json.loads(self.send("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": f"Tell me something. WAIT({2.5 * SLOW})"}]})[1])
            self.assertEqual((data["manyhands"]["recipe"], data["choices"][0]["finish_reason"]), ("direct", "stop"), "one plain pass has no limit")

    def test_finish_keeps_the_answer_so_far(self):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(link.close)
        link.request("POST", "/api/ask", json.dumps({"message": "LONG(3000)", "mode": "quick", "id": "a7"}), {"Content-Type": "application/json"})
        answer = link.getresponse()
        first = b""
        while first.count(b'"type": "text"') < 3:            # until some words have arrived
            first += answer.read1(400)
        self.assertEqual(self.send("POST", "/api/finish", {"id": "nobody"})[0].status, 200)
        self.assertEqual(self.send("POST", "/api/finish", {"id": "a7"})[0].status, 200)
        last = self.events(first + answer.read())[-1]
        self.assertEqual((last["type"], last["answer"]["label"]["kind"]), ("answer", "open"))
        self.assertTrue(last["answer"]["text"].startswith("word0 word1"))
        self.assertEqual(self.app.jobs, {})

    def test_an_empty_reply(self):
        """A person is told; for another program nothing can be the right answer ("write nothing if there are no mistakes")."""
        last = self.events(self.send("POST", "/api/ask", {"message": "SAY()", "mode": "quick"})[1])[-1]
        self.assertIn("empty reply", last["answer"]["text"])
        data = json.loads(self.send("POST", "/v1/chat/completions", {"messages": [{"role": "system", "content": "Nothing if there are no mistakes."}, {"role": "user", "content": "SAY()"}]})[1])
        self.assertEqual(data["choices"][0]["message"]["content"], "")

    def test_an_answer_goes_on(self):
        last = self.events(self.send("POST", "/api/ask", {"message": "SAY(and the end)", "so_far": "Once upon a time "})[1])[-1]
        self.assertEqual(last["answer"]["text"], "Once upon a time and the end")

    def test_leaving_stops_the_work(self):
        before = self.engine_state()["dropped"]
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        link.request("POST", "/api/ask", json.dumps({"message": "LONG(3000)", "mode": "quick"}), {"Content-Type": "application/json"})
        answer = link.getresponse()
        first = b""
        while b'"type": "text"' not in first:                # before that the engine may not have been asked yet
            first += answer.read1(400)
        answer.close()
        link.close()
        end = time.monotonic() + 8
        while time.monotonic() < end and (self.engine_state()["running"] or self.engine_state()["dropped"] == before):
            time.sleep(0.05)
        self.assertEqual(self.engine_state()["running"], 0)
        self.assertGreater(self.engine_state()["dropped"], before)
        self.assertEqual(self.events(self.send("POST", "/api/ask", {"message": "SAY(next)", "mode": "quick"})[1])[-1]["answer"]["text"], "next")

    def test_one_after_the_other(self):
        results = []

        def go(word):
            results.append(self.events(self.send("POST", "/api/ask", {"message": f"WAIT(0.4) SAY({word})", "mode": "quick"})[1]))
        threads = [threading.Thread(target=go, args=(w,)) for w in ("one", "two", "three")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(r[-1]["answer"]["text"] for r in results), ["one", "three", "two"])
        self.assertEqual(sum(r[0]["type"] == "waiting" for r in results), 2)

    def test_other_programs(self):
        self.assertIn("manyhands", self.send("GET", "/v1/models")[1].decode())
        messages = [{"role": "system", "content": "Be kind."}, {"role": "user", "content": "SAY(hi there)"}]
        data = json.loads(self.send("POST", "/v1/chat/completions", {"model": "manyhands", "messages": messages})[1])
        self.assertEqual((data["choices"][0]["message"]["content"], data["manyhands"]["recipe"]), ("hi there", "direct"))
        self.assertGreater(data["usage"]["total_tokens"], 0)
        raw = self.send("POST", "/v1/chat/completions", {"model": "manyhands", "messages": messages, "stream": True})[1]
        self.assertTrue(raw.rstrip().endswith(b"data: [DONE]"))
        self.assertEqual("".join(e["choices"][0]["delta"].get("content", "") for e in self.events(raw)), "hi there")
        for extra in ({"model": "manyhands-quick"}, {"tools": [{"type": "function"}]}, {"response_format": {"type": "json_object"}}):
            answer, raw = self.send("POST", "/v1/chat/completions", {"messages": messages, "stream": True, **extra})
            self.assertEqual(answer.status, 200)
            self.assertIn(b"timings", raw, "this went to the engine unchanged")
        self.assertEqual(self.send("POST", "/v1/chat/completions", {"messages": []})[0].status, 400)
        answer, raw = self.send("POST", "/v1/chat/completions", {"model": "manyhands-quick", "messages": [{"role": "user", "content": "REFUSE"}]})
        self.assertEqual(answer.status, 400)
        self.assertIn(b"context size", raw)

    def test_what_other_programs_learn_about_the_end(self):
        def ask(**more):
            return json.loads(self.send("POST", "/v1/chat/completions", {"model": "manyhands", **more})[1])
        long = [{"role": "user", "content": "LONG(5000)"}]
        for name in ("max_tokens", "max_completion_tokens"):
            data = ask(messages=long, **{name: 40})
            self.assertEqual((data["choices"][0]["finish_reason"], data["usage"]["completion_tokens"]), ("length", 40), name)
        self.assertEqual(ask(messages=[{"role": "user", "content": "SAY(done)"}])["choices"][0]["finish_reason"], "stop")
        raw = self.send("POST", "/v1/chat/completions", {"messages": long, "max_tokens": 40, "stream": True})[1]
        self.assertEqual([e["choices"][0]["finish_reason"] for e in self.events(raw)], [None, "length"])
        for bad in ("many", -1):
            self.assertEqual(self.send("POST", "/v1/chat/completions", {"messages": long, "max_tokens": bad})[0].status, 400)

    def test_a_label_belongs_to_one_answer(self):
        """After one long list from another program, every later answer once carried its sentence."""
        many = "Sort these reviews into good and bad.\n" + "\n".join(f"{i + 1}. review {'good' if i % 3 else 'bad'}" for i in range(90))
        for _ in range(2):
            data = json.loads(self.send("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": many}]})[1])
            self.assertEqual(data["manyhands"]["label"]["text"].count("Not split into steps"), 1)
        last = self.events(self.send("POST", "/api/ask", {"message": "SAY(hello)"})[1])[-1]["answer"]
        self.assertEqual(last["label"]["text"], "Not checked: one answer from the model, as it is.")

    def test_a_browser_that_ends(self):
        """It cuts its waiting connections. That once filled the window with 23 lines of alarm, on Windows after every closed page."""
        with mock.patch("sys.stderr", io.StringIO()) as window:
            link = socket.create_connection(("127.0.0.1", self.port))
            link.sendall(f"GET /api/state HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
            link.recv(100)
            link.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))      # end without a goodbye
            link.close()
            time.sleep(0.5)
            self.assertEqual(window.getvalue(), "")

    def test_a_program_that_stops_waiting(self):
        """Nothing is written before the end, so the server has to look whether somebody is still there. Else the next one waits for nobody's work."""
        for name in ("manyhands", "manyhands-quick"):
            link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
            link.request("POST", "/v1/chat/completions", json.dumps({"model": name, "messages": [{"role": "user", "content": "WAIT(12)"}]}), {"Content-Type": "application/json"})
            end = time.monotonic() + 5
            while not self.engine_state()["running"] and time.monotonic() < end:
                time.sleep(0.02)
            link.close()
            begin = time.monotonic()
            self.assertEqual(self.events(self.send("POST", "/api/ask", {"message": "SAY(next)", "mode": "quick"})[1])[-1]["answer"]["text"], "next")
            while self.engine_state()["running"] and time.monotonic() < begin + 8:
                time.sleep(0.05)
            self.assertLess(time.monotonic() - begin, 6 * SLOW, name)

    def test_messages_without_an_answer_keep_their_files(self):
        """The page sends them along empty: the person does not have to attach a file again."""
        file = {"name": "a.txt", "text": "AAA"}
        task = server.task_from({"message": "And now?", "history": [{"role": "user", "content": "", "files": [file]}]}, server.Texts())
        self.assertEqual((task.files, task.history), ([("a.txt", "AAA")], []))
        task = server.task_from({"message": "And now?", "files": [{"name": "b.txt", "text": "BBB"}], "history": [{"role": "user", "content": "", "files": [file]}]}, server.Texts())
        self.assertEqual((task.files, [m["role"] for m in task.history], "AAA" in task.history[0]["content"]), ([("b.txt", "BBB")], ["user", "assistant"], True))

    def test_the_place_of_a_table_in_the_conversation(self):
        rows = [{"item": "1", "mood": "good"}]
        past = [{"role": "user", "content": "Sort them", "files": [{"name": "a.txt", "text": "AAA"}]}, {"role": "assistant", "content": "Done.", "table": rows}, {"role": "user", "content": "Thanks"}, {"role": "assistant", "content": "Welcome"}]
        task = server.task_from({"message": "How many?", "history": past, "every_file": True}, server.Texts())
        self.assertEqual((task.table, task.history[task.table_at]["content"], task.every_file), (rows, "Done.", True))
        self.assertEqual(server.task_from({"message": "How many?", "history": past, "every_file": "yes"}, server.Texts()).every_file, False)

    def test_engine_trouble_is_told(self):
        events = self.events(self.send("POST", "/api/ask", {"message": "BREAK", "mode": "quick"})[1])
        answer = events[-1]["answer"]
        self.assertEqual((answer["text"], answer["label"]["kind"]), ("half an ans", "open"), "what was heard is kept")
        self.assertIn("the model stopped answering", answer["label"]["text"])


class Ending(unittest.TestCase):  # slow
    """The engine ends in the middle of the work, or is ended."""

    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        home = Path(box.name)
        program = fake_engine.program(home)
        (home / "models").mkdir()
        (home / "models" / "small.gguf").write_bytes(b"12345")
        for patch in (mock.patch.dict(os.environ, {"MANYHANDS_ENGINE": str(program), "FAKE_DEVICES": CHIP}), mock.patch.object(ready, "look", lambda *a, **k: OLD_PC),
                      mock.patch.object(engine, "measure", lambda client, lanes=4, cancel=None: Speed(1000, 100, 200, lanes))):
            patch.start()
            self.addCleanup(patch.stop)
        self.us = ready.Ready(home, OLD_PC)
        self.us.entries = {"small": SMALL}
        self.app = server.App(self.us)
        self.addCleanup(self.app.close)
        self.us.start(SMALL)

    def answer(self, message, **more):
        """What the page gets to hear."""
        events, handler = [], server.Handler.__new__(server.Handler)
        handler.app = self.app
        handler.work(server.task_from({"message": message, **more}, self.app.texts), "auto", lambda e: events.append(e) if e else None, True)
        return events[-1]

    def test_finished_rows_are_kept(self):
        """41 of 60 items were done when the engine crashed, and all of them were gone."""
        lines = "\n".join(f"{i + 1}. It was good, said guest {chr(65 + i)}, who had come with the whole family and a dog.{' DIE' if i == 20 else ''}" for i in range(26))
        last = self.answer("Sort these reviews into good and bad.\n" + lines)
        self.assertEqual((last["type"], last["answer"]["recipe"]), ("answer", "each"), last)
        self.assertRegex(last["answer"]["label"]["text"], r"Only \d+ of 26 items were done when the model stopped answering\.")
        self.assertGreaterEqual(len(last["answer"]["details"][0]["rows"]), 15)
        state = self.app.state()
        self.assertIsNone(state["running"])
        self.assertIn("Small ended by itself, because there was not enough free memory. Start it again: your conversation is still here.", state["problem"])

    def test_another_program_asks_when_it_has_just_ended(self):
        """It has to learn that in words. An empty reply says nothing."""
        web = server.serve(self.app, 0)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        client = self.us.client
        self.us.engine.stop()
        with mock.patch.object(ready.Ready, "client", client):           # nobody has noticed yet
            for name in ("manyhands-quick", "manyhands"):
                link = http.client.HTTPConnection("127.0.0.1", web.server_address[1], timeout=20)
                link.request("POST", "/v1/chat/completions", json.dumps({"model": name, "messages": [{"role": "user", "content": "Hello"}]}), {"Content-Type": "application/json"})
                answer = link.getresponse()
                self.assertEqual((answer.status, "engine" in json.loads(answer.read())["error"]["message"] or name == "manyhands"), (503, True), name)
                link.close()

    def test_nothing_was_finished(self):
        self.us.engine.stop()
        with self.assertRaises(server.StartError):
            self.answer("Hello")

    def test_a_model_that_was_stopped_is_no_accident(self):
        self.us.stop()
        self.assertEqual((self.app.state()["running"], self.app.state()["problem"]), (None, ""))


class Setup(unittest.TestCase):
    """Downloads and starts, the way the page drives them."""

    def test_a_file_that_cannot_be_deleted(self):
        with tempfile.TemporaryDirectory() as box:
            us = ready.Ready(Path(box), OLD_PC)
            us.entries = {"small": SMALL}
            with mock.patch.object(us, "remove", side_effect=PermissionError("in use")), self.assertRaisesRegex(server.Refused, "Another program may be using the file") as no:
                server.App(us).remove("small")
            self.assertEqual(no.exception.code, 409)

    def test_the_advice_knows_what_is_here(self):
        with tempfile.TemporaryDirectory() as box:
            us = ready.Ready(Path(box), MAC_24)
            us.computer = replace(MAC_24, disk_free=4 * 1024 ** 3)
            with mock.patch.object(us, "installed", lambda e: e.key in ("minicpm5-2b", "minicpm5-15b")):
                self.assertEqual([m["key"] for m in server.App(us).state()["models"] if m["best"]], ["minicpm5-15b"])

    def test_download_then_start(self):
        with tempfile.TemporaryDirectory() as box:
            us = ready.Ready(Path(box), OLD_PC)
            us.entries = {"small": SMALL}
            app, calls = server.App(us), []

            def slow_fetch(entry, progress, stop):
                for done in range(100):
                    if stop.wait(0.02):
                        raise server.fetch.Cancelled("stopped")
                    progress(done, 100)
                calls.append("fetched")
            with mock.patch.object(us, "fetch", slow_fetch), mock.patch.object(us, "start", lambda *a: calls.append("started")):
                app.get("small")
                time.sleep(0.3)
                self.assertEqual((app.busy["what"], app.busy["total"]), ("download", 100))
                with self.assertRaises(server.Refused):
                    app.start("small")
                app.halt()
                app._thread.join(5)
                self.assertEqual((app.busy, app.problem, calls), ({}, "", []))
                app.get("small")
                app._thread.join(10)
                self.assertEqual(calls, ["fetched", "started"])
            with mock.patch.object(us, "fetch", side_effect=server.fetch.FetchError("no internet")):
                app.get("small")
                app._thread.join(5)
                self.assertEqual(app.problem, "no internet")
            app.close()


if __name__ == "__main__":
    unittest.main()
