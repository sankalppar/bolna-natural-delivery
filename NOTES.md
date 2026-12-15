# Natural delivery: notes

Bolna's agents say every reply the same way. Two moments where that sounds wrong, fixed inside the real pipeline
(TaskManager -> Cartesia synthesizer), behind a per-voice flag (`natural_delivery` on the Cartesia config):

1. **Hardship.** A caller says they lost their job; the agent answers in today's even, quick voice. Now the LLM can
   open the reply with `[empathetic]`: the reply is a little slower (0.93) and softer (volume 0.7), with a short
   pause where the LLM writes `[pause]`.
2. **Figures.** "₹1,24,500" is read "rupees one, twenty-four thousand five hundred" (the lakh is lost) and an account
   number is rattled off. Now amounts reach the voice in Indian-system words ("one lakh twenty-four thousand five
   hundred rupees") and a reference gets a 400 ms pause, then short groups read slower ("B C C. 9 2 0. 4 7 8. 1 5."
   at 0.85).

The LLM judges *what kind of moment* it is (labels); the pipeline decides *how that sounds* (speeds, volumes, pauses,
how a figure is said). Labels for the other moments ride on the same path: `[calm]` (annoyed caller or bad news),
`[brisk]` (caller in a hurry), `[slow]` (caller didn't understand; each `[slow]` reply in a row a step slower).

## Test

    .venv/bin/pytest tests/test_delivery_text.py tests/test_delivery_call.py tests/test_web_output_handler_duration.py -q

The whole suite passes too (`.venv/bin/pytest -q`: 4046 passed, 1 skipped).

**The tests fail without the change.** With `bolna/` checked out from before the change (the delivery module as a
stub, everything else the same), 17 of the 59 delivery tests fail, all on behaviour: the split reply reads its labels
out, "₹1,24," reaches the voice before its "500", and both interruption tests keep words the caller never heard. The
42 that still pass are guards (an agent without the flag is untouched, other voices get plain text, and so on). The
new web marks test fails without its one-line fix.

## How it works

`bolna/helpers/delivery.py` holds all of it; TaskManager and the Cartesia synthesizer call into it.

- **Labels are read as the LLM streams** (`TagExtractor`, in the TaskManager generation loop). Chunks split anywhere,
  so a possible label ("[empa") is held until it closes or can't be one; at most 24 characters, so a broken label
  can't stall the reply. Only exact labels are read; anything else is the LLM's text. The clean text goes on as
  before: to the synthesizer, the transcript and the history. The style travels beside it in the message's
  meta_info.
- **The synthesizer shapes the clean text** (`DeliveryShaper`, Cartesia only). It holds text only until its word is
  complete, so a figure split across chunks ("₹1,24," + "500") reaches the voice whole, and builds a plan of runs
  (text, speed, volume, pause before). `render()` turns the plan into Cartesia's `<speed>`, `<volume>` and `<break>`
  tags; any other voice gets the plain text.
- **History keeps only what was heard.** On a barge-in, Bolna estimates how much of the reply played from its audio
  marks. With delivery on, `heard_text()` makes that estimate on the plan rather than on characters: pauses hold no
  words, slower runs take longer, and a figure said as words maps back to the text the LLM wrote. The history never
  holds a label; the style is kept in a hidden key and put back only in the next LLM request, so the model sees how
  it labelled its earlier replies.
- **The first word is no later than today.** Nothing waits for a whole reply: labels are held at most 24 characters,
  words only to their end, figures at most 80 characters. Median first audio in the simulated calls: 1.82 s with
  delivery on, 1.93 s off.
- **The prompt.** `DELIVERY_PROMPT` (`bolna/prompts.py`) is added to the system prompt only for a conversation task
  with the flag on. It describes when each label fits from what the caller said, with a Hinglish pair showing the
  same script line needing a label after one caller and not another.

### What each constraint has as a test

| Constraint | Tests |
|---|---|
| Chunks split anywhere | `test_voice_text_is_the_same_however_the_reply_is_cut` (a labelled reply with a pause, an amount and an ID, cut at every point), `test_text_is_held_only_while_it_might_be_a_label_or_figure` |
| History keeps only what was heard | `test_interrupted_during_pause_keeps_only_heard_text`, `test_half_received_amount_is_dropped_on_interruption`, `test_mark_carries_its_reply_like_telephony` |
| Non-speech never spoken, tone never in transcripts | `test_labels_are_never_spoken`, `test_labels_stay_out_of_history_and_marks`, `test_hidden_style_reaches_only_the_next_llm_request`, `test_broken_label_goes_out_as_written_without_stalling` |
| First word no later than today | `test_first_piece_is_not_delayed` |
| Only for agents that ask | `test_only_an_agent_with_delivery_is_asked_for_labels`, `test_delivery_off_or_welcome_line_is_unchanged`, `test_only_cartesia_gets_tags`, `test_chat_and_fallback_voice_get_no_labels` |

## One interrupted turn

Simulated call `hardship_interrupted` (full output in `submission/interrupted_turn.md`). The caller says "Actually
I lost my job last month. I can't pay this week." and cuts in 2.7 s into the reply, during the pause, with "Sorry,
wait, my other phone is ringing."

| | |
|---|---|
| **LLM wrote** | `[empathetic] I understand, these things can happen. [pause] May I know by when you expect to be able to make the repayment so I can update your account accordingly?` |
| **Voice sent** | `<speed ratio="0.93"/><volume ratio="0.7"/>I understand, these things can happen. <break time="260ms"/>May I know by when you expect to be able to make the repayment so I can update your account accordingly?` |
| **History kept** (as the next LLM request sees it) | `[empathetic] I understand, these things can happen. May I know by when you expect to be able to` |
| **Transcript shows** | `I understand, these things can happen. May I know by when you expect to be able to` |

The labels never reach the voice or the transcript; the style comes back only as a label in the next LLM request.
History is trimmed at the barge-in Bolna detects (it stops the agent once it has transcribed a few words, about
1.5 s after the caller started), so it keeps the words the agent said over the caller. With delivery off, today's
character-proportion estimate trimmed the same reply to "...to be able to make the" (a separate run, so the
detection lands at a slightly different point).

## Audio

In `submission/audio/`, from the simulated calls (Bolna's real pipeline, Cartesia sonic-3.6, a scripted caller
voice). Each clip runs from the caller's line to the end of the agent's reply. "before" is delivery off (today's
Bolna), "after" delivery on. The two arms are separate LLM runs, so some of the difference is wording.

| Clip | Moment |
|---|---|
| `1-hardship-before.wav`, `1-hardship-after.wav` | "I lost my job last month": slower, softer, a short pause after the acknowledgement |
| `2a-account-number-before.wav`, `2a-account-number-after.wav` | the account number: a pause, then "B C C. 9 2 0. 4 7 8. 1 5." (before: read from `**BCC92047815**`) |
| `2b-amount-before.wav`, `2b-amount-after.wav` | the amount: "₹1,24,500" (the lakh is lost) vs "one lakh twenty-four thousand five hundred rupees" |
| `3-brisk-before.wav`, `3-brisk-after.wav` | "Yes, but quickly, I'm between meetings" through the dues: `[brisk]` on every reply, shorter replies where the template allows (6.3 s vs 7.4 s, 5.3 s vs 7.4 s); the pace barely changes, since sonic-3.6 gives little of the 1.2 |

## Evaluation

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

## Findings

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

## Bolna bugs found on the way

- **Web calls never trimmed history on a barge-in.** The default (websocket) output handler's marks lacked
  `turn_id` and `response_uid`, which telephony handlers set, so `sync_history` found no pending marks for the turn
  and kept the whole interrupted reply. Fixed in `bolna/output_handlers/default.py`, with a test.
- **The Monica template's Hindi lines are masculine for a female agent** ("मैं समझता हूँ", "समझ गया", "भेज सकता
  हूँ"), so the LLM copies them. Not changed (the template is the task's input); the delivery prompt's own Hindi
  examples carry no gendered first person so they don't add to it.
- With dues as data in Hinglish, the agent copied the template example's month and year instead of the call's date.

## Limits

- **Cartesia only.** Other voices get plain text (correct, just not shaped). The labels are provider-independent,
  so another voice needs only its own `render()`.
- **Voice control is guidance.** sonic-3.6 barely speeds up (1.2 gives ~1.05x) and slows down more than asked;
  per-reply pace varies ±10% on its own, so a 0.93 can't be confirmed on one reply.
- **History trims at the barge-in Bolna detects,** about 1.5 s after the caller starts talking, so words the agent
  said over the caller stay in history. Kept deliberately: history then matches what actually came out.
- **Hindi wording is the LLM's.** Delivery can't fix stiff or wrongly gendered Hindi; the prompt and template must.
- **Small evals.** One run per case at temperature 0.1, and a few simulated calls; blind listening by one person.

## Decisions and AI use

DECISIONS_AND_AI

## Future work

- **Infer the caller's kind of Hinglish, not just "Hinglish".** An urban caller's Hinglish is often mostly English;
  for many rural callers only a few obvious words are English ("bill", "payment"). The Monica prompt and Bolna's
  language note give one fixed mix, the prompt's sample lines. The reply could follow the caller's own ratio of
  English to Hindi words instead.
