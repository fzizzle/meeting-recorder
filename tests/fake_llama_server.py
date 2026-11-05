#!/usr/bin/env python3
"""Stand-in for llama-server: /health, /tokenize, /v1/chat/completions.

Appends each completion request body (one JSON per line) to $FAKE_LLAMA_REC.
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

REPLY = "## Dates and deadlines\n- Fri 14 Nov: x [00:17:25]"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"status": "ok"})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/tokenize":
            self._send({"tokens": list(range(len(req["content"].split())))})
        else:
            with open(os.environ["FAKE_LLAMA_REC"], "a") as f:
                f.write(json.dumps(req) + "\n")
            mode = os.environ.get("FAKE_LLAMA_MODE", "")
            if mode == "no_choices":
                self._send({"choices": []})
            elif mode == "null_content":
                self._send({"choices": [{"message": {"content": None}}]})
            elif mode == "empty":
                self._send({"choices": [{"message": {"content": "  \n"}}]})
            elif mode == "think":
                self._send({"choices": [{"message": {"content": f"<think>x</think>\n\n{REPLY}"}}]})
            else:
                self._send({"choices": [{"message": {"content": f"  {REPLY}\n"}}]})


port = int(sys.argv[sys.argv.index("--port") + 1])
HTTPServer(("127.0.0.1", port), H).serve_forever()
