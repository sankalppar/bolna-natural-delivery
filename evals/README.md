# Natural delivery evals

Everything here supports `NOTES.md` at the repo root; none of it is part of the library or the unit tests.

## Setup

    pip install -e '.[dev]' && pip install -r evals/requirements.txt

Keys in `.env` (repo root): `CARTESIA_API_KEY` (the voice; caller lines are rendered once and cached in
`runs/cache/`), `DEEPGRAM_AUTH_TOKEN` (Bolna's transcriber and the judge), `ANTHROPIC_API_KEY`, and optionally
`EVAL_LLM_MODEL` (a LiteLLM id, default `anthropic/claude-haiku-4-5`; `openai/...` needs `OPENAI_API_KEY`).
Cartesia bills about one credit per character; each script prints its cost and asks before rendering. Outputs go to
`runs/` (git-ignored). On a Mac, prefix long runs with `caffeinate -i`: sleep stalls the simulated calls.

## Commands

| What | Command |
|---|---|
| LLM labels on 83 caller lines (no voice) | `python evals/delivery/label_eval.py --split all --tag v1` |
| Scripted calls through Bolna's pipeline, delivery off / on | `python evals/harness/sim_call.py --call hardship net_banking hurried hardship_interrupted --delivery off --tag before` (then `--delivery on --tag after`) |
| Judge the calls (LLM, speech, end to end) | `python evals/delivery/judge_calls.py runs/sim/before runs/sim/after` |
| The interrupted turn's four views | `python evals/delivery/interrupted_turn.py runs/sim/after/hardship_interrupted runs/sim/before/hardship_interrupted` |
| Talk to the agent yourself (mic and speakers; use headphones) | `python evals/harness/live_call.py --delivery on [--prompt figures]` |
| Listening rounds (blind clips) | `evals/delivery/hardship_experiment.py`, `figures_experiment.py`, `style_experiment.py`, `speed_probe.py` |

Scripted calls are in `evals/calls/debt_calls.yaml`; the caller lines with the label(s) a person would accept are in
`evals/delivery/cases.yaml` (rubric: `evals/delivery/RUBRIC.md`); the agent is Bolna's collections template,
`evals/agents/collections_monica.md`. A simulated call occasionally breaks when Deepgram drops the connection
(the fake phone sends no audio while the agent talks); rerun that call.

## The three layers

Three layers, so a bad-sounding reply can be traced to the LLM, the voice, or the pipeline:

- **LLM:** does it write the right label? `evals/delivery/label_eval.py` on 83 caller lines in English and
  Hinglish (`evals/delivery/cases.yaml`, rubric in `evals/delivery/RUBRIC.md`), each with the label(s) a person
  would accept. Final prompt, claude-haiku-4-5, temperature 0.1, one run each: **80/83 accepted**, routine lines
  left alone 36/36, a style when one was needed 27/30, no broken labels, every label in the first piece. Misses:
  a Hindi waiver request after a hardship got no label, one "what?" got no `[slow]`, one "just tell me the amount"
  got no `[brisk]`.
- **Speech:** does the voice do what it was told? `evals/delivery/judge_calls.py` transcribes each simulated call's
  replies (Deepgram) and measures pace (letters per voiced second) and silences from the audio. Pace is judged
  against the spread of unlabelled replies (0.87-1.07x), since one reply's pace varies that much on its own.
- **End to end:** simulated calls (`evals/harness/sim_call.py`, scripted caller lines in `evals/calls/debt_calls.yaml`
  spoken by a caller voice through Bolna's real pipeline over a fake websocket) with delivery off and on: no label
  spoken or kept in history, the moments landing.

Results of the simulated calls (runs before-v2/after-v2, before-v4/after-v4 and final):

- Hardship: `[empathetic]` with a pause; the same words with delivery off have 290 ms of silence after "these things
  can happen.", with it on 700 ms (final2; a 160 ms break in an earlier run added only ~150 ms and was hard to hear,
  so pauses are now 250-350 ms).
- Figures: "lakh" heard only with delivery on; the account number heard in order in both. With it on: a pause, then
  the groups slower, with 230-380 ms between them; the number takes 4.9 s, against 4.2 s at normal pace.
- Irritated caller: `[calm]`, measured 0.95x as asked.
- Hurried caller (`hurried`, final2): `[brisk]` on all three replies, which the voice can't infer from the reply's
  own words. Two replies came out shorter (6.3 s vs 7.4 s, 5.3 s vs 7.4 s); the template's dues line kept its length and its
  commas, and the pace stayed ~16 letters/s, so most of brisk is the LLM's brevity. First audio varies with the
  LLM from run to run (this pair: median 1.83 s off, 2.27 s on; an earlier off run 1.37 s); across all calls the two
  arms are level (1.85 s vs 1.86 s over eight calls), and the delivery block doesn't slow the LLM's first token
  (0.68 s with it, 0.71 s without, eight requests each). `busy` (a driving caller) gets no label: the template
  moves it straight to a reschedule.
- Repeated "what?" (`confused`): replies got simpler each time, but the LLM missed `[slow]` on the first "what?"
  and took "Hello? What?" as a greeting, so it never checked the line; and the voice did 0.89x for 0.92 but 0.96x
  for 0.88. Delivery off just repeated the same content.
- No label spoken or left in history in any call.

This is a handful of calls, so it shows where things break, not rates.

## Listening findings

### Moment 1: hardship (evals/delivery/hardship_experiment.py, runs v1 and v2)

Each clip was the caller's line ("Actually I lost my job last month. I can't pay this week." and a Hinglish
equivalent), a 0.6 s gap, then the reply on sonic-3.6, listened to blind:

- **The empathetic wording read faster than today's reply:** 4.42 words/s against 3.67 (Deepgram word timings).
  Short, warm sentences come out quick, which works against the moment.
- **A slightly slower pace for the whole reply (0.93) was preferred:** 3.99 words/s. Because the whole reply is
  slower, there is no sudden change mid-sentence, unlike slowing only a figure. On Cartesia this is the speed setting
  Bolna already sends with each message, so it needs no speed tag.
- **A pause after the acknowledgement helps if it's short:** 200 ms (measured 0.24 s) was preferred over none and
  over 400 ms (0.40 s), though all three were close. In a whole call a pause at the low end (160 ms) was hard to
  hear after a sentence end, so calls use 250-350 ms. In a call the pause should vary a little, so it doesn't sound
  mechanical. The variation is derived from the reply text rather than random, so the reply cache, keyed on what the
  voice is sent, still matches.
- **Hindi wording matters more than delivery.** A literal translation of "I'm really sorry to hear that" ("मुझे ये
  सुनकर सच में बहुत दुख हुआ") sounded too personal; "मैं आपकी परेशानी समझ सकती हूँ" sounded right, at the same
  pace and pause. In a call the LLM writes these words, following the template's own Hinglish lines.
- **Softer as well as slower (round 3, v3):** at 0.93 and a 200 ms pause, volume 0.7 was preferred over 0.85 and
  today's volume, in English and in Hindi alike; pace alone sounded wrong for the moment. The voice followed the
  volume tag (replies 1.3-4.5 dB quieter). Cartesia's emotion tags were not used: they are beta and English-only,
  and an emotion read from the sentence would miss a difficulty the caller only told us earlier, so `[empathetic]`
  sets the volume itself.
- The differences between the empathetic versions were small. Most of the change from today comes from the words;
  the delivery adds a calmer pace and a short beat after the acknowledgement.

### The other styles (evals/delivery/style_experiment.py, run v1)

Each style's reply, blind, at today's delivery and a few speed/volume candidates, in English and Hindi:

- **[calm]:** 0.95 with volume 0.85 was preferred (English), so calm is a little softer as well as slower.
- **[slow]:** 0.8 and 0.85 both sounded fine, so the steps stay 0.92 -> 0.88 -> 0.85.
- **[pleased] was dropped.** It had no speed or volume of its own, so the voice could not tell it from no label; in
  English the unchanged reply was preferred over louder or quicker ones. The words carry good news well enough.
- **[brisk]: speeding up is barely audible.** At 1.05 and 1.12 the replies were the same length as at 1.0, with or
  without commas; Cartesia treats the ratio as guidance and gives little above 1. What made the hurried reply sound
  wrong was the pauses at its commas and colon, so the prompt now asks for brisk replies in plain sentences without
  commas or asides. Brevity, not pace, is what [brisk] really changes: the comma-free reply at 1.0 was preferred
  over 1.05 and 1.12 in both languages. Since sonic-3.6 barely speeds up (below), [brisk] asks for 1.2 anyway: a
  little faster speech suits a hurried caller, and the voice gives a few percent of it.
- **Speeding up is Cartesia's, not ours (evals/delivery/speed_probe.py).** One sentence, voiced seconds, two renders
  each on sonic-3.6: a ratio of 1.2 gave about 1.04-1.08x and 1.4 about 1.07-1.08x, the same under Cartesia API
  versions 2024-06-10 (Bolna's) and 2025-04-16, and the same inline or as generation_config.speed; renders of one text
  vary by up to 0.2 s. Slowing follows closely (0.85 gave about 0.8x), and sonic-3 sped up more (1.2 gave 1.14x). So
  the value reaches the voice; sonic-3.6 caps speeding up at a few percent, which is why 1.05 and 1.12 sounded alike.


### Moment 2: amounts and account numbers (evals/delivery/figures_experiment.py, run v1)

The collections template with its dues coming in as data in digits (₹1,24,500, late fee ₹750, account BCC92047815),
listened to blind on Cartesia sonic-3.6:

- **Today's text gets the amount wrong.** sonic-3.6 reads "₹1,24,500" as "rupees one, twenty-four thousand five
  hundred": it doesn't know Indian comma grouping, so the lakh disappears and the caller hears a different amount.
  sonic-3 is no better.
- **Bolna's current workaround, the template's "speak numbers in English words" rule, only partly works.** In English
  the LLM converted the amount correctly but left the account number as written; in Hinglish it ignored the rule and
  kept "₹1,24,500" and "₹750" as digits.
- **The pipeline rule fixes it:** amounts in Indian-system words, account numbers in short groups.
- **Slowing the figure (speed 0.85) sounded too slow and abrupt,** so figures keep the normal pace.
- **For account numbers, a pause before the number mattered most** (run id-v1, four clips of the one sentence,
  written down while listening): it lets the caller get ready to write. With it, full stops between groups
  ("B C C. 9 2 0. 4 7 8. 1 5.") sounded slightly better than commas, and as good as slowing the whole sentence to
  0.92, which would have meant holding the sentence back until the number arrived. Chosen: a 400 ms pause, then
  groups ending in full stops. In the full call, at normal pace, the number then sounded rushed against today's
  letter-by-letter pauses, so the reference itself is now read at 0.85 (only the number: the pause before it makes
  the change of pace sound deliberate). One break tag per number, so Cartesia's warning about many breaks in a
  row doesn't apply.
- Unrelated to delivery: in Hinglish, with the dues as data, the agent gave the due date as "seventeenth सितम्बर
  twenty twenty five", copying the template example's month and year instead of using the call's date.
