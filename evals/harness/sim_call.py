"""Simulated call through the real Bolna pipeline, no phone line or server.

Runs AssistantManager -> TaskManager with the default input/output handlers attached to a fake websocket. Caller
turns go in as text messages; agent audio comes back, is placed on a playback timeline, and every audio mark is
acked when its audio would have finished playing, so history sync sees the same evidence a real client sends.

Usage:
    .venv/bin/python evals/harness/sim_call.py                      # default smoke script
    .venv/bin/python evals/harness/sim_call.py --tag smoke-v0

Writes runs/sim/<tag>/: call.wav (whole call on one timeline), events.jsonl, output.json (task output), bolna.log.
"""

import argparse
import asyncio
import base64
import io
import json
import logging
import os
import sys
import time
import wave
from pathlib import Path
from unittest import mock

import numpy as np
import yaml
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[2]
load_dotenv(REPO / ".env")
sys.path.insert(0, str(REPO))
# The simple agent builds OpenAI/Azure clients for the LLM hangup check and voicemail detection even when both are
# off (hangup_after_LLMCall and voicemail default to False), and a client without a key raises. Placeholders as in
# tests/conftest.py; a real key in .env wins.
os.environ.setdefault("OPENAI_API_KEY", "unused-placeholder")
os.environ.setdefault("AZURE_OPENAI_API_KEY", "unused-placeholder")
os.environ.setdefault("AZURE_OPENAI_BASE_URL", "https://unused-placeholder.openai.azure.com")

from starlette.websockets import WebSocketDisconnect  # noqa: E402

from evals.harness.caller_voice import CALLER_RATE, caller_pcm  # noqa: E402

from bolna.agent_manager import task_manager  # noqa: E402
from bolna.agent_manager.assistant_manager import AssistantManager  # noqa: E402
from bolna.helpers.delivery import TagExtractor  # noqa: E402
from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer  # noqa: E402
from bolna.models import (  # noqa: E402
    CartesiaConfig,
    LlmAgent,
    SimpleLlmAgent,
    Synthesizer,
    Task,
    ToolsChainModel,
    ToolsConfig,
    Transcriber,
)

SAMPLE_RATE = 24000  # WEBCALL_TTS_SAMPLE_RATE: the default output handler sends 16-bit mono PCM at this rate
SETTLE_S = 1.5  # silence after the last audio finishes before the next caller turn
TURN_TIMEOUT_S = 25

# Bolna's own "Reminders agent" template (credit-card collections, platform import), unmodified.
SYSTEM_PROMPT = (Path(__file__).resolve().parents[1] / "agents" / "collections_monica.md").read_text()

# Section 2, Question 1 of that prompt.
WELCOME = (
    "Hello, I'm Monica, calling from Bolna Credit Card Services. I'm reaching out regarding your "
    "Bolna Credit Card account. Would this be a good time to talk?"
)

# Agrees to talk, picks English, then the hardship line (the brief's moment 1).
CALLS_FILE = Path(__file__).resolve().parents[1] / "calls" / "debt_calls.yaml"

DEFAULT_TURNS = [
    "Yes, tell me.",
    "English is fine.",
    "Actually I lost my job last month. I can't pay this week.",
]


class FakeWebSocket:
    """Stands in for the browser/client side of the default websocket."""

    def __init__(self, events):
        self.incoming = asyncio.Queue()
        self.events = events
        self.t0 = time.monotonic()
        self.play_end = 0.0  # call-clock second at which queued agent audio finishes playing
        self.last_audio_ts = None
        self.audio = []  # agent: (start_s, int16 array @ SAMPLE_RATE)
        self.caller_audio = []  # caller: (start_s, int16 array @ CALLER_RATE)
        self.caller_buffer, self.caller_pos = None, 0
        self.ack_queue = asyncio.Queue()
        self.cleared = 0  # barge-ins so far
        self.caller_language = "en"
        self.caller_done_at = 0.0

    def now(self):
        return time.monotonic() - self.t0

    def log(self, kind, **data):
        self.events.append({"t": round(self.now(), 3), "kind": kind, **data})

    # --- methods the default handlers call ---
    async def receive_json(self):
        message = await self.incoming.get()
        if message is None:
            raise WebSocketDisconnect(code=1000)
        return message

    async def send_json(self, response):
        if response.get("type") == "audio":
            raw = base64.b64decode(response["data"])
            pcm = _to_pcm16(raw)
            if pcm is None or len(pcm) == 0:
                return
            start = max(self.now(), self.play_end)
            self.play_end = start + len(pcm) / SAMPLE_RATE
            self.last_audio_ts = self.now()
            self.audio.append((start, pcm))
            self.log("agent_audio", start=round(start, 3), dur=round(len(pcm) / SAMPLE_RATE, 3))
        elif response.get("type") == "clear":
            self.clear()
        else:
            self.log("agent_text", data=response.get("data"))

    def clear(self):
        """Barge-in: a player stops at once, dropping the audio it has not played and the marks it will not reach."""
        now = self.now()
        played = []
        for start, pcm in self.audio:
            if start < now:
                played.append((start, pcm[: int((now - start) * SAMPLE_RATE)]))
        self.audio = played
        self.play_end = now
        self.cleared += 1
        self.log("clear")

    async def send_text(self, text):
        message = json.loads(text)
        if message.get("type") != "mark":
            self.log("other", data=message)
            return
        # A player acks marks in the order it reaches them: a pre-mark when its chunk starts playing, a post-mark
        # when it ends. Both come due at play_end as of now. One FIFO keeps acks due at the same instant in order.
        self.ack_queue.put_nowait((self.play_end, message["name"], self.cleared))

    async def ack_loop(self):
        while True:
            due, name, cleared = await self.ack_queue.get()
            await asyncio.sleep(max(0.0, due - self.now()))
            if cleared == self.cleared:  # its audio was not dropped by a barge-in
                self.incoming.put_nowait({"type": "mark", "name": name})

    async def close(self):
        self.log("ws_closed")

    # --- driver side: a microphone that streams caller speech, and silence between lines ---
    async def mic_loop(self):
        """20 ms linear16 frames in real time, as a browser mic would send them."""
        frame = CALLER_RATE // 50
        next_send = time.monotonic()
        while True:
            if self.caller_buffer is not None and self.caller_pos < len(self.caller_buffer):
                chunk = self.caller_buffer[self.caller_pos : self.caller_pos + frame]
                self.caller_pos += frame
                if len(chunk) < frame:
                    chunk = np.pad(chunk, (0, frame - len(chunk)))
            else:
                chunk = np.zeros(frame, dtype=np.int16)
            self.incoming.put_nowait({"type": "audio", "data": base64.b64encode(chunk.tobytes()).decode()})
            next_send += 0.02
            await asyncio.sleep(max(0.0, next_send - time.monotonic()))

    async def say(self, text):
        """Speak a caller line and return once its last frame has been sent."""
        pcm = caller_pcm(text, language=self.caller_language)
        start = self.now()
        self.log("caller_says", data=text, dur=round(len(pcm) / CALLER_RATE, 3))
        self.caller_audio.append((start, pcm))
        self.caller_buffer, self.caller_pos = pcm, 0
        while self.caller_pos < len(pcm):
            await asyncio.sleep(0.02)
        self.caller_done_at = self.now()
        self.log("caller_done")

    async def reply_started(self):
        """When the reply to the caller's last line started playing."""
        while not any(start >= self.caller_done_at for start, _ in self.audio):
            await asyncio.sleep(0.02)
        return min(start for start, _ in self.audio if start >= self.caller_done_at)

    async def wait_for_agent(self):
        """Until the agent has spoken and then been silent for SETTLE_S, or the timeout."""
        start = self.now()
        heard_any = False
        while self.now() - start < TURN_TIMEOUT_S:
            await asyncio.sleep(0.1)
            if self.last_audio_ts is not None and self.last_audio_ts >= start:
                heard_any = True
            if heard_any and self.now() > self.play_end + SETTLE_S:
                return True
        return heard_any

    def write_wav(self, path):
        """Agent and caller on one 24 kHz timeline, as a listener on the call would hear it."""
        segments = list(self.audio) + [(start, _upsample(pcm)) for start, pcm in self.caller_audio]
        if not segments:
            return
        total = int((max(s + len(a) / SAMPLE_RATE for s, a in segments) + 0.5) * SAMPLE_RATE)
        track = np.zeros(total, dtype=np.int32)
        for start, pcm in segments:
            i = int(start * SAMPLE_RATE)
            track[i : i + len(pcm)] += pcm
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(np.clip(track, -32768, 32767).astype(np.int16).tobytes())


def _upsample(pcm):
    """Caller audio 16 kHz -> 24 kHz by linear interpolation; only for the listening track."""
    n = int(len(pcm) * SAMPLE_RATE / CALLER_RATE)
    return np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm).astype(np.int16)


def _to_pcm16(raw):
    if len(raw) <= 1:  # end-of-stream sentinel
        return None
    if raw[:4] == b"RIFF":
        with wave.open(io.BytesIO(raw)) as w:
            raw = w.readframes(w.getnframes())
    return np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16)


def llm_settings():
    """Bolna's provider and model for the LiteLLM id in EVAL_LLM_MODEL: OpenAI through Bolna's own OpenAI client,
    anything else through its LiteLLM wrapper."""
    model = os.environ.get("EVAL_LLM_MODEL", "anthropic/claude-haiku-4-5")
    provider, name = model.split("/", 1)
    return {"provider": "openai", "model": name} if provider == "openai" else {"provider": provider, "model": model}


def build_agent_config(voice_id, tts_model, natural_delivery=False, stt="en"):
    # Built directly: Assistant.add_task never puts a given transcriber into tools_config.
    tools = ToolsConfig(
        input={"format": "wav", "provider": "default"},
        output={"format": "wav", "provider": "default"},
        llm_agent=LlmAgent(
            agent_type="simple_llm_agent",
            agent_flow_type="streaming",
            # A dict: LlmAgent's validator rejects a model instance (examples/simple_assistant.py trips on this).
            llm_config=SimpleLlmAgent(**llm_settings(), temperature=0.1, max_tokens=150).model_dump(),
        ),
        # "multi": nova-3 code-switching, for a caller who speaks Hindi or mixes it with English.
        transcriber=Transcriber(
            provider="deepgram", model="nova-3" if stt == "multi" else "nova-2", stream=True, language=stt
        ),
        synthesizer=Synthesizer(
            provider="cartesia",
            provider_config=CartesiaConfig(
                voice="Kavita", voice_id=voice_id, model=tts_model, language="en", natural_delivery=natural_delivery
            ),
            stream=True,
            audio_format="pcm",
            caching=False,
        ),
    )
    task = Task(
        tools_config=tools,
        toolchain=ToolsChainModel(execution="parallel", pipelines=[["transcriber", "llm", "synthesizer"]]),
        task_type="conversation",
    ).model_dump()
    return {"agent_name": "sim_agent", "agent_welcome_message": WELCOME, "tasks": [task]}


def figures_prompt():
    """The Monica template with its dues as customer data and without its "numbers in words" rule, so the agent
    writes ₹1,24,500 and BCC92047815 and the pipeline decides how they are said (as in figures_experiment.py)."""
    from evals.delivery.figures_experiment import AS_DATA, RECIPIENT, WORDS_RULE

    prompt = SYSTEM_PROMPT
    for old, new in AS_DATA:
        prompt = prompt.replace(old, new)
    return WORDS_RULE.sub("", prompt), RECIPIENT


def reply_spans(events, audio):
    """Each agent reply's span of audio: the welcome (after=-1), then the reply to each caller line."""
    said = [e for e in events if e["kind"] == "caller_says"]
    done = [e["t"] for e in events if e["kind"] == "caller_done"]
    bounds = [(-1, None, 0.0, said[0]["t"] if said else float("inf"))]
    for i, line in enumerate(said):
        bounds.append(
            (
                i,
                line["data"],
                done[i] if i < len(done) else line["t"],
                said[i + 1]["t"] if i + 1 < len(said) else float("inf"),
            )
        )
    spans = []
    for after, caller, start, stop in bounds:
        chunks = [(t, len(pcm) / SAMPLE_RATE) for t, pcm in audio if start <= t < stop]
        voice = "".join(e["text"] for e in events if e["kind"] == "voice_sent" and start <= e["t"] < stop)
        if chunks:
            first, end = chunks[0][0], max(t + d for t, d in chunks)
            latency = None if after < 0 else round(first - start, 3)
            spans.append(
                {
                    "after": after,
                    "caller": caller,
                    "start": round(first, 3),
                    "end": round(end, 3),
                    "first_audio_s": latency,
                    "voice": voice,
                }
            )
    return spans


async def run(turns, out_dir, voice_id, tts_model, natural_delivery=False, prompt="monica", stt="en", caller="en"):
    system_prompt, recipient = figures_prompt() if prompt == "figures" else (SYSTEM_PROMPT, {})
    events = []
    ws = FakeWebSocket(events)
    ws.caller_language = caller
    manager = AssistantManager(
        build_agent_config(voice_id, tts_model, natural_delivery=natural_delivery, stt=stt),
        ws=ws,
        assistant_id="sim_agent",
        prompt_responses={"task_1": {"system_prompt": system_prompt}},
        # The browser path. Outside it the default output handler never gets the welcome out
        # ('DefaultOutputHandler' object has no attribute 'set_stream_sid').
        is_web_based_call=True,
        context_data={"recipient_data": recipient},
    )
    outputs = []

    async def consume():
        async for _, task_output in manager.run(local=True):
            outputs.append(task_output)
            break  # only the conversation task

    send = CartesiaSynthesizer.sender

    async def recorded_send(synth, text, sequence_id, end_of_llm_stream=False):
        """What the voice was asked to say, tags included, for judging how well it followed them."""
        if text:
            ws.log("voice_sent", sequence_id=sequence_id, text=text)
        return await send(synth, text, sequence_id, end_of_llm_stream)

    extract = TagExtractor.feed

    def recorded_extract(extractor, text):
        """What the LLM wrote, labels included, piece by piece."""
        ws.log("llm_wrote", text=text)
        return extract(extractor, text)

    label = task_manager.with_delivery_labels

    def recorded_request(messages):
        """The history the next LLM request carries, with its hidden styles put back as labels."""
        labelled = label(messages)
        ws.log("llm_request", messages=[{"role": str(m.get("role")), "content": m.get("content")} for m in labelled])
        return labelled

    patches = [
        mock.patch.object(CartesiaSynthesizer, "sender", recorded_send),
        mock.patch.object(TagExtractor, "feed", recorded_extract),
        mock.patch.object(task_manager, "with_delivery_labels", recorded_request),
    ]
    for patch in patches:
        patch.start()
    call = asyncio.create_task(consume())
    ws.incoming.put_nowait({"type": "init", "meta_data": {"context_data": {}}})  # web client hello: plays welcome
    mic = asyncio.create_task(ws.mic_loop())
    acker = asyncio.create_task(ws.ack_loop())
    ok = await ws.wait_for_agent()  # welcome message
    ws.log("welcome_done", ok=ok)
    # A turn is a line, or {say, barge_in_after_s}: spoken that long into the agent's reply, over it.
    turns = [{"say": turn} if isinstance(turn, str) else turn for turn in turns]
    for turn, after in zip(turns, [*turns[1:], {}]):
        if "barge_in_after_s" in turn:
            started = await ws.reply_started()
            await asyncio.sleep(max(0.0, started + turn["barge_in_after_s"] - ws.now()))
        await ws.say(turn["say"])
        if "barge_in_after_s" not in after:
            ok = await ws.wait_for_agent()
            ws.log("turn_done", ok=ok)
    mic.cancel()
    acker.cancel()
    ws.incoming.put_nowait(None)  # caller hangs up
    try:
        await asyncio.wait_for(call, timeout=30)
    except asyncio.TimeoutError:
        ws.log("call_end_timeout")
        call.cancel()
    for patch in patches:
        patch.stop()

    ws.write_wav(out_dir / "call.wav")
    agent_only = FakeWebSocket([])
    agent_only.audio = ws.audio
    agent_only.write_wav(out_dir / "agent.wav")  # the agent's track alone, on the call clock, for judging
    (out_dir / "replies.json").write_text(json.dumps(reply_spans(events, ws.audio), indent=2, ensure_ascii=False))
    with open(out_dir / "events.jsonl", "w") as f:
        for e in events:
            f.write(json.dumps(e, default=str) + "\n")
    with open(out_dir / "output.json", "w") as f:
        json.dump(outputs[0] if outputs else {}, f, indent=2, default=str)
    return events, outputs


def write_transcript(out_dir):
    """What the LLM saw and said, as a plain script, for reading next to call.wav."""
    messages = json.loads((out_dir / "output.json").read_text())["messages"]
    lines = [f"{m['role'].upper():9} {m['content'].strip()}" for m in messages if m["role"] != "system"]
    (out_dir / "transcript.txt").write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default=time.strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--voice-id", default="56e35e2d-6eb6-4226-ab8b-9776515a7094")  # Cartesia "Kavita"
    parser.add_argument("--tts-model", default="sonic-3.6")
    parser.add_argument("--turns", nargs="*", default=DEFAULT_TURNS)
    parser.add_argument(
        "--call", nargs="*", help="scripted calls in evals/calls/debt_calls.yaml, or 'all' (overrides --turns)"
    )
    parser.add_argument("--delivery", choices=["on", "off"], default="off")
    args = parser.parse_args()

    scripted = yaml.safe_load(CALLS_FILE.read_text())["calls"]
    names = list(scripted) if args.call == ["all"] else args.call or [None]
    for name in names:
        call = scripted[name] if name else {"turns": args.turns}
        out_dir = REPO / "runs" / "sim" / args.tag / (name or "")
        out_dir.mkdir(parents=True, exist_ok=True)
        # Bolna logs to stdout; keep it in the run folder.
        handler = logging.FileHandler(out_dir / "bolna.log")
        handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(handler)
        events, outputs = asyncio.run(
            run(
                call["turns"],
                out_dir,
                args.voice_id,
                args.tts_model,
                natural_delivery=args.delivery == "on",
                prompt=call.get("prompt", "monica"),
                stt=call.get("stt", "en"),
                caller=call.get("caller_language", "en"),
            )
        )
        logging.getLogger().removeHandler(handler)
        for e in events:
            if e["kind"] != "agent_audio":
                print(e)
        write_transcript(out_dir)
        print(f"audio chunks: {sum(e['kind'] == 'agent_audio' for e in events)}  ->  {out_dir}")


if __name__ == "__main__":
    main()
