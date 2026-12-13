"""Caller lines as 16 kHz 16-bit mono PCM, synthesized once with Cartesia and cached on disk.

The cache keys on voice, model and text, so reruns of an eval don't spend credits and the caller sounds identical
across before/after runs.
"""

import hashlib
import json
import os
import urllib.request
from pathlib import Path

import numpy as np

CALLER_RATE = 16000  # the default input handler's transcriber leg expects linear16 @ 16 kHz
CACHE_DIR = Path(__file__).resolve().parents[2] / "runs" / "cache" / "caller"
DEFAULT_CALLER_VOICE = "4877b818-c7fe-4c89-b1cf-eadf8e23da72"  # Cartesia "Rohan", Hindi male


def caller_pcm(text, voice_id=DEFAULT_CALLER_VOICE, model="sonic-3.6", language="en"):
    key = hashlib.sha256(json.dumps([voice_id, model, language, text]).encode()).hexdigest()[:16]
    path = CACHE_DIR / f"{key}.pcm"
    if not path.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        body = {
            "model_id": model,
            "transcript": text,
            "voice": {"mode": "id", "id": voice_id},
            "language": language,
            "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": CALLER_RATE},
        }
        request = urllib.request.Request(
            "https://api.cartesia.ai/tts/bytes",
            data=json.dumps(body).encode(),
            headers={
                "X-API-Key": os.environ["CARTESIA_API_KEY"],
                "Cartesia-Version": "2025-04-16",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            path.write_bytes(response.read())
    return np.frombuffer(path.read_bytes(), dtype=np.int16)
