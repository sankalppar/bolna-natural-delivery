"""Rendering a delivery plan for a voice: Cartesia gets its self-closing tags; every other voice gets the plain words.

The plan is voice-independent; only this step knows a provider's syntax and limits. A voice that cannot do
delivery must still get exactly the words, never a tag it would read aloud.

Each test names what goes wrong without it.
"""

import re

import pytest

from bolna.helpers.delivery import CARTESIA_SPEED_RANGE, Spoken, render, strip_tags, supports_delivery
from bolna.providers import SUPPORTED_SYNTHESIZER_MODELS

TAG = re.compile(r'<speed ratio="(?P<speed>\d+(?:\.\d+)?)"/>|<break time="(?P<pause>\d+)ms"/>|<volume ratio="[\d.]+"/>')

PLAN = [
    Spoken("I understand, these things can happen. ", speed=0.9),
    Spoken("May I know by ", speed=0.9, pause_ms=400),
    Spoken("when", speed=0.85, stress=True),
    Spoken(" you could pay ", speed=0.9),
    Spoken("rupees thirty thousand", speed=0.8),
    Spoken("?", speed=0.9),
]
WORDS = "I understand, these things can happen. May I know by when you could pay rupees thirty thousand?"


def voiced(text, base_speed=1.0):
    """(word, speed, pause_before_ms), reading Cartesia tags the way the voice does."""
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
        elif match["pause"]:
            pause += int(match["pause"])
        position = match.end()
    return words


# --- Cartesia -----------------------------------------------------------------------------------------------------


def test_cartesia_supports_delivery():
    assert supports_delivery("cartesia")


def test_cartesia_speaks_exactly_the_words():
    assert strip_tags(render(PLAN, "cartesia")) == WORDS


def test_cartesia_gets_the_plans_pace_and_pauses():
    """Without this: the plan is computed and then thrown away; the call sounds exactly like before."""
    words = voiced(render(PLAN, "cartesia"))
    assert [w[1] for w in words[:6]] == [0.9] * 6
    assert dict((w[0], w[2]) for w in words)["May"] == 400
    assert [w[1] for w in words if w[0] in ("rupees", "thirty", "thousand?")][:2] == [0.8, 0.8]


def test_cartesia_tags_never_sit_inside_a_word():
    """Without this: "thous<speed .../>and" and the voice splits the word."""
    assert not re.search(r"\w(?:<[^>]*>)+\w", render(PLAN, "cartesia"))


def test_cartesia_gets_no_tag_for_a_run_that_changes_nothing():
    """Without this: every run re-sends <speed ratio="1.0"/>; Cartesia counts each tag as a character and a
    neutral reply is no longer byte-identical to today's."""
    plain = [Spoken("Great, thank you. "), Spoken("Before we begin, would you like Hindi or English?")]
    assert render(plain, "cartesia") == "Great, thank you. Before we begin, would you like Hindi or English?"


@pytest.mark.parametrize("base_speed", [0.8, 1.0, 1.2])
def test_cartesia_pace_is_relative_to_the_agents_configured_speed(base_speed):
    """Without this: an agent configured at 1.2 drops to an absolute 0.9 for empathy, slower than intended,
    and comes back from a figure at 1.0 instead of its own 1.2."""
    words = voiced(
        render(
            [Spoken("Your balance is ", 1.0), Spoken("rupees ten", 0.8), Spoken(" now.", 1.0)], "cartesia", base_speed
        ),
        base_speed,
    )
    assert [w[1] for w in words] == pytest.approx(
        [base_speed, base_speed, base_speed * 0.8, base_speed * 0.8, base_speed]
    )


@pytest.mark.parametrize("base_speed, relative", [(1.4, 1.2), (0.7, 0.8), (0.6, 0.5)])
def test_cartesia_speeds_stay_in_the_range_it_accepts(base_speed, relative):
    """Without this: 0.6 x 0.8 = 0.48 is sent, outside sonic-3's 0.6-1.5, and the request is rejected or the tag
    is read aloud."""
    low, high = CARTESIA_SPEED_RANGE
    rendered = render([Spoken("Pay ", relative), Spoken("now.", 1.0)], "cartesia", base_speed)
    for match in TAG.finditer(rendered):
        if match["speed"]:
            assert low <= float(match["speed"]) <= high


def test_a_pause_at_the_very_start_is_not_rendered():
    """Without this: the reply opens with a break and the first word arrives late."""
    assert not render([Spoken("I understand.", pause_ms=400)], "cartesia").startswith("<break")


def test_an_empty_plan_renders_nothing():
    assert render([], "cartesia") == ""


# --- every other voice -----------------------------------------------------------------------------------------------


OTHER_VOICES = sorted(p for p in SUPPORTED_SYNTHESIZER_MODELS if p != "cartesia")


@pytest.mark.parametrize("provider", OTHER_VOICES)
def test_other_voices_get_the_plain_words(provider):
    """Without this: an ElevenLabs or Sarvam agent reads '<speed ratio="0.9"/>' aloud."""
    assert not supports_delivery(provider)
    assert render(PLAN, provider) == WORDS
