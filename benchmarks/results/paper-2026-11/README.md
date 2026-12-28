# Measurements of release 3.0.0 (November 2026)

These files belong to HCCLog 3.0.0 and are kept as its record. The article now describes version 3.1.0 and uses
the measurements in `../paper-2026-12`. The two commands below work with the scripts of tag `v3.0.0`, not with
the present ones.

| File | Content |
|---|---|
| `sweep_all.jsonl` | every measurement: one `meta` line per block (dataset, library versions, start time), then one line per job and repetition |
| `sweep_all.csv` | `python3 benchmarks/summarize.py sweep_all.jsonl --csv sweep_all.csv`: mean per dataset, compressor and setting |
| `ablation_<dataset>.json` | archive size for each of the 25 encoder settings of `benchmarks/ablation.py` |
| `env.txt` | the machine and the versions |

Labels: `hcclog3` is HCCLog 3.0.0, the `hcclog.py` of tag `v3.0.0`
(SHA-256 `5c67998600fff0b3449d8a09d03663c1dab426b420c9ab1b49ddbde390e20868`); `hcclog` is release 2.0.1; the
other labels are explained in `benchmarks/README.md`.

Machine: Intel Xeon Platinum 8272CL (12 virtual cores, KVM), 62 GB RAM, Ubuntu 22.04.5, Python 3.10.12,
zstandard 0.25.0 (libzstd 1.5.7), brotli 1.2.1, pyppmd 1.3.1, 7-Zip 16.02.

The tables and figures of the first version of the article were derived from these files only, at tag `v3.0.0`:

```bash
python3 paper/derive_numbers.py benchmarks/results/paper-2026-11 paper/tables.json > paper/tables.txt
python3 paper/make_figures.py   benchmarks/results/paper-2026-11 paper
```

## Notes for reading the numbers

- The measurements were taken in three sessions (machine clock, UTC−5; the `started` field of every `meta`
  line): 25 November, 11:22 to 15:12, the general-purpose compressors and HCCLog 2.0.1; 26 November, 05:24
  to 06:37, HCCLog 2.0.1 and Zstandard level 10 again, and 7-Zip; 26 November, 10:20 to 11:12, HCCLog 3.0.0,
  followed by the ablation (until 11:33).
- The scripts ran one timing step at a time, with one exception: the DS-2 block of 25 November (general-purpose
  compressors and HCCLog 2.0.1 on the 2.4 MB sample, 98 s in total) overlapped with a size-only analysis job
  on other cores. DS-2 times are fractions of a second and appear only in the DS-2 panel of Figure 3; no
  DS-2 time is quoted in the text.
- The ablation ran four settings side by side, so only its sizes are used (`times_are_comparable: false`).
- Memory (`comp_rss_MB`, `decomp_rss_MB`, `rss_MB`) is in MiB; the article converts to decimal MB and GB.
- The same sessions also measured a pre-release build of version 3.0 in which the user agent and referrer
  were not yet predicted by default. Those rows are not used in the article and are left out of these files.
- The files were written by an earlier arrangement of the scripts in `benchmarks/` (the same measurement
  code under other file and option names); the layout of the result lines is unchanged.
