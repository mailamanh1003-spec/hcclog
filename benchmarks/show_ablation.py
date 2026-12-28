#!/usr/bin/env python3
"""Print the result of ablation.py.   usage: show_ablation.py results/ablation_<dataset>.json [...]

Per setting: archive size, ratio, change of the size (build-up: from the row above; otherwise from the default
configuration), wall-clock time of the compressing and of the restoring process as mean ± sample standard
deviation over n repetitions, and the peak resident memory of each process in MiB. Files written before the
times and the memory were recorded per repetition show "-" in those columns.
"""
import json, sys


def pm(r, key, sd):
    if key not in r:
        return '%17s' % '-'
    return '%9.2f ±%6.2f' % (r[key], r[sd]) if sd in r else '%9.2f %7s' % (r[key], '')


def mem(r, key):
    return '%10.0f' % r[key] if key in r else '%10s' % '-'


for path in sys.argv[1:]:
    with open(path) as f:
        d = json.load(f)
    n = d['in_size']
    rows = d['rows']
    default = next((r['size'] for r in rows if r['enc'] == '' and 'size' in r), None)
    print('%s  (%s bytes)%s' % (d['input'], format(n, ','), '' if d.get('times_are_comparable') else
                                '   [run with %d workers: times not comparable]' % d['workers']))
    prev = None
    for group, head in (('build-up', 'change from the row above'), ('leave-one-out', 'change from the default'),
                        ('extra', 'change from the default')):
        sel = [r for r in rows if r['group'] == group]
        if not sel:
            continue
        print('\n  %-56s %14s %8s   %-10s %17s %17s %10s %10s %3s' % (
            group, 'archive (B)', 'ratio', 'change', 'comp s', 'decomp s', 'comp MiB', 'decomp MiB', 'n'))
        print('  %-56s %14s %8s   %s' % ('', '', '', head))
        for r in sel:
            if 'size' not in r:
                print('  %-56s ERROR %s' % (r['name'], r.get('error', '?')[-80:])); continue
            base = prev if group == 'build-up' else default
            delta = '' if base is None else '%+7.1f %%' % (100.0 * (r['size'] - base) / base)
            print('  %-56s %14s %8.2f   %-10s %s %s %s %s %3s %s' % (
                r['name'], format(r['size'], ','), n / r['size'], delta, pm(r, 'comp_s', 'comp_sd'),
                pm(r, 'decomp_s', 'decomp_sd'), mem(r, 'comp_rss_MB'), mem(r, 'decomp_rss_MB'), r.get('n', '-'),
                '' if r.get('ok') else 'NOT RESTORED EXACTLY'))
            if group == 'build-up':
                prev = r['size']
    print()
