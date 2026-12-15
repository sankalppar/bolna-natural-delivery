"""Does Cartesia apply the speed we send? One sentence, the same speed sent inline (as the pipeline does) and as the
request's generation_config.speed, measured as voiced seconds (leading and trailing silence trimmed).

Usage:
    .venv/bin/python evals/delivery/speed_probe.py
"""

import asyncio
import os
import sys
from pathlib import Path

import numpy as np
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent))

from figures_experiment import SAMPLE_RATE, synthesize  # noqa: E402

TEXT = "Thirty thousand rupees is due on the sixteenth. Can you pay by then?"
# (label, inline speed or None, generation_config speed)
VARIANTS = [
    ("none", None, 1.0),
    ("inline 1.2", 1.2, 1.0),
    ("config 1.2", None, 1.2),
    ("inline 0.85", 0.85, 1.0),
    ("config 0.85", None, 0.85),
]


def voiced_seconds(pcm):
    """Seconds of speech, from the first to the last 10 ms frame above -40 dBFS, minus pauses of 150 ms or more."""
    samples = np.frombuffer(pcm, dtype=np.int16).astype(float)
    frame = SAMPLE_RATE // 100
    frames = samples[: len(samples) // frame * frame].reshape(-1, frame)
    loud = 20 * np.log10(np.sqrt(np.mean(frames**2, axis=1)) / 32768 + 1e-9) > -40
    idx = np.flatnonzero(loud)
    span = loud[idx[0] : idx[-1] + 1]
    gaps, run = 0, 0
    for voiced in span:
        run = 0 if voiced else run + 1
        if run == 15:
            gaps += 15
        elif run > 15:
            gaps += 1
    return (len(span) - gaps) / 100, len(span) / 100


async def main():
    print(f"{len(VARIANTS)} clips, {len(VARIANTS) * len(TEXT)} characters")
    if input("go? [y/N] ").strip().lower() != "y":
        return
    url = f"wss://api.cartesia.ai/tts/websocket?api_key={os.environ['CARTESIA_API_KEY']}&cartesia_version=2024-06-10"
    async with websockets.connect(url) as ws:
        base = None
        for label, inline, config in VARIANTS:
            text = f'<speed ratio="{inline:g}"/>{TEXT}' if inline else TEXT
            voiced, total = voiced_seconds(await synthesize(ws, [text], "sonic-3.6", "en", speed=config))
            base = base or voiced
            print(f"{label:12} voiced {voiced:5.2f}s  (span {total:5.2f}s)  x{base / voiced:.2f} pace vs none")


if __name__ == "__main__":
    asyncio.run(main())
