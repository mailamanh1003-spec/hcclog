#!/usr/bin/env python3
"""Ablation of HCCLog 3.0 through its own command line: every row is a real archive, restored and compared.

usage: ablation.py <hcclog.py (3.0)> <input.log> <out.json> [--workers N] [--tmp DIR] [--only NAME,NAME]

Three groups of settings (--enc of the tool):
  build-up       starts from "columns only" (every field stored as text in its own column) and switches the
                 encoders on one at a time, ending at the default configuration
  leave-one-out  the default configuration with one encoder replaced by its v2.0 form or by plain text
  extra          every encoder in its v2.0 form (reproduces the size of a v2.0.1 archive to within a few hundred bytes)
For every setting: archive size (default back-end, zstd-10), the tool's own stage times, and whether the
restored log (read from the tool's standard output) has the SHA-256 of the input. Print the result with
show_ablation.py.

--workers N runs N settings at the same time. Sizes do not depend on it; the times do, so times measured with
N > 1 are marked and must not be quoted.
"""
import argparse, concurrent.futures, hashlib, json, os, re, shlex, subprocess, sys, tempfile, time

PY = [sys.executable] + shlex.split(os.environ.get('BENCH_PYFLAGS', ''))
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


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 22), b''):
            h.update(c)
    return h.hexdigest()


def one(tool, inp, enc, tmp, in_sha):
    tag = hashlib.md5(enc.encode()).hexdigest()[:10]
    arc = os.path.join(tmp, tag + '.hcc')
    r = {'enc': enc}
    try:
        t0 = time.perf_counter()
        p = subprocess.run(PY + [tool, 'compress', inp, arc] + (['--enc', enc] if enc else []), capture_output=True)
        r['comp_s'] = round(time.perf_counter() - t0, 3)
        if p.returncode:
            r['error'] = p.stderr.decode(errors='replace')[-300:]
            return r
        tim = [l for l in p.stderr.decode(errors='replace').splitlines() if l.startswith('[hcclog-time]')]
        r['stages'] = {k: float(v) for k, v in re.findall(r'(\S+)=([0-9.]+)s', tim[-1])} if tim else {}
        r['payload'] = int(re.search(r'payload=(\d+)', tim[-1]).group(1)) if tim else None
        r['size'] = os.path.getsize(arc)
        t0 = time.perf_counter()                 # restore to a pipe and hash it: no second copy of the log on disk
        p = subprocess.Popen(PY + [tool, 'decompress', arc, '-'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        h = hashlib.sha256()
        for c in iter(lambda: p.stdout.read(1 << 22), b''):
            h.update(c)
        err = p.stderr.read()
        if p.wait():
            r['error'] = err.decode(errors='replace')[-300:]
            return r
        r['decomp_s'] = round(time.perf_counter() - t0, 3)
        r['ok'] = h.hexdigest() == in_sha
    finally:
        if os.path.exists(arc):
            os.remove(arc)
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tool'); ap.add_argument('input'); ap.add_argument('out')
    ap.add_argument('--workers', type=int, default=1)
    ap.add_argument('--tmp', default=None)
    ap.add_argument('--only', default='', help='comma-separated substrings of setting names')
    a = ap.parse_args()
    tool = os.path.abspath(a.tool); inp = os.path.abspath(a.input)
    only = [x for x in a.only.split(',') if x]
    settings = [s for s in SETTINGS if not only or any(x in s[1] for x in only)]
    in_size = os.path.getsize(inp); in_sha = sha256(inp)
    encs = sorted({s[2] for s in settings}, key=lambda e: [s[2] for s in settings].index(e))
    tmp = tempfile.mkdtemp(prefix='ablation_', dir=a.tmp)
    res = {}
    t0 = time.perf_counter()
    try:
        with concurrent.futures.ThreadPoolExecutor(max(1, a.workers)) as ex:
            futs = {ex.submit(one, tool, inp, e, tmp, in_sha): e for e in encs}
            for fu in concurrent.futures.as_completed(futs):
                r = fu.result(); res[r['enc']] = r
                print('%-60s %s' % (r['enc'] or '(default)', r.get('size', r.get('error'))), flush=True)
    finally:
        try:
            os.rmdir(tmp)
        except OSError:
            pass
    out = {'input': os.path.basename(inp), 'in_size': in_size, 'sha256': in_sha, 'workers': a.workers,
           'times_are_comparable': a.workers <= 1, 'wall_s': round(time.perf_counter() - t0, 1),
           'rows': [dict(res[enc], group=g, name=n) for g, n, enc in settings]}
    with open(a.out, 'w') as f:
        json.dump(out, f, indent=1)
    bad = [r['name'] for r in out['rows'] if not r.get('ok')]
    print('wrote %s; %d settings, %s' % (a.out, len(out['rows']), 'all restored exactly' if not bad else 'FAILED: %s' % bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
