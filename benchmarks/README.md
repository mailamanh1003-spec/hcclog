# Benchmarks

Reproduces every number reported in the SoftwareX article.

```bash
./download_datasets.sh          # fetches the 4 public datasets into ./data (~3.7 GB on disk)
python3 measure_v2.py v2small 5 # HCCLog on DS-2/3/4, 5 repetitions
python3 measure_v2.py v2ds1     # HCCLog on DS-1 (~7 min/run); run 3x for the paper's n=3
python3 measure_v2.py zstdpy    # Zstandard level-10 baseline (libzstd via python-zstandard)
python3 measure_v2.py sevenzip  # 7-Zip mx5 baseline (requires p7zip)
python3 summarize.py            # Table 1 of the article: mean ± sample SD, ratio, n per method/dataset
```

What is recorded per run: wall-clock compression and decompression time for every method;
peak resident memory, CPU utilization and a SHA-256 bit-exactness check for every HCCLog run.
Results accumulate in `results/v2_measure.json`. The raw measurements used in the article are
preserved in `results/v2_measure.paper-2026-08.json` (`summarize.py` reads that file by default),
recorded on a Linux workstation (Intel Xeon Platinum 8272CL, 12 vCPUs, 62 GB RAM, Linux, Python 3.10,
libzstd 1.5.7; HCCLog and zstd single-threaded, 7-Zip with its default multi-threading).
`results/v2_level19.paper-2026-08.json` holds the supplementary Zstandard level-19 backend
measurement (encoded payload size, level-10 vs level-19 container size, extra compression time).

Data sources: DS-1 Kaggle `eliasdabbas/web-server-access-logs`; DS-2 `apache_logs` from the
Elastic `examples` repository (Common Data Formats); DS-3/DS-4 NASA-HTTP traces (Aug/Jul 1995,
Internet Traffic Archive). `download_datasets.sh` verifies the expected byte sizes.
