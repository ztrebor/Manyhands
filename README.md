# Manyhands

Useful AI on the computer you already have. No graphics card needed, no account, and nothing you write
leaves your computer.

Other programs of this kind ask: *how do I get a huge model onto this computer?* Manyhands asks: *how
does a model that fits get the work right?* It gives the model time to think, does the same work a second
time in small steps where ordinary code counts, adds up and looks up, and tells you whether both agree.

## Start

| | |
|---|---|
| **Windows** | Double-click `Start Manyhands.bat`. If Python is missing, it offers to install it. |
| **Mac** | Double-click `Start Manyhands.command`. If macOS refuses the first time: System Settings, Privacy & Security, Open Anyway. |
| **Linux** | `sh start.sh` |

A page opens in your browser. It says what your computer is and which model suits it. Nothing is
downloaded before you have seen the file, its size and its source and said yes. After that you can
switch the internet off.

It needs macOS 13.3 or newer, Windows 10 or 11, or a Linux from about 2022 on (Ubuntu 22.04, Debian 12,
Fedora 35; on a Raspberry Pi the system of 2025, "Trixie"). If you closed the page, start the program
again: it opens the page that is still running.

## What it does with your question

| You ask | What happens |
|---|---|
| an ordinary question, a letter, an idea, several questions at once | The model thinks it through before it answers, if your computer can do that in about a minute. It is labelled **not checked**, because nobody can check that. |
| a calculation | The model thinks it through and also writes a small program. **Two ways agree** means both gave the same number. On a slow computer, and with the smallest model, short steps take the place of the thinking, and the best label is then **partly checked**. |
| something about a list, a bill, a statement, a table | The model thinks the whole list through. Besides that, code reads the rows, or the model answers one small question per entry, and code counts and adds up. If the results differ, the label says so. A computer that is too slow for the thinking, and a list that is too long for it, get only the second way. |
| something about a long document | The model thinks, then copies the sentences its answer rests on. Code looks them up in your text and shows them. A text that is too long to read at once is read part by part. |
| translate or correct a long text | Piece by piece, in order. Code compares the dates and all numbers above 12. |

Before work in many parts that takes longer than two minutes, it says how long and asks. Thinking about a single
question can also take a minute or two, without a question before it. **Stop** keeps what is
finished.

A good label is not a proof. Two ways can lead to the same mistake. The label always says what was
checked, so that you know where to look yourself.

## Which model for which computer

The program looks at your computer and chooses. Roughly:

| Computer | Model | Download | A quick answer |
|---|---|---|---|
| 4 GB laptop, Raspberry Pi 5, very old PC | MiniCPM5 1B (often wrong, see below) | 0.7 GB | 20 seconds to 2 minutes |
| 8 GB PC without usable graphics | MiniCPM5 2B | 1.6 GB | half a minute |
| 8 GB office PC, 16 GB laptop, Mac with 8 or 16 GB | Qwen3.5 4B | 2.7 GB | 10 to 40 seconds |
| 16 GB PC with a small graphics card, Mac with 24 GB | MiniCPM5 15B (sparse) | 9.1 GB | 5 to 20 seconds |
| 32 GB PC with a graphics card | Qwen4 35B (sparse) | 27.7 GB | 7 to 15 seconds |

These times are calculated, not measured, and they are for one quick answer. With thinking, count on about five
times as long. The first start measures your computer and then says what is
true for it. All five models are free, also for business use (Apache 2.0). You can also use a `.gguf`
model file of your own: `--model path/to/file.gguf`.

## Does splitting the work really help?

Not the way this project began. **Thinking longer helps most. Splitting on its own does not beat it.**

The exam: 200 questions that nobody used while the program was built. Only completely right answers count.

| 2B model | one quick answer | Manyhands as it was in the exam | only thinking longer |
|---|---|---|---|
| lists | 2 of 40 | 15 of 40 | 23 of 40 |
| sums | 16 of 40 | 36 of 40 | 36 of 40 |
| several questions at once | 5 of 25 | 7 of 25 | 13 of 25 |
| everyday questions | 13 of 30 | 23 of 30 | 23 of 30 |
| trick questions | 12 of 25 | 15 of 25 | 18 of 25 |
| long documents | 9 of 40 | 17 of 40 | 20 of 40 |
| **all** | **28.5%** | **56.5%** | **66.5%** |
| typical wait, calculated | 4 s | 25 s | 21 s |

Asking the same question many times and taking a vote did not help (49 instead of 48 of the 160 questions without documents).

| Other models | one quick answer | Manyhands as it was in the exam | only thinking longer |
|---|---|---|---|
| 1B, 160 questions, no documents | 17 right | 15 right | switched off: it did not help in practice |
| 4B, 50 questions, no documents | 34 right | 39 right | 46 right |
| 15B, 60 questions | 40 right | 50 right | 54 right |

What follows from it:

- **The program was changed after the exam.** The answer that was thought through is now the one you see.
  Splitting only confirms it or casts doubt on it. It stands in where a computer is too slow for the thinking,
  a list is too long, or the thinking lost some of the entries. Several questions at once are no longer split. The changed program has no
  exam result of its own, because these questions are used up. On the practice questions it did about as well
  as before: lists 26 of 40 (before 26), tricks 18 of 25 (17), several questions at once 12 of 25 (11).
- **Two ways that agree are a good sign.** Where thinking and splitting came to the same result, it was
  right all 16 times (10 calculations, 6 tables; 11 different questions). For lists read entry by entry it never
  came up. That is too few to call it "checked", so the label says only what happened.
- **The 1B model is hardly useful.** It runs on very weak computers, but gets about one question in ten right.
  It cannot make use of thinking, so the change does not reach it.

The questions were written by an AI that was not told how the program works, and marked by code. "Only thinking longer" was tried on
the 4B and 15B models after the first results were known. All of it ran on one Mac with an Apple chip, partly
on battery. The waits are calculated from the words read and written, as if one question ran alone; lists and
long documents take longer than the typical question. The replies are in `bench/results/final/`.

## What it cannot do

- Small models know less than the big ones in data centres and write simpler texts. Splitting the work
  does not change that.
- Long work on a weak computer takes minutes, not seconds.
- No pictures, no speech, no internet search. PDF files work on a Mac; on Windows and Linux only when the
  free program `pdftotext` is installed. Scanned pages cannot be read.
- The page is in English. You can ask in any language the model knows.
- Reloading the page ends the conversation.
- **No outside person has checked the security yet.** So far only AI reviewers have looked for holes.
- Used so far by a person only on one Mac with an Apple chip. On Windows and Linux (Intel/AMD and ARM)
  and on Macs with an Intel processor, all automatic tests pass, and the real engine starts, answers and stops
  with the smallest model. That was on GitHub's computers, without a graphics card, and nobody has looked at the
  page there yet.

## For other programs

While it runs, programs that can talk to an OpenAI-style server can use it:

```
address  http://127.0.0.1:7717/v1
model    manyhands            thinks first, and compares with a second way
         manyhands-quick      always one plain pass
         manyhands-careful    more attempts
key      anything
```

It answers only programs on this computer. That includes the other accounts on it: while Manyhands runs,
everybody who is logged in here can use it, start and stop models, and download or delete them. Your
conversations are not shown to them.

## In the terminal

```
sh start.sh look                                       what this computer is, and the models for it
sh start.sh ask "How much is 15% of 1250 lei?"
sh start.sh ask "How much is the deposit?" --file contract.docx
sh start.sh remove minicpm5-2b                         delete a downloaded model
```

On Windows write `"Start Manyhands.bat"` instead of `sh start.sh`.

Models and settings are kept in one folder: `~/Library/Application Support/Manyhands` on a Mac,
`%LOCALAPPDATA%\Manyhands` on Windows, `~/.local/share/manyhands` on Linux. To remove everything,
delete that folder and this one.

**Another disk for the models.** Models are large. To keep them on another disk, name a folder there in
`MANYHANDS_HOME` before the start. Many USB sticks and older external disks (FAT32) cannot hold a file
of more than 4.3 GB; format them as exFAT, or take a smaller model.

```
MANYHANDS_HOME="/Volumes/Big Disk/Manyhands" sh start.sh          Mac and Linux
setx MANYHANDS_HOME "E:\Manyhands"                               Windows, once; then start as usual
```

## For developers

- [docs/DESIGN.md](docs/DESIGN.md): how it works and why. The idea came from
  [Strata](https://github.com/Niko1221/Strata), which makes one very large model run on a small graphics card.
- `tools/check.sh` runs all tests, `tools/smoke.py` tries the real engine and a real model,
  `bench/run.py` measures whether a recipe earns its place, `tools/demo.py` shows the page with a made-up
  model.
- The engine is the official build of [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT licence),
  unchanged and pinned by checksum in `manyhands/engines.json`. The models are listed in
  `manyhands/models.json`, each with its publisher and licence.

## Licence

MIT, see [LICENSE](LICENSE). The engine and the models are not part of this project and have licences of
their own.
