#!/usr/bin/env python3
"""Write scripts/usage_prices.json from two published price lists. For whoever maintains this extension: a factory
never gets this file, and nothing here opens a connection.

    python3 extensions/usage/make_prices.py LITELLM.json MODELSDEV.json --commit SHA --checked 2026-12-25

LITELLM.json is model_prices_and_context_window.json from github.com/BerriAI/litellm at SHA. MODELSDEV.json is
https://models.dev/api.json. A model is kept only when both give the same rates; the rest are named, to look up at
the provider. Only the JSON is used: the LiteLLM package is never installed.
"""
import argparse
import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "scripts" / "usage_prices.json"
PROVIDERS = {"anthropic": "anthropic", "openai": "openai", "gemini": "google"}  # LiteLLM's name: models.dev's
MODELS = re.compile(r"claude-[a-z0-9.-]+|gpt-[56][a-z0-9.-]*|gemini-[23][a-z0-9.-]*")
OTHER = re.compile(r"healthcare|law|cyber|rosalind|search|chat|audio|image|live|tts|embedding|computer|robotics|preview")
RATES = {"input": ("input_cost_per_token", "input"), "cache_read": ("cache_read_input_token_cost", "cache_read"),
         "cache_write": ("cache_creation_input_token_cost", "cache_write"),
         "output": ("output_cost_per_token", "output")}


def rates(entry, side):
    """The entry's rates in dollars for a million tokens. None for one it doesn't give."""
    found = {name: entry.get(keys[side]) for name, keys in RATES.items()}
    scale = 1e6 if side == 0 else 1
    return {name: None if value is None else round(value * scale, 6) for name, value in found.items()}


def build(litellm, modelsdev):
    """({model: rates}, [what was left out and why])."""
    kept, left = {}, []
    for key, entry in sorted(litellm.items()):
        if not isinstance(entry, dict) or entry.get("litellm_provider") not in PROVIDERS:
            continue
        model = key.split("/")[-1]
        if not MODELS.fullmatch(model) or OTHER.search(model) or entry.get("mode") not in ("chat", "responses"):
            continue
        other = modelsdev.get(PROVIDERS[entry["litellm_provider"]], {}).get("models", {}).get(model)
        if not other or not other.get("cost"):
            left.append("{}: models.dev has no price".format(model))
            continue
        ours, theirs = rates(entry, 0), rates(other["cost"], 1)
        apart = [name for name in RATES if None not in (ours[name], theirs[name]) and ours[name] != theirs[name]]
        if apart or ours["input"] is None or ours["output"] is None:
            left.append("{}: {}".format(model, ", ".join("{} {} or {}".format(n, ours[n], theirs[n]) for n in apart)
                                        or "no input or output rate"))
            continue
        longer = entry.get("cache_creation_input_token_cost_above_1hr")
        if longer:
            ours["cache_write_1h"] = round(longer * 1e6, 6)
        kept[model] = {name: value for name, value in ours.items() if value is not None}
    return kept, left


def main(argv=None):
    asked = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    asked.add_argument("litellm", type=Path)
    asked.add_argument("modelsdev", type=Path)
    asked.add_argument("--commit", required=True)
    asked.add_argument("--checked", required=True, help="the day both were fetched, as 2026-12-25")
    args = asked.parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit) or not re.fullmatch(r"\d{4}-\d\d-\d\d", args.checked):
        asked.error("--commit takes a full commit, and --checked a day")
    kept, left = build(*(json.loads(path.read_text(encoding="utf-8")) for path in (args.litellm, args.modelsdev)))
    head = {"checked": args.checked, "unit": "US dollars for a million tokens, at each provider's standard API rate",
            "source": "github.com/BerriAI/litellm, model_prices_and_context_window.json at " + args.commit,
            "compared_with": "https://models.dev/api.json",
            "licence": "MIT. Copyright (c) 2023 Berri AI. The full text is at github.com/BerriAI/litellm/blob/"
                       + args.commit + "/LICENSE"}
    lines = ["  {}: {}".format(json.dumps(key), json.dumps(value)) for key, value in head.items()]
    models = ["    {}: {}".format(json.dumps(key), json.dumps(value)) for key, value in kept.items()]
    OUT.write_text("{\n" + ",\n".join(lines) + ',\n  "models": {\n' + ",\n".join(models) + "\n  }\n}\n", encoding="utf-8")
    print("{} models written to {}".format(len(kept), OUT.name))
    print("\n".join("left out  " + line for line in left))
    return 0


if __name__ == "__main__":
    sys.exit(main())
