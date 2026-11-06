"""Local LLM summary: llama.cpp `llama-server` (Vulkan) started per summary run."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date
from pathlib import Path

from .engines import _free_port
from .summary import (
    MERGE_PROMPT, build_prompt, check_dates, meeting_date, split_transcript, summary_target,
)

LLAMA_CPP_DIR = Path(os.environ.get("MEET_LLAMA_CPP", Path.home() / ".local/src/llama.cpp"))

SERVER_ARGS = ["-ngl", "999", "-c", "32768", "-fa", "on", "-np", "1", "-ub", "1024", "-b", "2048",
               "--spec-type", "draft-mtp", "--spec-draft-n-max", "3", "--jinja"]
REQUEST = {"max_tokens": 3000, "temperature": 0.3, "top_p": 0.8, "top_k": 20,
           "chat_template_kwargs": {"enable_thinking": False}}
MAX_PROMPT_TOKENS = 26000


class LlmUnavailable(RuntimeError):
    pass


class LlmServer:
    def __init__(self, model_path: Path, log_path: Path):
        server = LLAMA_CPP_DIR / "build/bin/llama-server"
        model_path = Path(model_path)
        if not server.exists():
            raise LlmUnavailable(f"{server} not found (run scripts/build-llama-vulkan.sh)")
        if not model_path.exists():
            raise LlmUnavailable(f"model {model_path} not found (run scripts/build-llama-vulkan.sh)")
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
        self.proc = None
        try:
            with open(log_path, "w") as log:
                try:
                    self.proc = subprocess.Popen(
                        [str(server), "-m", str(model_path), "--host", "127.0.0.1",
                         "--port", str(self.port), *SERVER_ARGS],
                        stdout=log, stderr=subprocess.STDOUT, env=env,
                    )
                except OSError as e:
                    raise LlmUnavailable(f"cannot start llama-server: {e}") from e
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise LlmUnavailable(f"llama-server exited (code {self.proc.returncode})")
                try:
                    with urllib.request.urlopen(self.url + "/health", timeout=1):
                        pass
                    break
                except (urllib.error.URLError, ConnectionError, OSError):
                    time.sleep(0.3)
            else:
                raise LlmUnavailable("llama-server did not start within 120 s")
        except BaseException:
            self.close()
            raise

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.url + path, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.load(r)

    def complete(self, prompt: str) -> str:
        res = self._post("/v1/chat/completions",
                         {"messages": [{"role": "user", "content": prompt}], **REQUEST})
        text = re.sub(r"\A\s*<think>.*?</think>", "", res["choices"][0]["message"]["content"],
                      flags=re.DOTALL).strip()
        if not text:
            raise LlmUnavailable("empty summary")
        return text

    def count_tokens(self, text: str) -> int:
        return len(self._post("/tokenize", {"content": text})["tokens"])

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def __enter__(self) -> "LlmServer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def summarize_dir(out_dir: Path, model_path: Path,
                  on_status: Callable[[str], None] | None = None) -> Path:
    model_path = Path(model_path)
    status = on_status or (lambda s: None)
    md = (out_dir / "transcript.md").read_text(encoding="utf-8")
    d = meeting_date(out_dir)
    try:
        status("loading summary model")
        with LlmServer(model_path, out_dir / "llama-server.log") as server:
            parts = split_transcript(md, MAX_PROMPT_TOKENS, server.count_tokens)
            if len(parts) == 1:
                status("writing summary")
                text = server.complete(build_prompt(md, d))
            else:
                partials = []
                for i, part in enumerate(parts, 1):
                    status(f"writing summary (part {i}/{len(parts)})")
                    partials.append(server.complete(build_prompt(part, d, (i, len(parts)))))
                status("merging summary")
                text = server.complete(MERGE_PROMPT + "\n\n---\n\n".join(partials))
    except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as e:
        raise LlmUnavailable(f"llama-server request failed: {e}") from e
    text = check_dates(text, d)
    target = summary_target(out_dir)
    target.write_text(
        f"<!-- generated by meet: {model_path.stem}, {date.today().isoformat()} -->\n\n" + text,
        encoding="utf-8",
    )
    (out_dir / "summary.unavailable").unlink(missing_ok=True)
    return target
