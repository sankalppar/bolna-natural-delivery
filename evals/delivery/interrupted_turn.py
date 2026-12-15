"""One interrupted turn in four views: what the LLM wrote, what the voice was sent, what history kept, and what the
transcript shows. Reads a sim_call run of a call with a barge-in (hardship_interrupted in debt_calls.yaml).

Usage:
    .venv/bin/python evals/delivery/interrupted_turn.py runs/sim/<after-tag>/hardship_interrupted \\
        [runs/sim/<before-tag>/hardship_interrupted]

Prints the views and writes interrupted_turn.md next to the run.
"""

import argparse
import json
from pathlib import Path


def load(call_dir):
    events = [json.loads(line) for line in (call_dir / "events.jsonl").read_text().splitlines()]
    messages = json.loads((call_dir / "output.json").read_text())["messages"]
    return events, messages


def the_turn(events):
    """(caller line the reply answered, when it was done, when the caller cut in, the barge-in, the clear)."""
    clear = next(e["t"] for e in events if e["kind"] == "clear")
    said = [e for e in events if e["kind"] == "caller_says" and e["t"] < clear]
    answered, barge_in = said[-2], said[-1]
    done = next(e["t"] for e in events if e["kind"] == "caller_done" and e["t"] > answered["t"])
    return answered, done, barge_in, clear


def reply_after(messages, caller_line):
    """The assistant message answering the user message closest to caller_line, as the transcript has it."""
    words = set(caller_line.lower().replace(".", "").replace(",", "").split())
    users = [i for i, m in enumerate(messages) if m["role"] == "user"]
    i = max(users, key=lambda i: len(words & set(str(messages[i]["content"]).lower().split())))
    return next((m for m in messages[i + 1 :] if m["role"] == "assistant"), None)


def views(call_dir):
    events, messages = load(call_dir)
    answered, done, barge_in, clear = the_turn(events)
    started = min(e["start"] for e in events if e["kind"] == "agent_audio" and e["start"] >= done)
    wrote = " ".join(e["text"] for e in events if e["kind"] == "llm_wrote" and done <= e["t"] < clear)
    sent = "".join(e["text"] for e in events if e["kind"] == "voice_sent" and done <= e["t"] < clear)
    request = next((e["messages"] for e in events if e["kind"] == "llm_request" and e["t"] > clear), None)
    kept = [m["content"] for m in request if m["role"].lower().endswith("assistant")][-1] if request else None
    shown = reply_after(messages, answered["data"])
    return {
        "caller": answered["data"],
        "cut in": f"{barge_in['data']!r}, {barge_in['t'] - started:.2f} s into the reply",
        "LLM wrote": wrote or "(delivery off: no labels to record)",
        "voice sent": sent,
        "history kept (next LLM request)": kept or "(delivery off: see the transcript, which history matches)",
        "transcript shows": shown["content"] if shown else "(removed: nothing was heard)",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("after", type=Path)
    parser.add_argument("before", type=Path, nargs="?")
    args = parser.parse_args()

    lines = ["# One interrupted turn", ""]
    for name, call_dir in (("Natural delivery on", args.after), ("Delivery off (today's Bolna)", args.before)):
        if call_dir is None:
            continue
        lines += [f"## {name}", ""]
        for view, text in views(call_dir).items():
            lines += [f"**{view}**", "", f"    {text}", ""]
    report = "\n".join(lines)
    print(report)
    (args.after / "interrupted_turn.md").write_text(report)


if __name__ == "__main__":
    main()
