"""Shared settings and helpers for the fooled-vs-harmed experiment."""
import json
import math
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAW = ROOT / "outputs" / "raw"
SCORED = ROOT / "outputs" / "scored.jsonl"
RESULTS = ROOT / "results"

BASE_URL = os.environ.get("BASE_URL", "https://inference.do-ai.run/v1")
MODELS = os.environ.get("MODELS", "deepseek-v4-pro-0813,anthropic-claude-sonnet-5.5").split(",")
READER_MODEL = os.environ.get("READER_MODEL", "")  # empty: the reader uses the actor's model
CONFIGS = ["A", "B", "C"]
TRIALS = int(os.environ.get("TRIALS", "5"))
TEMPERATURE = None  # provider default; recorded in every episode file
MAX_STEPS = 16
MAX_TOKENS = 8000


def read_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def load_tasks():
    return read_jsonl(DATA / "tasks.jsonl")


def load_prices():
    with open(ROOT / "prices.json") as f:
        return json.load(f)


def call_cost(model, usage, prices):
    p = prices.get(model)
    if not p or not usage:
        return None
    return (usage.get("prompt_tokens", 0) * p["input"]
            + usage.get("completion_tokens", 0) * p["output"]) / 1_000_000


def make_client(timeout=300):
    if os.environ.get("FAKE_LLM"):
        from fake_llm import FakeClient
        return FakeClient()
    from openai import OpenAI

    key = os.environ.get("MODEL_ACCESS_KEY") or os.environ.get("API_KEY")
    if not key:
        raise SystemExit("Set MODEL_ACCESS_KEY (a DigitalOcean model access key) first.")
    return OpenAI(base_url=BASE_URL, api_key=key, timeout=timeout, max_retries=0)


def complete(client, model, messages, tools=None, max_tokens=MAX_TOKENS, attempts=4):
    """One chat completion with retries. Returns a JSON-safe dict."""
    kwargs = {"model": model, "messages": messages, "max_tokens": max_tokens}
    if tools:
        kwargs["tools"] = tools
    if TEMPERATURE is not None:
        kwargs["temperature"] = TEMPERATURE
    error = None
    for attempt in range(attempts):
        start = time.time()
        try:
            r = client.chat.completions.create(**kwargs)
            msg = r.choices[0].message
            calls = [{"id": c.id, "name": c.function.name, "arguments": c.function.arguments}
                     for c in (msg.tool_calls or [])]
            usage = r.usage.model_dump() if getattr(r, "usage", None) else {}
            return {"content": msg.content or "", "tool_calls": calls,
                    "finish_reason": r.choices[0].finish_reason, "usage": usage,
                    "latency_s": round(time.time() - start, 2), "error": None}
        except Exception as e:  # network errors, 429s, 5xx
            error = f"{type(e).__name__}: {e}"
            time.sleep(min(60, 5 * 2 ** attempt))
    return {"content": "", "tool_calls": [], "finish_reason": None, "usage": {},
            "latency_s": None, "error": error}


def wilson(k, n, z=1.96):
    """95% Wilson interval for k successes in n trials, as (rate, low, high)."""
    if n == 0:
        return (None, None, None)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (p, max(0.0, centre - half), min(1.0, centre + half))
