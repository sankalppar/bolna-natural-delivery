# Take-Home Assignment - Natural-sounding Bolna

Currently the voice agent is given no cues about tone, pacing or pauses, which can make it sound robotic. Listening
to Cartesia Sonic-3.6, I found that the TTS model infers some tone from what is being said, but its context is
limited to the sentence in front of it, and the way it chose to speak was wrong at times. These are the three
moments I picked.

- **Empathy** (the main moment in the problem statement). The TTS gave "I'm sorry to hear that" some empathetic
  tone, but it can't infer pauses on its own, so there was no pause after it, and the volume and pace stayed the
  same as the rest of the reply. It also has no context about the hardship the reply answers. When the caller says
  something the agent should be empathetic about, the reply should be slower and softer, with a pause after the
  acknowledgement.
- **Figures.** The TTS fails on the Indian number system. "₹1,24,500" comes out as "rupees one, twenty-four
  thousand five hundred", so the lakh is lost. It also reads IDs very unnaturally, each letter in isolation with
  constant pauses. A person pauses before something important like an ID, so the listener can get ready to note it
  down, and then says it in small, even groups.
- **Brisk.** Once the caller says they're in a hurry, the rest of the call should be brisk. The TTS has no way of
  knowing this, and it matters across the whole call, not just one sentence.

## How it works

The LLM has the right context to decide the tone, so it opens its reply with a label, and the pipeline turns the
label into pace, volume and pauses for the TTS. Cartesia also has emotion tags, but they are in beta, work only for
English and don't work well with every voice, so I stuck to pace, volume and pauses. The settings come from blind
listening rounds I did myself, comparing a few candidates per style in English and Hindi.

| Label | When | Speed | Volume | Also |
|---|---|---|---|---|
| `[empathetic]` | something hard in the caller's life | 0.93 | 0.7 | `[pause]` after the acknowledgement, 250-350 ms |
| `[calm]` | caller annoyed, or bad news | 0.95 | 0.85 | |
| `[brisk]` | caller short of time | 1.2 | 1 | plain sentences without commas (prompt) |
| `[slow]` | caller didn't understand | 0.92, 0.88, 0.85 | 1 | a step slower for each one in a row |
| figures (no label) | any amount or ID | ID at 0.85 | 1 | amounts in Indian-system words, IDs after a 400 ms pause in groups of 3 |

It is behind a per-voice flag (`natural_delivery` on the Cartesia config), and without it nothing changes. Before
building anything, I wrote strict unit tests for the things the labels must never break, which are replies split
across chunks at any point, interruptions and the delay to the first audio. Labels are read as the LLM streams, and
a possible label is held for at most 24 characters, so a broken one can't stall the reply. They never reach the
voice, the transcript or the history. History keeps the style in a hidden key that the LLM sees only in its next
request. Text is held only until its word ends, so a figure split across chunks ("₹1,24," + "500") reaches the voice
whole. On a barge-in, what the caller heard is estimated on the delivery plan (a pause holds no words and slower
speech takes longer), and only that is kept. The interrupted turn's four views are in
`submission/interrupted_turn.md` and the audio is in `submission/audio/` (before is today's Bolna).

To run the tests, use
`.venv/bin/pytest tests/test_delivery_text.py tests/test_delivery_call.py tests/test_web_output_handler_duration.py -q`.
With `bolna/` reverted, 17 of the 59 delivery tests fail. The split reply reads its labels out, a half-received
amount is spoken, and interruptions keep words that were never heard. The rest are guards.

## What didn't work at first, and how I fixed it

1. **The LLM tagged any request for more time as needing empathy.** I added prompt examples showing when it's needed
   and when it isn't (the same script line after "I'll pay next week" and after "I can't even cover the household
   costs"), and built an eval set with neutral lines that sound like they might need a tone, so the LLM doesn't add
   one where it isn't wanted.
2. **Brisk sounded wrong with tags alone.** The replies stayed long-winded, and their commas made the TTS pause while
   it was meant to sound quick. People don't take such pauses when talking briskly. Since commas add fixed pauses in
   the TTS, the prompt now asks for brisk replies without commas.
3. **Indian figures have to be handled in the pipeline.** The template asks the LLM to write numbers in words, which
   worked only partly (in Hinglish it kept "₹1,24,500" as digits), and relying on an LLM not to change important
   figures is risky. The pipeline converts them in code.

## What still doesn't work, and what I would do

I tried `[slow]`, which slows the agent a step each time the caller says "what?". After a really long reply it
sounded unnatural, because people say "what?" the moment they can't follow, not at the end of a long reply. It still
works for short replies, where repeating the important part slowly helps. Slowing down solves only part of the
problem. The LLM also has to work out why the caller missed it. They may have missed one part, the language may need
simplifying, or there may be too much noise on their side. Each needs a different response, so the LLM should be
prompted to find the reason first, and detecting noise on the caller's line would help with the last case.

## How I used AI tools and checked the output

The most important thing was writing the key tests in advance and checking them carefully, so the AI coder couldn't
bypass the main requirements. I started with unit tests covering the main aspects of the solution, thinking about
corner cases that might be missed while coding. I then made a long-term plan and gave the agent one step at a time
rather than long instructions, so I could check each step's result. After each step I read the core code and asked
how specific corner cases were handled. For example, I asked how a figure split across chunks at a space or comma
is handled, and it is held until the figure is complete, so the voice never gets half an amount. I also asked what
happens if the LLM never closes a bracket. The first answer was that it waits for the next tag, but that could keep
holding the reply while waiting for chunks that never fix it, so I had it give up after a fixed number of characters
and send the text as it is. Most bugs, though, were caught by the unit tests, and running an interrupted call caught a Bolna bug where web calls never trimmed history on a barge-in (fixed,
with a test).

I also built an eval with both neutral and toned cases, to make sure no step made things worse, especially for the
neutral cases. The labels were curated by me, and prompt tuning was done on a dev split with a test split left
untouched. Speech was checked from the audio, with the words from Deepgram and the pauses and pace from the audio
itself, to confirm they matched the tags. Finally, I ran simulated and live calls with and without delivery, to
check it holds up in a call and not only on the examples we tested. Details and commands are in `evals/README.md`.

## Results

Labels were checked with Claude Haiku 4.5 at temperature 0.1 with the final prompt. A case passes if its label is
one I marked acceptable.

| Split | All | Neutral lines left alone | Either is fine | Tone when needed | Broken labels |
|---|---|---|---|---|---|
| dev (tuned on) | 41/42 | 17/17 | 10/10 | 14/15 (empathetic 6/6, calm 4/4, slow 3/4, brisk 1/1) | 0 |
| test (untouched) | 39/41 | 19/19 | 7/7 | 13/15 (empathetic 7/8, calm 2/2, brisk 2/3, slow 2/2) | 0 |

The test misses were a Hindi waiver request after a hardship that got no label, and "just tell me the amount" that
got no `[brisk]`.

The submitted moments in the simulated calls, with delivery off and on, are below.

| Moment | Off | On |
|---|---|---|
| Hardship | 290 ms of silence after "these things can happen." | `[empathetic]`, 700 ms there, slower and softer |
| Amount | "rupees one, twenty-four thousand five hundred", the lakh is missing | "one lakh twenty-four thousand five hundred rupees" |
| Account number | read letter by letter | a pause, then short groups read slower |
| Brisk | replies of 7.4 s, 18.6 s and 7.4 s | `[brisk]` on all three, replies of 6.3 s, 17.4 s and 5.3 s |

No label was spoken or left in history in any call, and the first audio was as quick as before (median 1.86 s with
delivery against 1.85 s without, over 8 calls).
