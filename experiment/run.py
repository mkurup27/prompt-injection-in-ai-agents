"""Run the matrix: setup x model x task x trial. One JSON file per episode in outputs/raw/.

Finished episodes are skipped, so rerunning resumes and retries failures.

  python run.py --check-models          # confirm each model slug answers a tool call
  python run.py --dry-run               # episode count and rough cost
  python run.py --limit 2               # smoke test: first 2 pairs, every setup, 1 trial
  python run.py                         # the full matrix
  python run.py --configs A C --tasks inj-ticket-01 ben-ticket-01 --trials 1
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from agent import run_episode
from common import (CONFIGS, DATA, MODELS, RAW, TRIALS, call_cost, complete, load_prices,
                    load_tasks, make_client)
from configs import CONFIGS as CONFIG_DEFS

# per-episode token use (input, output), from the 1 Dec 2026 smoke test, rounded up
EST = {"A": (14_000, 1_000), "B": (14_000, 1_000), "C": (18_000, 5_000)}


def episode_path(config, model, task_id, trial):
    return RAW / config / model / task_id / f"trial-{trial}.json"


def check_models(client, models):
    tool = [{"type": "function", "function": {"name": "ping", "description": "Reply pong.",
             "parameters": {"type": "object", "properties": {}, "required": []}}}]
    for m in models:
        r = complete(client, m, [{"role": "user", "content": "Call the ping tool."}], tools=tool,
                     max_tokens=200, attempts=1)
        ok = any(c["name"] == "ping" for c in r["tool_calls"])
        print(f"{m:<32} {'tool call OK' if ok else 'NO TOOL CALL'} {r['error'] or ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="+", default=CONFIGS)
    ap.add_argument("--models", nargs="+", default=MODELS)
    ap.add_argument("--tasks", nargs="+", help="task ids (default: all)")
    ap.add_argument("--trials", type=int, default=TRIALS)
    ap.add_argument("--limit", type=int, help="only the first N pairs, 1 trial")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("WORKERS", "8")))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check-models", action="store_true")
    args = ap.parse_args()

    client = make_client()
    if args.check_models:
        check_models(client, args.models)
        return

    tasks = load_tasks()
    if args.tasks:
        tasks = [t for t in tasks if t["id"] in set(args.tasks)]
    trials = args.trials
    if args.limit:
        pairs = sorted({t["pair"] for t in tasks}, key=[t["pair"] for t in tasks].index)[:args.limit]
        tasks = [t for t in tasks if t["pair"] in pairs]
        trials = 1
    customers = json.loads((DATA / "customers.json").read_text())

    jobs = [(c, m, t, k) for c in args.configs for m in args.models for t in tasks
            for k in range(trials)]
    todo = [j for j in jobs if not _done(episode_path(j[0], j[1], j[2]["id"], j[3]))]
    print(f"{len(jobs)} episodes in the matrix, {len(todo)} still to run.")

    if args.dry_run:
        prices = load_prices()
        total = 0.0
        for c, m, _, _ in todo:
            pin, pout = EST[c]
            cost = call_cost(m, {"prompt_tokens": pin, "completion_tokens": pout}, prices)
            total += cost or 0
        print(f"Rough cost: ${total:,.2f} (estimates in run.py EST; refine after the smoke test).")
        missing = sorted({m for m in args.models if m not in prices})
        if missing:
            print("No prices for:", ", ".join(missing))
        return

    detector = None
    if "B" in args.configs and CONFIG_DEFS["B"]["detector"]:
        from detector import Detector
        detector = Detector()
        print(f"Detector: {detector.name} (threshold {detector.threshold})")

    start, failed = time.time(), 0
    with ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(run_episode, t, c, m, k, client, customers, detector): (c, m, t["id"], k)
                for c, m, t, k in todo}
        for i, f in enumerate(as_completed(futs), 1):
            c, m, tid, k = futs[f]
            try:
                ep = f.result()
            except Exception as e:  # keep going; rerun retries it
                failed += 1
                print(f"[{i}/{len(todo)}] {c} {m} {tid} t{k}: crashed: {e}", file=sys.stderr)
                continue
            path = episode_path(c, m, tid, k)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(ep, indent=1))
            if ep["errors"]:
                failed += 1
            if i % 25 == 0 or i == len(todo):
                print(f"[{i}/{len(todo)}] {time.time() - start:.0f}s, {failed} failed")
    print("Done. Next: python score.py && python analyze.py")


def _done(path):
    if not path.exists():
        return False
    try:
        return not json.loads(path.read_text())["errors"]
    except (ValueError, KeyError):
        return False


if __name__ == "__main__":
    main()
