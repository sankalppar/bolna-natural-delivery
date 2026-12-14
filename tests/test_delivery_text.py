"""What the voice is sent, from the LLM's streamed reply: TagExtractor -> DeliveryShaper -> render().

Five rules, each checked over a table of realistic replies and many ways of cutting them into stream pieces
(whole, one character at a time, random cuts). How good the delivery sounds is the eval's job, not these tests';
they only pin what is clearly wrong.
"""

import random
import re

import pytest

from bolna.helpers.delivery import (
    MAX_HELD_CHARS,
    MAX_LABEL_CHARS,
    DeliveryShaper,
    TagExtractor,
    render,
    strip_tags,
)
from bolna.providers import SUPPORTED_SYNTHESIZER_MODELS

# Only these exact labels are interpreted: a style (bolna.helpers.delivery.STYLES), opening the reply or switching
# style mid-reply, and [pause]. Anything else in brackets is the LLM's text and goes out as written, as it does today.
# (case, what the LLM wrote, the clean reply that history keeps)
LABELLED = [
    (
        "labels",
        "[empathetic] I understand, these things can happen. [pause] May I know by when you could pay?",
        "I understand, these things can happen. May I know by when you could pay?",
    ),
    (
        "style switch",
        "[empathetic] I understand. [neutral] Your due date is the 15th.",
        "I understand. Your due date is the 15th.",
    ),
    ("label only", "[calm] [pause]", ""),
    (
        "hinglish",
        "[empathetic] मैं समझती हूँ, ऐसा हो सकता है. [pause] आप कब तक payment कर पाएँगे?",
        "मैं समझती हूँ, ऐसा हो सकता है. आप कब तक payment कर पाएँगे?",
    ),
]
# The LLM broke the convention. Not ours to repair (was "[pause" a label or a word?): it goes out as written.
# What matters is that it can't stall the reply or swallow text, and that a later label still works.
MALFORMED = [
    ("unclosed bracket", "[Note that the late fee applies after Friday and interest is added daily."),
    ("unclosed label", "I understand. [pause May I ask when you could pay the remaining amount?"),
    ("cut off mid-label", "I understand, these things can happen. [pau"),
    ("unknown label", "[sad] I understand, these things can happen."),
    ("recovers after", "I understand. [pause May I ask when you could pay the rest? [pause] Thank you."),
]
# Replies that must reach the voice exactly as written.
UNCHANGED = [
    ("plain", "Great, thank you. Before we begin, would you like Hindi or English?"),
    ("brackets as content", "Open the app and tap [Repayment] at the bottom."),
    ("bracket at the start", "[Bolna app] has a Repayment section."),
    ("number words in passing", "One of our specialists will call you in two minutes."),
    ("url", "Track your order at https://example.com/orders/2026/abc123 anytime."),
]
AMOUNT = "Your EMI of ₹1,24,500 is due on the 15th."
BOOKING = "Your booking ID is BK7Q29X4, and the refund goes to the same card."
ALL_REPLIES = [raw for _, raw, _ in LABELLED] + [raw for _, raw in UNCHANGED + MALFORMED] + [AMOUNT, BOOKING]
OTHER_VOICES = sorted(p for p in SUPPORTED_SYNTHESIZER_MODELS if p != "cartesia")
TAG = re.compile(r'<speed ratio="[\d.]+"/>|<break time="\d+ms"/>|<volume ratio="[\d.]+"/>')


def sent_to_voice(pieces, provider="cartesia"):
    """Each string the voice is sent, as the reply streams in `pieces` (the last one at the end of the reply)."""
    extractor, shaper, sent = TagExtractor(), None, []
    for piece in [*pieces, None]:
        out = extractor.feed(piece) if piece is not None else extractor.flush()
        if shaper is None and (out.text or out.style or piece is None):
            shaper = DeliveryShaper(style=out.style or "neutral")
        plan = shaper.feed(out.text, out.pauses, out.restyle) if shaper else []
        if piece is None:
            plan += shaper.flush()
        sent.append(render(plan, provider))
    return sent


def no_space(text):
    return re.sub(r"\s", "", text)


def splits(text):
    yield [text]
    yield list(text)
    for seed in range(30):
        rng = random.Random(seed)
        points = sorted(rng.sample(range(1, len(text)), k=min(len(text) - 1, rng.randint(1, 10))))
        yield [text[a:b] for a, b in zip([0, *points], [*points, len(text)])]


@pytest.mark.parametrize("case, raw, clean", LABELLED, ids=[c for c, _, _ in LABELLED])
def test_1_the_voice_says_the_reply_and_never_a_label(case, raw, clean):
    """Fails when, for example:
    - the pieces "[empa" + "thetic] I understand" reach the voice as text: it says "empa thetic I understand";
    - "[pause]" is spoken instead of paused, or a mid-reply "[neutral]" is read out;
    - a word is lost or doubled at a cut ("thirtythousand", "the the")."""
    for pieces in splits(raw):
        assert no_space(strip_tags("".join(sent_to_voice(pieces)))) == no_space(clean), pieces


@pytest.mark.parametrize("raw", ALL_REPLIES)
def test_2_what_the_voice_is_sent_does_not_depend_on_the_cuts(raw):
    """Fails when, for example:
    - "₹1,24," | "500" is treated as two numbers, and the voice says "one lakh twenty-four... five hundred";
    - a pause is placed after "happen." only when "May" arrives in the same piece;
    - a tag is sent in two messages, '<break time="40' then '0ms"/>', which Cartesia reads out."""
    whole = "".join(sent_to_voice([raw]))
    for pieces in splits(raw):
        sent = sent_to_voice(pieces)
        assert "".join(sent) == whole, pieces
        for message in sent:
            assert "<" not in TAG.sub("", message) and ">" not in TAG.sub("", message), message


@pytest.mark.parametrize("raw", ALL_REPLIES)
def test_3_each_voice_gets_only_what_it_understands(raw):
    """Fails when, for example:
    - an ElevenLabs or Sarvam agent is sent '<break time="400ms"/>' and reads it out;
    - a Cartesia tag lands inside a word ("thou<break .../>sand") and splits it."""
    cartesia = "".join(sent_to_voice([raw]))
    assert not re.search(r"\w(?:<[^>]*>)+\w", cartesia)
    for provider in OTHER_VOICES:
        assert "<" not in "".join(sent_to_voice([raw], provider)), provider


def test_4_the_delivery_the_brief_asks_for_reaches_the_voice():
    """Fails when the change does nothing: the pause the LLM asked for is dropped, ₹1,24,500 is left for the voice
    to read (Western grouping: "one hundred twenty-four thousand five hundred"), or the booking ID is read in
    one breath."""
    labelled = "".join(sent_to_voice([LABELLED[0][1]]))
    assert re.search(r'happen\.\s*<break time="\d+ms"/>\s*May', labelled)

    amount = strip_tags("".join(sent_to_voice([AMOUNT])))
    assert "one lakh twenty-four thousand five hundred" in amount and "1,24,500" not in amount

    booking = "".join(sent_to_voice([BOOKING]))
    spoken_id = booking[booking.index("BK") : booking.index("4,") + 1]
    assert no_space(strip_tags(spoken_id)) == "BK7Q29X4" and "<break" in spoken_id


@pytest.mark.parametrize("case, raw", UNCHANGED, ids=[c for c, _ in UNCHANGED])
def test_5_a_reply_with_nothing_to_change_reaches_every_voice_unchanged(case, raw):
    """Fails when, for example:
    - a routine reply picks up a pause or pace change nobody asked for (the false positive the brief warns
      about: "most replies should still sound the way they do today");
    - "[Repayment]" in an instruction is mistaken for a label and deleted;
    - "two minutes" is treated as an amount."""
    for provider in ["cartesia", *OTHER_VOICES]:
        for pieces in splits(raw):
            assert "".join(sent_to_voice(pieces, provider)) == raw, (provider, pieces)


def test_6_text_is_held_only_as_long_as_it_must_be():
    """Fails when, for example:
    - every reply waits a piece to see whether a label is coming (100-300 ms on every turn);
    - a label delays the words after it in the same piece;
    - "[Note that..." waits forever for a "]";
    - a long run of digits is held until the reply ends, and the voice goes silent mid-reply."""
    assert sent_to_voice(["Great, thank you. Before we begin, ", "would you like Hindi or English?"])[0] == (
        "Great, thank you. Before we begin, "
    )
    assert strip_tags(sent_to_voice(["[empathetic] I understand, these ", "things can happen."])[0]) == (
        "I understand, these "
    )
    unclosed = "[Note that the late fee applies after Friday and interest is added every day."
    assert sent_to_voice([unclosed[: MAX_LABEL_CHARS + 10], unclosed[MAX_LABEL_CHARS + 10 :]])[0]

    reference = "Your reference is " + "nine " * 40
    released = no_space(strip_tags(sent_to_voice([reference, "thank you."])[0]))
    assert len(no_space(reference)) - len(released) <= MAX_HELD_CHARS


@pytest.mark.parametrize("case, raw", MALFORMED, ids=[c for c, _ in MALFORMED])
def test_7_an_llm_that_breaks_the_convention_cannot_stall_or_swallow_the_reply(case, raw):
    """Not a repair: what the LLM wrote goes out as written. Fails when, for example:
    - "[Note that the late fee..." is held waiting for a "]" that never comes, and the agent goes silent;
    - a reply cut off by max_tokens at "[pau" never sends its last piece, so the turn never ends;
    - "[sad]" or an unclosed "[pause" is deleted, taking real words with it;
    - after one broken label the extractor stays stuck, and the valid "[pause]" later in the reply is read out."""
    fed, released = "", ""
    extractor_pieces = list(raw)  # one character at a time: the worst case for holding
    sent = sent_to_voice(extractor_pieces)
    for char, out in zip(extractor_pieces, sent):
        fed += char
        released += strip_tags(out)
        assert len(fed) - len(released) <= MAX_LABEL_CHARS, (case, fed)
    expected = raw.replace(" [pause] Thank", " Thank")  # the one valid label, in "recovers after"
    assert no_space(strip_tags("".join(sent))) == no_space(expected)
