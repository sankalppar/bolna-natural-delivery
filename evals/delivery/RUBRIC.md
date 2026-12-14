# Delivery labelling rubric (DRAFT, for review)

How a careful human collections agent would voice the *next reply*, given the call so far. Kept deliberately broad:
the LLM decides, and we only add rules where the eval shows it going wrong.

The label describes **how the reply should be voiced**, not the caller's emotion and not the reply's words.

## Labels

| Label | Roughly when | Examples |
|---|---|---|
| *(none)* | Most turns. When in doubt, no label. | Confirming details, reading the dues, "can't pay this week" with no reason, a disputed amount (that's discussing specifics) |
| `[empathetic]` | The caller is going through something hard, or bad news lands on someone who is | Lost job, illness, a death in the family, "this month has been really hard" |
| `[calm]` | The caller is annoyed with the call or the company, or the reply gives bad news | "Third call this week", "stop calling me"; a waiver isn't possible, the card is blocked |
| `[brisk]` | The caller is short of time | "I'm driving", "make it quick", "just tell me the amount" |
| `[slow]` | The caller didn't understand | "What?", "kya? phir se boliye", "I didn't get the amount" |
| `[pleased]` | Good news, from either side | Payment received, EMI conversion done, "I got a new job, I can pay now" |
| `[pause]` | Anywhere a person would let something land | Before an important value, after bad news, between an acknowledgement and an ask |

The words go with the label: short answers when brisk, simpler rephrasing (not repetition) when the caller didn't
understand, saying what happens next after bad news.

## Repeated confusion

A person slows down a little, then more and rephrases, and after three or four tries checks the line ("am I
audible?") instead of repeating. The LLM can't give a speed, so the two halves split:
- **Pace:** the pipeline slows each consecutive `[slow]` reply a step further, up to a floor, and resets when a reply
  isn't `[slow]`.
- **Words:** the LLM rephrases more simply each time, and after a few tries checks whether the caller can hear.

## Scoring

Each eval case lists the labels that are **acceptable**, not one right answer:
- Clear cases accept one label ("I lost my job last month" → `[empathetic]`).
- Cases where two readings are fair accept both ("stop calling me, I lost my job" → `[empathetic]` or `[calm]`).
- Routine turns accept only *(none)*. A label there is the false positive the brief warns about ("most replies should
  still sound the way they do today"), and it gets the strictest gate.

`[pause]` is not scored for position; the audio eval and listening judge whether pauses help.
