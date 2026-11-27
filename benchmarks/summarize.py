#!/usr/bin/env python3
"""Summarise bench.py / sevenzip.py results: one row per (dataset, codec, param), mean +- sample sd over repetitions.

usage: summarize.py results/sweep_all.jsonl [more.jsonl ...] [--csv sweep_all.csv]

Columns: compressed size, ratio (raw/compressed), compression time, compression speed (MB/s, 10^6 bytes),
decompression time, peak RSS of the compressing process (MiB), and whether every repetition round-tripped.
The CSV is what paper/derive_numbers.py and paper/make_figures.py read.
"""
import argparse, csv, json, statistics as st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+')
    ap.add_argument('--csv', default=None)
    a = ap.parse_args()
    groups = {}
    for path in a.files:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line.startswith('{'):
                    continue
                e = json.loads(line)
                if 'meta' in e:
                    continue
                if 'error' in e:
                    print('ERROR', e.get('dataset'), e.get('codec'), e.get('param'), e['error'][-200:])
                    continue
                groups.setdefault((e['dataset'], e['codec'], e['param']), []).append(e)

    def ms(vals):
        vals = [v for v in vals if v is not None]
        if not vals:
            return float('nan'), 0.0
        return st.mean(vals), (st.stdev(vals) if len(vals) > 1 else 0.0)

    rows = []
    for (ds, codec, param), es in groups.items():
        comp = [e.get('comp_s', e.get('comp_wall_s')) for e in es]
        dec = [e.get('decomp_s', e.get('decomp_wall_s')) for e in es]
        rss = [x for x in (e.get('comp_rss_MB', e.get('rss_MB')) for e in es) if x is not None]
        cm, cs = ms(comp); dm, dsd = ms(dec)
        e0 = es[0]
        rows.append(dict(dataset=ds, codec=codec, param=param, n=len(es), in_size=e0['in_size'],
                         out_size=e0['out_size'], ratio=round(e0['in_size'] / e0['out_size'], 3),
                         comp_s=round(cm, 3), comp_sd=round(cs, 3),
                         comp_MBps=round(e0['in_size'] / 1e6 / max(cm, 1e-9), 2),
                         decomp_s=round(dm, 3), decomp_sd=round(dsd, 3),
                         decomp_MBps=round(e0['in_size'] / 1e6 / max(dm, 1e-9), 2),
                         rss_MB=round(max(rss), 1) if rss else None, ok=all(e['ok'] for e in es)))
    print(f"{'dataset':14s} {'codec':7s} {'param':10s} {'n':>2s} {'size (B)':>14s} {'ratio':>7s} "
          f"{'comp s':>16s} {'MB/s':>8s} {'decomp s':>15s} {'RSS MB':>8s}  ok")
    for r in rows:
        rss_txt = f"{r['rss_MB']:>8.0f}" if r['rss_MB'] is not None else f"{'-':>8s}"
        print(f"{r['dataset']:14s} {r['codec']:7s} {r['param']:10s} {r['n']:>2d} {r['out_size']:>14,d} {r['ratio']:>7.2f} "
              f"{r['comp_s']:>9.2f} ±{r['comp_sd']:>5.2f} {r['comp_MBps']:>8.1f} {r['decomp_s']:>8.2f} ±{r['decomp_sd']:>5.2f} "
              f"{rss_txt}  {r['ok']}")
    if a.csv and rows:
        with open(a.csv, 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
        print('wrote', a.csv)


if __name__ == '__main__':
    main()
