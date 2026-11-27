#!/usr/bin/env python3
"""Ratio / time sweep: HCCLog and general-purpose compressors across their levels.

usage:
  bench.py --name nasa_aug95 --input data/ds3_nasa_aug95.log --out results/sweep.jsonl
           [--reps 3] [--jobs "hcclog3=cli,hcclog=cli,zstd=10,ppmd=H:8:256"] [--tmp DIR]
           [--new ../hcclog.py] [--old baseline/hcclog_v2_0_1.py]

Jobs (comma-separated, <codec>=<param>):
  hcclog3=cli              HCCLog 3.0 (--new) through its command line, default settings
  hcclog3=zstd:19  hcclog3=xz:6            ... with another back-end / level
  hcclog3=cli/c256/j4                      ... cut into 256 MiB pieces compressed by 4 processes
  hcclog=cli               the previous release, HCCLog 2.0.1 (--old), through its command line
  hcclog=<level>           the same code with another zstd back-end level (via hcc_level.py), e.g. hcclog=19
  gzip=6  bzip2=9  xz=9e  zstd=19  zstd=19L27  brotli=11  ppmd=H:8:256   -> see codec.py

The labels are those of the measurements published with the article: "hcclog" is release 2.0.1 and
"hcclog3" is version 3.0.

Every job runs in its own process. One JSON line per job and repetition is appended to --out:
  comp_s / decomp_s   HCCLog: wall time of the command-line process (includes start-up and file I/O)
                      codecs: in-process time on in-memory data (excludes I/O); wall_s is the whole process
  comp_rss_MB         peak resident memory while compressing, in MiB. HCCLog: the whole process (with /jN: the
                      largest single process; the total is up to N times that).
                      codecs: at the end of compression, i.e. input buffer + output + the codec's own memory
  stages              hcclog3 only: seconds per stage as reported by the tool (summed over processes)
  ok                  round trip verified (SHA-256 for HCCLog, byte equality for codecs)
Summarise with summarize.py. Linux/macOS only (uses os.wait4).
"""
import argparse, hashlib, json, os, platform, re, shlex, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = [sys.executable] + shlex.split(os.environ.get('BENCH_PYFLAGS', ''))   # extra interpreter flags, normally none

DEFAULT_JOBS = ('hcclog3=cli,hcclog3=zstd:3,hcclog3=zstd:19,hcclog3=xz:6,'
                'hcclog=cli,hcclog=3,hcclog=19,'
                'gzip=1,gzip=6,gzip=9,bzip2=9,'
                'zstd=1,zstd=3,zstd=10,zstd=15,zstd=19,zstd=22,zstd=19L27,zstd=22L27,'
                'xz=0,xz=3,xz=6,xz=9,xz=9e,'
                'ppmd=H:6:16,ppmd=H:8:256,ppmd=H:16:1024,ppmd=H:32:1024,ppmd=I:8:256,'
                'brotli=5,brotli=9,brotli=11')


def run(cmd, capture=False):
    """Run cmd; return (exit code, stdout, stderr, wall s, cpu s, peak RSS MB)."""
    with tempfile.TemporaryFile() as errf:
        t0 = time.perf_counter()
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=errf)
        out = p.stdout.read() if capture else b''
        _, wstatus, ru = os.wait4(p.pid, 0)          # wait4 (not p.wait) to get the child's rusage
        wall = time.perf_counter() - t0
        if capture:
            p.stdout.close()
        errf.seek(0); err = errf.read()
    rc = os.WEXITSTATUS(wstatus) if os.WIFEXITED(wstatus) else -os.WTERMSIG(wstatus)
    p.returncode = rc                                # already reaped; keep Popen from waiting again
    rss = ru.ru_maxrss / (1024 * 1024 if sys.platform == 'darwin' else 1024)   # macOS reports bytes, Linux kB
    return rc, out, err, round(wall, 3), round(ru.ru_utime + ru.ru_stime, 3), round(rss, 1)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 22), b''):
            h.update(c)
    return h.hexdigest()


def job_old(param, a, tmp, in_size, in_sha):
    """The previous release (2.0.1). param: cli, or a zstd level for its back-end."""
    arc = os.path.join(tmp, 'x.hcc'); rest = os.path.join(tmp, 'x.rest')
    if param == 'cli':
        cmd = PY + [a.old, 'compress', a.input, arc]
    else:
        cmd = PY + [os.path.join(HERE, 'hcc_level.py'), a.old, str(int(param)), a.input, arc]
    rc, _, err, w, cpu, rss = run(cmd)
    if rc != 0:
        return {'error': err.decode(errors='replace')[-400:]}
    log = [l for l in err.decode(errors='replace').splitlines() if l.startswith('[hcclog]')]
    e = {'in_size': in_size, 'out_size': os.path.getsize(arc), 'comp_s': w, 'comp_cpu_s': cpu,
         'comp_rss_MB': rss, 'timing': 'cli-wall', 'log': log[-1] if log else ''}
    e['ratio'] = round(in_size / e['out_size'], 3)
    rc, _, err, w, cpu, rss = run(PY + [a.old, 'decompress', arc, rest])
    if rc != 0:
        return {'error': err.decode(errors='replace')[-400:]}
    e.update(decomp_s=w, decomp_rss_MB=rss, ok=(sha256(rest) == in_sha))
    os.remove(rest); os.remove(arc)
    return e


def job_new(param, a, tmp, in_size, in_sha):
    """HCCLog 3.0 through its command line. param: cli | zstd:<level> | xz:<preset>, then /c<MiB> and /j<n>."""
    arc = os.path.join(tmp, 'y.hcc'); rest = os.path.join(tmp, 'y.rest')
    parts = param.split('/')
    cmd = PY + [a.new, 'compress', a.input, arc]
    if parts[0] != 'cli':
        backend, level = parts[0].split(':')
        cmd += ['--backend', backend, '--level', level]
    for x in parts[1:]:
        cmd += [{'c': '--chunk-mb', 'j': '--jobs'}[x[0]], x[1:]]
    rc, _, err, w, cpu, rss = run(cmd)
    if rc != 0:
        return {'error': err.decode(errors='replace')[-400:]}
    text = err.decode(errors='replace').splitlines()
    log = [l for l in text if l.startswith('[hcclog]')]
    tim = [l for l in text if l.startswith('[hcclog-time]')]
    e = {'in_size': in_size, 'out_size': os.path.getsize(arc), 'comp_s': w, 'comp_cpu_s': cpu,
         'comp_rss_MB': rss, 'timing': 'cli-wall', 'log': log[-1] if log else '',
         'stages': {k: float(v) for k, v in re.findall(r'(\S+)=([0-9.]+)s', tim[-1])} if tim else {}}
    e['ratio'] = round(in_size / e['out_size'], 3)
    rc, _, err, w, cpu, rss = run(PY + [a.new, 'decompress', arc, rest])
    if rc != 0:
        return {'error': err.decode(errors='replace')[-400:]}
    e.update(decomp_s=w, decomp_rss_MB=rss, ok=(sha256(rest) == in_sha))
    os.remove(rest); os.remove(arc)
    return e


def job_codec(codec, param, a):
    rc, out, err, w, cpu, rss = run(PY + [os.path.join(HERE, 'codec.py'), codec, param, a.input], capture=True)
    if rc != 0:
        return {'error': err.decode(errors='replace')[-400:]}
    e = json.loads(out.decode().strip().splitlines()[-1])
    e.update(timing='in-process', wall_s=w, cpu_s=cpu, proc_rss_MB=rss)
    e['comp_rss_MB'] = e.pop('comp_peak_rss_MB', rss)
    return e


def versions():
    v = {'python': platform.python_version(), 'platform': platform.platform(), 'cpus': os.cpu_count()}
    try:
        import zstandard; v['zstandard'] = zstandard.__version__; v['libzstd'] = '.'.join(map(str, zstandard.ZSTD_VERSION))
    except Exception:
        pass
    for mod in ('brotli', 'pyppmd'):
        try:
            v[mod] = __import__(mod).__version__
        except Exception:
            pass
    try:
        with open('/proc/cpuinfo') as f:
            v['cpu'] = next(l.split(':', 1)[1].strip() for l in f if l.startswith('model name'))
    except Exception:
        pass
    return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--new', default=os.path.join(HERE, '..', 'hcclog.py'), help='hcclog.py under test, for hcclog3=... jobs')
    ap.add_argument('--old', default=os.path.join(HERE, 'baseline', 'hcclog_v2_0_1.py'),
                    help='hcclog.py of the previous release (2.0.1), for hcclog=... jobs')
    ap.add_argument('--name', required=True, help='dataset label written to the results')
    ap.add_argument('--input', required=True, help='raw log file')
    ap.add_argument('--out', required=True, help='results file (JSON lines, appended)')
    ap.add_argument('--jobs', default=DEFAULT_JOBS)
    ap.add_argument('--reps', type=int, default=1)
    ap.add_argument('--tmp', default=None, help='scratch directory (needs room for one restored copy of the input)')
    a = ap.parse_args()
    a.new = os.path.abspath(a.new); a.old = os.path.abspath(a.old); a.input = os.path.abspath(a.input)
    jobs = [tuple(j.strip().split('=', 1)) for j in a.jobs.split(',') if j.strip()]
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='hccbench_', dir=a.tmp)
    in_size = os.path.getsize(a.input); in_sha = sha256(a.input)

    def rec(e):
        with open(a.out, 'a') as f:
            f.write(json.dumps(e) + '\n')

    rec({'meta': dict(versions(), dataset=a.name, input=os.path.basename(a.input), in_size=in_size, sha256=in_sha,
                      started=time.strftime('%Y-%m-%d %H:%M:%S'))})
    try:
        for rep in range(a.reps):
            for codec, param in jobs:
                if codec == 'hcclog':
                    e = job_old(param, a, tmp, in_size, in_sha)
                elif codec == 'hcclog3':
                    e = job_new(param, a, tmp, in_size, in_sha)
                else:
                    e = job_codec(codec, param, a)
                e.update(dataset=a.name, codec=codec, param=param, rep=rep)
                rec(e)
                if 'error' in e:
                    print(f'{a.name} {codec}={param} rep{rep}: ERROR {e["error"]}', flush=True)
                else:
                    print(f'{a.name} {codec}={param} rep{rep}: {e["out_size"]:,} B  ratio {e["ratio"]:.2f}  '
                          f'comp {e["comp_s"]:.2f}s  decomp {e["decomp_s"]:.2f}s  ok={e["ok"]}', flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
