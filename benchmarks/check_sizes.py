#!/usr/bin/env python3
"""Compare compressed sizes in bench.py results with the sizes of the article's run.

usage: check_sizes.py [--brief] results/*.jsonl      (--brief: only mismatches and the summary line)

Sizes are deterministic, so with the same inputs and library versions (zstandard 0.25.0 / libzstd 1.5.7,
pyppmd 1.3.1) they must match byte for byte. The expected values are those in results/paper-2026-11/. A mismatch
on hcclog3=cli or hcclog=cli means the input file or hcclog.py is not the one the article used; a mismatch on
zstd / ppmd alone usually means another library version. Always exits 0 - it only reports.
"""
import json, sys

EXPECT = {
    # HCCLog 3.0.0 (zstandard 0.25.0 / libzstd 1.5.7)
    ('ds1_kaggle', 'hcclog3', 'cli'): 52241205, ('ds1_kaggle', 'hcclog3', 'zstd:3'): 61121428,
    ('ds1_kaggle', 'hcclog3', 'zstd:19'): 45472764,
    ('ds2_apache', 'hcclog3', 'cli'): 99001, ('ds2_apache', 'hcclog3', 'zstd:3'): 108479,
    ('ds2_apache', 'hcclog3', 'zstd:19'): 90761,
    ('ds3_nasa_aug95', 'hcclog3', 'cli'): 4636725, ('ds3_nasa_aug95', 'hcclog3', 'zstd:3'): 5021295,
    ('ds3_nasa_aug95', 'hcclog3', 'zstd:19'): 4188861,
    ('ds4_nasa_jul95', 'hcclog3', 'cli'): 5834295, ('ds4_nasa_jul95', 'hcclog3', 'zstd:3'): 6261045,
    ('ds4_nasa_jul95', 'hcclog3', 'zstd:19'): 5333042,
    # HCCLog 2.0.1
    ('ds1_kaggle', 'hcclog', 'cli'): 86179838, ('ds1_kaggle', 'hcclog', '19'): 73083578,
    ('ds2_apache', 'hcclog', 'cli'): 112503, ('ds2_apache', 'hcclog', '19'): 102694,
    ('ds3_nasa_aug95', 'hcclog', 'cli'): 7957587, ('ds3_nasa_aug95', 'hcclog', '19'): 6477211,
    ('ds4_nasa_jul95', 'hcclog', 'cli'): 10080905, ('ds4_nasa_jul95', 'hcclog', '19'): 8229661,
    # Zstandard (libzstd 1.5.7) and PPMd var.H (pyppmd 1.3.1)
    ('ds1_kaggle', 'zstd', '10'): 136937166, ('ds1_kaggle', 'zstd', '19'): 113411979,
    ('ds1_kaggle', 'ppmd', 'H:8:256'): 114807074, ('ds1_kaggle', 'ppmd', 'H:32:1024'): 74656111,
    ('ds2_apache', 'zstd', '10'): 146138, ('ds2_apache', 'zstd', '19'): 126844,
    ('ds2_apache', 'ppmd', 'H:8:256'): 98689, ('ds2_apache', 'ppmd', 'H:32:1024'): 87394,
    ('ds3_nasa_aug95', 'zstd', '10'): 12955863, ('ds3_nasa_aug95', 'zstd', '19'): 10380905,
    ('ds3_nasa_aug95', 'ppmd', 'H:8:256'): 8243764, ('ds3_nasa_aug95', 'ppmd', 'H:32:1024'): 7763641,
    ('ds4_nasa_jul95', 'zstd', '10'): 16051939, ('ds4_nasa_jul95', 'zstd', '19'): 12834933,
    ('ds4_nasa_jul95', 'ppmd', 'H:8:256'): 9982249, ('ds4_nasa_jul95', 'ppmd', 'H:32:1024'): 9512131,
}

BRIEF = '--brief' in sys.argv
seen = {}
for path in [a for a in sys.argv[1:] if a != '--brief']:
    try:
        f = open(path)
    except OSError:
        continue
    with f:
        for line in f:
            line = line.strip()
            if not line.startswith('{'):
                continue
            e = json.loads(line)
            if 'meta' in e or 'error' in e:
                continue
            seen[(e['dataset'], e['codec'], e['param'])] = (e['out_size'], e.get('ok'))

bad = compared = 0
for key in sorted(EXPECT):
    if key not in seen:
        continue
    compared += 1
    size, ok = seen[key]
    good = size == EXPECT[key] and ok
    bad += not good
    if good and BRIEF:
        continue
    print(f"check_sizes {'OK      ' if good else 'MISMATCH'} {key[0]:15s} {key[1]}={key[2]:10s} "
          f"got {size:>13,d}  expected {EXPECT[key]:>13,d}  round-trip ok={ok}")
if not seen:
    print('check_sizes: no results yet')
elif compared == 0:
    print('check_sizes: nothing to compare (no known dataset/job in these results)')
elif bad == 0:
    print(f'check_sizes: all {compared} known sizes match')
else:
    print(f'check_sizes: {bad} mismatch(es) - see the note at the top of check_sizes.py')
