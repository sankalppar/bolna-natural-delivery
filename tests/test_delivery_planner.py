"""The delivery planner reads the caller's words (as the transcriber hands them over: lower case, no punctuation,
sometimes Hinglish) and picks how the agent's next reply is voiced. Most turns must stay neutral: a style on a
routine turn is the false positive that makes an agent sound strange."""

import pytest

from bolna.helpers.delivery import plan_delivery

# Caller lines from the scripted collections calls (evals/calls/debt_calls.yaml), as Deepgram returned them.
EMPATHETIC = [
    "actually i lost my job last month i can't pay this week",
    "i lost my job last month",
    "my father is in the hospital all the money went there",
    "i got laid off in october i have no salary right now",
    "meri job chali gayi hai abhi pay nahi kar sakta",
]

CALM = [
    "this is the third call this week i already told you i'll pay on friday please stop calling me",
    "how many times will you call me",
    "stop calling me again and again",
]

NEUTRAL = [
    "yes tell me",
    "english is fine",
    "han go ahead",
    "okay i'll pay it today itself where do i pay",
    "no that's fine i'll do it from the app",
    "but i already paid it yesterday through upi",
    "whatsapp is fine the number is nine eight one two two four five six seven three",
    "tomorrow evening around six thirty",
    # Near misses: the words of hardship or irritation without the situation.
    "i lost the sms with the payment link",
    "no not now i really can't talk",
    "i'm driving right now can you call later",
    "can't you send it on whatsapp",
    "fine friday okay",
]


@pytest.mark.parametrize("caller", EMPATHETIC)
def test_hardship_gets_an_empathetic_reply(caller):
    assert plan_delivery(caller) == "empathetic"


@pytest.mark.parametrize("caller", CALM)
def test_an_irritated_caller_gets_a_calm_reply(caller):
    assert plan_delivery(caller) == "calm"


@pytest.mark.parametrize("caller", NEUTRAL)
def test_routine_turns_stay_neutral(caller):
    assert plan_delivery(caller) == "neutral"


def test_hardship_outranks_irritation():
    """Someone who is angry because they lost their job needs the softer reply, not the flatter one."""
    assert plan_delivery("stop calling me i lost my job i told you") == "empathetic"


@pytest.mark.parametrize("caller", ["", "   ", None])
def test_no_words_is_neutral(caller):
    assert plan_delivery(caller) == "neutral"
