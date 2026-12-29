"""LogLite (PVLDB 18(11), 2025, github.com/benzhaotang/LogLite) for benchmarks/newer_tools.py.

Jobs:  loglite=<version>[/k<window>][/t<theta>][/xz<preset>[e]|/zstd<level>]
  b    LogLite-b, the bit-oriented version, made for sending single lines; nothing behind it
  B    LogLite-B, the byte-oriented version, made for a general-purpose compressor behind it; here alone
  BZ   LogLite-B, then Zstandard at level 3
  BL   LogLite-B, then LZMA at level 6: the version of the paper with the smallest archives
  k<window>   lines of one length that are kept to compare a new line with: a power of 2 (the authors' default: 8)
  t<theta>    similarity at which the search among them stops (the authors' default: 0.85)
  xz.., zstd..   another level for the compressor behind LogLite-B, e.g. BL/xz9e
SETTINGS: BL, all defaults; then two with a larger window and xz -9e, which gave the smallest archives: BL/k256/t0.9/xz9e
for fp.log and BL/k1024/t0.75/xz9e for the two NASA logs. They were found by trying windows of 2 to 4096 lines with
thresholds of 0.5 to 1.0: 54 combinations on DS-2, 51 on fp.log, 18 on DS-3, 9 on DS-4. On DS-2 BL/k128/t1.0/xz9e is
0.8 % smaller than the better of the two; other parameters of LZMA (lc=4,pb=0) save 0.2 to 0.3 % (not tried on DS-4).
The tool takes any text file; it needs no training and no description of the log format, and has no option for one.
Window and threshold are constants in its src/common/constants.h ("Parameters that can be adjusted"), so every
combination is a program of its own. install() builds those of SETTINGS, another one is built when it is first asked for
(not timed). An archive does not record the window: it can only be read by a program built with the same one (the
threshold does not matter for that).

BZ and BL in the repository are not programs but a calculation: scripts/loglite.py runs "lzbench -ezstd,3" and
"lzbench -elzma,6" on the output of LogLite-B, which compresses in memory and writes no file. Here the command-line
programs zstd and xz write one. This is not to LogLite's disadvantage: compared with the authors' lzbench 2.0.1, which
reproduces the rates in scripts/results/Apache.log.txt, xz -6 writes 0.8 % less than its LZMA (LZMA SDK 24.09, level 6)
for that example and 3.6 to 4.1 % less for DS-2, fp.log, DS-3 and DS-4; zstd -3 writes 0.2 to 0.4 % less.

LogLite has no threads; xz is given -T1, because xz 5.6 and later would otherwise use all processors (zstd: -T1).
"""
import os
import re
import shutil
import subprocess

NAME = 'loglite'
URL = 'https://github.com/benzhaotang/LogLite.git'
COMMIT = '68f851ef673ac6fa45f26513df08613151624bd2'     # head of the repository (24 September 2025)
SPACE = 2.3                                             # LogLite's own file (up to 0.6), the archive, the restored file
SETTINGS = ('BL', 'BL/k256/t0.9/xz9e', 'BL/k1024/t0.75/xz9e')
K, THETA = 8, '0.85'                                    # the authors' defaults
BACKENDS = {'b': '', 'B': '', 'BZ': 'zstd3', 'BL': 'xz6'}

# The authors compile with: g++-9 -Ofast -march=native -fdiagnostics-color=always -g ... -mavx512f
# -mavx512f is left out: the sources use AVX2 only, but with this flag g++ writes AVX-512 instructions, and the program
# dies with "Illegal instruction" on a processor without them (one that has them gets them from -march=native anyway).
FLAGS = ['-Ofast', '-march=native', '-g']

PATCH_NAME = 'LogLite-repairs.patch'
# Lines before the first "diff" are ignored by "git apply".
PATCH = '''\
Repairs without which LogLite (commit 68f851ef) cannot be compiled or run here. Nothing that is computed or stored changes.
1. constants.h, both versions: <c++/10/new> names the header directory of one compiler version (GCC 10). Any other
   compiler stops with "fatal error: c++/10/new: No such file or directory". <new> is the same header.
2. constants.h, both versions: decompression reserves Reserved_Memory = 33 GiB for the restored text before it starts and
   ends with std::bad_alloc on a machine that cannot promise so much. The authors list the constant under "Parameters that
   can be adjusted". 1 GiB is enough for every log used here, and the string grows if a file needs more.
3. LogLite-b, xorc-cli.cc: the same 33 is written out there instead of the constant.
Not in this patch, because it is an option of the compiler: -mavx512f is left out (see loglite.py).

diff --git a/LogLite-B/src/common/constants.h b/LogLite-B/src/common/constants.h
--- a/LogLite-B/src/common/constants.h
+++ b/LogLite-B/src/common/constants.h
@@ -1,2 +1,2 @@
-#include <c++/10/new>
+#include <new>

@@ -25,3 +25,3 @@
 //Adjust according to the size of the compressed file
-constexpr double Reserved_Memory = 33;
+constexpr double Reserved_Memory = 1;

diff --git a/LogLite-b/src/common/constants.h b/LogLite-b/src/common/constants.h
--- a/LogLite-b/src/common/constants.h
+++ b/LogLite-b/src/common/constants.h
@@ -1,2 +1,2 @@
-#include <c++/10/new>
+#include <new>
 #ifndef CONSTANTS_H_
@@ -23,3 +23,3 @@
 //Adjust according to the size of the compressed file
-constexpr double Reserved_Memory = 33;
+constexpr double Reserved_Memory = 1;

diff --git a/LogLite-b/src/tools/xorc-cli.cc b/LogLite-b/src/tools/xorc-cli.cc
--- a/LogLite-b/src/tools/xorc-cli.cc
+++ b/LogLite-b/src/tools/xorc-cli.cc
@@ -256,3 +256,3 @@
         std::string all_data;\r
-        all_data.reserve(static_cast<size_t>(1024) * 1024 * 1024 * 33);\r
+        all_data.reserve(static_cast<size_t>(1024) * 1024 * 1024 * Reserved_Memory);\r
 \r
'''                                                      # (this source file has CR LF line ends)


def _options(param):
    """(version, window, theta as text, back-end) of a loglite=<param> job; ValueError if it is not one."""
    parts = param.split('/')
    if parts[0] not in BACKENDS:
        raise ValueError('loglite=%s: the version is b, B, BZ or BL' % param)
    version, k, theta, back = parts[0], K, THETA, BACKENDS[parts[0]]
    for x in parts[1:]:
        if re.match(r'k\d+$', x) and int(x[1:]) in [1 << n for n in range(13)]:
            k = int(x[1:])
        elif re.match(r't(0\.\d+|1\.0)$', x):
            theta = x[1:]
        elif back and re.match(r'(xz\de?|zstd([1-9]|1\d))$', x) and x.startswith('zstd') == (version == 'BZ'):
            back = x
        else:
            raise ValueError('loglite=%s: %r is not k<power of 2 up to 4096>, t<0.xx> or the level of the compressor '
                             'behind LogLite-B' % (param, x))
    return version, k, theta, back


def _home(tools):
    return os.path.join(tools, 'LogLite')


def _program(tools, version, k, theta):
    """Path of LogLite-b or LogLite-B with this window and threshold."""
    return os.path.join(_home(tools), 'build', '%s_k%d_t%s' % (version[0], k, theta), 'xorc-cli')


def _out(cmd):
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError:
        return ''
    return p.stdout.decode(errors='replace').strip() if p.returncode == 0 else ''


def _build(tools, version, k, theta):
    """Compile one program from a copy of the repaired sources in which the two constants are set, the way the readme
    says ("You can modify the parameters in ./src/common/constants.h")."""
    exe = _program(tools, version, k, theta)
    if os.path.isfile(exe):
        return
    d = os.path.dirname(exe) + '.%d' % os.getpid()      # renamed when it is complete
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(os.path.join(_home(tools), 'repo', 'LogLite-' + version[0], 'src'), os.path.join(d, 'src'))
    header = os.path.join(d, 'src', 'common', 'constants.h')
    with open(header, encoding='utf-8') as f:
        text = f.read()
    for old, new in (('EACH_WINDOW_SIZE_COUNT = 3;', 'EACH_WINDOW_SIZE_COUNT = %d;' % (k.bit_length() - 1)),
                     ('Similarity_Threshold = 1 - 0.85;', 'Similarity_Threshold = 1 - %s;' % theta)):
        if text.count(old) != 1:
            raise RuntimeError('%s does not hold "%s" once' % (header, old))
        text = text.replace(old, new)
    with open(header, 'w', encoding='utf-8') as f:
        f.write(text)
    sources = [os.path.join('src', part, n) for part in ('compress', 'common', 'tools')
               for n in sorted(os.listdir(os.path.join(d, 'src', part))) if n.endswith('.cc')]
    cmd = ['g++'] + FLAGS + sources + ['-I', 'src', '-o', 'xorc-cli']
    subprocess.check_call(cmd, cwd=d)
    with open(os.path.join(d, 'built.txt'), 'w') as f:
        f.write('g++ %s %s\n' % (_out(['g++', '-dumpfullversion']), ' '.join(FLAGS)))
    shutil.rmtree(os.path.dirname(exe), ignore_errors=True)
    os.rename(d, os.path.dirname(exe))


def install(tools):
    """Fetch the tool at COMMIT, apply PATCH, build the programs of SETTINGS and LogLite-b. Needs git, g++ and the
    headers of Boost (libboost-dev); running it needs xz and zstd."""
    home, repo = _home(tools), os.path.join(_home(tools), 'repo')
    git = ['git', '-C', repo]
    os.makedirs(home, exist_ok=True)
    if not os.path.isdir(os.path.join(repo, '.git')):
        # Without the directory baselines/ (copies of the tools the paper compares with, more than 1 GB).
        subprocess.check_call(['git', 'clone', '-q', '--filter=blob:none', '--no-checkout', URL, repo])
        subprocess.check_call(git + ['sparse-checkout', 'set', 'LogLite-b', 'LogLite-B', 'scripts', 'appendix'])
        subprocess.check_call(git + ['checkout', '-q', COMMIT])
    if _out(git + ['rev-parse', 'HEAD']) != COMMIT:
        subprocess.check_call(git + ['checkout', '-q', COMMIT])
    patch = os.path.join(home, PATCH_NAME)
    with open(patch, 'w', encoding='utf-8', newline='') as f:
        f.write(PATCH)
    if subprocess.call(git + ['apply', '--reverse', '--check', patch], stderr=subprocess.DEVNULL) != 0:
        subprocess.check_call(git + ['apply', patch])   # not applied yet
    for param in SETTINGS + ('b',):
        _build(tools, *_options(param)[:3])


def version(tools):
    exe = _program(tools, 'B', K, THETA)
    xz, zstd = _out(['xz', '--version']).split('\n')[0], re.search(r'v\d[\d.]*', _out(['zstd', '--version']))
    if not (os.access(exe, os.X_OK) and xz and zstd):
        return ''
    with open(os.path.join(os.path.dirname(exe), 'built.txt')) as f:
        built = f.read().strip()
    return 'LogLite %s + %s (%s), %s, zstd %s' % (COMMIT[:10], PATCH_NAME, built, xz.replace('xz (XZ Utils)', 'xz'),
                                                 zstd.group()[1:])


def check(param):
    _options(param)


def run(r, param):
    ver, k, theta, back = _options(param)
    _build(r.tools, ver, k, theta)                      # only if this combination was never asked for before
    exe = _program(r.tools, ver, k, theta)
    os.mkdir(r.path('arc'))
    os.mkdir(r.path('out'))
    os.symlink(r.src, r.path('in.log'))
    lite, again = r.path('log.lite'), r.path('again.lite')
    r.archive = r.path('arc', 'log.lite' + ('.zst' if back.startswith('zstd') else '.xz' if back else ''))
    if not r.step('comp', [exe, '--compress', '--file-path', r.path('in.log'), '--com-output-path', lite if back else r.archive]):
        return
    r.e.update(window=k, theta=float(theta))
    if back:
        level = '-' + re.sub('^(xz|zstd)', '', back)
        tool = ['zstd', '-q', '-T1'] if back.startswith('zstd') else ['xz', '-T1']
        r.e['loglite_size'] = os.path.getsize(lite)     # what LogLite-B wrote, before the second compressor
        # "exec": the measured process is the compressor, not the shell that connects the files
        if not r.step('comp', ['sh', '-c', 'i=$0 o=$1; shift; exec "$@" -c < "$i" > "$o"', lite, r.archive] + tool + [level]):
            return
        os.remove(lite)
    os.remove(r.path('in.log'))                         # nothing but the archive is left for the restoration
    r.stored({'archive': os.path.getsize(r.archive)})
    if back:
        if not r.step('decomp', ['sh', '-c', 'i=$0 o=$1; shift; exec "$@" -d -c < "$i" > "$o"', r.archive, again] + tool):
            return
    if r.step('decomp', [exe, '--decompress', '--file-path', again if back else r.archive,
                         '--decom-output-path', r.path('out', 'restored.log')]):
        r.restored = r.path('out', 'restored.log')
