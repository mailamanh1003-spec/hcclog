#!/usr/bin/env python3
"""Ablation of HCCLog through its own command line: every row is a real archive, restored and compared.

usage: ablation.py <hcclog.py> <input.log> <out.json> [--reps N] [--resume] [--index I,J] [--only NAME,NAME]
                   [--opts "--chunk-mb 256 --jobs 4"] [--workers N] [--tmp DIR] [--todo]
       ablation.py --list                                 the settings with their positions

Three groups of settings (--enc of the tool):
  build-up       starts from "columns only" (every field stored as text in its own column) and switches the
                 encoders on one at a time, ending at the default configuration
  leave-one-out  the default configuration with one encoder replaced by its earlier form or by plain text
  extra          every encoder in its v2.0 form (reproduces the size of a v2.0.1 archive to within 0.5 %: DS-2
                 111,984 against 112,503 bytes, DS-4 10,088,554 against 10,080,905)

Every setting is measured --reps times (default 1) by the protocol of bench.py (bench.measure): the compression
is one process, the restoration to a file is another, and the SHA-256 of the restored file is compared with that
of the input, which is read once before the first measurement. One setting runs at a time, and the repetitions
are interleaved (all settings once, then all again). The output file holds
  rows   one per setting, in the order of SETTINGS:
           size, payload              bytes of the archive (default back-end, zstd-10) and of the serialized
                                      columns before the back-end; the same in every repetition
           comp_s, comp_sd            wall-clock seconds of the compressing process, mean and sample standard
                                      deviation over the repetitions (0 for a single one)
           decomp_s, decomp_sd        the same for the restoring process
           comp_cpu_s, decomp_cpu_s   CPU seconds (user + system), mean
           comp_rss_MB, decomp_rss_MB peak resident memory of each process in MiB, the maximum over the repetitions
           stages                     the tool's own seconds per stage, mean (with --opts "--jobs N" they are
                                      sums over N processes that ran side by side, see bench.py; the file then
                                      says "stages_summed_over_processes": N)
           n                          number of repetitions
           ok                         every repetition restored the input exactly
  runs   one entry per setting and repetition, in the order in which they finished
  meta   the machine, the library versions and the tool
Two settings that pass the same --enc to the tool share their measurements. Print the result with
show_ablation.py. While it runs, what has been measured so far is in <out.json>.partial.

--resume continues <out.json> (or the .partial file of an interrupted run, if that holds more): the repetitions
it holds count, only the missing ones are run, and a setting that failed is tried again. --reps N then means
"until every setting has N repetitions". The file must come from the same input and the same hcclog.py. --index
(positions as printed by --list) and --only (parts of names) choose the settings to run now; the rows of the
others stay in the file. So a log can be measured one setting per call, each call under a lock of its own
(run_all.sh does that; the repetitions of a setting then follow each other directly). --todo prints the
positions of the chosen settings that <out.json> does not yet hold with --reps repetitions, one per line, and
exits without reading the input; of several settings that share their measurements it prints the first.

--opts adds options to "hcclog.py compress", e.g. the chunked mode for a log that does not fit into memory in
one piece. A file is written with one value of --opts only.

--workers N runs N settings at the same time. Sizes do not depend on it; the times do, so a file written with
N > 1 says "times_are_comparable": false and its times must not be quoted.
--tmp: scratch directory on a real disk with room for one restored copy of the input per worker (default: run/tmp
beside this script).
"""
import argparse, concurrent.futures, json, os, re, shlex, statistics, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bench  # noqa: E402
from bench import PY, measure, remove, sha256  # noqa: E402

NOPRED = 'ua=plain,ref=plain'
SETTINGS = [
    # group, name, --enc
    ('build-up', 'columns only (every field as text)', 'ts=text,host=text,size=text,status=text,high=text,low=text,' + NOPRED),
    ('build-up', '+ dictionaries: ident, user, method, protocol', 'ts=text,host=text,size=text,status=text,high=text,' + NOPRED),
    ('build-up', '+ dictionaries: request or URL, referrer, user-agent', 'ts=text,host=text,size=text,status=text,' + NOPRED),
    ('build-up', '+ dictionary: client host', 'ts=text,host=dict,size=text,status=text,' + NOPRED),
    ('build-up', '+ status as one byte', 'ts=text,host=dict,size=text,' + NOPRED),
    ('build-up', '+ timestamp as 1-byte deltas', 'host=dict,size=text,' + NOPRED),
    ('build-up', '+ host as recency rank', 'size=text,' + NOPRED),
    ('build-up', '+ size predicted from request and status', NOPRED),
    ('build-up', '+ user-agent predicted from the host', 'ref=plain'),
    ('build-up', '+ referrer predicted from the host = default', ''),
    ('leave-one-out', 'timestamp: unsigned one-byte deltas only (v3.0)', 'ts=delta8'),
    ('leave-one-out', 'timestamp: 8-byte deltas (v2.0)', 'ts=delta64'),
    ('leave-one-out', 'timestamp: text', 'ts=text'),
    ('leave-one-out', 'host: plain dictionary (v2.0)', 'host=dict'),
    ('leave-one-out', 'host: text', 'host=text'),
    ('leave-one-out', 'size: integer array (v2.0)', 'size=int'),
    ('leave-one-out', 'size: text', 'size=text'),
    ('leave-one-out', 'status: run lengths (v2.0)', 'status=rle'),
    ('leave-one-out', 'status: text', 'status=text'),
    ('leave-one-out', 'request or URL, referrer, user-agent: plain dictionary', 'high=dict'),
    ('leave-one-out', 'request or URL, referrer, user-agent: text', 'high=text'),
    ('leave-one-out', 'ident, user, method, protocol: text', 'low=text'),
    ('leave-one-out', 'user-agent: not predicted (v2.0)', 'ua=plain'),
    ('leave-one-out', 'referrer: not predicted (v2.0)', 'ref=plain'),
    ('leave-one-out', 'user-agent and referrer: not predicted', NOPRED),
    ('extra', 'all encoders as in v2.0', 'ts=delta64,host=dict,size=int,status=rle,' + NOPRED),
]


def notes(text):
    """Stage times and payload size from what the tool writes to standard error."""
    e = bench.hcclog_notes(text)
    m = re.search(r'payload=(\d+)', text)
    return {'stages': e.get('stages', {}), 'payload': int(m.group(1)) if m else None,
            'procs': e.get('stages_summed_over_processes', 1)}


def one(tool, inp, enc, opts, rep, tag, tmp, in_size, in_sha):
    """One setting, once: compress, restore, compare. -> an entry of "runs"."""
    arc = os.path.join(tmp, tag + '.hcc'); rest = os.path.join(tmp, tag + '.rest')
    try:
        e = measure(PY + [tool, 'compress', inp, arc] + opts + (['--enc', enc] if enc else []),
                    PY + [tool, 'decompress', arc, rest], arc, rest, in_size, in_sha, notes)
    finally:
        remove(arc, rest)
    r = {'enc': enc, 'rep': rep, 'at': time.strftime('%Y-%m-%d %H:%M:%S')}
    if 'error' in e:
        r['error'] = e['error'][-300:]
        return r
    r.update(size=e['out_size'], payload=e['payload'], stages=e['stages'], procs=e['procs'], ok=e['ok'])
    r.update((k, e[k]) for k in ('comp_s', 'comp_cpu_s', 'comp_rss_MB', 'decomp_s', 'decomp_cpu_s', 'decomp_rss_MB'))
    return r


def row(enc, runs):
    """All repetitions of one setting -> its entry of "rows"."""
    good = [r for r in runs if 'error' not in r]
    out = {'enc': enc}
    if good:
        def mean(key):
            return round(statistics.mean(r[key] for r in good), 3)

        def sd(key):
            return round(statistics.stdev(r[key] for r in good), 3) if len(good) > 1 else 0.0
        stages = {k: round(statistics.mean(r['stages'].get(k, 0.0) for r in good), 3) for k in good[0]['stages']}
        out.update(comp_s=mean('comp_s'), comp_sd=sd('comp_s'), stages=stages, payload=good[0]['payload'],
                   size=good[0]['size'], decomp_s=mean('decomp_s'), decomp_sd=sd('decomp_s'),
                   comp_cpu_s=mean('comp_cpu_s'), decomp_cpu_s=mean('decomp_cpu_s'),
                   comp_rss_MB=max(r['comp_rss_MB'] for r in good), decomp_rss_MB=max(r['decomp_rss_MB'] for r in good))
    out['n'] = len(good)
    errors = [r['error'] for r in runs if 'error' in r]
    if len({(r['size'], r['payload']) for r in good}) > 1:
        errors.append('the archive differs between repetitions: %s bytes' % sorted({r['size'] for r in good}))
    if errors:
        out['error'] = errors[0]
    out['ok'] = bool(good) and not errors and all(r['ok'] for r in good)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tool', nargs='?'); ap.add_argument('input', nargs='?'); ap.add_argument('out', nargs='?')
    ap.add_argument('--reps', type=int, default=1, help='repetitions of every setting (default 1)')
    ap.add_argument('--resume', action='store_true', help='keep what <out.json> holds and run only what is missing')
    ap.add_argument('--index', default='', help='comma-separated positions of the settings to run (see --list)')
    ap.add_argument('--only', default='', help='comma-separated substrings of setting names')
    ap.add_argument('--opts', default='', help='extra options for "hcclog.py compress"')
    ap.add_argument('--workers', type=int, default=1, help='settings run at the same time (default 1; more: sizes only)')
    ap.add_argument('--tmp', default=None, help='scratch directory on a real disk (default: run/tmp beside this script)')
    ap.add_argument('--list', action='store_true', help='print position, group, name and --enc of every setting')
    ap.add_argument('--todo', action='store_true', help='print the positions of the settings that <out.json> lacks, and exit')
    a = ap.parse_args()
    if a.list:
        for i, (g, n, enc) in enumerate(SETTINGS):
            print('%d\t%s\t%s\t%s' % (i, g, n, enc or '(default)'))
        return 0
    if not (a.tool and a.input and a.out):
        ap.error('<hcclog.py> <input.log> <out.json> are required')
    tool = os.path.abspath(a.tool); inp = os.path.abspath(a.input)
    workers = max(1, a.workers); reps = max(1, a.reps)
    only = [x for x in a.only.split(',') if x]
    index = {int(x) for x in a.index.split(',') if x.strip()}
    chosen = [s for i, s in enumerate(SETTINGS) if (not only or any(x in s[1] for x in only)) and (not index or i in index)]
    if not chosen:
        sys.exit('ablation.py: --index / --only select no setting (see --list)')
    encs = []
    for s in chosen:
        if s[2] not in encs:
            encs.append(s[2])
    old = {}
    if a.resume or a.todo:
        for path in (a.out, a.out + '.partial'):      # an interrupted run leaves a .partial file that holds more
            if os.path.isfile(path):
                with open(path) as f:
                    found = json.load(f)
                if len(found.get('runs', [])) > len(old.get('runs', [])) or not old:
                    old = found
    runs = [r for r in old.get('runs', []) if not ('error' in r and r['enc'] in encs)]    # a failure is tried again
    have = {enc: sum(1 for r in runs if r['enc'] == enc and 'error' not in r) for enc in encs}
    todo = [(rep, enc) for rep in range(reps) for enc in encs if rep >= have[enc]]
    if a.todo:
        for enc in encs:
            if have[enc] < reps:
                print(next(i for i, s in enumerate(SETTINGS) if s[2] == enc and s in chosen))
        return 0
    in_size = os.path.getsize(inp)
    tool_sha = sha256(tool)
    if old:
        differ = [k for k, v in (('in_size', in_size), ('tool_sha256', tool_sha), ('opts', a.opts)) if old.get(k, v) != v]
        if differ:
            print('ablation.py: %s was written with another input, hcclog.py or --opts (%s differ): not continued' % (
                a.out, ', '.join(differ)))
            return 2
    t0 = time.perf_counter()
    state = {'sha': old.get('sha256'), 'workers': max(workers, old.get('workers', 1)) if todo else old.get('workers', workers)}

    def result():
        by_enc = {}
        for r in runs:
            by_enc.setdefault(r['enc'], []).append(r)
        rows = [dict(row(enc, by_enc[enc]), group=g, name=n) for g, n, enc in SETTINGS if enc in by_enc]
        procs = max([r.get('procs', 1) for r in runs] or [1])
        out = {'input': os.path.basename(inp), 'in_size': in_size, 'sha256': state['sha'], 'tool_sha256': tool_sha,
               'opts': a.opts, 'workers': state['workers'], 'reps': max(reps, old.get('reps', 0)),
               'times_are_comparable': state['workers'] == 1, 'timing': 'cli-wall',
               'wall_s': round(old.get('wall_s', 0.0) + time.perf_counter() - t0, 1),
               'meta': meta, 'rows': rows, 'runs': runs}
        if procs > 1:
            out['stages_summed_over_processes'] = procs
        return out

    def write(path):
        with open(path + '.tmp', 'w') as f:
            json.dump(result(), f, indent=1)
        os.replace(path + '.tmp', path)

    def verdict():
        out = result()
        names = {s[1] for s in chosen}
        bad = [r['name'] for r in out['rows'] if r['name'] in names and (not r.get('ok') or r['n'] < reps)]
        bad += [s[1] for s in chosen if s[1] not in {r['name'] for r in out['rows']}]
        print('%s: %d of %d settings in the file, %d asked for now x %d, %s' % (
            a.out, len(out['rows']), len(SETTINGS), len(chosen), reps, 'all restored exactly' if not bad else 'FAILED: %s' % bad))
        return 1 if bad else 0

    meta = old.get('meta')
    if not todo:
        return verdict()
    in_sha = sha256(inp)              # also the one read of the input that fills the page cache before any timing
    if state['sha'] not in (None, in_sha):
        print('ablation.py: %s was written with another input (SHA-256 differs): not continued' % a.out)
        return 2
    state['sha'] = in_sha
    if meta is None:
        meta = dict(bench.versions(), started=time.strftime('%Y-%m-%d %H:%M:%S'),
                    tool=bench.tools(argparse.Namespace(new=tool, old=tool), [('hcclog3', '')]).get('hcclog3', {}))
    opts = shlex.split(a.opts)
    tmp = bench.scratch(a.tmp, 'ablation_')
    failed = set()

    def once(rep, enc):               # a setting that failed is not tried again before the next call
        if enc in failed:
            return None
        r = one(tool, inp, enc, opts, rep, 's%02d_%d' % (encs.index(enc), rep), tmp, in_size, in_sha)
        if 'error' in r:
            failed.add(enc)
        return r

    try:
        with concurrent.futures.ThreadPoolExecutor(workers) as ex:
            futs = [ex.submit(once, rep, enc) for rep, enc in todo]
            try:
                for fu in concurrent.futures.as_completed(futs):
                    r = fu.result()
                    if r is None:
                        continue
                    runs.append(r)
                    print('%-60s rep%d  %s' % (r['enc'] or '(default)', r['rep'], '%s B  comp %.2fs  decomp %.2fs  ok=%s' % (
                        format(r['size'], ','), r['comp_s'], r['decomp_s'], r['ok']) if 'error' not in r else 'ERROR ' + r['error']),
                          flush=True)
                    write(a.out + '.partial')
            except BaseException:     # interrupted: the settings that still wait must not run before we leave
                for fu in futs:
                    fu.cancel()
                raise
    finally:
        try:
            os.rmdir(tmp)
        except OSError:
            pass
    write(a.out)
    remove(a.out + '.partial')
    return verdict()


if __name__ == '__main__':
    sys.exit(main())
