#!/usr/bin/env python3
"""Summarize benchmark measurements into the article's Table 1.

Usage: python3 summarize.py [results.json]   (default: results/v2_measure.paper-2026-08.json)
Prints, per dataset and method: compressed size, ratio, compression and decompression time as
mean ± sample standard deviation over the recorded runs, and n."""
import json, os, statistics, sys

RAW = {'DS-1': ('Kaggle web-server log', 3502440823), 'DS-2': ('apache_logs', 2370789),
       'DS-3': ('NASA Aug-1995', 167813770), 'DS-4': ('NASA Jul-1995', 205242368)}
METHODS = [('hcc2', 'HCCLog'), ('zstd10', 'zstd-10'), ('7z', '7-Zip')]

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                          'results', 'v2_measure.paper-2026-08.json')
data = json.load(open(path))


def ms(xs):
    return statistics.mean(xs), (statistics.stdev(xs) if len(xs) > 1 else 0.0)


print(f"{'Data source':22s} {'Method':8s} {'Size (B)':>14s} {'Ratio':>8s} {'Comp (s)':>18s} {'Decomp (s)':>18s}  n")
for ds, (name, raw) in RAW.items():
    for key, label in METHODS:
        runs = data.get(f'{key}_{ds}', [])
        if not runs:
            continue
        sizes = {r['size'] for r in runs}
        assert len(sizes) == 1, f'inconsistent sizes for {key}_{ds}'
        size = sizes.pop()
        c, cs = ms([r['comp_s'] for r in runs])
        d, dsd = ms([r['decomp_s'] for r in runs])
        bad = [r for r in runs if 'bit_exact' in r and not r['bit_exact']]
        flag = '' if not bad else '  BIT-EXACT FAILED'
        print(f"{name:22s} {label:8s} {size:>14,d} {raw / size:>7.2f}:1 {c:>9.3f} ± {cs:<6.3f} {d:>9.3f} ± {dsd:<6.3f}  {len(runs)}{flag}")
