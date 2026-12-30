# Changelog

## v3.1.0 — 2026-12-29

Archive format 3 with two additions, each chosen member by member, and numbered pieces (`FORMAT.md`). v3.1.0 reads
every archive written by v3.0.0 and v2.0.x. v3.0.0 reads a v3.1.0 archive unless one of its members uses one of the two
additions, and then stops with an error instead of restoring it. The command line is unchanged.

### Smaller archives
- **Logs that are not in time order.** New signed one-byte timestamp code (`sdelta8`: differences of -127 to
  127 seconds in one byte). `--enc ts=auto`, the new default, picks for every member the code that needs fewer
  escapes, and the unsigned code of v3.0 on a tie. DS-2, whose entries are ordered by minute but not by
  second (49% of the differences between successive lines are negative): 99,001 -> 95,930 bytes. `ts=delta8` and
  `ts=sdelta8` force one code.
- **Logs in a format the parser does not know.** Lines kept verbatim used to cost sixteen bytes each (line
  number and length) before the final compression. When more than 1% of the lines of a member are verbatim they
  are now stored as runs of consecutive lines, without lengths. A log with a virtual-host field in front of
  every line, of which no line is parsed, was 18% to 25% larger than what Zstandard level 10 alone makes of it
  and is now within 0.3% of that (measured on DS-2, FP and the first 40 MB of DS-3 with such a prefix added).
- The columns of a log in time order with few verbatim lines are byte for byte those of v3.0.0. Its archive
  still differs by about 0.01% because the payload begins with the version and the encoder settings as text,
  which shifts the matches of the back-end. Archive sizes with the defaults (zstandard 0.25.0),
  v3.0.0 -> v3.1.0: DS-1 52,241,205 -> 52,243,571 bytes; DS-3 4,636,725 -> 4,637,242;
  DS-4 5,834,295 -> 5,833,608.

### Less memory
- **Fixed: memory grew with the number of pieces.** Three reference cycles (the two nested recursive functions
  that write and read the payload, and the dictionaries of the parser, whose default factory was a bound method
  of the dictionary itself) kept the data of a finished member alive until the next run of the cycle collector.
  They are gone, and a test checks that compressing and restoring leave no cyclic garbage. Peak resident
  memory on DS-1 (3.5 GB, one process, Python 3.13), v3.0.0 (one run) -> v3.1.0 (largest value of three runs):

  | mode | compress | restore |
  |---|---|---|
  | one piece | 2,244 -> 1,781 MiB | 2,387 -> 1,825 MiB |
  | `--chunk-mb 256` | 893 -> 354 MiB | no clear change: 250 to 325 MiB, varying from run to run |
  | `--chunk-mb 64` | 518 -> 155 MiB | 114 -> 117 MiB |

  The archives are the same, byte for byte, with and without the fix.

### Fixed
- **A time of day that does not exist, on the first or last day of the calendar, stopped the compressor.** A line
  dated `31/Dec/9999:23:59:60`, `31/Dec/9999:24:00:00` or `01/Jan/0001:-1:00:00` raised an error in the very test that
  decides whether a timestamp can be reproduced, and no archive was written for the whole log (v2.0.x and v3.0.0 behave
  in the same way). Such a line is now stored verbatim, like every other line with an impossible time.
- **A process that was killed made `--jobs` wait for ever**, for instance when memory ran out; so did any error, such as
  a full disk, in a program or shell that ignores SIGTERM. The tool now stops with an error, and if the main process is
  killed, the others end as well.
- **An input could be overwritten.** The unfinished output was called `<output>.part`, and a file that already had this
  name was lost, even if it was the input itself. The unfinished file is now always a new one,
  `<output>.<process number>.part`.
- **Missing pieces were not noticed.** An archive in pieces (`--chunk-mb`, `--jobs`) that had lost whole members, for
  example because its copy ended exactly between two of them, restored the remaining lines without an error. The
  members now carry their number and the number of pieces, a few bytes each, and an archive in which a piece is
  missing or out of place is refused. An archive in one piece is unchanged, and `cat` can still join complete archives.
- **Inputs that change while they are read.** A log that grows or is cut short in the meantime was archived in part,
  without a message. This is now an error. For an input that is not a file, such as a pipe, the message says so.
- **`--verify` checks the archive before it gets its final name.** An archive that failed the check used to be
  reported, but stayed under its name. Now it is deleted, and an older archive of that name is left untouched.
- **Outputs that are not files.** On `/dev/stdout` the closing message no longer follows the data. If standard output is
  redirected to a file, the data now goes to that file; the tool used to fail or, when run by root, to replace
  `/dev/stdout` itself. `--verify` with such an output, an empty name and, for an archive, the name `-` are refused.
- **Archives of v2.0.x that were joined with `cat`** were restored up to the end of the first one, without a message.
  Format 2 cannot be joined; such a file is now refused. (Archives of format 3 can be joined.) Bytes behind the xz stream
  of a member, which were ignored, are an error as well.
- An error of the back-end, for instance when memory runs out, is reported in one line, not as a traceback.
- **One line could take a gigabyte.** The regular expressions of the parser need over 400 bytes of memory for every
  escape sequence of a line until the line is matched. Lines of 256 KiB and more with 65,536 or more backslashes are
  now stored verbatim without a look at their fields.
- A time zone with a sign or a blank among its four digits (`+ 3 5`) is stored verbatim, as `FORMAT.md` describes it.

### Tests
- `tests/test_roundtrip.py`: 50 handcrafted edge cases under 24 encoder / back-end / chunking settings; times of day
  that do not exist, on the first and last days of the calendar; processes that are killed; inputs that change while
  they are read or that have the name of an unfinished output; missing, exchanged and repeated pieces; an archive that
  fails `--verify` is not kept; the choice between the two timestamp codes, per member, and their limits; both layouts
  of the verbatim lines, including a file without a single valid line, whose archive must stay within 1% and 300 bytes
  of what the back-end alone makes of it; no reference cycles; archives written by v3.0.0 are read.

### Benchmarks and article material
- Every tool is measured as whole processes that read and write files, under one protocol (`benchmarks/README.md`).
  New are the comparison with the log compressors CLP and LogReducer (`logtools.py`), a test of which tools restore
  difficult files byte for byte (`fidelity.py`), statistics of the fields (`field_stats.py`), prediction against
  merging of fields (`merge_probe.py`), the transform in front of other back-ends (`payload_backends.py`), the cost
  of verbatim lines (`verbatim_probe.py`) and the growth of time and memory with the log (`scaling.py`). Two logs
  were added: DS-5 (12.3 GB) and FP, the log file of the Maximum Compression benchmark (`fp_original.py` compares the
  copy that is measured with the original).
- Three more log compressors, LogShrink, LogLite, and Denum, run on the four logs up to 205 MB (`newer_tools.py`; the
  modules in `newer/` name every correction that a tool needed before it ran), and the archiver zpaq, whose strongest
  method mixes the predictions of many context models, on every log except DS-5 (`zpaqcli.py`) and behind the transform of
  HCCLog on the logs up to 205 MB (`payload_backends.py`). What zpaq makes of DS-5 is read from the archive in which that
  log is published (`zpaq_deposit.py`). `similar_lines.py` counts how often a line resembles one of the last lines of
  its length, on which LogLite relies.
- `merge_probe.py` compares prediction with merged columns that hold the same fields, in two forms, and can repeat the
  comparison under random orders of the columns; `merge_backends.py` repeats it with xz.
- The measurements of v3.1.0 are in `benchmarks/results/paper-2026-12/`. Those of v3.0.0 stay in
  `benchmarks/results/paper-2026-11/`; the scripts that belong to them are under the tag `v3.0.0`.
- `README.md` is generated from `paper/readme_template.md`, so that its numbers are those of the article.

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
  truncated archive or log behind under the final name.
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
