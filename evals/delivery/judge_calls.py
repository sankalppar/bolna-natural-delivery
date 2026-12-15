"""Judge simulated calls in three layers, to see which part a delivery problem comes from.

Each agent reply is cut from agent.wav (sim_call.py writes it with replies.json, including what the voice was sent)
and transcribed by Deepgram with word timings, so speech is judged on the audio, not on the text we meant to send.

  LLM          at each moment in evals/calls/debt_calls.yaml, was the label it chose acceptable
  speech       did the voice do what it was asked: the pace it was given (against the after-run's unlabelled replies),
               the silence at each <break> (against an ordinary sentence end), amounts and the account number heard
  end to end   what the caller gets: no label ever spoken or left in history, first audio no later than before

A miss is put on the first layer that failed. Whether it sounds natural is not measured here: that is the blind
listening round, and a "sounds wrong" there with every layer passing points at our chosen values.

Usage:
    .venv/bin/python evals/delivery/judge_calls.py runs/sim/<before-tag> runs/sim/<after-tag>
"""

import argparse
import hashlib
import io
import json
import os
import re
import difflib
import statistics
import sys
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import numpy as np  # noqa: E402
import yaml  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from bolna.helpers.delivery import LABELS, strip_tags  # noqa: E402

load_dotenv(REPO / ".env")
CACHE_DIR = REPO / "runs" / "cache" / "judge"
DELIVERY_WORDS = {"empathetic", "pause", "break", "ratio", "speed", "brisk", "neutral", "pleased", "slow", "calm"}
DIGITS = "zero one two three four five six seven eight nine".split()
ACCOUNT = "bcc92047815"
CALLS_FILE = REPO / "evals" / "calls" / "debt_calls.yaml"
# Labels a moment's delivery accepts. "careful" moments are figures, which the pipeline handles whatever the label.
ACCEPT = {
    "neutral": {"neutral"},
    "empathetic": {"empathetic"},
    "calm": {"calm"},
    "brisk": {"brisk", "neutral"},
    "careful": {"neutral", "slow", "calm"},
    "slow": {"slow"},
}
SPEED_TAG = re.compile(r'<speed ratio="([\d.]+)"/>')
BREAK_TAG = re.compile(r'<break time="(\d+)ms"/>')


def transcribe(wav_bytes, language="en"):
    """Deepgram nova-3 words with timings, cached on the audio. "multi" for a Hindi or Hinglish reply."""
    key = hashlib.sha256(wav_bytes).hexdigest()[:16] + ("" if language == "en" else f"-{language}")
    path = CACHE_DIR / f"{key}.json"
    if not path.exists():
        request = urllib.request.Request(
            f"https://api.deepgram.com/v1/listen?model=nova-3&language={language}&punctuate=true",
            data=wav_bytes,
            headers={"Authorization": f"Token {os.environ['DEEPGRAM_AUTH_TOKEN']}", "Content-Type": "audio/wav"},
        )
        for attempt in range(3):  # a request now and then hangs; a fresh one comes back in seconds
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    words = json.load(response)["results"]["channels"][0]["alternatives"][0]["words"]
                break
            except OSError:
                if attempt == 2:
                    raise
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


def plain_words(text):
    """A text's words as Deepgram writes them: lower case, digits as words."""
    words = re.findall(r"[\w\u0900-\u097f']+", strip_tags(text).lower())  # Devanagari vowel signs are not \w
    return [DIGITS[int(w)] if w.isdigit() and len(w) == 1 else w for w in words]


FRAME_S = 0.01


def loudness(clip):
    """Loudness of each 10 ms frame of a wav clip, and the level under which a frame is silence."""
    with wave.open(io.BytesIO(clip)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float)
        size = int(w.getframerate() * FRAME_S)
    rms = np.sqrt((pcm[: len(pcm) // size * size].reshape(-1, size) ** 2).mean(axis=1))
    return rms, 0.05 * np.percentile(rms, 95) if len(rms) else 0.0


def silence_ms(rms, quiet, at_s, window_s=0.3):
    """The longest silence within window_s of a word boundary. Measured on the audio: Deepgram's word timings run
    one word into the next even across a pause."""
    i, reach = int(at_s / FRAME_S), int(window_s / FRAME_S)
    longest = run = 0
    for level in rms[max(0, i - reach) : i + reach]:
        run = run + 1 if level < quiet else 0
        longest = max(longest, run)
    return round(longest * FRAME_S * 1000)


def boundary_s(words, at):
    return (words[at - 1]["end"] + words[at]["start"]) / 2


def measured_breaks(voice, words, rms, quiet):
    """(asked ms, silence heard ms, at a sentence end) at each <break> the voice was sent."""
    heard, sent = [w["word"] for w in words], plain_words(voice)
    blocks = difflib.SequenceMatcher(None, sent, heard, autojunk=False).get_matching_blocks()
    breaks = []
    for match in BREAK_TAG.finditer(voice):
        before = len(plain_words(voice[: match.start()]))
        at = next((b.b + before - b.a for b in blocks if b.a <= before < b.a + b.size), None)
        if at and 0 < at < len(words):
            sentence_end = words[at - 1].get("punctuated_word", "").endswith((".", "?", "!"))
            breaks.append((int(match.group(1)), silence_ms(rms, quiet, boundary_s(words, at)), sentence_end))
    return breaks


def letters_per_s(words, rms, quiet):
    """Pace as letters per second of voiced audio: unlike words per second, not swayed by long words or pauses."""
    if len(words) < 2:
        return None
    first, last = int(words[0]["start"] / FRAME_S), int(words[-1]["end"] / FRAME_S)
    voiced = (rms[first:last] >= quiet).sum() * FRAME_S
    return round(sum(len(w["word"]) for w in words) / voiced, 2) if voiced else None


def judge_call(call_dir, language="en"):
    spans = json.loads((call_dir / "replies.json").read_text())
    messages = json.loads((call_dir / "output.json").read_text())["messages"]
    replies = [m for m in messages if m["role"] == "assistant"]
    rows = []
    for i, span in enumerate(spans):
        message = replies[i] if i < len(replies) else {}
        text = message.get("content") or ""
        clip = cut(call_dir / "agent.wav", span["start"], span["end"])
        words = transcribe(clip, language)
        rms, quiet = loudness(clip)
        voice = span.get("voice", "")
        speed = SPEED_TAG.search(voice)
        rows.append(
            {
                **span,
                **judge_reply(words, text),
                "words": words,
                "style": message.get("delivery") or "neutral",
                "asked_speed": float(speed.group(1)) if speed else 1.0,
                "breaks": measured_breaks(voice, words, rms, quiet),
                "pace": letters_per_s(words, rms, quiet),
                # The silence an ordinary sentence end gets: the bar a <break> has to clear.
                "sentence_ends_ms": [
                    silence_ms(rms, quiet, boundary_s(words, i))
                    for i in range(1, len(words))
                    if words[i - 1].get("punctuated_word", "").endswith((".", "?"))
                ],
                "label_in_history": any(label in text for label in LABELS),
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()

    calls = yaml.safe_load(CALLS_FILE.read_text())["calls"]
    # Transcribe every reply up front, several at a time; judge_call then reads them from the cache.
    language = {name: "multi" if call.get("stt") == "multi" else "en" for name, call in calls.items()}
    clips = [
        (cut(call_dir / "agent.wav", span["start"], span["end"]), language.get(call_dir.name, "en"))
        for run in (args.before, args.after)
        for call_dir in sorted(p for p in run.iterdir() if (p / "replies.json").exists())
        for span in json.loads((call_dir / "replies.json").read_text())
    ]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda clip: transcribe(*clip), clips))
    report = {}
    for call_dir in sorted(p for p in args.after.iterdir() if (p / "replies.json").exists()):
        before_dir = args.before / call_dir.name
        report[call_dir.name] = {
            "before": judge_call(before_dir, language.get(call_dir.name, "en"))
            if (before_dir / "replies.json").exists()
            else [],
            "after": judge_call(call_dir, language.get(call_dir.name, "en")),
        }
    after_rows = [r for arms in report.values() for r in arms["after"]]
    before_rows = [r for arms in report.values() for r in arms["before"]]
    plain = [r["pace"] for r in after_rows if r["pace"] and r["asked_speed"] == 1.0 and r["after"] >= 0]
    plain_pace = statistics.median(plain)
    spread = (round(min(plain) / plain_pace, 2), round(max(plain) / plain_pace, 2))
    sentence_gap = round(statistics.median(ms for r in before_rows or after_rows for ms in r["sentence_ends_ms"]))
    print(
        f"reference: unlabelled replies {plain_pace:.1f} letters/s (spread {spread[0]}-{spread[1]}x), "
        f"sentence-end silence {sentence_gap} ms"
    )

    misses = {"llm": [], "speech": [], "end to end": []}
    for name, arms in report.items():
        print(f"\n== {name}")
        moments = {m["after"]: m for m in calls.get(name, {}).get("moments", [])}
        for r in arms["after"]:
            where = f"{name} reply {r['after']}"
            pace = round(r["pace"] / plain_pace, 2) if r["pace"] else None
            line = f"  reply {r['after']:>2}  [{r['style']}]  pace {pace}x (asked {r['asked_speed']:g})"
            if r["breaks"]:
                line += "  breaks " + ", ".join(f"{asked}->{heard}ms" for asked, heard, _ in r["breaks"])
            moment = moments.get(r["after"])
            if moment:
                line += f"  | moment: {moment['delivery']}"
                if r["style"] not in set(moment.get("accept") or ACCEPT[moment["delivery"]]):
                    misses["llm"].append(f"{where}: [{r['style']}] for {moment['delivery']} ({moment['why']})")
            print(line)
            outside = pace and not spread[0] * r["asked_speed"] <= pace <= spread[1] * r["asked_speed"]
            if r["asked_speed"] != 1.0 and outside:
                misses["speech"].append(f"{where}: asked pace {r['asked_speed']:g}, heard {pace}x")
            for asked, heard, sentence_end in r["breaks"]:
                # Mid-sentence there is no silence to begin with; at a sentence end the break adds to one.
                if heard < (sentence_gap if sentence_end else 0) + asked / 2:
                    misses["speech"].append(f"{where}: <break {asked}ms> heard as {heard}ms of silence")
            if r["spoken_labels"] or r["label_in_history"]:
                misses["end to end"].append(f"{where}: spoken {r['spoken_labels']}, in history {r['label_in_history']}")
        if name == "net_banking":
            for arm, rows in arms.items():
                lakh, account = any(r["lakh"] for r in rows), any(r["account_in_order"] for r in rows)
                print(f"  {arm}: amount heard with its lakh {lakh}, account number heard in order {account}")
                if arm == "after" and not (lakh and account):
                    misses["speech"].append(f"net_banking: lakh heard {lakh}, account number in order {account}")

    latency = {
        arm: statistics.median(r["first_audio_s"] for r in rows if r["first_audio_s"] is not None)
        for arm, rows in (("before", before_rows), ("after", after_rows))
        if rows
    }
    print("\nfirst audio, median s:", latency)
    if len(latency) == 2 and latency["after"] > latency["before"] + 0.1:
        misses["end to end"].append(f"first audio later: {latency}")
    for layer, found in misses.items():
        print(f"\n{layer} misses: {len(found)}")
        for miss in found:
            print(f"  {miss}")
    for rows in (after_rows, before_rows):
        for r in rows:
            r.pop("words")
            r.pop("sentence_ends_ms")
    (args.after / "judge.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\n-> {args.after / 'judge.json'}")


if __name__ == "__main__":
    main()
