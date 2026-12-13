#!/usr/bin/env python3
"""Ask the local model server which schema pattern it accepts. Nothing is drawn.

A drawing request can fail with HTTP 400 before the model runs when the server's
regex-to-grammar step refuses a pattern. This script sends three one-token
requests to the local server only, prints the status and the server's own body
for each, and changes no file:

    python3 demo/probe_ollama_schema.py
    python3 demo/probe_ollama_schema.py --model qwen2.5-coder:7b --port 11434

Exit code 0 means the grammar-safe form was accepted. Exit code 1 means the
server refused it too, and the printed bodies say why.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

# The two forms of the same rule. The escaped hyphen is what a strict JSON
# Schema reader expects; the trailing hyphen is what a regex-to-grammar step
# accepts without escaping.
CASES = (
    ("escaped hyphen (old wire pattern)", r"^[A-Za-z0-9_.\- ]{1,32}$"),
    ("hyphen last (grammar-safe)", r"^[A-Za-z0-9_. -]{1,32}$"),
    ("no pattern at all", None),
)


def attempt(url: str, model: str, pattern: str | None, timeout: int) -> tuple[object, str]:
    layer = {"type": "string"}
    if pattern is not None:
        layer["pattern"] = pattern
    payload = {
        "model": model,
        "stream": False,
        "options": {"temperature": 0, "num_predict": 1},
        "format": {"type": "object", "properties": {"layer": layer}, "required": ["layer"]},
        "messages": [{"role": "user", "content": "layer"}],
    }
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            response.read(4096)
            return response.status, ""
    except urllib.error.HTTPError as exc:
        return exc.code, " ".join(exc.read(2000).decode("utf-8", "replace").split())
    except (urllib.error.URLError, OSError) as exc:
        return "no answer", str(exc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-coder:7b")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args(argv)

    url = f"http://{args.host}:{args.port}/api/chat"
    print(f"local model: {args.model} at {args.host}:{args.port}\n")
    accepted: list[str] = []
    for label, pattern in CASES:
        status, detail = attempt(url, args.model, pattern, args.timeout)
        mark = "accepted" if status == 200 else "refused "
        print(f"{mark} {status:>9}  {label}")
        if detail:
            print(f"                     {detail}")
        if status == 200:
            accepted.append(label)
    print()
    if any("grammar-safe" in label for label in accepted):
        print("Result: the grammar-safe pattern is accepted. A pattern with an escaped hyphen is not needed anywhere.")
        return 0
    if not accepted:
        print("Result: the server refused every form. Nothing was changed; send this output back.")
        return 1
    print("Result: only some forms were accepted; send this output back.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
