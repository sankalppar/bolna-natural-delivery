"""Natural delivery: how a reply is voiced (pace and pauses), kept apart from what it says.

    LLM stream --> TagExtractor --> clean text --> history / transcript / marks
                        |                \\
                        |                 --> synthesizer push, with meta_info["delivery_style"] and
                        |                     ["delivery_pauses"] (offsets in that piece's text)
                        v
                 DeliveryShaper (in a synthesizer that supports delivery) --> plan: [Spoken]
                        |
                 render(plan, provider) --> what the voice receives (Cartesia tags, or plain text)

The voice may be sent more than the words (tags, pauses) or other forms of them ("₹1,24,500" as "one lakh
twenty-four thousand five hundred"), but history, transcripts and marks only ever hold the clean LLM text.

The LLM writes provider-independent labels: a style label opening the reply ("[empathetic]", "[calm]",
"[brisk]", "[slow]", "[pleased]", "[neutral]"), which may also switch style mid-reply, and "[pause]" between phrases. Only these exact labels are
read; anything else is the LLM's text and goes out as written. A possible label is held at most MAX_LABEL_CHARS,
so a broken one can never stall the reply. Labels never reach a voice, a transcript or the history; the history keeps the style in a hidden key and with_delivery_labels() puts it back only in
the next LLM request, so the model keeps seeing how it labelled its earlier replies.

STUB: interface only. Nothing is extracted or shaped; text passes through unchanged.
"""

import re
from dataclasses import dataclass

STYLES = ("neutral", "empathetic", "calm", "brisk", "slow", "pleased")

# A label is short; an opening bracket that has not closed within this many characters is ordinary text.
MAX_LABEL_CHARS = 24
# Most text the shaper may hold while deciding whether it is a figure.
MAX_HELD_CHARS = 80

# Cartesia sonic-3 accepts speed ratios in this range.
CARTESIA_SPEED_RANGE = (0.6, 1.5)

TAG = re.compile(r'<speed ratio="\d+(?:\.\d+)?"/>|<break time="\d+ms"/>|<volume ratio="\d+(?:\.\d+)?"/>')


@dataclass(frozen=True)
class Extracted:
    """Clean text released by the extractor, and the delivery cues found in it."""

    text: str = ""
    style: str | None = None  # set once, on the piece where the opening label was read
    pauses: tuple = ()  # offsets in `text` where a pause was asked for
    restyle: tuple = ()  # (offset, style): a style label mid-reply, applying from that offset


@dataclass(frozen=True)
class Spoken:
    """A run of reply text and how to voice it. speed is relative to the agent's configured speed."""

    text: str
    speed: float = 1.0
    pause_ms: int = 0  # silence before this text


class TagExtractor:
    """Per reply: feed() each LLM piece, flush() at the end of the reply."""

    def __init__(self):
        self.style = "neutral"

    def feed(self, text):
        return Extracted(text=text)

    def flush(self):
        return Extracted()


def clean_reply(text):
    """A whole reply with every delivery label removed, for text that skips the streaming path."""
    return text


class DeliveryShaper:
    """Per reply: turns clean text and its cues into a delivery plan. `repeat` is how many replies in a row before
    this one had the same style (from in_a_row()), so a caller who keeps saying "what?" is spoken to a step slower
    each time, down to a floor."""

    def __init__(self, style="neutral", repeat=0):
        self.style = style
        self.repeat = repeat

    def feed(self, text, pauses=(), restyle=()):
        return [Spoken(text)] if text else []

    def flush(self):
        return []


def in_a_row(messages, style):
    """How many of the latest assistant turns, counting back, had this hidden style. A reply nobody heard was
    removed from history, so it doesn't count."""
    return 0


def supports_delivery(provider):
    """Whether this synthesizer can voice a delivery plan; every other voice gets plain text."""
    return False


def render(plan, provider, base_speed=1.0):
    """What the voice receives for a plan."""
    return "".join(spoken.text for spoken in plan)


def strip_tags(text):
    """The words a Cartesia-tagged text speaks."""
    return TAG.sub("", text)


def with_delivery_labels(messages):
    """The LLM request's messages: an assistant turn's hidden style is put back as its opening label."""
    return messages
