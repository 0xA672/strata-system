"""
STRATA / api.py -- OpenAI-compatible HTTP endpoint (standard library only).

Drop-in surface for existing agent harnesses:
  GET  /v1/models
  POST /v1/chat/completions     (streaming SSE + tool_calls supported)
  POST /v1/completions          (legacy text completion)
  POST /v1/strata/task          structured goal execution
  POST /v1/strata/update        knowledge acquisition / retraction
  POST /v1/strata/learn         trace-compression induction
  GET  /v1/strata/state
  GET  /v1/strata/proof?q=...
  GET  /v1/strata/capabilities      GET  /v1/strata/examples
  GET  /v1/strata/snapshot         POST /v1/strata/snapshot  (restore)
  POST /v1/strata/batch
  GET  /health                     GET  /  (built-in web console)

Function-calling integration: when `tools` are supplied and no tool result has
been posted yet, STRATA resolves the request to a composition of certified
capabilities and returns OpenAI-shaped `tool_calls` whose arguments are the
exact grounded atoms needed.  A harness can execute them against
`/v1/strata/task` and post the resulting atoms back as a `tool` message;
STRATA ingests those as facts and answers with a proof.

Every response carries a `strata` extension: proof tickets, activated shards,
counters, deterministic trace fingerprint, and (when relevant) certificates.
"""
from __future__ import annotations

import json
import re
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .runtime import Strata
from .terms import h64, parse_atom


def _tokens(s: str) -> int:
    return max(1, len(re.findall(r"\w+|[^\w\s]", s)))


def _atom_args(text: str) -> dict:
    """Extract JSON facts from a tool result message."""
    try:
        d = json.loads(text)
        if isinstance(d, dict):
            return d
        return {"facts": d}
    except Exception:
        return {"facts": [x.strip() for x in text.splitlines() if x.strip()]}


class StrataHandler(BaseHTTPRequestHandler):
    system: Strata = None
    server_version = "STRATA/1.0"

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------------
    def _send(self, obj, status=200):
        b = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _html(self, text, status=200):
        b = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _sse(self, chunks):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()
        for c in chunks:
            self.wfile.write(("data: " + json.dumps(c, ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception as e:
            raise ValueError(f"invalid JSON body: {e}")

    # ------------------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        S = StrataHandler.system
        if u.path == "/v1/models":
            return self._send({"object": "list", "data": [
                {"id": "strata-1", "object": "model", "created": 0,
                 "owned_by": "strata",
                 "description": "symbolic deterministic substrate; exact terms, certified oracles"},
                {"id": "strata-1-fast", "object": "model", "created": 0,
                 "owned_by": "strata", "description": "alias, scoped activation only"},
            ]})
        if u.path == "/health":
            return self._send({"status": "ok", "system": "strata", "state": S.engine.state()})
        if u.path in ("/", "/console", "/docs"):
            from .console import console_html
            return self._html(console_html())
        if u.path == "/v1/strata/state":
            return self._send(S.state())
        if u.path == "/v1/strata/capabilities":
            data = S.capabilities()
            return self._send({"object": "list", "count": len(data), "data": data,
                               "help": "type 'help' or 'show examples' in chat"})
        if u.path == "/v1/strata/examples":
            return self._send({"object": "list", "data":
                               [{"id": c["id"], "example": c["example"]}
                                for c in S.capabilities() if c["category"] != "meta"]})
        if u.path == "/v1/strata/snapshot":
            return self._send(S.snapshot())
        if u.path == "/v1/strata/proof":
            try:
                return self._send(S.prove(q.get("q", [""])[0]))
            except Exception as e:
                return self._send({"error": str(e)}, 400)
        return self._send({"error": {"message": "unknown path", "type": "invalid_request_error"}}, 404)

    # ------------------------------------------------------------------
    def do_POST(self):
        u = urlparse(self.path)
        try:
            b = self._body()
        except ValueError as e:
            return self._send({"error": {"message": str(e), "type": "invalid_request_error"}}, 400)
        S = StrataHandler.system
        try:
            if u.path == "/v1/chat/completions":
                return self._chat(b)
            if u.path == "/v1/completions":
                return self._send(self._completion(b))
            if u.path == "/v1/strata/task":
                return self._send(S.task(b))
            if u.path == "/v1/strata/update":
                return self._send(S.update(assert_=b.get("assert", []),
                                          retract=b.get("retract", []),
                                          tags=b.get("tags", [])))
            if u.path == "/v1/strata/learn":
                return self._send(S.learn())
            if u.path == "/v1/strata/batch":
                return self._send(S.batch(b.get("tasks", []), keep=bool(b.get("keep", False))))
            if u.path == "/v1/strata/snapshot":
                snap = b.get("snapshot")
                if not isinstance(snap, dict):
                    return self._send({"error": {"message": "expected {\"snapshot\": {...}}",
                                                 "type": "invalid_request_error"}}, 400)
                try:
                    return self._send(S.restore(snap))
                except ValueError as e:
                    return self._send({"error": {"message": f"snapshot refused: {e}",
                                                 "type": "invalid_request_error"}}, 400)
            return self._send({"error": {"message": "unknown path", "type": "invalid_request_error"}}, 404)
        except ValueError as e:
            return self._send({"error": {"message": str(e), "type": "invalid_request_error"}}, 400)
        except Exception as e:
            return self._send({"error": {"message": f"{type(e).__name__}: {e}",
                                         "type": "server_error",
                                         "detail": traceback.format_exc(limit=3)}}, 500)

    def _completion(self, b):
        r = self._chat_payload({"messages": [{"role": "user", "content": b.get("prompt", "")}],
                                "model": b.get("model", "strata-1"), "seed": b.get("seed", 0)})
        text = r["choices"][0]["message"]["content"]
        return {"id": r["id"], "object": "text_completion", "created": 0,
                "model": r["model"],
                "choices": [{"index": 0, "text": text, "finish_reason": "stop"}],
                "usage": r["usage"], "strata": r["strata"]}

    # ------------------------------------------------------------------
    def _chat(self, b):
        stream = bool(b.get("stream", False))
        r = self._chat_payload(b)
        if not stream:
            return self._send(r)
        S = StrataHandler.system
        content = r["choices"][0]["message"]["content"] or ""
        base = {"id": r["id"], "model": r["model"], "created": 0,
                "system_fingerprint": r["system_fingerprint"]}
        chunks = []
        words = re.findall(r"\S+\s*", content)
        parts = ["".join(words[i:i + 3]) for i in range(0, len(words), 3)] or [""]
        for part in parts:
            chunks.append({**base, "object": "chat.completion.chunk",
                           "choices": [{"index": 0, "delta": {"content": part},
                                        "finish_reason": None}]})
        chunks.append({**base, "object": "chat.completion.chunk",
                       "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                       "usage": r["usage"], "strata": r["strata"]})
        return self._sse(chunks)

    def _chat_payload(self, b):
        S = StrataHandler.system
        msgs = b.get("messages", [])
        model = b.get("model", "strata-1")
        tools = b.get("tools", [])
        seed = b.get("seed", 0)
        prompt, tool_results = "", []
        for m in msgs:
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
            c = str(c or "")
            if m.get("role") == "user":
                prompt = c
            elif m.get("role") == "tool":
                tool_results.append(_atom_args(c))
        # knowledge acquisition from the harness's tool results
        for tr in tool_results:
            for f in tr.get("facts", tr.get("atoms", [])):
                if isinstance(f, dict):
                    f = f.get("atom", "")
                if f:
                    try:
                        parse_atom(str(f))
                        S.engine.add_fact(str(f))
                    except Exception:
                        pass
        payload = b.get("strata", {}) or {}
        t0 = time.perf_counter()
        if payload.get("task"):
            r = S.task(payload["task"])
            content, meta = r["answer_text"], {
                "plan": r["plan"], "receipts": r["receipts"], "proof": r["proof"],
                "activated_modules": r["activated"], "integrity": r["integrity"],
                "counters": r["counters"], "trace_fingerprint": r["trace_fingerprint"],
                "deterministic": True, "temperature_ignored": True}
            parse_info = {"structured_task": True}
        else:
            p = S.parser.parse(prompt)
            parse_info = p.as_dict()
            if tools and not tool_results and p.ok and p.kind == "task":
                return self._tool_call_payload(b, p, model, seed)
            if p.ok and p.kind == "task" and not payload.get("chat_only"):
                tr = {"id": "api-chat", "family": p.certificate.get("category", "generic"),
                      "assert": p.assert_, "retract": p.retract, "goal": p.goal,
                      "query": p.query, "tags": p.tags}
                r = S.task(tr)
                content = r["answer_text"]
                if r["plan"]:
                    content += "\nComposition: " + " -> ".join(r["plan"])
                if r["failure"]:
                    content += "\nFailure: " + r["failure"]
                meta = {"plan": r["plan"], "receipts": r["receipts"],
                        "proof": r["proof"], "activated_modules": r["activated"],
                        "integrity": r["integrity"], "counters": r["counters"],
                        "trace_fingerprint": r["trace_fingerprint"],
                        "deterministic": True, "temperature_ignored": True}
            else:
                r = S.chat(prompt)
                content = r["content"]
                meta = {"deterministic": True, "temperature_ignored": True,
                        "transparent_failure": bool(r.get("transparent_failure"))}
        meta["parse"] = parse_info
        meta["duration_ms"] = round((time.perf_counter() - t0) * 1000, 3)
        meta["state_root"] = S.engine.store.root()
        rid = "chatcmpl-" + format(h64(prompt + str(seed)), "016x")
        pt = sum(_tokens(str(m.get("content", ""))) for m in msgs)
        usage = {"prompt_tokens": pt, "completion_tokens": _tokens(content),
                 "total_tokens": pt + _tokens(content)}
        return {"id": rid, "object": "chat.completion", "created": 0, "model": model,
                "system_fingerprint": format(S.engine.store.root(), "016x"),
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": content},
                             "finish_reason": "stop"}],
                "usage": usage, "strata": meta}

    def _tool_call_payload(self, b, p, model, seed):
        S = StrataHandler.system
        from .terms import parse_atom as PA
        plan = S.planner.plan([PA(g) for g in p.goal],
                              provided=p.assert_) if p.goal else None
        names = [t["function"]["name"] for t in b.get("tools", [])
                 if isinstance(t, dict) and "function" in t]
        caps = []
        for st in (plan.describe() if plan else []):
            if st.startswith("oracle:"):
                n = st.split(":", 1)[1]
                if n in names and n not in caps:
                    caps.append(n)
        if not caps and names:
            caps = [names[0]]
        calls = []
        for i, n in enumerate(caps):
            calls.append({"id": "call_" + format(h64(n + p.template + str(i)), "016x"),
                          "type": "function",
                          "function": {"name": n,
                                       "arguments": json.dumps({
                                           "atoms": p.assert_, "goal": p.goal,
                                           "query": p.query, "tags": p.tags,
                                           "endpoint": "/v1/strata/task"}, sort_keys=True)}})
        pt = _tokens(str(p.certificate.get("groups", "")))
        return {"id": "chatcmpl-" + format(h64(p.template + str(seed)), "016x"),
                "object": "chat.completion", "created": 0, "model": model,
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": None,
                                         "tool_calls": calls},
                             "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": pt,
                          "completion_tokens": sum(_tokens(c["function"]["arguments"]) for c in calls),
                          "total_tokens": pt + sum(_tokens(c["function"]["arguments"]) for c in calls)},
                "strata": {"parse": p.as_dict(), "plan": plan.describe() if plan else [],
                           "deterministic": True, "temperature_ignored": True,
                           "activated_modules": sorted(S.engine.active),
                           "state_root": S.engine.store.root()}}


def serve(host="127.0.0.1", port=8077, system: Strata | None = None):
    StrataHandler.system = system or Strata()
    srv = ThreadingHTTPServer((host, port), StrataHandler)
    srv.daemon_threads = True
    print(f"STRATA OpenAI-compatible endpoint on http://{host}:{port}/v1", flush=True)
    print(f"STRATA web console on http://{host}:{port}/", flush=True)
    srv.serve_forever()
    return srv
