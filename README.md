# HCCLog

**Schema-aware columnar compression for bit-exact archival of web access logs.**

HCCLog losslessly compresses web access logs (Common Log Format and Combined Log Format). Each line is split
into its fields, every field is stored as a column with an encoder matched to it, and a final Zstandard or
xz pass follows. Restoring an archive gives back the input **byte for byte**, including malformed lines,
invalid UTF-8, mixed line endings and a truncated last line.

On a 3.5 GB production log, version 3.0 reaches a compression ratio of 67.0. PPMd of order 32, the strongest
of the six general-purpose compressors we tested, reaches 46.9; `zstd -19` reaches 30.9 and `xz -6` 29.0.

![Compression ratio against compression speed on the 3.5 GB log](paper/fig2_tradeoff_ds1.png)

This repository holds the tool, its tests, the description of the archive format, and the scripts and raw
measurements behind every number of the accompanying article.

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
unsupported log dialect, not a failure: the archive is still exact, it is just compressed less.

More options:

```bash
# restore the archive in memory and compare it with the input before reporting success
python3 hcclog.py compress access.log access.hcc --verify

# bounded memory and several processes: cut the log into 256 MiB pieces, compress them with 8 processes
python3 hcclog.py compress access.log access.hcc --chunk-mb 256 --jobs 8

# another final compressor: smaller archive, slower
python3 hcclog.py compress access.log access.hcc --backend xz --level 6
python3 hcclog.py compress access.log access.hcc --level 19          # Zstandard level 19

# search an archive without restoring it to disk
python3 hcclog.py decompress access.hcc - | grep ' 404 '
```

From Python:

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
   | timestamp | seconds since the previous line (one byte, with an escape), in UTC |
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

Compression ratio (input size / archive size) on four public logs. For Zstandard, xz/LZMA2 and Brotli the
best ratio over all tested settings is shown; on DS-1 their slowest settings were not run.

| Compressor | DS-1 (3.5 GB) | DS-2 (2.4 MB) | DS-3 (168 MB) | DS-4 (205 MB) |
|---|---:|---:|---:|---:|
| **HCCLog 3.0, default** | **67.04** | **23.95** | **36.19** | **35.18** |
| HCCLog 3.0, Zstandard level 19 back-end | 77.02 | 26.12 | 40.06 | 38.48 |
| HCCLog 3.0, xz preset 6 back-end | 80.41 | 28.54 | 42.99 | 41.49 |
| HCCLog 2.0.1 | 40.64 | 21.07 | 21.09 | 20.36 |
| PPMd, order 32 (7-Zip) | 46.91 | 27.08 | 21.61 | 21.58 |
| Zstandard, best setting | 30.88 | 18.75 | 16.68 | 16.51 |
| xz / LZMA2, best setting | 30.59 | 20.08 | 17.46 | 17.20 |
| Brotli, best setting | 27.94 | 19.99 | 16.77 | 16.52 |
| bzip2, level 9 | 24.64 | 18.35 | 17.14 | 17.16 |
| gzip, level 9 | 13.44 | 10.55 | 10.69 | 10.50 |
| Zstandard, level 10 | 25.58 | 16.22 | 12.95 | 12.79 |

DS-1 is an access log of an online shop (10.4 million lines), DS-2 the Elastic `apache_logs` sample, DS-3
and DS-4 the NASA Kennedy Space Center traces of August and July 1995.

Time on DS-1 (Intel Xeon Platinum 8272CL, one process or thread unless noted). HCCLog and 7-Zip are timed
as whole commands, the other compressors in-process without file I/O.

| Compressor | Archive (bytes) | Ratio | Compression (s) | MB/s | Decompression (s) |
|---|---:|---:|---:|---:|---:|
| **HCCLog 3.0, default** | 52,241,205 | 67.04 | 112.6 | 31.1 | 43.5 |
| HCCLog 3.0, 256 MiB pieces, 8 processes | 61,186,656 | 57.24 | 17.8 | 196.9 | 43.9 |
| HCCLog 2.0.1 | 86,179,838 | 40.64 | 326.9 | 10.7 | 55.2 |
| 7-Zip, PPMd order 32 | 74,656,265 | 46.91 | 160.4 | 21.8 | 170.4 |
| 7-Zip, LZMA2 Ultra, 12 threads | 114,498,623 | 30.59 | 182.2 | 19.2 | 13.0 |
| Zstandard 19 | 113,411,979 | 30.88 | 1,881.8 | 1.9 | 1.7 |
| xz 6 | 120,946,416 | 28.96 | 510.5 | 6.9 | 11.3 |
| Zstandard 10 | 136,937,166 | 25.58 | 44.0 | 79.7 | 1.4 |

An ablation (which encoder contributes what) and the other datasets are in
[`paper/tables.txt`](paper/tables.txt); the figures are in [`paper/`](paper/).

## Limitations

- HCCLog is pure Python. One process handles about 31 MB/s, against 80 MB/s for `zstd -10`, and
  decompression is far slower than that of LZ-based formats. Parsing takes about three quarters of the time.
- The advantage needs enough data. On the 2.4 MB sample PPMd is better than the default configuration; only
  the xz back-end exceeds it.
- Without `--chunk-mb` the memory needed grows with the input (0.7 to 1.1 times its size in our runs).
- Only the three shapes above are parsed. Other formats are stored correctly but gain little.
- The gain from predicting user agents and referrers was observed on one large log only.
- We have not run parser-based log compressors (CLP, LogReducer, LogShrink, Logzip) on these logs.

## Reproducing the measurements

```bash
bash benchmarks/run_all.sh                                                   # five to six hours, see benchmarks/README.md
python3 paper/derive_numbers.py benchmarks/run/results paper/tables.json     # the tables and quoted numbers
python3 paper/make_figures.py   benchmarks/run/results paper                 # Figures 2 and 3
```

The measurements used in the article are in `benchmarks/results/paper-2026-11/`.

## Tests

```bash
python3 tests/test_roundtrip.py
```

48 hand-made edge-case files under 22 combinations of encoder, back-end and chunking settings, random
files, the parser against the patterns of version 2.0, archives written by version 2.0.1, damaged, truncated
and tampered archives, and the command line. The suite runs in continuous integration on Python 3.8, 3.10,
3.12 and 3.13.

## Archive format and safety

- The layout is described in [FORMAT.md](FORMAT.md). Archives contain no pickle and can be read without
  Python; integers are little-endian, timestamps are in UTC.
- Archives written by HCCLog 2.0.x are still read, through a loader that accepts primitive types only, so
  opening an untrusted archive cannot execute code.
- Output files are written under a temporary name and renamed when complete.

## Repository layout

```
hcclog.py                 the tool (single file)
FORMAT.md                 archive format
CHANGELOG.md              what changed between versions
tests/test_roundtrip.py   test suite (run in CI)
benchmarks/               measurement scripts, the previous release used as a baseline, raw results
paper/                    scripts that derive the article's tables and draw its figures
examples/sample.log       tiny sample input
CITATION.cff              citation metadata
```

## Citation

If you use HCCLog, please cite the accompanying article and/or the archived release (`CITATION.cff`).
Release 3.0.0 is archived at <https://doi.org/10.5281/zenodo.24593433>, release 2.0.1 at
<https://doi.org/10.5281/zenodo.22637462>.

## License

MIT, see [Licence.txt](Licence.txt).
