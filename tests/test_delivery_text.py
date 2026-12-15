"""What the voice is sent, from the LLM's streamed reply: TagExtractor -> DeliveryShaper -> render().

Each rule runs over a table of realistic replies cut into stream pieces many ways (whole, one character at a
time, random cuts). How good the delivery sounds is left to the eval; these only catch what is clearly wrong.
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
ACCOUNT = "Your account number is BCC92047815, for net banking transfers."
ALL_REPLIES = [raw for _, raw, _ in LABELLED] + [raw for _, raw in UNCHANGED + MALFORMED] + [AMOUNT, ACCOUNT]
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
def test_labels_are_never_spoken(case, raw, clean):
    """A label cut across pieces ("[empa" + "thetic]") must still be removed, not read out."""
    for pieces in splits(raw):
        assert no_space(strip_tags("".join(sent_to_voice(pieces)))) == no_space(clean), pieces


@pytest.mark.parametrize("raw", ALL_REPLIES)
def test_voice_text_is_the_same_however_the_reply_is_cut(raw):
    """Catches "₹1,24," + "500" read as two numbers and a tag split across two messages."""
    whole = "".join(sent_to_voice([raw]))
    for pieces in splits(raw):
        sent = sent_to_voice(pieces)
        assert "".join(sent) == whole, pieces
        for message in sent:
            assert "<" not in TAG.sub("", message) and ">" not in TAG.sub("", message), message


@pytest.mark.parametrize("raw", ALL_REPLIES)
def test_only_cartesia_gets_tags(raw):
    """Other voices would read the tags out."""
    cartesia = "".join(sent_to_voice([raw]))
    assert not re.search(r"\w(?:<[^>]*>)+\w", cartesia)
    for provider in OTHER_VOICES:
        assert "<" not in "".join(sent_to_voice([raw], provider)), provider


def test_pause_amount_and_id_reach_the_voice():
    labelled = "".join(sent_to_voice([LABELLED[0][1]]))
    assert re.search(r'happen\.\s*<break time="\d+ms"/>\s*May', labelled)
    assert '<volume ratio="1"/>' not in labelled and "<volume ratio=" in labelled  # softer, not only slower

    amount = strip_tags("".join(sent_to_voice([AMOUNT])))
    assert "one lakh twenty-four thousand five hundred" in amount and "1,24,500" not in amount

    # A pause to get ready, then short groups each ending in a full stop, slower than the sentence (chosen by ear).
    account = "".join(sent_to_voice([ACCOUNT]))
    assert re.search(r'is\s*<break time="\d+ms"/><speed ratio="0\.\d+"/>.*?B C C\. 9 2 0\. 4 7 8\. 1 5\b', account)
    assert account.endswith('<speed ratio="1"/><volume ratio="1"/>, for net banking transfers.')


@pytest.mark.parametrize("case, raw", UNCHANGED, ids=[c for c, _ in UNCHANGED])
def test_plain_reply_is_unchanged(case, raw):
    """ "[Repayment]" is content, not a label; "two minutes" is not an amount."""
    for provider in ["cartesia", *OTHER_VOICES]:
        for pieces in splits(raw):
            assert "".join(sent_to_voice(pieces, provider)) == raw, (provider, pieces)


def test_text_is_held_only_while_it_might_be_a_label_or_figure():
    """Holding the first piece, or an unclosed bracket, would delay or stall the voice."""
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
def test_broken_label_goes_out_as_written_without_stalling(case, raw):
    """Not a repair: whatever the LLM got wrong is spoken as written, and is held no longer than a label could be."""
    fed, released = "", ""
    extractor_pieces = list(raw)  # one character at a time: the worst case for holding
    sent = sent_to_voice(extractor_pieces)
    for char, out in zip(extractor_pieces, sent):
        fed += char
        released += strip_tags(out)
        assert len(fed) - len(released) <= MAX_LABEL_CHARS, (case, fed)
    expected = raw.replace(" [pause] Thank", " Thank")  # the one valid label, in "recovers after"
    assert no_space(strip_tags("".join(sent))) == no_space(expected)
