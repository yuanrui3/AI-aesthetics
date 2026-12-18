"""Claude models on the Anthropic API (Tier 2), scored from samples.

Tier 2 of PLAN.md, run on the owner's own API credit (approved 2026-12-18, $10). The trials are
the frozen v1 two-image trials: same images, wording and counterbalancing as the local models
and the NVIDIA addendum. As there, the API returns no log-probabilities, so each presentation is
answered by sampling and the parsed replies are counted. Replies are parsed with the NVIDIA
addendum's rule p1 (`aesx.api_nvidia.parse_reply`), unchanged.

Requests go through the official Python SDK (`anthropic`), installed in its own project-local
venv (`.tools/claude-venv`, pins in `scripts/claude_requirements.txt`) so that the frozen
`pyproject.toml` and `uv.lock` of the main run stay untouched.

The API key is asked for at a hidden prompt and kept in this process's memory only. It is never
read from the environment: Claude Code also reads ANTHROPIC_API_KEY, and a key left there could
bill the owner's coding session to the experiment's credit. Nothing prints, logs or stores it.
"""
from __future__ import annotations

import base64
import re
from functools import lru_cache

from .api_nvidia import PARSE_VERSION as P1_VERSION
from .api_nvidia import _LEAD, _clean, _console, parse_reply
from .manifest import ROOT
from .trials import Trial

# Thinking off, as for every other model in the study: the reply is the immediate answer.
# Claude Haiku 5.5 takes {"type": "disabled"} at effort high or below; Claude Sonnet 5.5 rejects
# "disabled" and turns thinking off with {"type": "between_tools"} (no tools here, so no notes).
# Effort is pinned at each model's API default. No sampling parameters are sent: the API version
# the SDK sends (2026-10-21) rejects them, so the server's defaults apply.
# Prices: Anthropic list prices per million tokens (prompts up to 100K tokens), as cached in the
# claude-api reference on 2026-11-03; batch requests are billed at half.
MODELS = {
    "claude-haiku-5-5": {
        "id": "claude-haiku-5-5", "family": "Claude Haiku 5.5",
        "thinking": {"type": "disabled"}, "effort": "medium", "price_in": 0.10, "price_out": 0.50,
    },
    "claude-sonnet-5-5": {
        "id": "claude-sonnet-5-5", "family": "Claude Sonnet 5.5",
        "thinking": {"type": "between_tools"}, "effort": "high", "price_in": 2.00, "price_out": 10.00,
    },
}
MAX_TOKENS = 16  # as in the NVIDIA addendum: room for the answer and a little more, no essays
BATCH_DISCOUNT = 0.5


# -- key ------------------------------------------------------------------------
def _looks_whole(key: str) -> bool:
    return key.startswith("sk-ant-") and len(key) >= 40 and key.count("sk-ant-") == 1


def read_key() -> str:
    """A hidden prompt (nothing echoed, nothing saved to shell history). Only the key's length
    and its public 'sk-ant-' prefix are ever shown, so the person can see the paste worked."""
    if not _console():
        raise SystemExit("No console: run this in a terminal so it can ask for the key.")
    import getpass

    for _ in range(3):
        key = _clean(getpass.getpass(
            "Paste your Anthropic API key and press Enter. Nothing shows as you paste; if Ctrl+V does "
            "nothing, right-click to paste: "))
        if key.startswith("sk-ant-admin"):
            print("That is an Admin key. Create an ordinary API key in the Console and paste that instead.", flush=True)
            continue
        if _looks_whole(key):
            print(f"Key received: {len(key)} characters, starting 'sk-ant-'. Sending requests now.", flush=True)
            return key
        if key.count("sk-ant-") > 1:
            print(f"That looks like the key pasted {key.count('sk-ant-')} times ({len(key)} characters). "
                  "Paste it once, then press Enter.", flush=True)
            continue
        start = ", starting 'sk-ant-'" if key.startswith("sk-ant-") else ""
        print(f"That is not a whole Anthropic API key (got {len(key)} characters{start}). Copy the key "
              "again and paste it with right-click.", flush=True)
    raise SystemExit("No usable key was entered. Nothing was sent.")


def make_client():
    import anthropic

    # api_key passed explicitly, so the SDK never falls back to environment variables or profiles.
    return anthropic.Anthropic(api_key=read_key(), max_retries=6, timeout=120.0)


# -- request content -------------------------------------------------------------
@lru_cache(maxsize=4096)
def b64(rel_path: str) -> str:
    """The stimulus file's exact bytes, base64 (no re-encoding)."""
    return base64.standard_b64encode((ROOT / rel_path).read_bytes()).decode("ascii")


def content(trial: Trial) -> list[dict]:
    """The trial's segments in order, as Messages API content blocks."""
    parts: list[dict] = []
    for kind, val in trial.segments:
        if kind == "text":
            parts.append({"type": "text", "text": val})
        elif kind == "image":
            parts.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                      "data": b64(trial.image_paths[val])}})
        else:
            raise ValueError("API runs use the two-image layout only")
    return parts


def params(model: str, trial: Trial) -> dict:
    spec = MODELS[model]
    return {"model": spec["id"], "max_tokens": MAX_TOKENS, "thinking": spec["thinking"],
            "output_config": {"effort": spec["effort"]},
            "messages": [{"role": "user", "content": content(trial)}]}


def count_params(model: str, trial: Trial) -> dict:
    """The same request for the free token-counting endpoint (no max_tokens there)."""
    p = params(model, trial)
    p.pop("max_tokens")
    return p


# -- replies ---------------------------------------------------------------------
# Rule p2, the primary rule for Claude (PLAN.md, sixth amendment): rule p1, and the answer must
# stand alone. After it may come only closing markdown, quotes, brackets and . or !, then the end
# of the reply or a line break. The dev look (2026-12-18) showed why: asked which rectangle looks
# heavier, Claude Haiku 5.5 opens a description with "Image A has the largest coloured
# rectangle ...", which p1 reads as the answer A. Under p2 that reply is off-menu.
PARSE_VERSION = "p2"
_TAIL = re.compile(r"""[ \t*_`"')\].!]*(?:\r?\n|$)""")


def parse_strict(reply: str | None, answers: tuple[str, str]) -> str | None:
    a = parse_reply(reply, answers)
    if a is None:
        return None
    text = (reply or "").strip()
    rest = text[_LEAD.match(text).end():]
    return a if _TAIL.match(rest[len(a):]) else None


def cost(model: str, input_tokens: int, output_tokens: int, batch: bool) -> float:
    spec = MODELS[model]
    usd = (input_tokens * spec["price_in"] + output_tokens * spec["price_out"]) / 1e6
    return usd * (BATCH_DISCOUNT if batch else 1.0)


def from_message(msg, model: str, trial: Trial, batch: bool) -> dict:
    """A parsed record from a Message object (a direct reply or a batch result)."""
    text = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")
    n_thinking = sum(getattr(b, "type", None) in ("thinking", "redacted_thinking") for b in msg.content)
    refused = msg.stop_reason == "refusal"
    details = getattr(msg, "stop_details", None)
    u = msg.usage
    return {
        "reply": text, "choice": None if refused else parse_strict(text, tuple(trial.answers)),
        "parse_version": PARSE_VERSION,
        "choice_p1": None if refused else parse_reply(text, tuple(trial.answers)), "stop_reason": msg.stop_reason,
        "refusal_category": getattr(details, "category", None) if refused and details else None,
        "thinking_blocks": n_thinking, "served_model": msg.model,
        "usage": {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens},
        "usd": round(cost(model, u.input_tokens, u.output_tokens, batch), 7), "batch": batch,
    }


def answer(client, model: str, trial: Trial) -> dict:
    """One reply to one presentation, sent directly (not batched); used by the dev probe."""
    return from_message(client.messages.create(**params(model, trial)), model, trial, batch=False)
