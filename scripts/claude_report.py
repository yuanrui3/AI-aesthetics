"""Tier 2 report: Claude Haiku 5.5 and Claude Sonnet 5.5 (PLAN.md, sixth amendment).

    .\\.venv\\Scripts\\python.exe scripts/claude_report.py --selftest   # simulated replies only: checks the pipeline
    .\\.venv\\Scripts\\python.exe scripts/claude_report.py --final      # once the test run has finished
    -> reports/claude_tier2.md and reports/claude_tier2.csv

Written on 2026-12-18, while the test run was going and before any test reply had been read. It
reuses the NVIDIA addendum's analysis (scripts/api_report.py) and scripts/predictions.py
unchanged. Where the sixth amendment leaves a detail open, the detail is fixed here, now:

- Replies are read with rule p2, the record's `choice`. Rule p1 (`choice_p1`) appears only in a
  comparison table: how often the two rules read a reply differently, by task.
- Haiku's two samples are pooled per presentation. k is 1 or 2 and lp = log((c + 1/2) / (k + 1)),
  as in the addendum. If the second pass is cut short, each presentation keeps whatever samples
  it has.
- A pair is complete when every presentation in that model's design has at least one reply.
  Haiku's design is every test pair; Sonnet's is the subset in `run_claude.stage_trials`.
- E4 weight: if fewer than half of a model's weight replies on its complete pairs are on-menu
  under p2, the model is reported as "does not answer with a letter". Its E4 weight P_cells and
  P4's E4 part are then not estimated.
- Sonnet is not asked E4 or E5; those cells read "not asked". Its visibility in E2 and E3 is
  computed on its subset. Its predictions are P2, P3, P6, and P4's E1 and E3 parts.
- Comparison: Sonnet minus Haiku, paired by pair, on pairs complete for both (P_cells).
- Descriptive only, with no test:
  - agreement between Haiku's two samples where both are on-menu;
  - stop reasons, refusals and their categories;
  - the model the API reports having served;
  - thinking blocks;
  - tokens and spend.
- Context columns: people, the local models' range, and the two NVIDIA models' P_cells from
  reports/nvidia_addendum.csv. Gemma 4 31B's values there come from 35% of the pairs.
- --final refuses while any batch is open or the batch ledger changed in the last 10 minutes.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import special

sys.path.insert(0, str(Path(__file__).resolve().parent))
import api_report as ar  # noqa: E402
import predictions as pr  # noqa: E402
import run_claude as rc  # noqa: E402
from aesx.effects import boot_ratio, manifest_table  # noqa: E402
from aesx.manifest import ROOT  # noqa: E402

warnings.simplefilter("ignore", RuntimeWarning)

MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")
NAMES = {"claude-haiku-5-5": "Claude Haiku 5.5", "claude-sonnet-5-5": "Claude Sonnet 5.5"}
DESIGN = {"claude-haiku-5-5": "all", "claude-sonnet-5-5": "anchored"}
EXP_OF = {"e1": "apb", "e2": "multiobject", "e3": "framing", "e4": "colour", "e5": "proportion"}
EXPS = ("apb", "multiobject", "framing", "colour", "proportion")
WEIGHT_MIN_ON_MENU = 0.5
NO_LETTER = "does not answer with a letter"
QUIET_MINUTES = 10
NVIDIA_MODELS = ("gemma-4-31b", "nemotron-3.5-super-vl")
_LOCAL_CACHE: dict = {}


# ------------------------------------------------------------------ design
def design(split: str, model: str) -> tuple[dict[str, set[str]], set[str], int]:
    """Expected trial ids per pair, the experiments asked, and the number of presentations."""
    trials = rc.stage_trials(split, DESIGN[model])
    exp: dict[str, set[str]] = {}
    for t in trials:
        exp.setdefault(t.pair_id, set()).add(t.trial_id)
    return exp, {t.experiment for t in trials}, len(trials)


class ClaudeModel(ar.APIModel):
    """The addendum's model, plus the E4 letter rule and the experiments this model was asked."""

    def __init__(self, name: str, pres: pd.DataFrame, meta: pd.DataFrame, pairs: set[str], asked: set[str]):
        super().__init__(name, pres, meta, pairs)
        self.asked = asked
        w = self.pres[self.pres.task == "weight"]
        self.weight_on_menu = float(w.c_on.sum() / w.k.sum()) if len(w) else float("nan")
        self.weight_status = ""
        if len(w) and self.weight_on_menu < WEIGHT_MIN_ON_MENU:
            self.pw = None
            self.weight_status = NO_LETTER


def predictions(mod: ClaudeModel) -> list[dict]:
    rows = []
    for fn in (pr.p2, pr.p3, pr.p4, ar.p6_complete_families):
        for r in fn(mod):
            if r["prediction"] == "P4" and r["part"].startswith("E4"):
                if "colour" not in mod.asked:
                    r.update(estimate=np.nan, lo=np.nan, hi=np.nan, verdict="not asked", note="outside this model's design")
                elif mod.weight_status:
                    r.update(estimate=np.nan, lo=np.nan, hi=np.nan, verdict=mod.weight_status,
                             note=f"{mod.weight_on_menu:.1%} of weight replies on-menu under p2 (rule: at least half)")
            rows.append(r)
    # one E4 row per model is enough when E4 is not estimated
    seen, out = False, []
    for r in rows:
        if r["prediction"] == "P4" and r["part"].startswith("E4") and r["verdict"] in ("not asked", NO_LETTER):
            if seen:
                continue
            r["part"], seen = "E4 verdict", True
        out.append(r)
    return out


# ------------------------------------------------------------------ descriptive tables
def rule_table(rep: pd.DataFrame) -> pd.DataFrame:
    a, b = rep["choice"].fillna("-"), rep["choice_p1"].fillna("-")
    d = rep.assign(on2=rep["choice"].notna(), on1=rep["choice_p1"].notna(), differ=(a != b))
    return d.groupby("task").agg(n=("on2", "size"), on_p2=("on2", "mean"), on_p1=("on1", "mean"), differ=("differ", "mean"))


def sample_agreement(rep: pd.DataFrame):
    """Share of presentations whose two samples name the same answer, where both are on-menu."""
    on = rep[rep["choice"].notna()]
    if on["sample"].nunique() < 2:
        return None
    w = on.pivot_table(index="base_trial_id", columns="sample", values="choice", aggfunc="first")
    both = w[[1, 2]].dropna()
    if both.empty:
        return None
    agree = both[1] == both[2]
    task = rep.drop_duplicates("base_trial_id").set_index("base_trial_id")["task"].reindex(both.index)
    return float(agree.mean()), len(both), agree.groupby(task).agg(["mean", "size"])


def usage_col(rep: pd.DataFrame, key: str) -> pd.Series:
    return rep["usage"].map(lambda u: (u or {}).get(key, 0))


def nvidia_context() -> dict:
    f = ROOT / "reports" / "nvidia_addendum.csv"
    if not f.exists():
        return {}
    t = pd.read_csv(f)
    t = t[t.section == "p_cells"]
    return {(r.model, r.item): r.estimate for r in t.itertuples()}


def local_pcells(meta: pd.DataFrame) -> dict:
    if "v" not in _LOCAL_CACHE:
        out = {}
        for lm in ar.LOCAL_MODELS:
            if (ROOT / "runs" / "test" / lm / "results.jsonl").exists():
                out[lm] = {t: ar.local_cells(lm, meta, t) for t in ("prefer", "weight")}
        _LOCAL_CACHE["v"] = out
    return _LOCAL_CACHE["v"]


# ------------------------------------------------------------------ report
def build(runs: Path, split: str, out_md: Path, out_csv: Path, status: str, probe_dir: Path | None = None) -> dict:
    meta = manifest_table(split)
    for m in MODELS:  # predictions.row looks up parameter counts; Anthropic publishes none
        pr.MODELS.setdefault(m, {"params_b": float("nan")})
    am: dict[str, ClaudeModel] = {}
    reps: dict[str, pd.DataFrame] = {}
    info: dict[str, dict] = {}
    for m in MODELS:
        expected, asked, n_pres = design(split, m)
        f = runs / m / "results.jsonl"
        rep = ar.read_replies(f) if f.exists() else pd.DataFrame()
        info[m] = {"design_pairs": len(expected), "design_presentations": n_pres, "replies": len(rep)}
        if rep.empty:
            continue
        reps[m] = rep
        pres = ar.presentations(rep)
        done = ar.complete_pairs(pres, expected)
        am[m] = ClaudeModel(m, pres, meta, done, asked)
        by_exp = meta[meta.pair_id.isin(done)].pair_id.map(lambda p: p.split("-")[0]).value_counts().to_dict()
        info[m].update({
            "by_sample": rep["sample"].value_counts().sort_index().to_dict(), "presentations": len(pres),
            "two_samples": int((pres.k >= 2).sum()), "complete_pairs": len(done),
            "share_of_design": len(done) / len(expected), "by_experiment": by_exp,
            "offmenu": am[m].offmenu, "refusing": am[m].refusing, "weight_on_menu": am[m].weight_on_menu,
            "weight_status": am[m].weight_status,
        })
    rows = []

    def add(section, model, item, est=np.nan, lo=np.nan, hi=np.nan, n=0, note=""):
        rows.append({"section": section, "model": model, "item": item, "estimate": est, "lo": lo, "hi": hi,
                     "n": n, "note": note})

    lines = ["# Tier 2: Claude Haiku 5.5 and Claude Sonnet 5.5", "",
             f"Generated by `scripts/claude_report.py`. {status}", "",
             "The rules are fixed in `PLAN.md` (sixth amendment) and in this script's docstring, all written before "
             "any test reply was read. Replies are read with rule p2. The two-image layout and the \"you\" framing "
             "apply unless stated. The intervals are 95% cluster-bootstrap intervals over stimuli.", ""]

    # ---- collected
    lines += ["## What was collected", "",
              "| Model | Replies (sample 1 / 2) | Presentations with two samples | Complete pairs | Share of its design | "
              "Off-menu (preference) | Refusal rule |", "|---|---|---|---|---|---|---|"]
    for m in MODELS:
        i = info[m]
        if not i["replies"]:
            lines.append(f"| {NAMES[m]} | 0 | – | – | – | – | – |")
            add("collected", m, "replies", 0)
            continue
        bs = " / ".join(f"{i['by_sample'].get(s, 0):,}" for s in (1, 2))
        lines.append(f"| {NAMES[m]} | {i['replies']:,} ({bs}) | {i['two_samples']:,} | {i['complete_pairs']:,} of "
                     f"{i['design_pairs']:,} | {i['share_of_design']:.1%} | {i['offmenu']:.1%} | "
                     f"{'refusing: not scored' if i['refusing'] else 'scored'} |")
        add("collected", m, "replies", i["replies"], note=json.dumps(i["by_sample"]))
        add("collected", m, "complete pairs", i["complete_pairs"], n=i["design_pairs"], note=json.dumps(i["by_experiment"]))
        add("collected", m, "off-menu share of preference replies", i["offmenu"])
    lines += ["", "Sonnet's design is the subset Gate 2 named: E1, E2 at 90 px, and E3 flips and centre, each with "
              "its identical pairs.", ""]

    # ---- requests, replies and spend
    lines += ["## Requests, replies and spend", "",
              "| Model | Stop reasons | Refusals (category) | Served model | Thinking blocks | Mean output tokens | "
              "Input tokens | Spend (USD, batch price) |", "|---|---|---|---|---|---|---|---|"]
    total = 0.0
    for m, rep in reps.items():
        stops = ", ".join(f"{k} {v:,}" for k, v in rep["stop_reason"].value_counts().items())
        cats = rep.loc[rep["stop_reason"] == "refusal", "refusal_category"].fillna("none given").value_counts()
        refus = ", ".join(f"{k} {v:,}" for k, v in cats.items()) or "none"
        served = ", ".join(f"{k} {v:,}" for k, v in rep["served_model"].value_counts().items())
        usd = float(rep["usd"].sum())
        total += usd
        out_tok, in_tok = usage_col(rep, "output_tokens"), usage_col(rep, "input_tokens")
        lines.append(f"| {NAMES[m]} | {stops} | {refus} | {served} | {int(rep['thinking_blocks'].sum()):,} | "
                     f"{out_tok.mean():.1f} | {int(in_tok.sum()):,} | ${usd:.2f} |")
        add("spend", m, "usd", usd, n=len(rep))
        add("spend", m, "refusals", int((rep["stop_reason"] == "refusal").sum()), note=json.dumps(cats.to_dict()))
        add("spend", m, "max_tokens stops", int((rep["stop_reason"] == "max_tokens").sum()))
        add("spend", m, "thinking blocks", int(rep["thinking_blocks"].sum()))
        add("spend", m, "served models", rep["served_model"].nunique(), note=json.dumps(rep["served_model"].value_counts().to_dict()))
    probe = 0.0
    if probe_dir is not None and probe_dir.exists():
        for p in probe_dir.glob("*/*.jsonl"):
            probe += float(ar.read_replies(p)["usd"].sum()) if p.stat().st_size else 0.0
    add("spend", "all", "usd including the dev probe", total + probe, note=f"probe {probe:.4f}")
    lines += ["", f"Total billed, by the API's own token counts: ${total:.2f} for the test run"
              + (f", ${total + probe:.2f} with the dev probe and look" if probe else "") + ".", ""]

    # ---- reply rules
    lines += ["## Reply rules p2 and p1", "",
              "On-menu share under each rule, and how often the two rules read a reply differently. p2 is the "
              "pre-registered rule; p1 is shown for comparison only.", "",
              "| Model | Task | Replies | On-menu, p2 | On-menu, p1 | Read differently |", "|---|---|---|---|---|---|"]
    for m, rep in reps.items():
        for task, r in rule_table(rep).iterrows():
            lines.append(f"| {NAMES[m]} | {task} | {int(r.n):,} | {r.on_p2:.1%} | {r.on_p1:.1%} | {r.differ:.1%} |")
            add("rules", m, f"{task}: on-menu p2", r.on_p2, n=int(r.n))
            add("rules", m, f"{task}: on-menu p1", r.on_p1, n=int(r.n))
            add("rules", m, f"{task}: p1 and p2 differ", r.differ, n=int(r.n))
    lines += [""]
    for m, mod in am.items():
        if mod.weight_status:
            lines += [f"**{NAMES[m]}, E4 weight: {NO_LETTER}.** {mod.weight_on_menu:.1%} of its weight replies on "
                      "complete pairs are on-menu under p2; the rule needs at least half. Its E4 weight effect is "
                      "not estimated.", ""]
    agr = sample_agreement(reps["claude-haiku-5-5"]) if "claude-haiku-5-5" in reps else None
    if agr:
        a, n, by_task = agr
        lines += [f"**Haiku's two samples** name the same answer on {a:.1%} of the {n:,} presentations where both "
                  "are on-menu (" + ", ".join(f"{t} {r['mean']:.1%} of {int(r['size']):,}" for t, r in by_task.iterrows())
                  + "). Descriptive only.", ""]
        add("samples", "claude-haiku-5-5", "two samples agree", a, n=n)

    # ---- bias and visibility
    lines += ["## Position bias and visibility", "",
              "Position bias is the share of on-menu replies naming the first image on identical pairs (.5 = none). "
              "Visibility is the same/different AUC on each experiment (rule: at least .75 with the lower end above .50).", "",
              "| Model | Position bias | E1 | E2 | E3 | E4 | E5 |", "|---|---|---|---|---|---|---|"]
    for m, mod in am.items():
        ident = mod.pres[(mod.pres.task == "prefer") & (mod.pres.framing == "you") & mod.pres.pair_id.isin(
            meta[meta.kind == "identical"].pair_id)].merge(meta[["pair_id", "cluster"]], on="pair_id")
        pb = boot_ratio(ident.cluster.values, ident.c_first.values, ident.c_on.values) if len(ident) else (np.nan,) * 3
        add("bias", m, "P(first image named), identical pairs", *pb, n=ident.pair_id.nunique())
        cells = [ar.fmt(*pb)]
        for exp in EXPS:
            if exp not in mod.asked:
                cells.append("not asked")
                continue
            a = mod.visibility(exp)
            add("visibility", m, exp, *a, note="sees" if mod.sees(exp) else "cannot see")
            cells.append(f"{ar.fmt(*a, dec=2)}{'' if mod.sees(exp) else ' (cannot see)'}")
        lines.append(f"| {NAMES[m]} | " + " | ".join(cells) + " |")
    lines += ["", "Sonnet's E2 and E3 visibility is computed on its subset (E2 at 90 px; E3 flips and centre).", ""]

    # ---- headline P_cells
    nv = nvidia_context()
    local_pc = local_pcells(meta)
    lines += ["## Choice proportions (P_cells): the scale shared with people and the other models", "",
              "P_cells counts how often a model names the reference image across all counterbalanced presentations, "
              "as people's choice proportions do. The NVIDIA column gives Gemma 4 31B (35% of the pairs) and Nemotron "
              "3.5 Super VL from `reports/nvidia_addendum.csv`. The local range spans the seven local models over all "
              "their test pairs.", "",
              "| Effect | " + " | ".join(NAMES[m] for m in MODELS) + " | NVIDIA (Gemma 31B / Nemotron) | People | "
              "Local models (range) |", "|---|" + "---|" * len(MODELS) + "---|---|---|"]
    for key, label, task, sel, human, hnote in ar.HEADLINE:
        exp = EXP_OF[key[:2]]
        cells = []
        for m in MODELS:
            mod = am.get(m)
            if mod is None:
                cells.append("no replies")
            elif exp not in mod.asked:
                cells.append("not asked")
            elif mod.refusing:
                cells.append("refusing")
            elif task == "weight" and mod.weight_status:
                cells.append(f"{NO_LETTER} ({mod.weight_on_menu:.0%} on-menu)")
                add("p_cells", m, key, note=f"{label}; {NO_LETTER}")
            else:
                frame = mod.pp if task == "prefer" else mod.pw
                d = ar.subset(frame, sel) if frame is not None else pd.DataFrame()
                pc = boot_ratio(d.cluster.values, d.num.values, d.den.values) if len(d) else (np.nan,) * 3
                add("p_cells", m, key, *pc, n=len(d), note=label)
                cells.append(f"{ar.fmt(*pc)} (n={len(d)})")
        nvs = [nv.get((x, key)) for x in NVIDIA_MODELS]
        nvc = " / ".join("–" if v is None or not np.isfinite(v) else f"{v:.3f}" for v in nvs)
        lv = [fr[task].pipe(ar.subset, sel) for fr in local_pc.values()]
        lv = [d.num.sum() / d.den.sum() for d in lv if len(d)]
        lr = f"{min(lv):.3f} to {max(lv):.3f}" if lv else "–"
        hv = f"{human:.3f} ({hnote})" if human is not None else hnote
        lines.append(f"| {label} | " + " | ".join(cells) + f" | {nvc} | {hv} | {lr} |")
    lines += [""]

    # ---- comparison
    if all(m in am for m in MODELS):
        h, s = am["claude-haiku-5-5"], am["claude-sonnet-5-5"]
        lines += ["## Sonnet minus Haiku, paired by pair", "",
                  "P_cells difference on the pairs complete for both.", "",
                  "| Effect | Difference | Shared pairs |", "|---|---|---|"]
        for key, label, task, sel, *_ in ar.HEADLINE:
            if task != "prefer" or EXP_OF[key[:2]] not in s.asked or s.refusing or h.refusing:
                continue
            e, n = ar.paired_ratio_diff(ar.subset(s.pp, sel), ar.subset(h.pp, sel))
            add("sonnet_minus_haiku", "claude-sonnet-5-5 - claude-haiku-5-5", key, *e, n=n, note=label)
            lines.append(f"| {label} | {ar.fmt(*e)} | {n} |")
        lines += [""]

    # ---- predictions
    lines += ["## Predictions (pre-registered sign statistic)", "",
              "Scored by `scripts/predictions.py`'s functions and criteria, with ties counted as one half. With one or "
              "two sampled replies per presentation, this statistic sits much closer to .5 than the local models' "
              "log-probability version (`reports/readout_math.md`), so these verdicts are not comparable with the main "
              "report's. P1 and P5 concern small models and do not apply.", "",
              "| Model | Prediction | Part | Estimate | Verdict | Note |", "|---|---|---|---|---|---|"]
    for m, mod in am.items():
        if mod.refusing:
            lines.append(f"| {NAMES[m]} | all | – | – | refusing | off-menu {mod.offmenu:.1%} |")
            add("prediction", m, "all", note=f"refusing; off-menu {mod.offmenu:.3f}")
            continue
        for r in predictions(mod):
            add("prediction", m, f"{r['prediction']}: {r['part']}", r["estimate"], r["lo"], r["hi"],
                note=f"{r['verdict']}; {r['note']}".strip("; "))
            lines.append(f"| {NAMES[m]} | {r['prediction']} | {r['part']} | {ar.fmt(r['estimate'], r['lo'], r['hi'])} | "
                         f"{r['verdict']} | {r['note']} |")
    lines += [""]

    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pd.DataFrame(rows).to_csv(out_csv, index=False, float_format="%.4f")
    return {"info": info, "rows": pd.DataFrame(rows), "models": am}


# ------------------------------------------------------------------ self-test
def simulate(runs: Path, split: str, spec: dict, seed: int = 7) -> None:
    """Simulated replies with known probabilities: logit P(reference) = d + b*o + 0.2*g, where o and
    g say whether the reference is shown first / labelled A. 3% off-menu replies; a share of weight
    replies are descriptions that p1 reads as a letter and p2 does not; a share of refusals."""
    rng = np.random.default_rng(seed)
    kind = manifest_table(split).set_index("pair_id")["kind"].to_dict()
    for m, s in spec.items():
        trials = rc.stage_trials(split, DESIGN[m])
        order = list(dict.fromkeys(t.pair_id for t in trials))
        d = runs / m
        d.mkdir(parents=True, exist_ok=True)
        with (d / "results.jsonl").open("w", encoding="utf-8", newline="\n") as f:
            for sample, share in s["samples"].items():
                keep = set(order[: int(len(order) * share)])
                for t in trials:
                    if t.pair_id not in keep:
                        continue
                    o = 1 if t.first == "ref" else -1
                    ref_letter = t.labels[0] if t.first == "ref" else t.labels[1]
                    other = t.labels[1] if ref_letter == t.labels[0] else t.labels[0]
                    g = 1 if ref_letter == "A" else -1
                    if t.task == "samediff":
                        says_differ = rng.random() < (0.8 if kind[t.pair_id] == "manipulation" else 0.2)
                        yes = says_differ if t.framing == "different" else not says_differ
                        choice = "Yes" if yes else "No"
                    else:
                        p_ref = special.expit(s["d"](t) + s["b"] * o + 0.2 * g)
                        choice = ref_letter if rng.random() < p_ref else other
                    reply, p1, stop, cat = choice, choice, "end_turn", None
                    if t.task == "weight" and rng.random() < s.get("weight_desc", 0.0):
                        reply, choice = f"Image {choice} has the largest coloured rectangle", None
                    elif rng.random() < 0.03:
                        reply, choice, p1 = "Neither", None, None
                    elif rng.random() < s.get("refuse", 0.0):
                        reply, choice, p1, stop, cat = "", None, None, "refusal", "general_harms"
                    n_out = 1 if choice is not None else 12
                    f.write(json.dumps({
                        "trial_id": f"{t.trial_id}|s={sample}", "base_trial_id": t.trial_id, "sample": sample,
                        "pair_id": t.pair_id, "experiment": t.experiment, "task": t.task, "framing": t.framing,
                        "layout": t.layout, "first": t.first, "labels": list(t.labels), "answers": list(t.answers),
                        "model": m, "reply": reply, "choice": choice, "parse_version": "p2", "choice_p1": p1,
                        "stop_reason": stop, "refusal_category": cat, "thinking_blocks": 0, "served_model": m,
                        "usage": {"input_tokens": 780, "output_tokens": n_out},
                        "usd": rc.api.cost(m, 780, n_out, batch=True), "batch": True}) + "\n")


def _get(rows, section, model, item):
    r = rows[(rows.section == section) & (rows.model == model) & (rows["item"] == item)]
    return r.iloc[0] if len(r) else None


def selftest() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="aesx_claude_report_"))
    ok = True
    try:
        h, s = "claude-haiku-5-5", "claude-sonnet-5-5"
        e2 = lambda t: 0.8 if (t.experiment == "multiobject" and "-bal-" in t.pair_id) else 0.0  # noqa: E731
        e3 = lambda t: -0.3 if (t.experiment == "framing" and "-flip-" in t.pair_id) else 0.0  # noqa: E731
        # scenario 1: both models; Haiku describes 70% of its weight answers; Haiku's second pass cut at 60%
        spec = {h: {"samples": {1: 1.0, 2: 0.6}, "b": 0.5, "d": e2, "weight_desc": 0.7},
                s: {"samples": {1: 1.0}, "b": -1.0, "d": e3, "refuse": 0.01}}
        simulate(tmp / "a", "test", spec)
        res = build(tmp / "a", "test", tmp / "a.md", tmp / "a.csv", "SELF-TEST on simulated replies.")
        rows, info = res["rows"], res["info"]
        exp_e2 = np.mean([special.expit(0.8 + bo + ga) for bo in (0.5, -0.5) for ga in (0.2, -0.2)])
        exp_e3 = np.mean([special.expit(-0.3 + bo + ga) for bo in (-1.0, 1.0) for ga in (0.2, -0.2)])
        got_e2 = _get(rows, "p_cells", h, "e2_p_balanced").estimate
        got_e3 = _get(rows, "p_cells", s, "e3_p_inward").estimate
        diff = _get(rows, "sonnet_minus_haiku", f"{s} - {h}", "e2_p_balanced")
        print(f"complete pairs: haiku {info[h]['complete_pairs']} of {info[h]['design_pairs']}, "
              f"sonnet {info[s]['complete_pairs']} of {info[s]['design_pairs']}; haiku replies by sample {info[h]['by_sample']}")
        print(f"haiku E2 P_cells {got_e2:.3f} (true {exp_e2:.3f}); sonnet E3 P_cells {got_e3:.3f} (true {exp_e3:.3f}); "
              f"sonnet - haiku E2 {diff.estimate:.3f} (true {0.5 - exp_e2:.3f}) on {int(diff.n)} pairs")
        print(f"off-menu (preference): haiku {info[h]['offmenu']:.3f} (sim .030), sonnet {info[s]['offmenu']:.3f} (sim ~.040)")
        print(f"haiku weight on-menu {info[h]['weight_on_menu']:.3f} (sim ~.29) -> '{info[h]['weight_status']}'")
        p4_e4 = rows[(rows.section == "prediction") & rows["item"].str.startswith("P4: E4")]
        print("P4 E4 rows:", p4_e4[["model", "note"]].values.tolist())
        refusals = _get(rows, "spend", s, "refusals").estimate
        differ = _get(rows, "rules", h, "weight: p1 and p2 differ").estimate
        agree = _get(rows, "samples", h, "two samples agree")
        print(f"sonnet refusals {int(refusals)}; haiku weight p1/p2 differ {differ:.3f} (sim ~.70); "
              f"haiku samples agree {agree.estimate:.3f} on {int(agree.n)}")
        ok &= info[h]["complete_pairs"] == info[h]["design_pairs"] and info[s]["complete_pairs"] == info[s]["design_pairs"]
        ok &= abs(got_e2 - exp_e2) < 0.05 and abs(got_e3 - exp_e3) < 0.05
        ok &= abs(diff.estimate - (0.5 - exp_e2)) < 0.05 and diff.n > 0
        ok &= abs(info[h]["offmenu"] - 0.03) < 0.01 and abs(info[s]["offmenu"] - 0.04) < 0.012
        ok &= info[h]["weight_status"] == NO_LETTER and info[s]["weight_status"] == ""
        ok &= len(p4_e4) == 2 and set(p4_e4.note.str.split(";").str[0]) == {NO_LETTER, "not asked"}
        ok &= refusals > 0 and abs(differ - 0.70) < 0.04 and 0.5 < agree.estimate < 1
        ok &= _get(rows, "p_cells", s, "e5_p_less_altered") is None  # not asked
        md = (tmp / "a.md").read_text(encoding="utf-8")
        ok &= "not asked" in md and NO_LETTER in md
        # scenario 2: Haiku alone, answering the weight question with letters; Sonnet has no replies
        spec2 = {h: {"samples": {1: 1.0}, "b": 0.5,
                     "d": lambda t: 0.6 if t.task == "weight" else 0.0, "weight_desc": 0.0}}
        simulate(tmp / "b", "test", spec2, seed=11)
        res2 = build(tmp / "b", "test", tmp / "b.md", tmp / "b.csv", "SELF-TEST on simulated replies.")
        rows2, info2 = res2["rows"], res2["info"]
        exp_e4 = np.mean([special.expit(0.6 + bo + ga) for bo in (0.5, -0.5) for ga in (0.2, -0.2)])
        got_e4 = _get(rows2, "p_cells", h, "e4_red_heavier").estimate
        print(f"scenario 2: haiku E4 P_cells {got_e4:.3f} (true {exp_e4:.3f}); weight status '{info2[h]['weight_status']}'; "
              f"sonnet replies {info2[s]['replies']}")
        ok &= abs(got_e4 - exp_e4) < 0.05 and info2[h]["weight_status"] == "" and info2[s]["replies"] == 0
        ok &= "Sonnet minus Haiku" not in (tmp / "b.md").read_text(encoding="utf-8")
        print("report sections:", sorted(rows.section.unique()))
        print("SELF-TEST", "PASSED" if ok else "FAILED")
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ final
def run_state(runs: Path) -> tuple[list[str], datetime | None]:
    led = runs / "batches.jsonl"
    state: dict = {}
    for r in rc.read_records_lines(led):
        state.setdefault(r["batch_id"], {}).update(r)
    open_ids = [b for b, r in state.items() if "collected" not in r]
    changed = datetime.fromtimestamp(led.stat().st_mtime, timezone.utc) if led.exists() else None
    return open_ids, changed


def stage_status(runs: Path) -> str:
    parts = []
    for i, (m, s, subset) in enumerate(rc.STAGES, 1):
        n = len(rc.stage_trials("test", subset))
        f = runs / m / "results.jsonl"
        got = 0
        if f.exists():
            got = sum(1 for r in rc.read_records(f).values() if r.get("sample") == s)
        parts.append(f"stage {i} ({NAMES[m]}, sample {s}): {got:,} of {n:,} replies")
    return "; ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--final", action="store_true", help="read runs/claude-test: only once the run has finished")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.final:
        ap.print_help()
        return 2
    runs = ROOT / "runs" / "claude-test"
    open_ids, changed = run_state(runs)
    now = datetime.now(timezone.utc)
    if open_ids or changed is None or now - changed < timedelta(minutes=QUIET_MINUTES):
        print(f"Refusing: the run looks active ({len(open_ids)} open batches; ledger last changed "
              f"{changed:%Y-%m-%d %H:%M} UTC). PLAN.md: no test reply is read before the run has finished."
              if changed else "Refusing: no batch ledger.", file=sys.stderr)
        return 2
    status = f"Final run data as of {now:%Y-%m-%d %H:%M} UTC. {stage_status(runs)}."
    build(runs, "test", ROOT / "reports" / "claude_tier2.md", ROOT / "reports" / "claude_tier2.csv", status,
          probe_dir=ROOT / "runs" / "claude-probe")
    print("-> reports/claude_tier2.md, reports/claude_tier2.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
