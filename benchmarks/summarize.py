#!/usr/bin/env python3
"""Summarise bench.py / sevenzip.py / logtools.py results: one row per (dataset, codec, param), mean +- sample sd
over the repetitions.

usage: summarize.py results/sweep_*.jsonl [more.jsonl ...] [--csv sweep_all.csv]

Columns: number of repetitions (n), compressed size, ratio (raw/compressed), compression time, compression speed
(MB/s, 10^6 bytes), decompression time, peak RSS of the compressing process (MiB), and whether every repetition
round-tripped; then, added later and therefore last in the CSV: peak RSS of the restoring process
(decomp_rss_MB), mean CPU time of the compressing and of the restoring process (comp_cpu_s, decomp_cpu_s; user +
system, all threads and child processes), how the times were taken (timing: "cli-wall" = whole processes,
"in-process" = library calls on data in memory, "mixed" = repetitions of both kinds, which must not be
averaged), the number of attempts that ended without a measurement (errors), and the number of repetitions
that the rule of the campaign asked for (planned; bench.py records it with every line). The memory columns are
the maximum over the repetitions. A column is empty where the result lines do not have the value.

n differs between rows on purpose: logs under 50 MB are measured more often, and a configuration whose first run
is slow is measured less often (bench.py --reps-slow). A row with n below planned is marked in the listing: its
measurement was interrupted. A configuration of which no attempt succeeded is listed with n = 0 and ok = False.
Rows keep the order in which the configurations first appear in the files. Any number of files can be given,
and a file may hold several "meta" lines (one per start of a script); a configuration whose lines are spread
over more than one file is reported, because such lines may come from different sessions. logtools.py measures
HCCLog once more beside the other log compressors; these lines get a row of their own, param "cli (logtools)",
and do not enter the means of bench.py.
"""
import argparse, csv, json, os, statistics as st

NEED = ('dataset', 'codec', 'param', 'in_size', 'out_size')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+')
    ap.add_argument('--csv', default=None)
    a = ap.parse_args()
    groups = {}; errors = {}; where = {}
    for path in a.files:
        script = None
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line.startswith('{'):
                    continue
                e = json.loads(line)
                if 'meta' in e:
                    script = e['meta'].get('script')            # recorded by logtools.py only
                    continue
                key = (e.get('dataset'), e.get('codec'), e.get('param'))
                if script == 'logtools.py' and key[1] == 'hcclog3':
                    key = key[:2] + ('%s (logtools)' % key[2],)
                if 'error' in e:
                    print('ERROR', *key, str(e['error'])[-200:])
                    if None not in key:
                        groups.setdefault(key, []); errors[key] = errors.get(key, 0) + 1
                    continue
                if any(k not in e for k in NEED):
                    print('SKIPPED (no %s)' % ', '.join(k for k in NEED if k not in e), line[:120])
                    continue
                groups.setdefault(key, []).append(e)
                where.setdefault(key, set()).add(os.path.basename(path))
    for key, files in where.items():
        if len(files) > 1:
            print('WARNING', *key, 'is measured in more than one file:', ', '.join(sorted(files)))

    def ms(vals):
        vals = [v for v in vals if v is not None]
        if not vals:
            return None, None
        return st.mean(vals), (st.stdev(vals) if len(vals) > 1 else 0.0)

    def r3(v):
        return None if v is None else round(v, 3)

    def top(es, *keys):          # maximum over the repetitions of the first of `keys` a line has
        vals = [x for x in (next((e[k] for k in keys if e.get(k) is not None), None) for e in es) if x is not None]
        return round(max(vals), 1) if vals else None

    def avg(es, key):
        vals = [e[key] for e in es if e.get(key) is not None]
        return round(st.mean(vals), 3) if vals else None

    def speed(size, seconds):
        return round(size / 1e6 / max(seconds, 1e-9), 2) if seconds is not None else None

    rows = []
    for (ds, codec, param), es in groups.items():
        if not es:               # every attempt failed
            rows.append(dict(dataset=ds, codec=codec, param=param, n=0, in_size=None, out_size=None, ratio=None,
                             comp_s=None, comp_sd=None, comp_MBps=None, decomp_s=None, decomp_sd=None, decomp_MBps=None,
                             rss_MB=None, ok=False, decomp_rss_MB=None, comp_cpu_s=None, decomp_cpu_s=None, timing='',
                             errors=errors[(ds, codec, param)], planned=None))
            continue
        cm, cs = ms([e.get('comp_s', e.get('comp_wall_s')) for e in es])
        dm, dsd = ms([e.get('decomp_s', e.get('decomp_wall_s')) for e in es])
        e0 = es[0]
        if len({e['out_size'] for e in es}) > 1:
            print('WARNING', ds, codec, param, 'compressed size differs between repetitions:',
                  sorted({e['out_size'] for e in es}), '- the first is listed')
        kinds = sorted({e.get('timing', '') for e in es})
        if len(kinds) > 1:
            print('WARNING', ds, codec, param, 'repetitions timed in different ways:', kinds)
        rows.append(dict(dataset=ds, codec=codec, param=param, n=len(es), in_size=e0['in_size'],
                         out_size=e0['out_size'], ratio=round(e0['in_size'] / max(e0['out_size'], 1), 3),
                         comp_s=r3(cm), comp_sd=r3(cs), comp_MBps=speed(e0['in_size'], cm),
                         decomp_s=r3(dm), decomp_sd=r3(dsd), decomp_MBps=speed(e0['in_size'], dm),
                         rss_MB=top(es, 'comp_rss_MB', 'rss_MB'), ok=all(e.get('ok') is True for e in es),
                         decomp_rss_MB=top(es, 'decomp_rss_MB'), comp_cpu_s=avg(es, 'comp_cpu_s'),
                         decomp_cpu_s=avg(es, 'decomp_cpu_s'), timing=kinds[0] if len(kinds) == 1 else 'mixed',
                         errors=errors.get((ds, codec, param), 0), planned=es[-1].get('planned')))

    def cell(v, fmt, width):
        return format(v, fmt) if v is not None else format('-', '>%ds' % width)

    print(f"{'dataset':14s} {'codec':8s} {'param':14s} {'n':>2s} {'size (B)':>14s} {'ratio':>7s} "
          f"{'comp s':>16s} {'MB/s':>8s} {'CPU s':>9s} {'RSS MB':>8s} {'decomp s':>15s} {'CPU s':>8s} {'RSS MB':>8s}  ok")
    for r in rows:
        print(f"{r['dataset']:14s} {r['codec']:8s} {r['param']:14s} {r['n']:>2d} {cell(r['out_size'], '>14,d', 14)} "
              f"{cell(r['ratio'], '>7.2f', 7)} {cell(r['comp_s'], '>9.2f', 9)} ±{cell(r['comp_sd'], '>5.2f', 5)} "
              f"{cell(r['comp_MBps'], '>8.1f', 8)} {cell(r['comp_cpu_s'], '>9.2f', 9)} {cell(r['rss_MB'], '>8.0f', 8)} "
              f"{cell(r['decomp_s'], '>8.2f', 8)} ±{cell(r['decomp_sd'], '>5.2f', 5)} "
              f"{cell(r['decomp_cpu_s'], '>8.2f', 8)} {cell(r['decomp_rss_MB'], '>8.0f', 8)}  {r['ok']}"
              f"{'' if r['timing'] in ('cli-wall', '') else '  [' + r['timing'] + ']'}"
              f"{'  [%d failed attempt(s)]' % r['errors'] if r['errors'] else ''}"
              f"{'  [%d of %d repetitions]' % (r['n'], r['planned']) if r['planned'] and r['n'] < r['planned'] else ''}")
    if a.csv and rows:
        with open(a.csv, 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
        print('wrote', os.path.basename(a.csv))         # the listing is kept with the results: no paths of this machine


if __name__ == '__main__':
    main()
