"""The delivery shaper turns a reply's streamed text into what the voice receives: the same words, plus
self-closing Cartesia tags for pace (<speed ratio="0.9"/>) and pauses (<break time="300ms"/>).

What it must guarantee, whatever the chunking:
- the words spoken are exactly the reply's words: tags add delivery, never speech;
- delivery is the same however the stream was cut, so a tag can never be lost, split or read aloud at a seam;
- a neutral reply with no figures goes out untouched, and text is held back only while it may be part of a figure.
"""

import random
import re

import pytest

from bolna.helpers.delivery import DeliveryShaper, strip_tags

TAG = re.compile(r'<speed ratio="(?P<speed>\d+(?:\.\d+)?)"/>|<break time="(?P<pause>\d+)ms"/>')

# Replies from the baseline collections calls (runs/sim/baseline-v1), plus digit forms other prompts produce.
DUES = (
    "Perfect. As of today, your Bolna Credit Card shows an outstanding balance of rupees thirty thousand, "
    "with a repayment due date of the fifteenth December twenty twenty six. Missing this deadline may result "
    "in a late fee of rupees seven hundred fifty plus interest charges. Would you like to make the repayment "
    "now, or do you plan to clear it before the due date?"
)
HARDSHIP = (
    "I understand, these things can happen. May I know by when you expect to be able to make the repayment "
    "so I can update your account accordingly?"
)
PHONE = "Thank you. So your mobile number is nine eight one two two four five six seven three, correct?"
DIGITS = "Your EMI of Rs 8,500 is due on 15/12/2026, and the loan of ₹1,25,000 closes after that."
PLAIN = "Great, thank you. Before we begin, would you like to continue this conversation in Hindi or English?"
BUSY = (
    "I completely understand. It will only take about two minutes—would you be able to spare that time now, "
    "or would you prefer I call you back at a more convenient time?"
)
NEAR_MISS = "One of our specialists will call you, and it takes a minute or two."
URL = "Track your order at https://example.com/orders/2026/abc123 anytime."

REPLIES = [DUES, HARDSHIP, PHONE, DIGITS, PLAIN, BUSY, NEAR_MISS, URL]
STYLES = ["neutral", "empathetic", "calm"]


def render(pieces, style="neutral", base_speed=1.0):
    """Feed the pieces as the synthesizer would, returning each string sent to the voice (flush last)."""
    shaper = DeliveryShaper(style=style, base_speed=base_speed)
    return [shaper.feed(piece) for piece in pieces] + [shaper.flush()]


def voiced(text, base_speed=1.0):
    """(word, speed, pause_before_ms) for every spoken word, reading the tags the way the voice does."""
    words, speed, pause, position = [], base_speed, 0, 0
    for match in [*TAG.finditer(text), None]:
        end = match.start() if match else len(text)
        for word in text[position:end].split():
            words.append((word, speed, pause))
            pause = 0
        if match is None:
            break
        if match["speed"]:
            speed = float(match["speed"])
        else:
            pause += int(match["pause"])
        position = match.end()
    return words


def phrase(words, text):
    """The voiced entries of the first occurrence of a phrase."""
    target = text.split()
    spoken = [w for w, _, _ in words]
    for i in range(len(spoken) - len(target) + 1):
        if spoken[i : i + len(target)] == target:
            return words[i : i + len(target)]
    raise AssertionError(f"{text!r} not spoken")


def speeds(words, text):
    return [speed for _, speed, _ in phrase(words, text)]


def pause_before(words, text):
    return phrase(words, text)[0][2]


def cuts(text, seed):
    """Split text at random character positions: streamed chunks can split anywhere, mid-word included."""
    rng = random.Random(seed)
    points = sorted(rng.sample(range(1, len(text)), k=min(len(text) - 1, rng.randint(1, 12))))
    return [text[a:b] for a, b in zip([0, *points], [*points, len(text)])]


def splits(text):
    yield [text]
    yield list(text)  # one character at a time
    for seed in range(40):
        yield cuts(text, seed)


# --- the words are the reply's words ---------------------------------------------------------------


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("reply", REPLIES)
def test_the_voice_speaks_exactly_the_reply(reply, style):
    for pieces in splits(reply):
        assert strip_tags("".join(render(pieces, style))) == reply


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("reply", REPLIES)
def test_every_string_sent_carries_only_whole_tags(reply, style):
    """A tag cut across two messages is read out as text."""
    for pieces in splits(reply):
        for sent in render(pieces, style):
            leftover = TAG.sub("", sent)
            assert "<" not in leftover and ">" not in leftover, sent


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("reply", REPLIES)
def test_no_tag_lands_inside_a_word(reply, style):
    for pieces in splits(reply):
        assert not re.search(r"\w(?:<[^>]*>)+\w", "".join(render(pieces, style)))


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("reply", REPLIES)
def test_delivery_does_not_depend_on_where_the_stream_was_cut(reply, style):
    whole = voiced("".join(render([reply], style)))
    for pieces in splits(reply):
        assert voiced("".join(render(pieces, style))) == whole, pieces


def test_text_that_is_not_a_tag_is_left_alone():
    assert strip_tags('Pay <speed ratio="0.85"/>rupees ten<speed ratio="1.0"/> by <break time="300ms"/>Friday.') == (
        "Pay rupees ten by Friday."
    )


# --- the first word is not delayed --------------------------------------------------------------------


@pytest.mark.parametrize("reply", [PLAIN, HARDSHIP, BUSY, NEAR_MISS])
def test_a_neutral_reply_without_figures_goes_out_untouched(reply):
    for pieces in splits(reply):
        assert "".join(render(pieces)) == reply


@pytest.mark.parametrize("style", STYLES)
def test_the_first_piece_goes_out_at_once(style):
    shaper = DeliveryShaper(style=style)
    assert strip_tags(shaper.feed("Perfect. As of today, your Bolna Credit Card ")) == (
        "Perfect. As of today, your Bolna Credit Card "
    )


def test_only_a_possible_figure_is_held_back():
    shaper = DeliveryShaper()
    assert strip_tags(shaper.feed("shows an outstanding balance of rupees thirty ")) == (
        "shows an outstanding balance of "
    )
    rest = shaper.feed("thousand, with a repayment ") + shaper.flush()
    assert strip_tags(rest) == "rupees thirty thousand, with a repayment "


def test_an_unfinished_word_waits_for_the_rest_of_it():
    shaper = DeliveryShaper()
    assert strip_tags(shaper.feed("Your balance is rupees thir")) == "Your balance is "


def test_a_held_figure_goes_out_on_flush():
    shaper = DeliveryShaper()
    sent = shaper.feed("The amount is rupees thirty ")
    assert "thirty" not in sent
    words = voiced(sent + shaper.feed("thousand") + shaper.flush())
    assert all(s < 1.0 for s in speeds(words, "rupees thirty thousand"))


def test_an_empty_shaper_sends_nothing():
    shaper = DeliveryShaper()
    assert shaper.feed("") == ""
    assert shaper.flush() == ""


# --- moment 2: amounts, dates and digits -----------------------------------------------------------------


@pytest.mark.parametrize(
    "reply, figure, before, after",
    [
        (DUES, "rupees thirty thousand,", "balance of", "with a"),
        (DUES, "fifteenth December twenty twenty six.", "due date", "Missing this"),
        (DUES, "rupees seven hundred fifty", "late fee of", "plus interest"),
        (PHONE, "nine eight one two two four five six seven three,", "number is", "correct?"),
        (DIGITS, "Rs 8,500", "EMI of", "is due"),
        (DIGITS, "15/12/2026,", "due on", "and the"),
        (DIGITS, "₹1,25,000", "loan of", "closes after"),
    ],
)
def test_figures_are_slowed_and_the_pace_comes_back_after(reply, figure, before, after):
    words = voiced("".join(render([reply])))
    assert all(s < 1.0 for s in speeds(words, figure))
    assert speeds(words, before) == [1.0] * len(before.split())
    assert speeds(words, after) == [1.0] * len(after.split())


def test_a_figure_split_across_pieces_is_slowed_as_one():
    """The LLM wrapper cut the amount in two: the second half must not come back at normal pace."""
    pieces = ["As of today, your balance is rupees ", "thirty thousand, with a due date of the fifteenth ", "December."]
    words = voiced("".join(render(pieces)))
    assert all(s < 1.0 for s in speeds(words, "rupees thirty thousand,"))
    assert all(s < 1.0 for s in speeds(words, "fifteenth December."))
    assert speeds(words, "with a due date") == [1.0] * 4


@pytest.mark.parametrize("reply", [BUSY, NEAR_MISS])
def test_a_number_word_in_passing_is_not_a_figure(reply):
    assert all(speed == 1.0 for _, speed, _ in voiced("".join(render([reply]))))


def test_a_pause_lets_a_figure_land_before_the_next_sentence():
    words = voiced("".join(render([DUES])))
    assert pause_before(words, "Missing this deadline") >= 250
    assert pause_before(words, "Would you like") >= 250


def test_pauses_only_fall_between_sentences():
    """Several breaks close together make the voice hallucinate, and a pause mid-clause sounds broken."""
    words = voiced("".join(render([DUES])))
    sentence_starts = {"Perfect.", "As", "Missing", "Would"}
    assert all(pause == 0 for word, _, pause in words if word not in sentence_starts)
    assert pause_before(words, "As of today") == 0  # nothing to let land after "Perfect."


def test_figures_slow_down_relative_to_a_configured_speed():
    words = voiced("".join(render([DUES], base_speed=1.2)), base_speed=1.2)
    assert all(s < 1.2 for s in speeds(words, "rupees thirty thousand,"))
    assert speeds(words, "with a") == [1.2, 1.2]


# --- moment 1: the reply's style -------------------------------------------------------------------------


def test_an_empathetic_reply_is_slower_throughout_and_pauses_after_the_acknowledgement():
    words = voiced("".join(render([HARDSHIP], "empathetic")))
    assert all(speed < 1.0 for _, speed, _ in words)
    assert pause_before(words, "May I know") >= 300
    assert all(pause == 0 for word, _, pause in words if word != "May")


def test_a_figure_in_an_empathetic_reply_slows_further_and_returns_to_the_reply_pace():
    reply = "I understand. You can pay rupees eight thousand now and the rest later."
    words = voiced("".join(render([reply], "empathetic")))
    reply_pace = speeds(words, "You can pay")[0]
    assert reply_pace < 1.0
    assert all(s < reply_pace for s in speeds(words, "rupees eight thousand"))
    assert speeds(words, "now and the rest later.") == [reply_pace] * 5


def test_a_calm_reply_is_unhurried_but_not_as_slow_as_an_empathetic_one():
    calm = voiced("".join(render([PLAIN], "calm")))
    empathetic = voiced("".join(render([PLAIN], "empathetic")))
    assert all(e[1] < c[1] < 1.0 for c, e in zip(calm, empathetic))
    assert all(pause == 0 for _, _, pause in calm)


def test_an_unknown_style_is_voiced_neutrally():
    assert "".join(render([HARDSHIP], "jubilant")) == HARDSHIP
