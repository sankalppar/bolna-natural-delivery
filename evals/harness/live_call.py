"""Talk to the agent yourself: the sim_call pipeline with your microphone as the caller and your speakers as the
phone. Everything between is the real Bolna call path (Deepgram, the LLM, Cartesia, barge-in, history sync), and
audio marks are acked only once their audio has actually played, as a browser client does.

Use headphones: on open speakers the agent hears itself and barges in on its own reply.
Needs sounddevice (PortAudio is in its wheel): .venv/bin/pip install sounddevice

Usage:
    .venv/bin/python evals/harness/live_call.py                       # natural delivery on
    .venv/bin/python evals/harness/live_call.py --delivery off        # today's Bolna, for before/after
    .venv/bin/python evals/harness/live_call.py --prompt figures      # dues, late fee and account number as data

Press Enter or Ctrl+C to hang up (or it ends after --max-minutes). Writes runs/live/<tag>/: call.wav (you and the agent as heard, cut where you barged in),
events.jsonl, output.json, transcript.txt, bolna.log.
"""

import argparse
import asyncio
import base64
import json
import logging
import signal
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from evals.harness.sim_call import (  # noqa: E402
    CALLER_RATE,
    SAMPLE_RATE,
    SYSTEM_PROMPT,
    FakeWebSocket,
    _to_pcm16,
    build_agent_config,
    write_transcript,
)

from bolna.agent_manager.assistant_manager import AssistantManager  # noqa: E402

MIC_FRAME = CALLER_RATE // 50  # 20 ms, as sim_call's mic sends


def figures_prompt():
    """The Monica template with its dues as customer data and without its "numbers in words" rule, so the agent
    writes ₹1,24,500 and BCC92047815 and the pipeline decides how they are said (as in figures_experiment.py)."""
    from evals.delivery.figures_experiment import AS_DATA, RECIPIENT, WORDS_RULE

    prompt = SYSTEM_PROMPT
    for old, new in AS_DATA:
        prompt = prompt.replace(old, new)
    return WORDS_RULE.sub("", prompt), RECIPIENT


class LivePhone(FakeWebSocket):
    """The client side of the default websocket, on a real microphone and speaker."""

    def __init__(self, events, loop):
        super().__init__(events)
        self.loop = loop
        self.lock = threading.Lock()  # the audio callbacks run on PortAudio's threads
        self.to_play = deque()
        self.queued = self.played = 0  # agent samples handed to the speaker / played so far
        self.marks = deque()  # (sample the mark comes due at, mark name)
        self.mic_start = None
        self.mic = []

    async def send_json(self, response):
        if response.get("type") == "clear":  # barge-in: a player drops what it has not played
            with self.lock:
                dropped = self.queued - self.played
                self.to_play.clear()
                self.queued = self.played
                self.marks.clear()
            self.log("clear", dropped_s=round(dropped / SAMPLE_RATE, 3))
            print("  (barge-in: agent stopped)")
            return
        if response.get("type") != "audio":
            self.log("agent_text", data=response.get("data"))
            return
        pcm = _to_pcm16(base64.b64decode(response["data"]))
        if pcm is None or len(pcm) == 0:
            return
        with self.lock:
            self.to_play.append(pcm)
            self.queued += len(pcm)
        self.last_audio_ts = self.now()
        self.log("agent_audio", dur=round(len(pcm) / SAMPLE_RATE, 3))

    async def send_text(self, text):
        message = json.loads(text)
        if message.get("type") != "mark":
            self.log("other", data=message)
            return
        with self.lock:  # a pre-mark comes before its chunk, a post-mark after: both due where the queue ends now
            self.marks.append((self.queued, message["name"]))

    async def ack_loop(self):
        while True:
            await asyncio.sleep(0.01)
            with self.lock:
                due = []
                while self.marks and self.marks[0][0] <= self.played:
                    due.append(self.marks.popleft()[1])
            for name in due:
                self.incoming.put_nowait({"type": "mark", "name": name})

    def speaker(self, outdata, frames, time_info, status):
        out = np.zeros(frames, dtype=np.int16)
        filled = 0
        with self.lock:
            while filled < frames and self.to_play:
                chunk = self.to_play[0]
                n = min(frames - filled, len(chunk))
                out[filled : filled + n] = chunk[:n]
                self.to_play[0] = chunk[n:]
                if not len(self.to_play[0]):
                    self.to_play.popleft()
                filled += n
            self.played += filled
        if filled:
            self.audio.append((self.now(), out[:filled].copy()))
        outdata[:, 0] = out

    def microphone(self, indata, frames, time_info, status):
        pcm = indata[:, 0].copy()
        if self.mic_start is None:
            self.mic_start = self.now()
        self.mic.append(pcm)
        data = base64.b64encode(pcm.tobytes()).decode()
        self.loop.call_soon_threadsafe(self.incoming.put_nowait, {"type": "audio", "data": data})

    def write_wav(self, path):
        if self.mic:
            self.caller_audio = [(self.mic_start, np.concatenate(self.mic))]
        super().write_wav(path)


async def hang_up(max_minutes):
    """Until Enter (in a terminal), Ctrl+C, or the time limit."""
    loop, done = asyncio.get_running_loop(), asyncio.Event()
    loop.add_signal_handler(signal.SIGINT, done.set)
    if sys.stdin.isatty():
        loop.add_reader(sys.stdin, done.set)
        print(f"Press Enter or Ctrl+C to hang up (ends by itself after {max_minutes:g} min).")
    else:
        print(f"No keyboard attached: Ctrl+C to hang up, or it ends after {max_minutes:g} min.")
    try:
        await asyncio.wait_for(done.wait(), timeout=max_minutes * 60)
    except asyncio.TimeoutError:
        pass
    finally:
        loop.remove_signal_handler(signal.SIGINT)
        if sys.stdin.isatty():
            loop.remove_reader(sys.stdin)
            sys.stdin.readline()


async def run(out_dir, args):
    prompt, recipient = figures_prompt() if args.prompt == "figures" else (SYSTEM_PROMPT, {})
    events = []
    phone = LivePhone(events, asyncio.get_running_loop())
    manager = AssistantManager(
        build_agent_config(args.voice_id, args.tts_model, natural_delivery=args.delivery == "on", stt=args.stt),
        ws=phone,
        assistant_id="live_agent",
        prompt_responses={"task_1": {"system_prompt": prompt}},
        is_web_based_call=True,
        context_data={"recipient_data": recipient},
    )
    outputs = []

    async def consume():
        async for _, task_output in manager.run(local=True):
            outputs.append(task_output)
            break  # only the conversation task

    call = asyncio.create_task(consume())
    phone.incoming.put_nowait({"type": "init", "meta_data": {"context_data": {}}})
    acker = asyncio.create_task(phone.ack_loop())
    speaker = sd.OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", callback=phone.speaker)
    mic = sd.InputStream(
        samplerate=CALLER_RATE, channels=1, dtype="int16", blocksize=MIC_FRAME, callback=phone.microphone
    )
    with speaker, mic:
        print(f"Call started (natural delivery {args.delivery}, {args.prompt} prompt, {args.stt} STT). Talk.")
        await hang_up(args.max_minutes)
    acker.cancel()
    phone.incoming.put_nowait(None)  # hang up
    try:
        await asyncio.wait_for(call, timeout=30)
    except asyncio.TimeoutError:
        phone.log("call_end_timeout")
        call.cancel()

    phone.write_wav(out_dir / "call.wav")
    with open(out_dir / "events.jsonl", "w") as f:
        for e in events:
            f.write(json.dumps(e, default=str) + "\n")
    with open(out_dir / "output.json", "w") as f:
        json.dump(outputs[0] if outputs else {}, f, indent=2, default=str)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default=time.strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--delivery", choices=["on", "off"], default="on")
    parser.add_argument("--prompt", choices=["monica", "figures"], default="monica")
    parser.add_argument("--voice-id", default="56e35e2d-6eb6-4226-ab8b-9776515a7094")  # Cartesia "Kavita"
    parser.add_argument("--tts-model", default="sonic-3.6")
    parser.add_argument("--max-minutes", type=float, default=5)
    # multi: Deepgram nova-3 code-switching (Hindi, English, Hinglish); en: the English-only model sim_call uses.
    parser.add_argument("--stt", choices=["multi", "en"], default="multi")
    args = parser.parse_args()

    out_dir = REPO / "runs" / "live" / f"{args.tag}-{args.prompt}-delivery-{args.delivery}"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Bolna logs to stdout; in a live call that buries the prompt, so the log goes to the run folder only.
    handler = logging.FileHandler(out_dir / "bolna.log")
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    logging.getLogger().handlers = [handler]

    asyncio.run(run(out_dir, args))
    write_transcript(out_dir)
    print((out_dir / "transcript.txt").read_text())
    print(f"-> {out_dir}")


if __name__ == "__main__":
    main()
