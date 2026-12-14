"""Moment 2 listening experiment: how an amount and an account number reach the caller's ear.

Three versions of the same agent, all from Bolna's collections template with the dues coming in as data in digits
(as from a CRM, through context_data):
  1. digits, template's "numbers in English words" rule removed: the voice gets "₹1,24,500" (the brief's "today");
  2. digits + the template's rule: the LLM writes the words itself (Bolna's current workaround);
  3. digits, rule removed, figures rewritten by the pipeline (bolna.helpers.delivery.figures).
Each is rendered with and without a slower pace on the figure, and sent to Cartesia the way Bolna sends a reply: in
40-character pieces cut at spaces, the dropped space restored, a figure always whole in one message (as the delivery
step will hold it). One clip per group sends the LLM's words cut inside the figure, to hear why holding matters.

Usage:
    .venv/bin/python evals/delivery/figures_experiment.py --tag v1

Writes runs/figures/<tag>/: replies.json, clips/*.wav, index.md (what each clip was sent), and blind/ (each group's
clips shuffled as 01.wav, 02.wav, ...) with blind/key.json.
"""

import argparse
import asyncio
import base64
import json
import os
import random
import re
import shutil
import sys
import uuid
import wave
from pathlib import Path

import websockets
import yaml
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[2]
load_dotenv(REPO / ".env")
sys.path.insert(0, str(REPO))
os.environ.setdefault("LITELLM_LOG", "ERROR")

import litellm  # noqa: E402

from bolna.helpers.delivery import figures  # noqa: E402
from bolna.helpers.utils import update_prompt_with_context  # noqa: E402
from bolna.prompts import DATE_PROMPT  # noqa: E402

TEMPLATE = (REPO / "evals" / "agents" / "collections_monica.md").read_text()
DATE_NOTE = DATE_PROMPT.format("Tuesday, 15 December 2026", "11:30 AM", "Asia/Kolkata")
MODEL, TEMPERATURE, MAX_TOKENS = "anthropic/claude-haiku-4-5", 0.1, 150  # as in evals/harness/sim_call.py
RECIPIENT = {"outstanding_amount": "₹1,24,500", "late_fee": "₹750", "account_number": "BCC92047815"}

VOICE_ID = "56e35e2d-6eb6-4226-ab8b-9776515a7094"  # Kavita, the agent voice in sim_call.py
SAMPLE_RATE = 24000  # what Bolna asks Cartesia for on a web call
SLOW = 0.85
PIECE_CHARS = 40  # the LLM wrapper's buffer

# The template with its hardcoded dues replaced by context_data variables. Each pair must match exactly once.
AS_DATA = [
    (
        "# Environment",
        (
            "# Customer details\n- Outstanding balance: {outstanding_amount}\n- Late fee: {late_fee}\n"
            "- Credit card account number (for net banking transfers): {account_number}\n\n# Environment"
        ),
    ),
    ("an outstanding balance of rupees thirty thousand with", "an outstanding balance of {outstanding_amount} with"),
    ("a late payment fee of rupees seven fifty plus", "a late payment fee of {late_fee} plus"),
    ("outstanding balance of rupees thirty thousand, with", "outstanding balance of {outstanding_amount}, with"),
    (
        "a late fee of rupees seven fifty plus interest charges. Would",
        "a late fee of {late_fee} plus interest charges. Would",
    ),
    ("पर thirty thousand rupees बाकी", "पर {outstanding_amount} बाकी"),
    ("तो seven hundred fifty rupees का", "तो {late_fee} का"),
    ("balance right now is rupees thirty thousand.", "balance right now is {outstanding_amount}."),
    ("a late fee of rupees seven hundred fifty will", "a late fee of {late_fee} will"),
]
WORDS_RULE = re.compile(r"- All numeric values must always be spoken in English words only.*?never “Rs”\.\n", re.S)

WELCOME = (
    "Hello, I'm Monica, calling from Bolna Credit Card Services. I'm reaching out regarding your Bolna Credit Card "
    "account. Would this be a good time to talk?"
)
LANGUAGE_QUESTION = "Before we begin, would you like to continue this conversation in Hindi or English?"
CALLS = {
    "en": ["yes go ahead", "english is fine", "i'll pay by net banking what is my account number"],
    "hi": ["हाँ बोलिए", "हिंदी में", "net banking से करूँगा account number क्या है"],
}


def agent_prompt(words_rule):
    prompt = TEMPLATE
    for old, new in AS_DATA:
        assert prompt.count(old) == 1, old
        prompt = prompt.replace(old, new)
    if not words_rule:
        prompt, removed = WORDS_RULE.subn("", prompt)
        assert removed == 1
    prompt = update_prompt_with_context(prompt, {"recipient_data": RECIPIENT})
    return f"{prompt}\n{DATE_NOTE}"


async def replies(words_rule, language):
    """The dues statement and the account-number answer, from a call that picked this language."""
    caller = CALLS[language]
    messages = [
        {"role": "system", "content": agent_prompt(words_rule)},
        {"role": "assistant", "content": WELCOME},
        {"role": "user", "content": caller[0]},
        {"role": "assistant", "content": LANGUAGE_QUESTION},
        {"role": "user", "content": caller[1]},
    ]
    out = {}
    for name, next_caller in (("dues", caller[2]), ("account", None)):
        response = await litellm.acompletion(
            model=MODEL, messages=messages, temperature=TEMPERATURE, max_tokens=MAX_TOKENS
        )
        out[name] = response.choices[0].message.content.strip()
        if next_caller:
            messages += [{"role": "assistant", "content": out[name]}, {"role": "user", "content": next_caller}]
    return out


# --- what the voice is sent ------------------------------------------------------------------------------------------

NUMBER_WORD = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakhs?|"
    r"crores?|rupees?|paise|and|[A-Z])"
)
# A run of number words (or single capital letters, for a spelled-out account number) the LLM wrote itself.
WORD_FIGURE = re.compile(rf"\b{NUMBER_WORD}(?:[\s,-]+{NUMBER_WORD})+\b", re.I)


def word_spans(text):
    spans = []
    for match in WORD_FIGURE.finditer(text):
        words = re.findall(r"[A-Za-z]+", match.group())
        if sum(w.lower() not in ("and", "rupees", "rupee", "paise") for w in words) >= 2:
            spans.append((match.start(), match.end()))
    return spans


def rule_spans(text, separator):
    """The pipeline's rewrite: (start, end, spoken) per figure, reference groups joined by `separator`."""
    return [(f.start, f.end, separator.join(f.groups)) for f in figures(text)]


def with_spans(text, spans, slow):
    """The text with each span replaced by what it should say, slowed if asked. Returns (text, protected ranges)."""
    out, protected, last = "", [], 0
    for start, end, *spoken in spans:
        body = spoken[0] if spoken else text[start:end]
        if slow:
            body = f'<speed ratio="{SLOW}"/>{body}<speed ratio="1.0"/>'
        out += text[last:start]
        protected.append((len(out), len(out) + len(body)))
        out += body
        last = end
    return out + text[last:], protected


def pieces(text, protected=(), cut_inside=None):
    """Bolna's 40-character pieces cut at spaces, with the dropped space put back (as Cartesia's sender does).
    A cut never lands inside a protected range, unless cut_inside names one to cut."""
    out, start = [], 0
    while start < len(text):
        end = start + PIECE_CHARS
        if end >= len(text):
            out.append(text[start:])
            break
        cut = text.rfind(" ", start, end + 1)
        for lo, hi in protected:
            if lo < cut < hi and (lo, hi) != cut_inside:
                cut = text.rfind(" ", start, lo + 1) if text.rfind(" ", start, lo + 1) > start else hi
        if cut_inside and start < cut_inside[0] < end:
            cut = text.find(" ", (cut_inside[0] + cut_inside[1]) // 2)
        if cut <= start:
            cut = text.find(" ", end)
            if cut == -1:
                out.append(text[start:])
                break
        out.append(text[start : cut + 1])
        start = cut + 1
    return out


def clips_for(digits_reply, words_reply, kind):
    """(name, pieces, model) for one group."""
    clips = [
        ("1-digits", pieces(digits_reply), "sonic-3.6"),
        ("1-digits-sonic-3", pieces(digits_reply), "sonic-3"),
    ]
    for slow in (False, True):
        text, protected = with_spans(words_reply, word_spans(words_reply), slow)
        clips.append((f"2-llm-words{'-slow' if slow else ''}", pieces(text, protected), "sonic-3.6"))
    text, protected = with_spans(words_reply, word_spans(words_reply), False)
    if protected:
        clips.append(("2-llm-words-cut-inside", pieces(text, protected, cut_inside=protected[0]), "sonic-3.6"))
    separators = {"pause": '<break time="300ms"/>', "commas": ", "} if kind == "account" else {"": ""}
    for label, separator in separators.items():
        for slow in (False, True):
            spans = rule_spans(digits_reply, separator)
            text, protected = with_spans(digits_reply, spans, slow)
            name = "-".join(p for p in ("3-rule", label, "slow" if slow else "") if p)
            clips.append((name, pieces(text, protected), "sonic-3.6"))
    return clips


# --- Cartesia ----------------------------------------------------------------------------------------------------------


async def synthesize(ws, sent, model, language):
    """One context, sent piece by piece as Bolna's Cartesia synthesizer does; returns 16-bit PCM."""
    context_id = str(uuid.uuid4())
    base = {
        "context_id": context_id,
        "model_id": model,
        "language": language,
        "voice": {"mode": "id", "id": VOICE_ID},
        "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": SAMPLE_RATE},
        "generation_config": {"speed": 1.0},
    }
    for piece in sent:
        await ws.send(json.dumps({**base, "transcript": piece, "continue": True}))
    await ws.send(json.dumps({**base, "transcript": ""}))
    audio = b""
    while True:
        data = json.loads(await ws.recv())
        if data.get("context_id") != context_id:
            continue
        if data.get("type") == "error":
            raise RuntimeError(data)
        if data.get("data"):
            audio += base64.b64decode(data["data"])
        if data.get("done"):
            return audio


def write_wav(path, pcm):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SAMPLE_RATE)
        f.writeframes(pcm)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="v1")
    args = parser.parse_args()
    out = REPO / "runs" / "figures" / args.tag
    (out / "clips").mkdir(parents=True, exist_ok=True)

    replies_file = out / "replies.json"
    if replies_file.exists():  # reruns keep the same LLM text, so only the rendering changes
        texts = json.loads(replies_file.read_text())
    else:
        texts = {
            f"{language}-{'words' if rule else 'digits'}": await replies(rule, language)
            for language in CALLS
            for rule in (False, True)
        }
        replies_file.write_text(json.dumps(texts, ensure_ascii=False, indent=2))

    url = f"wss://api.cartesia.ai/tts/websocket?api_key={os.environ['CARTESIA_API_KEY']}&cartesia_version=2024-06-10"
    index, key = ["# Figures experiment\n"], {}
    async with websockets.connect(url) as ws:
        for language in CALLS:
            for kind in ("dues", "account"):
                group = f"{language}-{kind}"
                clips = clips_for(texts[f"{language}-digits"][kind], texts[f"{language}-words"][kind], kind)
                index.append(f"\n## {group}\n")
                order = list(range(1, len(clips) + 1))
                random.Random(group).shuffle(order)
                (out / "blind" / group).mkdir(parents=True, exist_ok=True)
                for (name, sent, model), number in zip(clips, order):
                    path = out / "clips" / f"{group}-{name}.wav"
                    if path.exists():  # a rerun only pays for the clips it is missing
                        with wave.open(str(path)) as f:
                            pcm = f.readframes(f.getnframes())
                    else:
                        pcm = await synthesize(ws, sent, model, language)
                        write_wav(path, pcm)
                    shutil.copy(path, out / "blind" / group / f"{number:02d}.wav")
                    key[f"{group}/{number:02d}"] = name
                    index.append(f"- **{name}** ({model}, {len(pcm) / 2 / SAMPLE_RATE:.1f}s): `{' | '.join(sent)}`")
                    print(f"{group:12} {name:26} {len(pcm) / 2 / SAMPLE_RATE:5.1f}s")
    (out / "index.md").write_text("\n".join(index) + "\n")
    (out / "blind" / "key.json").write_text(json.dumps(key, indent=2))
    print(f"-> {out}")


if __name__ == "__main__":
    asyncio.run(main())
