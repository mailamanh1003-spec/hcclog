# Measurements of version 3.1.0 (December 2026)

The article and the README of the repository take every measured value from these files. `benchmarks/README.md`
describes the content of each file and the protocol; this page says how this campaign ran.

## What is final and what is provisional

- **Final:** sizes, compression ratios, restored exactly or not, entropies, predictor hits. They do not depend on
  the machine, only on the versions in `env.json`. LogReducer draws a random sample of the log, so its sizes hold
  for the three seeds that are recorded.
- **Provisional:** every time and every memory figure (`"provisional": true` in `env.json`). They were measured on
  a virtual machine with four cores of an Intel Core i7-13650HX and 8 GB of memory, on which up to three
  measurements ran side by side, each on a core of its own (`"parallel_queues": 3`). They are to be replaced by a
  campaign on a machine that runs nothing else (see "Final times" in `benchmarks/README.md`).

With 8 GB of memory two processes that work on the 3.5 GB log cannot both keep it in the file cache, and wall-clock
times then include reading it from the disk. Configurations that had suffered from this were measured again with
no other measurement running, in the last pass every one-thread configuration of which a compression of more than
30 s had waited for more than a third of its time; the earlier lines were replaced. DS-5 is larger than the memory
and is always read from the disk. Two rows of the ablation on DS-1 need more memory than the machine can give them
next to the file cache; their times have the same defect and the article marks them.

## Which scripts

The campaign ran with copies of the scripts taken on 27 December 2026, before they were committed; `env.json` holds
their SHA-256. In the committed versions of `ablation.py`, `bench.py`, `codec.py`, `scaling.py`, `sevenzip.py`, and
`summarize.py` the handling of interrupted campaigns, messages, and comments are different. The code that runs a
tool, takes its time and memory, and compares the restored file is the same. `hcclog.py` was the one of commit
`3c345b9` (SHA-256 `f992eb46c6ed7d90aafaa0d846657527689b2b579dd9dbff343adc2822a8665f`) for everything that treats a log
in one piece.

A review of the code at the end of the campaign led to the corrections listed under "Fixed" in `CHANGELOG.md`. They
concern times and time zones that do not exist, inputs that change while they are read, unfinished files, processes
that are killed, and missing pieces. The corrected version has the SHA-256
`6d6c55d078fc32f0950fded849f6587bc50c398f4457bd0553a7a6efedf31d78`. In one piece it writes the same archives, byte for
byte (compared on DS-1 to DS-4 and FP with the default settings, on the four smaller logs also with the xz back-end).
The sizes of its archives in pieces differ from the earlier ones by up to 0.01%, because the pieces are now numbered.
All configurations in pieces were therefore measured again with it: `cli/c...`, `zstd:19/c...` and `xz:6/c...` in
`sweep_ds1_kaggle.jsonl` and `sweep_ds5_sis_jul18.jsonl`, and `scaling_ds1_kaggle_c256j4.json`. The HCCLog columns of
`fidelity.json` were repeated with it and gave the same outcomes. A second review after these measurements led to the
last corrections; they concern what happens after an error, an output to a redirected `/dev/stdout`, and bytes behind
the xz stream of a member. The published version writes the same archives, byte for byte (compared on DS-1 in pieces
of 256 MiB and on DS-2, FP, DS-3, and DS-4 in one piece and in pieces), and the HCCLog columns of the fidelity test
gave the same outcomes once more.

## Runs outside the protocol

`exploration/logreducer_settings.jsonl` holds runs of LogReducer with other settings than the default: header lengths,
sampling rates, and numbers of blocks per worker process. The runs with `TLN` in `param` asked for the mining of
arithmetic relations (`-TL N`); each of them stopped during the training, because code that the option needs is not in
the repository of LogReducer: `findrule.py` calls `util.genCall`, which is not defined, and `util.py` uses `time`
without importing it. On DS-1 the training with a sampling rate of 0.1 had not finished after 29 minutes and was
stopped; a rate of 0.01 was run instead. The runs are not part of the protocol, and the article uses only their sizes:
"smallest archive obtained" in its table of ratios is the smallest one among these runs, the three training samples
with default settings, and the runs with one block per process (`best/F1/seed1` in `logtools_*.jsonl`).

`exploration/memory_v300.json` holds the three runs of version 3.0.0 on DS-1 from which the changelog takes the memory
of that version.
