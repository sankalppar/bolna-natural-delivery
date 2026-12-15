# Natural delivery: notes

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
  over 400 ms (0.40 s), though all three were close. In a call the pause should vary a little, so it doesn't sound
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
  groups ending in full stops, at normal pace. One break tag per number, so Cartesia's warning about many breaks in a
  row doesn't apply.
- Unrelated to delivery: in Hinglish, with the dues as data, the agent gave the due date as "seventeenth सितम्बर
  twenty twenty five", copying the template example's month and year instead of using the call's date.

## Future work

- **Infer the caller's kind of Hinglish, not just "Hinglish".** An urban caller's Hinglish is often mostly English;
  for many rural callers only a few obvious words are English ("bill", "payment"). The Monica prompt and Bolna's
  language note give one fixed mix, the prompt's sample lines. The reply could follow the caller's own ratio of
  English to Hindi words instead.
