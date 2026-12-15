"""Listening experiment for the other styles: what pace and volume [calm], [brisk], [pleased] and [slow] should get.

Each clip is a caller line, a fixed 0.6 s gap, then the agent's reply with the style's speed and volume tags opening
it, as the pipeline sends them, in Bolna-style 40-character pieces. Per style and language: today (no change) and a
few candidates. [slow] lists its candidates for the first step and the floor of a run of "what?"s.

Usage:
    .venv/bin/python evals/delivery/style_experiment.py --tag v1

Writes runs/styles/<tag>/: clips/*.wav, index.md (what each clip was sent and its loudness), blind/<style>/<language>/
NN.wav and blind/key.json. Asks before spending Cartesia credits.
"""

import argparse
import asyncio
import json
import os
import random
import shutil
import sys
import wave
from pathlib import Path

import numpy as np
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from figures_experiment import REPO, SAMPLE_RATE, synthesize, write_wav  # noqa: E402
from hardship_experiment import GAP_S, sent_pieces, upsample  # noqa: E402

from evals.harness.caller_voice import caller_pcm  # noqa: E402

# (caller, reply) per style and language. Replies follow the Monica template's own lines and Hinglish.
LINES = {
    "calm": {
        "en": (
            "This is the third call this week. I already told you I'll pay on Friday.",
            (
                "I understand, and I'm sorry for the repeated calls. I've noted Friday as your payment date, so you "
                "won't be called again before then."
            ),
        ),
        "hi": (
            "हफ्ते में तीसरी बार call कर रहे हो, बोला ना Friday को pay कर दूँगा.",
            (
                "जी, मैं समझती हूँ, बार-बार call के लिए sorry. मैंने Friday आपकी payment date note कर ली है, उससे पहले "
                "आपको call नहीं आएगा."
            ),
        ),
    },
    "brisk": {
        "en": (
            "I'm driving right now, just tell me quickly.",
            "Sure, quickly: thirty thousand rupees is due on the sixteenth. Can you pay by then?",
        ),
        "hi": (
            "अभी drive कर रहा हूँ, जल्दी बोलो.",
            "जी, जल्दी से: thirty thousand rupees sixteenth तक due हैं. क्या आप तब तक pay कर पाएँगे?",
        ),
    },
    "pleased": {
        "en": (
            "Okay, I'll pay it today itself.",
            "That's great, thank you! You can pay right away from the Bolna app, in the Repayment section.",
        ),
        "hi": (
            "ठीक है, आज ही pay कर देता हूँ.",
            "बहुत बढ़िया, thank you! आप Bolna app में Repayment section से अभी pay कर सकते हैं.",
        ),
    },
    "brisk_short": {  # the brisk reply in plain sentences: commas made the voice pause, undoing the pace
        "en": (
            "I'm driving right now, just tell me quickly.",
            "Thirty thousand rupees is due on the sixteenth. Can you pay by then?",
        ),
        "hi": (
            "अभी drive कर रहा हूँ, जल्दी बोलो.",
            "Thirty thousand rupees sixteenth तक due हैं. क्या आप तब तक pay कर पाएँगे?",
        ),
    },
    "slow": {
        "en": (
            "What? I didn't get the amount.",
            "Sure. The amount due is thirty thousand rupees, and the due date is the sixteenth of December.",
        ),
        "hi": (
            "क्या? amount समझ नहीं आया.",
            "जी. आपका due amount thirty thousand rupees है, और due date sixteenth December है.",
        ),
    },
}
# (speed, volume) candidates per style; (1.0, 1.0) is today.
VARIANTS = {
    "calm": [(1.0, 1.0), (0.95, 1.0), (0.95, 0.85)],
    "brisk": [(1.0, 1.0), (1.05, 1.0), (1.12, 1.0)],
    "brisk_short": [(1.0, 1.0), (1.05, 1.0), (1.12, 1.0)],
    "pleased": [(1.0, 1.0), (1.0, 1.15), (1.05, 1.0), (1.05, 1.15)],
    "slow": [(1.0, 1.0), (0.92, 1.0), (0.85, 1.0), (0.8, 1.0)],
}


def tagged(reply, speed, volume):
    if (speed, volume) == (1.0, 1.0):
        return reply
    return f'<speed ratio="{speed:g}"/><volume ratio="{volume:g}"/>{reply}'


def name(speed, volume):
    return "today" if (speed, volume) == (1.0, 1.0) else f"speed{speed:g}-volume{volume:g}"


def loudness(path, skip):
    with wave.open(str(path)) as f:
        pcm = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(float)
        seconds = f.getnframes() / f.getframerate()
    reply = pcm[skip:]
    return seconds, 20 * np.log10(np.sqrt(np.mean(reply**2)) / 32768)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="v1")
    args = parser.parse_args()
    out = REPO / "runs" / "styles" / args.tag
    (out / "clips").mkdir(parents=True, exist_ok=True)

    plan = [
        (style, language, name(speed, volume), tagged(reply, speed, volume))
        for style, languages in LINES.items()
        for language, (_, reply) in languages.items()
        for speed, volume in VARIANTS[style]
    ]
    todo = [
        text for style, language, clip, text in plan if not (out / "clips" / f"{style}-{language}-{clip}.wav").exists()
    ]
    callers = sum(len(caller) for languages in LINES.values() for caller, _ in languages.values())
    print(f"{len(todo)} clips, {sum(map(len, todo))} characters + up to {callers} for uncached caller lines")
    if todo and input("go? [y/N] ").strip().lower() != "y":
        return

    url = f"wss://api.cartesia.ai/tts/websocket?api_key={os.environ['CARTESIA_API_KEY']}&cartesia_version=2024-06-10"
    index, key = ["# Style experiment\n"], {}
    async with websockets.connect(url) as ws:
        for style, languages in LINES.items():
            for language, (caller_line, _) in languages.items():
                caller = upsample(caller_pcm(caller_line, language=language)).tobytes()
                gap = bytes(int(GAP_S * SAMPLE_RATE) * 2)
                clips = [(clip, text) for s, lang, clip, text in plan if (s, lang) == (style, language)]
                order = list(range(1, len(clips) + 1))
                random.Random(f"{style}-{language}").shuffle(order)
                blind = out / "blind" / style / language
                blind.mkdir(parents=True, exist_ok=True)
                index.append(f"\n## {style} / {language}\n\nCaller: {caller_line}\n")
                for (clip, text), number in zip(clips, order):
                    path = out / "clips" / f"{style}-{language}-{clip}.wav"
                    if not path.exists():
                        reply = await synthesize(ws, sent_pieces(text), "sonic-3.6", language)
                        write_wav(path, caller + gap + reply)
                    seconds, level = loudness(path, (len(caller) + len(gap)) // 2)
                    shutil.copy(path, blind / f"{number:02d}.wav")
                    key[f"{style}/{language}/{number:02d}"] = clip
                    index.append(f"- **{clip}** ({seconds:.1f}s, reply {level:.1f} dBFS): `{text}`")
                    print(f"{style:8} {language} {clip:22} {seconds:5.1f}s  reply {level:6.1f} dBFS")
    (out / "index.md").write_text("\n".join(index) + "\n")
    (out / "blind" / "key.json").write_text(json.dumps(key, indent=2, ensure_ascii=False))
    print(f"-> {out}")


if __name__ == "__main__":
    asyncio.run(main())
