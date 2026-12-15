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

The LLM writes provider-independent labels: a style label opening the reply ("[empathetic]", "[calm]", "[brisk]",
"[slow]", "[neutral]"), which may also switch style mid-reply, and "[pause]" between phrases. Only these
exact labels are read; anything else is the LLM's text and goes out as written. A possible label is held at most
MAX_LABEL_CHARS, so a broken one can never stall the reply. Labels never reach a voice, a transcript or the history;
the history keeps the style in a hidden key and with_delivery_labels() puts it back only in the next LLM request, so
the model keeps seeing how it labelled its earlier replies.

"""

import re
import zlib
from dataclasses import dataclass

from bolna.constants import CARTESIA_VOLUME_MAX, CARTESIA_VOLUME_MIN

STYLES = ("neutral", "empathetic", "calm", "brisk", "slow")

# A label is short; an opening bracket that has not closed within this many characters is ordinary text.
MAX_LABEL_CHARS = 24
# Most text the shaper may hold while deciding whether it is a figure.
MAX_HELD_CHARS = 80

# Cartesia sonic-3 accepts speed and volume ratios in these ranges.
CARTESIA_SPEED_RANGE = (0.6, 1.5)
CARTESIA_VOLUME_RANGE = (CARTESIA_VOLUME_MIN, CARTESIA_VOLUME_MAX)

TAG = re.compile(r'<speed ratio="\d+(?:\.\d+)?"/>|<break time="\d+ms"/>|<volume ratio="\d+(?:\.\d+)?"/>')


LABELS = tuple(f"[{name}]" for name in (*STYLES, "pause"))

# Pace of each style, relative to the agent's configured speed (chosen by ear in evals/delivery; NOTES.md).
STYLE_SPEEDS = {"neutral": 1.0, "empathetic": 0.93, "calm": 0.95, "brisk": 1.2}
# Softer for a caller in difficulty (pace alone sounded wrong) and, a little, for an annoyed one.
STYLE_VOLUMES = {"empathetic": 0.7, "calm": 0.85}
# A caller who keeps not understanding: a step slower each time, down to the last step.
SLOW_SPEEDS = (0.92, 0.88, 0.85)
# Silence for [pause], varied a little with the text so pauses don't all sound the same, yet the same reply always
# gets the same pause (the reply cache keys on what the voice is sent).
PAUSE_MS = (250, 350)
# Silence before a reference read character by character, so the caller can get ready to note it down.
REFERENCE_PAUSE_MS = 400
# A reference is read slower than the sentence around it, so the caller can write it down; the pause before it
# makes the change of pace sound deliberate.
REFERENCE_SPEED = 0.85
# An amount whose number may still be streaming in ("Rs. " then "8,500").
CURRENCY_AT_END = re.compile(r"(?:₹|\bRs\.?|\bINR)\s*$")
# The last word that has arrived ends in a digit: the rest of the figure may follow even after a space, since
# chunks split anywhere ("₹1,24," + "500").
DIGITS_AT_END = re.compile(r"\S*\d[\d,.]*\s*$")


@dataclass(frozen=True)
class Extracted:
    """Clean text released by the extractor, and the delivery cues found in it."""

    text: str = ""
    style: str | None = None  # set once, on the piece where the opening label was read
    pauses: tuple = ()  # offsets in `text` where a pause was asked for
    restyle: tuple = ()  # (offset, style): a style label mid-reply, applying from that offset


@dataclass(frozen=True)
class Spoken:
    """A run of reply text and how to voice it. speed and volume are relative to the agent's configured ones; cue says
    whether the voice must be told them here (it holds the last ones it was told)."""

    text: str
    speed: float = 1.0
    pause_ms: int = 0  # silence before this text
    cue: bool = True
    written: str | None = None  # the reply text this stands for, when the voice says it differently
    volume: float = 1.0


class TagExtractor:
    """Per reply: feed() each LLM piece, flush() at the end of the reply."""

    def __init__(self):
        self.style = None
        self.held = ""  # the start of what may be a label
        self.started = False  # words released yet: a style label after them is a switch, not the opening
        self.skip_space = False  # the space after a label goes with it
        self.cues = []  # labels read but not yet placed: they apply to the next word

    def feed(self, text):
        return self._extract(self.held + text, final=False)

    def flush(self):
        return self._extract(self.held, final=True)

    def _extract(self, text, final):
        self.held = ""
        out, pauses, restyle, style = [], [], [], None
        i = 0
        while i < len(text):
            if text[i] == "[":
                rest = text[i:]
                label = next((label for label in LABELS if rest.startswith(label)), None)
                if label:
                    name = label[1:-1]
                    if name != "pause" and self.style is None and not self.started:
                        self.style = style = name
                    elif self.started:
                        self.cues.append(name)
                    self.skip_space = True
                    i += len(label)
                    continue
                if not final and any(label.startswith(rest) for label in LABELS):
                    self.held = rest
                    break
            char = text[i]
            i += 1
            if self.skip_space and char.isspace():
                continue
            self.skip_space = False
            for name in self.cues:
                if name == "pause":
                    pauses.append(len(out))
                else:
                    restyle.append((len(out), name))
            self.cues = []
            self.started = self.started or not char.isspace()
            out.append(char)
        return Extracted("".join(out), style, tuple(pauses), tuple(restyle))


def clean_reply(text):
    """A whole reply with every delivery label removed, for text that skips the streaming path."""
    extractor = TagExtractor()
    return extractor.feed(text).text + extractor.flush().text


def style_speed(style, repeat=0):
    if style == "slow":
        return SLOW_SPEEDS[min(repeat, len(SLOW_SPEEDS) - 1)]
    return STYLE_SPEEDS.get(style, 1.0)


class DeliveryShaper:
    """Per reply: turns clean text and its cues into a delivery plan. `repeat` is how many replies in a row before
    this one had the same style (from in_a_row()), so a caller who keeps saying "what?" is spoken to a step slower
    each time, down to a floor.

    Text is held only until its word is complete, so a figure ("₹1,24," + "500") reaches the voice whole; at most
    MAX_HELD_CHARS are held."""

    def __init__(self, style="neutral", repeat=0):
        self.style = style
        self.repeat = repeat
        self.speed = style_speed(style, repeat)
        self.volume = STYLE_VOLUMES.get(style, 1.0)
        self.told = (1.0, 1.0)  # the speed and volume the voice was last told
        self.text = ""  # clean text fed so far
        self.released = 0  # how much of it is in a plan
        self.pauses = set()  # offsets in self.text
        self.restyle = {}  # offset in self.text -> style

    def feed(self, text, pauses=(), restyle=()):
        start = len(self.text)
        self.text += text
        self.pauses.update(start + offset for offset in pauses)
        self.restyle.update((start + offset, style) for offset, style in restyle)
        held = self.text[self.released :]
        end = self.released + max((i + 1 for i, c in enumerate(held) if c.isspace()), default=0)
        ready = self.text[self.released : end]
        unfinished = CURRENCY_AT_END.search(ready) or (end == len(self.text) and DIGITS_AT_END.search(ready))
        if unfinished:
            end = self.released + unfinished.start()
        return self._release(max(end, len(self.text) - MAX_HELD_CHARS))

    def flush(self):
        return self._release(len(self.text))

    def _release(self, end):
        plan = []
        cuts = sorted(p for p in self.pauses | set(self.restyle) if self.released <= p < end)
        for start, stop in zip([self.released, *cuts], [*cuts, end]):
            if start == stop:
                continue
            pause_ms = self._pause_ms(start) if start in self.pauses else 0
            if start in self.restyle:
                self.speed = style_speed(self.restyle[start])
                self.volume = STYLE_VOLUMES.get(self.restyle[start], 1.0)
            self.pauses.discard(start)
            self.restyle.pop(start, None)
            plan += self._run(start, stop, pause_ms)
        self.released = max(self.released, end)
        return plan

    def _run(self, start, stop, pause_ms):
        """A run of text at one speed, its amounts in words and its references in short groups after a pause."""
        plan, text, at = [], self.text[start:stop], 0
        spoken, written = "", ""
        for figure in figures(text):
            before = text[at : figure.start]
            if len(figure.groups) == 1:
                spoken += before + figure.groups[0]
                written += before + text[figure.start : figure.end]
            else:
                lead = self._spoken(spoken + before, written + before, pause_ms)
                plan.append(lead)
                after = text[figure.end : figure.end + 1]
                ending = "" if after and after in ".,?!;:" else "."
                reference = text[figure.start : figure.end]
                plan.append(
                    self._spoken(
                        ". ".join(figure.groups) + ending,
                        reference,
                        max(REFERENCE_PAUSE_MS, 0 if lead else pause_ms),
                        self.speed * REFERENCE_SPEED,
                    )
                )
                spoken, written, pause_ms = "", "", 0
            at = figure.end
        plan.append(self._spoken(spoken + text[at:], written + text[at:], pause_ms))
        return [spoken for spoken in plan if spoken]

    def _spoken(self, text, written, pause_ms, speed=None):
        if not text:
            return None
        speed = self.speed if speed is None else speed
        cue, self.told = (speed, self.volume) != self.told, (speed, self.volume)
        written = None if written == text else written
        return Spoken(text, speed, pause_ms, cue, written, self.volume)

    def _pause_ms(self, offset):
        low, high = PAUSE_MS
        return low + zlib.crc32(self.text[:offset].encode()) % ((high - low) // 10 + 1) * 10


def in_a_row(messages, style):
    """How many of the latest assistant turns, counting back, had this hidden style. A reply nobody heard was
    removed from history, so it doesn't count."""
    count = 0
    for message in reversed(messages):
        if message.get("role") != "assistant":
            continue
        if (message.get("delivery") or "neutral") != style:
            break
        count += 1
    return count


def heard_text(plan, total_s, heard_s):
    """The reply text heard in the first heard_s of the plan's total_s of audio, in whole words. A pause holds no
    words, so a barge-in during it keeps only what came before it."""
    pause_s = sum(spoken.pause_ms for spoken in plan) / 1000
    per_char = max(total_s - pause_s, 0.0) / (sum(len(spoken.text) / spoken.speed for spoken in plan) or 1)
    heard, left = "", heard_s
    for spoken in plan:
        left -= spoken.pause_ms / 1000
        if left <= 0:
            break
        written = spoken.text if spoken.written is None else spoken.written
        duration = len(spoken.text) / spoken.speed * per_char
        if left < duration:
            part = written[: int(len(written) * left / duration)]
            return heard + part[: part.rfind(" ") + 1]
        heard, left = heard + written, left - duration
    return heard


def supports_delivery(provider):
    """Whether this synthesizer can voice a delivery plan; every other voice gets plain text."""
    return provider == "cartesia"


def _ratio(value, bounds):
    return f"{min(bounds[1], max(bounds[0], round(value, 2))):g}"


def render(plan, provider, base_speed=1.0, base_volume=1.0):
    """What the voice receives for a plan."""
    if not supports_delivery(provider):
        return "".join(spoken.text for spoken in plan)
    parts = []
    for spoken in plan:
        if spoken.pause_ms:
            parts.append(f'<break time="{spoken.pause_ms}ms"/>')
        if spoken.cue:
            parts.append(f'<speed ratio="{_ratio(base_speed * spoken.speed, CARTESIA_SPEED_RANGE)}"/>')
            parts.append(f'<volume ratio="{_ratio(base_volume * spoken.volume, CARTESIA_VOLUME_RANGE)}"/>')
        parts.append(spoken.text)
    return "".join(parts)


def strip_tags(text):
    """The words a Cartesia-tagged text speaks."""
    return TAG.sub("", text)


_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen"
).split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
# ₹1,24,500 / Rs. 8,500 / INR 99.50: the rupees, then any paise.
AMOUNT = re.compile(r"(?:₹|\bRs\.?|\bINR)\s?(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(\d{1,2}))?")
# A reference read character by character: letters and digits mixed (BCC92047815), or a long run of digits.
REFERENCE = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,}\b|\b\d{8,}\b")


@dataclass(frozen=True)
class Figure:
    """A figure in reply text and what the voice should say for it, in groups (an amount is one group)."""

    start: int
    end: int
    groups: tuple


def _below_hundred(n):
    return _ONES[n] if n < 20 else _TENS[n // 10] + (f"-{_ONES[n % 10]}" if n % 10 else "")


def indian_words(n):
    """A whole number in words, grouped the Indian way: 124500 -> "one lakh twenty-four thousand five hundred"."""
    if n < 100:
        return _below_hundred(n)
    parts = []
    for size, name in ((10**7, "crore"), (10**5, "lakh"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            parts.append(f"{indian_words(n // size)} {name}")
            n %= size
    if n:
        parts.append(_below_hundred(n))
    return " ".join(parts)


def _reference_groups(reference):
    """Short groups of three characters, a lone last character joining the group before it."""
    groups = [reference[i : i + 3] for i in range(0, len(reference), 3)]
    if len(groups) > 1 and len(groups[-1]) == 1:
        groups[-2:] = [groups[-2] + groups[-1]]
    return tuple(" ".join(group) for group in groups)


def figures(text):
    """Amounts and references in the text, in order."""
    found = []
    for match in AMOUNT.finditer(text):
        rupees = int(match.group(1).replace(",", ""))
        spoken = f"{indian_words(rupees)} {'rupee' if rupees == 1 else 'rupees'}"
        if match.group(2):
            spoken += f" and {indian_words(int(match.group(2).ljust(2, '0')))} paise"
        found.append(Figure(match.start(), match.end(), (spoken,)))
    for match in REFERENCE.finditer(text):
        if not any(f.start <= match.start() < f.end for f in found):
            found.append(Figure(match.start(), match.end(), _reference_groups(match.group())))
    return sorted(found, key=lambda f: f.start)


def with_delivery_labels(messages):
    """The LLM request's messages: an assistant turn's hidden style is put back as its opening label."""
    labelled = []
    for message in messages:
        style = message.get("delivery") if isinstance(message, dict) else None
        if style and style != "neutral" and isinstance(message.get("content"), str):
            message = {**message, "content": f"[{style}] {message['content']}"}
        labelled.append(message)
    return labelled
