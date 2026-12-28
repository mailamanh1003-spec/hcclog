#!/usr/bin/env python3
"""How time and memory of HCCLog grow with the size of the log: prefixes of one large file.

usage:
  scaling.py --name ds1_kaggle --input data/ds1_access.log --out results/scaling_ds1_kaggle.json
             [--fractions 0.0625,0.125,0.25,0.5,1] [--reps 3] [--opts "--chunk-mb 256 --jobs 4"]
             [--resume] [--todo] [--new ../hcclog.py] [--tmp DIR]

For every fraction f the first f * size bytes of the input, extended to the end of the line in which the cut
falls, are written to a file in --tmp; a prefix of a log is itself a log (its first hours or days). That file is
compressed and restored by hcclog.py exactly as bench.py measures it (bench.measure: each step a process of its
own, wall-clock time of the whole process, peak resident memory from wait4, SHA-256 of the restored file
compared with the prefix). The whole file (fraction 1) is used as it is, without a copy.

--opts adds options to the compress command, so the same measurement can be made for the chunked mode.

The output holds one row per fraction (bytes, lines, SHA-256, archive size, ratio, and over the repetitions the
mean and sample standard deviation of the compression and decompression times and the largest peak memory of
each), and least-squares lines  y = a + b * gigabytes  for the two times and the two memories with their
coefficients of determination. The fit describes these measurements; it is not a model of the tool.
"stages" are the tool's own seconds per stage (mean). With --opts "--jobs N" the pieces are timed inside N worker
processes that run side by side, so the stage times are then sums over processes and can exceed comp_s; the row
and the file say so with "stages_summed_over_processes": N.

--resume keeps the rows that --out already holds and measures, of the fractions asked for, only those that the
file lacks or holds with fewer than --reps repetitions (such a row is measured anew and replaced); the fits are
made over all rows. The file must come from the same input, hcclog.py and --opts. So the fractions of a large
log can be measured one per call, each call under a lock of its own (run_all.sh). --todo prints the fractions
that --resume would measure, one per line, and exits without reading the input.

Needs free memory for the largest prefix (without --opts 0.55 to 0.85 times its size) and, in --tmp, room for
the largest prefix below the whole file plus one restored copy of the whole file. --tmp must be on a real disk
(default: run/tmp beside this script), not on a RAM disk such as /tmp on many systems.
"""
import argparse, json, os, shlex, shutil, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bench                                # the measurement protocol: run(), measure(), hcclog_notes()


def prefix(src, dst, want):
    """Copy the first `want` bytes of src, and the rest of the line the cut falls in, to dst. -> (bytes, lines)"""
    n = lines = 0
    with open(src, 'rb') as f, open(dst, 'wb') as g:
        while n < want:
            block = f.read(min(1 << 22, want - n))
            if not block:
                break
            g.write(block); n += len(block); lines += block.count(b'\n')
        if n and not block.endswith(b'\n'):
            tail = f.readline()
            g.write(tail); n += len(tail); lines += tail.count(b'\n')
            if tail and not tail.endswith(b'\n'):
                lines += 1                  # the file ends without a line feed
    return n, lines


def count_lines(path):
    lines = 0; last = b'\n'
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 22), b''):
            lines += block.count(b'\n'); last = block[-1:]
    return lines + (last != b'\n')


def mean_sd(v):
    m = sum(v) / len(v)
    sd = (sum((x - m) ** 2 for x in v) / (len(v) - 1)) ** 0.5 if len(v) > 1 else None
    return m, sd


def fit(xs, ys):
    """Least squares y = a + b x. -> {'a', 'b', 'r2'} (r2 is None when y does not vary)."""
    n = len(xs); mx = sum(xs) / n; my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs); sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    syy = sum((y - my) ** 2 for y in ys)
    if n < 2 or sxx == 0:
        return None
    b = sxy / sxx; a = my - b * mx
    return {'a': a, 'b': b, 'r2': (1 - sum((y - a - b * x) ** 2 for x, y in zip(xs, ys)) / syy) if syy else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--name', required=True); ap.add_argument('--input', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--fractions', default='0.0625,0.125,0.25,0.5,1')
    ap.add_argument('--reps', type=int, default=3)
    ap.add_argument('--opts', default='', help='extra options for "hcclog.py compress"')
    ap.add_argument('--new', default=os.path.join(HERE, '..', 'hcclog.py'))
    ap.add_argument('--resume', action='store_true', help='keep the rows of --out, measure the fractions it lacks')
    ap.add_argument('--todo', action='store_true', help='print the fractions that --out lacks, and exit')
    ap.add_argument('--tmp', default=None, help='scratch directory on a real disk (default: run/tmp beside this script)')
    a = ap.parse_args()
    a.new = os.path.abspath(a.new); a.input = os.path.abspath(a.input)
    fractions = sorted(set(float(x) for x in a.fractions.split(',') if x.strip()))
    if not fractions or min(fractions) <= 0 or max(fractions) > 1:
        sys.exit('fractions must lie in (0, 1]')
    opts = shlex.split(a.opts)
    total = os.path.getsize(a.input)
    tool = bench.tools(argparse.Namespace(new=a.new, old=a.new), [('hcclog3', 'cli')]).get('hcclog3', {})
    kept = {}; old = {}
    if (a.resume or a.todo) and os.path.isfile(a.out):
        with open(a.out) as f:
            old = json.load(f)
        differ = [k for k, v in (('in_size', total), ('opts', a.opts), ('tool', tool)) if old.get(k) != v]
        if differ:
            print('scaling.py: %s was written with another input, hcclog.py or --opts (%s differ): not continued' % (
                a.out, ', '.join(differ)), file=sys.stderr if a.todo else sys.stdout)
            return 2
        kept = {r['fraction']: r for r in old.get('rows', [])}
    rows = []; bad = 0
    fractions = [fr for fr in fractions if kept.get(fr, {}).get('n', 0) < a.reps]       # what is still to measure
    if a.todo:
        for fr in fractions:
            print('%g' % fr)
        return 0
    if not fractions:
        print('%s: nothing to do, %s holds every fraction asked for' % (a.name, a.out))
        return 0
    tmp = bench.scratch(a.tmp, 'hccscale_')
    arc = os.path.join(tmp, 's.hcc'); rest = os.path.join(tmp, 's.rest'); part = os.path.join(tmp, 's.log')
    try:
        for fr in fractions:
            if fr == 1:
                path = a.input; size = total; lines = count_lines(path)
            else:
                size, lines = prefix(a.input, part, int(total * fr)); path = part
            sha = bench.sha256(path)        # also reads the file, so every run starts with it in the page cache
            runs = []
            for rep in range(a.reps):
                try:
                    e = bench.measure(bench.PY + [a.new, 'compress', path, arc] + opts,
                                      bench.PY + [a.new, 'decompress', arc, rest], arc, rest, size, sha, bench.hcclog_notes)
                finally:
                    bench.remove(arc, rest)
                if 'error' in e or not e.get('ok'):
                    bad += 1
                    print('%s fraction %g rep %d: FAILED %s' % (a.name, fr, rep, e.get('error', 'not restored exactly')), flush=True)
                    continue
                runs.append(e)
                print('%s fraction %g rep %d: %d B -> %d B  comp %.2fs %.0f MiB  decomp %.2fs %.0f MiB' % (
                    a.name, fr, rep, size, e['out_size'], e['comp_s'], e['comp_rss_MB'], e['decomp_s'], e['decomp_rss_MB']), flush=True)
            bench.remove(part)
            if not runs:
                continue
            c, csd = mean_sd([r['comp_s'] for r in runs]); d, dsd = mean_sd([r['decomp_s'] for r in runs])
            stages = {}
            for k in runs[0].get('stages', {}):
                stages[k] = round(sum(r['stages'].get(k, 0.0) for r in runs) / len(runs), 3)
            row = {'fraction': fr, 'bytes': size, 'lines': lines, 'sha256': sha, 'out_size': runs[0]['out_size'],
                   'sizes_equal': len(set(r['out_size'] for r in runs)) == 1,
                   'ratio': round(size / runs[0]['out_size'], 3), 'n': len(runs),
                   'comp_s': round(c, 3), 'comp_sd': None if csd is None else round(csd, 3),
                   'decomp_s': round(d, 3), 'decomp_sd': None if dsd is None else round(dsd, 3),
                   'comp_cpu_s': round(sum(r['comp_cpu_s'] for r in runs) / len(runs), 3),
                   'decomp_cpu_s': round(sum(r['decomp_cpu_s'] for r in runs) / len(runs), 3),
                   'comp_rss_MB': max(r['comp_rss_MB'] for r in runs),
                   'decomp_rss_MB': max(r['decomp_rss_MB'] for r in runs), 'stages': stages}
            if 'stages_summed_over_processes' in runs[0]:
                row['stages_summed_over_processes'] = runs[0]['stages_summed_over_processes']
            rows.append(row)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rows = sorted(rows + [r for fr, r in kept.items() if fr not in {x['fraction'] for x in rows}], key=lambda r: r['fraction'])
    gb = [r['bytes'] / 1e9 for r in rows]
    fits = {k: fit(gb, [r[k] for r in rows]) for k in ('comp_s', 'decomp_s', 'comp_rss_MB', 'decomp_rss_MB')} if len(rows) > 1 else {}
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    out = {'dataset': a.name, 'input': os.path.basename(a.input), 'in_size': total, 'opts': a.opts, 'tool': tool,
           'machine': bench.versions(), 'started': old.get('started', now), 'updated': now, 'timing': 'cli-wall',
           'rows': rows, 'fit_per_GB': fits,
           'note': 'fit: y = a + b * (bytes / 1e9), least squares over the rows; memory in MiB, time in seconds'}
    procs = max([r.get('stages_summed_over_processes', 1) for r in rows] or [1])
    if procs > 1:
        out['stages_summed_over_processes'] = procs
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    with open(a.out + '.tmp', 'w') as f:
        json.dump(out, f, indent=1)
    os.replace(a.out + '.tmp', a.out)
    print('wrote', a.out)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
