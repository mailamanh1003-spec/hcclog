# HCCLog

**Schema-aware columnar compression for bit-exact archival of web access logs.**

HCCLog losslessly compresses web access logs by transposing them into per-field
columns before a final Zstandard pass. Restoration is **byte-for-byte identical**
to the input — verified with SHA-256 on every benchmark run, including files whose
final line is truncated without a newline — and is independent of the machine's
timezone configuration.

It is the reference implementation of the HCC (Hybrid Columnar Compression)
method described in the accompanying SoftwareX article.

## Install

```bash
pip install zstandard        # the only dependency (Python >= 3.8)
```

No compilation is required; the core implementation is the single file `hcclog.py`.

## Usage

```bash
python3 hcclog.py compress   access.log  access.hcc
python3 hcclog.py decompress access.hcc  restored.log
sha256sum access.log restored.log        # digests match
```

During compression, a line such as
`[hcclog] lines=1569898 parsed=1569880 fallback=18 (s3=0 s2=0 s0=1569880)`
is printed to stderr: `s3/s2/s0` count lines matched by the three supported
schemas (Combined Log Format with a trailing third quoted field, standard
Combined Log Format, legacy Common Log Format); unmatched lines are preserved
verbatim in a fallback buffer.

## How it works

1. **Parsing (bytes, anchored):** each line is matched as raw bytes against the
   three schemas; per-line end-of-line conventions (LF / CRLF / none at EOF)
   are recorded exactly.
2. **Field-adaptive encoding:** plain dictionaries for low-cardinality fields
   (host, ident, user, timezone, method, protocol, status); frequency-thresholded
   "smart" dictionaries (freq >= 2, singletons in a raw-overflow list) for URL,
   referrer, user agent and raw requests; run-length encoding for status indices
   and missing-size flags; delta-encoded **true UTC epochs** computed from the
   offset recorded in the log itself; transfer sizes as a flat integer array with
   a missing-value flag.
3. **Container:** typed arrays and byte blobs, pickled (protocol 5) and
   compressed with Zstandard level 10.

## Benchmarks (public datasets)

Measured on Linux, Intel Xeon Platinum 8272CL, single thread; mean over repeated
runs (see `benchmarks/`). Baselines: Zstandard level 10 (libzstd 1.5.7,
single-threaded) and 7-Zip 16.02 (LZMA2 "Normal", default multi-threading).

| Dataset | Raw bytes | HCCLog | Ratio | zstd-10 | 7-Zip |
|---|---|---|---|---|---|
| Kaggle web-server log | 3,502,440,823 | 86,179,838 | 40.64:1 | 136,937,166 | 129,498,954 |
| apache_logs | 2,370,789 | 112,503 | 21.07:1 | 146,138 | 140,527 |
| NASA Aug-1995 | 167,813,770 | 7,957,587 | 21.09:1 | 12,955,863 | 12,189,944 |
| NASA Jul-1995 | 205,242,368 | 10,080,905 | 20.36:1 | 16,051,939 | 15,207,401 |

HCCLog archives are 23–39% smaller than zstd-10 across all four datasets.
Compression of the 3.5 GB log takes ~326 s (single-threaded Python);
decompression ~55 s. Every run restored a byte-identical file (SHA-256).

### Reproducing

Run `benchmarks/download_datasets.sh` to fetch all four datasets, then follow
`benchmarks/README.md`. The raw measurements used in the paper are preserved in
`benchmarks/results/v2_measure.paper-2026-08.json`; `benchmarks/summarize.py` turns them
into the paper's Table 1 (mean ± sample standard deviation).

## Edge cases covered by design

- invalid UTF-8 / binary injection payloads (kept byte-exact),
- CRLF and mixed line endings, missing final newline, empty files,
- timestamps restored via the log's own UTC offset (machine timezone never used),
- unknown log formats degrade to verbatim fallback — never data loss.

## Security

Archives are deserialized through a **restricted loader**: the container holds
only primitive built-in types, and the unpickler refuses every class lookup
(`find_class` raises). Opening an untrusted or tampered `.hcc` archive therefore
cannot execute code — it fails with `forbidden object in archive: ...`.
This is covered by an automated test:

```bash
python3 tests/test_roundtrip.py
```

## License

MIT — see [Licence.txt](Licence.txt).

## Repository layout

```
hcclog.py                    the tool (single-file core implementation)
tests/test_roundtrip.py      bit-exact + malicious-archive tests (run in CI)
benchmarks/                  dataset fetcher + measurement harness + summarizer + raw paper results
examples/sample.log          tiny sample input
CITATION.cff                 citation metadata
```

## Citation

If you use HCCLog, please cite the accompanying SoftwareX article and/or the archived
release (`CITATION.cff`). A Zenodo DOI for release v2.0.1 will be added here once minted.
