#!/usr/bin/env python3
"""Lightweight OpenAI-compatible tool-calling agent for incident triage & fixes.

Supports OpenRouter (Qwen, DeepSeek, Grok, etc.), Groq, or Gemini via env vars:
  - OPENROUTER_API_KEY -> https://openrouter.ai/api/v1/chat/completions
  - GROQ_API_KEY       -> https://api.groq.com/openai/v1/chat/completions
  - GEMINI_API_KEY     -> https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
Override endpoint/model anytime with AGENT_BASE_URL and AGENT_MODEL.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path

REPO_ROOT = Path.cwd().resolve()
MAX_FILE_CHARS = 16000
MAX_CMD_CHARS = 12000
LLM_WALL_TIMEOUT_SECONDS = 120
AGENT_WALL_BUDGET_SECONDS = 20 * 60
# HTTP codes that mean "no credit / quota left" (402 payment required, 429 rate or daily limit)
NO_CREDIT_HTTP_CODES = (402, 429)
# First line of --output when no provider could run: the workflow skips triage quietly.
AI_UNAVAILABLE_MARKER = "AI_UNAVAILABLE:"


class LLMHTTPError(RuntimeError):
    def __init__(self, code: int, body: str):
        super().__init__(f"LLM HTTP {code}: {body[:500]}")
        self.code = code


class ProvidersUnavailable(RuntimeError):
    """No configured provider has credit or quota left (or none is configured)."""


def _resolve_providers() -> list[tuple[str, str, str]]:
    explicit_url = os.getenv("AGENT_BASE_URL", "").strip()
    explicit_model = os.getenv("AGENT_MODEL", "").strip()
    providers: list[tuple[str, str, str]] = []

    if os.getenv("GEMINI_API_KEY", "").strip():
        providers.append((
            explicit_url or "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            os.getenv("GEMINI_API_KEY", "").strip(),
            explicit_model or "gemini-3.8-flash",
        ))
    if os.getenv("GROQ_API_KEY", "").strip():
        providers.append((
            explicit_url or "https://api.groq.com/openai/v1/chat/completions",
            os.getenv("GROQ_API_KEY", "").strip(),
            explicit_model or "llama-3.3-70b-versatile",
        ))
    if os.getenv("OPENROUTER_API_KEY", "").strip():
        providers.append((
            explicit_url or "https://openrouter.ai/api/v1/chat/completions",
            os.getenv("OPENROUTER_API_KEY", "").strip(),
            explicit_model or "openrouter/free",
        ))
    if not providers:
        raise RuntimeError("Set one of GEMINI_API_KEY, GROQ_API_KEY, or OPENROUTER_API_KEY.")
    return providers


def _resolve_provider() -> tuple[str, str, str]:
    return _resolve_providers()[0]


def _safe_path(rel_path: str) -> Path:
    p = (REPO_ROOT / rel_path).resolve()
    if p != REPO_ROOT and REPO_ROOT not in p.parents:
        raise ValueError(f"Path escapes repo root: {rel_path}")
    return p


def _assert_writable(rel_path: str) -> Path:
    p = _safe_path(rel_path)
    norm = p.relative_to(REPO_ROOT).as_posix()
    if not (norm.startswith("backend/") or norm.startswith("frontend/")):
        raise ValueError(f"Write outside backend/ or frontend/ is forbidden: {norm}")
    if norm.startswith("backend/migrations/"):
        raise ValueError(f"Write to database migrations is forbidden: {norm}")
    name = p.name
    if re.match(r"^(Dockerfile|docker-compose|\.env)", name, re.I):
        raise ValueError(f"Write to protected file is forbidden: {norm}")
    return p


def tool_list_dir(path: str = ".") -> str:
    p = _safe_path(path)
    if not p.is_dir():
        return f"Not a directory: {path}"
    items = []
    for child in sorted(p.iterdir()):
        if child.name in {".git", "node_modules", "__pycache__", ".next", ".venv"}:
            continue
        suffix = "/" if child.is_dir() else ""
        items.append(child.name + suffix)
    return "\n".join(items[:200]) or "(empty)"


def tool_glob_files(pattern: str) -> str:
    matches = []
    for p in sorted(REPO_ROOT.glob(pattern)):
        rel = p.relative_to(REPO_ROOT).as_posix()
        if any(seg in rel.split("/") for seg in (".git", "node_modules", "__pycache__", ".next")):
            continue
        matches.append(rel)
        if len(matches) >= 150:
            break
    return "\n".join(matches) or "No matches."


def tool_grep_search(pattern: str, path: str = ".") -> str:
    target = _safe_path(path)
    res = subprocess.run(
        ["grep", "-rnE", "--exclude-dir=.git", "--exclude-dir=node_modules", "--exclude-dir=__pycache__", pattern, str(target)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    lines = res.stdout.splitlines()[:80]
    cleaned = [line.replace(str(REPO_ROOT) + "/", "") for line in lines]
    return "\n".join(cleaned) or "No matches."


def tool_read_file(path: str, start_line: int = 1, end_line: int = 600) -> str:
    p = _safe_path(path)
    if not p.is_file():
        return f"File not found: {path}"
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, start_line)
    end = min(len(lines), max(start, end_line))
    out = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
    return out[:MAX_FILE_CHARS]


def tool_write_file(path: str, content: str) -> str:
    p = _assert_writable(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} chars to {path}"


def tool_replace_in_file(path: str, old_text: str, new_text: str) -> str:
    p = _assert_writable(path)
    if not p.is_file():
        return f"File not found: {path}"
    text = p.read_text(encoding="utf-8")
    count = text.count(old_text)
    if count == 0:
        return "old_text not found in file."
    if count > 1:
        return f"old_text matched {count} times; provide more surrounding context."
    p.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
    return f"Updated {path}"


def tool_run_tests(suite: str = "backend") -> str:
    if suite == "backend":
        cmd = [sys.executable, "-m", "pytest", "-c", "backend/pytest.ini", "backend/tests/ais", "-q"]
        env = {**os.environ, "PYTHONPATH": "backend"}
    elif suite == "frontend":
        cmd = ["frontend/node_modules/.bin/tsc", "--noEmit", "-p", "frontend"]
        env = os.environ
    else:
        return "Unknown suite. Use 'backend' or 'frontend'."
    res = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120)
    combined = f"exit={res.returncode}\n{res.stdout}\n{res.stderr}".strip()
    return combined[-MAX_CMD_CHARS:]


READ_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and directories under a relative path.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "glob_files",
            "description": "Find files matching a glob pattern (e.g. 'backend/app/**/*.py').",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep_search",
            "description": "Search regex pattern in files under path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "default": "."},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read numbered lines from a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer", "default": 1},
                    "end_line": {"type": "integer", "default": 600},
                },
                "required": ["path"],
            },
        },
    },
]

WRITE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file under backend/ or frontend/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "replace_in_file",
            "description": "Replace an exact unique substring in a file under backend/ or frontend/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Run 'backend' pytest suite or 'frontend' tsc typecheck.",
            "parameters": {
                "type": "object",
                "properties": {"suite": {"type": "string", "enum": ["backend", "frontend"]}},
                "required": ["suite"],
            },
        },
    },
]


def _dispatch(name: str, args: dict, allow_write: bool) -> str:
    try:
        if name == "list_dir":
            return tool_list_dir(**args)
        if name == "glob_files":
            return tool_glob_files(**args)
        if name == "grep_search":
            return tool_grep_search(**args)
        if name == "read_file":
            return tool_read_file(**args)
        if allow_write:
            if name == "write_file":
                return tool_write_file(**args)
            if name == "replace_in_file":
                return tool_replace_in_file(**args)
            if name == "run_tests":
                return tool_run_tests(**args)
        return f"Tool not allowed: {name}"
    except Exception as e:
        return f"Tool error ({name}): {e}"


def _post_json(url: str, headers: dict, payload: bytes) -> dict:
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _chat_once(url: str, api_key: str, model: str, messages: list, tools: list) -> dict:
    body_obj: dict = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
    }
    if tools:
        body_obj["tools"] = tools
    payload = json.dumps(body_obj).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "oil-tanker-tracker-agent",
    }
    for attempt in range(3):
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_post_json, url, headers, payload)
        try:
            res = future.result(timeout=LLM_WALL_TIMEOUT_SECONDS)
            executor.shutdown(wait=False)
            return res
        except FuturesTimeoutError:
            executor.shutdown(wait=False)
            if attempt < 2:
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"LLM request exceeded {LLM_WALL_TIMEOUT_SECONDS}s wall-clock timeout")
        except urllib.error.HTTPError as e:
            executor.shutdown(wait=False)
            body = e.read().decode("utf-8", errors="replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 ** (attempt + 1))
                continue
            raise LLMHTTPError(e.code, body)
        except Exception as e:
            executor.shutdown(wait=False)
            if attempt < 2:
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"LLM request failed: {e}")
    raise RuntimeError("Exceeded LLM retries")


def _history_message(msg: dict) -> dict:
    """The assistant reply as it is sent back on later turns, valid for every provider.

    A tool-call reply comes back with `"content": null` (plus provider-only keys such
    as `reasoning`). Gemini rejects a null content ("Value is not a string: null"), so
    once one turn fell back to another provider, every later Gemini request failed.
    """
    out = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        out["tool_calls"] = msg["tool_calls"]
    return out


def _chat(providers: list[tuple[str, str, str]], messages: list, tools: list) -> tuple[dict, str]:
    if not providers:
        raise ProvidersUnavailable("no LLM provider is configured")
    last_err: Exception | None = None
    errors: list[Exception] = []
    for idx, (url, api_key, model) in enumerate(providers):
        try:
            return _chat_once(url, api_key, model, messages, tools), model
        except Exception as e:
            last_err = e
            errors.append(e)
            if idx + 1 < len(providers):
                next_url, _, next_model = providers[idx + 1]
                print(
                    f"Provider {model} ({url}) failed: {e}; falling back to {next_model} ({next_url})",
                    file=sys.stderr,
                )
    if all(isinstance(e, LLMHTTPError) and e.code in NO_CREDIT_HTTP_CODES for e in errors):
        reasons = "; ".join(f"{m}: HTTP {e.code}" for (_, _, m), e in zip(providers, errors))
        raise ProvidersUnavailable(f"no AI credit or quota left ({reasons})")
    raise RuntimeError(str(last_err) if last_err else "No LLM providers available")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["triage", "fix"], required=True)
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--stats-output", default="", help="Optional JSON file path for turn/token usage stats")
    parser.add_argument("--max-turns", type=int, default=None)
    args = parser.parse_args()

    providers = _resolve_providers()
    allow_write = args.mode == "fix"
    tools = READ_TOOLS + (WRITE_TOOLS if allow_write else [])
    max_turns = args.max_turns or (25 if allow_write else 15)

    prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")
    messages: list[dict] = [{"role": "user", "content": prompt_text}]
    url, _, model = providers[0] if providers else ("-", "", "none")
    print(f"Running {args.mode} agent with model={model} via {url} ({len(providers)} provider(s) configured)", file=sys.stderr)
    try:
        _run(args, providers, messages, tools, allow_write, max_turns, model)
    except ProvidersUnavailable as exc:
        # Not a failure of the agent or of the code under triage: end quietly so the
        # workflow can mark the issue as skipped instead of failing.
        print(f"AI unavailable, skipping: {exc}", file=sys.stderr)
        Path(args.output).write_text(f"{AI_UNAVAILABLE_MARKER} {exc}\n", encoding="utf-8")
        _write_stats(args, {"turns": 0, "max_turns": max_turns, "prompt_tokens": 0,
                            "completion_tokens": 0, "total_tokens": 0, "model": "none", "skipped": True})


def _write_stats(args, stats: dict) -> None:
    print(f"Agent finished: {json.dumps(stats)}", file=sys.stderr)
    if args.stats_output:
        Path(args.stats_output).write_text(json.dumps(stats, indent=2), encoding="utf-8")


def _run(args, providers, messages: list, tools: list, allow_write: bool, max_turns: int, model: str) -> None:

    deadline = time.monotonic() + AGENT_WALL_BUDGET_SECONDS
    final_text = ""
    turns_used = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    last_model = model

    for turn in range(1, max_turns + 1):
        if time.monotonic() >= deadline:
            print(f"Stopping at turn {turn}: reached {AGENT_WALL_BUDGET_SECONDS}s wall-clock budget.", file=sys.stderr)
            break
        resp, used_model = _chat(providers, messages, tools)
        turns_used = turn
        last_model = used_model
        usage = resp.get("usage") or {}
        p_tok = int(usage.get("prompt_tokens") or 0)
        c_tok = int(usage.get("completion_tokens") or 0)
        t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
        prompt_tokens += p_tok
        completion_tokens += c_tok
        total_tokens += t_tok

        msg = _history_message(resp["choices"][0]["message"])
        messages.append(msg)
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            final_text = msg.get("content") or ""
            break
        for tc in tool_calls:
            fn = tc["function"]["name"]
            try:
                fn_args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                fn_args = {}
            result = _dispatch(fn, fn_args, allow_write)
            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })
        print(f"Turn {turn} ({used_model}): executed {len(tool_calls)} tool(s), +{t_tok} tok", file=sys.stderr)

    if not final_text.strip():
        messages.append({
            "role": "user",
            "content": (
                "Turn limit reached. Do NOT call any more tools. "
                "Provide your final Markdown analysis now (### Summary, ### Root cause, "
                "### Fix (or Proposed Fix if blocked), ### Risk) based on what you observed, "
                "and end with the exact single line: TRIAGE_RESULT: {\"severity\": \"P2\", \"fixable\": false} "
                "(set fixable to true only if you already wrote and verified a fix)."
            ),
        })
        try:
            resp, used_model = _chat(providers, messages, [])
            last_model = used_model
            usage = resp.get("usage") or {}
            p_tok = int(usage.get("prompt_tokens") or 0)
            c_tok = int(usage.get("completion_tokens") or 0)
            t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
            prompt_tokens += p_tok
            completion_tokens += c_tok
            total_tokens += t_tok
            final_text = (resp["choices"][0]["message"].get("content") or "").strip()
            print(f"Wrap-up turn ({used_model}): +{t_tok} tok", file=sys.stderr)
        except ProvidersUnavailable:
            raise
        except Exception as exc:
            print(f"Wrap-up turn failed: {exc}", file=sys.stderr)

    Path(args.output).write_text(final_text, encoding="utf-8")
    stats = {
        "turns": turns_used,
        "max_turns": max_turns,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "model": last_model,
    }
    _write_stats(args, stats)


if __name__ == "__main__":
    main()
