# Changelog

## v3.0.0 — 2026-11-27

Archive format 3. Archives written by v2.0.x are still read. The command line of v2.0 is unchanged
(`compress <in> <out>`, `decompress <in> <out>`); everything new is optional.

### Smaller archives
- New field encoders: the response size is predicted from the size the same request had last time with the
  same status; the user-agent and the referrer are predicted from what the same client host sent last time;
  timestamps are stored as one-byte deltas; the client host is stored as its rank among the 255 most recently
  seen hosts. The status takes one byte per line.
- `--backend xz` and `--level N` select the final compressor (default: Zstandard level 10, as before).
- Archive sizes with the defaults (zstandard 0.25.0), v2.0.1 -> v3.0.0:
  DS-1 86,179,838 -> 52,241,205 bytes; DS-2 112,503 -> 99,001; DS-3 7,957,587 -> 4,636,725;
  DS-4 10,080,905 -> 5,834,295.

### Faster, less memory
- The request is split by a linear scan instead of a three-part pattern; the quoted-field pattern no longer
  branches on every byte; the schema of the previous line is tried first. The parser returns exactly what the
  v2.0 patterns returned (checked on every test line), and a request made of many short tokens no longer takes
  seconds per line.
- Field values are replaced by dictionary indices while the file is read; v2.0 kept every field of every line
  as an object until the end.
- `--chunk-mb M` cuts the input at line ends into pieces of about M MiB that are compressed independently
  (bounded memory); `--jobs N` compresses the pieces with N processes. An archive is now a sequence of
  members, so archives can also be concatenated.

### Safer
- **Fixed: v2.0.x wrote archives it could not read back** when the only value of a dictionary was the empty
  string (for example a log whose only user-agent is `""`, or whose only CLF request is `""`); decompression
  failed with `IndexError`. Such archives are intact and v3.0.0 restores them.
- Fixed: a size field longer than 18 digits made v2.0.x fail during compression.
- Every member stores the length and CRC-32 of the text it holds, and the Zstandard frame carries its own
  checksum; decompression stops with an error if either does not match.
- Output is written under a temporary name and renamed when complete, so a failed run never leaves a
  truncated archive or log behind.
- `--verify` restores the archive (in memory, piece by piece) and compares it with the input, byte for byte,
  before reporting success.
- `decompress <archive> -` writes the restored log to standard output, e.g. to search an archive without
  restoring it to disk.
- Format 3 contains no pickle: the payload uses a small length-prefixed layout described in `FORMAT.md`
  (integers little-endian, so archives do not depend on the machine that wrote them). The restricted
  unpickler is kept only for reading format-2 archives.

### Tests
- `tests/test_roundtrip.py`: 48 handcrafted edge cases under 22 encoder / back-end / chunking settings,
  random files, the exact stored layout of a small log, the parser against the v2.0 patterns, format-2
  archives (including one v2.0.1 cannot read), damaged / truncated / tampered / malicious archives, the
  command line. Runs in a few seconds on Python 3.8 to 3.13.

### For ablation studies
- `--enc key=value,...` replaces individual encoders by their v2.0 form or by plain text
  (`ts`, `host`, `size`, `status`, `high`, `low`, `ua`, `ref`).

### Benchmarks and article material
- `benchmarks/` now holds the scripts used for the article on v3.0 (`run_all.sh` and its helpers), a copy of
  v2.0.1 as the baseline for comparison, and the measurements of November 2026 (`results/paper-2026-11/`).
  `paper/` derives the article's tables and figures from those measurements.
- The v2.0.1 benchmark scripts (`measure_v2.py`, the former `summarize.py`) and their results of August 2026
  were removed; they remain available under the tag `v2.0.1`.
- Continuous integration runs on Python 3.8, 3.10, 3.12 and 3.13, on the `ubuntu-24.04` image: `ubuntu-latest`
  is now Ubuntu 26.04, for which `actions/setup-python` has no Python 3.8 build. The workflow uses version 6
  of the checkout and setup-python actions, which run on Node 24 (Node 20 was removed from the runners in
  September 2026).

## v2.0.1 — 2026-08-18
- Security: archives are now loaded through a restricted unpickler that rejects any
  non-primitive object; opening an untrusted or tampered archive can no longer
  execute code (fails with `forbidden object in archive: ...`).
- Added automated tests (`tests/test_roundtrip.py`).

## v2.0.0 — 2026-08-17
- Initial public release: three-schema anchored byte-level parser (Combined+extra,
  Combined, Common Log Format), per-line EOL preservation, timezone-independent UTC
  delta-epoch encoding, smart dictionaries with raw overflow, verbatim fallback
  buffer, Zstandard level-10 container. Bit-exact restoration verified by SHA-256 on
  four public datasets.
