"""
Practical integration with an existing agent harness.

Starts the STRATA endpoint in-process (or connects to an already-running one)
and drives it through an OpenAI-compatible client.  If the official `openai`
SDK is installed it is used verbatim; otherwise the same wire protocol is used
with httpx, so this demo runs anywhere.

    python3 examples/openai_client_demo.py
"""
from __future__ import annotations

import json
import sys
import threading
import time
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PORT = 8123
BASE = f"http://127.0.0.1:{PORT}/v1"


def start_server():
    from strata.api import serve
    from strata import Strata
    th = threading.Thread(target=serve,
                          kwargs={"port": PORT, "system": Strata(learning=False)},
                          daemon=True)
    th.start()
    time.sleep(.4)
    return th


def main():
    start_server()
    try:
        from openai import OpenAI                 # official SDK path
        client = OpenAI(base_url=BASE, api_key="strata")
        r = client.chat.completions.create(
            model="strata-1",
            messages=[{"role": "user", "content":
                       "split a bill of 480 among alice, bob and chen"}])
        print("[openai SDK]", r.choices[0].message.content)
        return
    except ImportError:
        pass

    import httpx                                  # wire-compatible fallback
    def chat(messages, **extra):
        return httpx.post(BASE + "/chat/completions",
                          json={"model": "strata-1", "messages": messages, **extra},
                          timeout=20).json()

    r = chat([{"role": "user", "content": "split a bill of 480 among alice, bob and chen"}])
    print("[1] plain chat:", r["choices"][0]["message"]["content"].splitlines()[0])
    print("    proof tickets:", len(r["strata"]["proof"]),
          "| plan:", r["strata"]["plan"])

    # function-calling / agent-harness path
    tools = [{"type": "function", "function": {
        "name": "find_slot", "description": "find the earliest common meeting slot",
        "parameters": {"type": "object", "properties": {}}}}]
    r = chat([{"role": "user", "content":
               "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30"}],
             tools=tools)
    call = r["choices"][0]["message"]["tool_calls"][0]
    args = json.loads(call["function"]["arguments"])
    print("[2] tool_call:", call["function"]["name"], "| plan:", r["strata"]["plan"])

    # harness executes the capability against the structured endpoint
    task = httpx.post(BASE + "/strata/task", json={
        "assert": args["atoms"], "goal": args["goal"],
        "query": args["query"], "tags": args["tags"]}, timeout=20).json()
    print("[3] task result:", task["answers"], "| integrity:", task["integrity"]["ok"])

    # posts atoms back as a tool message; STRATA ingests them as knowledge
    msgs = [{"role": "user", "content":
             "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30"},
            {"role": "assistant", "content": None,
             "tool_calls": r["choices"][0]["message"]["tool_calls"]},
            {"role": "tool", "content": json.dumps({"facts": task["answers"]})}]
    final = chat(msgs)
    print("[4] after tool-result ingestion:",
          final["choices"][0]["message"]["content"].splitlines()[:2])

    # streaming
    with httpx.stream("POST", BASE + "/chat/completions",
                      json={"model": "strata-1", "stream": True,
                            "messages": [{"role": "user", "content": "show reminders"}]},
                      timeout=20) as resp:
        chunks = [line for line in resp.iter_lines() if line.startswith("data: ")]
    print("[5] SSE chunks:", len(chunks), "| DONE:", any("[DONE]" in c for c in chunks))
    print("[6] state:", httpx.get(BASE.replace("/v1", "") + "/v1/strata/state",
                                  timeout=20).json()["store"])


if __name__ == "__main__":
    main()
