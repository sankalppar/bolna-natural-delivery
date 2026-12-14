"""Natural delivery: how a reply is voiced (pace and pauses), kept apart from what it says.

The planner picks a style for the next reply from the caller's words; the shaper turns the reply's streamed text
into the text sent to the voice, adding Cartesia's self-closing <speed/> and <break/> tags. Only the voice sees
the tags: marks, transcripts and history keep the LLM text.

Stub: interface only. Everything is neutral and the text passes through unchanged.
"""

import re

TAG = re.compile(r'<speed ratio="\d+(?:\.\d+)?"/>|<break time="\d+ms"/>')


def plan_delivery(caller_text):
    """The style for the reply to `caller_text`: "neutral", "empathetic" or "calm"."""
    return "neutral"


def strip_tags(text):
    """The words a tagged text speaks."""
    return TAG.sub("", text)


class DeliveryShaper:
    """Shapes one reply. feed() each streamed piece and send what it returns; flush() at the end of the reply."""

    def __init__(self, style="neutral", base_speed=1.0):
        self.style = style
        self.base_speed = base_speed

    def feed(self, text):
        return text

    def flush(self):
        return ""
