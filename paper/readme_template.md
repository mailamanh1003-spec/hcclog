<!-- README.md is generated from paper/readme_template.md, see paper/README.md. Edit the template. -->

# HCCLog

**Byte-exact columnar compression of web access logs with cross-field prediction.**

HCCLog losslessly compresses web access logs (Common Log Format and Combined Log Format). Each line is split
into its fields, every field is stored as a column with an encoder matched to it, and a final Zstandard or
xz pass follows. Restoring an archive gives back the input **byte for byte**, including malformed lines,
invalid UTF-8, mixed line endings, and a truncated last line.

On a {{ds.ds1.gb}} GB production log, version 3.1 reaches a compression ratio of {{r.ds1.hcc}} with its default
settings. The strongest settings of other compressors that we ran on this log reach {{r.ds1.zpaq}} (zpaq, in
{{t.ds1.zpaq_comp_cpu_h}} hours of processor time), {{r.ds1.ppmd}} (PPMd), {{r.ds1.zstd}} (Zstandard), and {{r.ds1.xz}}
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
{{r.chunk_reason}}.
LogShrink, LogLite, and Denum were run on the four logs up to 205 MB and are shown with the setting that gives the
smallest archive (for LogShrink the median of three training samples). zpaq is shown with its predefined methods. It was
run on every log except DS-5, for which its result (section sign) is read from the archive in which this log is
published. To compress DS-1, zpaq needs about {{t.ds1.zpaq_comp_cpu_over_hcc}} times the processor time of HCCLog, and to restore it about
{{t.ds1.zpaq_decomp_cpu_over_hcc}} times. LogShrink trains on a random sample of the log, and whether its archive is exact depends on the sample: of {{nw.ls.samples}} samples, {{nw.ls.fp_exact}} gave an exact archive of FP
and {{nw.ls.ds2_exact}} of DS-2.

| Compressor | DS-1 | DS-2 | DS-3 | DS-4 | DS-5 | FP |
|---|---:|---:|---:|---:|---:|---:|
{{rows:ratio}}

DS-1 is the access log of an online shop ({{ds.ds1.gb}} GB, {{ds.ds1.lines}} lines), DS-2 the Elastic `apache_logs`
sample (2.4 MB), DS-3 and DS-4 the NASA Kennedy Space Center traces of August and July 1995 (168 and 205 MB),
DS-5 one month of the access log of the Charles University student information system ({{ds.ds5.gb}} GB), and FP
the log file of the Maximum Compression benchmark (20.6 MB).

{{readme.timing}}

The article's other tables (statistics of the fields, fidelity of CLP and LogReducer, comparison with field
merging, ablation with time and memory, chunking, and scaling) are in [`paper/tables.txt`](paper/tables.txt);
the figures are in [`paper/`](paper/).

## Limitations

- HCCLog is pure Python. With the default settings parsing takes most of the compression time, and restoration
  needs several times the processor time of LZ-based formats.
- zpaq is better than the default configuration on DS-2 and DS-5, where its archives are {{r.ds2.zpaq_vs_hcc}}% and {{r.ds5.zpaq_vs_hcc}}%
  smaller{{zq.readme}}. On DS-2, a sample of 2.4 MB, it is better than HCCLog with every
  back-end, and with a context model composed for logs it is better than the default configuration on each of the four
  logs up to 205 MB. It needs many times the processor time of HCCLog (about {{t.ds2.zpaq_comp_cpu_over_hcc}} times on DS-2 and {{t.ds1.zpaq_comp_cpu_over_hcc}} times on DS-1). PPMd is better than the default configuration on DS-2.
- Predicting one field from others is simple but not always the strongest way to use what they have in common: on
  {{mg.strong_larger_n}} of the six logs (for DS-5, on its first 3.5 GB) the archives are {{mg.strong_larger_min}}% to {{mg.strong_larger_max}}% larger than with the dependent fields stored together in merged
  columns, in the best form for each log.
- Without `--chunk-mb` the memory needed grows with the input: it is about half the size of the {{ds.ds1.gb}} GB log and,
  for restoration, nearly the size of the two NASA logs of about 200 MB. With it, memory is bounded and the archive
  is larger, because every piece starts with empty dictionaries and prediction tables.
- Only the three shapes above are parsed. Other formats are stored correctly but gain nothing over the final
  compressor alone.
- Predicting user agents and referrers helps only where a log records them together with a client address.
- An archive cannot be searched without restoring it. Tools such as CLP are built for that.

## Reproducing the measurements

The measurements used in the article are in `{{results.dir}}/`. The tables and figures of the
article are made from them with

```bash
python3 paper/derive_numbers.py {{results.dir}} paper/tables.json --text paper/tables.txt
python3 paper/make_figures.py   {{results.dir}} paper      # needs matplotlib
```

To measure everything again (hours; [benchmarks/README.md](benchmarks/README.md) lists what is needed):

```bash
bash benchmarks/download_datasets.sh all                     # the six logs, checked against their sizes and SHA-256
RES=benchmarks/run/my_results bash benchmarks/run_all.sh     # the measurements, in a results directory of your own
```

Sizes, ratios and fidelity outcomes do not depend on the machine; `env.json` in the results directory says on
which machine the times and the memory were measured and whether they are final. (The sizes of three tools differ a
little from run to run: LogReducer and LogShrink train on random samples of the log, and the archives of Denum contain
the times of its files.) Sizes do depend on the versions of the compression libraries. The numbers above were obtained with zstandard 0.25.0 (libzstd {{env.libzstd}}); with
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
