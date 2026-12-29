"""LogShrink (github.com/IntelligentDDS/LogShrink, ICSE 2024) for benchmarks/newer_tools.py.

A job is written  logshrink=<setting>[/<setting>...]  and runs the two commands of the tool's README, inside a copy of
its program directory:
    python3 run.py -I <dir>/ -ds access -E E -K lzma -C -V -P -S -L <n> -wh 50 -th 10 -NC 16 -TN 1 -outdir <archive>
    python3 decompress_run.py -E E -K lzma -I <archive>/access/ -T <templates>/ -O <out>     (in decompression/)
run.py trains the parser on a random sample of the log, cuts the log into blocks of 100,000 lines and packs the columns
of each block with "7z a -m0=LZMA". The second program writes one file per block; "cat" puts them together.
  readme       the values of the README's command: -wh 50 -th 10 -NC 16 (and run.py's default -mt 0.5)
  paper        the defaults named in the paper (section 5.1.4): -wh 20 -th 4 -NC 16 -mt 0.3
  fixed        restore with the corrected decompressor (DECODER_PATCH below). Without it the published one is used; it
               cannot restore a log whose lines have more than ten header columns. The archive is the same.
  latin1       convert the restored file with "iconv -f UTF-8 -t ISO-8859-1". The tool reads the log as ISO-8859-1 and
               writes UTF-8, so that a byte >= 0x80 comes back as two; this puts it right. Not part of the tool.
  seed<n>      not an option of the tool: its sampling is random. The unchanged programs are started with Python's and
               numpy's generators set to n (a sitecustomize.py on the PYTHONPATH), so that a run can be repeated.
  L<n>         header length, the only description of the log format the tool takes: the number of fields, separated by
               blanks, in front of the free text. The authors keep a list of it per dataset (run_logshrink.py). Without
               L<n>: 11 for the Combined Log Format (all but the user agent) and 5 for the Common Log Format (host, two
               names, time and zone; the request, status and size are the free text). No other length that was tried gave
               archives more than 0.2 % smaller (DS-2: 1 to 14, fp.log: 5 to 14, DS-3: 4 to 8).
  wh<n> th<n> NC<n> mt<x>   window length, clustering threshold, sampled windows, multiplicity threshold
  noS noP R    without the sampler, without patterns (only has an effect together with noS), random windows
  gzip bz2 NE  other back-ends; numbers as text
  mx9 ppmd     not options of the tool: other arguments for 7-Zip, where compress.py fixes "-m0=LZMA" (see ZIP below).
               They show what a stronger back-end would give; the decompressor's "7za x" reads the blocks unchanged.
Counted: the block archives <n>.7z and the two template files the decompressor reads, template.col and head.format
(the tool's own ratio leaves the templates out). The log is restored from a copy of these files and nothing else: the
program directory of the compression, its output and the link to the log are removed first.
What the archive itself does not hold, whichever decompressor is used: a column in which int() accepts every value is
stored as integers (isnumeric in util_code.py, compress.py), so that "5.01" comes back as "5.1" and "7_0_4" as "704".
Which columns these are depends on the random sample: with the seeds 1 to 10 the DS-2 log was restored exactly once and
fp.log six times. One run says little about whether a log survives.
The programs exit with 0 when a block fails, so the plugin counts blocks and lines.
-TN 1: one block at a time (the default is 4 threads; the blocks do not depend on each other). The parser holds about
1.6 GiB for any input. 7-Zip may use a second thread for LZMA: the tool calls it without -mmt.
"""
import os, re, shutil, subprocess, sys

NAME = 'logshrink'
URL, COMMIT = 'https://github.com/IntelligentDDS/LogShrink.git', '59ce49434eec06c709c7e16027a46214a6c37961'
SPACE = 5.0                                     # the segments, the unpacked columns, the restored blocks and file
SETTINGS = ('readme/fixed/seed1', 'readme/fixed/seed2', 'readme/fixed/seed3')
HEADER = {'combined': '11', 'common': '5'}
DS = 'access'                                   # what -ds calls the log: <dir>/access/access.log
UNRESTORABLE = 'blocks could not be restored by the '            # what run() says when the decompressor stops in a block
PRESETS = {'readme': {'wh': '50', 'th': '10', 'NC': '16'}, 'paper': {'wh': '20', 'th': '4', 'NC': '16', 'mt': '0.3'}}
SUFFIX = {'lzma': '.7z', 'gzip': '.tar.gz', 'bz2': '.tar.bz2'}
ZIP = {'mx9': '-m0=LZMA -mx=9 -mfb=273', 'ppmd': '-m0=PPMd:o=8:mem=64m'}
PACK = '"7z a {} {} -m0=LZMA"'                  # the command in compress.py
SHELL_SAFE = re.compile(r'[A-Za-z0-9_./+-]+$')
COMBINED = re.compile(rb'\S+ \S+ .*?\[[^]]*\] ".*" \d+ \S+ ".*"')
KEPT = ('template.col', 'head.format')          # of the template directory, what restore.py opens

# Repairs without which the program does not run here. None changes what is computed or stored.
#  LengthSearch.cpp   addTemplate() is declared int and returns nothing: built with g++ 15.2, the parser dies with
#                     "Illegal instruction" when it loads the templates (the same repair as for LogReducer).
#  property_miner.py  np.array() of ranges of different length is an error since numpy 1.24. The exception is swallowed
#                     by the thread pool, and the block is missing in the archive.
#  restore.py         an empty file of failed lines was read as one empty line, so that the assertion on the number of
#                     lines stopped every block in which no line had failed.
#  LogMeta.py         memory only: strings as Python objects, not in an array in which every entry is as wide as the
#                     longest one (4 bytes per character). For 5,000 and 10,000 lines of fp.log with -L 11 run.py took
#                     863 and 1,474 MiB, which makes about 12 GiB for a block; with the repair 159 and 170 MiB. The
#                     archives hold the same data (compared file by file for DS-2 and fp.log).
REPAIRS = 'LogShrink-repairs.patch'
REPAIRS_PATCH = r'''diff --git a/python_compression/LogMeta.py b/python_compression/LogMeta.py
index 5eb192e..c22c8a5 100644
--- a/python_compression/LogMeta.py
+++ b/python_compression/LogMeta.py
@@ -67,7 +67,7 @@ class LogMeta(object):
             
         
     def header_num_str_split(self):
-        header_arr = self.headers.T.astype(str)
+        header_arr = self.headers.T.astype(object)
         self.headers = header_arr
     
     def split_str_num(self, array=None):
diff --git a/python_compression/analyzer/property_miner.py b/python_compression/analyzer/property_miner.py
index 405965d..b9beafc 100644
--- a/python_compression/analyzer/property_miner.py
+++ b/python_compression/analyzer/property_miner.py
@@ -58,7 +58,7 @@ def property_mining(log_seqs=None,
         # sampled_property = {"EH": [], "EE": [], "VV": []}
         tot_index = np.array([])
         for sid, idxs in sampled_seqs_index.items():
-            ori_index = np.array([range(idx*h, min((idx+1)* h, len(log_meta.eids))) for idx in idxs])
+            ori_index = [range(idx*h, min((idx+1)* h, len(log_meta.eids))) for idx in idxs]
             ori_index = np.hstack(ori_index)
             tot_index = np.concatenate([tot_index, ori_index])
         tot_index = tot_index.astype(int)
diff --git a/python_compression/decompression/restore.py b/python_compression/decompression/restore.py
index ed3a79d..b4ee7f3 100644
--- a/python_compression/decompression/restore.py
+++ b/python_compression/decompression/restore.py
@@ -182,6 +182,8 @@ def load_log(path, head_msg):
     if (head_msg[0] == 1): #Is multiline
         headregex = re.compile(head_msg[1])
     lines = load_str_array_raw(path)
+    if not lines:
+        return Logs
     
     now_line = ""
     start = True 
diff --git a/python_compression/parser/LengthSearch.cpp b/python_compression/parser/LengthSearch.cpp
index e76b529..3b7ac01 100644
--- a/python_compression/parser/LengthSearch.cpp
+++ b/python_compression/parser/LengthSearch.cpp
@@ -11,6 +11,7 @@ int LengthSearch::addTemplate(int eid, std::string *tokens, int length, int Temp
     // cout << "Insert template with length: " << length << " TemplateLength: " << TemplateLength << endl;
     templateNode *tempnode = new templateNode(eid, tokens, length);
     LengthTemplatePool[TemplateLength].push_back(tempnode);
+    return 0;
 }
 
 templateNode *LengthSearch::SearchTemplate(std::string *tokens, int length, int realLength)
'''
# Two errors of the published decompressor. The archives are not touched.
#  restore.py         the columns of the header are numbered in the order of the file names, Head0, Head1, Head10, Head2:
#                     with more than ten of them (an IP address and a time make nine) they were put back in wrong places.
#  decompress.py      a delimiter at the beginning of a value ("/" of a URL) stays in the value when it is split
#                     (property_miner.py, pattern_matcher_unit) and was added a second time.
DECODER = 'LogShrink-decoder.patch'
DECODER_PATCH = r'''diff --git a/python_compression/decompression/decompress.py b/python_compression/decompression/decompress.py
index d87c7b8..0b00ab2 100644
--- a/python_compression/decompression/decompress.py
+++ b/python_compression/decompression/decompress.py
@@ -145,7 +145,8 @@ def recover_pat(pat, values):
             cur_pat = pat[str(val_idx)]
             pos = 0
             for i in range(0, len(cur_pat[1])):
-                buf = [str(buf[t]) + str(values[cur_idx][t]) + cur_pat[2][pos:pos+cur_pat[1][i]] for t in range(length)]
+                sep = cur_pat[2][pos:pos+cur_pat[1][i]][cur_pat[1][i]-1:]
+                buf = [str(buf[t]) + str(values[cur_idx][t]) + sep for t in range(length)]
                 pos += cur_pat[1][i]
                 # if cur pattern is not the last one
                 cur_idx += 1
diff --git a/python_compression/decompression/restore.py b/python_compression/decompression/restore.py
index b4ee7f3..3f22f11 100644
--- a/python_compression/decompression/restore.py
+++ b/python_compression/decompression/restore.py
@@ -101,7 +101,7 @@ def restore_heads(path, tempalte_path, relations):
     def getValue(dic):
         headValue = {}
         files = [file for file in os.listdir(path) if re.search(r'head_var_col\d+.', file)]
-        files = sorted(files)
+        files = sorted(files, key=lambda f: int(re.search(r'head_var_col(\d+)', f).group(1)))
         for i in range(0, len(files)):
             curValue = recover_file(os.path.join(path, files[i]), dic)
             headValue[i] = curValue
@@ -123,6 +123,8 @@ def restore_heads(path, tempalte_path, relations):
     tmpValue = getValue(HeadDict)
     # concatenate patterns
     HeadValue = recover_pat(relations['h_pat'], tmpValue)
+    order = sorted(range(len(HeadValue)), key=lambda i: 'Head%d.head' % i)
+    HeadValue = {order[k]: v for k, v in HeadValue.items()}
     
     totLength = len(HeadValue[0])
     for key in HeadValue.keys():
'''
# requirements.txt names pandas 1.4.2, scipy 1.7.3, scikit-learn 1.2.2 ... for Python 3.8 to 3.10; pandas 3 has no
# value_counts() any more, which header.py calls.
PACKAGES = (['numpy==1.22.4', 'pandas==1.4.2', 'scipy==1.7.3', 'scikit-learn==1.2.2', 'python-Levenshtein==0.20.9',
             'textdistance==4.2.1', 'tqdm==4.64.0'] if sys.version_info < (3, 11) else
            ['numpy', 'pandas<3', 'scipy', 'scikit-learn', 'Levenshtein', 'textdistance', 'tqdm'])
PROBE = ('import platform, numpy, pandas, scipy, sklearn, textdistance, Levenshtein, tqdm; pandas.value_counts; '
         'print("Python %s, numpy %s, pandas %s, scipy %s, scikit-learn %s" % (platform.python_version(), '
         'numpy.__version__, pandas.__version__, scipy.__version__, sklearn.__version__))')
# Python 3.8 and 3.9 have a C module "parser"; where it is linked in, it would be imported in place of the tool's parser.py.
SITE = '''import importlib.machinery, os, random, sys
if 'parser' in sys.builtin_module_names:
    sys.meta_path.insert(0, importlib.machinery.PathFinder)
seed = os.environ.get('LOGSHRINK_SEED')
if seed:
    random.seed(int(seed))
    if os.path.basename((getattr(sys, 'argv', None) or [''])[0]) == 'run.py':
        import numpy
        numpy.random.seed(int(seed))
'''


def home(tools):
    return os.path.join(tools, 'LogShrink')


def python(tools):
    return os.path.join(home(tools), 'venv', 'bin', 'python3')


def output(cmd):
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return ''
    return p.stdout.decode(errors='replace').strip() if p.returncode == 0 else ''


def install(tools):
    d = home(tools)
    git = ['git', '-C', d]
    if not os.path.isdir(os.path.join(d, '.git')):
        subprocess.check_call(['git', 'clone', '-q', URL, d])
    if output(git + ['rev-parse', 'HEAD']) != COMMIT:
        subprocess.check_call(git + ['checkout', '-q', COMMIT])
    for name, text in ((REPAIRS, REPAIRS_PATCH), (DECODER, DECODER_PATCH)):
        with open(os.path.join(d, name), 'w') as f:
            f.write(text)
    if subprocess.call(git + ['apply', '--reverse', '--check', REPAIRS], stderr=subprocess.DEVNULL) != 0:
        subprocess.check_call(git + ['apply', REPAIRS])
    fixed = os.path.join(d, 'decoder_fixed')            # the corrected files lie beside the published ones
    shutil.rmtree(fixed, ignore_errors=True)
    subprocess.check_call(git + ['apply', DECODER])
    try:
        os.mkdir(fixed)
        for x in ('restore.py', 'decompress.py'):
            shutil.copy2(os.path.join(d, 'python_compression', 'decompression', x), fixed)
    finally:
        subprocess.check_call(git + ['apply', '--reverse', DECODER])
    subprocess.check_call(['make', '-C', os.path.join(d, 'python_compression', 'parser')])
    if not output([python(tools), '-B', '-c', PROBE]):
        venv = os.path.join(d, 'venv')
        shutil.rmtree(venv, ignore_errors=True)
        pip = [python(tools), '-m', 'pip']
        if subprocess.call([sys.executable, '-m', 'venv', venv], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
            shutil.rmtree(venv, ignore_errors=True)     # no ensurepip here: the pip of this Python installs into it
            subprocess.check_call([sys.executable, '-m', 'venv', '--without-pip', venv])
            pip = [sys.executable, '-m', 'pip', '--python', python(tools)]
        subprocess.check_call(pip + ['install', '-q', '--only-binary', ':all:'] + PACKAGES)


def version(tools):
    d = home(tools)
    need = [os.path.join('python_compression', 'parser', x) for x in ('THULR', 'Elastic')]
    need += [os.path.join('decoder_fixed', x) for x in ('restore.py', 'decompress.py')] + [REPAIRS]
    if not all(os.path.isfile(os.path.join(d, x)) for x in need):
        return ''
    libs = output([python(tools), '-B', '-c', PROBE])
    seven = [re.search(r'7-Zip[^\n:]*?(\d+\.\d+)', output([x])) for x in ('7z', '7za')]      # one packs, the other unpacks
    if not libs or None in seven:
        return ''
    commit = repaired = ''
    if os.path.isdir(os.path.join(d, '.git')):          # else git would speak about a repository around this directory
        commit = output(['git', '-C', d, 'rev-parse', '--short=10', 'HEAD'])
        repaired = subprocess.call(['git', '-C', d, 'apply', '--reverse', '--check', REPAIRS], stderr=subprocess.DEVNULL) == 0
    return 'LogShrink %s%s, %s, 7-Zip %s' % (commit or '(unknown commit)', ' + ' + REPAIRS if repaired else '', libs, seven[0].group(1))


def options(param):
    o = {'E': 'E', 'K': 'lzma', 'flags': ['C', 'V', 'P', 'S']}
    for x in param.split('/'):
        m = re.match(r'(L|wh|th|NC|TN|seed)(\d+)$|(mt)(\d*\.?\d+)$', x)
        if m:
            o[m.group(1) or m.group(3)] = m.group(2) or m.group(4)
        elif x in PRESETS:
            o.update(PRESETS[x])
        elif x in SUFFIX:
            o['K'] = x
        elif x == 'NE':
            o['E'] = x
        elif x == 'R':
            o['flags'].append(x)
        elif x in ('noS', 'noP'):
            o['flags'].remove(x[2:])
        elif x in ZIP:
            o['zip'] = ZIP[x]
        elif x in ('fixed', 'latin1', 'componly'):
            o[x] = True
        else:
            raise ValueError('unknown LogShrink setting %r in logshrink=%s' % (x, param))
    if 'zip' in o and o['K'] != 'lzma':
        raise ValueError('logshrink=%s: mx9 and ppmd are settings of 7-Zip, not of gzip or bz2' % param)
    return o


def check(param):
    options(param)


def header_length(log):
    with open(log, 'rb') as f:
        return HEADER['combined' if COMBINED.match(f.readline()) else 'common']


def program(r, name):
    """The program directory, copied below the scratch directory: the programs write beside themselves and find each
    other by relative paths."""
    d = r.path(name, 'python_compression')
    shutil.copytree(os.path.join(home(r.tools), 'python_compression'), d,
                    ignore=shutil.ignore_patterns('__pycache__', '*.o', 'template', 'running_record', 'out'))
    return d


def swallowed(prog):
    """The exceptions that the thread pool of run.py only writes to the tool's own log."""
    found = set()
    for d, _, names in os.walk(os.path.join(prog, 'running_record')):
        for n in names:
            with open(os.path.join(d, n), errors='replace') as f:
                found.update(re.findall(r'^\w*(?:Error|Exception|Interrupt|Quit)\b[^\n]*', f.read(), re.M))
    return ' | '.join(sorted(found))[:400]


def run(r, param):
    import logtools                                     # loaded by newer_tools.py; its lr_blocks() cuts blocks as run.py does
    o = options(param)
    if not SHELL_SAFE.match(r.work):
        return r.fail('LogShrink pastes its arguments into shell commands: the path of the scratch directory must not '
                      'contain spaces or other special characters (choose another --tmp)', 'comp')
    o.setdefault('L', header_length(r.src))
    os.mkdir(r.path('site'))
    with open(r.path('site', 'sitecustomize.py'), 'w') as f:
        f.write(SITE)
    env = dict(os.environ, PYTHONPATH=r.path('site'), PYTHONDONTWRITEBYTECODE='1', PYTHONWARNINGS='ignore',
               OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    env.pop('PYTHONHOME', None)
    env['PATH'] = os.path.dirname(python(r.tools)) + os.pathsep + env.get('PATH', '')       # the tool starts "python3" itself
    env['LOGSHRINK_SEED'] = o.get('seed', '')

    os.makedirs(r.path('in', DS))
    os.symlink(r.src, r.path('in', DS, DS + '.log'))    # run.py writes the sample and the segments beside it
    prog, made = program(r, 'c'), r.path('made', DS)
    if 'zip' in o:
        with open(os.path.join(prog, 'compression', 'compress.py'), encoding='utf-8') as f:
            text = f.read()
        if text.count(PACK) != 1:
            return r.fail('compress.py does not contain the command %s' % PACK, 'comp')
        with open(os.path.join(prog, 'compression', 'compress.py'), 'w', encoding='utf-8') as f:
            f.write(text.replace(PACK, PACK.replace('-m0=LZMA', o['zip'])))
    cmd = ['python3', 'run.py', '-I', r.path('in') + '/', '-ds', DS, '-E', o['E'], '-K', o['K']] + ['-' + x for x in o['flags']]
    for k in ('L', 'wh', 'th', 'NC', 'mt'):
        cmd += ['-' + k, o[k]] if k in o else []
    done = r.step('comp', cmd + ['-TN', o.get('TN', '1'), '-outdir', r.path('made')], prog, env)
    said, blocks_n = r.output(), logtools.lr_blocks(r.src)
    shutil.rmtree(r.path('in', DS, DS + '_Segment'), ignore_errors=True)
    if not done:
        return
    count = lambda what: sum(int(x) for x in re.findall(r'^%s: (\d+)' % what, said, re.M))
    r.e.update(header_length=int(o['L']), blocks=blocks_n, parsed_lines=count('read logs'), load_failed=count('load failed'),
               match_failed=count('match failed'), templates=int((re.findall(r'read (\d+) templates', said) or [0])[0]))
    tpl = os.path.join(prog, 'template', DS)
    if not all(os.path.isfile(os.path.join(tpl, x)) for x in KEPT):
        return r.fail('comp: the training wrote no templates. ' + said[-300:], 'comp', 0)
    blocks = ['%d%s' % (n, SUFFIX[o['K']]) for n in range(blocks_n)]
    lost = [x for x in blocks if not os.path.isfile(os.path.join(made, x))]
    if lost:
        return r.fail('comp: %d of %d blocks are missing (%s): %s' % (len(lost), blocks_n, ' '.join(lost)[:60], swallowed(prog)), 'comp', 0)

    r.archive = r.path('arc')                           # only what restoration needs
    os.makedirs(r.path('arc', 'blocks', DS))
    os.makedirs(r.path('arc', 'template', DS))
    for x in blocks:
        shutil.copy2(os.path.join(made, x), r.path('arc', 'blocks', DS, x))
    for x in KEPT:
        shutil.copy2(os.path.join(tpl, x), r.path('arc', 'template', DS, x))
    for x in ('made', 'c', 'in'):                       # 'in' holds the link to the log (rmtree removes the link only)
        shutil.rmtree(r.path(x))
    r.stored({'blocks': sum(os.path.getsize(r.path('arc', 'blocks', DS, x)) for x in blocks),
              'template': sum(os.path.getsize(r.path('arc', 'template', DS, x)) for x in KEPT)})
    if o.get('componly'):
        return r.fail('compression only')

    prog = program(r, 'd')
    r.e['decoder'] = 'corrected' if o.get('fixed') else 'published'
    if o.get('fixed'):
        for x in ('restore.py', 'decompress.py'):
            shutil.copy2(os.path.join(home(r.tools), 'decoder_fixed', x), os.path.join(prog, 'decompression', x))
    if not r.step('decomp', ['python3', 'decompress_run.py', '-E', o['E'], '-K', o['K'], '-I', r.path('arc', 'blocks', DS) + '/',
                             '-T', r.path('arc', 'template') + '/', '-O', r.path('out')], os.path.join(prog, 'decompression'), env):
        return
    said = r.output()
    errors = re.findall(r'Main finished, total time cost: \S+ , error num: (\d+)', said)
    if errors != ['0']:
        why = sorted(set(re.findall(r'^\w+(?:Error|Exception)\b[^\n]*', said, re.M)))
        r.e['restore_errors'] = int(errors[0]) if errors else None
        return r.fail('decomp: %s of %d blocks could not be restored by the %s decompressor: %s'
                      % (errors[0] if errors else '?', blocks_n, r.e['decoder'], ' | '.join(why)[:300]), 'decomp', 0)
    parts = [r.path('out', DS, '%d.col' % n) for n in range(blocks_n)]
    whole = r.path('out', 'restored.log')
    if not r.step('decomp', ['sh', '-c', 'to=$1; shift; exec cat "$@" > "$to"', 'sh', whole] + parts):
        return
    if o.get('latin1'):
        text, whole = whole, r.path('out', 'converted.log')
        if not r.step('decomp', ['sh', '-c', 'exec iconv -f UTF-8 -t ISO-8859-1 < "$0" > "$1"', text, whole]):
            return
    r.restored = whole
