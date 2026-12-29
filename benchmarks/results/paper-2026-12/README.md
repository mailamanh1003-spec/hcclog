# Measurements of version 3.1.0 (December 2026)

The article and the README of the repository take every measured value from these files. `benchmarks/README.md`
describes the content of each file and the protocol; this page says how this campaign ran.

## What is final and what is provisional

- **Final:** sizes, compression ratios, restored exactly or not, entropies, predictor hits. They do not depend on
  the machine, only on the versions in `env.json`. There are three exceptions. LogReducer and LogShrink train on random
  samples of the log, and their sizes hold for the three seeds that are recorded. The archives of Denum contain the times
  of its files, and their size differs a little from run to run.
- **Provisional:** every time and every memory figure (`"provisional": true` in `env.json`). They were measured on
  a virtual machine with four cores of an Intel Core i7-13650HX and 8 GB of memory, on which up to three
  measurements ran side by side, each on a core of its own (`"parallel_queues": 3`). They are to be replaced by a
  campaign on a machine that runs nothing else (see "Final times" in `benchmarks/README.md`).

With 8 GB of memory two processes that work on the 3.5 GB log cannot both keep it in the file cache, and wall-clock
times then include reading it from the disk. Configurations that had suffered from this were measured again with
no other measurement running, in the last pass every one-thread configuration of which a compression of more than
30 s had waited for more than a third of its time; the earlier lines were replaced. DS-5 is larger than the memory
and is always read from the disk. Two rows of the ablation on DS-1 need more memory than the machine can give them
next to the file cache; their times have the same defect and the article marks them. The row "all encoders as in v2.0"
of the ablation was not measured on DS-1; the article does not use it.

## Which scripts

The campaign ran with copies of the scripts taken on 27 December 2026, before they were committed; `env.json` holds
the SHA-256 of nine of them, but not those of `logtools.py`, `fidelity.py`, and `field_stats.py`. `logtools.py` was
changed during the campaign: the first row of LogReducer in `logtools_ds1_kaggle.jsonl` calls "other change" what
the later ones call "beginning of the line lost". Since 28 December it does not quote the lines of DS-1 that a tool
changed but only gives their numbers, and the rows from before were shortened accordingly. Two e-mail addresses in
quoted lines of DS-2 and DS-3 were shortened as well. In the committed versions
of `ablation.py`, `bench.py`, `codec.py`, `scaling.py`, `sevenzip.py`, and `summarize.py` the handling of
interrupted campaigns, messages, and comments are different. The code that runs a tool, takes its time and memory,
and compares the restored file is the same. `hcclog.py` was the one of commit `3c345b9` (SHA-256
`f992eb46c6ed7d90aafaa0d846657527689b2b579dd9dbff343adc2822a8665f`) for everything that treats a log in one piece.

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

## Measurements added at the end

Further measurements were added after the campaign, on 27 and 28 December 2026, on the same machine and by the same
protocol. `env.json` holds the SHA-256 of their scripts in the last entry of `runs`. `logtools.py` is listed there as
published; the rows of LogShrink, LogLite, and Denum were measured with the version before its change for DS-1 (SHA-256
`32081fed696a60bd706001e4a56fe351e9b1f29a91901da9d320c4e3838e0cfb`).

- **zpaq 7.15** (`zpaqcli.py`): the rows with the codec `zpaq`, behind the others in the sweep files. On DS-1, DS-3, and
  DS-4 every setting that takes longer than 120 s ran once. Up to three other measurements ran at the same time and took
  memory bandwidth and file cache, so the processor time (`comp_cpu_s`, `decomp_cpu_s`) says more about the cost of zpaq
  than the wall-clock time; the article gives the former for DS-1. With two threads (`mt2`) zpaq 7.15 has up to three
  blocks in memory at once. The size of the archive does not depend on the number of threads.
- **zpaq on DS-5** (`zpaq_deposit.py`): not a run. The log is published inside an archive that zpaq made with its
  method 5 and blocks of 64 MiB. `zpaq_deposit_ds5.json` holds what the file for July 2018 takes up in it: the 184
  blocks that hold nothing else, and its share of the index. The script compared the SHA-1 of each of the 230,090
  fragments in the archive with the log, and all of them agree.
- **zpaq with a composed model**: `exploration/zpaq_tokens.jsonl`, the model of method 5 and four contexts of whole tokens, on
  the four logs up to 205 MB. The model was found by about twenty trials on DS-2; it is not a setting of the program, and
  the table of ratios in the article leaves it out.
- **LogShrink, LogLite, and Denum** (`newer_tools.py`): `logtools_<log>_newer.jsonl` for the four logs up to 205 MB.
  The commit of each tool, the compilers, and the libraries are in the `meta` line in front of its rows. Every setting
  ran three times, except those of LogShrink, which ran once for each of three training samples. LogLite has one
  thread, and the threads of Denum, one per block, were kept on one core. LogShrink works on one block at a time, but
  7-Zip, with which it packs the block, may use a second thread; the same holds for LogReducer. A restored log that is
  not the same is described in `diff_classes`. `exploration/denum_ip.jsonl` holds Denum with an entry like those that
  its authors wrote for other logs, with a single tag for all IP addresses, from which no log can be restored: the
  addresses come back without their dots, and for DS-4 the decompressor ends with an error (`unrestorable`).
  `exploration/logshrink_published.jsonl` holds LogShrink with the decompressor as it is in its repository, which
  restores none of the four logs exactly, `exploration/logshrink_seeds.jsonl` seven further training samples on DS-2
  and FP, `exploration/loglite_alone.jsonl` LogLite without the compressor behind it, and
  `exploration/loglite_search.jsonl` the search for the window and the threshold of LogLite.
- **Prediction against merging** (`merge_probe.py`): the three `merge_probe*.json` were made again with merged columns that
  hold the same fields as the predictors use, with a form of the merged columns that stores no number for a new value
  ("references"), which replaces the earlier index form, and on DS-2 and FP also under 60 random orders of the columns.
  `exploration/merge_probe_xz.json` is the same comparison with xz at preset 6 in place of Zstandard at level 10
  (`merge_backends.py`), on the four logs up to 205 MB.
- **zpaq behind the transform** (`payload_backends.py`): `payload_backends_zpaq.json`, the serialized columns of HCCLog
  compressed with zpaq on the four logs up to 205 MB.
- **How often a line resembles an earlier one** (`similar_lines.py`): `similar_lines.json`, for the same four logs and for
  the example log in the repository of LogLite, for which its article gives the value that the script should find
  (`loglite_example`: 95.1% with a window of 8 lines in both).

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
