#!/usr/bin/env python3
"""Log compressors from the literature (CLP, LogReducer) on the same files as HCCLog, measured the same way.

usage:
  logtools.py --name DATASET --input FILE --out results.jsonl
              [--jobs "clp=3,logreducer=default/seed1,hcclog3=cli"] [--reps 1] [--first-rep 0] [--tmp DIR] [--tools DIR]
              [--lr-mode auto|default|one] [--lock FILE] [--timeout SECONDS] [--max-rss MiB] [--keep]
  logtools.py --list [--tools DIR]                    the tools that can be run here, with their versions
  logtools.py --install [clp,logreducer] [--tools DIR]   fetch and build them below --tools (default: run/tools)
  logtools.py --diff ORIGINAL RESTORED                how the second file differs from the first, line by line

Jobs (comma-separated, <tool>=<param>; without --jobs: CLP at levels 1, 3, 9 and 19, LogReducer with seeds 1, 2
and 3 and with one block per worker process, and HCCLog):
  clp=<level>          CLP 0.14.1 (github.com/y-scope/clp, OSDI 2021): "clp", its program for plain-text logs.
                         clp c --compression-level <level> --remove-path-prefix <directory of FILE> <archive dir> FILE
                         clp x <archive dir> <output dir>
                       <level> 1..19 is the level of CLP's Zstandard back-end; 3 is its default ("clp=default"
                       passes no level). No schema file is given, so CLP parses with its built-in heuristics.
  logreducer=default   LogReducer (github.com/THUBear-wjy/LogReducer, FAST 2021), the three commands of its README,
                       run inside its directory:
                         python3 training.py   -I FILE -T <template dir>
                         python3 LogReducer.py -I FILE -T <template dir> -O <archive dir>
                         python3 LogRestore.py -I <archive dir> -T <template dir> -O <restored file>
  logreducer=default/seed1   the same with settings, separated by "/":
                         seed<n>  not an option of the tool. Its sampler.py draws the training sample at random,
                                  so every run gives another archive (and other lines that come back wrong);
                                  with seed<n> the unchanged sampler.py is started after random.seed(<n>) and
                                  training.py reads that sample (-m Sam). The training itself is deterministic.
                         L<n>     header length in tokens (training.py -L; the tool's default is 4)
                         R<rate>  share of the input's 20-line groups drawn for the training (training.py -R;
                                  default 0.001; the tool draws at least 50 and at most 50000 groups)
                         T<n>     worker threads (-TN of LogReducer.py and LogRestore.py; default 4)
                         F<n>     blocks per worker process (-FN of LogReducer.py; default: blocks // threads, at
                                  least 1). A worker keeps one header dictionary for all its blocks and writes
                                  all of it into each of them, so F changes the archive, not only the speed.
                         TLN      mine arithmetic relations between numerical variables (-TL N of all three commands;
                                  off by default). In commit 4000541 the training then stops with an error, because
                                  code that this option needs is not in the repository.
                         best     a label only: marks the row as one of the exploration, not of the protocol.
                       The protocol for the article is the tool's default settings with seeds 1, 2 and 3 (three
                       rows; report the median size and the range). The row "best/F1/seed1" has one block per worker
                       process, which makes most archives smaller; the article reports the smallest archive of all
                       rows, those in results/paper-2026-12/exploration included.
  hcclog3=cli          HCCLog itself (../hcclog.py compress / decompress; cli, zstd:<level>, xz:<preset>, /c<MiB>
                       and /j<n> as in bench.py), for a row that went through exactly the code of this script.
  gzip-cli=6  xz-cli=6  zstd-cli=10    the command-line programs, file to file through standard input and output;
                       fidelity.py uses them as controls. (bench.py measures these compressors for the article.)
  lrmodes=seed1        not a measurement but a check of the rule below: LogReducer compresses FILE twice with the
                       same templates, once exactly as the default does and once with one worker, and the row says
                       whether every block holds the same data and whether the two restored files are identical.
                       "lrmodes=T2/seed1" runs the first side with 2 threads instead of 4, for machines without
                       the memory for 4 (the blocks per worker stay those of the default).

LogReducer's memory. Each of its block encoders holds 1.7 to 1.8 GB whatever the input, and the default runs up
to 4 of them side by side. --lr-mode says what a job that names neither T nor F (or only F) does about it:
  default   the tool's own 4 threads
  one       one worker at a time: -TN 1 -FN <F>, with F = blocks // 4 (at least 1) unless the job names F. The
            blocks are then encoded in the same groups as with 4 threads, so the archive holds the same data
            (checked by the lrmodes job); only the time differs.
  auto      (the default) "default" if the free memory covers the workers that would run together, else "one"
Each row records what was done (lr_mode, lr_threads, lr_blocks_per_worker). A job that names T runs as written.

Every command is started by a helper process of its own (this script, started again), which waits for it and then
reads getrusage(RUSAGE_CHILDREN): the helper has no other children, so the figures are those of this one command
and of every process the command started. One JSON line per job and repetition is appended to --out, in the
layout of bench.py (summarize.py lists the rows together with the others); each start of the script first writes
a "meta" line with the machine, the tool versions and the input (size, SHA-256).
  comp_s, decomp_s          wall-clock seconds from starting the command until it has ended; start-up and file I/O
                            are included (timing = "cli-wall", as for the hcclog3 and 7z rows of the other scripts).
                            LogReducer cannot compress a file before it has been trained on it, so its comp_s is
                            training + compression; train_s (train_cpu_s, train_rss_MB) is the training alone.
  comp_cpu_s, decomp_cpu_s  user + system CPU seconds of the command and of all processes it started
  comp_rss_MB, decomp_rss_MB  peak resident memory (ru_maxrss, MiB) of the largest single process of the command.
                            CLP and HCCLog are one process. LogReducer runs up to T block encoders side by side,
                            each followed by 7za, so it needs more than this figure: see the next one.
                            Linux never reports less than the memory of the process that started the command.
                            That is the helper, whatever the size of this script's own process: about 20 MiB,
                            measured at every start with an empty command and written to the "meta" line as
                            rss_floor_MB. A figure at that floor means "at most this much".
  comp_tree_rss_MB, decomp_tree_rss_MB  largest sum of the resident memory of all processes of the command, read
                            from /proc every 0.2 s (Linux only). Pages shared by several processes are counted for
                            each, peaks between two readings are missed; never reported below the figure above.
  out_size                  bytes that have to be kept to restore the file: the sum of the sizes (st_size) of
                              clp         every file below the archive directory: metadata.db and, per archive,
                                          <id>/metadata, metadata.db, logtype.dict, logtype.segindex, var.dict,
                                          var.segindex and the segments <id>/s/<n> ("clp x" fails or restores
                                          nothing if one of them is missing)
                              logreducer  the block files <n>.7z of the archive directory plus the files of the
                                          template directory that LogRestore.py reads: head.format, template.col
                                          and E<n>basic.rule. They are copied to a directory of their own and
                                          the file is restored from that copy, so every run shows that the
                                          counted files suffice. Not counted: what else the training writes
                                          (E<n>num.rule, E<n>string.rule, two .json files; their size is in
                                          template_not_counted), the run log Log_<date> and the emptied tmp/ in
                                          the archive directory, the training sample and the tool's uncompressed
                                          copy of the input. (The tool's own "Rate" leaves the templates out.)
                                          7za stores the time of each member, so the same data gives block files
                                          that differ by some tens of bytes from run to run.
                              hcclog3, gzip-cli, xz-cli, zstd-cli   the archive file
  out_parts                 out_size split up
  ok                        SHA-256 of the restored file = SHA-256 of FILE
  restored_size, src_lines, restored_lines, diff_lines, lines_changed, lines_missing, lines_added,
  first_diff_line, diff_classes, diff_examples, diff_note
                            only if ok is false. Both files are read as lines ending at LF and laid side by side;
                            where the restored file has lost or gained lines, the comparison finds its way back.
                            diff_lines = lines_changed + lines_missing is the number of lines of FILE that did
                            not come back as they were, lines_added the number of restored lines that belong to
                            no line of FILE. diff_classes counts the lines by what happened to them, in words
                            ('"-" restored as "0"', 'final line feed added', ...; two things in one line are
                            joined by " + "), diff_examples gives the first line of each class; the
                            lines of DS-1 are named but not quoted.
  restore_errors            LogReducer only: block groups that LogRestore.py reported as failed (it exits with 0)
  version, cmds, at         the tool, the commands as they were run, the start
  error, error_phase, error_rc   the job could not be completed: what happened, in which step (train, comp,
                            decomp, check) and with which exit status (negative: killed by that signal). The row
                            holds what was measured until then.
Commands and messages are stored without the paths of the machine: IN stands for FILE, INDIR for its directory, W
for the scratch directory of the job, TOOLS for --tools, REPO for the repository and python3 for the interpreter
of this script, whether a program names them as they were given or with their links resolved.

Scratch. Archives and restored files go to a new directory below --tmp (default: run/logtools_work beside this
script; it must be on a real disk, a RAM disk such as /tmp on many systems would count the files as memory). The
directory is removed when the job has ended, also when the script is interrupted (Ctrl-C, SIGTERM, SIGHUP), which
ends the running command as well; what a killed run (SIGKILL, power loss) leaves behind is removed at the next
start with the same --tmp. A job for which --tmp has too little room is not started: LogReducer needs about three
times the size of FILE, the others one restored copy plus the archive.
LogReducer removes existing output paths with "rm -rf", writes beside its input and pastes its arguments into
shell commands. It therefore only ever sees paths inside the scratch directory (FILE is linked into it), and
that directory must not contain spaces or shell characters: choose --tmp accordingly. LogReducer.py and
LogRestore.py exit with status 0 when a block fails, so their output is checked for "error num: 0".

--lock FILE: every job takes an exclusive flock on FILE while it runs (with its repetitions; the first job also
while the input is read for its SHA-256): the lock that "flock FILE command" takes, so that measurements started
by different people on one machine never overlap. Do not also start the script under "flock FILE": it would
wait for itself.

Other scripts can import find_tools(), roundtrip() and difference().
A tool that is not installed is reported with the way to install it, and the script exits with status 3; the
exit status is 1 if a job could not be completed. Linux/macOS only (uses getrusage and, for the memory of
process trees, /proc).
"""
import argparse, collections, hashlib, json, os, platform, re, resource, shutil, signal, subprocess, sys, tempfile
import threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, 'run', 'tools')
TMP = os.path.join(HERE, 'run', 'logtools_work')        # default scratch: inside the repository, git-ignored
HCCLOG = os.path.join(os.path.dirname(HERE), 'hcclog.py')
DEFAULT_JOBS = ('clp=1,clp=3,clp=9,clp=19,logreducer=default/seed1,logreducer=default/seed2,'
                'logreducer=default/seed3,logreducer=best/F1/seed1,hcclog3=cli')
SAMPLE_S = 0.2                               # interval of the /proc readings in the helper
OWNER = 'owner.pid'                          # in a scratch directory: the process that is using it

CLP_DEB = 'clp-core_0.14.1-1_amd64.deb'      # the project's own build of release v0.14.1 ("universal binaries")
CLP_URL = 'https://github.com/y-scope/clp/releases/download/v0.14.1/' + CLP_DEB
CLP_SHA256 = 'b04653c8e4ccc6fcdbda37e1d8f626e2d0e9af2b8b54fa6dc00c629871a47a7f'
LR_URL = 'https://github.com/THUBear-wjy/LogReducer.git'
LR_COMMIT = '40005419022c02454eca7b027d76b99b3dfad543'     # head of the repository (11 November 2021)
LR_PANDAS = 'pandas==2.3.3'                  # header.py calls pandas.value_counts, which pandas 3 no longer has
# LengthSearch::addTemplate is declared int and returns nothing. g++ 13 and later compile that into a trap unless
# they optimise, and the makefile does not optimise, so the block encoder dies with "Illegal instruction" at the
# first template. The value is never used; nothing that is stored or restored changes.
LR_PATCH_NAME = 'LogReducer-missing-return.patch'
LR_PATCH = '''\
--- a/LengthSearch.cpp
+++ b/LengthSearch.cpp
@@ -9,4 +9,5 @@
     cout << "Insert template with length: " << length << " TemplateLength: " << TemplateLength << endl;
     templateNode *tempnode = new templateNode(eid, tokens, length);
     LengthTemplatePool[TemplateLength].push_back(tempnode);
+    return 0;
 }
'''
LR_FILES = ('THULR', 'Elastic', 'training.py', 'sampler.py', 'LogReducer.py', 'LogRestore.py', 'restore.py')
LR_PROBE = 'import numpy, pandas; pandas.value_counts; print(pandas.__version__)'
LR_SEEDED = ('import random, runpy, sys; random.seed(int(sys.argv[1])); sys.argv = ["sampler.py"] + sys.argv[2:]; '
             'runpy.run_path("sampler.py", run_name="__main__")')
LR_BLOCK = 100000                            # lines per block (LogReducer.py -B, the tool's default)
LR_THREADS = 4                               # the tool's default -TN
# One block encoder (THULR) holds its tables for a full block whatever the block contains: 1,570 to 1,740 MiB resident
# in every run we made. The figures below decide whether 4 of them fit; they are not measurements.
LR_WORKER_MIB = 1700
LR_SPARE_MIB = 512
SHELL_SAFE = re.compile(r'[A-Za-z0-9_./+-]+$')
SPACE = {'logreducer': 3.2, 'lrmodes': 4.5}  # scratch a job needs, in sizes of the input (others: 1.15)


# ---------------------------------------------------------------------------------------------- measuring a command

def _session(sid):
    """[(pid, resident kB)] of the living processes of session sid, from /proc; None where there is no /proc."""
    try:
        pids = [d for d in os.listdir('/proc') if d.isdigit()]
    except OSError:
        return None
    page_kb = os.sysconf('SC_PAGE_SIZE') // 1024
    found = []
    for d in pids:
        try:
            with open('/proc/%s/stat' % d, 'rb') as f:
                s = f.read()
        except OSError:
            continue                                    # the process has ended meanwhile
        f = s[s.rfind(b')') + 2:].split()               # after "pid (name) ": state ppid pgrp session ... rss ...
        if len(f) > 21 and int(f[3]) == sid and f[0] != b'Z':
            found.append((int(d), int(f[21]) * page_kb))
    return found


def _stop(sid):
    """Kill the command of this helper: every process of its session, or its process group without /proc."""
    for _ in range(100):                                # again until none is left: a shell may just have forked
        procs = _session(sid)
        if procs is None:
            try:
                os.killpg(sid, signal.SIGKILL)
            except OSError:
                pass
            return
        if not procs:
            return
        for pid, _ in procs:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)


def _helper(argv):
    """The helper process: run one command (argv = log file, working directory, time limit, memory limit,
    command ...) in a session of its own and print its exit status, times and memory as one JSON line."""
    log_path, cwd, timeout, max_rss = argv[0], argv[1], float(argv[2]), float(argv[3])
    cmd = argv[4:]
    res = {'rc': -1, 'stopped': ''}
    peak = [0]
    done = threading.Event()
    parent = os.getppid()

    def leave(*_):
        sys.exit(1)

    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, leave)
    with open(log_path, 'ab') as log:
        log.write(('$ ' + ' '.join(cmd) + '\n').encode(errors='replace'))
        log.flush()
        t0 = time.perf_counter()
        try:
            p = subprocess.Popen(cmd, cwd=cwd or None, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        except OSError as err:
            res['stopped'] = 'cannot start %s: %s' % (cmd[0], err)
            print(json.dumps(res))
            return 0

        def watch():
            while not done.wait(SAMPLE_S):
                procs = _session(p.pid)
                kb = sum(r for _, r in procs) if procs else 0
                peak[0] = max(peak[0], kb)
                why = ''
                if timeout and time.perf_counter() - t0 > timeout:
                    why = 'stopped at the time limit of %g s' % timeout
                elif max_rss and kb > max_rss * 1024:
                    why = 'stopped at the memory limit of %g MiB (%d MiB resident)' % (max_rss, kb // 1024)
                elif os.getppid() != parent:            # the script that wants this figure was killed
                    why = 'stopped because the measuring script has ended'
                if why and not done.is_set():
                    res['stopped'] = why
                    _stop(p.pid)
                    return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            rc = p.wait()
        except BaseException:
            _stop(p.pid)
            p.wait()
            raise
        wall = time.perf_counter() - t0
        done.set()
    watcher.join()
    _stop(p.pid)                                        # nothing the command started may outlive it
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    rss = ru.ru_maxrss / (1024 * 1024 if sys.platform == 'darwin' else 1024)        # macOS: bytes, Linux: kB
    res.update(rc=rc, s=round(wall, 3), cpu_s=round(ru.ru_utime + ru.ru_stime, 3), rss_MB=round(rss, 1),
               tree_rss_MB=round(max(rss, peak[0] / 1024), 1))
    print(json.dumps(res))
    return 0


def measure(cmd, log, cwd=None, env=None, timeout=0, max_rss=0):
    """Run cmd through a new helper process; its output is appended to the file log.

    Returns {'rc': exit status (negative: signal), 's': wall seconds, 'cpu_s': CPU seconds of the command and its
    descendants, 'rss_MB': peak resident memory of the largest of these processes, 'tree_rss_MB': largest sampled
    sum over all of them, 'stopped': why the helper ended the command early ('' if it did not)}."""
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), '--helper', log, cwd or '', str(timeout),
                          str(max_rss)] + list(cmd), stdout=subprocess.PIPE, env=env)
    try:
        out = p.communicate()[0]
    except BaseException:                               # interrupted: the helper ends the command, then we go
        try:
            p.terminate()
            p.wait(timeout=20)
        except Exception:
            p.kill()
        raise
    try:
        return json.loads(out.decode().strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'rc': -1, 'stopped': 'the measuring helper failed (exit %d)' % p.returncode}


# ------------------------------------------------------------------------------------------------------ small helpers

def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 22), b''):
            h.update(c)
    return h.hexdigest()


def files(root):
    """[(path relative to root, size)] of the regular files below root; links are not followed."""
    found = []
    for d, _, names in os.walk(root):
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p) and not os.path.islink(p):
                found.append((os.path.relpath(p, root), os.path.getsize(p)))
    return sorted(found)


def _out(cmd, env=None):
    """Output of a short command, '' if it cannot be run or fails."""
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                           timeout=120)
    except (OSError, subprocess.SubprocessError):
        return ''
    return p.stdout.decode(errors='replace').strip() if p.returncode == 0 else ''


def mem_available_MiB():
    """Memory the system can still hand out without swapping (Linux: MemAvailable); None if unknown."""
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


# --------------------------------------------------------------------------------- how a restored file differs

# What str.strip() removes from a line that was read as ISO-8859-1, as bytes.
BLANKS = b' \t\n\x0b\x0c\r\x1c\x1d\x1e\x1f\x85\xa0'
CLF_TIME = re.compile(rb'\[\d{2}/[A-Za-z]{3}/\d{4}:\d{2}:\d{2}:\d{2}')
TOKENS = re.compile(rb'([ \t:=,])')          # the token delimiters of LogReducer; fine enough for any tool
ENDINGS = {(b'', b'\n'): 'final line feed added', (b'\n', b''): 'final line feed lost',
           (b'\r\n', b'\n'): 'CR LF restored as LF', (b'\r\n', b''): 'CR LF lost at the end of the file',
           (b'\n', b'\r\n'): 'LF restored as CR LF', (b'', b'\r\n'): 'CR LF added at the end of the file'}
WINDOW = 64                                  # lines looked ahead to find where two files agree again
FAR = 250000                                 # ... and for a whole run of lines that is missing or was added
LOST = 2000                                  # so many lines in a row without any agreement: stop comparing
NOT_QUOTED = ('ds1_access.log',)             # no piece of a line of these logs goes into the results (its original deposit is now restricted)


def _int(x):
    """Value of a token made of ASCII digits with an optional sign, None for anything else (or absurdly long)."""
    if len(x) > 400 or not (x[1:] if x[:1] in (b'-', b'+') else x).isdigit():
        return None
    return int(x)


def _token_change(x, y):
    """In words: token x of the original came back as y."""
    if not x.strip(b' \t') and not y.strip(b' \t'):
        return 'white space changed'
    if x == b'-' and y == b'0':
        return '"-" restored as "0"'
    vx, vy = _int(x), _int(y)
    if vy is not None and x.isdigit() and vx is not None:
        if vx == vy:
            return 'leading zeros lost' if len(y) < len(x) else 'number written differently'
        if vx > 2 ** 63 - 1 and vy == -1:
            return 'number beyond 64 bits restored as -1'
        if (vx - vy) % 2 ** 32 == 0:
            return 'number reduced modulo 2^32'
        return 'number changed'
    if vy is not None:                                  # C's atoi: optional sign, then the digits that follow
        m = re.match(rb'[+-]?\d{1,400}', x)
        vx = int(m.group()) if m else 0
        if vx == vy or (vx - vy) % 2 ** 32 == 0:
            return 'token restored as the number it starts with (0 if none)'
        return 'token restored as another number'
    if x.decode('latin-1').encode('utf-8') == y:
        return 'bytes >= 0x80 re-encoded (read as ISO-8859-1, written as UTF-8)'
    if x.decode('utf-8', 'replace').encode('utf-8') == y:
        return 'invalid UTF-8 replaced by U+FFFD'
    if b'\0' in x and x.replace(b'\0', b'') == y:
        return 'NUL bytes removed'
    if b'\0' in x and x.split(b'\0')[0] == y:
        return 'token cut at a NUL byte'
    if y and x.startswith(y):
        return 'token cut short'
    return 'other change within a token'


def _ending(x):
    return b'\r\n' if x.endswith(b'\r\n') else b'\n' if x.endswith(b'\n') else b''


def _line_changes(a, b, endings=True):
    """In words: how line b of the restored file differs from line a of the original (a != b)."""
    ea, eb = _ending(a), _ending(b)
    x, y = a[:len(a) - len(ea)], b[:len(b) - len(eb)]
    out = set()
    if ea != eb and endings:
        out.add(ENDINGS.get((ea, eb), 'line ending changed'))
    if x == y:
        return out
    if x.strip(BLANKS) != x and y.strip(BLANKS) == y:
        out.add('blanks at the ends of the line removed')
        x = x.strip(BLANKS)
        if x == y:
            return out
    ma, mb = CLF_TIME.search(x), CLF_TIME.search(y)
    if ma and mb and ma.group() != mb.group() and x[:ma.start()] == y[:mb.start()]:
        out.add('timestamp changed')
        y = y[:mb.start()] + ma.group() + y[mb.end():]
        if x == y:
            return out
    ta, tb = TOKENS.split(x), TOKENS.split(y)
    if len(ta) == len(tb):
        out.update(_token_change(p, q) for p, q in zip(ta, tb) if p != q)
    elif x.split() == y.split():
        out.add('white space changed')
    elif not y:
        out.add('line restored empty')
    elif x.startswith(y):
        out.add('line cut short')
    elif x.endswith(y):
        out.add('beginning of the line lost')
    elif b'\0' in x and x.replace(b'\0', b'') == y:
        out.add('NUL bytes removed')
    else:
        out.add('other change')
    return out


def _common(x, y):
    """Length of the common prefix of two byte strings."""
    lo, hi = 0, min(len(x), len(y))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if x[:mid] == y[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _likeness(a, b):
    """How much two lines look like versions of one line, 0 to 1: the share of the longer one that they have in
    common at their beginning and end; at least 0.5 if they agree in most of their words. 1 only if equal."""
    if a is None or b is None:
        return 0.0
    x, y = a.rstrip(b'\r\n'), b.rstrip(b'\r\n')
    if not x or not y:
        return 1.0 if x == y else 0.0
    p = _common(x, y)
    s = _common(x[p:][::-1], y[p:][::-1])
    like = (p + s) / max(len(x), len(y))
    if like < 0.5:
        wa, wb = x.split(), y.split()
        if len(wa) == len(wb) > 3 and 2 * sum(1 for u, v in zip(wa, wb) if u == v) >= len(wa):
            like = 0.5
    return like


class _Ahead:
    """The lines of a file, with a look at the ones to come."""

    def __init__(self, f):
        self.read, self.buf, self.at, self.n = f.readline, [], 0, 0       # n: lines taken so far

    def left(self):
        """Lines that were read ahead and not taken yet."""
        return len(self.buf) - self.at

    def peek(self, k=0):
        """The k-th line from here (0 = the next one), None beyond the end."""
        while len(self.buf) - self.at <= k:
            line = self.read()
            if not line:
                return None
            self.buf.append(line)
        return self.buf[self.at + k]

    def take(self, k=1):
        self.at += k
        self.n += k
        if self.at == len(self.buf) or self.at > 4096:
            del self.buf[:self.at]
            self.at = 0


def _agree_again(A, B):
    """(i, j) with the smallest i + j such that line i from here in A equals line j from here in B and the lines
    after them agree too (or both files end there); None if there is no such place within WINDOW lines."""
    ahead = {}
    for j in range(WINDOW):
        line = B.peek(j)
        if line is None:
            break
        ahead.setdefault(line, []).append(j)
    best = None
    for i in range(WINDOW):
        a = A.peek(i)
        if a is None:
            if B.peek(WINDOW - 1) is None:              # both end within the window: they agree at their ends
                j = B.left()
                if best is None or i + j < sum(best):
                    best = (i, j)
            break
        if best is not None and i >= sum(best):
            break
        for j in ahead.get(a, ()):
            if A.peek(i + 1) == B.peek(j + 1) and (i or j) and (best is None or i + j < sum(best)):
                best = (i, j)
                break
    return best


def difference(src, restored, quote=True):
    """How the file restored differs from the file src; both are read line by line (a line ends at LF).

    Returns the entries described at the top: restored_size, src_lines, restored_lines, diff_lines, lines_changed,
    lines_missing, lines_added, first_diff_line, diff_classes, diff_examples, diff_note. With quote=False the last two
    name the lines but do not quote them."""
    count = collections.Counter()
    example = {}
    tally = {'changed': 0, 'missing': 0, 'added': 0, 'first': None, 'note': ''}

    def cut(x, k):
        """A piece of line x around byte k, readable in a JSON file."""
        lo = max(0, k - 30)
        return ('...' if lo else '') + repr(x[lo:k + 30])[2:-1] + ('...' if k + 30 < len(x) else '')

    def record(kind, labels, line_no, a, b):
        tally[kind] += 1
        label = ' + '.join(sorted(labels))
        count[label] += 1
        if label not in example or tally['first'] is None:
            k = _common(a or b'', b or b'')
            text = 'line %d' % line_no
            if quote:
                text += ': ' + ('restored line ' + cut(b, 0) if a is None else
                                cut(a, k) + (' restored as ' + cut(b, k) if b is not None else ''))
            example.setdefault(label, text)
            if tally['first'] is None:
                tally['first'] = line_no
                tally['note'] = 'first difference in line %d at byte %d (%s)' % (line_no, k + 1, label) + (': ' + text if quote else '')

    with open(src, 'rb') as fa, open(restored, 'rb') as fb:
        A, B = _Ahead(fa), _Ahead(fb)
        astray = 0                                      # lines in a row for which nothing could be matched
        while astray < LOST:
            if not A.buf and not B.buf:                 # the usual case, kept short: the next lines are equal
                a, b = A.read(), B.read()
                if a == b:
                    if not a:
                        break
                    A.n += 1
                    B.n += 1
                    astray = 0
                    continue
                if a:
                    A.buf.append(a)
                if b:
                    B.buf.append(b)
            a, b = A.peek(), B.peek()
            if a == b:
                if a is None:
                    break
                A.take()
                B.take()
            elif a is None:
                record('added', {_absent(b, 'added')}, A.n, None, b)
                B.take()
            elif b is None:
                record('missing', {_absent(a, 'missing')}, A.n + 1, a, None)
                A.take()
            else:
                parts = a[:len(a) - len(_ending(a))].split(b'\r')
                if len(parts) > 1 and not parts[-1] and not _ending(a):
                    parts.pop()                         # a CR at the very end of the file ends the last line
                got = [B.peek(k) for k in range(len(parts))] if len(parts) > 1 else []
                a1, b1 = A.peek(1), B.peek(1)
                if got and None not in got and all(_likeness(p, g) >= 0.5 for p, g in zip(parts, got)):
                    labels = {'line broken at its carriage returns'}
                    for p, g in zip(parts, got):        # one line came back as several: what else happened to it?
                        if p != g.rstrip(b'\n'):
                            labels |= _line_changes(p, g, endings=False)
                    record('changed', labels, A.n + 1, a, got[0])
                    A.take()
                    B.take(len(parts))
                elif a1 == b1:                          # the lines after them agree: one line, changed
                    record('changed', _line_changes(a, b), A.n + 1, a, b)
                    A.take()
                    B.take()
                else:                                   # is b a version of a, or of the line after a (a is gone),
                    like = _likeness(a, b)              # or is a the line after b (b was put in)?
                    gone, put_in = _likeness(a1, b), _likeness(a, b1)
                    if max(like, gone, put_in) < 0.5:
                        astray = _realign(A, B, record, astray)
                        continue
                    if like >= max(gone, put_in):
                        record('changed', _line_changes(a, b), A.n + 1, a, b)
                        A.take()
                        B.take()
                    elif gone >= put_in:
                        record('missing', {_absent(a, 'missing')}, A.n + 1, a, None)
                        A.take()
                    else:
                        record('added', {_absent(b, 'added')}, A.n, None, b)
                        B.take()
            astray = 0
        d = {'restored_size': os.path.getsize(restored)}
        if astray >= LOST:
            count['not compared: the files do not agree again'] = 1
            tally['note'] += ('; from line %d on the two files have nothing in common any more and were not '
                              'compared further' % (A.n + 1))
        for X in (A, B):                                # count what is left (nothing, unless the comparison gave up)
            while X.peek() is not None:
                X.take(X.left())
    d.update(src_lines=A.n, restored_lines=B.n, diff_lines=tally['changed'] + tally['missing'],
             lines_changed=tally['changed'], lines_missing=tally['missing'], lines_added=tally['added'],
             first_diff_line=tally['first'], diff_classes=dict(sorted(count.items())),
             diff_examples=dict(sorted(example.items())), diff_note=tally['note'])
    return d


def _absent(line, how):
    return ('empty line ' if not line.strip(BLANKS) else 'line ') + how


def _far(A, B):
    """(i, 0) or (0, j) like _agree_again, for a long run of lines that is missing or was added: the next two
    lines of one file are looked for among the FAR lines to come of the other."""
    for X, Y, order in ((A, B, 1), (B, A, -1)):
        y0, y1 = Y.peek(0), Y.peek(1)
        for k in range(1, FAR):
            x = X.peek(k)
            if x is None:
                break
            if x == y0 and X.peek(k + 1) == y1:
                return (k, 0)[::order]
    return None


def _realign(A, B, record, astray):
    """The next lines of the two files are not versions of each other: find where the files agree again and
    account for the lines in between. Returns the new count of lines for which nothing could be matched."""
    where = _agree_again(A, B) or (astray < 3 and _far(A, B)) or None
    if where is None:                                   # no agreement in sight: take the two lines as a pair
        record('changed', {'other change'}, A.n + 1, A.peek(), B.peek())
        A.take()
        B.take()
        return astray + 1
    i, j = where
    # Lay the i lines of the one file beside the j lines of the other so that the pairs look as alike as possible.
    like = [[_likeness(A.peek(k), B.peek(l)) if i and j else 0.0 for l in range(j)] for k in range(i)]
    best = [[0.0] * (j + 1) for _ in range(i + 1)]
    for k in range(i - 1, -1, -1):
        for l in range(j - 1, -1, -1):
            pair = best[k + 1][l + 1] + like[k][l] if like[k][l] >= 0.5 else -1.0
            best[k][l] = max(pair, best[k + 1][l], best[k][l + 1])
    k = l = 0
    gone, put_in = [], []                               # lines between two pairs: (line number, line)
    first = A.n + 1

    def flush():
        while gone and put_in:                          # as many lines went as came: call them changed
            (n, a), (_, b) = gone.pop(0), put_in.pop(0)
            record('changed', {'other change'}, n, a, b)
        for n, a in gone:
            record('missing', {_absent(a, 'missing')}, n, a, None)
        for n, b in put_in:
            record('added', {_absent(b, 'added')}, n, None, b)
        del gone[:], put_in[:]

    while k < i or l < j:
        if k < i and l < j and like[k][l] >= 0.5 and best[k][l] == best[k + 1][l + 1] + like[k][l]:
            flush()
            if A.peek(k) != B.peek(l):
                record('changed', _line_changes(A.peek(k), B.peek(l)), first + k, A.peek(k), B.peek(l))
            k, l = k + 1, l + 1
        elif k < i and (l == j or best[k][l] == best[k + 1][l]):
            gone.append((first + k, A.peek(k)))
            k += 1
        else:
            put_in.append((first + k - 1, B.peek(l)))
            l += 1
    flush()
    A.take(i)
    B.take(j)
    return 0


# ---------------------------------------------------------------------------------------------- the tools themselves

def clp_exe(tools):
    return os.path.join(tools, 'clp', 'usr', 'bin', 'clp')


def lr_env(tools):
    """Environment for LogReducer: its scripts start "python3" themselves, so the interpreter that --install has
    prepared for them (with pandas) goes first on the PATH."""
    env = dict(os.environ)
    venv = os.path.join(tools, 'LogReducer-venv', 'bin')
    if os.path.isdir(venv):
        env['PATH'] = venv + os.pathsep + env.get('PATH', '')
        env.pop('PYTHONHOME', None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'                # no __pycache__ inside the tool's directory
    return env


def lr_options(param):
    """{'L': .., 'R': .., 'T': .., 'F': .., 'seed': .., 'TLN': .., 'best': ..} from a logreducer=<param> job."""
    o = {}
    for x in param.split('/'):
        m = re.match(r'(L|T|F|seed)(\d+)$|(R)(\d*\.?\d+)$', x)
        if m:
            o[m.group(1) or m.group(3)] = m.group(2) or m.group(4)
        elif x in ('best', 'TLN'):
            o[x] = True
        elif x != 'default':
            raise ValueError('unknown LogReducer setting %r in logreducer=%s' % (x, param))
    for k in ('L', 'T', 'F'):
        if k in o and int(o[k]) < 1:
            raise ValueError('LogReducer setting %s%s in logreducer=%s: must be at least 1' % (k, o[k], param))
    return o


def lr_blocks(path):
    """Number of blocks LogReducer.py cuts a file into. It reads the file as text, where CR, LF and CR LF each end
    a line, writes a block whenever LR_BLOCK lines have come together and one more block for the rest at the end
    of the file, even if nothing is left."""
    lines = 0
    last = b''
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 22), b''):
            lines += c.count(b'\n') + c.count(b'\r') - c.count(b'\r\n')
            if last == b'\r' and c[:1] == b'\n':        # a CR LF cut in two by the reading was counted twice
                lines -= 1
            last = c[-1:]
    if last not in (b'', b'\n', b'\r'):
        lines += 1                                      # the last line has no line end
    return lines // LR_BLOCK + 1


def lr_plan(o, blocks, mode):
    """How a LogReducer job is run: (-TN or None, -FN or None, what to call it, threads, blocks per worker)."""
    if 'T' in o:                                        # spelled out: run as written
        t = int(o['T'])
        return o['T'], o.get('F'), 'as given', t, int(o['F']) if 'F' in o else max(1, blocks // t)
    step = int(o['F']) if 'F' in o else max(1, blocks // LR_THREADS)       # the tool's own rule for its 4 threads
    if mode == 'auto':
        together = min(LR_THREADS, -(-blocks // step))
        free = mem_available_MiB()
        mode = 'default' if free is not None and free >= together * LR_WORKER_MIB + LR_SPARE_MIB else 'one'
    if mode == 'default':
        return None, o.get('F'), 'default', LR_THREADS, step
    return '1', str(step), 'one-worker', 1, step


def find_tools(tools=TOOLS):
    """{name: version} of the tools that can be run here: 'clp', 'logreducer', 'hcclog3', and the command-line
    programs 'gzip-cli', 'xz-cli', 'zstd-cli'."""
    tools = os.path.abspath(tools)
    found = {}
    v = _out([clp_exe(tools), '--version'])
    if re.match(r'\d+\.\d+', v):
        found['clp'] = 'CLP ' + v.split()[0]
    d = os.path.join(tools, 'LogReducer')
    if all(os.path.isfile(os.path.join(d, x)) for x in LR_FILES):
        seven = re.search(r'7-Zip[^\n:]*?(\d+\.\d+)', _out(['7za']))
        pandas = _out(['python3', '-c', LR_PROBE], env=lr_env(tools))
        if seven and pandas:
            commit = _out(['git', '-C', d, 'rev-parse', '--short=10', 'HEAD']) if os.path.isdir(os.path.join(d, '.git')) else ''
            with open(os.path.join(d, 'LengthSearch.cpp'), errors='replace') as f:
                fixed = 'push_back(tempnode);\n    return 0;' in f.read()
            found['logreducer'] = 'LogReducer %s%s, 7-Zip %s, pandas %s' % (
                commit or '(unknown commit)', ' + ' + LR_PATCH_NAME if fixed else '', seven.group(1), pandas.split()[-1])
    v = _out([sys.executable, HCCLOG, '--version'])
    if v.startswith('HCCLog'):
        found['hcclog3'] = v.split('\n')[0]
    for exe in ('gzip', 'xz', 'zstd'):
        v = _out([exe, '--version'])
        if v:
            found[exe + '-cli'] = v.split('\n')[0].strip(' *')
    return found


def how_to_install(name, tools=TOOLS):
    me = os.path.join(os.path.basename(HERE), os.path.basename(__file__))
    if name == 'clp':
        return ('CLP is not installed below %s. Install it (no root needed) with\n'
                '  python3 %s --install clp --tools %s\n'
                'which downloads %s,\nchecks its SHA-256 and unpacks it with "dpkg-deb -x" into %s.'
                % (tools, me, tools, CLP_URL, os.path.join(tools, 'clp')))
    if name == 'logreducer':
        return ('LogReducer cannot be run from %s. Install it with\n'
                '  python3 %s --install logreducer --tools %s\n'
                'which clones %s (commit %s),\napplies %s, runs "make" and prepares a Python with pandas < 3 for its '
                'training.\nIt also needs g++, make, git and 7za (sudo apt install -y g++ make git p7zip-full).'
                % (os.path.join(tools, 'LogReducer'), me, tools, LR_URL, LR_COMMIT[:10], LR_PATCH_NAME))
    if name.endswith('-cli'):
        return 'The program %s was not found on the PATH (sudo apt install -y gzip xz-utils zstd).' % name[:-4]
    return '%s was not found (expected %s).' % (name, HCCLOG)


def install(names, tools=TOOLS):
    """Fetch and build the named tools below the directory tools (see how_to_install)."""
    tools = os.path.abspath(tools)
    os.makedirs(tools, exist_ok=True)
    if 'clp' in names:
        import urllib.request
        d = os.path.join(tools, 'clp')
        deb = os.path.join(d, CLP_DEB)
        os.makedirs(d, exist_ok=True)
        if not (os.path.isfile(deb) and sha256(deb) == CLP_SHA256):
            print('downloading', CLP_URL, flush=True)
            urllib.request.urlretrieve(CLP_URL, deb)
        if sha256(deb) != CLP_SHA256:
            raise SystemExit('%s: SHA-256 is %s, expected %s' % (deb, sha256(deb), CLP_SHA256))
        subprocess.check_call(['dpkg-deb', '-x', deb, d])
    if 'logreducer' in names:
        d = os.path.join(tools, 'LogReducer')
        git = ['git', '-C', d]
        if not os.path.isdir(os.path.join(d, '.git')):          # never let git fall back to a repository around it
            subprocess.check_call(['git', 'clone', '-q', LR_URL, d])
        if _out(git + ['rev-parse', 'HEAD']) != LR_COMMIT:
            subprocess.check_call(git + ['checkout', '-q', LR_COMMIT])
        patch = os.path.join(tools, LR_PATCH_NAME)
        with open(patch, 'w') as f:
            f.write(LR_PATCH)
        if subprocess.call(git + ['apply', '--reverse', '--check', patch], stderr=subprocess.DEVNULL) != 0:
            subprocess.check_call(git + ['apply', patch])       # not applied yet
        subprocess.check_call(['make', '-C', d])
        venv = os.path.join(tools, 'LogReducer-venv')           # a python3 with pandas for the tool's own scripts
        py = os.path.join(venv, 'bin', 'python3')
        if not _out([py, '-c', LR_PROBE]):
            shutil.rmtree(venv, ignore_errors=True)
            make = [sys.executable, '-m', 'venv', '--system-site-packages']
            if subprocess.call(make + [venv], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
                shutil.rmtree(venv, ignore_errors=True)         # no ensurepip here: the system's packages have to do
                subprocess.check_call(make + ['--without-pip', venv])
            if not _out([py, '-c', LR_PROBE]):
                subprocess.check_call([py, '-m', 'pip', 'install', '-q', LR_PANDAS])
    found = find_tools(tools)
    for n in names:
        print('%-11s %s' % (n, found.get(n, 'NOT USABLE - ' + how_to_install(n, tools))))
    return 0 if all(n in found for n in names) else 3


# ------------------------------------------------------------------------------------- compress, restore, compare

class _Run:
    """One compression and restoration of one file by one tool: scratch directory, measured steps, result line."""

    def __init__(self, src, work, tools, timeout, max_rss, lr_mode='auto'):
        self.src, self.work, self.tools, self.lr_mode = src, work, tools, lr_mode
        self.limits = dict(timeout=timeout, max_rss=max_rss)
        self.log = os.path.join(work, 'commands.log')
        self.e = {'in_size': os.path.getsize(src), 'timing': 'cli-wall', 'cmds': []}
        self.archive = self.restored = None
        self.out_from = 0
        self.names = []                                 # what plain() replaces: every path as given and as it really is
        for path, name in ((src, 'IN'), (work, 'W'), (tools, 'TOOLS'), (os.path.dirname(src), 'INDIR'),
                           (os.path.dirname(HERE), 'REPO'), (sys.executable, 'python3')):
            self.names += [(p, name) for p in {path, os.path.realpath(path)} if len(p) > 1]
        self.names.sort(key=lambda x: -len(x[0]))       # a path before the directories that contain it

    def path(self, *names):
        return os.path.join(self.work, *names)

    def step(self, phase, cmd, cwd=None, env=None):
        """Run one command and add its time and memory to phase ('train', 'comp', 'decomp', 'check'). False if it
        failed."""
        e = self.e
        e['cmds'].append(self.plain(' '.join(cmd)))
        self.out_from = os.path.getsize(self.log) if os.path.exists(self.log) else 0
        m = measure(cmd, self.log, cwd, env, **self.limits)
        for ph in ((phase, 'comp') if phase == 'train' else (phase,)):
            if 's' in m:
                e[ph + '_s'] = round(e.get(ph + '_s', 0) + m['s'], 3)
                e[ph + '_cpu_s'] = round(e.get(ph + '_cpu_s', 0) + m['cpu_s'], 3)
                for k in ('_rss_MB', '_tree_rss_MB'):
                    e[ph + k] = max(e.get(ph + k, 0), m[k[1:]])
        if m['stopped'] or m['rc'] != 0:
            how = m['stopped'] or ('killed by signal %d' % -m['rc'] if m['rc'] < 0 else 'exit status %d' % m['rc'])
            return self.fail('%s: %s. %s' % (phase, how, self.output().strip()[-300:]), phase, m['rc'])
        return True

    def plain(self, text):
        """text with the paths of this run replaced by names, so that result lines do not depend on the machine."""
        for path, name in self.names:
            text = text.replace(path, name)
        return text

    def output(self):
        """What the last command printed, plain: a message is cut to its end only after the paths are gone, because
        a path that was cut in two is not recognised any more."""
        with open(self.log, 'rb') as f:
            f.seek(self.out_from)
            said = f.read().decode(errors='replace')
        return self.plain(said.split('\n', 1)[-1] if said.startswith('$ ') else said)      # without "$ command"

    def fail(self, why, phase=None, rc=None):
        self.e['error'] = self.plain(why)
        if phase:
            self.e['error_phase'] = phase
        if rc is not None:
            self.e['error_rc'] = rc
        return False

    def stored(self, parts):
        e = self.e
        e['out_parts'] = parts
        e['out_size'] = sum(parts.values())
        e['ratio'] = round(e['in_size'] / e['out_size'], 3) if e['out_size'] else None


def _clp(r, param):
    exe = clp_exe(r.tools)
    r.archive = r.path('arc')
    level = [] if param == 'default' else ['--compression-level', str(int(param))]
    if not r.step('comp', [exe, 'c'] + level + ['--remove-path-prefix', os.path.dirname(r.src), r.archive, r.src]):
        return
    parts = {'segments': 0, 'dictionaries': 0, 'metadata': 0}
    for rel, size in files(r.archive):
        kind = ('segments' if os.path.basename(os.path.dirname(rel)) == 's' else
                'dictionaries' if rel.endswith(('.dict', '.segindex')) else 'metadata')
        parts[kind] += size
    r.stored(parts)
    if not r.step('decomp', [exe, 'x', r.archive, r.path('out')]):
        return
    got = files(r.path('out'))
    if len(got) != 1:                                   # "clp x" also exits with 0 when it finds nothing to restore
        return r.fail('decomp: clp x restored %d files instead of one' % len(got), 'decomp')
    r.restored = r.path('out', got[0][0])


def _lr_start(r):
    """Link the input into the scratch directory; the link, or None if LogReducer cannot work there."""
    if not SHELL_SAFE.match(r.work):
        r.fail('LogReducer pastes its arguments into shell commands: the path of the scratch directory must not '
               'contain spaces or other special characters (choose another --tmp)', 'train')
        return None
    os.mkdir(r.path('in'))
    link = r.path('in', 'lr_input.log')                 # the tool writes <input>.sample and lr_input_Segment/ beside it
    os.symlink(r.src, link)
    return link


def _lr_train(r, o, link, tpl):
    d, env = os.path.join(r.tools, 'LogReducer'), lr_env(r.tools)
    r.relations = ['-TL', 'N'] if 'TLN' in o else []
    train = ['python3', 'training.py', '-I', link, '-T', tpl] + (['-L', o['L']] if 'L' in o else []) + r.relations
    if 'seed' in o:
        if not r.step('train', ['python3', '-c', LR_SEEDED, o['seed'], link, link + '.sample', o.get('R', '0.001')], d, env):
            return False
        train += ['-m', 'Sam']
    elif 'R' in o:
        train += ['-R', o['R']]
    if not r.step('train', train, d, env):
        return False
    if not (os.path.isfile(tpl + 'template.col') and os.path.isfile(tpl + 'head.format')):
        return r.fail('train: no template.col / head.format written ' + r.output()[-300:], 'train')
    return True


def _lr_compress(r, link, tpl, arc, tn, fn, phase='comp'):
    """LogReducer.py with the given -TN and -FN (None: not passed). [(block file, size)], or None if it failed."""
    comp = ['python3', 'LogReducer.py', '-I', link, '-T', tpl, '-O', arc]
    comp += (['-TN', tn] if tn else []) + (['-FN', fn] if fn else []) + r.relations
    done = r.step(phase, comp, os.path.join(r.tools, 'LogReducer'), lr_env(r.tools))
    shutil.rmtree(r.path('in', 'lr_input_Segment'), ignore_errors=True)     # the tool's own copy of the input
    if not done:
        return None
    errors = re.findall(r'Main finished, total time cost: \S+ , error num: (\d+)', r.output())
    blocks = [(n, s) for n, s in files(arc) if re.match(r'\d+\.7z$', n)]
    if errors != ['0'] or not blocks:
        r.fail('%s: LogReducer.py wrote %d blocks and reported "error num: %s" %s'
               % (phase, len(blocks), ''.join(errors) or '?', ' | '.join(re.findall(r'Error Occur[^\n]*', r.output())[:3])),
               phase, 0)
        return None
    return blocks


def _lr_kept(r, tpl, name):
    """Copy the template files that LogRestore.py reads, and no others. (the copy, bytes left behind)"""
    kept = r.path(name) + '/'
    os.mkdir(kept)
    unused = 0
    for n, size in files(tpl):
        if re.match(r'(head\.format|template\.col|E\d+basic\.rule)$', n):
            shutil.copy2(tpl + n, kept + n)
        else:
            unused += size
    return kept, unused


def _lr_restore(r, arc, kept, rest, tn, phase='decomp'):
    if not r.step(phase, ['python3', 'LogRestore.py', '-I', arc, '-T', kept, '-O', rest] + (['-TN', tn] if tn else []) + r.relations,
                  os.path.join(r.tools, 'LogReducer'), lr_env(r.tools)):
        return False
    errors = re.findall(r'Main finished, total time cost: \S+ , error num: (\d+)', r.output())
    if errors != ['0']:
        r.e['restore_errors'] = int(errors[0]) if errors else None
    if not os.path.isfile(rest):
        return r.fail('%s: LogRestore.py wrote no file %s' % (phase, r.output()[-300:]), phase, 0)
    return True


def _logreducer(r, param):
    o = lr_options(param)
    link = _lr_start(r)
    if not link:
        return
    blocks_n = lr_blocks(r.src)
    tn, fn, mode, threads, step = lr_plan(o, blocks_n, r.lr_mode)
    r.e.update(lr_mode=mode, lr_threads=threads, lr_blocks_per_worker=step)
    if o.get('best'):
        r.e['best'] = True
    tpl, arc, rest = r.path('tpl') + '/', r.path('arc') + '/', r.path('out', 'restored.log')
    r.archive = arc
    if not _lr_train(r, o, link, tpl):
        return
    blocks = _lr_compress(r, link, tpl, arc, tn, fn)
    if blocks is None:
        return
    if len(blocks) != blocks_n:                         # the choice of F above rests on this number
        return r.fail('comp: LogReducer.py wrote %d blocks where %d were expected' % (len(blocks), blocks_n), 'comp', 0)
    kept, unused = _lr_kept(r, tpl, 'tpl_kept')
    r.stored({'blocks_7z': sum(s for _, s in blocks), 'template': sum(s for _, s in files(kept))})
    r.e.update(blocks=len(blocks), template_not_counted=unused)
    if _lr_restore(r, arc, kept, rest, tn):
        r.restored = rest


def _lr_modes(r, param):
    """Not a measurement: does one worker with F = blocks // 4 write what LogReducer's default writes?"""
    o = lr_options(param)
    link = _lr_start(r)
    if not link:
        return
    blocks_n = lr_blocks(r.src)
    step = max(1, blocks_n // LR_THREADS)
    tpl = r.path('tpl') + '/'
    if not _lr_train(r, o, link, tpl):
        return
    kept, _ = _lr_kept(r, tpl, 'tpl_kept')
    # Side "parallel": the README command as it is, or with T<n> the same block groups on n threads.
    sides = (('parallel', o.get('T'), str(step) if 'T' in o else None), ('one', '1', str(step)))
    data, digest = {}, {}
    r.e.update(check='logreducer-modes', blocks=blocks_n, blocks_per_worker=step)
    for side, tn, fn in sides:
        arc, rest = r.path('arc_' + side) + '/', r.path('out_' + side, 'restored.log')
        blocks = _lr_compress(r, link, tpl, arc, tn, fn, 'check')
        if blocks is None:
            return
        r.e[side] = {'threads': int(tn or LR_THREADS), 'FN': fn or 'not passed', 'blocks': len(blocks),
                     'blocks_7z': sum(s for _, s in blocks)}
        for name, _ in blocks:                          # compare what the blocks hold, not the 7z files around it
            into = r.path('x_' + side, name)
            if not _out(['7za', 'x', '-y', '-o' + into, arc + name]):
                return r.fail('check: 7za cannot unpack %s of side %s' % (name, side), 'check')
            data[side, name] = sorted((n, sha256(os.path.join(into, n))) for n, _ in files(into))
            shutil.rmtree(into)
        if not _lr_restore(r, arc, kept, rest, tn, 'check'):
            return
        digest[side] = sha256(rest)
        r.restored = rest
    names = sorted(set(n for _, n in data))
    same = [n for n in names if data.get(('parallel', n)) == data.get(('one', n)) is not None]
    r.e.update(blocks_with_same_data=len(same), restored_identical=digest['parallel'] == digest['one'],
               same=len(same) == len(names) == blocks_n and digest['parallel'] == digest['one'])
    r.archive = r.path('arc_one') + '/'


def _hcclog(r, param):
    parts = param.split('/')
    os.mkdir(r.path('arc'))
    os.mkdir(r.path('out'))
    r.archive = r.path('arc', 'log.hcc')
    cmd = [sys.executable, HCCLOG, 'compress', r.src, r.archive]
    if parts[0] != 'cli':
        backend, level = parts[0].split(':')
        cmd += ['--backend', backend, '--level', level]
    for x in parts[1:]:
        cmd += [{'c': '--chunk-mb', 'j': '--jobs'}[x[0]], x[1:]]
    if not r.step('comp', cmd):
        return
    said = r.output().splitlines()                      # the tool's summary and its stage times, as bench.py keeps them
    r.e['log'] = ([l for l in said if l.startswith('[hcclog]')] or [''])[-1]
    stages = [l for l in said if l.startswith('[hcclog-time]')]
    if stages:
        r.e['stages'] = {k: float(v) for k, v in re.findall(r'(\S+)=([0-9.]+)s', stages[-1])}
    r.stored({'archive': os.path.getsize(r.archive)})
    if r.step('decomp', [sys.executable, HCCLOG, 'decompress', r.archive, r.path('out', 'restored.log')]):
        r.restored = r.path('out', 'restored.log')


def _stream(exe):
    """A runner for a compressor that works from standard input to standard output (gzip, xz, zstd)."""
    def run(r, param):
        os.mkdir(r.path('arc'))
        os.mkdir(r.path('out'))
        r.archive, rest = r.path('arc', 'log.' + exe), r.path('out', 'restored.log')
        # "exec": the measured process is the compressor, not the shell that connects the files
        if not r.step('comp', ['sh', '-c', 'exec "$0" "$1" -c < "$2" > "$3"', exe, '-' + param, r.src, r.archive]):
            return
        r.stored({'archive': os.path.getsize(r.archive)})
        if r.step('decomp', ['sh', '-c', 'exec "$0" -d -c < "$1" > "$2"', exe, r.archive, rest]):
            r.restored = rest
    return run


RUNNERS = {'clp': _clp, 'logreducer': _logreducer, 'hcclog3': _hcclog, 'lrmodes': _lr_modes,
           'gzip-cli': _stream('gzip'), 'xz-cli': _stream('xz'), 'zstd-cli': _stream('zstd')}
NEEDS = {'lrmodes': 'logreducer'}                       # job -> the tool it runs, where the names differ


def check_job(tool, param):
    """Raise ValueError unless tool=param is a job this script can run."""
    if tool not in RUNNERS:
        raise ValueError('unknown job %s=%s (tools: %s)' % (tool, param, ', '.join(RUNNERS)))
    if tool == 'clp' and not re.match(r'(default|[1-9]|1\d)$', param):
        raise ValueError('clp=%s: the level is a number from 1 to 19, or "default"' % param)
    if tool in ('logreducer', 'lrmodes'):
        o = lr_options(param)
        if tool == 'lrmodes' and ('seed' not in o or set(o) - {'seed', 'T'}):
            raise ValueError('lrmodes=%s: give a seed and at most T, e.g. lrmodes=seed1 or lrmodes=T2/seed1' % param)
    if tool == 'hcclog3' and not re.match(r'(cli|zstd:\d+|xz:\d)(/c\d*\.?\d+)?(/j\d+)?$', param):
        raise ValueError('hcclog3=%s: cli, zstd:<level> or xz:<preset>, then /c<MiB> and /j<n>' % param)
    if tool.endswith('-cli') and not re.match(r'\d{1,2}$', param):
        raise ValueError('%s=%s: the level is a number' % (tool, param))


def roundtrip(tool, param, src, work, tools=TOOLS, timeout=0, max_rss=0, src_sha256=None, lr_mode='auto'):
    """Compress the file src with one tool, restore it and compare the result with src.

    tool, param   a job as on the command line, e.g. ('clp', '3') or ('logreducer', 'default/seed1')
    work          scratch directory; it must not exist yet or be empty. Everything is written below it:
                  arc (the archive; LogReducer also tpl, its template directory), out (the restored file) and
                  commands.log (what the commands printed). The caller removes it.
    timeout, max_rss   stop a command after so many seconds / above so many MiB of resident memory (0 = no limit)
    lr_mode       'auto', 'default' or 'one': see the top of this file
    Returns the result line described at the top (without dataset and rep), plus 'paths': {'archive', 'restored',
    'log'}; 'restored' is None if no file came back. A run that could not be completed has an 'error' entry;
    this includes an exception inside the script, so a caller always gets its line."""
    check_job(tool, param)
    src, work, tools = os.path.abspath(src), os.path.abspath(work), os.path.abspath(tools)
    if os.path.isdir(work) and [n for n in os.listdir(work) if n != OWNER]:
        raise ValueError('scratch directory is not empty: ' + work)
    os.makedirs(work, exist_ok=True)
    r = _Run(src, work, tools, timeout, max_rss, lr_mode)
    e = r.e
    e.update(codec=tool, param=param, at=time.strftime('%Y-%m-%d %H:%M:%S'))
    try:
        need = int(SPACE.get(tool, 1.15) * e['in_size']) + (64 << 20)
        free = shutil.disk_usage(work).free
        if free < need:
            r.fail('not started: %s needs about %d MiB of scratch space for this file, there are %d MiB free '
                   '(choose another --tmp)' % (tool, need >> 20, free >> 20))
        else:
            RUNNERS[tool](r, param)
            if r.restored is None and 'error' not in e:
                r.fail('no restored file')
        if r.restored is not None:
            e['ok'] = sha256(r.restored) == (src_sha256 or sha256(src))
            if not e['ok']:
                e.update(difference(src, r.restored, os.path.basename(src) not in NOT_QUOTED))
    except Exception as err:                            # e.g. a full disk: the row says so, the next job still runs
        r.fail('%s%s: %s' % (e.get('error', '') and e['error'] + ' | ', type(err).__name__, err))
    e['paths'] = {'archive': r.archive, 'restored': r.restored, 'log': r.log}
    return e


# ------------------------------------------------------------------------------------------------------ command line

def machine():
    v = {'python': platform.python_version(), 'platform': platform.platform(), 'cpus': os.cpu_count()}
    try:
        with open('/proc/cpuinfo') as f:
            info = f.read()
        v['cpu'] = re.search(r'model name\s*:\s*(.*)', info).group(1).strip()
        v['virtual'] = bool(re.search(r'^flags\s*:.*\bhypervisor\b', info, re.M))
        with open('/proc/meminfo') as f:
            v['ram_GB'] = round(int(re.search(r'MemTotal:\s*(\d+)', f.read()).group(1)) / 1e6, 1)
    except Exception:
        pass
    return v


def _started(pid):
    """When process pid was started (clock ticks since boot, from /proc), '' if unknown, None if there is none."""
    try:
        with open('/proc/%d/stat' % pid, 'rb') as f:
            s = f.read()
        return s[s.rfind(b')') + 2:].split()[19].decode()
    except (OSError, IndexError):
        if os.path.isdir('/proc/self'):
            return None
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return None
        except OSError:
            pass
        return ''


def _boot():
    try:
        with open('/proc/sys/kernel/random/boot_id') as f:
            return f.read().strip()
    except OSError:
        return ''


def scratch(base):
    """A new scratch directory below base, marked as in use by this process. Directories that an earlier run of
    this script left there when it was killed (their process is gone) are removed first."""
    os.makedirs(base, exist_ok=True)
    for name in sorted(os.listdir(base)):
        d = os.path.join(base, name)
        try:
            with open(os.path.join(d, OWNER)) as f:
                pid, started, boot = (f.read().split() + ['', ''])[:3]
            pid = int(pid)
        except (OSError, ValueError):
            continue                                    # not a directory of this script, or one kept with --keep
        if name.startswith('logtools_') and (boot != _boot() or _started(pid) != started):
            print('removing %s, left behind by an earlier run that was killed' % d, flush=True)
            shutil.rmtree(d, ignore_errors=True)
    tmp = tempfile.mkdtemp(prefix='logtools_', dir=base)
    with open(os.path.join(tmp, OWNER), 'w') as f:
        f.write('%d %s %s\n' % (os.getpid(), _started(os.getpid()) or '', _boot()))
    return tmp


class Lock:
    """An exclusive flock on a file while one job runs: the lock of "flock FILE command"."""

    def __init__(self, path):
        self.path, self.fd = path, None

    def __enter__(self):
        if self.path:
            import fcntl
            self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666)
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print('waiting for the lock %s' % self.path, flush=True)
                fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)                           # closing the file gives the lock back
            self.fd = None


def report(name, tool, param, rep, e):
    """Print one result line; 1 if the job could not be completed (or a check did not hold), else 0."""
    head = '%s %s=%s rep%d:' % (name, tool, param, rep)
    if 'error' in e:
        print(head, 'ERROR', e['error'], flush=True)
        return 1
    if 'check' in e:
        print(head, '%d of %d blocks hold the same data, restored files identical: %s'
              % (e['blocks_with_same_data'], e['blocks'], e['restored_identical']), flush=True)
        return 0 if e['same'] else 1
    line = '%s %s B  ratio %.2f  comp %.2fs  decomp %.2fs  ok=%s' % (
        head, format(e['out_size'], ','), e['ratio'], e['comp_s'], e['decomp_s'], e['ok'])
    if not e['ok']:
        line += '  (%d of %d lines differ: %s)' % (
            e['diff_lines'], e['src_lines'], '; '.join('%d %s' % (c, k) for k, c in e['diff_classes'].items())[:300])
    print(line, flush=True)
    return 0


def _interrupted(signum, _frame):
    raise SystemExit(128 + signum)                      # unwinds through the "finally" that removes the scratch


def main():
    if sys.argv[1:2] == ['--helper']:
        return _helper(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--name', help='dataset label written to the results')
    ap.add_argument('--input', help='raw log file')
    ap.add_argument('--out', help='results file (JSON lines, appended)')
    ap.add_argument('--jobs', default=DEFAULT_JOBS)
    ap.add_argument('--reps', type=int, default=1, help='repetitions of every job (default: %(default)s)')
    ap.add_argument('--first-rep', type=int, default=0, metavar='N',
                    help='number the repetitions from N on, to add repetitions to a results file')
    ap.add_argument('--tmp', default=TMP, help='scratch directory on a real disk; LogReducer: no spaces in its path '
                                               '(default: %(default)s)')
    ap.add_argument('--tools', default=TOOLS, help='where the tools are installed (default: %(default)s)')
    ap.add_argument('--lr-mode', choices=('auto', 'default', 'one'), default='auto',
                    help='LogReducer with its own 4 threads, with one worker at a time, or whichever the free memory allows')
    ap.add_argument('--lock', default=None, metavar='FILE', help='hold an exclusive flock on FILE while a job runs')
    ap.add_argument('--timeout', type=float, default=0, help='stop a command that runs longer than this many seconds')
    ap.add_argument('--max-rss', type=float, default=0,
                    help='stop a command whose processes together hold more resident memory than this many MiB')
    ap.add_argument('--keep', action='store_true', help='keep the scratch directories (archives, restored files, logs)')
    ap.add_argument('--list', action='store_true', help='show the installed tools and exit')
    ap.add_argument('--install', nargs='?', const='clp,logreducer', metavar='TOOLS', help='install clp, logreducer or both')
    ap.add_argument('--diff', nargs=2, metavar=('ORIGINAL', 'RESTORED'), help='describe how two files differ and exit')
    a = ap.parse_args()
    a.tools = os.path.abspath(a.tools)
    if a.diff:
        same = sha256(a.diff[0]) == sha256(a.diff[1])
        print(json.dumps(dict({'ok': same}, **({} if same else difference(*a.diff))), indent=1))
        return 0 if same else 1
    if a.install:
        try:
            return install([n.strip() for n in a.install.split(',') if n.strip()], a.tools)
        except (OSError, subprocess.CalledProcessError) as err:
            print('installation failed:', err)
            return 1
    found = find_tools(a.tools)
    if a.list:
        for n in RUNNERS:
            if n not in NEEDS:
                print('%-11s %s' % (n, found.get(n, 'not installed')))
        return 0 if all(n in found for n in ('clp', 'logreducer', 'hcclog3')) else 3
    if not (a.name and a.input and a.out):
        ap.error('--name, --input and --out are required')
    jobs = [tuple(j.strip().split('=', 1)) for j in a.jobs.split(',') if j.strip()]
    for job in jobs:
        try:
            if len(job) != 2:
                raise ValueError('a job is written <tool>=<param>, not %r' % '='.join(job))
            check_job(*job)
        except ValueError as err:
            ap.error(str(err))
    missing = sorted(set(NEEDS.get(t, t) for t, _ in jobs if NEEDS.get(t, t) not in found))
    if missing:
        for n in missing:
            print(how_to_install(n, a.tools))
        return 3
    src = os.path.abspath(a.input)
    if not os.path.isfile(src):
        print('no such file: %s' % src)
        return 2
    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, _interrupted)
    in_size = os.path.getsize(src)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    tmp = scratch(os.path.abspath(a.tmp))

    def rec(e):
        with open(a.out, 'a') as f:
            f.write(json.dumps(e) + '\n')

    bad = 0
    in_sha = None
    try:
        for n, (tool, param) in enumerate(jobs):
            with Lock(a.lock):                          # one job with its repetitions, alone under the lock
                if in_sha is None:                      # reading a large input disturbs a measurement, too
                    in_sha = sha256(src)
                    floor = measure([sys.executable, '-c', 'pass'], os.devnull).get('rss_MB')
                    rec({'meta': dict(machine(), script=os.path.basename(sys.argv[0]), dataset=a.name,
                                      input=os.path.basename(src), in_size=in_size, sha256=in_sha,
                                      tools={t: found[t] for t in sorted(found)}, rss_floor_MB=floor, lr_mode=a.lr_mode,
                                      locked=bool(a.lock), started=time.strftime('%Y-%m-%d %H:%M:%S'))})
                for rep in range(a.first_rep, a.first_rep + a.reps):
                    work = os.path.join(tmp, '%s_%d_%d' % (tool, rep, n))
                    e = roundtrip(tool, param, src, work, a.tools, a.timeout, a.max_rss, in_sha, a.lr_mode)
                    del e['paths']
                    e.update(dataset=a.name, rep=rep, version=found[NEEDS.get(tool, tool)])
                    rec(e)
                    if not a.keep:
                        shutil.rmtree(work, ignore_errors=True)
                    bad += report(a.name, tool, param, rep, e)
    finally:
        if a.keep:
            try:
                os.remove(os.path.join(tmp, OWNER))     # no owner: the next start leaves the directory alone
            except OSError:
                pass
            print('scratch directories kept in', tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
