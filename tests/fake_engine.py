"""A stand-in for llama-server, so that everything around the engine can be tested without a model.

It takes the same command line, checks the key, streams answers the same way and can be told to
misbehave with the environment variable FAKE_ENGINE:

    oom-until-cpu   fails with an out-of-memory message unless started with --device none
    no-graphics     cannot use the graphics chip, but runs with --device none
    crash           always stops while starting
    unknown         says the model is of an unknown kind
    slow-start      says "loading" for a second first

FAKE_DEVICES holds what it finds when it is asked for its graphics chips, for example "Vulkan0: AMD Radeon 780M; Vulkan1: ...".
"""

import json
import os
import re
import select
import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path



def program(folder):
    """Write a file that can be started like llama-server, and return its path."""
    if os.name == "nt":
        path = Path(folder) / "llama-server.cmd"
        path.write_text(f'@"{sys.executable}" "{Path(__file__).resolve()}" %*\n', encoding="utf-8")
    else:
        path = Path(folder) / "llama-server"
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve()}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):                                   # without looking up the name of this computer, see manyhands/server.py
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


ARGS = sys.argv[1:]
MODE = os.environ.get("FAKE_ENGINE", "")
KEY = os.environ.get("LLAMA_API_KEY", "")
START = time.monotonic()
STATE = {"running": 0, "most": 0, "dropped": 0, "asked": 0}
LOCK = threading.Lock()


def argument(name, default=""):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


def answer_for(messages, body):
    """Tests write what they want to hear into the question: SAY(...), WAIT(seconds), LONG(words), DIE. To "A or B?" the answer is always yes.

    A list is sorted into good and bad, and every item is good.
    """
    wanted = json.dumps(body)
    if "note ::=" in body.get("grammar", ""):
        return "note: kind = good / bad\nshow: every item"
    if body.get("grammar", "").startswith('root ::= "good" | "bad"'):
        return "good"
    if body.get("grammar", "").startswith('root ::= "A" | "B"'):
        yes = re.search(r"^([ABC]): (?:go through|an answer to each|only )", str(messages[-1]["content"]), re.M)
        return yes.group(1) if yes else "A"
    texts = [m["content"] if isinstance(m["content"], str) else json.dumps(m["content"]) for m in messages if m.get("content")]
    text = next((t for t in reversed(texts) if "SAY(" in t or "LONG(" in t), "")
    if "SAY(" in text:
        return text.split("SAY(", 1)[1].rsplit(")", 1)[0]
    if "LONG(" in text:
        return " ".join(f"word{i}" for i in range(int(text.split("LONG(", 1)[1].split(")", 1)[0])))      # no loop: every word differs
    return "ok"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            if MODE == "slow-start" and time.monotonic() - START < 1:
                return self.reply(503, {"error": {"code": 503, "message": "Loading model", "type": "unavailable_error"}})
            return self.reply(200, {"status": "ok"})
        if self.path == "/state":
            return self.reply(200, {**STATE, "args": ARGS})
        self.reply(404, {"error": {"code": 404, "message": "not found"}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self.reply(401, {"error": {"code": 401, "message": "Invalid API Key", "type": "authentication_error"}})
        if self.path == "/tokenize":
            return self.reply(200, {"tokens": list(range(len(body["content"].split())))})
        with LOCK:
            STATE["asked"] += 1
            STATE["running"] += 1
            STATE["most"] = max(STATE["most"], STATE["running"])
        try:
            self.chat(body)
        except ConnectionError:                              # Windows has several kinds
            with LOCK:
                STATE["dropped"] += 1
            self.close_connection = True
        finally:
            with LOCK:
                STATE["running"] -= 1

    def chat(self, body):
        messages = body.get("messages") or []
        text = str(messages[-1]["content"]) if messages else ""
        if "REFUSE" in text:
            return self.reply(400, {"error": {"code": 400, "message": "the request exceeds the available context size"}})
        if "WAIT(" in text:
            end = time.monotonic() + float(text.split("WAIT(", 1)[1].split(")", 1)[0])
            while time.monotonic() < end:                    # like the real engine, it looks whether somebody is still waiting
                if select.select([self.connection], [], [], 0.05)[0] and not self.connection.recv(1, socket.MSG_PEEK):
                    raise ConnectionResetError()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def send(data):
            self.wfile.write(b"data: " + json.dumps(data).encode() + b"\n\n")
            self.wfile.flush()

        if "BREAK" in text or "DIE" in text:
            send({"choices": [{"delta": {"content": "half an ans"}, "finish_reason": None}]})
            if "DIE" in text:
                print("ggml_metal: error: out of memory", flush=True)
                os._exit(1)
            return
        said, limit = answer_for(messages, body).split(" "), int(body.get("max_tokens") or 10 ** 9)
        send({"choices": [{"delta": {"role": "assistant", "content": None}, "finish_reason": None}]})
        for index, word in enumerate(said[:limit]):
            send({"choices": [{"delta": {"content": word + (" " if index < len(said) - 1 else "")}, "finish_reason": None}]})
            if "LONG(" in text:
                time.sleep(0.01)
        read = sum(len(str(m.get("content") or "").split()) for m in messages)
        send({"choices": [{"delta": {}, "finish_reason": "length" if len(said) > limit else "stop"}]})
        send({"choices": [], "usage": {"prompt_tokens": read, "completion_tokens": min(len(said), limit), "total_tokens": 0},
              "timings": {"cache_n": 0, "prompt_n": read, "prompt_ms": 10.0, "predicted_n": min(len(said), limit), "predicted_ms": 20.0}})
        self.wfile.write(b"data: [DONE]\n\n")


def main():
    if "--help" in ARGS:
        print("--no-chat-input-special   treat marks in messages as text\n--ctx-checkpoints N       how many")
        return
    if "--list-devices" in ARGS:
        found = [d.strip() for d in os.environ.get("FAKE_DEVICES", "MTL0: Fake graphics (16384 MiB, 16000 MiB free)").split(";") if d.strip()]
        print("Available devices:\n" + ("\n".join(f"  {d}" for d in found) or "  (none)"))
        return
    if MODE == "crash":
        print("something odd happened", flush=True)
        sys.exit(1)
    if MODE == "unknown":
        print("llama_model_load: error loading model: unknown model architecture: 'zzz'", flush=True)
        sys.exit(1)
    if MODE == "no-graphics" and argument("--device") != "none":
        print("ggml_vulkan: device Vulkan0 does not support 16-bit storage.\nllama_model_load: error loading model: Unsupported device", flush=True)
        sys.exit(1)
    if MODE == "oom-until-cpu" and argument("--device") != "none":
        print("ggml_metal_buffer: error: failed to allocate buffer, size = 9000.00 MiB", flush=True)
        sys.exit(1)
    server = Server((argument("--host"), int(argument("--port"))), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
