#!/usr/bin/env python3
"""How often a line resembles an earlier line of the same length, which is what LogLite relies on.

usage: similar_lines.py --out FILE.json NAME=LOG [NAME=LOG ...]

LogLite codes a line against one of the last k lines of the same length (its window, by default k = 8): against the
nearest that agrees with it in at least 85% of the characters or, if none does, against the most similar of them. Its
authors give the share of the lines for which there is such a line for every log of their evaluation (PSL in Table 1 of
"LogLite: Lightweight plug-and-play streaming log compression", PVLDB 18(11), 2025, for k = 2 to 32). This script
computes the same share for other logs. For the Apache error log that the repository of LogLite holds
(scripts/datasets/Apache.log) it gives the values of that table: 93.5, 94.4, 95.1, 95.8, and 96.4%.
Needs numpy, and about four times the size of the log as memory.
"""
import json, os, sys
import numpy as np

WINDOWS = (2, 4, 8, 16, 32)
THRESHOLD = 0.85
BLOCK = 1 << 24                         # bytes that are compared at a time


def shares(path):
    with open(path, 'rb') as f:
        lines = f.read().split(b'\n')
    if not lines[-1]:                   # behind the last line feed
        lines.pop()
    by_length = {}
    for s in lines:
        by_length.setdefault(len(s), []).append(s)
    total = len(lines)
    del lines
    found = np.zeros(max(WINDOWS) + 1, dtype=np.int64)          # found[q]: the nearest similar line is q lines back
    for size, group in by_length.items():
        if size == 0:                   # an empty line equals the empty line before it
            found[1] += len(group) - 1
            continue
        m = np.frombuffer(b''.join(group), np.uint8).reshape(len(group), size)
        left = np.arange(1, len(group))
        for q in range(1, max(WINDOWS) + 1):
            left = left[left >= q]
            if not len(left):
                break
            step = max(1, BLOCK // size)
            hit = np.concatenate([(m[r] == m[r - q]).sum(axis=1) / size >= THRESHOLD
                                  for r in (left[i:i + step] for i in range(0, len(left), step))])
            found[q] += int(hit.sum())
            left = left[~hit]
    return {'lines': total, 'lengths': len(by_length),
            'similar_pct': {str(k): round(100.0 * int(found[1:k + 1].sum()) / total, 2) for k in WINDOWS}}


def main():
    if '--out' not in sys.argv or len(sys.argv) < 4:
        print(__doc__.strip())
        return 2
    i = sys.argv.index('--out')
    out, args = sys.argv[i + 1], sys.argv[1:i] + sys.argv[i + 2:]
    res = {'threshold': THRESHOLD, 'windows': list(WINDOWS), 'logs': {}}
    for a in args:
        name, path = a.split('=', 1)
        r = res['logs'][name] = dict(shares(path), in_size=os.path.getsize(path))
        print('%-16s %9d lines of %4d lengths; similar line among the last %s: %s%%' % (
            name, r['lines'], r['lengths'], ', '.join(map(str, WINDOWS)), ', '.join('%.1f' % v for v in r['similar_pct'].values())))
    with open(out, 'w') as f:
        json.dump(res, f, indent=1)
        f.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
