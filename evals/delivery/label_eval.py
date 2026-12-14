"""Which delivery label the LLM opens each reply with, scored against evals/delivery/cases.yaml.

Each case is sent as Bolna would send it: the Monica prompt, the date note and DELIVERY_PROMPT as the system prompt,
Bolna's language note for a caller its switcher would have moved to Hindi, the call so far as messages (earlier replies carrying their label, as with_delivery_labels() puts it back), then the
caller's line. Only the reply's opening label is scored; the words are left to listening and the audio eval.

Usage:
    .venv/bin/python evals/delivery/label_eval.py                     # dev split
    .venv/bin/python evals/delivery/label_eval.py --split test --tag v1

Writes runs/label_eval/<tag>/results.jsonl and prints the summary.
"""

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from collections import Counter
from pathlib import Path

import yaml
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[2]
load_dotenv(REPO / ".env")
sys.path.insert(0, str(REPO))
os.environ.setdefault("LITELLM_LOG", "ERROR")

import litellm  # noqa: E402

from bolna.agent_manager.task_manager import TaskManager  # noqa: E402
from bolna.helpers.delivery import STYLES  # noqa: E402
from bolna.prompts import DATE_PROMPT, DELIVERY_PROMPT  # noqa: E402

CASES_FILE = Path(__file__).resolve().parent / "cases.yaml"
SYSTEM_PROMPT = (REPO / "evals" / "agents" / "collections_monica.md").read_text()
# Two days before the cases' due date, as the script's dues step assumes.
DATE_NOTE = DATE_PROMPT.format("Tuesday, 15 December 2026", "11:30 AM", "Asia/Kolkata")
# Any LiteLLM model id; evals/harness/sim_call.py and figures_experiment.py read the same setting.
MODEL = os.environ.get("EVAL_LLM_MODEL", "anthropic/claude-haiku-4-5")
TEMPERATURE, MAX_TOKENS = 0.1, 150  # Bolna's default temperature; max_tokens as in sim_call.py

LABEL = re.compile(r"\[\s*([A-Za-z]+)\s*\]")
# Dev cases that DELIVERY_PROMPT's examples paraphrase; their score is partly copied, so it is also shown without them.
EXAMPLE_LIKE = {"hi-cant-this-week", "hi-repeat-calls", "en-already-paid-angry", "hi-brother-pays"}
FIRST_PIECE_CHARS = 40
# The note Bolna's language switcher appends to the system prompt on a switch (it doesn't use self).
LANGUAGE_NOTE = (
    TaskManager._TaskManager__language_directive
)  # the LLM wrapper's buffer: an opening label past this delays the first word


def expand(context, contexts):
    turns = []
    for turn in [context] if isinstance(context, str) else context:
        turns += expand(contexts[turn], contexts) if isinstance(turn, str) else [turn]
    return turns


def messages_for(case, contexts):
    system = f"{SYSTEM_PROMPT}\n{DATE_NOTE}\n\n{DELIVERY_PROMPT}"
    if case.get("switched"):
        system += "\n\n" + LANGUAGE_NOTE(None, case["switched"])
    messages = [{"role": "system", "content": system}]
    for turn in expand(case["context"], contexts):
        if "caller" in turn:
            messages.append({"role": "user", "content": turn["caller"]})
        else:
            style = turn.get("style")
            label = f"[{style}] " if style and style != "neutral" else ""
            messages.append({"role": "assistant", "content": label + turn["agent"]})
    messages.append({"role": "user", "content": case["caller"]})
    return messages


def score(reply):
    """The opening style ("none" if there is no label), and what else in the reply breaks the convention."""
    stripped = reply.lstrip()
    opening = LABEL.match(stripped)
    words = [w.lower() for w in LABEL.findall(reply)]
    style = opening.group(1).lower() if opening and opening.group(1).lower() in STYLES else "none"
    if style == "neutral":
        style = "none"
    broken = [w for w in words if w not in STYLES and w != "pause"]
    late = [w for w in words[1 if opening else 0 :] if w in STYLES and w != "neutral"]
    return {
        "style": style,
        "broken": broken,
        "late_style": bool(late) and style == "none",
        "in_first_piece": not opening or opening.end() <= FIRST_PIECE_CHARS,
        "pauses": words.count("pause"),
    }


async def run_case(case, contexts, repeat, semaphore):
    async with semaphore:
        response = await litellm.acompletion(
            model=MODEL,
            messages=messages_for(case, contexts),
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
    reply = response.choices[0].message.content or ""
    result = score(reply)
    return {"id": case["id"], "repeat": repeat, "accept": case["accept"], "reply": reply, **result}


def summarize(results):
    def share(rows, test):
        return f"{sum(map(test, rows))}/{len(rows)}" if rows else "-"

    routine = [r for r in results if r["accept"] == ["none"]]
    styled = [r for r in results if "none" not in r["accept"]]
    unseen = [r for r in results if r["id"] not in EXAMPLE_LIKE]
    print(f"accepted label        {share(results, lambda r: r['style'] in r['accept'])}")
    print(f"  without example-like {share(unseen, lambda r: r['style'] in r['accept'])}")
    print(f"routine left alone    {share(routine, lambda r: r['style'] == 'none')}")
    print(f"style when one needed {share(styled, lambda r: r['style'] in r['accept'])}")
    print(f"broken labels         {share(results, lambda r: bool(r['broken']) or r['late_style'])}")
    print(f"label in first piece  {share(results, lambda r: r['in_first_piece'])}")
    print(f"pauses, routine       {share(routine, lambda r: r['pauses'] > 0)}")
    print(f"pauses, styled        {share(styled, lambda r: r['pauses'] > 0)}")
    by_label = Counter()
    for r in styled:
        for label in r["accept"]:
            by_label[(label, r["style"] in r["accept"])] += 1
    for label in [s for s in STYLES if s != "neutral"]:
        hit, miss = by_label[(label, True)], by_label[(label, False)]
        if hit or miss:
            print(f"  {label:<11} {hit}/{hit + miss}")
    print("misses:")
    for r in results:
        if r["style"] not in r["accept"]:
            print(f"  {r['id']:<24} got {r['style']:<10} want {'/'.join(r['accept']):<18} {r['reply'][:90]!r}")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--tag", default="dev")
    parser.add_argument("--concurrency", type=int, default=8)
    args = parser.parse_args()
    logging.disable(logging.INFO)

    data = yaml.safe_load(CASES_FILE.read_text())
    cases = [c for c in data["cases"] if args.split == "all" or c["split"] == args.split]
    semaphore = asyncio.Semaphore(args.concurrency)
    results = await asyncio.gather(
        *(run_case(c, data["contexts"], n, semaphore) for c in cases for n in range(args.repeats))
    )

    out_dir = REPO / "runs" / "label_eval" / args.tag
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "results.jsonl", "w") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"model: {MODEL}")
    summarize(results)
    print(f"-> {out_dir}")


if __name__ == "__main__":
    asyncio.run(main())
