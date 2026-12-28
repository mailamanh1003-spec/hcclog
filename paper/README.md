# Tables and figures of the article

Everything here is derived from the measurements in `benchmarks/results/paper-2026-12/`
(see `benchmarks/README.md` for how that directory is produced).

| File | Content | Made by |
|---|---|---|
| `tables.json` | every number and every table row of the article, by name | `derive_numbers.py` |
| `tables.txt` | the same as text, for reading | `derive_numbers.py` |
| `fig1_pipeline.png` | Figure 1: the pipeline | `make_pipeline.py` |
| `fig2_tradeoff.png` | Figure 2: compression ratio against compression time, the levels of every tool, DS-1 and DS-3 | `make_figures.py` |
| `fig3_restore.png` | Figure 3: compression ratio against the processor time of restoration, DS-1 | `make_figures.py` |
| `fig4_scaling.png` | Figure 4: compression time and peak memory of HCCLog on prefixes of DS-1, in one piece and in pieces | `make_figures.py` |
| `../README.md` | the README of the repository; its text is in `readme_template.md`, with placeholders for the numbers | `derive_numbers.py` |

`composition.py` measures what an archive consists of (the share of each field); its results are the files
`composition*.json` in the results directory. The figure scripts also write `.pdf` files (and an `.svg` file for
Figure 1), which are not kept in the repository.

## Regenerating

`derive_numbers.py` needs only Python 3.8 or later, the figures need `matplotlib`; `composition.py` needs
`zstandard` and the logs. From the root of the repository:

```bash
R=benchmarks/results/paper-2026-12
python3 paper/derive_numbers.py $R paper/tables.json --text paper/tables.txt --readme paper/readme_template.md:README.md
python3 paper/make_pipeline.py paper
python3 paper/make_figures.py  $R paper
```

## How the numbers reach the text

The manuscript is written with named placeholders. `derive_numbers.py` computes each named value from the result
files and writes it to `tables.json`; no measured value of a table or figure is typed by hand. Four things are
worth knowing:

- **Provisional values.** Times and memory depend on the machine. While `env.json` of the results directory says
  `"provisional": true` (a campaign that was not run on the machine the article describes, or with fewer
  repetitions than planned), every such value is written with a leading `~` and is highlighted in the typeset
  manuscript. Sizes, ratios, entropies and fidelity outcomes are never provisional: they are the same on every
  machine. `--final` overrides the flag.
- **Statements made in words.** Where the text says something like "smaller on every log", the script checks it
  against the results and lists the statements that no longer hold under `claims_not_supported`. If that list is
  not empty, the text has to change.
- **Missing results.** A block of numbers whose result file does not exist yet is skipped and listed under
  `missing`, so the script also runs on a partial campaign.
- **Constants.** The published results of earlier work that the article compares with (bits per character on the
  file FP) and the size of the deposit of DS-5 are constants in `derive_numbers.py`, with their sources in the
  comments. One result in the text is not in the results directory: the preliminary test in which the status is
  merged with the request and the response size, which the article marks as such.

## Reading the figures

Colour is used for the three log compressors only: HCCLog blue, CLP orange, LogReducer green. The
general-purpose compressors are grey and are told apart by the shape of the marker and by a label on the curve,
so the figures remain readable in black and white. The settings of one compressor are joined by a line in the
order of its levels. A hollow marker means that the archive does not restore the log byte for byte.
