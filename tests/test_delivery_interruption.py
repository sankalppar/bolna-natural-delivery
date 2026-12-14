"""History after a barge-in, when the reply was voiced with delivery.

Cartesia's marks carry no text, so sync_history estimates what was heard by the share of the turn's audio that
played and takes that share of the reply's characters. That assumes speech is spread evenly over the audio. A
slowed acknowledgement followed by a pause breaks the assumption: the first sentence takes a bigger share of the
time than of the characters, so the estimate runs into words the caller never heard.

The synthesizer registers each reply's delivery plan (tm._delivery_plans, by turn id) and the estimate walks the
plan's timeline, pauses and pace included, instead of the characters.
"""

import time

from bolna.agent_manager.interruption_manager import InterruptionManager
from bolna.agent_manager.task_manager import TaskManager
from bolna.helpers.conversation_history import ConversationHistory
from bolna.helpers.delivery import Spoken
from bolna.helpers.mark_event_meta_data import MarkEventMetaData

ACK = "I understand, these things can happen. "
ASK = "May I know by when you expect to be able to make the repayment so I can update your account accordingly?"
FULL = ACK + ASK
PLAN = [Spoken(ACK, speed=0.9), Spoken(ASK, speed=0.9, pause_ms=400)]


class InputStub:
    last_heard_turn_id = None
    last_heard_response_uid = None
    response_heard_by_user = ""
    response_heard_by_response = {}
    response_heard_by_turn = {}

    def get_current_mark_started_time(self):
        return 0.0


def chunk(duration, sent_ts):
    """A Cartesia audio chunk's mark: duration only, no text."""
    return {"type": "", "turn_id": 8, "response_uid": "r8", "sequence_id": 8, "duration": duration, "sent_ts": sent_ts}


def barge_in_tm(plans):
    tm = TaskManager.__new__(TaskManager)
    tm.interruption_manager = InterruptionManager()
    history = ConversationHistory()
    history.append_user("i lost my job last month")
    history.append_assistant(FULL.strip(), turn_id=8, response_uid="r8", delivery="empathetic")
    tm.conversation_history = history
    tm.tools = {"input": InputStub()}
    tm._turn_msg_map = {8: history.messages[-1]}
    tm._pending_assistant_history = {}
    tm._last_spoken_assistant = None
    tm._delivery_plans = plans
    tm.mark_event_meta_data = MarkEventMetaData()
    return tm, history


async def heard_after(tm, history, played, pending):
    """Marks for `played` chunks came back, `pending` ones didn't, then the caller barged in."""
    marks, now = tm.mark_event_meta_data, time.time()
    for i, duration in enumerate([*played, *pending]):
        marks.update_data(f"m{i}", chunk(duration, now - 10))
    for i in range(len(played)):
        marks.mark_event_meta_data.pop(f"m{i}")  # acked
    await tm.sync_history(list(marks.mark_event_meta_data.items()), time.time())
    return next(m["content"] for m in reversed(history.messages) if m["role"] == "assistant")


async def test_a_barge_in_during_the_pause_keeps_only_the_acknowledgement():
    """2.6 s acknowledgement + 0.4 s pause played, 6.5 s of the ask did not. 3.0 s of 9.5 s is 32% of the audio,
    but the acknowledgement is only 26% of the characters.
    Without this: history ends "...these things can happen. May", a word the caller never heard, and the next
    reply is written as if the caller had heard the question start."""
    tm, history = barge_in_tm({8: PLAN})
    assert await heard_after(tm, history, played=[2.6, 0.4], pending=[6.5]) == ACK.strip()


async def test_a_barge_in_before_the_pause_keeps_only_whole_heard_words():
    tm, history = barge_in_tm({8: PLAN})
    heard = await heard_after(tm, history, played=[1.3], pending=[1.3, 0.4, 6.5])
    assert ACK.startswith(heard) and 0 < len(heard) < len(ACK.strip())


async def test_a_reply_the_caller_heard_in_full_is_kept_whole():
    tm, history = barge_in_tm({8: PLAN})
    assert await heard_after(tm, history, played=[2.6, 0.4, 6.5], pending=[0.0]) == FULL.strip()
