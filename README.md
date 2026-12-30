<!-- README.md is generated from paper/readme_template.md, see paper/README.md. Edit the template. -->

# HCCLog

**Byte-exact columnar compression of web access logs with cross-field prediction.**

HCCLog losslessly compresses web access logs (Common Log Format and Combined Log Format). Each line is split
into its fields, every field is stored as a column with an encoder matched to it, and a final Zstandard or
xz pass follows. Restoring an archive gives back the input **byte for byte**, including malformed lines,
invalid UTF-8, mixed line endings, and a truncated last line.

On a 3.5 GB production log, version 3.1 reaches a compression ratio of 67.04 with its default
settings. The strongest settings of other compressors that we ran on this log reach 65.48 (zpaq, in
1.8 hours of processor time), 47.93 (PPMd), 33.54 (Zstandard), and 30.93
(LZMA2, the method of xz and 7-Zip).

![Compression ratio against compression time on DS-1 and DS-3](paper/fig2_tradeoff.png)

This repository holds the tool, its tests, the description of the archive format, and the scripts and raw
measurements behind the tables and figures of the accompanying article.

## Install

```bash
pip install zstandard        # the only dependency; Python >= 3.8
```

No compilation is needed; the tool is the single file `hcclog.py`.

## Usage

```bash
python3 hcclog.py compress   access.log  access.hcc
python3 hcclog.py decompress access.hcc  restored.log
sha256sum access.log restored.log        # the digests match
```

Compression prints a summary such as

```
[hcclog] lines=10365152 parsed=10365077 fallback=75 (s3=10365077 s2=0 s0=0)
```

`s3`, `s2` and `s0` count the lines that matched each supported shape (Combined Log Format followed by one
more quoted field, Combined Log Format, Common Log Format). `fallback` lines matched none of them, or carry a
timestamp that would not be reproduced exactly; they are stored verbatim. A large fallback count means an
unsupported log dialect, not a failure: the archive is still exact, and it is then about as large as the output
of the final compressor alone.

More options:

```bash
# restore the archive in memory and compare it with the input; an archive that fails is deleted
python3 hcclog.py compress access.log access.hcc --verify

# bounded memory and several processes: cut the log into 256 MiB pieces, compress them with 8 processes
python3 hcclog.py compress access.log access.hcc --chunk-mb 256 --jobs 8

# another final compressor: smaller archive, slower
python3 hcclog.py compress access.log access.hcc --backend xz --level 6
python3 hcclog.py compress access.log access.hcc --level 19          # Zstandard level 19

# search an archive without restoring it to disk
python3 hcclog.py decompress access.hcc - | grep ' 404 '
```

From Python, with `hcclog.py` in the current directory or on the module path:

```python
import hcclog
hcclog.compress_file("access.log", "access.hcc", verify=True)
hcclog.decompress_file("access.hcc", "restored.log")
```

## How it works

1. **Parsing.** The file is read as bytes and never decoded. Each line is matched against three anchored
   patterns. A parsed line is accepted only if its timestamp, converted to seconds since the epoch in UTC and
   rendered back, reproduces the original bytes; the time zone of the machine is never used. Every other line
   is kept verbatim. The line ending of every line (LF, CRLF, none) is recorded.
2. **Encoding, one column per field.**

   | Field | Encoder |
   |---|---|
   | client host | rank among the 255 most recently seen hosts (one byte), otherwise a dictionary index |
   | timestamp | seconds since the previous line in one byte, unsigned or signed, whichever needs fewer escapes |
   | URL (whole request in Common Log Format), extra field | dictionary of the values that occur at least twice; other values stored once |
   | status | one byte per line |
   | response size | predicted from the size the same request had last time with the same status; only mispredictions are stored |
   | referrer, user agent | predicted from what the same client host sent last time |
   | time zone, identity, user, method, protocol | dictionary |

3. **Container.** The columns are serialized in a small documented layout ([FORMAT.md](FORMAT.md)) and
   compressed with Zstandard (level 10 by default) or xz. An archive is a sequence of independent members;
   each stores the length and CRC-32 of the text it restores, and decompression fails if they are not
   reproduced.

## Results

Compression ratio (input size / archive size) on six public logs. For each general-purpose compressor and for
CLP the setting that gave the smallest archive on the log is shown, and LogReducer with its default settings and with the
smallest archive that we obtained from it; a dash means that the compressor was not run on the log. A dagger marks
archives that do not restore the log byte for byte; a double dagger marks HCCLog archives written in 256 MiB pieces,
because as one piece the log would need most of the memory of the measurement machine.
LogShrink, LogLite, and Denum were run on the four logs up to 205 MB and are shown with the setting that gives the
smallest archive (for LogShrink the median of three training samples). zpaq is shown with its predefined methods. It was
run on every log except DS-5, for which its result (section sign) is read from the archive in which this log is
published. To compress DS-1, zpaq needs about 120 times the processor time of HCCLog, and to restore it about
330 times. LogShrink trains on a random sample of the log, and whether its archive is exact depends on the sample: of ten samples, six gave an exact archive of FP
and one of DS-2.

| Compressor | DS-1 | DS-2 | DS-3 | DS-4 | DS-5 | FP |
|---|---:|---:|---:|---:|---:|---:|
| gzip | 13.44 | 10.55 | 10.69 | 10.50 | 13.71 | 15.47 |
| bzip2 | 24.64 | 18.35 | 17.14 | 17.16 | 27.52 | 28.50 |
| LZMA2 (xz or 7-Zip) | 30.93 | 20.08 | 17.46 | 17.20 | 33.39 | 29.08 |
| Zstandard | 33.54 | 18.76 | 16.68 | 16.52 | 35.25 | 25.93 |
| Brotli | 27.94 | 19.99 | 16.77 | 16.52 | 32.44 | 27.76 |
| PPMd | 47.93 | 27.08 | 21.61 | 21.58 | 55.87 | 39.72 |
| zpaq | 65.48 | **30.78** | 33.46 | 33.42 | 73.42§ | 53.14 |
| CLP | 23.79 | 8.46 | 13.53 | 13.48 | 30.04 | 19.68 |
| LogReducer, default | 28.90† | 16.48† | 17.15† | 16.74† | — | 27.68† |
| LogReducer, smallest archive obtained | 28.93† | 16.56† | 20.82† | 18.82† | — | 27.89† |
| LogShrink | — | 19.94† | 23.21† | 22.46† | — | 34.15 |
| LogLite | — | 12.51 | 12.39 | 12.32† | — | 19.12 |
| Denum | — | 20.81 | 24.89 | 23.91† | — | 40.59 |
| HCCLog, default (Zstandard level 10) | 67.04 | 24.71 | 36.19 | 35.18 | 62.96‡ | 59.83 |
| HCCLog, Zstandard level 19 | 77.07 | 26.92 | 40.04 | 38.50 | 74.24‡ | 65.64 |
| HCCLog, xz preset 6 | **80.42** | 28.69 | **42.96** | **41.57** | **76.22**‡ | **70.78** |

DS-1 is the access log of an online shop (3.5 GB, 10,365,152 lines), DS-2 the Elastic `apache_logs`
sample (2.4 MB), DS-3 and DS-4 the NASA Kennedy Space Center traces of August and July 1995 (168 and 205 MB),
DS-5 one month of the access log of the Charles University student information system (12.3 GB), and FP
the log file of the Maximum Compression benchmark (20.6 MB).

Time and memory on DS-1, on a virtual machine with 4 cores of an Intel Core i7-13650HX processor and 8 GB of memory: with one process HCCLog compresses at 64 MB/s and restores at 202 MB/s, using 1.9 GB. Cut into pieces of 256 MiB and compressed with four processes, it reaches 212 MB/s with at most 312 MB per process, at a ratio of 57.24. Zstandard at level 19 takes 20.6 times as long as HCCLog to compress the same log, and xz at preset 6 6.4 times. These times and memory figures are provisional: they were measured on a small virtual machine. Sizes and ratios do not depend on the machine.

The article's other tables (statistics of the fields, fidelity of CLP and LogReducer, comparison with field
merging, ablation with time and memory, chunking, and scaling) are in [`paper/tables.txt`](paper/tables.txt);
the figures are in [`paper/`](paper/).

## Limitations

- HCCLog is pure Python. With the default settings parsing takes most of the compression time, and restoration
  needs several times the processor time of LZ-based formats.
- zpaq is better than the default configuration on DS-2 and DS-5, where its archives are 19.7% and 14.3%
  smaller. On DS-2, a sample of 2.4 MB, it is better than HCCLog with every
  back-end, and with a context model composed for logs it is better than the default configuration on each of the four
  logs up to 205 MB. It needs many times the processor time of HCCLog (about 50 times on DS-2 and 120 times on DS-1). PPMd is better than the default configuration on DS-2.
- Predicting one field from others is simple but not always the strongest way to use what they have in common: on
  five of the six logs (for DS-5, on its first 3.5 GB) the archives are 3.5% to 4.6% larger than with the dependent fields stored together in merged
  columns, in the best form for each log.
- Without `--chunk-mb` the memory needed grows with the input: it is about half the size of the 3.5 GB log and,
  for restoration, nearly the size of the two NASA logs of about 200 MB. With it, memory is bounded and the archive
  is larger, because every piece starts with empty dictionaries and prediction tables.
- Only the three shapes above are parsed. Other formats are stored correctly but gain nothing over the final
  compressor alone.
- Predicting user agents and referrers helps only where a log records them together with a client address.
- An archive cannot be searched without restoring it. Tools such as CLP are built for that.

## Reproducing the measurements

The measurements used in the article are in `benchmarks/results/paper-2026-12/`. The tables and figures of the
article are made from them with

```bash
python3 paper/derive_numbers.py benchmarks/results/paper-2026-12 paper/tables.json --text paper/tables.txt
python3 paper/make_figures.py   benchmarks/results/paper-2026-12 paper      # needs matplotlib
```

To measure everything again (hours; [benchmarks/README.md](benchmarks/README.md) lists what is needed):

```bash
bash benchmarks/download_datasets.sh all                     # the six logs, checked against their sizes and SHA-256
RES=benchmarks/run/my_results bash benchmarks/run_all.sh     # the measurements, in a results directory of your own
```

Sizes, ratios and fidelity outcomes do not depend on the machine; `env.json` in the results directory says on
which machine the times and the memory were measured and whether they are final. (The sizes of three tools differ a
little from run to run: LogReducer and LogShrink train on random samples of the log, and the archives of Denum contain
the times of its files.) Sizes do depend on the versions of the compression libraries. The numbers above were obtained with zstandard 0.25.0 (libzstd 1.5.7); with
zstandard 0.23.0 (libzstd 1.5.6) the default archives of DS-2, DS-3 and FP are 0.2% to 2.4% larger. Either
version restores the archives of the other.

## Tests

```bash
python3 tests/test_roundtrip.py
```

50 hand-made edge-case files under 24 combinations of encoder, back-end and chunking settings, random
files, the parser against the patterns of version 2.0, archives written by versions 2.0.1 and 3.0.0, damaged,
truncated and tampered archives, missing pieces, inputs that change while they are read, processes that are killed,
and the command line. The suite runs in continuous integration on Python 3.8, 3.10, 3.12 and 3.13.

## Archive format and safety

- The layout is described in [FORMAT.md](FORMAT.md). Archives contain no pickle and can be read without
  Python; integers are little-endian, timestamps are in UTC.
- Archives written by HCCLog 2.0.x are still read, through a loader that accepts primitive types only, so
  opening an untrusted archive cannot execute code.
- Output files are written under a temporary name (`<output>.<process number>.part`) and renamed when complete, with
  `--verify` only after the check. Only a run that is killed from outside can leave such a file behind.
- The input must be a file that no longer changes: compress a log after its rotation. If it grows or is cut short while
  it is read, the tool stops with an error.
- Every member carries the length and the checksum of its lines and, if the log was cut into pieces, its number and the
  number of pieces. Damaged, missing, repeated and misplaced pieces are therefore reported; a piece taken from another
  archive with as many pieces is not. Against deliberate changes, keep a digest of the log apart from the archive.

## Repository layout

```
hcclog.py                 the tool (single file)
FORMAT.md                 archive format
CHANGELOG.md              what changed between versions
tests/test_roundtrip.py   test suite (run in CI)
benchmarks/               measurement scripts, a copy of release 2.0.1 for comparison, raw results
paper/                    scripts that derive the article's tables and draw its figures
examples/sample.log       tiny sample input
CITATION.cff              citation metadata
```

## Citation

If you use HCCLog, please cite the accompanying article and the version of the tool that you used
([CITATION.cff](CITATION.cff)). The code in this repository is version 3.1.0. The releases are archived on Zenodo:
3.1.0 at <https://doi.org/10.5281/zenodo.25751186>, 3.0.0 at <https://doi.org/10.5281/zenodo.24593433>, and 2.0.1 at
<https://doi.org/10.5281/zenodo.22637462>. The DOI <https://doi.org/10.5281/zenodo.22637461>, which stood for all
versions up to 3.0.0, does not lead to 3.1.0.

## License

MIT, see [Licence.txt](Licence.txt).
