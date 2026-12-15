"""Natural delivery inside the call pipeline: the generation loop, Cartesia, history, barge-in and the reply cache.

The rule behind every test: the voice may be sent more than the words (tags, pauses) or other forms of them
(amounts as words), but history, transcripts and marks hold only the clean reply, and only what was heard.
"""

import copy
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bolna.agent_manager.interruption_manager import InterruptionManager
from bolna.agent_manager.models import ComponentLatencies
from bolna.agent_manager.task_manager import TaskManager
from bolna.enums import ChatRole
from bolna.helpers import tts_clips
from bolna.helpers import tts_response_cache as cache_module
from bolna.helpers.conversation_history import ConversationHistory
from bolna.helpers.delivery import (
    CARTESIA_SPEED_RANGE,
    DeliveryShaper,
    Spoken,
    in_a_row,
    render,
    strip_tags,
    with_delivery_labels,
)
from bolna.helpers.mark_event_meta_data import MarkEventMetaData
from bolna.helpers.tts_response_cache import TtsResponseCache, encode_clip
from bolna.helpers.utils import format_messages
from bolna.llms.message_models import strip_internal_keys
from bolna.llms.types import LatencyData, LLMStreamChunk
from bolna.prompts import DELIVERY_PROMPT
from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer
from bolna.synthesizer.deepgram_synthesizer import DeepgramSynthesizer
from bolna.synthesizer.synthesizer_pool import SynthesizerPool

# A reply as the LLM wrapper yields it: ~40-character pieces cut at the last space, the space dropped.
TAGGED = ["[empathetic] I understand, these", "things can happen. [pause] May I know by", "when you could pay?"]
CLEAN = "I understand, these things can happen. May I know by when you could pay?"
UNTAGGED = ["Great, thank you. Before we begin,", "would you like Hindi or English?"]


# --- doubles ---------------------------------------------------------------------------------------------------------


def generation_tm(pieces, natural_delivery=True, turn_based=False, trace=None):
    """A task manager running the real generation loop (__do_llm_generation_impl) over a fake LLM stream."""
    trace = [] if trace is None else trace

    async def generate(messages, synthesize, meta_info):
        latency = LatencyData(sequence_id=4, first_token_latency_ms=300.0)
        for i, piece in enumerate(pieces):
            trace.append(("llm", piece))
            yield LLMStreamChunk(data=piece, end_of_stream=i == len(pieces) - 1, latency=latency)

    tm = TaskManager.__new__(TaskManager)
    tm.natural_delivery = natural_delivery
    tm.conversation_start_init_ts = time.time() * 1000
    tm.llm_latencies = ComponentLatencies()
    tm.llm_config = {"model": "claude-haiku-4-5"}
    tm.hangup_triggered = tm.conversation_ended = False
    tm.stream = True
    tm.turn_based_conversation = turn_based
    tm.language = "en"
    tm.tools = {
        "transcriber": SimpleNamespace(turn_counter=4),
        "input": MagicMock(reset_response_heard_by_user=MagicMock()),
        "llm_agent": MagicMock(generate=generate),
    }
    tm._inject_language_instruction = lambda messages: messages
    tm.prompt_transcript_due = lambda speculative=False: False
    tm.language_lock_reminder_due = lambda: False
    tm._TaskManager__process_stop_words = lambda data, meta_info: data
    tm._TaskManager__store_into_history = MagicMock()
    tm.spoken = []  # what the loop hands on for the voice: (text, meta at that moment)

    async def handle(next_step, text_chunk, should_bypass_synth, meta_info, **kwargs):
        trace.append(("voice", text_chunk))
        tm.spoken.append((text_chunk, copy.deepcopy(meta_info)))

    tm._handle_llm_output = AsyncMock(side_effect=handle)
    return tm


async def run(tm):
    meta_info = {"llm_start_time": time.time(), "sequence_id": 4, "turn_id": 4, "_non_fatal_errors": []}
    tm._append_eager_llm_stub(meta_info)
    await tm._TaskManager__do_llm_generation_impl(
        [{"role": "user", "content": "i lost my job"}], meta_info, "synthesizer"
    )


def stored_reply(tm):
    return " ".join(tm._TaskManager__store_into_history.call_args.args[2].split())


def _caller_tm():
    tm = MagicMock()
    tm.is_sequence_id_in_current_ids.return_value = True
    return tm


def cartesia(**kwargs):
    synth = CartesiaSynthesizer(
        voice_id="v", voice="v", synthesizer_key="key", stream=True, task_manager_instance=_caller_tm(), **kwargs
    )
    synth.sender = AsyncMock()
    return synth


def deepgram():
    synth = DeepgramSynthesizer(
        voice_id="v", voice="v", synthesizer_key="key", stream=True, task_manager_instance=_caller_tm()
    )
    synth.sender = AsyncMock()
    return synth


async def push(synth, text, meta):
    await synth.push({"data": text, "meta_info": meta})
    if synth.sender_task:
        await synth.sender_task


def reply_meta(sequence_id, end, style="neutral", pauses=(), category=None):
    meta = {
        "sequence_id": sequence_id,
        "turn_id": sequence_id,
        "end_of_llm_stream": end,
        "delivery_style": style,
        "delivery_pauses": pauses,
    }
    if category:
        meta["message_category"] = category
    return meta


def sent(synth, sequence_id=None):
    return "".join(c.args[0] for c in synth.sender.await_args_list if sequence_id is None or c.args[1] == sequence_id)


# --- the LLM is asked for labels --------------------------------------------------------------------------------------


def agent_task(natural_delivery):
    return {
        "task_type": "conversation",
        "toolchain": {"execution": "parallel", "pipelines": [["transcriber", "llm", "synthesizer"]]},
        "tools_config": {
            "llm_agent": {
                "agent_type": "simple_llm_agent",
                "agent_flow_type": "streaming",
                "llm_config": {"model": "gpt-4.1-mini", "provider": "openai", "max_tokens": 100, "temperature": 0.1},
            },
            "synthesizer": {
                "provider": "cartesia",
                "provider_config": {"voice": "Kavita", "voice_id": "v", "natural_delivery": natural_delivery},
                "stream": True,
            },
            "transcriber": {"provider": "deepgram", "model": "nova-2", "language": "en", "stream": True},
            "input": {"provider": "default"},
            "output": {"provider": "default"},
        },
        "task_config": {},
    }


async def test_only_an_agent_with_delivery_is_asked_for_labels(monkeypatch):
    """Delivery on with no labelling instructions leaves every reply neutral, which no other test would notice."""
    monkeypatch.setenv("DEEPGRAM_AUTH_TOKEN", "test")
    monkeypatch.setenv("CARTESIA_API_KEY", "test")
    for natural_delivery in (True, False):
        tm = TaskManager("agent", 0, agent_task(natural_delivery), MagicMock())
        if getattr(tm, "synthesizer_monitor_task", None):
            tm.synthesizer_monitor_task.cancel()
        await tm.load_prompt("agent", 0, True, prompt_responses={"task_1": {"system_prompt": "Be helpful."}})
        assert (DELIVERY_PROMPT in tm.conversation_history.get_copy()[0]["content"]) == natural_delivery


# --- clean text everywhere but the voice -----------------------------------------------------------------------------


async def test_labels_stay_out_of_history_and_marks():
    """History is accumulated before the stop-word filter, so labels must be removed before then."""
    tm = generation_tm(TAGGED)
    await run(tm)
    assert stored_reply(tm) == CLEAN

    voice = cartesia(natural_delivery=True)
    for text, meta in tm.spoken:
        await push(voice, text, meta)
    assert " ".join(strip_tags(sent(voice)).split()) == CLEAN
    assert '<break time="' in sent(voice)
    assert " ".join(" ".join(m["text"] for m in voice.text_queue).split()) == CLEAN


async def test_chat_and_fallback_voice_get_no_labels():
    chat = generation_tm(TAGGED, turn_based=True)
    await run(chat)
    assert " ".join(" ".join(t for t, _ in chat.spoken).split()) == CLEAN

    other = deepgram()
    for text, meta in chat.spoken:
        await push(other, text, meta)
    assert "<" not in sent(other) and "[" not in sent(other)

    voice = cartesia(natural_delivery=True)
    pool = SynthesizerPool({"en": voice}, "en", {})
    for i, piece in enumerate(["I understand, these things can happen.", "May I know by when?"]):
        await pool.push({"data": piece, "meta_info": reply_meta(1, i == 1, "empathetic", (0,) if i else ())})
        await voice.sender_task
    fallback = deepgram()
    for message in pool.open_turn:
        await push(fallback, message["data"], message["meta_info"])
    assert "<" not in sent(fallback)


# --- nothing changes where nothing should ----------------------------------------------------------------------------


async def test_delivery_off_or_welcome_line_is_unchanged():
    tm = generation_tm(["Tap [Repayment] in the app and", "choose UPI."], natural_delivery=False)
    await run(tm)
    assert stored_reply(tm) == "Tap [Repayment] in the app and choose UPI."
    assert " ".join(" ".join(t for t, _ in tm.spoken).split()) == "Tap [Repayment] in the app and choose UPI."

    off = cartesia()
    await push(off, "I understand. Your EMI of ₹1,24,500 is due.", reply_meta(1, True, "empathetic", (14,)))
    assert sent(off).strip() == "I understand. Your EMI of ₹1,24,500 is due."

    on = cartesia(natural_delivery=True)
    welcome = "Hello, this is Monica from [Bolna Card]. Your dues are ₹30,000."
    await push(on, welcome, {"sequence_id": -1, "end_of_llm_stream": True, "message_category": "agent_welcome_message"})
    assert sent(on).strip() == welcome


# --- first word ------------------------------------------------------------------------------------------------------


async def test_first_piece_is_not_delayed():
    """The label must come off the wrapper's piece, not before its 40-character buffer, or it adds to first audio."""
    for pieces, first in [(TAGGED, "I understand, these"), (UNTAGGED, UNTAGGED[0])]:
        trace = []
        await run(generation_tm(pieces, trace=trace))
        assert trace[:2] == [("llm", pieces[0]), ("voice", first)]


# --- barge-in --------------------------------------------------------------------------------------------------------


async def test_half_received_amount_is_dropped_on_interruption():
    """Sending "₹1,24," alone would be read as "one rupee twenty-four"."""
    voice = cartesia(natural_delivery=True)
    await push(voice, "I understand. Your EMI of ₹1,24,", reply_meta(1, False, "empathetic"))
    await voice.handle_interruption()
    await push(voice, "Okay, no problem. Take your time.", reply_meta(2, True))
    assert "1,24" not in sent(voice) and "lakh" not in sent(voice)
    assert strip_tags(sent(voice, 2)).strip() == "Okay, no problem. Take your time."


class _Input:
    last_heard_turn_id = last_heard_response_uid = None
    response_heard_by_user = ""
    response_heard_by_response = {}
    response_heard_by_turn = {}

    def get_current_mark_started_time(self):
        return 0.0


async def test_interrupted_during_pause_keeps_only_heard_text():
    """Cartesia marks carry no text; the share-of-audio estimate kept "...can happen. May" before the plan was used."""
    ack, ask = (
        "I understand, these things can happen. ",
        "May I know by when you expect to make the repayment so I can update your account?",
    )
    tm = TaskManager.__new__(TaskManager)
    tm.natural_delivery = True
    tm.interruption_manager = InterruptionManager()
    history = ConversationHistory()
    history.append_user("i lost my job last month")
    history.append_assistant((ack + ask).strip(), turn_id=8, response_uid="r8", delivery="empathetic")
    tm.conversation_history, tm.tools = history, {"input": _Input()}
    tm._turn_msg_map, tm._pending_assistant_history, tm._last_spoken_assistant = {8: history.messages[-1]}, {}, None
    tm._delivery_plans = {8: [Spoken(ack, speed=0.9), Spoken(ask, speed=0.9, pause_ms=400)]}
    tm.mark_event_meta_data = marks = MarkEventMetaData()

    now = time.time()
    for i, duration in enumerate([2.6, 0.4, 6.5]):  # acknowledgement, pause, the ask
        marks.update_data(
            f"m{i}",
            {
                "type": "",
                "turn_id": 8,
                "response_uid": "r8",
                "sequence_id": 8,
                "duration": duration,
                "sent_ts": now - 10,
            },
        )
    for i in (0, 1):  # their marks came back: played
        marks.mark_event_meta_data.pop(f"m{i}")
    await tm.sync_history(list(marks.mark_event_meta_data.items()), time.time())

    assert history.messages[-1]["content"] == ack.strip()


# --- the hidden style ------------------------------------------------------------------------------------------------


def _heard(original, heard):
    return heard or ""


def test_hidden_style_reaches_only_the_next_llm_request():
    history = ConversationHistory([{"role": ChatRole.SYSTEM, "content": "sys"}])
    history.append_user("i lost my job last month")
    history.append_assistant(CLEAN, turn_id=4, response_uid="r4", delivery="empathetic")
    history.append_user("maybe by the twentieth")
    history.append_assistant("Noted, the twentieth.", turn_id=5, response_uid="r5", delivery="neutral")

    assert all("delivery" not in m for m in strip_internal_keys(history.get_copy()))
    assert "empathetic" not in format_messages(history.get_copy())
    assistant = [m["content"] for m in with_delivery_labels(history.get_copy()) if m["role"] == ChatRole.ASSISTANT]
    assert assistant == [f"[empathetic] {CLEAN}", "Noted, the twentieth."]
    assert history.get_copy()[2]["content"] == CLEAN  # putting labels back does not touch the history

    history.sync_turn_after_interruption(4, "I understand, these things can happen.", _heard)
    assistant = [m["content"] for m in with_delivery_labels(history.get_copy()) if m["role"] == ChatRole.ASSISTANT]
    assert assistant[0] == "[empathetic] I understand, these things can happen."

    history.sync_turn_after_interruption(4, "", _heard)
    assistant = [m["content"] for m in with_delivery_labels(history.get_copy()) if m["role"] == ChatRole.ASSISTANT]
    assert assistant == ["Noted, the twentieth."]


# --- the reply cache -------------------------------------------------------------------------------------------------


def _cache_tm(cache):
    tm = TaskManager.__new__(TaskManager)
    tm.natural_delivery = True
    tm.tts_response_cache = cache
    tm._response_captures, tm._synth_pushed_sequences, tm._replayed_reply_keys = {}, set(), set()
    tm.synthesizer_cached_characters = 0
    tm.turn_based_conversation = tm.is_web_based_call = False
    tm.sampling_rate, tm.synthesizer_provider, tm.run_id = 8000, "cartesia", "run"
    tm.fixed_line_voices = {None: "voice"}
    tm.tools = {
        "output": SimpleNamespace(get_provider=lambda: "plivo"),
        "synthesizer": MagicMock(spec=["get_engine", "_upsert_turn_latency"]),
    }
    tm._TaskManager__enqueue_synthesized = MagicMock()
    return tm


async def test_reply_cache_key_includes_delivery():
    """A plain clip must not replay where a pause was asked, nor a clip recorded before amounts were said in words."""
    cache_module._manifests.clear()
    tts_clips._clips.clear()
    cache = TtsResponseCache(scope="org", min_plays=1, max_age_days=30, record_play=AsyncMock(return_value=1))
    prefix = cache.prefix("voice", "mulaw")
    clip = encode_clip("mulaw", [(b"\x7f" * 800, "x")])
    paused, amount, plain = (
        "I understand, these things can happen. May I know by when?",
        "Your EMI of ₹1,24,500 is due.",
        "Great, thank you.",
    )
    keys = {cache.object_key(prefix, text) for text in (paused, amount, plain)}  # plain readings, all stored
    cache_module._manifests[prefix] = cache_module.Manifest(keys=set(keys), loaded_at=time.time())
    for key in keys:
        tts_clips.remember_clip(key, clip)

    async def replays(text, style="neutral", pauses=()):
        meta = {
            "sequence_id": 3,
            "turn_id": 2,
            "end_of_llm_stream": True,
            "delivery_style": style,
            "delivery_pauses": pauses,
        }
        tm = _cache_tm(cache)
        with patch("bolna.agent_manager.task_manager.convert_to_request_log"):
            return await tm._TaskManager__replay_cached_reply(text, meta), tm

    assert not (await replays(paused, "empathetic", (paused.index("May"),)))[0]
    assert not (await replays(amount))[0]
    assert (await replays(plain))[0]

    _, tm = await replays(paused, "empathetic", (paused.index("May"),))
    [capture] = tm._response_captures.values()
    cache_module._manifests[prefix].keys.add(capture.object_key)
    tts_clips.remember_clip(capture.object_key, clip)
    assert (await replays(paused, "empathetic", (paused.index("May"),)))[0]
    cache_module._manifests.clear()
    tts_clips._clips.clear()


# --- one reply does not leak into the next ---------------------------------------------------------------------------


async def test_delivery_does_not_carry_into_the_next_reply():
    """A handoff line shares its Cartesia context with the reply after it."""
    voice = cartesia(natural_delivery=True)
    await push(voice, "I am sorry to hear that. When could you pay?", reply_meta(1, True, "empathetic", (25,)))
    await push(voice, "Great, thank you. Is there anything else?", reply_meta(2, True))
    assert sent(voice, 2).strip() == "Great, thank you. Is there anything else?"

    voice = cartesia(natural_delivery=True)
    await push(voice, "One moment please.", reply_meta(-1, True, category="handoff"))
    await push(
        voice,
        "I am sorry to hear that. When could you pay?",
        reply_meta(-1, True, "empathetic", (25,), category="language_switch_followup"),
    )
    calls = [c.args[0] for c in voice.sender.await_args_list]
    assert calls[0].strip() == "One moment please."
    assert "<break" in "".join(calls[1:])


# --- a caller who keeps not understanding ----------------------------------------------------------------------------


def test_repeated_slow_replies_step_down_to_a_floor():
    """The streak is read from history, so a reply nobody heard doesn't count."""
    reply = "Your EMI is eight thousand five hundred rupees, due on the fifteenth."
    history = ConversationHistory([{"role": ChatRole.SYSTEM, "content": "sys"}])
    history.append_assistant("Hello, I'm Monica from Bolna Credit Card Services.", turn_id=1, delivery="neutral")

    def answer(caller, style, turn_id):
        history.append_user(caller)
        shaper = DeliveryShaper(style=style, repeat=in_a_row(history.get_copy(), style))
        plan = shaper.feed(reply) + shaper.flush()
        history.append_assistant(reply, turn_id=turn_id, delivery=style)
        return plan

    speeds = [answer("what?", "slow", turn)[0].speed for turn in range(2, 8)]
    assert speeds[0] < 1.0
    assert speeds[0] > speeds[1] > speeds[2]  # slower each time
    assert all(a >= b for a, b in zip(speeds, speeds[1:]))
    assert speeds[-1] == speeds[-2]  # a floor, not an endless slide
    slowest = render([Spoken(reply, speed=speeds[-1])], "cartesia", base_speed=0.8)  # an agent already set slow
    ratios = [float(r) for r in re.findall(r'<speed ratio="([\d.]+)"/>', slowest)]
    assert ratios and min(ratios) >= CARTESIA_SPEED_RANGE[0]

    assert all(s.speed == 1.0 for s in answer("okay, got it", "neutral", 8))  # understood: today's pace
    assert answer("sorry, what?", "slow", 9)[0].speed == speeds[0]  # a new streak starts from the first step
