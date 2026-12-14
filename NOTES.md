# Natural delivery: notes

## Findings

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
