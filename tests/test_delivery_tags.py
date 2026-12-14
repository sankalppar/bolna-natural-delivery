"""The tag extractor reads the LLM's delivery labels out of the streamed reply and releases clean text.

The LLM opens a reply with a style label ("[empathetic] I understand..."), may ask for a pause between phrases
("[pause]") and may stress a word ("*when*"). Whatever the chunking and whatever the model improvises, no label
is ever released as text (the voice would read it out, the transcript would show it), and text is never held
longer than it takes to know whether a label is starting.

Each test names what goes wrong without it.
"""

import random

import pytest

from bolna.helpers.delivery import MAX_LABEL_CHARS, TagExtractor


def extract(pieces):
    """(clean text, style, pause offsets, stress spans, released per piece) for a reply streamed as `pieces`."""
    extractor = TagExtractor()
    text, pauses, stress, released, style = "", [], [], [], None
    extract.restyle = []
    for out in [*(extractor.feed(p) for p in pieces), extractor.flush()]:
        pauses += [len(text) + p for p in out.pauses]
        extract.restyle += [(len(text) + at, new) for at, new in out.restyle]
        stress += [(len(text) + a, len(text) + b) for a, b in out.stress]
        style = out.style or style
        text += out.text
        released.append(out.text)
    return text, style or "neutral", pauses, stress, released[:-1]


def cuts(text, seed):
    rng = random.Random(seed)
    points = sorted(rng.sample(range(1, len(text)), k=min(len(text) - 1, rng.randint(1, 10))))
    return [text[a:b] for a, b in zip([0, *points], [*points, len(text)])]


def splits(text):
    yield [text]
    yield list(text)
    for seed in range(40):
        yield cuts(text, seed)


HARDSHIP = "[empathetic] I understand, these things can happen. [pause] May I know by *when* you could pay?"
HARDSHIP_CLEAN = "I understand, these things can happen. May I know by when you could pay?"


# --- A1: a label cut anywhere ----------------------------------------------------------------------------


def test_a_label_cut_anywhere_is_still_read_and_never_released():
    """Without this: pieces "[empa" + "thetic] I understand" go out as text and the voice says "empa thetic"."""
    for pieces in splits(HARDSHIP):
        text, style, pauses, stress, _ = extract(pieces)
        assert text == HARDSHIP_CLEAN, pieces
        assert style == "empathetic"
        assert pauses == [HARDSHIP_CLEAN.index("May")]
        assert stress == [(HARDSHIP_CLEAN.index("when"), HARDSHIP_CLEAN.index("when") + 4)]


# --- A2 / H3: no label, no wait ------------------------------------------------------------------------------


def test_a_reply_without_a_label_is_released_at_once():
    """Without this: the extractor waits to see whether a label is coming and every untagged reply starts late."""
    extractor = TagExtractor()
    assert extractor.feed("Great, thank you. Before we begin, would").text == "Great, thank you. Before we begin, would"


def test_a_reply_without_a_label_is_neutral():
    text, style, *_ = extract(["Perfect. As of today, your balance is", "rupees thirty thousand."])
    assert style == "neutral"
    assert text == "Perfect. As of today, your balance is rupees thirty thousand."


def test_only_the_label_is_held_while_it_is_open():
    """Without this: the first piece sits in the extractor until the next one arrives."""
    extractor = TagExtractor()
    assert extractor.feed("[empathetic] I understand,").text == "I understand,"
    fresh = TagExtractor()
    assert fresh.feed("[empa").text == ""
    assert fresh.feed("thetic] I understand").text == "I understand"


# --- A3: a bracket that never closes ------------------------------------------------------------------------


def test_an_opening_bracket_that_never_closes_does_not_stall_the_reply():
    """Without this: "[Note that your payment is due..." is held forever, waiting for a "]", and nothing is said."""
    extractor = TagExtractor()
    long_text = "[Note that your payment is due on Friday and the late fee applies after that."
    released = extractor.feed(long_text[: MAX_LABEL_CHARS + 10]).text
    assert released  # given up on as a label once it ran past the longest label
    rest = extractor.feed(long_text[MAX_LABEL_CHARS + 10 :]).text + extractor.flush().text
    assert (released + rest) == long_text.lstrip("[")


# --- A4 / A5: what models improvise -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "opening, style",
    [
        ("[empathetic] ", "empathetic"),
        ("[EMPATHETIC] ", "empathetic"),
        ("[ empathetic ] ", "empathetic"),
        ("[Empathetic]", "empathetic"),
        ("  [calm] ", "calm"),
        ("\n[calm]\n", "calm"),
        ("[neutral] ", "neutral"),
        ("[sad] ", "neutral"),  # not one of ours: dropped, voiced neutrally
        ("[warm tone] ", "neutral"),
        ("(softly) ", "neutral"),
        ("*sighs* ", "neutral"),
        ("<empathetic> ", "neutral"),
        ("Empathetic: ", "neutral"),
    ],
)
def test_an_improvised_opening_label_is_never_spoken(opening, style):
    """Without this: the voice says "open bracket empathetic", "softly", "sighs" or "Empathetic colon"."""
    for pieces in splits(opening + "I understand, these things can happen."):
        text, got_style, *_ = extract(pieces)
        assert text == "I understand, these things can happen.", pieces
        assert got_style == style


def test_a_label_glued_to_the_first_word_is_still_removed():
    text, style, *_ = extract(["[empathetic]I understand."])
    assert (text, style) == ("I understand.", "empathetic")


# --- A6: a style label mid-reply --------------------------------------------------------------------------------


def test_a_style_label_mid_reply_changes_the_style_from_there_and_is_never_spoken():
    """Without this: "...happen. [neutral] Your due date is..." reads the label out mid-reply."""
    for pieces in splits("[empathetic] I understand. [neutral] Your due date is the fifteenth."):
        text, style, *_ = extract(pieces)
        assert text == "I understand. Your due date is the fifteenth."
        assert style == "empathetic"  # the reply opened empathetic...
        assert extract.restyle == [(text.index("Your"), "neutral")]  # ...and turns neutral at "Your"


# --- A7: pauses ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply, clean, pause_before",
    [
        ("I understand. [pause] May I ask?", "I understand. May I ask?", ["May"]),
        ("I understand. [pause][pause] May I ask?", "I understand. May I ask?", ["May"]),  # doubled: one pause
        ("I understand. [pause] [pause] May I ask?", "I understand. May I ask?", ["May"]),
        ("[pause] I understand.", "I understand.", []),  # nothing to pause after
        ("I understand. [pause]", "I understand.", []),  # nothing to pause before
        ("[empathetic] [pause] I understand.", "I understand.", []),
    ],
)
def test_pause_cues(reply, clean, pause_before):
    """Without this: "[pause]" is read out, or a doubled pause becomes two breaks (Cartesia: breaks in quick
    succession make the model hallucinate), or a pause at the very start delays the first word."""
    for pieces in splits(reply):
        text, _, pauses, *_ = extract(pieces)
        assert text == clean, pieces
        assert pauses == [clean.index(word) for word in pause_before]


def test_a_pause_leaves_single_spacing():
    """Without this: "happen.  May" with a double space, which some voices render as an extra beat."""
    text, *_ = extract(["I understand, these things can happen. [pause] May I ask?"])
    assert "  " not in text


# --- A8: stress -------------------------------------------------------------------------------------------------


def test_stress_marks_are_removed_and_the_word_is_kept():
    """Without this: the voice reads "asterisk when asterisk"."""
    text, _, _, stress, _ = extract(["May I know by *when* you could pay?"])
    assert text == "May I know by when you could pay?"
    assert stress == [(14, 18)]


def test_a_stress_mark_left_open_at_the_end_is_dropped():
    """Without this: an unclosed "*when" holds the rest of the reply waiting for the closing star."""
    text, _, _, stress, _ = extract(["May I know by *when you could pay?"])
    assert text == "May I know by when you could pay?"
    assert stress == []


@pytest.mark.parametrize("aside", ["*sighs*", "*laughs*", "*pauses*", "*smiles warmly*"])
def test_a_stage_direction_is_removed_wherever_it_is(aside):
    """Without this: "I understand *sighs* these things happen" speaks the word "sighs"."""
    text, *_ = extract([f"I understand, {aside} these things can happen."])
    assert text == "I understand, these things can happen."


# --- A9: a reply that is only a label ----------------------------------------------------------------------------


@pytest.mark.parametrize("reply", ["[empathetic]", "[empathetic] ", "[pause]", "[calm] [pause]"])
def test_a_label_only_reply_says_nothing(reply):
    """Without this: the voice reads the label, or an empty string reaches the synthesizer as a turn."""
    for pieces in splits(reply):
        text, *_ = extract(pieces)
        assert text.strip() == ""


# --- A10: brackets that are content ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "Open the app and tap [Repayment] at the bottom.",
        "Your options are [a] full payment or [b] EMI.",
        "The section is called [Credit Card] in the app.",
    ],
)
def test_brackets_mid_reply_that_are_not_labels_are_left_alone(reply):
    """Without this: a greedy scrub deletes "[Repayment]" and the caller is told to tap nothing."""
    for pieces in splits(reply):
        assert extract(pieces)[0] == reply


def test_a_multi_word_bracket_at_the_start_is_content_not_a_label():
    """Without this: "[Bolna app] update: ..." loses its first words."""
    reply = "[Bolna app] has a Repayment section."
    assert extract([reply])[0] == reply


# --- A11: other scripts ------------------------------------------------------------------------------------------


def test_hinglish_after_a_label_is_untouched():
    reply = "[empathetic] मैं समझती हूँ, ऐसा हो सकता है. [pause] आप कब तक payment कर पाएँगे?"
    for pieces in splits(reply):
        text, style, pauses, *_ = extract(pieces)
        assert text == "मैं समझती हूँ, ऐसा हो सकता है. आप कब तक payment कर पाएँगे?"
        assert style == "empathetic"
        assert pauses == [text.index("आप")]
