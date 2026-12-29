#!/usr/bin/env python3
"""Ratio / time sweep: HCCLog and general-purpose compressors across their levels, all measured in one way.

usage:
  bench.py --name ds3_nasa_aug95 --input data/ds3_nasa_aug95.log --out results/sweep_ds3_nasa_aug95.jsonl
           [--jobs "hcclog3=cli,hcclog=cli,zstd=10,7z=ppmd:32:1024"] [--reps 3] [--reps-slow 1] [--slow-s 600]
           [--resume] [--todo | --verdict] [--tmp DIR] [--new ../hcclog.py] [--old baseline/hcclog_v2_0_1.py]
           [--inprocess]
  bench.py --write-env results/env.json [--set KEY=VALUE ...] [--provisional 0|1] [--allow-change]

Jobs (comma-separated, <codec>=<param>):
  hcclog3=cli              the current HCCLog (--new, version 3) through its command line, default settings
  hcclog3=zstd:19  hcclog3=xz:6            ... with another back-end / level
  hcclog3=cli/c256/j4                      ... cut into 256 MiB pieces compressed by 4 processes
  hcclog=cli               release 2.0.1 of HCCLog (--old), through its command line
  hcclog=<level>           the same code with another zstd back-end level (via hcc_level.py), e.g. hcclog=19
  7z=lzma2:9  7z=ppmd:32:1024  7z=lzma2:9:mt4            the 7-Zip program -> see sevenzip.py
  zpaq=5  zpaq=58:f10  zpaq=5:f10:mt4                    the archiver zpaq -> see zpaqcli.py
  gzip=6  bzip2=9  xz=9e  zstd=19  zstd=22L31  zstd=10T8  brotli=11  ppmd=H:8:256  copy=0   -> see codec.py

The labels are those of the measurements published with the article: "hcclog" is release 2.0.1 and
"hcclog3" is version 3.

One protocol for every job (measure() below). The compression is one process and the restoration is another;
both read a file and write a file. For HCCLog, 7-Zip and zpaq the process is the tool's command line, for the
other general-purpose compressors it is codec.py c / codec.py d, which drives the library in pieces with bounded
memory. Before the first timed job the input is read once from beginning to end (its SHA-256 is computed), so
every job, the first included, starts with the file in the page cache as far as the machine's memory allows; the
archive a restoration reads has just been written and is in the cache as well. Output files go to --tmp, are
not synced to disk, and are deleted after the check.
One JSON line per job and repetition is appended to --out:
  comp_s / decomp_s            wall-clock seconds of the whole process, from its creation to its exit: start-up
                               of the interpreter and its imports, reading the input file, the work itself,
                               writing the output file
  comp_cpu_s / decomp_cpu_s    user + system CPU seconds of that process, all its threads and the child
                               processes it waited for
  comp_rss_MB / decomp_rss_MB  peak resident memory in MiB, as wait4 reports it (ru_maxrss). With several
                               processes (/jN) it is that of the largest single process; the total is up to N
                               times that. Threads (zstd=10T8) share one process and are all included. Values
                               below about 9 MiB cannot be observed (see LAUNCHER).
  timing                       "cli-wall" (the above)
  log, stages                  hcclog / hcclog3 only: the tool's summary line, and its own seconds per stage. A
                               stage time is the sum over the pieces of the file. With /jN the pieces are timed
                               inside the N worker processes, so the stage times then add up CPU-like over
                               processes that ran side by side and can exceed comp_s; such a line says so with
                               "stages_summed_over_processes": N. "wall" among the stages is always the tool's
                               own wall-clock time for the whole compression.
  ok                           the restored file has the SHA-256 of the input
  rep, at                      number of the repetition (from 0) and when it was started
  planned                      how many repetitions the rule below asks of this job (N, or fewer for a slow job)
A job whose process fails gives a line with "error" instead of the measurements.

Repetitions (--reps N) are interleaved: the whole job list runs once, then again; with a single job they follow
each other directly. A job whose first repetition took more than --slow-s seconds (compression plus
restoration) is run --reps-slow times in all instead of N (default: no such rule). The exit status is 1 if, for
one of the jobs asked for, a repetition is missing or did not restore the input exactly, otherwise 0.

--resume continues --out instead of repeating what it holds: for every job the repetitions already there count,
and only the missing ones are run (none: the input is not even read). A job that failed earlier is tried again
and its old "error" lines move to <out>.retried, so that --out holds, for every job, either measurements or its
last failure. The file must have been written with the same input, tools and library versions, otherwise nothing
is run and the exit status is 2. Without --resume the lines of this run are appended to whatever is there.
--todo prints, one per line, the jobs of --jobs for which --out does not yet hold every repetition that the rule
above asks for, and exits; it reads only --out, never the input ("--todo --reps 1": the jobs without any
measurement). run_all.sh asks for this list and then starts one call per unfinished job, so that every job can
wait for a lock of its own and a finished job costs nothing. --verdict judges --out in the same way without
running anything: it names the jobs of --jobs that lack repetitions or did not restore the input exactly, and
the exit status is 1 if there is one.

--tmp: scratch directory for the archive and the restored copy (room for one copy of the input plus its largest
archive). Default: run/tmp beside this script. It must be on a real disk: a RAM disk such as /tmp on many
systems would count the files as memory.

--inprocess measures the general-purpose compressors the earlier way instead (timing "in-process"): codec.py
loads the file, compresses it in one call and decompresses it in the same process; comp_s / decomp_s are then
the times of those calls only, without start-up and I/O, comp_rss_MB is the memory at the end of compression
including the input and output buffers, and no decomp_rss_MB exists. HCCLog, 7-Zip and zpaq rows are not affected.

--write-env writes the description of the machine and of every version that can change a number, with the
settings given by --set, to a JSON file (run_all.sh: env.json). If the file exists, its "runs" list is
continued; a machine, library or tool that differs from the one recorded is an error unless --allow-change is
given. "provisional" says whether times and memory of the results beside it may be quoted as final; once true
for a directory it stays true. Entries of the file that this script does not write (a note added by hand, such
as the number of measurements that ran side by side) are kept.

Summarise with summarize.py. Linux/macOS only (uses os.wait4).
"""
import argparse, hashlib, json, os, platform, re, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = [sys.executable]
TMP = os.path.join(HERE, 'run', 'tmp')          # default scratch directory: inside the repository, git-ignored

DEFAULT_JOBS = ('hcclog3=cli,hcclog3=zstd:3,hcclog3=zstd:19,hcclog3=xz:6,hcclog=cli,'
                'gzip=6,bzip2=9,zstd=3,zstd=10,zstd=19,xz=6,xz=9e,ppmd=H:8:256,brotli=9,7z=lzma2:9,7z=ppmd:32:1024')


# The measured process is started, timed and awaited by these few lines in a bare interpreter, not by this script.
# Linux carries the peak resident size of a process across exec, so ru_maxrss of a child is never below the size
# of the program that started it: started from here, /bin/true would "use" the 20-30 MiB of this script, which is
# more than gzip or bzip2 need. The launcher is about 9 MiB, less than any tool written in Python.
LAUNCHER = [sys.executable, '-I', '-S', '-c', (
    'import os, sys, time\n'
    't0 = time.perf_counter()\n'
    'pid = os.posix_spawnp(sys.argv[2], sys.argv[2:], os.environ)\n'
    '_, status, ru = os.wait4(pid, 0)\n'              # wait4: the exit status and the resource usage of the child
    'wall = time.perf_counter() - t0\n'
    'with open(sys.argv[1], "w") as f:\n'
    '    f.write("%d %r %r %d" % (status, wall, ru.ru_utime + ru.ru_stime, ru.ru_maxrss))\n')]


def run(cmd, capture=False):
    """Run cmd; return (exit code, stdout, stderr, wall s, cpu s, peak RSS MB)."""
    with tempfile.TemporaryFile() as errf, tempfile.NamedTemporaryFile() as report:
        p = subprocess.Popen(LAUNCHER + [report.name] + list(cmd), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=errf)
        out = p.stdout.read() if capture else b''
        p.wait()
        if capture:
            p.stdout.close()
        errf.seek(0); err = errf.read()
        said = report.read().split()
    if len(said) != 4:                               # the command could not be started; err says why
        return 127, out, err, 0.0, 0.0, 0.0
    wstatus = int(said[0])
    rc = os.WEXITSTATUS(wstatus) if os.WIFEXITED(wstatus) else -os.WTERMSIG(wstatus)
    rss = int(said[3]) / (1024 * 1024 if sys.platform == 'darwin' else 1024)   # macOS reports bytes, Linux kB
    return rc, out, err, round(float(said[1]), 3), round(float(said[2]), 3), round(rss, 1)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 22), b''):
            h.update(c)
    return h.hexdigest()


def measure(comp_cmd, decomp_cmd, arc, rest, in_size, in_sha, notes=None, capture=False):
    """The measurement protocol, the same for every tool. comp_cmd must write the archive `arc`, decomp_cmd must
    write the restored file `rest`; each runs as a process of its own (run above) and the SHA-256 of `rest` is
    compared with that of the input. notes(text) may turn what the compressing process wrote to standard error
    into more fields. Returns the result fields, or {'error': ...} if a process failed. The caller removes the
    files."""
    rc, out, err, w, cpu, rss = run(comp_cmd, capture)
    if rc != 0 or not os.path.isfile(arc):
        return {'error': 'compress: exit %d %s' % (rc, (out + err).decode(errors='replace')[-400:])}
    e = {'in_size': in_size, 'out_size': os.path.getsize(arc), 'comp_s': w, 'comp_cpu_s': cpu,
         'comp_rss_MB': rss, 'timing': 'cli-wall'}
    if notes:
        e.update(notes(err.decode(errors='replace')))
    e['ratio'] = round(in_size / max(e['out_size'], 1), 3)
    rc, out, err, w, cpu, rss = run(decomp_cmd, capture)
    if rc != 0:
        return {'error': 'restore: exit %d %s' % (rc, (out + err).decode(errors='replace')[-400:])}
    e.update(decomp_s=w, decomp_cpu_s=cpu, decomp_rss_MB=rss, ok=(os.path.isfile(rest) and sha256(rest) == in_sha))
    return e


def remove(*paths):
    for p in paths:
        if os.path.isfile(p):
            os.remove(p)


def scratch(path, prefix):
    """A new directory for the files of one run, below `path` (default: run/tmp beside this script)."""
    path = os.path.abspath(path or TMP)
    os.makedirs(path, exist_ok=True)
    return tempfile.mkdtemp(prefix=prefix, dir=path)


def hcclog_notes(text):
    """Fields taken from what hcclog.py writes to standard error: its summary line and, from version 3, its stage
    times. With several worker processes the stage times are sums over processes (see the text at the top)."""
    lines = text.splitlines()
    log = [l for l in lines if l.startswith('[hcclog]')]
    tim = [l for l in lines if l.startswith('[hcclog-time]')]
    e = {'log': log[-1] if log else ''}
    if tim:
        e['stages'] = {k: float(v) for k, v in re.findall(r'(\S+)=([0-9.]+)s', tim[-1])}
        m = re.search(r' jobs=(\d+)', e['log'])
        if m and int(m.group(1)) > 1:
            e['stages_summed_over_processes'] = int(m.group(1))
    return e


def job_old(param, a, tmp, in_size, in_sha):
    """Release 2.0.1 of HCCLog. param: cli, or a zstd level for its back-end."""
    arc = os.path.join(tmp, 'x.hcc'); rest = os.path.join(tmp, 'x.rest')
    if param == 'cli':
        cmd = PY + [a.old, 'compress', a.input, arc]
    else:
        cmd = PY + [os.path.join(HERE, 'hcc_level.py'), a.old, str(int(param)), a.input, arc]
    try:
        return measure(cmd, PY + [a.old, 'decompress', arc, rest], arc, rest, in_size, in_sha, hcclog_notes)
    finally:
        remove(arc, rest)


def job_new(param, a, tmp, in_size, in_sha):
    """The current HCCLog through its command line. param: cli | zstd:<level> | xz:<preset>, then /c<MiB> and /j<n>."""
    arc = os.path.join(tmp, 'y.hcc'); rest = os.path.join(tmp, 'y.rest')
    parts = param.split('/')
    cmd = PY + [a.new, 'compress', a.input, arc]
    if parts[0] != 'cli':
        backend, level = parts[0].split(':')
        cmd += ['--backend', backend, '--level', level]
    for x in parts[1:]:
        cmd += [{'c': '--chunk-mb', 'j': '--jobs'}[x[0]], x[1:]]
    try:
        e = measure(cmd, PY + [a.new, 'decompress', arc, rest], arc, rest, in_size, in_sha, hcclog_notes)
    finally:
        remove(arc, rest)
    if 'error' not in e:
        e.setdefault('stages', {})
    return e


def job_codec(codec, param, a, tmp, in_size, in_sha):
    """A general-purpose compressor, file to file: codec.py c in one process, codec.py d in another."""
    arc = os.path.join(tmp, 'z.cmp'); rest = os.path.join(tmp, 'z.rest')
    driver = PY + [os.path.join(HERE, 'codec.py')]
    try:
        return measure(driver + ['c', codec, param, a.input, arc], driver + ['d', codec, param, arc, rest],
                       arc, rest, in_size, in_sha)
    finally:
        remove(arc, rest)


def job_codec_inprocess(codec, param, a):
    """The earlier protocol: one process holds the file in memory and times the library calls itself."""
    rc, out, err, w, cpu, rss = run(PY + [os.path.join(HERE, 'codec.py'), codec, param, a.input], capture=True)
    if rc != 0:
        return {'error': err.decode(errors='replace')[-400:]}
    e = json.loads(out.decode().strip().splitlines()[-1])
    e.update(timing='in-process', wall_s=w, cpu_s=cpu, proc_rss_MB=rss)
    e['comp_rss_MB'] = e.pop('comp_peak_rss_MB', rss)
    return e


def job_7z(param, a, tmp, in_size, in_sha):
    """The 7-Zip program: "7z a" in one process, "7z x" in another (sevenzip.py holds the command lines)."""
    import sevenzip
    exe, version = sevenzip.program()
    if exe is None:
        return {'error': 'no 7z program found - install it with:  sudo apt install -y p7zip-full'}
    arc = os.path.join(tmp, 'x.7z'); outdir = os.path.join(tmp, 'x')
    try:
        e = measure(sevenzip.command(exe, param, a.input, arc), sevenzip.extract(exe, param, arc, outdir), arc,
                    os.path.join(outdir, os.path.basename(a.input)), in_size, in_sha, capture=True)
    finally:
        shutil.rmtree(outdir, ignore_errors=True)
        remove(arc)
    e['sevenzip'] = version
    return e


def job_zpaq(param, a, tmp, in_size, in_sha):
    """The archiver zpaq: "zpaq a" in one process, "zpaq x" in another (zpaqcli.py holds the command lines)."""
    import zpaqcli
    exe, version = zpaqcli.program()
    if exe is None:
        return {'error': 'no zpaq program found - build it with:  bash download_datasets.sh zpaq'}
    arc = os.path.join(tmp, 'x.zpaq'); rest = os.path.join(tmp, 'x.rest')
    try:
        e = measure(zpaqcli.command(exe, param, a.input, arc), zpaqcli.extract(exe, param, arc, rest), arc, rest,
                    in_size, in_sha, capture=True)
    finally:
        remove(arc, rest)
    e['zpaq'] = version
    return e


def job(codec, param, a, tmp, in_size, in_sha):
    if codec == 'hcclog':
        return job_old(param, a, tmp, in_size, in_sha)
    if codec == 'hcclog3':
        return job_new(param, a, tmp, in_size, in_sha)
    if codec == '7z':
        return job_7z(param, a, tmp, in_size, in_sha)
    if codec == 'zpaq':
        return job_zpaq(param, a, tmp, in_size, in_sha)
    if a.inprocess:
        return job_codec_inprocess(codec, param, a)
    return job_codec(codec, param, a, tmp, in_size, in_sha)


# ---------------- what was measured with: machine, libraries, tools ----------------

def _c_version(module, library, symbol):
    """Version text of the C library that a module of the standard library is linked to, asked from the library
    itself (Linux, where /proc/self/maps names the file). None if it cannot be found."""
    try:
        import ctypes
        __import__(module)
        with open('/proc/self/maps') as f:
            paths = sorted({l.split()[-1] for l in f if '/' + library in l})
        fn = getattr(ctypes.CDLL(paths[0]), symbol)
        fn.restype = ctypes.c_char_p
        return fn().decode()
    except Exception:
        return None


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
        import zlib; v['zlib'] = getattr(zlib, 'ZLIB_RUNTIME_VERSION', zlib.ZLIB_VERSION)
    except Exception:
        pass
    for key, module, library, symbol in (('libbz2', '_bz2', 'libbz2', 'BZ2_bzlibVersion'),
                                         ('liblzma', '_lzma', 'liblzma', 'lzma_version_string')):
        said = _c_version(module, library, symbol)
        if said:
            v[key] = said.split(',')[0]
    try:
        with open('/proc/cpuinfo') as f:
            v['cpu'] = next(l.split(':', 1)[1].strip() for l in f if l.startswith('model name'))
    except Exception:
        pass
    return v


def tools(a, jobs=None):
    """The programs behind the hcclog3=, hcclog=, 7z= and zpaq= jobs (all of them, or those `jobs` uses): SHA-256 of
    the hcclog.py files and the version if it prints one; the 7-Zip banner; the version of zpaq."""
    used = None if jobs is None else {codec for codec, _ in jobs}
    t = {}
    for label, path in (('hcclog3', a.new), ('hcclog', a.old)):
        if (used is None or label in used) and os.path.isfile(path):
            t[label] = {'sha256': sha256(path)}
            p = subprocess.run(PY + [path, '--version'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            said = p.stdout.decode(errors='replace').strip()
            if p.returncode == 0 and said.startswith('HCCLog '):     # release 2.0.1 has no --version
                t[label]['version'] = said.split()[1]
    if used is None or '7z' in used:
        import sevenzip
        exe, version = sevenzip.program()
        if exe:
            t['7z'] = version
    if used is None or 'zpaq' in used:
        import zpaqcli
        exe, version = zpaqcli.program()
        if exe:
            t['zpaq'] = version
    return t


def agree(old, new):
    """Whether two recorded versions are the same. Lists of tools or libraries are compared in the entries that both
    have: a tool that was added later has not changed a number that was measured before."""
    if isinstance(old, dict) and isinstance(new, dict):
        return all(old[k] == new[k] for k in old if k in new)
    return old == new


def machine():
    """What the article says about the computer. ram_GB is the installed memory in units of 2^30 bytes (Linux: the
    memory blocks that are online; where that cannot be read, MemTotal, which is a little less)."""
    v = versions()
    m = {'cpu': v.get('cpu'), 'cpus': v['cpus'], 'platform': v['platform'], 'kernel': platform.release()}
    try:
        with open('/proc/meminfo') as f:
            m['mem_total_kB'] = int(next(l.split()[1] for l in f if l.startswith('MemTotal')))
        m['ram_GB'] = round(m['mem_total_kB'] / 1048576.0, 1)
        base = '/sys/devices/system/memory'
        with open(os.path.join(base, 'block_size_bytes')) as f:
            block = int(f.read().strip(), 16)
        online = 0
        for d in os.listdir(base):
            if re.match(r'memory\d+$', d):
                with open(os.path.join(base, d, 'online')) as f:
                    online += f.read().strip() == '1'
        if online:
            m['ram_GB'] = round(block * online / float(1 << 30), 1)
    except Exception:
        pass
    try:
        with open('/etc/os-release') as f:
            m['os'] = next(l.split('=', 1)[1].strip().strip('"') for l in f if l.startswith('PRETTY_NAME='))
    except Exception:
        m['os'] = platform.system()
    try:
        with open('/proc/cpuinfo') as f:
            m['virtual'] = any(l.startswith('flags') and ' hypervisor' in l for l in f)
    except Exception:
        pass
    return m


def write_env(a):
    """--write-env: see the text at the top."""
    v = versions()
    libs = {k: v[k] for k in ('zstandard', 'libzstd', 'brotli', 'pyppmd', 'zlib', 'libbz2', 'liblzma') if k in v}
    env = machine()
    env.update(python=v['python'], libzstd=v.get('libzstd'), libraries=libs, tools=tools(a))
    env['scripts'] = {n: sha256(os.path.join(HERE, n)) for d in ('', 'newer/') if os.path.isdir(os.path.join(HERE, d))
                      for n in (d + x for x in sorted(os.listdir(os.path.join(HERE, d))))
                      if n.endswith(('.py', '.sh')) and os.path.isfile(os.path.join(HERE, n))}
    n = '../paper/composition.py'       # the one script of the campaign that is not in this directory
    if os.path.isfile(os.path.join(HERE, n)):
        env['scripts'][n] = sha256(os.path.join(HERE, n))
    settings = {}
    for item in a.set:
        k, _, val = item.partition('=')
        settings[k] = int(val) if re.match(r'-?\d+$', val) else val
    now = time.strftime('%Y-%m-%d %H:%M:%S %z')
    this = {'date': now, 'provisional': bool(a.provisional), 'settings': settings}
    try:
        p = subprocess.run(['git', '-C', HERE, 'rev-parse', 'HEAD'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if p.returncode == 0:
            this['commit'] = p.stdout.decode().strip()
            p = subprocess.run(['git', '-C', HERE, 'status', '--porcelain', '--untracked-files=no', '--', HERE,
                                os.path.join(HERE, '..', 'hcclog.py')], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            this['uncommitted_changes'] = bool(p.stdout.strip())
    except OSError:
        pass
    old = {}
    if os.path.isfile(a.write_env):
        with open(a.write_env) as f:
            old = json.load(f)
    same = ('cpu', 'cpus', 'ram_GB', 'python', 'libraries', 'tools')
    changed = [k for k in same if k in old and not agree(old[k], env.get(k))]
    if changed and not a.allow_change:
        print('bench.py: %s was written on another machine or with other versions; these differ: %s\n'
              '  recorded: %s\n  now:      %s\n'
              'Results of both must not be mixed. Use another results directory, or give --allow-change\n'
              '(run_all.sh: ENV_CHANGE=1) if the difference does not matter for what will be measured now.' % (
                  a.write_env, ', '.join(changed), json.dumps({k: old[k] for k in changed}, sort_keys=True),
                  json.dumps({k: env.get(k) for k in changed}, sort_keys=True)))
        return 2
    if changed:
        this['changed'] = {k: {'was': old[k], 'now': env.get(k)} for k in changed}
    for k, v in old.items():                           # what was added by hand stays
        env.setdefault(k, v)
    env['date'] = old.get('date', now)                 # when the directory was started
    env['protocol'] = settings
    env['provisional'] = bool(a.provisional) or bool(old.get('provisional', False))
    env['runs'] = old.get('runs', []) + [this]
    os.makedirs(os.path.dirname(os.path.abspath(a.write_env)) or '.', exist_ok=True)
    with open(a.write_env + '.tmp', 'w') as f:
        json.dump(env, f, indent=1, sort_keys=True)
        f.write('\n')
    os.replace(a.write_env + '.tmp', a.write_env)
    print('wrote %s (provisional: %s)' % (a.write_env, str(env['provisional']).lower()))
    return 0


# ---------------- the results file ----------------

SAME = ('in_size', 'sha256', 'python', 'zstandard', 'libzstd', 'brotli', 'pyppmd', 'zlib', 'libbz2', 'liblzma',
        'tools', 'codec_timing')        # fields of a "meta" line that must agree before a file is continued


def read_results(path, name):
    """-> (last "meta" record of dataset `name`, its other lines in order) of a results file; (None, []) if none."""
    meta = None; lines = []
    if os.path.isfile(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line.startswith('{'):
                    continue
                e = json.loads(line)
                if 'meta' in e:
                    if e['meta'].get('dataset') == name:
                        meta = e['meta']
                elif e.get('dataset') == name:
                    lines.append(e)
    return meta, lines


def drop_errors(path, name, retried):
    """Move the "error" lines of the jobs in `retried` (dataset `name`) from the results file to <path>.retried."""
    keep = []; moved = []
    with open(path) as f:
        for line in f:
            e = json.loads(line) if line.strip().startswith('{') else {}
            gone = 'error' in e and e.get('dataset') == name and (e.get('codec'), e.get('param')) in retried
            (moved if gone else keep).append(line)
    if moved:
        with open(path + '.retried', 'a') as f:
            f.writelines(moved)
        with open(path + '.tmp', 'w') as f:
            f.writelines(keep)
        os.replace(path + '.tmp', path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--new', default=os.path.join(HERE, '..', 'hcclog.py'), help='hcclog.py under test, for hcclog3=... jobs')
    ap.add_argument('--old', default=os.path.join(HERE, 'baseline', 'hcclog_v2_0_1.py'),
                    help='hcclog.py of release 2.0.1, for hcclog=... jobs')
    ap.add_argument('--name', help='dataset label written to the results')
    ap.add_argument('--input', help='raw log file')
    ap.add_argument('--out', help='results file (JSON lines, appended)')
    ap.add_argument('--jobs', default=DEFAULT_JOBS)
    ap.add_argument('--reps', type=int, default=1, help='repetitions of every job (default 1)')
    ap.add_argument('--reps-slow', type=int, default=None, help='repetitions of a job whose first one took more '
                    'than --slow-s seconds (default: as --reps)')
    ap.add_argument('--slow-s', type=float, default=600.0, help='compression + restoration seconds above which a job '
                    'counts as slow (default 600)')
    ap.add_argument('--resume', action='store_true', help='run only what --out does not hold yet')
    ap.add_argument('--todo', action='store_true', help='print the jobs that --out does not hold completely, and exit')
    ap.add_argument('--verdict', action='store_true', help='say which jobs --out lacks or holds inexact, and exit (status 1 if any)')
    ap.add_argument('--tmp', default=None, help='scratch directory on a real disk (default: run/tmp beside this script)')
    ap.add_argument('--inprocess', action='store_true',
                    help='measure the general-purpose compressors inside one process, on data held in memory')
    ap.add_argument('--write-env', metavar='FILE', help='write machine, versions and settings to FILE and exit')
    ap.add_argument('--set', action='append', default=[], metavar='KEY=VALUE', help='with --write-env: a setting to record')
    ap.add_argument('--provisional', type=int, default=1, help='with --write-env: 0 if times and memory are final')
    ap.add_argument('--allow-change', action='store_true', help='with --write-env: accept another machine or version')
    a = ap.parse_args()
    a.new = os.path.abspath(a.new); a.old = os.path.abspath(a.old)
    if a.write_env:
        return write_env(a)
    if not (a.name and a.out and (a.input or a.todo or a.verdict)):
        ap.error('--name, --input and --out are required')
    jobs = []
    for j in a.jobs.split(','):
        j = tuple(j.strip().split('=', 1))
        if len(j) == 2 and j not in jobs:
            jobs.append(j)
    reps = max(1, a.reps)
    reps_slow = reps if a.reps_slow is None else max(1, min(a.reps_slow, reps))

    old_meta, old_lines = read_results(a.out, a.name) if a.resume or a.todo or a.verdict else (None, [])
    done = {j: [e for e in old_lines if (e.get('codec'), e.get('param')) == j and 'error' not in e] for j in jobs}

    def slow(j):
        first = done[j][0] if done[j] else None
        return bool(first) and first.get('comp_s', 0) + first.get('decomp_s', 0) > a.slow_s

    def wanted(j):
        return reps_slow if slow(j) else reps

    def unfinished():
        return [j for j in jobs if len(done[j]) < wanted(j)]

    def verdict():
        bad = 0
        for j in jobs:
            if len(done[j]) < wanted(j):
                bad += 1; print('%s %s=%s: %d of %d repetitions' % (a.name, j[0], j[1], len(done[j]), wanted(j)), flush=True)
            elif not all(e.get('ok') for e in done[j]):
                bad += 1; print('%s %s=%s: NOT RESTORED EXACTLY' % (a.name, j[0], j[1]), flush=True)
        return 1 if bad else 0

    todo = unfinished()
    if a.todo:
        for j in todo:
            print('%s=%s' % j)
        return 0
    if a.verdict:
        return verdict()
    if not todo:
        print('%s: nothing to do, %s holds every repetition of the %d job(s)' % (a.name, a.out, len(jobs)), flush=True)
        return verdict()

    a.input = os.path.abspath(a.input)
    if not os.path.isfile(a.input):
        print('bench.py: the input %s does not exist' % a.input, flush=True)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    in_size = os.path.getsize(a.input)
    in_sha = sha256(a.input)          # also the one read of the input that fills the page cache before any timing
    meta = dict(versions(), dataset=a.name, input=os.path.basename(a.input), in_size=in_size, sha256=in_sha,
                started=time.strftime('%Y-%m-%d %H:%M:%S'), tools=tools(a),
                codec_timing='in-process' if a.inprocess else 'cli-wall')
    if old_meta:
        differ = [k for k in SAME if not agree(old_meta.get(k), meta.get(k))]
        if differ:
            print('bench.py: %s was written with another input, tool or library (%s differ): not continued.\n'
                  '  recorded: %s\n  now:      %s\nUse another results file, or remove this one.' % (
                      a.out, ', '.join(differ), json.dumps({k: old_meta.get(k) for k in differ}, sort_keys=True),
                      json.dumps({k: meta.get(k) for k in differ}, sort_keys=True)), flush=True)
            return 2
        drop_errors(a.out, a.name, set(todo))

    def rec(e):
        with open(a.out, 'a') as f:
            f.write(json.dumps(e) + '\n')

    if not old_meta:
        rec({'meta': meta})
    tmp = scratch(a.tmp, 'hccbench_')
    failed = set()                    # tried once in this run; a job that fails is not tried again before the next run
    try:
        for rep in range(reps):
            for j in jobs:
                if len(done[j]) > rep or rep >= wanted(j) or j in failed:
                    continue
                at = time.strftime('%Y-%m-%d %H:%M:%S')
                try:
                    e = job(j[0], j[1], a, tmp, in_size, in_sha)
                except (ValueError, KeyError, IndexError, OSError) as err:      # a job that cannot be understood or started
                    e = {'error': '%s: %s' % (type(err).__name__, err)}
                e.update(dataset=a.name, codec=j[0], param=j[1], rep=len(done[j]), at=at)
                if 'error' in e:
                    rec(e)
                    failed.add(j)
                    print(f'{a.name} {j[0]}={j[1]} rep{e["rep"]}: ERROR {e["error"]}', flush=True)
                    continue
                done[j].append(e)
                e['planned'] = wanted(j)          # known once the first repetition has been timed
                rec(e)
                print(f'{a.name} {j[0]}={j[1]} rep{e["rep"]}: {e["out_size"]:,} B  ratio {e["ratio"]:.2f}  '
                      f'comp {e["comp_s"]:.2f}s  decomp {e["decomp_s"]:.2f}s  ok={e["ok"]}'
                      + (f'  [slow: {wanted(j)} repetition(s)]' if rep == 0 and slow(j) and reps_slow < reps else ''),
                      flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return verdict()


if __name__ == '__main__':
    sys.exit(main())
