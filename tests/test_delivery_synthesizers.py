"""Natural delivery inside the synthesizers.

The task manager pushes clean text (labels already removed) and the cues in meta_info: "delivery" (the reply's
style), "delivery_pauses" and "delivery_stress" (offsets in that piece's text). Cartesia, with natural delivery
on, shapes and tags what it sends; every other voice ignores the cues. Marks, transcripts and the text a fallback
voice replays are built from what was pushed, so they never carry a tag.

Each test names what goes wrong without it.
"""

import re
from unittest.mock import AsyncMock, MagicMock

from bolna.helpers.delivery import strip_tags
from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer
from bolna.synthesizer.deepgram_synthesizer import DeepgramSynthesizer
from bolna.synthesizer.synthesizer_pool import SynthesizerPool

# A dues reply as the LLM wrappers stream it: cut at the last space in the buffer, the space dropped.
PIECES = [
    "As of today, your balance is rupees",
    "thirty thousand, due on the fifteenth",
    "December. Would you like to pay now?",
]
REPLY = " ".join(PIECES)


def _tm():
    tm = MagicMock()
    tm.is_sequence_id_in_current_ids.return_value = True
    return tm


def _cartesia(**kwargs):
    synth = CartesiaSynthesizer(
        voice_id="v", voice="v", synthesizer_key="key", stream=True, task_manager_instance=_tm(), **kwargs
    )
    synth.sender = AsyncMock()
    return synth


def _deepgram():
    synth = DeepgramSynthesizer(
        voice_id="v", voice="v", synthesizer_key="key", stream=True, task_manager_instance=_tm()
    )
    synth.sender = AsyncMock()
    return synth


def _message(piece, sequence_id=1, end=False, delivery="neutral", **cues):
    meta = {"sequence_id": sequence_id, "turn_id": sequence_id, "end_of_llm_stream": end, "delivery": delivery}
    meta.update({f"delivery_{k}": v for k, v in cues.items()})
    return {"data": piece, "meta_info": meta}


async def _push(synth, piece, sequence_id=1, end=False, delivery="neutral", category=None, **cues):
    message = _message(piece, sequence_id, end, delivery, **cues)
    if category:
        message["meta_info"]["message_category"] = category
    await synth.push(message)
    if getattr(synth, "sender_task", None):
        await synth.sender_task


async def _push_reply(synth, pieces, delivery="neutral", sequence_id=1):
    for i, piece in enumerate(pieces):
        await _push(synth, piece, sequence_id, end=i == len(pieces) - 1, delivery=delivery)


def _sent(synth, sequence_id=None):
    return [c.args[0] for c in synth.sender.await_args_list if sequence_id is None or c.args[1] == sequence_id]


def _whole_tags_only(text):
    leftover = re.sub(r"<(?:speed|break|volume) [^<>]*/>", "", text)
    return "<" not in leftover and ">" not in leftover


# --- D1: off by default ------------------------------------------------------------------------------------------


async def test_off_by_default_the_voice_gets_todays_text():
    """Without this: every existing Cartesia agent changes how it sounds the day this ships."""
    synth = _cartesia()
    await _push_reply(synth, PIECES, delivery="empathetic")
    assert "".join(_sent(synth)).strip() == REPLY
    assert "<" not in "".join(_sent(synth))


# --- Cartesia, on ---------------------------------------------------------------------------------------------------


async def test_on_the_voice_gets_the_same_words_with_delivery():
    """Without this: the shaper exists but its plan never reaches the voice."""
    synth = _cartesia(natural_delivery=True)
    await _push_reply(synth, PIECES)
    sent = "".join(_sent(synth))
    assert strip_tags(sent).strip() == REPLY
    assert "<speed" in sent  # the amount and the date are slowed


async def test_every_message_to_the_voice_carries_only_whole_tags():
    """Without this: '<speed ratio="0.' goes in one message and '85"/>' in the next; Cartesia reads it out."""
    synth = _cartesia(natural_delivery=True)
    await _push_reply(synth, PIECES, delivery="empathetic")
    assert all(_whole_tags_only(sent) for sent in _sent(synth))


async def test_a_pause_cue_reaches_the_voice_as_a_break():
    piece = "I understand, these things can happen. May I know by when you could pay?"
    synth = _cartesia(natural_delivery=True)
    await _push(synth, piece, end=True, delivery="empathetic", pauses=(piece.index("May"),))
    assert re.search(r'happen\. ?<break time="\d+ms"/> ?May', "".join(_sent(synth)))


# --- D6: what the rest of the pipeline sees --------------------------------------------------------------------------


async def test_marks_and_transcript_keep_the_llm_text():
    """Without this: the mark text carries tags, the heard-text match fails, and an interrupted reply is
    dropped from history entirely (update_transcript_for_interruption returns "" on a mismatch)."""
    synth = _cartesia(natural_delivery=True)
    await _push_reply(synth, PIECES, delivery="empathetic")
    assert [m["text"] for m in synth.text_queue] == PIECES


async def test_the_first_piece_goes_to_the_voice_at_once():
    """Without this: Cartesia buffers to a sentence end and the first word is later than today."""
    synth = _cartesia(natural_delivery=True)
    await _push(synth, "Hello, I understand this is hard", delivery="empathetic")
    assert strip_tags("".join(_sent(synth))).strip() == "Hello, I understand this is hard"


async def test_held_words_go_out_with_the_end_of_the_reply():
    """Without this: a reply ending in a figure ("...rupees thirty thousand") loses its last words."""
    synth = _cartesia(natural_delivery=True)
    await _push(synth, "Your balance is rupees")
    await _push(synth, "thirty thousand", end=True)
    last = synth.sender.await_args_list[-1]
    assert last.args[2] is True
    assert "thousand" in strip_tags(last.args[0])
    assert strip_tags("".join(_sent(synth))).strip() == "Your balance is rupees thirty thousand"


# --- E1 / E2: barge-in ----------------------------------------------------------------------------------------------


async def test_a_barge_in_mid_reply_keeps_delivery_out_of_what_was_heard():
    """Without this: the figure still held when the caller cut in is sent with the next reply."""
    synth = _cartesia(natural_delivery=True)
    await _push(synth, "I understand. Your balance is rupees thirty", delivery="empathetic")
    await synth.handle_interruption()
    await _push_reply(synth, ["Okay, no problem. Take your time."], sequence_id=2)

    first_reply = "".join(_sent(synth, sequence_id=1))
    assert "<speed" in first_reply
    assert strip_tags(first_reply).strip() == "I understand. Your balance is"
    assert [m["text"] for m in synth.text_queue if m["sequence_id"] == 1] == [
        "I understand. Your balance is rupees thirty"
    ]
    assert strip_tags("".join(_sent(synth, sequence_id=2))).strip() == "Okay, no problem. Take your time."


# --- D4 / D5: one reply's delivery does not carry into another -----------------------------------------------------------


async def test_each_reply_starts_with_its_own_style():
    """Without this: the empathetic pace carries into the next, routine reply."""
    synth = _cartesia(natural_delivery=True)
    await _push_reply(synth, ["I am sorry to hear that. When could you pay?"], delivery="empathetic", sequence_id=1)
    await _push_reply(synth, ["Great, thank you. Is there anything else?"], delivery="neutral", sequence_id=2)
    assert "".join(_sent(synth, sequence_id=2)).strip() == "Great, thank you. Is there anything else?"


async def test_a_handoff_and_the_reply_after_it_keep_their_own_styles():
    """A handoff line shares its Cartesia context with the reply that follows it.
    Without this: the reply inherits the handoff's neutral pace, or the handoff picks up the reply's."""
    synth = _cartesia(natural_delivery=True)
    await _push(synth, "One moment please.", sequence_id=-1, end=True, category="handoff")
    await _push(
        synth,
        "I am sorry to hear that.",
        sequence_id=-1,
        end=True,
        delivery="empathetic",
        category="language_switch_followup",
    )
    handoff, reply = _sent(synth)[0], "".join(_sent(synth)[1:])
    assert handoff.strip() == "One moment please."
    assert reply.lstrip().startswith("<speed")


# --- D2 / D3: voices that cannot do delivery --------------------------------------------------------------------------


async def test_a_voice_without_delivery_ignores_the_cues():
    """Without this: a Deepgram agent with delivery cues in its meta crashes or mangles the text."""
    synth = _deepgram()
    for i, piece in enumerate(PIECES):
        await _push(synth, piece, end=i == len(PIECES) - 1, delivery="empathetic", pauses=(3,))
    assert "".join(_sent(synth)).strip() == REPLY


async def test_a_fallback_voice_replays_clean_text():
    """Cartesia fails mid-reply and the pool replays the open turn on the next provider.
    Without this: the replay is what Cartesia was sent, tags included, and the fallback reads them out."""
    cartesia = _cartesia(natural_delivery=True)
    pool = SynthesizerPool({"en": cartesia}, "en", {})
    for piece in PIECES[:2]:
        await pool.push(_message(piece, delivery="empathetic"))
        await cartesia.sender_task
    assert [m["data"] for m in pool.open_turn] == PIECES[:2]

    fallback = _deepgram()
    for message in pool.open_turn:
        await fallback.push(message)
        await fallback.sender_task
    assert "<" not in "".join(_sent(fallback))


# --- G1: lines the LLM did not write ----------------------------------------------------------------------------


async def test_lines_the_llm_did_not_write_go_out_as_today():
    """Welcome, static nodes, fillers, hangup and voicemail lines carry no "delivery" key: they are written by the
    agent's author, often pre-recorded, and must sound the same as they do today.
    Without this: a welcome line with "[Bolna Card]" loses its brackets, or a cached welcome and its live
    re-synthesis sound different."""
    synth = _cartesia(natural_delivery=True)
    line = "Hello, this is Monica from [Bolna Card]. Your dues are rupees thirty thousand."
    message = {
        "data": line,
        "meta_info": {"sequence_id": -1, "end_of_llm_stream": True, "message_category": "agent_welcome_message"},
    }
    await synth.push(message)
    await synth.sender_task
    assert "".join(_sent(synth)).strip() == line
