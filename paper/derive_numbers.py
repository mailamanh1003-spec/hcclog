#!/usr/bin/env python3
"""Tables 2 to 5 of the HCCLog paper and the numbers quoted in its text, from the benchmark results.

usage: derive_numbers.py <results directory> <out.json>
       e.g.  python3 paper/derive_numbers.py benchmarks/results/paper-2026-11 paper/tables.json > paper/tables.txt

The results directory holds sweep_all.csv (benchmarks/summarize.py) and ablation_<dataset>.json
(benchmarks/ablation.py), as benchmarks/run_all.sh leaves them. Prints the tables and writes them, with the
derived percentages and factors, to <out.json>. It expects a complete run (all four datasets, 7-Zip installed).
Memory is recorded by the benchmark in MiB (ru_maxrss); the paper uses decimal MB and GB, so it is converted here."""
import csv, json, os, sys

res, out = sys.argv[1], sys.argv[2]
R = {(r['dataset'], r['codec'], r['param']): r for r in csv.DictReader(open(os.path.join(res, 'sweep_all.csv')))}
DS = ['ds1_kaggle', 'ds2_apache', 'ds3_nasa_aug95', 'ds4_nasa_jul95']
assert all(r['ok'] == 'True' for r in R.values())
f = lambda k, c: float(R[k][c])
i = lambda k, c: int(R[k][c])

T = {}
# ---- Table 2: ratios, best tested setting per general-purpose compressor
fam = [('PPMd', [('ppmd', None), ('7z', 'ppmd')]), ('Zstandard', [('zstd', None)]),
       ('xz / LZMA2', [('xz', None), ('7z', 'lzma2')]), ('Brotli', [('brotli', None)]),
       ('bzip2', [('bzip2', None)]), ('gzip', [('gzip', None)])]
rows = []
for name, spec in [('HCCLog 3.0, default (Zstandard level 10)', ('hcclog3', 'cli')),
                   ('HCCLog 3.0, Zstandard level 19', ('hcclog3', 'zstd:19')),
                   ('HCCLog 3.0, xz preset 6', ('hcclog3', 'xz:6')),
                   ('HCCLog 2.0.1', ('hcclog', 'cli'))]:
    rows.append([name] + ['%.2f' % f((d,) + spec, 'ratio') for d in DS])
best_note = {}
for name, spec in fam:
    cells = []
    for d in DS:
        cand = [(float(r['ratio']), k[1], k[2]) for k, r in R.items()
                if k[0] == d and any(k[1] == c and (p is None or k[2].startswith(p)) for c, p in spec)]
        b = max(cand)
        cells.append('%.2f' % b[0]); best_note.setdefault(name, []).append('%s %s' % (b[1], b[2]))
    rows.append([name] + cells)
T['ratio'] = rows
T['ratio_best_settings'] = best_note
T['ratio_ppmd_7zip'] = ['%.2f' % f((d, '7z', 'ppmd:32:1024'), 'ratio') for d in DS]     # the row the manuscript shows for PPMd
# how close the library implementation of PPMd (order 32, 1 GB) is to 7-Zip's, in archive size
T['ppmd_library_vs_7zip_pct'] = [round(100.0 * (i((d, 'ppmd', 'H:32:1024'), 'out_size') / i((d, '7z', 'ppmd:32:1024'), 'out_size') - 1), 3) for d in DS]
# what the slowest settings add on the datasets where they were run (ratio gain over the best setting also run on DS-1)
T['slow_setting_gain_pct'] = {name: [round(100.0 * (f((d, c, hi), 'ratio') / f((d, c, lo), 'ratio') - 1), 1) for d in DS[1:]]
                              for name, c, lo, hi in (('zstd 22 over 19', 'zstd', '19', '22'), ('xz 9e over 6', 'xz', '6', '9e'), ('brotli 11 over 9', 'brotli', '9', '11'))}
rows.append(['Zstandard level 10 (HCCLog back-end)'] + ['%.2f' % f((d, 'zstd', '10'), 'ratio') for d in DS])

# ---- Table 3: DS-1 detail
d = 'ds1_kaggle'
spec = [('HCCLog 3.0, default', ('hcclog3', 'cli')), ('HCCLog 3.0, Zstandard level 19', ('hcclog3', 'zstd:19')),
        ('HCCLog 3.0, xz preset 6', ('hcclog3', 'xz:6')), ('HCCLog 2.0.1', ('hcclog', 'cli')),
        ('7-Zip, PPMd order 32', ('7z', 'ppmd:32:1024')), ('7-Zip, LZMA2 Ultra, 12 threads', ('7z', 'lzma2:9:mt')),
        ('Zstandard level 19', ('zstd', '19')), ('xz preset 6', ('xz', '6')), ('Brotli quality 9', ('brotli', '9')),
        ('Zstandard level 10', ('zstd', '10')), ('bzip2 level 9', ('bzip2', '9')), ('gzip level 9', ('gzip', '9'))]
T['ds1'] = [[n, '{:,}'.format(i((d,) + s, 'out_size')), '%.2f' % f((d,) + s, 'ratio'), '%.1f' % f((d,) + s, 'comp_s'),
             '%.1f' % f((d,) + s, 'comp_MBps'), '%.1f' % f((d,) + s, 'decomp_s'), R[(d,) + s]['n']] for n, s in spec]

# ---- Table 5: pieces and processes, DS-1
# whole file first, then by piece size (largest first) and number of processes; which configurations exist
# depends on the number of cores of the machine that ran the benchmark
chunked = sorted((k[2] for k in R if k[0] == d and k[1] == 'hcclog3' and k[2].startswith('cli/c')),
                 key=lambda p: (-int(p.split('/')[1][1:]), int(p.split('/')[2][1:])))
spec = [('whole file', 1, 'cli')] + [('%s MiB' % p.split('/')[1][1:], int(p.split('/')[2][1:]), p) for p in chunked]
T['pieces'] = [[n, str(j), '%.2f' % f((d, 'hcclog3', p), 'ratio'), '%.1f' % f((d, 'hcclog3', p), 'comp_s'),
                '%.0f' % f((d, 'hcclog3', p), 'comp_MBps'), '{:,.0f}'.format(f((d, 'hcclog3', p), 'rss_MB') * 1.048576),
                '%.1f' % f((d, 'hcclog3', p), 'decomp_s')] for n, j, p in spec]

# ---- Table 4: ablation
A = {x: json.load(open(os.path.join(res, 'ablation_%s.json' % x))) for x in DS}
for x in DS:
    assert all(r['ok'] for r in A[x]['rows'])
names = [r['name'] for r in A[DS[0]]['rows'] if r['group'] == 'build-up']
size = {x: {r['name']: r['size'] for r in A[x]['rows']} for x in DS}
insz = {x: A[x]['in_size'] for x in DS}
T['buildup'] = [[n] + ['%.2f' % (insz[x] / size[x][n]) for x in DS] for n in names]
default = names[-1]
loo = [r['name'] for r in A[DS[0]]['rows'] if r['group'] != 'build-up']
T['loo'] = [[n] + ['%+.1f' % (100.0 * (size[x][n] - size[x][default]) / size[x][default]) for x in DS] for n in loo]

# ---- numbers quoted in the prose
N = {}
for x in DS:
    a = i((x, 'hcclog3', 'cli'), 'out_size'); p = i((x, '7z', 'ppmd:32:1024'), 'out_size'); z = i((x, 'zstd', '10'), 'out_size')
    xz = i((x, 'hcclog3', 'xz:6'), 'out_size'); old = i((x, 'hcclog', 'cli'), 'out_size')
    N[x] = {
        'default_vs_ppmd_pct': round(100.0 * (a - p) / p, 1), 'xz_vs_ppmd_pct': round(100.0 * (xz - p) / p, 1),
        'ppmd_vs_default_pct': round(100.0 * (p - a) / a, 1),
        'default_vs_zstd10_pct': round(100.0 * (a - z) / z, 1), 'zstd10_over_default': round(z / a, 2),
        'v3_vs_v2_pct': round(100.0 * (a - old) / old, 1),
        'comp_speedup_vs_v2': round(f((x, 'hcclog', 'cli'), 'comp_s') / f((x, 'hcclog3', 'cli'), 'comp_s'), 2),
        'mem_v2_MB': f((x, 'hcclog', 'cli'), 'rss_MB'), 'mem_v3_MB': f((x, 'hcclog3', 'cli'), 'rss_MB'),
        'comp_vs_7zppmd': round(f((x, '7z', 'ppmd:32:1024'), 'comp_s') / f((x, 'hcclog3', 'cli'), 'comp_s'), 2),
        'decomp_vs_7zppmd': round(f((x, '7z', 'ppmd:32:1024'), 'decomp_s') / f((x, 'hcclog3', 'cli'), 'decomp_s'), 2),
        'hcclog3_comp_s': f((x, 'hcclog3', 'cli'), 'comp_s'), 'hcclog3_decomp_s': f((x, 'hcclog3', 'cli'), 'decomp_s'),
        '7zppmd_comp_s': f((x, '7z', 'ppmd:32:1024'), 'comp_s'), '7zppmd_decomp_s': f((x, '7z', 'ppmd:32:1024'), 'decomp_s'),
        'zstd10_speed_over_hcclog3': round(f((x, 'zstd', '10'), 'comp_MBps') / f((x, 'hcclog3', 'cli'), 'comp_MBps'), 2),
        'buildup_gain_pred_ua_ref_ratio_pct': round(100.0 * (size[x][names[-3]] / size[x][names[-1]] - 1), 1),
        'columns_only_ratio': round(insz[x] / size[x][names[0]], 2), 'zstd10_ratio': f((x, 'zstd', '10'), 'ratio'),
        'v2_form_vs_v201_pct': round(100.0 * (size[x]['all encoders as in v2.0'] - old) / old, 2),
    }
# memory: the benchmark records ru_maxrss in MiB; the manuscript uses decimal units throughout
MiB = 1.048576
mem = lambda c, p: round(f(('ds1_kaggle', c, p), 'rss_MB') * MiB) if ('ds1_kaggle', c, p) in R else None
N['memory_MB'] = {
    'ds1_v3_comp': mem('hcclog3', 'cli'), 'ds1_v2_comp': mem('hcclog', 'cli'),
    'ds1_v3_c256_j1': mem('hcclog3', 'cli/c256/j1'), 'ds1_v3_c256_j8': mem('hcclog3', 'cli/c256/j8'),
    'ds1_7z_ppmd': mem('7z', 'ppmd:32:1024'), 'ds1_7z_lzma2mt': mem('7z', 'lzma2:9:mt'),
    'comp_over_input': {x: round(f((x, 'hcclog3', 'cli'), 'rss_MB') * MiB * 1e6 / int(R[(x, 'hcclog3', 'cli')]['in_size']), 2) for x in DS},
}
lines = {'ds1_kaggle': 10365152, 'ds2_apache': 10000, 'ds3_nasa_aug95': 1569898, 'ds4_nasa_jul95': 1891715}
for x in DS:
    N[x]['lines_per_s'] = round(lines[x] / f((x, 'hcclog3', 'cli'), 'comp_s'))
    N[x]['bytes_per_line'] = round(insz[x] / lines[x], 1)
T['numbers'] = N
json.dump(T, open(out, 'w'), indent=1)
for k in ('ratio', 'ds1', 'pieces', 'buildup', 'loo'):
    print('==', k)
    for r in T[k]:
        print('   ', ' | '.join(r))
print('== best settings'); [print('   ', k, v) for k, v in best_note.items()]
print('== PPMd by 7-Zip', T['ratio_ppmd_7zip'], ' library vs 7-Zip, %:', T['ppmd_library_vs_7zip_pct'])
print('== slow settings, ratio gain %:', T['slow_setting_gain_pct'])
print('== numbers'); [print('   ', k, json.dumps(v)) for k, v in N.items()]
