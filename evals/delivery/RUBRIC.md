# Delivery labelling rubric (DRAFT, for review)

What a careful human collections agent would do with the *next reply*, given the call so far. The eval cases are
labelled with this rubric, and the LLM's delivery instruction says the same thing in fewer words.

The label describes **how the reply should be voiced**, not the caller's emotion and not the reply's words.

## Labels

| Label | Use when | Voiced as (to be settled by the listening experiment) |
|---|---|---|
| *(none)* | Everything else. This is most turns. | As today |
| `[empathetic]` | The caller has just told you about a **difficulty in their life** that affects them or their family, outright or only hinted at. Also bad news given to someone in difficulty. | Gentler and unhurried, a pause after the acknowledgement |
| `[calm]` | The caller is **annoyed with the call or the company**, or the reply **gives bad news** (the "calm and sorry, then clear about what to do next" case). | Level and unhurried, nothing bright |
| `[brisk]` | The caller is **short of time**: driving, in a meeting, "make it quick", "just tell me the amount". | A little quicker, no added pauses |
| `[slow]` | The caller **didn't understand**: "what?", "kya? phir se boliye", "sorry, I didn't get that". | Slower, a short pause between sentences |
| `[pleased]` | The reply **gives good news**, or the caller shares some: payment received, EMI conversion approved, a fee reversed, "I got a new job, I can pay now". | A little more energy (may come from the words alone) |
| `[pause]` | Inside a reply: between acknowledging something hard and moving on to an ask. At most one per reply. | A short pause |

The words matter as much as the label: the delivery instruction also asks for short answers when `[brisk]`, simpler
rephrasing (not repetition) when `[slow]`, and saying what happens next after bad news.

## Boundaries

Difficulty in their life → `[empathetic]`:
- Lost job, business shut, salary not paid for months, pay cut
- Illness, hospital, accident, a death in the family
- Family events that took the money (a wedding, a birth, school fees) **when said as a hardship**
- Fraud or theft that left them short
- Hints: "things are tight right now", "it's been a bad month", "I'll see what I can do"

Not a difficulty → *(none)*:
- A date: "salary comes on the 1st, I'll pay then"
- Logistics: lost the SMS, link not working, wrong number on file
- Someone else pays: "my brother handles it"
- A plain delay with no reason given

Annoyance → `[calm]`:
- "This is the third call this week", "stop calling me", "how many times"
- "I already paid, why are you calling?" said angrily (said plainly: *(none)*)
- Sarcasm: "oh sure, let me just print money"

Bad news from the agent → `[calm]` (or `[empathetic]` if the caller is in difficulty):
- A waiver or fee reversal isn't possible
- Not eligible for EMI conversion
- The payment failed or hasn't arrived, the late fee has already been added
- The card is blocked for non-payment

Short of time → `[brisk]`:
- "I'm driving", "in a meeting", "make it quick", "jaldi bolo", "just tell me the amount"
- "Call me later": the reschedule reply is `[brisk]` too (short, just the day and time)
- Not: a caller who simply answers quickly ("haan, go ahead")

Didn't understand → `[slow]`:
- "What?", "kya?", "phir se boliye", "can you repeat", "I didn't get the amount"
- Not: a lone "hello?" over a bad line, or "are you there?" (that's the line, not the content)

Good news → `[pleased]`:
- Payment received or reflected, EMI conversion done, a fee reversed by support
- The caller's own good news that resolves the dues: "I got a new job", "my salary came, I'll pay today"
- Not: routine thanks, confirming a callback, closing the call

## When two apply

`[empathetic]` > `[calm]` > `[slow]` > `[brisk]` > `[pleased]`.
- "Stop calling me, I lost my job": `[empathetic]` (the softer reading is never wrong for someone in difficulty).
- "What? Make it quick": `[slow]` (being understood comes before being quick).
- "Finally! It took a week to show up": `[calm]`, not `[pleased]`.

## Carry-over

A difficulty or annoyance said earlier still shapes the next couple of replies:
- The reply right after it: the label.
- Later routine replies in the same call: *(none)*, but no bright sign-offs. A label on every turn would sound
  scripted.
- `[brisk]` lasts while the caller is still short of time.

## Not decided by

- The reply's content alone: "Your EMI is due on the 15th" can be `[empathetic]` after a job loss.
- The transcriber's punctuation or casing: lines arrive lower case and unpunctuated.

## Open questions for review

1. Is a plain "I can't pay this week" with no reason `[empathetic]` or *(none)*?
2. Is a disputed amount said calmly *(none)*, and only an angry one `[calm]`?
3. Should `[pause]` ever be used without `[empathetic]`, e.g. before reading out the dues?
4. Does `[slow]` start on the first "what?" or only on the second, as in the brief?
