# Benchmarks

The scripts that produced every number of the article, and the measurements themselves
(`results/paper-2026-11/`).

## One command

```bash
bash benchmarks/run_all.sh
```

It creates a virtualenv with pinned library versions (zstandard 0.25.0, brotli 1.2.1, pyppmd 1.3.1), fetches
the datasets if they are missing, runs the test suite, and then runs every measurement, one step at a time.
It can be interrupted and started again; finished steps are skipped (`bash benchmarks/run_all.sh status`
shows the progress). A full run takes five to six hours on the machine described in
`results/paper-2026-11/env.txt` and needs about 14 GB of free RAM for the 3.5 GB log; steps that do not fit
are skipped and reported. The 7-Zip rows need a `7z` program (`sudo apt install -y p7zip-full`).

Results are written to `benchmarks/run/results/`:

| File | Content |
|---|---|
| `sweep_all.jsonl` | one line per measurement: sizes, times, memory, round-trip check |
| `sweep_all.csv` | mean per dataset, compressor and setting; this is what `paper/` reads |
| `ablation_<dataset>.json` | archive size for every encoder setting |
| `summary_sweep.txt`, `summary_ablation.txt` | the same in readable form |
| `check_sizes.txt` | compressed sizes compared with those of the article's run |
| `env.txt` | machine, library versions, checksums of the tools |

Then rebuild the article's tables and figures from them:

```bash
python3 paper/derive_numbers.py benchmarks/run/results paper/tables.json
python3 paper/make_figures.py   benchmarks/run/results paper
```

Settings (environment variables): `SKIP_DS1=1` leaves the 3.5 GB log out; `DATA=/dir` points to datasets that
are already on disk; `SLOW=1` adds the slowest settings on the 3.5 GB log; `SMOKE=1` uses tiny job lists and
finishes in a few minutes (it tests the scripts, not the compressors). The header of `run_all.sh` lists all
of them.

## Datasets

`download_datasets.sh` fetches the four public logs into `benchmarks/data/` and checks their sizes.

| | File | Bytes | SHA-256 |
|---|---|---:|---|
| DS-1 | `ds1_access.log` (Kaggle `eliasdabbas/web-server-access-logs`) | 3,502,440,823 | `552fedf1865952f600d72675d88000c63162d63f080e52f667282bb689d75112` |
| DS-2 | `ds2_apache_logs.txt` (Elastic `examples`, `apache_logs`) | 2,370,789 | `f15c31e905f86c7b4b6ab44aee74d0a2086dce89f010187d983edea7ef0364ef` |
| DS-3 | `ds3_nasa_aug95.log` (NASA-HTTP, August 1995) | 167,813,770 | `c656a5665fcf9c8442bc9e09762de1411f1b97e7bbee65803c6738cdde4cf302` |
| DS-4 | `ds4_nasa_jul95.log` (NASA-HTTP, July 1995) | 205,242,368 | `96551161b5bdcaacbc3c17fa108191c478fb35dfe87895c16e34a8f6552bf29a` |

If the Kaggle download fails (it may ask you to sign in), download `access.log` from the dataset page by
hand and save it as `benchmarks/data/ds1_access.log`, then run `run_all.sh` again.

## What is measured, and how

| Label in the results | What | Script |
|---|---|---|
| `hcclog3` | HCCLog 3.0 (`../hcclog.py`) through its command line: default settings, other back-ends (`zstd:19`, `xz:6`), pieces and processes (`cli/c256/j8` = 256 MiB pieces, 8 processes) | `bench.py` |
| `hcclog` | the previous release, HCCLog 2.0.1, through its command line (`baseline/hcclog_v2_0_1.py`, byte-identical to tag `v2.0.1`); `hcclog=19` runs the same code with Zstandard level 19 | `bench.py`, `hcc_level.py` |
| `gzip`, `bzip2`, `xz`, `zstd`, `brotli`, `ppmd` | general-purpose compressors through their Python bindings, one thread | `codec.py` |
| `7z` | the 7-Zip command line: PPMd (order 32, 1 GB) and LZMA2 "Ultra" | `sevenzip.py` |
| (ablation) | HCCLog 3.0 with individual encoders replaced through `--enc`; every setting is a real archive that is restored and checked | `ablation.py` |

- **Time.** HCCLog and 7-Zip: wall-clock time of the whole command, including start-up and file I/O. The
  other compressors: in-process time on data held in memory, without I/O. The comparison therefore favors
  the general-purpose compressors slightly.
- **Memory.** Peak resident memory of the compressing process in MiB (`ru_maxrss`). For the in-process
  compressors it includes the input and output buffers, so it is not comparable with the command-line tools.
  The article converts to decimal MB/GB.
- **Correctness.** Every archive is restored and compared with the input: SHA-256 for the command-line tools,
  byte comparison for the in-process compressors (`ok` in every result line).
- **Repetitions.** Five on DS-2, three on DS-3 and DS-4 for the fast settings, one for the slow settings and
  for most rows of the 3.5 GB log (three for the default HCCLog 3.0 configuration). HCCLog 2.0.1 and
  Zstandard level 10 are measured a second time in the same session as HCCLog 3.0.

`summarize.py` turns result lines into a table and the CSV; `show_ablation.py` prints an ablation file;
`check_sizes.py` compares compressed sizes with those of the article's run (sizes are deterministic for the
same inputs and library versions).
