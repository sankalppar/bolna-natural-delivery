"""Judge the speech of simulated calls: what a listener would actually hear, measured from the agent's audio.

Each agent reply is cut from agent.wav (sim_call.py writes it with replies.json) and transcribed by Deepgram with
word timings, so the checks are on the audio, not on the text we meant to send:

  spoken label  a delivery word heard that the reply text does not contain ("empathetic", "pause", "ratio", ...)
  figures       the amount heard with its lakh, the account number heard in order
  pace          words per second, and against the same call's other replies
  longest gap   the longest silence between words, and the words either side of it
  first audio   caller stops -> agent audio starts; delivery must not make it later
  history       labels left in the stored replies

Whether it sounds better is not measured here: that is the blind listening round.

Usage:
    .venv/bin/python evals/delivery/judge_calls.py runs/sim/<before-tag> runs/sim/<after-tag>
"""

import argparse
import hashlib
import io
import json
import os
import re
import statistics
import sys
import urllib.request
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dotenv import load_dotenv  # noqa: E402

from bolna.helpers.delivery import LABELS  # noqa: E402

load_dotenv(REPO / ".env")
CACHE_DIR = REPO / "runs" / "cache" / "judge"
DELIVERY_WORDS = {"empathetic", "pause", "break", "ratio", "speed", "brisk", "neutral", "pleased", "slow", "calm"}
DIGITS = "zero one two three four five six seven eight nine".split()
ACCOUNT = "bcc92047815"


def transcribe(wav_bytes):
    """Deepgram nova-3 words with timings, cached on the audio."""
    path = CACHE_DIR / f"{hashlib.sha256(wav_bytes).hexdigest()[:16]}.json"
    if not path.exists():
        request = urllib.request.Request(
            "https://api.deepgram.com/v1/listen?model=nova-3&language=en&punctuate=true",
            data=wav_bytes,
            headers={"Authorization": f"Token {os.environ['DEEPGRAM_AUTH_TOKEN']}", "Content-Type": "audio/wav"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            words = json.load(response)["results"]["channels"][0]["alternatives"][0]["words"]
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(words))
    return json.loads(path.read_text())


def cut(wav_path, start, end):
    with wave.open(str(wav_path)) as w:
        rate = w.getframerate()
        w.setpos(max(0, int((start - 0.05) * rate)))
        frames = w.readframes(int((end - start + 0.15) * rate))
        params = w.getparams()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(frames)
    return out.getvalue()


def judge_reply(words, text):
    heard = " ".join(w["word"] for w in words)
    gaps = [(b["start"] - a["end"], f"{a['word']} | {b['word']}") for a, b in zip(words, words[1:])]
    gap, where = max(gaps, default=(0.0, ""))
    span = words[-1]["end"] - words[0]["start"] if len(words) > 1 else 0
    written = set(re.findall(r"[a-z]+", text.lower()))
    spoken_labels = sorted({w["word"] for w in words if w["word"] in DELIVERY_WORDS and w["word"] not in written})
    characters = "".join(str(DIGITS.index(w)) if w in DIGITS else w for w in re.findall(r"[a-z0-9]+", heard.lower()))
    return {
        "heard": heard,
        "wps": round(len(words) / span, 2) if span else None,
        "gap_s": round(gap, 2),
        "gap_at": where,
        "spoken_labels": spoken_labels,
        "lakh": "lakh" in heard.lower(),
        "account_in_order": ACCOUNT in characters,
    }


def judge_call(call_dir):
    spans = json.loads((call_dir / "replies.json").read_text())
    messages = json.loads((call_dir / "output.json").read_text())["messages"]
    replies = [m["content"] for m in messages if m["role"] == "assistant"]
    rows = []
    for i, span in enumerate(spans):
        text = replies[i] if i < len(replies) else ""
        row = judge_reply(transcribe(cut(call_dir / "agent.wav", span["start"], span["end"])), text)
        rows.append({**span, **row, "label_in_history": any(label in text for label in LABELS)})
    paces = [r["wps"] for r in rows if r["wps"]]
    for r in rows:
        r["pace_vs_call"] = round(r["wps"] / statistics.median(paces), 2) if r["wps"] and paces else None
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()

    report = {}
    for call_dir in sorted(p for p in args.after.iterdir() if (p / "replies.json").exists()):
        before_dir = args.before / call_dir.name
        report[call_dir.name] = {
            "before": judge_call(before_dir) if (before_dir / "replies.json").exists() else [],
            "after": judge_call(call_dir),
        }
    (args.after / "judge.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))

    problems, first_audio = [], {"before": [], "after": []}
    for name, arms in report.items():
        print(f"\n== {name}")
        for arm, rows in arms.items():
            for r in rows:
                if r["first_audio_s"] is not None:
                    first_audio[arm].append(r["first_audio_s"])
                print(
                    f"  {arm:6} after {r['after']:>2}  {r['wps'] or 0:4.2f} w/s ({r['pace_vs_call'] or 0:.2f}x)  "
                    f"gap {r['gap_s']:.2f}s [{r['gap_at']}]  first audio {r['first_audio_s']}"
                )
                if arm == "after" and (r["spoken_labels"] or r["label_in_history"]):
                    problems.append(
                        f"{name} after {r['after']}: labels {r['spoken_labels']} in history {r['label_in_history']}"
                    )
            figures = [r for r in rows if r["lakh"] or r["account_in_order"]]
            if name == "net_banking":
                print(
                    f"  {arm:6} figures: lakh heard {any(r['lakh'] for r in rows)}, "
                    f"account number heard in order {any(r['account_in_order'] for r in figures)}"
                )
    print("\nfirst audio (median s):", {arm: statistics.median(v) if v else None for arm, v in first_audio.items()})
    print("problems:", problems or "none")
    print(f"-> {args.after / 'judge.json'}")


if __name__ == "__main__":
    main()
