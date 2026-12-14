"""Natural delivery inside the Cartesia synthesizer: only the text sent to the voice carries delivery tags.

The marks, the transcript and the history are built from the LLM text the synthesizer was pushed, so they must
stay tag-free, and an interrupted reply must not leak words the shaper was still holding into the next turn.
Off unless the agent turns it on, so existing agents sound exactly as they do today.
"""

import re
from unittest.mock import AsyncMock, MagicMock

from bolna.helpers.delivery import strip_tags
from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer

# A dues reply as the LLM wrappers stream it: cut at the last space in the buffer, the space dropped.
PIECES = [
    "As of today, your balance is rupees",
    "thirty thousand, due on the fifteenth",
    "December. Would you like to pay now?",
]
REPLY = " ".join(PIECES)


def _voice(**kwargs):
    tm = MagicMock()
    tm.is_sequence_id_in_current_ids.return_value = True
    synth = CartesiaSynthesizer(
        voice_id="v", voice="v", synthesizer_key="key", stream=True, task_manager_instance=tm, **kwargs
    )
    synth.sender = AsyncMock()
    return synth


async def _push(synth, piece, sequence_id=1, end=False, delivery="neutral"):
    meta = {"sequence_id": sequence_id, "turn_id": sequence_id, "end_of_llm_stream": end, "delivery": delivery}
    await synth.push({"data": piece, "meta_info": meta})
    await synth.sender_task


async def _push_reply(synth, pieces, delivery="neutral", sequence_id=1):
    for i, piece in enumerate(pieces):
        await _push(synth, piece, sequence_id, end=i == len(pieces) - 1, delivery=delivery)


def _sent(synth, sequence_id=None):
    return [c.args[0] for c in synth.sender.await_args_list if sequence_id is None or c.args[1] == sequence_id]


async def test_off_by_default_the_voice_gets_todays_text():
    synth = _voice()
    await _push_reply(synth, PIECES, delivery="empathetic")
    assert "".join(_sent(synth)).strip() == REPLY
    assert "<" not in "".join(_sent(synth))


async def test_on_the_voice_gets_the_same_words_with_delivery():
    synth = _voice(natural_delivery=True)
    await _push_reply(synth, PIECES)
    sent = "".join(_sent(synth))
    assert strip_tags(sent).strip() == REPLY
    assert "<speed" in sent  # the amount and the date are slowed


async def test_marks_and_transcript_keep_the_llm_text():
    synth = _voice(natural_delivery=True)
    await _push_reply(synth, PIECES, delivery="empathetic")
    assert [m["text"] for m in synth.text_queue] == PIECES


async def test_every_message_to_the_voice_carries_only_whole_tags():
    synth = _voice(natural_delivery=True)
    await _push_reply(synth, PIECES, delivery="empathetic")
    for sent in _sent(synth):
        leftover = re.sub(r"<(?:speed|break) [^<>]*/>", "", sent)
        assert "<" not in leftover and ">" not in leftover


async def test_the_first_piece_goes_to_the_voice_at_once():
    synth = _voice(natural_delivery=True)
    await _push(synth, "Hello, I understand this is hard", delivery="empathetic")
    assert strip_tags("".join(_sent(synth))).strip() == "Hello, I understand this is hard"


async def test_held_words_go_out_with_the_end_of_the_reply():
    synth = _voice(natural_delivery=True)
    await _push(synth, "Your balance is rupees")
    await _push(synth, "thirty thousand", end=True)
    last = synth.sender.await_args_list[-1]
    assert last.args[2] is True  # the end-of-reply message...
    assert "thousand" in strip_tags(last.args[0])  # ...carries what was held
    assert strip_tags("".join(_sent(synth))).strip() == "Your balance is rupees thirty thousand"


async def test_a_barge_in_mid_reply_keeps_delivery_out_of_what_was_heard():
    """Caller barges in while a softened reply is playing: the voice got the tagged text, the marks (which become
    the history's heard text) got only words, and the figure still being held is never spoken."""
    synth = _voice(natural_delivery=True)
    await _push(synth, "I understand. Your balance is rupees thirty", delivery="empathetic")
    await synth.handle_interruption()
    await _push_reply(synth, ["Okay, no problem. Take your time."], sequence_id=2)

    first_reply = "".join(_sent(synth, sequence_id=1))
    assert "<speed" in first_reply  # delivered softly
    assert strip_tags(first_reply).strip() == "I understand. Your balance is"  # the held figure never went out
    assert [m["text"] for m in synth.text_queue if m["sequence_id"] == 1] == [
        "I understand. Your balance is rupees thirty"
    ]
    assert strip_tags("".join(_sent(synth, sequence_id=2))).strip() == "Okay, no problem. Take your time."


async def test_each_reply_starts_with_its_own_style():
    synth = _voice(natural_delivery=True)
    await _push_reply(synth, ["I am sorry to hear that. When could you pay?"], delivery="empathetic", sequence_id=1)
    await _push_reply(synth, ["Great, thank you. Is there anything else?"], delivery="neutral", sequence_id=2)
    assert "".join(_sent(synth, sequence_id=2)).strip() == "Great, thank you. Is there anything else?"
