"""Talk to one engine (llama.cpp's llama-server, or anything that speaks the same language)."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


class EngineError(Exception):
    """The engine did not answer as it should. `retry` says whether trying again can help."""

    def __init__(self, message: str, retry: bool = False, code: int = 0):
        super().__init__(message)
        self.retry, self.code = retry, code


class Stopped(Exception):
    """The caller asked for this work to be dropped."""


class Cancel:
    """Stops work at once, even while it waits for the engine's next word."""

    def __init__(self, parent: Optional["Cancel"] = None):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._hooks: List[Callable[[], None]] = []
        if parent is not None:
            parent.on_stop(self.stop)

    def stop(self) -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            hooks, self._hooks = self._hooks, []
        for hook in hooks:
            try:
                hook()
            except Exception:
                pass

    def on_stop(self, hook: Callable[[], None]) -> None:
        with self._lock:
            if not self._event.is_set():
                self._hooks.append(hook)
                return
        hook()

    def forget(self, hook: Callable[[], None]) -> None:
        with self._lock:
            if hook in self._hooks:
                self._hooks.remove(hook)

    @property
    def stopped(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Stopped()


@dataclass
class Reply:
    text: str = ""
    thinking: str = ""
    finish: str = ""                  # stop | length | tool_calls
    tokens_in: int = 0                # tokens of the question
    tokens_cached: int = 0            # of those, already known from before
    tokens_out: int = 0
    seconds: float = 0.0              # from asking to the last word
    read_seconds: float = 0.0
    write_seconds: float = 0.0
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    first: Dict[str, float] = field(default_factory=dict)       # one-word answers: what the first token could have been -> how likely (logarithm)

    @property
    def cut_off(self) -> bool:
        return self.finish == "length"


Listener = Callable[[str, str], None]   # ("text" | "thinking", new piece) or ("reading", "60") for 60 percent read


class Client:
    def __init__(self, base: str, key: str = "", timeout: float = 900.0, name: str = "this computer"):
        parts = urllib.parse.urlsplit(base)
        self.host, self.port = parts.hostname or "127.0.0.1", parts.port or (443 if parts.scheme == "https" else 80)
        self.secure, self.path = parts.scheme == "https", parts.path.rstrip("/")
        self.key, self.timeout, self.name = key, timeout, name

    def _connect(self, timeout: Optional[float] = None) -> http.client.HTTPConnection:
        kind = http.client.HTTPSConnection if self.secure else http.client.HTTPConnection
        return kind(self.host, self.port, timeout=timeout or self.timeout)

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        return headers

    def call(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> Any:
        """One plain question and answer."""
        link = self._connect(timeout)
        try:
            link.request(method, self.path + path, json.dumps(body).encode() if body is not None else None, self._headers())
            answer = link.getresponse()
            raw = answer.read()
        except (OSError, http.client.HTTPException) as problem:
            raise EngineError(f"the engine does not answer ({problem or type(problem).__name__})", True) from None
        finally:
            link.close()
        if answer.status != 200:
            raise _refusal(answer.status, raw)
        try:
            return json.loads(raw)
        except ValueError:
            raise EngineError("the engine sent something unreadable", True) from None

    def ready(self) -> bool:
        try:
            return self.call("GET", "/health", timeout=3).get("status") == "ok"
        except (EngineError, AttributeError):
            return False

    def count(self, text: str) -> int:
        """Tokens in a text."""
        return len(self.call("POST", "/tokenize", {"content": text}, 60).get("tokens", []))

    def chat(self, messages: List[Dict[str, Any]], *, limit: int = 1024, temperature: float = 0.0,
             schema: Optional[Dict[str, Any]] = None, think: Optional[bool] = False, think_limit: int = 0,
             seed: Optional[int] = None, listen: Optional[Listener] = None, cancel: Optional[Cancel] = None,
             extra: Optional[Dict[str, Any]] = None) -> Reply:
        """Ask for one answer. It is always streamed, so that it can be stopped at any word."""
        body: Dict[str, Any] = {
            "messages": messages, "stream": True, "max_tokens": limit, "temperature": temperature,
            "cache_prompt": True, "stream_options": {"include_usage": True}, "timings_per_token": False, "return_progress": True,
        }
        if think is not None:
            body["chat_template_kwargs"] = {"enable_thinking": bool(think)}
            if not think:
                body["reasoning_effort"] = "none"
            elif think_limit:
                body["reasoning_budget_tokens"] = think_limit
        if schema is not None and set(schema) == {"enum"}:
            # Plain words without quotation marks. A form would begin with one, and after it small models choose differently.
            body["grammar"] = "root ::= " + " | ".join(json.dumps(str(w), ensure_ascii=False) for w in schema["enum"])
            body.update(logprobs=True, top_logprobs=20)
        elif schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        if seed is not None:
            body["seed"] = seed
        if extra:
            body.update(extra)
        if cancel:
            cancel.check()

        reply, start = Reply(), time.monotonic()
        link = self._connect()
        held: List[socket.socket] = []

        def cut() -> None:
            # Closing a connection does not wake a thread that is reading from it, shutting the socket down does.
            # The socket is held here because http.client forgets it as soon as a reply says "Connection: close".
            for sock in held:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        try:
            link.connect()
            held.append(link.sock)
            if cancel:
                cancel.on_stop(cut)
            link.request("POST", self.path + "/v1/chat/completions", json.dumps(body).encode(), self._headers())
            if cancel:
                cancel.check()
            answer = link.getresponse()
            if answer.status != 200:
                raise _refusal(answer.status, answer.read())
            self._read(answer, reply, listen, cancel)
        except (OSError, http.client.HTTPException, ValueError) as problem:
            if cancel and cancel.stopped:
                raise Stopped() from None
            raise EngineError(f"the engine stopped answering ({problem or type(problem).__name__})", True) from None
        finally:
            if cancel:
                cancel.forget(cut)
            link.close()
        if cancel:
            cancel.check()
        reply.seconds = time.monotonic() - start
        if not reply.finish:
            raise EngineError("the engine's answer broke off", True)
        return reply

    @staticmethod
    def _read(answer: http.client.HTTPResponse, reply: Reply, listen: Optional[Listener], cancel: Optional[Cancel]) -> None:
        calls: Dict[int, Dict[str, Any]] = {}
        while True:
            line = answer.readline(8 * 1024 * 1024)
            if not line:
                break
            if cancel:
                cancel.check()
            line = line.strip()
            if not line.startswith(b"data:"):
                if line.startswith(b"error:"):
                    raise _refusal(500, line[6:])
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            event = json.loads(data)
            if "error" in event:
                raise _refusal(int((event["error"] or {}).get("code") or 500), data)
            reading = event.get("prompt_progress")
            if isinstance(reading, dict) and listen:         # a long text on a slow computer: there is something to tell
                known, total = int(reading.get("cache") or 0), int(reading.get("total") or 0)
                if total > known:
                    listen("reading", str(int(100 * (int(reading.get("processed") or 0) - known) / (total - known))))
            for choice in event.get("choices") or []:
                delta = choice.get("delta") or {}
                first = (choice.get("logprobs") or {}).get("content") or []
                if first and not reply.first:
                    for other in first[0].get("top_logprobs") or []:
                        reply.first.setdefault(str(other.get("token")).strip(), float(other.get("logprob") or 0.0))
                for name, kind in (("reasoning_content", "thinking"), ("content", "text")):
                    piece = delta.get(name)
                    if piece:
                        if kind == "text":
                            reply.text += piece
                        else:
                            reply.thinking += piece
                        if listen:
                            listen(kind, piece)
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(int(part.get("index", 0)), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    call["id"] = part.get("id") or call["id"]
                    function = part.get("function") or {}
                    call["function"]["name"] += function.get("name") or ""
                    call["function"]["arguments"] += function.get("arguments") or ""
                if choice.get("finish_reason"):
                    reply.finish = choice["finish_reason"]
            usage, timings = event.get("usage") or {}, event.get("timings") or {}
            if usage:
                reply.tokens_in = int(usage.get("prompt_tokens") or 0)
                reply.tokens_out = int(usage.get("completion_tokens") or 0)
                reply.tokens_cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
            if timings:
                reply.tokens_cached = int(timings.get("cache_n") or reply.tokens_cached)
                reply.tokens_in = int(timings.get("prompt_n") or 0) + reply.tokens_cached or reply.tokens_in
                reply.tokens_out = int(timings.get("predicted_n") or reply.tokens_out)
                reply.read_seconds = float(timings.get("prompt_ms") or 0) / 1000
                reply.write_seconds = float(timings.get("predicted_ms") or 0) / 1000
        reply.tool_calls = [calls[i] for i in sorted(calls)]


def _refusal(status: int, raw: bytes) -> EngineError:
    message = ""
    try:
        error = json.loads(raw).get("error")
        message = str(error.get("message") if isinstance(error, dict) else error or "")
    except (ValueError, AttributeError):
        message = raw[:200].decode("utf-8", "replace")
    return EngineError(message or f"the engine answered with error {status}", status in (429, 500, 502, 503, 504), status)
