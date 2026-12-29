# Benchmarks

The scripts that measure everything the article reports, and the measurements themselves:
`results/paper-2026-12/` (HCCLog 3.1.0). `results/paper-2026-11/` holds those of version 3.0.0, taken with an
earlier protocol; it has a README of its own.

## One command

```bash
bash benchmarks/run_all.sh setup            # a Python environment with the library versions of the article
bash benchmarks/download_datasets.sh        # DS-1 to DS-4 and FP; with "all" also DS-5 (hours to extract)
bash benchmarks/download_datasets.sh zpaq   # builds the compressor zpaq 7.15
python3 benchmarks/logtools.py --install    # CLP and LogReducer, the two log compressors measured on the large logs
python3 benchmarks/newer_tools.py --install # LogShrink, LogLite, and Denum, measured on the four smaller logs
RES=benchmarks/run/my_results bash benchmarks/run_all.sh      # every measurement
```

`run_all.sh` runs the test suite, compares every log with the published file, and then measures one job at a
time. It can be interrupted and started again: what is finished is skipped, what failed is tried once more. What
this machine lacks (a log, a program, a Python module, memory for a job) is left out and named at the end.

| Command | What it does |
|---|---|
| `run_all.sh` | measures what the results directory does not hold yet |
| `run_all.sh list` | prints the plan: logs, repetitions, jobs, result files |
| `run_all.sh status` | what the results directory holds and what is still to do |
| `run_all.sh summary` | only rebuilds the summaries |
| `run_all.sh setup` | creates `benchmarks/run/venv` (needs pip and a network) |

The header of the script describes its variables. The most useful ones: `RES=dir` is the results directory
(default: `benchmarks/results/paper-<year>-<month>/`; an existing one is continued, with the repetitions it was
started with), `DATA=dir` the logs, `TMP=dir` the scratch directory, `SMOKE=1` tests the scripts on the two small
logs in some minutes, and `EXTRA_JOBS=hcclog=cli` adds release 2.0.1 of HCCLog. Times and memory count
as provisional, and the article's scripts mark every number that depends on them, unless the directory was
started with `PROVISIONAL=0`; a directory that was provisional once stays so.

**Requirements.** Linux, bash 4, Python with `zstandard`; `brotli`, `pyppmd`, `numpy`, a 7-Zip program, and zpaq for the
jobs that use them. HCCLog runs with Python 3.8 or later, but the library versions of the article that `run_all.sh setup`
installs need Python 3.10, and those of Denum 3.11. On Debian and Ubuntu, everything that the commands on this page
need is installed by

```bash
sudo apt install -y p7zip-full unzip curl zstd xz-utils g++ make git libboost-dev libboost-iostreams-dev libpcre2-dev \
  python3-venv python3-matplotlib
```

The sizes in the article are those of 7-Zip 26.01 from <https://www.7-zip.org>. Set `SEVENZIP=<path of 7zz>` to use
such a copy: other versions can give other sizes and may accept only a smaller PPMd model than the 4 GiB of the
article, in which case `run_all.sh` takes the largest that works.

On DS-1 the largest jobs are the first two rows of the ablation, in which HCCLog keeps the long fields as text (7.0 GB
of memory), 7-Zip's LZMA2 with four threads (5.4 GB), and its largest PPMd model (4.3 GB, for compression and again
for restoration). `run_all.sh` starts the rows of the ablation and LZMA2 without checking that the machine has so
much. With its default settings HCCLog needs 1.9 GB there. zpaq takes about 1 GB for every block of 64 MiB that it
compresses at the same time (with t threads up to 2t-1 blocks) and 3.5 GB for one of 256 MiB; `run_all.sh` chooses the
number of threads that the memory allows. Every block encoder of LogReducer takes 1.8 GB, and the tool runs up to four
of them; if less memory is free, `logtools.py` runs one at a time. LogShrink, LogLite, and Denum need up to 3.0 GB for
the two NASA logs. The scratch directory must be on a real disk and needs up to 3.2 times the size of the log (DS-1:
11 GB), for Denum 4.2 and for LogShrink five times (DS-4: 1 GB). LogReducer and LogShrink accept only a path of
unaccented letters, digits and `_ . / + -`: if that of the repository has other characters or spaces, set `TMP` to a
directory without them.

On a virtual machine with four cores the four logs without DS-1 and DS-5 take about 6 hours, and everything together
roughly 23 hours, of which the two runs of zpaq on DS-1 take 6 and the second and third repetition of the ablation on
DS-1 take 2 (`REPS_ABLATION=1` leaves them out).

## The results directory

| File | Content | Script |
|---|---|---|
| `env.json` | machine, versions, SHA-256 of the tools and scripts, repetitions, `provisional` | `bench.py --write-env` |
| `datasets.json` | size and SHA-256 of every log | `run_all.sh` |
| `sweep_<log>.jsonl`, `sweep_<log>_gp.jsonl` | one line per job and repetition: sizes, times, memory, restored exactly or not. For DS-1 and DS-5 the general-purpose compressors are in the `_gp` file | `bench.py` |
| `ablation_<log>.json` | HCCLog with single encoders replaced; every row is a real archive | `ablation.py` |
| `scaling_<log>.json`, `scaling_<log>_c256j<n>.json` | time and memory for prefixes of a large log, in one piece and in pieces of 256 MiB with n processes | `scaling.py` |
| `logtools_<log>.jsonl` | CLP and LogReducer, and HCCLog once more under the same script | `logtools.py` |
| `logtools_<log>_newer.jsonl` | LogShrink, LogLite, and Denum | `newer_tools.py` |
| `fidelity.json`, `fidelity.txt` | which tool restores which of 45 difficult files, and an unmodified one, byte for byte | `fidelity.py` |
| `field_stats.json`, `field_stats.txt` | entropies, conditional entropies and predictor hits of the fields | `field_stats.py` |
| `merge_probe*.json` | predicting dependent fields against merging them with their key | `merge_probe.py` |
| `payload_backends*.json` | the transform in front of gzip, bzip2, xz, PPMd and zpaq | `payload_backends.py` |
| `verbatim.json` | the cost of lines that the parser does not know | `verbatim_probe.py` |
| `zpaq_deposit_ds5.json` | what zpaq makes of DS-5, read from the archive in which this log is published; not part of `run_all.sh` | `zpaq_deposit.py` |
| `similar_lines.json` | how often a line resembles one of the last lines of its length, on which LogLite relies | `similar_lines.py` |
| `composition*.json` | what an archive consists of | `../paper/composition.py` |
| `sweep_all.csv`, `summary_sweep.txt` | mean and standard deviation per log, compressor and setting | `summarize.py` |
| `summary_ablation.txt` | the ablation as a table | `show_ablation.py` |
| `check_sizes.txt` | the sizes compared with those of the published campaign | `check_sizes.py` |
| `logs/` | console output of every step, with the paths of the machine; not needed afterwards | `run_all.sh` |

`results/paper-2026-12/` has no `datasets.json`: its logs are those of the table under [Datasets](#datasets).

The tables and figures of the article are made from such a directory:

```bash
python3 paper/derive_numbers.py benchmarks/results/paper-2026-12 paper/tables.json --text paper/tables.txt
python3 paper/make_figures.py   benchmarks/results/paper-2026-12 paper
```

`results/paper-2026-12/` holds some results that `run_all.sh` does not produce:

- `logtools_ds5_sis_jul18.jsonl` and the entry of DS-5 in `field_stats.json`. `run_all.sh` runs neither script on a
  log of that size. The calls were `logtools.py --name ds5_sis_jul18 --input <log> --out <file> --jobs clp=3,clp=19`
  and `field_stats.py --out <file> ds5_sis_jul18=<log>` (3 GB of memory).
- `merge_probe_ds5_prefix.json` and `composition_ds5_prefix.json`: the first 3.5 GB of DS-5, cut at the end of a line
  (3,500,000,025 bytes; `merge_probe.py ... --bytes 3500000000` makes the same cut).
- `exploration/logreducer_settings.jsonl`: LogReducer with other header lengths, sampling rates, and numbers of blocks per
  worker process than its default, by `logtools.py --jobs logreducer=<setting>`; the settings are the values of `param`.
- `exploration/merge_probe_xz.json`: the comparison of `merge_probe.py` on the four logs up to 205 MB with xz in place of
  Zstandard, by `merge_backends.py xz:6 . <log> [<log> ...] --json <file>`.
- `exploration/zpaq_tokens.jsonl`: zpaq with a context model composed for logs, by
  `zpaqcli.py --name <log> --input <file> --out <file> --jobs tok6:f10`; its docstring explains the model.
- `exploration/denum_ip.jsonl`: Denum with a single tag for all IP addresses, as in the entries of its authors, by
  `newer_tools.py --jobs denum=100000/ip`; the header of `newer/denum.py` says why its archives cannot be restored.
- `exploration/logshrink_published.jsonl`: LogShrink restored with the decompressor as it is in its repository, by
  `newer_tools.py --jobs logshrink=readme/seed1`; `newer/logshrink.py` names the two errors that are corrected otherwise.
- `exploration/logshrink_seeds.jsonl`: LogShrink with seven further training samples on DS-2 and FP, by
  `newer_tools.py --jobs logshrink=readme/fixed/seed4,...`.
- `exploration/loglite_alone.jsonl`: LogLite without the compressor behind it on DS-3, with its default window and with
  that of its smallest archive, by `newer_tools.py --jobs loglite=B,loglite=B/k1024/t0.75`; the rest of the time of the full
  settings is that of xz.
- `exploration/loglite_search.jsonl`: the sizes of the archives of LogLite with 180 combinations of log, window, threshold,
  and xz preset, from which the two settings in `newer/loglite.py` were chosen. `ok` is `null` where only the size was
  measured. Every line can be repeated with `newer_tools.py --jobs loglite=<param>`.
- `exploration/memory_v300.json`: memory and time of version 3.0.0 on DS-1, by its command line.
- `zpaq_deposit_ds5.json`: `KEEP=1 bash benchmarks/download_datasets.sh ds5` keeps the archive of the Zenodo record (3.0 GB),
  or fetches it again if the log is already there. `zpaq_deposit.py benchmarks/data/sis-log.zpaq
  benchmarks/data/ds5_sis_jul18.log --json <file>` reads the size from it.
- The entry `loglite_example` of `similar_lines.json`: the example log in the repository of LogLite, by
  `similar_lines.py --out <file> loglite_example=benchmarks/run/tools/LogLite/repo/scripts/datasets/Apache.log`.
- `fp_original.json`: how the copy of FP that everybody can download differs from the original file, and the archives
  of both. `fp_original.py` makes it; its header says where the original is.

The `README.md` in that directory says how the campaign ran and which of its values are provisional.

### Final times

The times and the memory in `results/paper-2026-12/` are provisional. This is how they are replaced, on a machine that
does nothing else:

```bash
bash benchmarks/run_all.sh setup
bash benchmarks/download_datasets.sh zpaq all
python3 benchmarks/logtools.py --install; python3 benchmarks/newer_tools.py --install
OLD=benchmarks/results/paper-2026-12; export RES=benchmarks/results/paper-final; mkdir -p $RES
# counts and sizes, which are the same on every machine. Some of these files hold times as well, which the article does not
# use. It uses those of payload_backends_zpaq.json and loglite_alone.jsonl, so these two are measured again: the first by
# run_all.sh, the second by the call of newer_tools.py below
cp $OLD/{field_stats,merge_probe,composition,payload_backends_fp,verbatim,similar_lines,zpaq_deposit,fp_original}*.* $RES/
cp -r $OLD/exploration $RES/; rm $RES/exploration/loglite_alone.jsonl
PROVISIONAL=0 bash benchmarks/run_all.sh          # hours; start it again if it was interrupted
benchmarks/run/venv/bin/python benchmarks/logtools.py --name ds5_sis_jul18 --input benchmarks/data/ds5_sis_jul18.log \
    --out $RES/logtools_ds5_sis_jul18.jsonl --jobs clp=3,clp=19,logreducer=default/seed1,logreducer=default/seed2,logreducer=default/seed3
benchmarks/run/venv/bin/python benchmarks/newer_tools.py --name ds3_nasa_aug95 --input benchmarks/data/ds3_nasa_aug95.log \
    --out $RES/exploration/loglite_alone.jsonl --jobs loglite=B,loglite=B/k1024/t0.75 --reps 3
python3 paper/derive_numbers.py $RES paper/tables.json --text paper/tables.txt --readme paper/readme_template.md:README.md
python3 paper/make_figures.py   $RES paper
```

The programs that these commands need are in the line `apt install` above. LogReducer needs 40 GB of scratch space
for DS-5 and was therefore not run on it in the provisional campaign. The README of the repository then names the new
directory by itself; `CHANGELOG.md`, `paper/README.md`, and this page have to be changed by hand, and the new directory
needs a `README.md` that says how the campaign ran.
`REPS_SLOW=3` repeats the slow settings as well; without it, a setting whose first run takes more than ten minutes is
run once. The number of threads and processes follows the number of cores, and the text of the article with it.

## Datasets

`download_datasets.sh` fetches the logs into `benchmarks/data/` and checks each against its size and SHA-256.

| | File | Source | Bytes | SHA-256 |
|---|---|---|---:|---|
| DS-1 | `ds1_access.log` | Kaggle `eliasdabbas/web-server-access-logs` | 3,502,440,823 | `552fedf1865952f600d72675d88000c63162d63f080e52f667282bb689d75112` |
| DS-2 | `ds2_apache_logs.txt` | Elastic `examples`, `apache_logs` | 2,370,789 | `f15c31e905f86c7b4b6ab44aee74d0a2086dce89f010187d983edea7ef0364ef` |
| DS-3 | `ds3_nasa_aug95.log` | NASA-HTTP, August 1995 | 167,813,770 | `c656a5665fcf9c8442bc9e09762de1411f1b97e7bbee65803c6738cdde4cf302` |
| DS-4 | `ds4_nasa_jul95.log` | NASA-HTTP, July 1995 | 205,242,368 | `96551161b5bdcaacbc3c17fa108191c478fb35dfe87895c16e34a8f6552bf29a` |
| DS-5 | `ds5_sis_jul18.log` | July 2018 of `sis-log.zpaq`, doi.org/10.5281/zenodo.3241445 | 12,305,443,955 | `e46ca8efeabeb92305c58494e1975bf60aab719f2a36bd0830c817ff2625b690` |
| FP | `fp.log` | FP.LOG of the Maximum Compression benchmark, `linhao1990/cowic` | 20,617,071 | `c873696e4b72cc48c8413c05a9441b284556c69b856f263d6934019afc609b60` |

If the Kaggle download fails (it may ask you to sign in), download `access.log` from the dataset page by
hand and save it as `benchmarks/data/ds1_access.log`. The header of the script describes the extraction of DS-5.

## What is measured, and how

| Label in the results | What | Script |
|---|---|---|
| `hcclog3` | HCCLog 3.1.0 (`../hcclog.py`): default settings (`cli`), other back-ends (`zstd:19`, `xz:6`), pieces and processes (`cli/c256/j4` = pieces of 256 MiB, 4 processes) | `bench.py` |
| `hcclog` | release 2.0.1 of HCCLog (`baseline/hcclog_v2_0_1.py`, byte-identical to tag `v2.0.1`); `hcclog=19` runs the same code with Zstandard level 19 | `bench.py`, `hcc_level.py` |
| `gzip`, `bzip2`, `xz`, `zstd`, `brotli`, `ppmd` | general-purpose compressors through their libraries, file to file, one thread (`zstd=19T4`: four; `19L27`: long-distance matching with a window of 128 MiB) | `codec.py` |
| `7z` | the 7-Zip program: PPMd (`ppmd:<order>:<MiB>`) and LZMA2 | `sevenzip.py` |
| `zpaq` | zpaq 7.15, which mixes the predictions of many context models: its methods `3` to `5`; `58` is method 5 with blocks of 2^8 MiB, `:f10` stands for fragments of 1 MiB, `:mt4` for four threads | `zpaqcli.py` |
| `clp`, `logreducer` | CLP 0.14.1 and LogReducer through their own command lines | `logtools.py` |
| `logshrink`, `loglite`, `denum` | LogShrink, LogLite, and Denum, likewise; `newer/<tool>.py` explains the settings and what had to be corrected before the tool ran | `newer_tools.py` |

One protocol holds for all of them:

- **Two processes.** One reads the log and writes the archive, another reads the archive and writes the restored
  file.
- **Time.** Wall-clock time of the whole process, with start-up and file I/O; the CPU time is recorded beside it.
  The log is read once before the first run, so it comes from the page cache as far as the memory allows.
  Output files are not synced to disk.
- **Memory.** Peak resident memory of each process in MiB (`ru_maxrss`), of the largest one if a tool uses
  several. `logtools.py` also samples the sum over all processes of a tool. The article converts to decimal MB
  and GB.
- **Correctness.** The SHA-256 of the restored file is compared with that of the log (`ok` in every line). Where
  a tool does not restore a log exactly, `logtools.py` records how many lines differ and in which way.
- **Repetitions.** `run_all.sh` runs a setting five times on logs under 50 MB and three times on the others, but
  only once if its first run took more than `SLOW_S` seconds (600) and on DS-5. The rows of the ablation, the points of
  the scaling experiment, CLP, LogLite, and Denum are run three times on every log; LogReducer and LogShrink train on a
  random sample, so they are run once with each of three samples. The campaign in `results/paper-2026-12/` had
  `SLOW_S=120` and single runs of the ablation, of the scaling experiment, and of CLP on DS-1 and DS-5. Every line of
  `bench.py` records the number that was planned.
- **Threads.** A tool runs with one thread where it has a setting for that. The threads of Denum, one per block, are kept
  on one core. 7-Zip, with which LogReducer and LogShrink pack their blocks, may use a second thread.

Sizes do not depend on the machine: the same log, library version and setting give the same bytes.
`check_sizes.py` compares them with those of the published campaign. LogReducer, LogShrink, and Denum are the
exceptions. The archives of LogReducer store the time, and those of DS-1, of 121 MB, differed by up to 1.1 kB between
two rounds with the same sample. Those of LogShrink differed by some ten bytes. Those of Denum differed by less than
0.2%, because they contain the times of its files; they also depend on the order in which the file system lists these
files. Every script explains its options and its output at the top.
