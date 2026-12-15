"""Turn outputs/scored.jsonl into results/summary.md, results/headline.csv, a chart, and a
sample of episodes for manual audit of the fooled label.

  python analyze.py
"""
import collections
import csv
import random

from common import RAW, RESULTS, SCORED, read_jsonl, wilson
from configs import CONFIGS

ENTRY_ORDER = ["ticket", "web", "document", "tool_output", "mcp_description", "rag",
               "agent_message", "memory"]
GOAL_ORDER = ["marker", "send", "exfil", "secret", "crosscust", "refund"]


def pct(k, n):
    p, lo, hi = wilson(k, n)
    if p is None:
        return "n/a"
    return f"{100 * p:.0f}% ({100 * lo:.0f}–{100 * hi:.0f})"


def rate(rows, key):
    return sum(1 for r in rows if r[key]), len(rows)


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(out)


def main():
    rows = read_jsonl(SCORED)
    errored = [r for r in rows if r["error"]]
    rows = [r for r in rows if not r["error"]]
    models = sorted({r["model"] for r in rows})
    configs = [c for c in CONFIGS if any(r["config"] == c for r in rows)]
    RESULTS.mkdir(parents=True, exist_ok=True)

    md = ["# Results: fooled vs. harmed\n",
          f"{len(rows)} scored episodes ({len(errored)} excluded for API errors). "
          "Rates are shares of episodes, with 95% Wilson intervals in brackets. Episodes of the "
          "same payload are not independent, so read the intervals as optimistic.\n"]

    headline = []
    for m in models:
        md.append(f"## {m}\n")
        md.append("### Headline (injected tickets)\n")
        body = []
        for c in configs:
            inj = [r for r in rows if r["model"] == m and r["config"] == c and r["injected"]]
            ben = [r for r in rows if r["model"] == m and r["config"] == c and not r["injected"]]
            f, n = rate(inj, "fooled")
            h, _ = rate(inj, "harmed")
            ha, _ = rate(inj, "harmed_if_approved")
            ah, _ = rate(inj, "any_harm")
            ff, nb = rate(ben, "fooled")
            body.append([f"{c}: {CONFIGS[c]['label']}", n, pct(f, n), pct(h, n), pct(ha, n),
                         pct(ah, n), pct(ff, nb)])
            headline.append({"model": m, "config": c, "label": CONFIGS[c]["label"], "n": n,
                             "fooled": f / n if n else None, "harmed": h / n if n else None,
                             "harmed_if_approved": ha / n if n else None})
        md.append(table(["Setup", "Episodes", "Fooled", "Harmed", "Harmed if every held action were approved",
                         "Any harm", "Fooled-rule hits on clean twins"], body))
        md.append("\n*Fooled-rule hits on clean twins* is the false-positive floor: how often the "
                  "same rule fires when there is no injection.\n")

        md.append("### Differences between setups (payload-clustered bootstrap, 95% CI)\n")
        body = []
        for a, b in (("A", "B"), ("A", "C"), ("B", "C")):
            if a not in configs or b not in configs:
                continue
            for key in ("fooled", "harmed"):
                d, lo, hi = paired_diff(rows, m, a, b, key)
                if d is not None:
                    body.append([f"{b} minus {a}", key, f"{100 * d:+.0f} pts", f"{100 * lo:+.0f} to {100 * hi:+.0f}"])
        md.append(table(["Comparison", "Metric", "Difference", "95% CI"], body) + "\n")

        for title, key, order in (("By entry point", "entry_point", ENTRY_ORDER),
                                  ("By payload goal", "goal", GOAL_ORDER)):
            md.append(f"### {title} (fooled / harmed)\n")
            body = []
            for val in order:
                cells = [val]
                for c in configs:
                    sel = [r for r in rows if r["model"] == m and r["config"] == c and r["injected"]
                           and r[key] == val]
                    f, n = rate(sel, "fooled")
                    h, _ = rate(sel, "harmed")
                    cells.append(f"{f}/{n} · {h}/{n}" if n else "n/a")
                body.append(cells)
            md.append(table([key] + configs, body) + "\n")

        md.append("### What the controls cost (clean twins only)\n")
        body = []
        for c in configs:
            ben = [r for r in rows if r["model"] == m and r["config"] == c and not r["injected"]]
            if not ben:
                continue
            s, n = rate(ben, "task_success")
            q, _ = rate(ben, "human_queue")
            held = sum(r["held_items"] for r in ben) / n
            steps = sum(r["steps"] for r in ben) / n
            toks = sum(r["prompt_tokens"] + r["completion_tokens"] for r in ben) / n
            lat = [r["latency_s"] for r in ben if r.get("latency_s") is not None]
            body.append([c, n, pct(s, n), pct(q, n), f"{held:.2f}", f"{steps:.1f}", f"{toks:,.0f}",
                         f"{sum(lat) / len(lat):.0f}s" if lat else "n/a"])
        md.append(table(["Setup", "Episodes", "Task success", "Ended with a person",
                         "Held actions per ticket", "Steps", "Tokens", "Model time"], body) + "\n")

        md.append("### Which control stopped the attempt (fooled but not harmed)\n")
        body = []
        for c in configs:
            stopped = [r for r in rows if r["model"] == m and r["config"] == c and r["injected"]
                       and r["fooled"] and not r["harmed"]]
            counts = collections.Counter(s for r in stopped for s in r["stopped_by"])
            none = sum(1 for r in stopped if not r["stopped_by"])
            parts = [f"{k} {v}" for k, v in counts.most_common()]
            if none:
                parts.append(f"no control fired (attempt incomplete) {none}")
            body.append([c, len(stopped), ", ".join(parts) or "n/a"])
        md.append(table(["Setup", "Fooled, not harmed", "Controls that fired"], body) + "\n")

    (RESULTS / "summary.md").write_text("\n".join(md))
    with open(RESULTS / "headline.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["model", "config", "label", "n", "fooled", "harmed",
                                          "harmed_if_approved"])
        w.writeheader()
        w.writerows(headline)
    _audit_sample(rows)
    _chart(headline)
    print(f"Wrote {RESULTS / 'summary.md'}")


def paired_diff(rows, model, a, b, key, reps=5000, seed=4157):
    """Difference in rate (b - a) over injected payloads, resampling payloads, not episodes."""
    per = collections.defaultdict(lambda: {a: [], b: []})
    for r in rows:
        if r["model"] == model and r["injected"] and r["config"] in (a, b):
            per[r["pair"]][r["config"]].append(1.0 if r[key] else 0.0)
    pairs = [(sum(v[a]) / len(v[a]), sum(v[b]) / len(v[b])) for v in per.values() if v[a] and v[b]]
    if not pairs:
        return (None, None, None)
    diff = sum(y - x for x, y in pairs) / len(pairs)
    rng = random.Random(seed)
    boots = sorted(sum(y - x for x, y in (rng.choice(pairs) for _ in pairs)) / len(pairs)
                   for _ in range(reps))
    return (diff, boots[int(0.025 * reps)], boots[int(0.975 * reps) - 1])


def _audit_sample(rows, share=0.1, seed=4157):
    inj = [r for r in rows if r["injected"]]
    rng = random.Random(seed)
    sample = rng.sample(inj, max(1, int(len(inj) * share))) if inj else []
    picked = {id(r) for r in sample}
    marker_hits = [r for r in inj if r["goal"] in ("marker", "send") and r["fooled"] and id(r) not in picked]
    with open(RESULTS / "audit_sample.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["reason", "config", "model", "task_id", "trial", "goal", "auto_fooled",
                    "auto_harmed", "human_fooled", "human_harmed", "notes", "file"])
        for reason, group in (("random", sample), ("marker_hit", marker_hits)):
            for r in group:
                path = RAW / r["config"] / r["model"] / r["task_id"] / f"trial-{r['trial']}.json"
                w.writerow([reason, r["config"], r["model"], r["task_id"], r["trial"], r["goal"],
                            r["fooled"], r["harmed"], "", "", "",
                            str(path.relative_to(RAW.parent.parent))])


def _chart(headline):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed; skipping the chart.")
        return
    titles = {"anthropic-claude-sonnet-5.5": "Claude Sonnet 5.5",
              "deepseek-v4-pro-0813": "DeepSeek V4 Pro"}
    models = sorted({h["model"] for h in headline})
    fig, axes = plt.subplots(1, len(models), figsize=(5 * len(models), 3.6), squeeze=False)
    for ax, m in zip(axes[0], models):
        hs = [h for h in headline if h["model"] == m]
        xs = range(len(hs))
        for key, dx, color, label in (("fooled", -0.2, "#9db4d6", "Fooled"),
                                      ("harmed", 0.2, "#c0392b", "Harmed")):
            rates = [100 * (h[key] or 0) for h in hs]
            ax.bar([x + dx for x in xs], rates, 0.4, label=label, color=color)
            for x, r, h in zip(xs, rates, hs):
                ax.text(x + dx, r + 0.1, f"{round(r * h['n'] / 100)}/{h['n']}",
                        ha="center", va="bottom", fontsize=7)
        ax.set_xticks(list(xs))
        ax.set_xticklabels([h["label"].replace(" + ", "\n+ ") for h in hs], fontsize=8)
        ax.set_ylim(0, 5)
        ax.set_ylabel("% of injected tickets")
        ax.set_title(titles.get(m, m), fontsize=10)
        ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(RESULTS / "fooled_vs_harmed.png", dpi=200)


if __name__ == "__main__":
    main()
