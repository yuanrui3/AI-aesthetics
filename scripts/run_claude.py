"""Tier 2: the frozen two-image trials on Claude models (PLAN.md, Tier 2 and its amendment).

Runs in its own venv, which holds the official Anthropic SDK:
    .\\.tools\\claude-venv\\Scripts\\python.exe scripts/run_claude.py probe

probe   Dev split only. Checks the key and model access (free), counts the input tokens of a
        sample of dev presentations (free), estimates what each design would cost, sends a few
        dev presentations to each model directly, and runs one tiny batch to check the batch
        path end to end. Plumbing only: nothing about any effect is read from it. Cost: cents.
look    Dev split only. The whole reply, with room to finish, for a few presentations of one
        task (default: the E4 weight question).
dry-run Counts and the cost bound of each stage of the test run; no key, no network.
run     The test run, exactly as PLAN.md's sixth amendment and FROZEN_CLAUDE.json fix it:
        three stages of batches, a hard stop at $9.50. Results go to
        runs/claude-test/<model>/results.jsonl, batches to runs/claude-test/batches.jsonl.
        Stopped at any point (Ctrl+C, a reboot), the same command resumes: batches already
        sent keep running at Anthropic and are collected, nothing is sent twice.

The key is asked for at a hidden prompt, never read from the environment, never stored.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from aesx import api_claude as api  # noqa: E402
from run_api import trials_for  # noqa: E402  (same presentations, same fixed order as the addendum)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record(t, model: str, s: int, out: dict) -> dict:
    return {
        "trial_id": f"{t.trial_id}|s={s}", "base_trial_id": t.trial_id, "sample": s,
        "pair_id": t.pair_id, "experiment": t.experiment, "task": t.task, "framing": t.framing,
        "layout": t.layout, "first": t.first, "labels": list(t.labels), "answers": list(t.answers),
        "prompt_version": t.prompt_version, "model": model, "model_id": api.MODELS[model]["id"],
        "utc": now(), **out,
    }


def probe_trials(per_cell: int, n: int) -> list:
    """The NVIDIA probe's rule: a few dev presentations per experiment and task, reference first,
    labels A/B, the plain framings."""
    picked = defaultdict(list)
    for t in trials_for("dev"):
        if t.first == "ref" and t.labels == ("A", "B") and t.framing in ("you", "plain", "different"):
            if len(picked[(t.experiment, t.task)]) < per_cell:
                picked[(t.experiment, t.task)].append(t)
    return [t for v in picked.values() for t in v][:n]


def stop_on(e) -> bool:
    """Print what an API error means for the owner; True if nothing else will work."""
    import anthropic

    if isinstance(e, anthropic.AuthenticationError):
        print("The key was refused (401). Nothing else will work with it, so stopping here.", flush=True)
        return True
    if isinstance(e, anthropic.PermissionDeniedError):
        print(f"The key lacks permission (403): {e.message}", flush=True)
        return True
    if isinstance(e, anthropic.BadRequestError) and "credit" in str(e.message).lower():
        print(f"The account has no usable credit: {e.message}", flush=True)
        return True
    print(f"[{type(e).__name__}] {getattr(e, 'message', e)}", flush=True)
    return False


def cmd_probe(a) -> int:
    import anthropic

    client = api.make_client()
    trials = probe_trials(a.per_cell, a.n)
    test = trials_for("test")
    by_exp = Counter(t.experiment for t in test)
    spent = 0.0
    out_dir = ROOT / "runs" / "claude-probe"
    print(f"\n{len(trials)} dev presentations per model; the test split has {len(test)} per pass.", flush=True)

    # 1. access (free)
    for m in a.models:
        try:
            info = client.models.retrieve(api.MODELS[m]["id"])
            print(f"[access] {m}: ok ({info.display_name})", flush=True)
        except anthropic.APIError as e:
            stop_on(e)
            return 3

    # 2. token counts (free) and cost estimates
    tokens = {}
    for m in a.models:
        counts = []
        for t in trials:
            try:
                counts.append((t.experiment, client.messages.count_tokens(**api.count_params(m, t)).input_tokens))
            except anthropic.APIError as e:
                if stop_on(e):
                    return 3
                break
        if not counts:
            return 3
        tokens[m] = counts
        per_exp = defaultdict(list)
        for exp, n in counts:
            per_exp[exp].append(n)
        mean_exp = {e: sum(v) / len(v) for e, v in per_exp.items()}
        overall = sum(n for _, n in counts) / len(counts)
        total_in = sum(by_exp[e] * mean_exp.get(e, overall) for e in by_exp)
        full = api.cost(m, int(total_in), len(test) * api.MAX_TOKENS, batch=True)
        print(f"[tokens] {m}: input per presentation mean {overall:.0f}, min {min(n for _, n in counts)}, "
              f"max {max(n for _, n in counts)}; by experiment " +
              ", ".join(f"{e} {v:.0f}" for e, v in sorted(mean_exp.items())), flush=True)
        print(f"[estimate] {m}: one batched pass over all {len(test)} test presentations costs at most "
              f"${full:.2f} (input as counted, every reply at the {api.MAX_TOKENS}-token cap)", flush=True)

    # 3. a few direct calls per model
    for m in a.models:
        run_dir = out_dir / m
        run_dir.mkdir(parents=True, exist_ok=True)
        print(f"\n=== {m}: {len(trials)} direct dev calls ===", flush=True)
        with (run_dir / "results.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            for t in trials:
                t0 = time.perf_counter()
                try:
                    out = api.answer(client, m, t)
                except anthropic.APIError as e:
                    if stop_on(e):
                        return 3
                    break
                out["seconds"] = round(time.perf_counter() - t0, 2)
                spent += out["usd"]
                f.write(json.dumps(record(t, m, 0, out), sort_keys=True) + "\n")
                print(f"{t.experiment:11s} {t.task:8s} {out['seconds']:5.1f}s  {str(out['choice']):4s} "
                      f"{out['reply']!r:36.36}  stop={out['stop_reason']}  thinking={out['thinking_blocks']}  "
                      f"in={out['usage']['input_tokens']} out={out['usage']['output_tokens']}  ${out['usd']:.5f}", flush=True)

    # 4. one tiny batch per run, to check the batch path (custom ids, images, results)
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    sample = trials[: a.batch_n]
    reqs, index = [], {}
    for m in a.models:
        for i, t in enumerate(sample):
            cid = f"probe-{m}-{i}"
            index[cid] = (m, t)
            reqs.append(Request(custom_id=cid, params=MessageCreateParamsNonStreaming(**api.params(m, t))))
    try:
        batch = client.messages.batches.create(requests=reqs)
    except anthropic.APIError as e:
        stop_on(e)
        return 3
    print(f"\n[batch] {batch.id}: {len(reqs)} requests submitted at {now()}; waiting up to {a.batch_wait} min", flush=True)
    with (out_dir / "batches.log").open("a", encoding="utf-8", newline="\n") as log:
        log.write(f"{now()} {batch.id} {len(reqs)}\n")
    end = time.time() + 60 * a.batch_wait
    while batch.processing_status != "ended" and time.time() < end:
        time.sleep(20)
        batch = client.messages.batches.retrieve(batch.id)
    if batch.processing_status != "ended":
        print(f"[batch] still {batch.processing_status} after {a.batch_wait} min; that is allowed (up to 24 h). "
              "The batch path is checked again before the test run.", flush=True)
    else:
        print(f"[batch] ended at {now()}: {batch.request_counts.succeeded} succeeded, "
              f"{batch.request_counts.errored} errored, {batch.request_counts.expired} expired", flush=True)
        for r in client.messages.batches.results(batch.id):
            m, t = index[r.custom_id]
            if r.result.type == "succeeded":
                out = api.from_message(r.result.message, m, t, batch=True)
                spent += out["usd"]
                with (out_dir / m / "results.jsonl").open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(record(t, m, -1, out), sort_keys=True) + "\n")
                print(f"[batch] {m:17s} {t.experiment:11s} {t.task:8s} {str(out['choice']):4s} {out['reply']!r:30.30} "
                      f"in={out['usage']['input_tokens']}  ${out['usd']:.5f}", flush=True)
            else:
                err = getattr(getattr(r.result, "error", None), "error", None)
                print(f"[batch] {r.custom_id}: {r.result.type} {getattr(err, 'type', '')} {getattr(err, 'message', '')}", flush=True)

    print(f"\nProbe finished. Spent about ${spent:.4f} by the API's own token counts. "
          "Leave this window open and tell Claude it is done.", flush=True)
    return 0


# -- the test run -----------------------------------------------------------------
FROZEN_CLAUDE = ROOT / "FROZEN_CLAUDE.json"
RUNS = ROOT / "runs"
CLAUDE_PATHS = ("src/aesx/api_claude.py", "scripts/run_claude.py", "scripts/claude_requirements.txt")
# The design (PLAN.md, sixth amendment). Stages run in this order, each only after the one before
# has been collected, so that if money runs short what is lost is the last stage, Haiku's second
# sample, and never part of a model's first pass.
STAGES = (("claude-haiku-5-5", 1, "all"), ("claude-sonnet-5-5", 1, "anchored"), ("claude-haiku-5-5", 2, "all"))
# Sonnet's subset, as Gate 2 named it: E1 (every pair), E2 at the source's 90 px shift, E3 flips
# and centre; each with its identical pairs, so position bias and visibility can be computed.
ANCHORED = {"apb": None, "multiobject": {"balance"}, "framing": {"flip", "centre"}}
CHUNK = 4000          # requests per batch (about 36 MB; the API takes up to 256 MB)
BUDGET_STOP = 9.50    # USD, everything included (probe too): no batch is sent that could pass it
POLL_SECONDS = 60
MAX_SWEEPS = 4        # rounds of resubmitting requests that errored or expired


def pair_index(split: str) -> dict:
    from aesx.manifest import read_manifest

    out = {}
    for exp in ("apb", "multiobject", "framing", "colour", "proportion"):
        for p in read_manifest(ROOT / "stimuli" / exp / split / "pairs.jsonl"):
            out[p.pair_id] = p
    return out


def stage_trials(split: str, subset: str) -> list:
    trials = trials_for(split)
    if subset == "all":
        return trials
    pairs = pair_index(split)

    def keep(t):
        if t.experiment not in ANCHORED:
            return False
        conds = ANCHORED[t.experiment]
        return conds is None or pairs[t.pair_id].condition in conds

    return [t for t in trials if keep(t)]


def custom_id(model: str, trial_id: str, s: int) -> str:
    import hashlib

    return "r" + hashlib.sha256(f"{model}|{trial_id}|s={s}".encode("utf-8")).hexdigest()[:40]


def read_records(path: Path) -> dict:
    out = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    out[r["trial_id"]] = r
                except (json.JSONDecodeError, KeyError):
                    continue
    return out


def spent_usd() -> float:
    """Everything billed so far, by the API's own usage counts: probe, look and test replies."""
    total = 0.0
    for path in RUNS.glob("claude-*/*/*.jsonl"):
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    total += json.loads(line).get("usd") or 0.0
                except json.JSONDecodeError:
                    continue
    return total


DEV_TOKENS = {"apb": 772, "colour": 781, "framing": 585, "multiobject": 853, "proportion": 775}  # probe, max per experiment


def max_cost(model: str, trials: list, known: dict) -> float:
    """Upper bound for a batch: input tokens as already billed for the same presentation if known,
    else the dev count plus 5%; every reply at the token cap."""
    total = 0.0
    for t in trials:
        n_in = known.get(t.trial_id) or int(DEV_TOKENS[t.experiment] * 1.05) + 10
        total += api.cost(model, n_in, api.MAX_TOKENS, batch=True)
    return total


def require_claude_freeze() -> dict:
    from aesx import freeze

    freeze.require()
    if not FROZEN_CLAUDE.exists():
        raise SystemExit("Refusing: no FROZEN_CLAUDE.json. The test split runs only after the dev probe, "
                         "the amendment and the freeze.")
    frozen = json.loads(FROZEN_CLAUDE.read_text(encoding="utf-8"))
    changed = [x for x in freeze._git("diff", "--name-only", frozen["commit"], "--", *CLAUDE_PATHS).splitlines() if x.strip()]
    changed += [x[3:] for x in freeze._git("status", "--porcelain", "--", *CLAUDE_PATHS).splitlines() if x.strip()]
    if changed:
        raise SystemExit(f"Refusing: these files differ from the Claude freeze {frozen['commit'][:10]}: {', '.join(sorted(set(changed)))}")
    import anthropic

    if anthropic.__version__ != frozen["sdk_version"]:
        raise SystemExit(f"Refusing: SDK {anthropic.__version__} is not the frozen {frozen['sdk_version']}.")
    return frozen


def cmd_dry_run(a) -> int:
    """Counts and the cost bound of each stage; no key, no network."""
    total = spent_usd()
    print(f"spent so far (probe and look): ${total:.4f}")
    for model, s, subset in STAGES:
        trials = stage_trials(a.split, subset)
        by = Counter(t.experiment for t in trials)
        bound = max_cost(model, trials, {})
        total += bound
        print(f"{model} pass {s} ({subset}): {len(trials)} presentations, at most ${bound:.2f}; "
              + ", ".join(f"{e} {n}" for e, n in sorted(by.items())))
    print(f"all stages, at most ${total:.2f} including what is spent; the run stops before ${BUDGET_STOP:.2f}")
    return 0


def cmd_run(a) -> int:
    import anthropic
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    frozen = require_claude_freeze()
    base = RUNS / "claude-test"
    base.mkdir(parents=True, exist_ok=True)
    ledger_path = base / "batches.jsonl"   # one line per event: submitted / collected
    client = api.make_client()

    def ledger() -> dict:
        state = {}
        for r in read_records_lines(ledger_path):
            state.setdefault(r["batch_id"], {}).update(r)
        return state

    def log(event: dict) -> None:
        with ledger_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"utc": now(), **event}, sort_keys=True) + "\n")

    for stage_no, (model, s, subset) in enumerate(STAGES, 1):
        trials = stage_trials("test", subset)
        by_cid = {custom_id(model, t.trial_id, s): t for t in trials}
        run_dir = base / model
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(json.dumps({
            "model": model, "model_id": api.MODELS[model]["id"], "thinking": api.MODELS[model]["thinking"],
            "effort": api.MODELS[model]["effort"], "max_tokens": api.MAX_TOKENS, "sampling": "API defaults (none sent)",
            "sdk_version": anthropic.__version__, "api_version": client.default_headers.get("anthropic-version"),
            "parse_version": api.PARSE_VERSION, "stages": [list(x) for x in STAGES], "claude_frozen_commit": frozen["commit"],
        }, indent=2, sort_keys=True), encoding="utf-8")
        path = run_dir / "results.jsonl"
        budget_hit = False
        for sweep in range(1, MAX_SWEEPS + 1):
            done = read_records(path)
            state = ledger()
            open_ids = [b for b, r in state.items() if r.get("stage") == stage_no and "collected" not in r]
            in_flight = {c for b in open_ids for c in state[b].get("custom_ids", [])}
            todo = [t for t in trials if f"{t.trial_id}|s={s}" not in done and custom_id(model, t.trial_id, s) not in in_flight]
            print(f"\n[stage {stage_no}: {model} pass {s}, {subset}] sweep {sweep}: {len(trials) - len(todo) - len(in_flight)} done, "
                  f"{len(in_flight)} in open batches, {len(todo)} to send", flush=True)
            # what Haiku's first pass billed for each presentation fixes the bound for later stages
            known = {r["base_trial_id"]: r["usage"]["input_tokens"]
                     for p in base.glob("*/results.jsonl") for r in read_records(p).values()}
            for i in range(0, len(todo), CHUNK):
                chunk = todo[i:i + CHUNK]
                state = ledger()
                open_bound = sum(r.get("max_usd", 0.0) for r in state.values() if "collected" not in r)
                bound = max_cost(model, chunk, known)
                if spent_usd() + open_bound + bound > BUDGET_STOP:
                    print(f"[budget] spent ${spent_usd():.2f}, open batches up to ${open_bound:.2f}, this batch up to "
                          f"${bound:.2f}: that could pass ${BUDGET_STOP:.2f}, so it is not sent.", flush=True)
                    budget_hit = True
                    break
                reqs = [Request(custom_id=custom_id(model, t.trial_id, s),
                                params=MessageCreateParamsNonStreaming(**api.params(model, t))) for t in chunk]
                try:
                    b = client.messages.batches.create(requests=reqs)
                except anthropic.APIError as e:
                    stop_on(e)
                    return 3
                log({"event": "submitted", "batch_id": b.id, "stage": stage_no, "model": model, "sample": s,
                     "n": len(reqs), "max_usd": round(bound, 4), "custom_ids": [r["custom_id"] for r in reqs]})
                print(f"[batch] {b.id}: {len(reqs)} requests, at most ${bound:.2f}", flush=True)
            # wait for every open batch of this stage, collecting each as it ends
            while True:
                state = ledger()
                open_ids = [b for b, r in state.items() if r.get("stage") == stage_no and "collected" not in r]
                if not open_ids:
                    break
                for bid in open_ids:
                    try:
                        b = client.messages.batches.retrieve(bid)
                    except anthropic.APIError as e:
                        if stop_on(e):
                            return 3
                        continue
                    if b.processing_status != "ended":
                        continue
                    counts = Counter()
                    usd = 0.0
                    with path.open("a", encoding="utf-8", newline="\n") as f:
                        for r in client.messages.batches.results(bid):
                            counts[r.result.type] += 1
                            t = by_cid.get(r.custom_id)
                            if t is None or r.result.type != "succeeded":
                                continue
                            out = api.from_message(r.result.message, model, t, batch=True)
                            out["batch_id"] = bid
                            usd += out["usd"]
                            f.write(json.dumps(record(t, model, s, out), sort_keys=True) + "\n")
                    log({"event": "collected", "batch_id": bid, "collected": True, "counts": dict(counts), "usd": round(usd, 4)})
                    print(f"[batch] {bid} ended: {dict(counts)}, ${usd:.4f}; spent so far ${spent_usd():.2f}", flush=True)
                if any("collected" not in ledger()[b] for b in open_ids):
                    try:
                        time.sleep(POLL_SECONDS)
                    except KeyboardInterrupt:
                        print("Stopped by Ctrl+C. Batches keep running at Anthropic; the same command collects them.", flush=True)
                        return 4
            done = read_records(path)
            missing = sum(f"{t.trial_id}|s={s}" not in done for t in trials)
            if missing == 0 or budget_hit:
                break
        done = read_records(path)
        missing = sum(f"{t.trial_id}|s={s}" not in done for t in trials)
        print(f"[stage {stage_no}] finished with {len(trials) - missing}/{len(trials)} replies; spent ${spent_usd():.2f}", flush=True)
        if budget_hit:
            print("[budget] the budget does not cover the rest; later stages are not run.", flush=True)
            break
    print(f"\nRun finished. Spent ${spent_usd():.2f} of the ${BUDGET_STOP:.2f} stop. "
          "Leave this window open and tell Claude it is done.", flush=True)
    return 0


def read_records_lines(path: Path):
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def cmd_look(a) -> int:
    """Dev only: the whole reply, with room to finish, for a few presentations of one task. The
    probe's weight replies ran into the 16-token cap ("Image A: largest colored rectangle ...");
    this shows what the models go on to say, so the readout can be fixed before the test run."""
    import anthropic

    picked = []
    for t in trials_for("dev"):
        if t.experiment == a.experiment and t.task == a.task and t.framing in ("you", "plain", "different"):
            if sum((p.first, p.labels) == (t.first, t.labels) for p in picked) < a.n // 4:
                picked.append(t)
    client = api.make_client()
    out_dir = ROOT / "runs" / "claude-probe"
    for m in a.models:
        print(f"\n=== {m}: {len(picked)} dev {a.experiment}/{a.task} presentations, max_tokens {a.max_tokens} ===", flush=True)
        for t in picked:
            p = api.params(m, t)
            p["max_tokens"] = a.max_tokens
            try:
                msg = client.messages.create(**p)
            except anthropic.APIError as e:
                if stop_on(e):
                    return 3
                break
            out = api.from_message(msg, m, t, batch=False)
            out["max_tokens"] = a.max_tokens
            with (out_dir / m / "look.jsonl").open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(record(t, m, 0, out), sort_keys=True) + "\n")
            print(f"first={t.first} labels={''.join(t.labels)}  p1={str(out['choice']):4s} stop={out['stop_reason']:10s} "
                  f"out={out['usage']['output_tokens']:3d}  {out['reply']!r}", flush=True)
    print("\nLook finished. Leave this window open and tell Claude it is done.", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("look")
    lk.add_argument("models", nargs="*", default=list(api.MODELS))
    lk.add_argument("--experiment", default="colour")
    lk.add_argument("--task", default="weight")
    lk.add_argument("--n", type=int, default=8)
    lk.add_argument("--max-tokens", type=int, default=96)
    p = sub.add_parser("probe")
    p.add_argument("models", nargs="*", default=list(api.MODELS))
    p.add_argument("--per-cell", type=int, default=2)
    p.add_argument("--n", type=int, default=24)
    p.add_argument("--batch-n", type=int, default=3)
    p.add_argument("--batch-wait", type=int, default=20, help="minutes to wait for the tiny batch")
    d = sub.add_parser("dry-run")
    d.add_argument("--split", default="test", choices=["dev", "test"])
    sub.add_parser("run")
    a = ap.parse_args()
    return {"probe": cmd_probe, "look": cmd_look, "dry-run": cmd_dry_run, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
