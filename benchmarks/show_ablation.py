#!/usr/bin/env python3
"""Print the result of ablation.py.   usage: show_ablation.py results/ablation_<dataset>.json [...]"""
import json, sys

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
        print('\n  %-56s %14s %8s   %s' % (group, 'archive (B)', 'ratio', head))
        for r in sel:
            if 'size' not in r:
                print('  %-56s ERROR %s' % (r['name'], r.get('error', '?')[-80:])); continue
            base = prev if group == 'build-up' else default
            delta = '' if base is None else '%+7.1f %%' % (100.0 * (r['size'] - base) / base)
            print('  %-56s %14s %8.2f   %-10s %s' % (r['name'], format(r['size'], ','), n / r['size'], delta,
                                                    '' if r.get('ok') else 'NOT RESTORED EXACTLY'))
            if group == 'build-up':
                prev = r['size']
    print()
