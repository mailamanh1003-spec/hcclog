# Tables and figures of the article

Everything here is derived from the measurements in `benchmarks/results/paper-2026-11/`.

| File | Content | Made by |
|---|---|---|
| `tables.txt`, `tables.json` | Tables 2 to 5 and the percentages and factors quoted in the text | `derive_numbers.py` |
| `fig1_pipeline.png` | Figure 1: the pipeline | `make_pipeline.py` |
| `fig2_tradeoff_ds1.png` | Figure 2: compression ratio against compression speed on the 3.5 GB log | `make_figures.py` |
| `fig3_tradeoff_small.png` | Figure 3: the same for the three smaller logs | `make_figures.py` |
| `composition.txt` | what an archive consists of, for DS-2, DS-3 and DS-4 | `composition.py` |

To regenerate them (Python 3 with matplotlib; `composition.py` also needs `zstandard` and the datasets):

```bash
python3 paper/derive_numbers.py benchmarks/results/paper-2026-11 paper/tables.json > paper/tables.txt
python3 paper/make_pipeline.py paper
python3 paper/make_figures.py  benchmarks/results/paper-2026-11 paper
python3 paper/composition.py . benchmarks/data/ds2_apache_logs.txt benchmarks/data/ds3_nasa_aug95.log \
        benchmarks/data/ds4_nasa_jul95.log > paper/composition.txt
```

The figure scripts also write `.pdf` and `.svg` versions next to the `.png` files.

Reading Figures 2 and 3: blue is HCCLog 3.0, orange is HCCLog 2.0.1, grey are the general-purpose
compressors, told apart by marker shape and by the label on each curve. Filled markers mean one process or
thread, hollow markers several.

`composition.txt` backs the remark in Section 3 of the article that about half of the DS-2 archive is the
text of the distinct URLs, referrers, user agents and host names, against about one eighth on DS-3 and DS-4.
