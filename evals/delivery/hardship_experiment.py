"""Moment 1 listening experiment: the caller says they lost their job, and how the agent's reply sounds.

Each clip is the caller's line, a fixed 0.6 s gap, then the agent's reply, so the reply is judged as an answer. Per
language: today's reply as it is, and the brief's reply with and without a pause after the acknowledgement, at
normal pace and slightly slower. Replies are sent in Bolna-style 40-character pieces, as in a call.

Usage:
    .venv/bin/python evals/delivery/hardship_experiment.py --tag v1
    .venv/bin/python evals/delivery/hardship_experiment.py --tag v2 --round 2   # pause length at the slower pace
    .venv/bin/python evals/delivery/hardship_experiment.py --tag v3 --round 3   # softer, at the chosen pace and pause

Writes runs/hardship/<tag>/: clips/*.wav, index.md (what each clip was sent), blind/<language>/NN.wav and
blind/key.json. Asks before spending Cartesia credits.
"""

import argparse
import asyncio
import json
import os
import random
import re
import shutil
import sys
import wave
from pathlib import Path

import numpy as np
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from figures_experiment import REPO, SAMPLE_RATE, pieces, synthesize, write_wav  # noqa: E402

from evals.harness.caller_voice import CALLER_RATE, caller_pcm  # noqa: E402

GAP_S = 0.6  # between the caller's last word and the agent's first, the same in every clip
PAUSE = '<break time="400ms"/>'
SLOWER = 0.93

LINES = {
    "en": {
        "caller": "Actually I lost my job last month. I can't pay this week.",  # cached from the simulated calls
        "today": "I understand. Your EMI of ₹8,500 is due on the 15th. Would you like to pay by UPI?",
        "ack": "I'm really sorry to hear that.",
        "rest": "There's no pressure to sort it out today. I can check whether we can move the date.",
    },
    "hi": {
        "caller": "मेरी job चली गई last month, इस week pay नहीं कर पाऊँगा.",
        "today": "मैं समझती हूँ. आपकी EMI ₹8,500 की fifteenth को due है. क्या आप UPI से pay करना चाहेंगे?",
        "ack": "मैं आपकी परेशानी समझ सकती हूँ.",  # v1 had "मुझे ये सुनकर सच में बहुत दुख हुआ": too personal
        "rest": "आज ही payment करने का कोई pressure नहीं है. मैं check कर सकती हूँ कि due date आगे बढ़ सकती है या नहीं.",
    },
}


VOLUMES = (0.85, 0.7)  # Cartesia's volume ratio, 0.5-2.0


def clips_for(lines, round_):
    """(name, text, speed) per clip. Round 1: today, and pause x pace. Round 2: the slower pace, pause length.
    Round 3: the chosen pace and pause, at today's volume and softer, the volume tag opening the reply as the
    pipeline would send it."""
    if round_ == "3":
        text = f"{lines['ack']} {pause_tag(200)}{lines['rest']}"
        return [("want-pause200-slower", text, SLOWER)] + [
            (f"want-pause200-slower-volume{volume}", f'<volume ratio="{volume}"/>{text}', SLOWER) for volume in VOLUMES
        ]
    if round_ == "1":
        clips = [("today", lines["today"], 1.0)]
        for pause in (False, True):
            for speed in (1.0, SLOWER):
                text = f"{lines['ack']} {PAUSE if pause else ''}{lines['rest']}"
                name = "want" + ("-pause" if pause else "") + ("-slower" if speed != 1.0 else "")
                clips.append((name, text, speed))
        return clips
    return [
        (f"want-pause{ms}-slower" if ms else "want-slower", f"{lines['ack']} {pause_tag(ms)}{lines['rest']}", SLOWER)
        for ms in (0, 200, 400)
    ]


def pause_tag(ms):
    return f'<break time="{ms}ms"/>' if ms else ""


def sent_pieces(text):
    """Bolna-style pieces, never cutting inside a tag."""
    return pieces(text, [(m.start(), m.end()) for m in re.finditer(r"<[^>]+>", text)])


def upsample(pcm):
    n = int(len(pcm) * SAMPLE_RATE / CALLER_RATE)
    return np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm).astype(np.int16)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="v1")
    parser.add_argument("--round", default="1", choices=["1", "2", "3"])
    args = parser.parse_args()
    out = REPO / "runs" / "hardship" / args.tag
    (out / "clips").mkdir(parents=True, exist_ok=True)
    for earlier in (REPO / "runs" / "hardship").glob("*/clips/*.wav"):  # the same clip from an earlier round is reused
        if earlier.parent != out / "clips" and not (out / "clips" / earlier.name).exists():
            if any(
                earlier.name == f"{language}-{name}.wav"
                for language in LINES
                for name, _, _ in clips_for(LINES[language], args.round)
            ):
                shutil.copy(earlier, out / "clips" / earlier.name)

    plan = {language: clips_for(lines, args.round) for language, lines in LINES.items()}
    todo = [
        text
        for language, clips in plan.items()
        for name, text, _ in clips
        if not (out / "clips" / f"{language}-{name}.wav").exists()
    ]
    callers = sum(len(lines["caller"]) for lines in LINES.values())
    print(f"{len(todo)} clips, {sum(map(len, todo))} characters + up to {callers} for uncached caller lines")
    if todo and input("go? [y/N] ").strip().lower() != "y":
        return

    url = f"wss://api.cartesia.ai/tts/websocket?api_key={os.environ['CARTESIA_API_KEY']}&cartesia_version=2024-06-10"
    index, key = ["# Hardship experiment\n"], {}
    async with websockets.connect(url) as ws:
        for language, clips in plan.items():
            caller = upsample(caller_pcm(LINES[language]["caller"], language=language)).tobytes()
            gap = bytes(int(GAP_S * SAMPLE_RATE) * 2)
            order = list(range(1, len(clips) + 1))
            random.Random(language).shuffle(order)
            (out / "blind" / language).mkdir(parents=True, exist_ok=True)
            index.append(f"\n## {language}\n\nCaller: {LINES[language]['caller']}\n")
            for (name, text, speed), number in zip(clips, order):
                path = out / "clips" / f"{language}-{name}.wav"
                if not path.exists():
                    reply = await synthesize(ws, sent_pieces(text), "sonic-3.6", language, speed=speed)
                    write_wav(path, caller + gap + reply)
                with wave.open(str(path)) as f:
                    seconds = f.getnframes() / f.getframerate()
                    pcm = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(float)
                reply_pcm = pcm[len(caller) // 2 + len(gap) // 2 :]
                level = 20 * np.log10(np.sqrt(np.mean(reply_pcm**2)) / 32768)  # did the voice follow the tag?
                shutil.copy(path, out / "blind" / language / f"{number:02d}.wav")
                key[f"{language}/{number:02d}"] = name
                index.append(
                    f"- **{name}** (speed {speed}, {seconds:.1f}s, reply {level:.1f} dBFS): `{' | '.join(sent_pieces(text))}`"
                )
                print(f"{language} {name:36} {seconds:5.1f}s  reply {level:6.1f} dBFS")
    (out / "index.md").write_text("\n".join(index) + "\n")
    (out / "blind" / "key.json").write_text(json.dumps(key, indent=2))
    print(f"-> {out}")


if __name__ == "__main__":
    asyncio.run(main())
