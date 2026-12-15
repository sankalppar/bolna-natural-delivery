# Natural delivery: notes

Bolna's agents say every reply the same way. Fixed inside the real pipeline (TaskManager -> Cartesia), behind a
per-voice flag (`natural_delivery` on the Cartesia config). The LLM judges what kind of moment it is by opening its
reply with a label; the pipeline decides how that sounds.

1. **Hardship.** "I lost my job last month": today's reply comes out even and quick. With `[empathetic]` it is a
   little slower (0.93) and softer (volume 0.7), with a 250-350 ms pause where the LLM writes `[pause]`.
2. **Figures.** "₹1,24,500" is read "rupees one, twenty-four thousand five hundred" (the lakh is lost). Amounts now
   reach the voice in Indian-system words; an account number gets a 400 ms pause, then short groups read slower
   ("B C C. 9 2 0. 4 7 8. 1 5." at 0.85).
3. **Brisk.** A caller "between meetings": nothing in the reply's own words says to hurry, only the conversation
   does. `[brisk]` asks for plain, comma-free sentences; the voice is sent 1.2.

Also `[calm]` (0.95, volume 0.85) for an annoyed caller, and `[slow]` for "what?", a step slower each time in a row.

## Test

    .venv/bin/pytest tests/test_delivery_text.py tests/test_delivery_call.py tests/test_web_output_handler_duration.py -q

With `bolna/` reverted to before the change, 17 of the 59 delivery tests fail, all on behaviour: the split reply reads
its labels out, "₹1,24," reaches the voice before "500", both interruption tests keep words never heard. The other 42
are guards (no flag, other voices: unchanged). The full suite passes (4046).

## How each constraint holds

| Constraint | How | Tests |
|---|---|---|
| Chunks split anywhere | a possible label is held ≤24 chars; text only to the end of its word, figures ≤80 chars | `..._same_however_the_reply_is_cut` (every split point) |
| History only what was heard | barge-in estimate on the delivery plan: pauses hold no words, slow runs take longer | `..._during_pause_keeps_only_heard_text`, `..._half_received_amount_is_dropped...` |
| Non-speech never spoken | labels stripped before voice, transcript and history; a broken label is plain text | `test_labels_are_never_spoken`, `..._stay_out_of_history_and_marks` |
| First word no later | nothing waits for a whole reply | `test_first_piece_is_not_delayed`; median first audio 1.86 s on, 1.85 s off (8 calls) |

The style is kept in a hidden history key and shown to the LLM only as a label in its next request.

## One interrupted turn (`submission/interrupted_turn.md`)

Caller cuts in 2.7 s into the reply, during the pause.

- **LLM wrote:** `[empathetic] I understand, these things can happen. [pause] May I know by when you expect to be able to make the repayment so I can update your account accordingly?`
- **Voice sent:** `<speed ratio="0.93"/><volume ratio="0.7"/>I understand, these things can happen. <break time="260ms"/>May I know by when …accordingly?`
- **History kept:** `[empathetic] I understand, these things can happen. May I know by when you expect to be able to`
- **Transcript:** `I understand, these things can happen. May I know by when you expect to be able to`

History is trimmed where Bolna detects the barge-in (~1.5 s after the caller starts), so it keeps the words the agent
said over the caller: what actually came out of the speaker.

## Audio (`submission/audio/`, before = today, after = delivery on)

`1-hardship-*`, `2a-account-number-*`, `2b-amount-*`, `3-brisk-*`: simulated calls through Bolna's pipeline,
Cartesia sonic-3.6, a scripted caller voice. Separate LLM runs, so wording differs a little.

## Evaluation (details and how to run: `evals/README.md`)

- **LLM:** 83 English and Hinglish caller lines, final prompt, Haiku 4.5: 80/83 labels accepted, 0 broken.
- **Speech:** the voice follows pauses and slowing; it barely speeds up (sonic-3.6 gives ~5% of a 1.2, checked
  against API version and inline vs request config), so brisk is mostly the LLM's shorter sentences.
- **End to end:** no label spoken or kept in history in any simulated call; "lakh" heard only with delivery on.

Tried and left out: `[pleased]` (no audible difference, dropped); emotion tags (beta, English-only); repeated
"what?" and the Hinglish "thoda tight" line (today already handles them acceptably; the slowdown is weak).

## Bolna bugs found

- Web calls never trimmed history on a barge-in: the websocket output handler's marks lacked `turn_id`. Fixed, tested.
- The Monica template's Hindi lines are masculine for a female agent ("मैं समझता हूँ"); left as the task's input.

## Decisions and AI use

DECISIONS_AND_AI
