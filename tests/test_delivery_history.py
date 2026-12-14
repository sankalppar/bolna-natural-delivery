"""The task manager removes the LLM's delivery labels where the reply enters it, before anything else reads it.

The reply is accumulated (llm_response += data) before the stop-word filter runs, so a filter in the wrong place
cleans the voice and leaves the label in history. Removal happens on each piece as the LLM wrapper yields it,
after the wrapper's 40-character buffer: the label then shares the first piece instead of delaying it.

The history keeps the style in a hidden "delivery" key, bookkeeping that never reaches a provider, a transcript
or a webhook; with_delivery_labels() puts it back as the opening label only in the next LLM request, so the model
keeps seeing how it labelled its earlier replies and keeps doing it.

Each test names what goes wrong without it. The loop is shared by every agent type (simple, graph and
knowledgebase agents all stream through __do_llm_generation_impl), and by a fallback LLM that never labels.
"""

import copy
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bolna.agent_manager.models import ComponentLatencies
from bolna.agent_manager.task_manager import TaskManager
from bolna.enums import ChatRole
from bolna.helpers.conversation_history import ConversationHistory
from bolna.helpers.delivery import clean_reply, with_delivery_labels
from bolna.helpers.utils import format_messages
from bolna.llms.message_models import strip_internal_keys
from bolna.llms.types import LatencyData, LLMStreamChunk

# As the wrapper yields it: ~40-character pieces cut at the last space, the space dropped.
TAGGED = ["[empathetic] I understand, these", "things can happen. [pause] May I know by", "*when* you could pay?"]
CLEAN = "I understand, these things can happen. May I know by when you could pay?"
UNTAGGED = ["Great, thank you. Before we begin,", "would you like Hindi or English?"]


def generation_tm(pieces, natural_delivery=True, turn_based=False, trace=None):
    """A task manager running the real generation loop over a fake LLM stream."""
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
    tm.hangup_triggered = False
    tm.conversation_ended = False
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

    tm.spoken = []  # (text, meta) handed to the synthesizer, meta copied at that moment

    async def handle(next_step, text_chunk, should_bypass_synth, meta_info, **kwargs):
        trace.append(("synth", text_chunk))
        tm.spoken.append((text_chunk, copy.deepcopy(meta_info)))

    tm._handle_llm_output = AsyncMock(side_effect=handle)
    return tm


async def run(tm):
    meta_info = {"llm_start_time": time.time(), "sequence_id": 4, "turn_id": 4, "_non_fatal_errors": []}
    tm._append_eager_llm_stub(meta_info)
    await tm._TaskManager__do_llm_generation_impl(
        [{"role": "user", "content": "i lost my job"}], meta_info, "synthesizer"
    )
    return meta_info


def stored_reply(tm):
    meta_info, _messages, llm_response = tm._TaskManager__store_into_history.call_args.args[:3]
    return " ".join(llm_response.split()), meta_info


def spoken_text(tm):
    return " ".join("".join(text for text, _ in tm.spoken).split())


# --- B1 / B3 / D2: labels never pass the entry point ----------------------------------------------------------------


@pytest.mark.parametrize("turn_based", [False, True], ids=["voice", "chat"])
async def test_the_history_gets_the_reply_without_labels(turn_based):
    """Without this: history holds "[empathetic] I understand ... [pause] May I know by *when*", the next request
    shows the model its labels as spoken words, and the transcript the customer downloads shows them too."""
    tm = generation_tm(TAGGED, turn_based=turn_based)
    await run(tm)
    assert stored_reply(tm)[0] == CLEAN


@pytest.mark.parametrize("turn_based", [False, True], ids=["voice", "chat"])
async def test_the_voice_or_chat_gets_the_reply_without_labels(turn_based):
    """Without this: whatever the provider (ElevenLabs, Sarvam, a chat widget), "[empathetic]" is read or shown."""
    tm = generation_tm(TAGGED, turn_based=turn_based)
    await run(tm)
    assert spoken_text(tm) == CLEAN


async def test_the_style_and_cues_travel_in_meta_info():
    """Without this: the label is removed and its meaning lost; the reply is voiced neutrally."""
    tm = generation_tm(TAGGED)
    await run(tm)
    assert {meta.get("delivery") for _, meta in tm.spoken} == {"empathetic"}
    pauses = [(text, meta.get("delivery_pauses", ())) for text, meta in tm.spoken]
    assert any(text[p:].startswith("May") for text, offsets in pauses for p in offsets)
    assert stored_reply(tm)[1].get("delivery") == "empathetic"  # what the history entry is stored with


async def test_off_the_reply_is_handled_as_today():
    """Without this: agents that never asked for labels lose any bracketed text their prompts produce."""
    tm = generation_tm(["Tap [Repayment] in the app and", "choose UPI."], natural_delivery=False)
    await run(tm)
    assert stored_reply(tm)[0] == "Tap [Repayment] in the app and choose UPI."
    assert all("delivery" not in meta for _, meta in tm.spoken)


# --- H1 / H2 / H3: the first word is not delayed ------------------------------------------------------------------------


async def test_the_first_piece_is_spoken_as_soon_as_the_llm_yields_it():
    """Without this: the extractor waits for the next piece to be sure the label is over; first audio is late."""
    trace = []
    tm = generation_tm(TAGGED, trace=trace)
    await run(tm)
    assert trace[:2] == [("llm", TAGGED[0]), ("synth", "I understand, these")]


async def test_the_label_shares_the_first_piece_instead_of_delaying_it():
    """Removing the label before the wrapper's 40-character buffer would make the buffer wait for 40 spoken
    characters, adding the label's tokens to time-to-first-audio. Removed after it, the first piece leaves at
    the same moment, carrying fewer words."""
    tm = generation_tm(TAGGED)
    await run(tm)
    assert tm.spoken[0][0] == TAGGED[0].removeprefix("[empathetic] ")


async def test_a_reply_without_a_label_is_not_held():
    """Without this: a fallback LLM, or a turn the model didn't label, waits on a label that never comes."""
    trace = []
    tm = generation_tm(UNTAGGED, trace=trace)
    await run(tm)
    assert trace[:2] == [("llm", UNTAGGED[0]), ("synth", UNTAGGED[0])]
    assert {meta.get("delivery") for _, meta in tm.spoken} == {"neutral"}


# --- B2: text that skips the streaming path -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("[empathetic] Let me check that for you.", "Let me check that for you."),
        ("Let me check. [pause] One moment.", "Let me check. One moment."),
        ("Tap [Repayment] and pay *now*.", "Tap [Repayment] and pay now."),
        ("[calm]", ""),
    ],
)
def test_a_whole_reply_is_cleaned_for_paths_that_skip_streaming(raw, clean):
    """The text sent alongside a tool call (textual_response) is assembled inside the LLM wrappers and stored
    straight into history. Without this: that path keeps "[empathetic] Let me check that" in history."""
    assert clean_reply(raw) == clean


# --- B4 / B6: the hidden style ----------------------------------------------------------------------------------------------


def _history():
    history = ConversationHistory([{"role": ChatRole.SYSTEM, "content": "sys"}])
    history.append_user("i lost my job last month")
    history.append_assistant(CLEAN, turn_id=4, response_uid="r4", delivery="empathetic")
    history.append_user("maybe by the twentieth")
    history.append_assistant("Thank you, I have noted the twentieth.", turn_id=5, response_uid="r5", delivery="neutral")
    return history


def test_the_hidden_style_never_reaches_a_provider():
    """Without this: OpenAI-compatible providers forward the message dict verbatim and reject or choke on an
    unknown "delivery" key (Bolna strips its other bookkeeping keys for exactly this reason)."""
    for message in strip_internal_keys(_history().get_copy()):
        assert "delivery" not in message


def test_the_transcript_never_shows_the_style():
    """Without this: the call transcript (and the extraction/summary tasks that read it) shows tone."""
    transcript = format_messages(_history().get_copy())
    assert "empathetic" not in transcript and "[" not in transcript


def test_the_next_request_shows_the_model_its_own_labels():
    """Without this: after a few clean turns in history the model imitates its unlabelled replies and stops
    labelling; delivery silently goes neutral for the rest of the call."""
    messages = with_delivery_labels(_history().get_copy())
    assistant = [m["content"] for m in messages if m["role"] == ChatRole.ASSISTANT]
    assert assistant == [f"[empathetic] {CLEAN}", "Thank you, I have noted the twentieth."]


def test_putting_labels_back_does_not_touch_the_history():
    history = _history()
    with_delivery_labels(history.get_copy())
    assert [m["content"] for m in history.get_copy() if m["role"] == ChatRole.ASSISTANT][0] == CLEAN


# --- B5: after a barge-in ------------------------------------------------------------------------------------------------------


def _heard(original, heard):
    return heard or ""


def test_a_trimmed_reply_keeps_its_style_and_only_the_heard_words():
    """Without this: the trim drops the hidden key (the model then sees an unlabelled reply), or the label is put
    back on words the caller never heard."""
    history = _history()
    history.sync_turn_after_interruption(4, "I understand, these things can happen.", _heard)
    messages = with_delivery_labels(history.get_copy())
    assert [m["content"] for m in messages if m["role"] == ChatRole.ASSISTANT][0] == (
        "[empathetic] I understand, these things can happen."
    )


def test_a_reply_nobody_heard_leaves_no_label_behind():
    """Without this: an empty assistant turn "[empathetic] " survives the trim and the model thinks it spoke."""
    history = _history()
    history.sync_turn_after_interruption(4, "", _heard)
    messages = with_delivery_labels(history.get_copy())
    assert all(
        m["content"].strip() and m["content"] != "[empathetic]" for m in messages if m["role"] == ChatRole.ASSISTANT
    )
    assert sum(m["role"] == ChatRole.ASSISTANT for m in messages) == 1
