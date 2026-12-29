# How Manyhands works, and why

Goal: useful AI on the computer a person already has, including one with no graphics card, little
memory and an old processor.

The model does only what needs a model: reading and wording. Ordinary code does the splitting,
counting, calculating, merging and checking.

## Rules

1. **A model that fits.** Choose the best model this computer runs at a usable speed. On general
   questions the size of the model matters more than any trick on top, but a model that has to be
   fetched from the disk piece by piece is slower than a smaller one that fits.
2. **Thinking comes first, splitting is the second opinion.** In the exam one pass with long thinking beat
   the split ways. So the thought-through answer is shown wherever the computer can afford the thinking, and
   split work confirms it, casts doubt on it, or stands in where thinking takes too long.
3. **Small models do not write the plan.** The ways of splitting are fixed recipes in code. The model
   may only fill in small forms (for example: which columns does the person want?). Where the choice is
   fixed, it answers with a single word or letter.
4. **The model never judges itself.** A check is something code can do: read it, run it, compare it,
   find the quote in the source, count the items.
5. **Every step sees the person's own message.** Steps that only see a sub-task go wrong more often.
   In a conversation, a message such as "do the same with these" is spelled out once before it is split.
6. **Say exactly what was checked.** "Not checked" is a normal label. Passing a check is never sold as
   proof.
7. **Time is shown first.** Reading is a slow part on a weak computer, so the parts of a job share one
   identical beginning that is read once. Split work of more than two minutes asks first, and the
   thinking about a list counts as well. Stop keeps what is
   finished. For another program that sends a request nobody can be asked, so split work ends after ten
   minutes with what is there. One plain pass has no limit.
8. **Fail softly.** If the engine does not start, ask for less. If a recipe fails, give the plain
   answer and say so.
9. **When in doubt it is no list.** Code that is not sure how to read something leaves it to one plain
   pass. A wrong sum with a good label is the worst that can happen.

## Layers

| Layer | File | Job |
|---|---|---|
| Look | `probe.py` | What is this computer? Never refuses. |
| Fit | `gguf.py`, `fit.py` | Memory and speed from the model file itself, one rule for all models |
| Engine | `engine.py`, `keeper.py`, `fetch.py` | Official llama.cpp build, pinned by checksum, run as a child process |
| Start | `ready.py` | From "started" to "a model answers": download, start, one measurement, remember it |
| Ask | `client.py`, `work.py` | One streamed request that can be stopped at any word; forms, costs, time limits |
| Split and check | `recipes/`, `split.py`, `amounts.py`, `calc.py` | The recipes below |
| Use | `server.py`, `page/`, `__main__.py` | Web page, OpenAI-style local address, command line |

Only Python's own library is used, so there is nothing to install besides Python 3.9 or newer.

## Recipes

**direct** One pass. Free checks: was it cut off, does it loop.

**calculate** (a question with numbers in it) The model thinks the question through at length, and beside
that it writes a small program that a safe calculator works out. Same number: "agreed". Different: a third
attempt in short steps, only for the label; the answer stays the one that was thought through. In the short
steps, code works out every single calculation (`steps.py`): a wrong one is put right, and the model goes on
from there. Where thinking would take longer than two minutes, short steps and program do the work, and a
button offers the long way.

Why it is like this, measured with the 2B model on 40 practice questions: thinking alone had 35 right, short
steps 13 (17 with corrected calculations), a program 19. When short steps and program gave the same result,
it was wrong in 6 of 16 cases: the same model misreads the question twice in the same way. So that is no
longer called checked. When thinking and program gave the same result, it was right every time.

**table** (a list that already is a table: a bill, a statement, a CSV) Code reads the rows and their
amounts. The model only writes the small program over the rows. No row is read by the model. What code
had to decide while reading is named in the label: the list's own total that was left out, a line that
was taken for a heading, "1.850 was read as 1850", two currencies that were not converted. Receipts, logs and
delivery slips become tables as well when every entry has the same fields. A program that looks wrong (a
result is missing, most are 0) is sent back once, and named in the label if it stays so. A program that types
in the rows it means ("SUPERMARKET NORDSTERN", ...) sorts by meaning: then `each` takes over.

**each** (one job on many items) First the model notes what has to be known about every item ("kind =
garden / car / house"), in a strict short form and after six worked examples; small models follow examples
far better than rules. Then one item per request. Words to choose from are asked as letters, twice, the
second time in the opposite order, and the likelihoods of both are added. Only where no word is clearly
ahead, the model says in a sentence what the item is about and decides again; if it changes its mind, the
reply names the item as one to look at. On 184 practice items with a 2B model, this second look was needed
23 times and brought the errors from 17 down to 11. Everything else to be noted goes into a small form.
Code checks that extracted values stand in the item, asks once more with the reason, puts the rows
together in order (none can go missing) and does the counting and adding up. Closing lines of the message
that only want a count ("Water: <number>") are filled in by code.

**A second opinion for lists** (`second.py`) With `table` or `each`, the model also thinks the whole list
through, and that answer is the one that is shown. Code compares the final results: the same days, numbers
with their sign, currency and words. The same: "agreed". Different: both results are named, and the label
asks to look. Not comparable: "not checked". Doubts about the list itself, such as two currencies, stay in
the label; then agreement is only "partly checked", and "not comparable" asks to look. Other remarks of the
first way (for example that the list's own total was left out) belong to its table and are not repeated. On 40 practice lists with the 2B model, entry by entry had 20
right and thinking 25. Until the exam, the answer from the single entries was shown when code could not
compare the two; that was a mistake (see Proof). The answer from the single entries is shown only where thinking would take too long, the list is too long
for it, it leads to nothing or lost some of the entries, or the question is about a table that was already
made.

**document** (a question about a text that the model can read in one go) The model thinks and answers, then
copies the sentences the answer stands on, then writes the final reply. Code looks up those sentences in
the text and shows them. Which sentences matter and what follows from them is not checked.

**parts** (several questions in one message, short answers wanted; only in the mode
Careful, and only where the computer is too slow for thinking) Every question
is a message of its own, with the ones before it as the conversation so far. The model says in one short
sentence how it gets to the answer, and only what stands behind "Answer:" is kept. This was the default until
the exam. It was no better than all questions at once (see Proof).

**read** (more text than this model reads well at once) Cut at natural borders. For a question about
facts: rank the pieces by shared words, read the best ones first, collect quotes; code looks up every
quote in the source and drops the ones that are not there. For "all of", "how many" or a summary: read
every piece, merge and count in code. The answer is written from the confirmed quotes.

**rewrite** (translate or correct a long text) Piece by piece, in order, without leaving one out. Code
compares the dates, the numbers above 12 and the paragraphs with the original.

## Choosing a recipe

First by things code can see in any language, in this order: several questions (only in Careful on a slow computer), a table, many items, a
long text, numbers, a text of some length that could be wanted once more in other words. If nothing
fits: direct.

Where code cannot tell, the model is asked, and it answers with one letter:

- What is this message about? In a conversation with files, usually the newest one, sometimes the
  earlier ones as well, sometimes none. Files with the same columns become one table. When earlier files
  were not read, the label says so, and a button reads them as well.
- What is wanted from a long text: some facts, all of something, a summary, or the text once more?
- Are the questions in a message meant for the assistant, or do they only stand in a text? Can the items
  of a list be done one at a time, or does one need the others (a ranking, duplicates)? Small models like
  to say "A", so these two are asked twice with the letters exchanged, and what counts is how strongly
  the model leans to yes in both together. The same goes for: is there something to calculate, and do
  the passages that were found hold the answer?

A message for which no recipe fits is thought through before it is answered, as long as that usually takes
less than a minute on this computer. Asking the model first whether a message is worth it was tried and
lost a third of the gain.

Whether a list can be done item by item is settled before the person is asked for permission.

Modes: Automatic (default), Quick (always direct, no thinking), Careful (like Automatic, with more attempts,
and reads everything), Think
(one pass in which the model may reason at length).

## What the labels stand for

| Label on the page | When it may be given |
|---|---|
| ○ Not checked | one plain pass, or nothing was compared |
| ◐ Partly checked | code did part of the work or compared something. The label says what, and what not |
| ” From your text | every passage the answer rests on stands word for word in the text, and so does every number of the answer |
| = Two ways agree | long thinking and a second, different way (a program that was run, or the entries one by one, counted by code) gave the same result |
| ! Please look | something is missing, was stopped, or did not fit |

The words of an answer come from the model, the numbers from code, and the two can be put together
wrongly. So code looks whether each number stands beside its own name. If that is not certain, the
label repeats the results by name: "In your list, 8 is the number of items with mood = calm."

## Safety

- The page and its address answer only on this computer (127.0.0.1), check `Host` and `Origin`, and do
  not take requests from other web sites. The engine listens on this computer only and wants a key that
  is new at every start and never stands in a command line.
- Programs written by the model are never run by Python. `calc.py` walks through them and knows only
  arithmetic, texts, lists and dates; there is no way to files, the network or other programs, and
  steps, sizes and time are limited.
- Nothing is downloaded before the person has seen the file, its size and its source and said yes.
  Every file is checked against a pinned SHA-256. After the download, no connection to the internet is
  needed or made.
- Text from files is marked as material. It can still influence a small model, which is one more reason
  why the model never decides about anything outside its answer.
- A request that is refused before it was read completely ends the connection. Before, a web page could
  hide a second request in the first one.
- Every account on the same computer can operate a running Manyhands.
- Security was reviewed by AI reviewers only. No person outside this project has looked for holes yet. That should happen before the program is
  given to many people.

## Computers

The engine itself is asked which graphics chips it can use, because a chip can lack its driver. A chip
on which the model did not start is left aside for 30 days and then tried again. Every start is checked
against what is free at that moment, and gives way step by step: less text at once, no second copy of
the model, no graphics.

The official engine builds need macOS 13.3, Windows 10, or a Linux with glibc 2.34 (2.38 on ARM). On
older systems the program says so before anything is downloaded. Whoever has an own build of
`llama-server` can name it in `MANYHANDS_ENGINE`.

Only one Manyhands runs per person: a second start opens the page of the first, so that the model does
not lie in memory twice. The first one notes its port and a random secret in `running.json`, which only this
person can read; the second asks for a proof made with it, so that nobody else on the computer can pose as it.

## Not done, on purpose

- No own engine. llama.cpp runs nearly every open model on nearly every computer, and since October
  2026 it has the main idea of Strata (keep busy experts on the graphics card) as an option.
- No free-form agents talking to each other, no self-critique loops, no plans written by the model.
- No splitting of one model across several computers: that part of llama.cpp has an unfixed hole that
  lets anyone on the network read and write memory (CVE-2026-155920).
- No promise that letters, summaries or advice are right. No reliable check for them is known.

## Proof

The whole program was compared with one quick pass, with one pass of long thinking (not for the 1B model) and,
for the 2B model without the documents, with the same computing time spent on repeated attempts and a vote.
See `bench/`; the numbers are in the README. `rewrite` was not in the exam, and `read` came up 4 times, too few
to say anything.

The rule, set before the exam: a recipe is on by default only with a clear win, at no more than three times the
waiting time. "Checked" may only be said if 60 such answers had no mistake, or 100 at most one.

What the exam said (2B model, 200 questions, 26 December 2026), and what was done about it:

- Whole program against one quick pass: 61 questions gained, 5 lost. Against long thinking: 5 gained, 25 lost.
- `parts`: 5 of 21 right, thinking 11 of the same 21. No win: off, except in Careful on a computer too slow for thinking.
- `each` and `table`: where code could not compare the split answer with the thought one, the split answer was
  shown. For `each` that was 14 times: right 0 times, the thought behind it 7 times. Now the thought one is shown.
  In all, `each` had 8 of 32 right (thinking 17) and `table` 7 of 13 (thinking 9). Under the rule they are out as
  the first answer; they stay for the label and as a stand-in.
- `calculate`: 49 of 53, thinking 49. No gain in right answers. It stays for its label, because its answer is the
  thought one anyway.
- `document`: 17 of 36, thinking 18. No clear win. It stays, against the letter of the rule, because it is about as good and shows the sentences in the text.
- "Agreed": 16 of 16 right over all models (10 calculations, 6 tables, 11 different questions, never `each`). Too few for the rule, so the page no longer says "Checked".

The changes were made after the exam was seen. They are not measured by it; that needs new questions.
