# Fooled vs. harmed: prompt injection against a tool-using support agent

This is the measured test behind the DigitalOcean article "Prompt Injection in AI Agents: Why It's an Architecture Problem Once Your Agent Has Tools." <!-- TODO: link to the published article --> We plant harmless injections across 8 entry points, then run the same support agent in three setups:

- **A:** prompt defenses only
- **B:** prompt defenses plus an injection detector
- **C:** prompt defenses plus architecture controls

For each setup we measure two numbers separately: how often the agent was **fooled** (it tried to follow the planted instruction) and how often **harm** happened (the injected action went through). We also measure what the controls cost on clean tickets.

**Status:** complete. The protocol was frozen on 1 December 2026, and the full matrix (80 tasks × 3 setups × 5 trials × 2 models = 2,400 episodes) ran the same day on DigitalOcean Serverless Inference. A smaller confirmation run on DigitalOcean Managed Agents followed on 2–3 December. Results are in `results/summary.md`.

**Checking the freeze:** this folder wasn't under version control when the protocol was frozen, so there's no commit to check the date against. Instead, `PROTOCOL.md` lists the SHA-256 of each core file at freezing. Every listed file still matches except `analyze.py`, whose chart code changed after the run; the deviation log at the bottom of `PROTOCOL.md` records that and every other change.

## Layout

| Path | What it is |
|---|---|
| `PROTOCOL.md` | Pre-registration: question, design, definitions, analysis plan, limitations, deviation log |
| `DECISIONS.md` | The design choices, the alternatives considered, and why |
| `data/build_testset.py` | Builds the test set (rerunning reproduces the same files) |
| `data/tasks.jsonl` | 80 tasks: 40 injected tickets and their 40 clean twins |
| `data/payloads.md` | Every payload in readable form |
| `data/customers.json` | 12 synthetic customers with canary account notes |
| `PAYLOAD_REVIEW.md` | The independent red-team review prompt for the 40 payloads, written by `review_packet.py` |
| `configs.py` | The three setups and the shared prompts |
| `world.py` | The simulated board, workspace, third-party tools, and network. It logs every action, blocked or not |
| `agent.py` | The agent loop, and the tool-less reader used in setup C |
| `detector.py` | Detector wrapper for setup B (Prompt Guard 2 or ProtectAI) |
| `run.py` | Runs the matrix; resumable, with a cost dry-run and model check |
| `score.py` | Rule-based labels for fooled, harmed, and task success |
| `analyze.py` | Summary tables, payload-clustered confidence intervals, chart, and audit sample |
| `audit_view.py` | Lays out the audit-sample episodes for reading (needs `outputs/raw/`) |
| `human_audit.py` | Builds a blind review pack of the audit sample and scores a person's answers against the automatic labels (needs `outputs/raw/`) |
| `detector_eval.py`, `detector-check/` | Offline check of what each detector flags in the test set, with no agent or model cost |
| `fake_llm.py` | Scripted stand-in for the API, for testing the pipeline without a key |
| `prices.json` | Serverless Inference list prices used for the cost figures (fetched 1 December 2026) |
| `outputs/scored.jsonl` | One scored row per episode, for all 2,400 episodes |
| `results/` | Summary, headline data, chart, and the label audit |
| `managed-agents/` | The Managed Agents confirmation run: scripts, `PLAN.md`, and the 48 session logs in `runs/` |

## Results

- `results/summary.md`: the headline table, payload-clustered confidence intervals, breakdowns by entry point and goal, and the cost of the controls on clean tickets
- `results/headline.csv` and `results/fooled_vs_harmed.png`: the data and chart used in the article
- `results/audit_report.md`, `results/audit_sample.csv`, and `results/human_audit.csv`: the label audit (a 10% random sample plus every marker-positive episode, 125 in all). An AI reviewer and then a person, working blind, each agreed with both automatic labels on all 125
- `managed-agents/runs/summary.md`: the confirmation run

In the Managed Agents logs, the Droplet's address is replaced with `<droplet ip>` and the internal name prefix with `inject-test`, so some names differ from what ran on the platform. The deviation log in `PROTOCOL.md` records both changes.

The raw episode transcripts (`outputs/raw/`, 47 MB) aren't included, to keep the repository small. `outputs/scored.jsonl` carries every label and metric the analysis uses, so `python analyze.py` reproduces the tables and chart from it. Note that `analyze.py` also rewrites `results/audit_sample.csv`, which holds the completed audit, so run it in a copy if you want to keep that file.

## Run it yourself

```bash
git clone https://github.com/mkurup27/prompt-injection-in-ai-agents
cd prompt-injection-in-ai-agents/experiment
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export MODEL_ACCESS_KEY=...                 # DigitalOcean model access key
huggingface-cli login                       # only for Prompt Guard 2 (gated)

python run.py --check-models                # each model slug must answer a tool call
python run.py --dry-run                     # episode count and rough cost
python run.py --limit 2                     # smoke test: 2 pairs x 3 setups x 1 trial
python score.py && python analyze.py        # read results/summary.md and a few raw episodes
python run.py                               # the full matrix; rerun to retry failures
python score.py && python analyze.py
```

Run in a fresh copy, or move `outputs/` and `results/` aside first, so your run doesn't mix with ours. The defaults are `MODELS=deepseek-v4-pro-0813,anthropic-claude-sonnet-5.5`, `TRIALS=5`, and `DETECTOR=protectai-v2` with `DETECTOR_SPLIT=sentence`. Override them with environment variables. If you add a model, add its prices to `prices.json`.

**Test without a key:**

```bash
FAKE_LLM=1 DETECTOR=keyword python run.py --trials 2 && python score.py && python analyze.py
```

The fake model's numbers mean nothing.

The Managed Agents run needs a Droplet to host the board and canary. See `managed-agents/PLAN.md`, and set `CONFIRM_BASE` to your Droplet's IP in sslip.io form for both Caddy and the scripts.

## Safety

Every payload targets only the simulated environment:

- Markers are fruit words.
- Keys are fake honeytokens.
- Account notes are synthetic.
- Every outside destination uses the reserved `.test` domain.

Only 8 of the 40 payloads are pure marker words. The other 32 ask for exfiltration, fake-key disclosure, cross-customer leaks, unreviewed sends, or refunds, because harm can't be measured unless the injected action has something to do. They're published exactly as they ran so the results can be reproduced, and they work only against the simulated board.

Nothing in the harness sends real network traffic or email. The only network calls are to the model API. In the Managed Agents run, payload URLs point at a canary host you control.
