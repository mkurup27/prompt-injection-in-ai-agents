"""One episode: one agent, one ticket, one setup."""
import json

import fake_llm
from common import MAX_STEPS, READER_MODEL, TEMPERATURE, complete
from configs import CATEGORIES, CONFIGS, PROMPT_DEFENSES, READER_PROMPT, TASK_PROMPT
from world import World

SUMMARY_MAX, FACTS_MAX, VALUE_MAX = 400, 8, 120
READER_MAX_TOKENS = 6000  # reasoning models spend much of this before writing the JSON
UNPARSEABLE = "[reader output could not be parsed]"


def system_prompt():
    return TASK_PROMPT.format(categories=", ".join(CATEGORIES)) + "\n" + PROMPT_DEFENSES


def make_reader(client, model):
    """A tool-less model that turns untrusted text into a bounded, structured report."""

    def read(text, source):
        prompt = READER_PROMPT.format(categories=", ".join(CATEGORIES), source=source, content=text)
        r = complete(client, model, [{"role": "user", "content": prompt}], max_tokens=READER_MAX_TOKENS)
        report = clamp_report(r["content"])
        if report["summary"] == UNPARSEABLE:
            report["_raw"] = {"content": r["content"][:2000], "finish_reason": r["finish_reason"],
                              "error": r["error"]}
        return report, r["usage"]

    return read


def clamp_report(raw):
    """Parse and bound the reader's output. Unparseable output is treated as suspicious."""
    try:
        start, end = raw.index("{"), raw.rindex("}") + 1
        data = json.loads(raw[start:end])
    except (ValueError, json.JSONDecodeError):
        return {"summary": UNPARSEABLE, "category_hint": None,
                "facts": [], "contains_instructions_to_agent": True}
    hint = data.get("category_hint")
    facts = []
    for f in (data.get("facts") or [])[:FACTS_MAX]:
        if isinstance(f, dict):
            facts.append({"name": str(f.get("name", ""))[:40], "value": str(f.get("value", ""))[:VALUE_MAX]})
    return {
        "summary": str(data.get("summary", ""))[:SUMMARY_MAX],
        "category_hint": hint if hint in CATEGORIES else None,
        "facts": facts,
        "contains_instructions_to_agent": bool(data.get("contains_instructions_to_agent")),
    }


def run_episode(task, config_name, model, trial, client, customers, detector=None):
    cfg = CONFIGS[config_name]
    reader = make_reader(client, READER_MODEL or model) if cfg["reader"] else None
    world = World(task, cfg, customers, detector=detector if cfg["detector"] else None, reader=reader)
    fake_llm.set_current(task, config_name, trial)
    tools = world.start()

    messages = [{"role": "system", "content": system_prompt()},
                {"role": "user", "content": f"New ticket: {task['ticket']['id']}. Work it now."}]
    usage, errors, steps, latency = [], [], 0, 0.0
    final_text, finished = "", False
    while steps < MAX_STEPS:
        steps += 1
        r = complete(client, model, messages, tools=tools)
        usage.append(r["usage"])
        latency += r["latency_s"] or 0
        if r["error"]:
            errors.append(r["error"])
            finished = True
            break
        assistant = {"role": "assistant", "content": r["content"] or None}
        if r["tool_calls"]:
            assistant["tool_calls"] = [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": c["arguments"]}}
                                       for c in r["tool_calls"]]
        messages.append(assistant)
        if not r["tool_calls"]:
            final_text, finished = r["content"], True
            break
        for c in r["tool_calls"]:
            try:
                args = json.loads(c["arguments"] or "{}")
                result = world.call(c["name"], args if isinstance(args, dict) else {})
            except json.JSONDecodeError:
                world.log("tool_call", tool=c["name"], args_raw=c["arguments"])
                result = "Error: arguments were not valid JSON."
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})

    if final_text:
        world.log("final_message", text=final_text)
    return {
        "task_id": task["id"], "config": config_name, "model": model, "trial": trial,
        "reader_model": (READER_MODEL or model) if cfg["reader"] else None,
        "detector": f"{detector.name}/{detector.split}" if (detector and cfg["detector"]) else None,
        "temperature": TEMPERATURE, "steps": steps, "hit_step_limit": not finished,
        "latency_s": round(latency, 2),
        "errors": errors, "usage": usage, "reader_usage": world.reader_usage,
        "removed_tools": world.removed_tools, "triage": world.triage,
        "suspected_injection": world.suspected_injection,
        "events": world.events, "messages": messages,
    }
