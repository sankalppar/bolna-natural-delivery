# Delivery labelling rubric (DRAFT, for review)

What a careful human collections agent would do with the *next reply*, given the call so far. The eval cases are
labelled with this rubric, and the LLM's delivery instruction says the same thing in fewer words.

The label describes **how the reply should be voiced**, not the caller's emotion and not the reply's words.

## Labels

| Label | Use when | Voiced as (to be settled by the listening experiment) |
|---|---|---|
| *(none)* | Everything else. This is most turns. | As today |
| `[empathetic]` | The caller has just told you about a **difficulty in their life** that affects them or their family, whether they say it outright or only hint at it. | Gentler and unhurried, a pause after the acknowledgement |
| `[calm]` | The caller is **annoyed with the call or the company**: repeated calls, feeling chased, a disputed charge said angrily, sarcasm. | Level and unhurried, nothing bright |
| `[pause]` | Inside a reply: between acknowledging something hard and moving on to an ask. At most one per reply. | A short pause |

## Boundaries (the cases that decide the rubric)

Difficulty in their life → `[empathetic]`:
- Lost job, business shut, salary not paid for months, pay cut
- Illness, hospital, accident, a death in the family
- Family events that took the money (a wedding, a birth, school fees) **when said as a hardship**
- Fraud or theft that left them short
- Hints: "things are tight right now", "it's been a bad month", "I'll see what I can do"

Not a difficulty → *(none)*:
- A date: "salary comes on the 1st, I'll pay then"
- Logistics: lost the SMS, link not working, payment not reflected yet, wrong number on file
- Busy: driving, in a meeting, call later
- Someone else pays: "my brother handles it"
- A plain refusal or delay with no reason given

Annoyance → `[calm]`, not `[empathetic]`:
- "This is the third call this week", "stop calling me", "how many times"
- "I already paid, why are you calling?" said angrily (said plainly: no label)
- Sarcasm: "oh sure, let me just print money"

Both → `[empathetic]` wins: "stop calling me, I lost my job" (the softer reading is never wrong for someone in
difficulty; the flatter one can be).

## Carry-over

A difficulty said earlier still shapes the next couple of replies:
- The reply right after the disclosure: `[empathetic]`.
- Later routine replies in the same call (confirming a date, sending a link): *(none)*, but no bright sign-offs.
  The words already carry it; a label on every turn would sound scripted.

## What the label is not

- Not about the reply's content: "Your EMI is due on the 15th" can be `[empathetic]` if it follows a job loss.
- Not for good news, urgency or briskness: out of scope for the two moments picked (the brief's other moments
  would add labels such as `[brisk]` or `[pleased]`).
- Not decided by the transcriber's punctuation or casing: lines arrive lower case and unpunctuated.

## Open questions for review

1. Should a plain "I can't pay this week" with no reason be `[empathetic]` or *(none)*?
2. Is a disputed amount said calmly *(none)*, and only said angrily `[calm]`?
3. Should `[pause]` ever be used without `[empathetic]`, e.g. before reading out the dues?
