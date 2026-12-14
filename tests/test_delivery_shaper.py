"""The delivery shaper turns a reply's clean streamed text, and the cues the extractor found in it, into a delivery
plan: runs of the reply's text, each with a speed (relative to the agent's configured speed), a pause before it,
and a stress flag. Voice-specific syntax is the renderer's job (test_delivery_render.py).

It owns the deterministic rules (amounts, dates and digits slowed; a pause to let a figure land) and maps the
LLM's style to pace. Whatever the chunking, the plan speaks exactly the reply and is the same plan.

Each test names what goes wrong without it.
"""

import random

import pytest

from bolna.helpers.delivery import MAX_HELD_CHARS, DeliveryShaper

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


def plan(pieces, style="neutral", cues=None):
    """The plan for a reply streamed as `pieces`. `cues` maps a piece index to feed() keyword arguments."""
    shaper = DeliveryShaper(style=style)
    out = []
    for i, piece in enumerate(pieces):
        out += shaper.feed(piece, **(cues or {}).get(i, {}))
    return out + shaper.flush()


def voiced(spoken_runs):
    """(word, speed, pause_before_ms, stressed) for every spoken word."""
    words = []
    for run in spoken_runs:
        pause = run.pause_ms
        for word in run.text.split():
            words.append((word, run.speed, pause, run.stress))
            pause = 0
    return words


def spoken_text(spoken_runs):
    return "".join(run.text for run in spoken_runs)


def phrase(words, text):
    target = text.split()
    spoken = [w[0] for w in words]
    for i in range(len(spoken) - len(target) + 1):
        if spoken[i : i + len(target)] == target:
            return words[i : i + len(target)]
    raise AssertionError(f"{text!r} not spoken")


def speeds(words, text):
    return [w[1] for w in phrase(words, text)]


def pause_before(words, text):
    return phrase(words, text)[0][2]


def cuts(text, seed):
    rng = random.Random(seed)
    points = sorted(rng.sample(range(1, len(text)), k=min(len(text) - 1, rng.randint(1, 12))))
    return [text[a:b] for a, b in zip([0, *points], [*points, len(text)])]


def splits(text):
    yield [text]
    yield list(text)
    for seed in range(40):
        yield cuts(text, seed)


# --- C1: the words, under any chunking --------------------------------------------------------------------------


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("reply", REPLIES)
def test_the_plan_speaks_exactly_the_reply(reply, style):
    """Without this: a held figure is dropped at a seam, or a space doubles or vanishes ("thirtythousand")."""
    for pieces in splits(reply):
        assert spoken_text(plan(pieces, style)) == reply


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("reply", REPLIES)
def test_the_plan_does_not_depend_on_where_the_stream_was_cut(reply, style):
    """Without this: "rupees thirty" | "thousand" slows "rupees thirty" and says "thousand" at full speed."""
    whole = voiced(plan([reply], style))
    for pieces in splits(reply):
        assert voiced(plan(pieces, style)) == whole, pieces


def test_a_figure_split_across_pieces_is_slowed_as_one():
    """The LLM wrapper cut the amount in two: the second half must not come back at normal pace."""
    pieces = ["As of today, your balance is rupees ", "thirty thousand, with a due date of the fifteenth ", "December."]
    words = voiced(plan(pieces))
    assert all(s < 1.0 for s in speeds(words, "rupees thirty thousand,"))
    assert all(s < 1.0 for s in speeds(words, "fifteenth December."))
    assert speeds(words, "with a due date") == [1.0] * 4


# --- first word not delayed -------------------------------------------------------------------------------------


@pytest.mark.parametrize("reply", [PLAIN, HARDSHIP, BUSY, NEAR_MISS])
def test_a_neutral_reply_without_figures_is_voiced_as_today(reply):
    """Without this: routine turns pick up pauses and pace changes nobody asked for (the false positive)."""
    for pieces in splits(reply):
        assert all(w[1:] == (1.0, 0, False) for w in voiced(plan(pieces)))


@pytest.mark.parametrize("style", STYLES)
def test_the_first_piece_goes_out_at_once(style):
    """Without this: the shaper waits for a sentence end before releasing anything; first audio is late."""
    assert spoken_text(DeliveryShaper(style=style).feed("Perfect. As of today, your Bolna Credit Card ")) == (
        "Perfect. As of today, your Bolna Credit Card "
    )


def test_only_a_possible_figure_is_held_back():
    shaper = DeliveryShaper()
    assert (
        spoken_text(shaper.feed("shows an outstanding balance of rupees thirty ")) == "shows an outstanding balance of "
    )
    rest = shaper.feed("thousand, with a repayment ") + shaper.flush()
    assert spoken_text(rest) == "rupees thirty thousand, with a repayment "


def test_an_unfinished_word_waits_for_the_rest_of_it():
    """Without this: "thir" is judged on its own, isn't a number, and goes out at full speed."""
    assert spoken_text(DeliveryShaper().feed("Your balance is rupees thir")) == "Your balance is "


def test_a_held_figure_goes_out_on_flush():
    shaper = DeliveryShaper()
    sent = shaper.feed("The amount is rupees thirty ")
    assert "thirty" not in spoken_text(sent)
    words = voiced(sent + shaper.feed("thousand") + shaper.flush())
    assert all(s < 1.0 for s in speeds(words, "rupees thirty thousand"))


def test_an_empty_shaper_says_nothing():
    shaper = DeliveryShaper()
    assert shaper.feed("") == []
    assert shaper.flush() == []


# --- C6: holding is bounded ---------------------------------------------------------------------------------------


def test_a_long_run_of_digits_is_not_held_forever():
    """Without this: a 40-digit reference number is held until the reply ends; the voice goes silent mid-reply."""
    shaper = DeliveryShaper()
    digits = " ".join(["nine"] * 40) + " "
    released = spoken_text(shaper.feed("Your reference is " + digits))
    assert len("Your reference is " + digits) - len(released) <= MAX_HELD_CHARS


# --- C2: moment 2, figures -----------------------------------------------------------------------------------------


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
    """Without this: "rupees thirty thousand" is rattled off at the same pace as "as of today" (moment 2),
    or the slow pace sticks and the rest of the reply drags."""
    words = voiced(plan([reply]))
    assert all(s < 1.0 for s in speeds(words, figure))
    assert speeds(words, before) == [1.0] * len(before.split())
    assert speeds(words, after) == [1.0] * len(after.split())


@pytest.mark.parametrize("reply", [BUSY, NEAR_MISS])
def test_a_number_word_in_passing_is_not_a_figure(reply):
    """Without this: "about two minutes" and "one of our specialists" slow down for no reason."""
    assert all(speed == 1.0 for _, speed, _, _ in voiced(plan([reply])))


def test_a_pause_lets_a_figure_land_before_the_next_sentence():
    words = voiced(plan([DUES]))
    assert pause_before(words, "Missing this deadline") >= 250
    assert pause_before(words, "Would you like") >= 250


def test_pauses_only_fall_between_sentences():
    """Without this: a pause mid-clause sounds broken, and several breaks close together make the voice hallucinate."""
    words = voiced(plan([DUES]))
    sentence_starts = {"Perfect.", "As", "Missing", "Would"}
    assert all(pause == 0 for word, _, pause, _ in words if word not in sentence_starts)
    assert pause_before(words, "As of today") == 0  # nothing to let land after "Perfect."


# --- C3: moment 1, the style --------------------------------------------------------------------------------------


def test_an_empathetic_reply_is_slower_throughout_and_pauses_after_the_acknowledgement():
    """Without this: "I understand, these things can happen" in the same brisk read as the dues (moment 1)."""
    words = voiced(plan([HARDSHIP], "empathetic"))
    assert all(w[1] < 1.0 for w in words)
    assert pause_before(words, "May I know") >= 300
    assert all(w[2] == 0 for w in words if w[0] != "May")


def test_a_figure_in_an_empathetic_reply_slows_further_and_returns_to_the_reply_pace():
    reply = "I understand. You can pay rupees eight thousand now and the rest later."
    words = voiced(plan([reply], "empathetic"))
    reply_pace = speeds(words, "You can pay")[0]
    assert reply_pace < 1.0
    assert all(s < reply_pace for s in speeds(words, "rupees eight thousand"))
    assert speeds(words, "now and the rest later.") == [reply_pace] * 5


def test_a_calm_reply_is_unhurried_but_not_as_slow_as_an_empathetic_one():
    calm = voiced(plan([PLAIN], "calm"))
    empathetic = voiced(plan([PLAIN], "empathetic"))
    assert all(e[1] < c[1] < 1.0 for c, e in zip(calm, empathetic))
    assert all(w[2] == 0 for w in calm)


def test_an_unknown_style_is_voiced_neutrally():
    """Without this: a style the LLM invented ("jubilant") crashes the shaper or picks a random pace."""
    assert all(w[1:] == (1.0, 0, False) for w in voiced(plan([HARDSHIP], "jubilant")))


# --- LLM cues: pauses, stress, a style switch ------------------------------------------------------------------------


def test_a_pause_the_llm_asked_for_is_voiced():
    reply = "I understand, these things can happen. May I know by when?"
    words = voiced(plan([reply], cues={0: {"pauses": (reply.index("May"),)}}))
    assert pause_before(words, "May I know") >= 250


def test_a_pause_cue_next_to_a_figure_pause_is_one_pause():
    """Without this: the LLM's pause and the figure rule's pause stack into an 800 ms gap, or two breaks."""
    reply = "Your balance is rupees thirty thousand. Would you like to pay now?"
    words = voiced(plan([reply], cues={0: {"pauses": (reply.index("Would"),)}}))
    alone = voiced(plan([reply]))
    assert pause_before(words, "Would you like") == pause_before(alone, "Would you like")


def test_a_pause_cue_mid_word_waits_for_the_word_boundary():
    """Without this: a cue offset that lands inside a word (a stale offset after a cut) splits the word in two."""
    reply = "I understand. May I know?"
    words = voiced(plan([reply], cues={0: {"pauses": (reply.index("ay"),)}}))
    assert [w[0] for w in words] == reply.split()


def test_stressed_words_are_marked_and_unchanged():
    reply = "May I know by when you could pay?"
    words = voiced(plan([reply], cues={0: {"stress": ((14, 18),)}}))
    assert [w[0] for w in words if w[3]] == ["when"]
    assert [w[0] for w in words] == reply.split()


def test_a_style_switch_applies_from_the_next_sentence():
    """Without this: a mid-reply "[neutral]" flips the pace mid-phrase, or is ignored."""
    reply = "I understand. Your due date is the fifteenth."
    words = voiced(plan([reply], "empathetic", cues={0: {"restyle": ((reply.index("Your"), "neutral"),)}}))
    assert speeds(words, "I understand.")[0] < 1.0
    assert speeds(words, "Your due date is the") == [1.0] * 5


def test_a_cue_split_across_pieces_lands_on_the_right_word():
    """Offsets are per piece: a pause cue in the second piece must not land at the same offset of the first."""
    pieces = ["I understand, these things ", "can happen. May I know?"]
    words = voiced(plan(pieces, cues={1: {"pauses": (pieces[1].index("May"),)}}))
    assert pause_before(words, "May I know?") >= 250
    assert pause_before(words, "can happen.") == 0
