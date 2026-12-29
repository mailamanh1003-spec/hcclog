"""Denum (ASE 2024, "Unlocking the Power of Numbers: Log Compression via Numeric Token Parsing") for newer_tools.py.

The repository holds a compressor in C++ (denum_compress.cpp, the one behind the paper's ratios: its log Apache gives
58.5 here, 58.517 in Table 2), a compressor in Python (compress.py) and one decompressor (decompress.py, in Python).

Every kind of log needs an entry in the program: patterns, and for each of them a tag that takes the place of what it
matches; the digits of the match are stored as one number. There is none for access logs. REPAIRS adds the entry Access:
date and time, time zone, protocol version with status, the client's address, the size of the response by the type of the
file, the versions in common user agents, and the other numbers by the field that they are in. It was chosen among some
ninety by the sizes that they give for three of the four logs measured (not for July 1995), so it suits these logs better
than an entry written without looking at the sizes would. Two changes of the program belong to it:
  - The parts of an address (<IP>) are filled up to three digits, as the README describes and compress.py does. Without
    that 1.12.3.4 and 11.2.3.4 are both stored as 11234, and the log cannot be restored.
  - The numbers of all tags that begin with <I are stored as they are, not as differences. The source says that this
    choice, for the four tags <I>, <a>, <b>, <c>, "can be modified based on your empirical kownledge on your datasets".
The archives of the authors' own entries do not change.

  denum=<lines per block>   denum_compress <entry> <lines> 1; README and paper use 100000, and up to 3000000 for more
                            compression (Table 6). Settings that may follow, in this order:
        /ip          the entry AccessIP instead, in the manner of the authors' own entries and without the first of the two
                     changes: an IPv4 address is the tag <I>. Nothing can restore the log from these archives.
        /9e          XZ_OPT=-9e for the "tar -cJf" that the program calls (without it xz takes its default, -6)
  denum=python              compress.py (100000 lines per block; its patterns are built in)
        /mt          for both: on all processor cores (see below); the files in the archives are the same
        /published   for both: restore with decompress.py as it is in the repository (after REPAIRS)

The published decompressor writes the stored numbers into the text as they are: addresses without dots, times without
colons, 05 as 5. It adds up 3-digit numbers as if they were differences, which the C++ program does not store for
them, and does not add up 1- and 2-digit numbers, for which compress.py does. It does not restore the authors' own
example either. The README leaves "recovery functions" to the user; RECOVERY adds them (in the copy completed/). It does
not touch what the compressors write.
What the archives do not tell: whether the last line of the log ended with a line feed (one is always written; the log of
July 1995 has none, so the restored file is one byte longer), where empty lines were, and that a text of the log which
looks like a tag is none. Denum does not escape such texts: with <b>, its tag for two digits, in two requests of the log
of July 1995 the restoration ends with an error if the program tags those numbers by itself. The entry Access gives them
tags of its own; the program's are left for numbers of three and more digits that begin with 0 (<c>, <da>, <ea>, ...).
The decompressor, for its part, turns CR LF into LF and cuts white space off the ends of a word with digits (a tab, or
the bytes 0x85 and 0xA0, which end some letters in UTF-8); neither changes anything in the logs measured.

The program starts one thread per block and has no option for their number (num_threads in main() is not used), and
compress.py always starts 4 processes; "taskset" keeps all of them on one core, unless the setting has /mt.
XZ_OPT=-T1: xz 5.6 and later would use several threads, those of the authors' time did not.
"""
import glob, hashlib, os, re, shutil, subprocess, sys

NAME = 'denum'
URL, COMMIT = 'https://github.com/gaiusyu/Denum.git', 'a3a697564e378643461e27ab92ea44b098424c35'     # 15 April 2025
SPACE = 4.2                                  # the unpacked archive, the blocks and the restored log, in sizes of the input
SETTINGS = ('100000', '3000000/9e')
PACKAGES = ('regex==2026.12.31', 'pandas==3.1.2', 'pyppmd==1.3.3')       # imported by Denum_simplel.py
PROBE = 'import regex, pandas, pyppmd; print("regex %s, pandas %s" % (regex.__version__, pandas.__version__))'
UNRESTORABLE = 'Compressed file is damaged: '     # what decompress.py says when a log contains the text of a tag, e.g. <c>

# What any user has to do: the include that g++ 13 and later ask for, a path of the authors' machine, the entry for the logs with
# its two changes (see above), the names of the data sets.
REPAIRS = r'''diff --git a/Denum_python_package/Denum_simplel.py b/Denum_python_package/Denum_simplel.py
index b01c06e..789e4d6 100644
--- a/Denum_python_package/Denum_simplel.py
+++ b/Denum_python_package/Denum_simplel.py
@@ -249,3 +249,3 @@ class dataloader():
         # Read the entire log file
-        log_file_path = '/home/cyy-test/C++project/Logs/' + self.logname + '/' + self.logname + '.log'
+        log_file_path = '../Logs/' + self.logname + '/' + self.logname + '.log'
         if not os.path.exists(log_file_path):
diff --git a/Denum_python_package/compress.py b/Denum_python_package/compress.py
index f225e3b..704ee12 100644
--- a/Denum_python_package/compress.py
+++ b/Denum_python_package/compress.py
@@ -87,2 +87,17 @@ setting = {
     },
+    'Access': {
+        'dataset_name': 'Access',
+        'input_path': '../Logs/Access/Access.log',
+
+    },
+    'AccessIP': {
+        'dataset_name': 'AccessIP',
+        'input_path': '../Logs/AccessIP/AccessIP.log',
+
+    },
+    'AccessPy': {
+        'dataset_name': 'AccessPy',
+        'input_path': '../Logs/AccessPy/AccessPy.log',
+
+    },
 }
diff --git a/Denum_python_package/decompress.py b/Denum_python_package/decompress.py
index 16ebf3e..157f9d6 100644
--- a/Denum_python_package/decompress.py
+++ b/Denum_python_package/decompress.py
@@ -87,2 +87,17 @@ setting = {
     },
+    'Access': {
+        'dataset_name': 'Access',
+        'input_path': '../Logs/Access/Access.log',
+
+    },
+    'AccessIP': {
+        'dataset_name': 'AccessIP',
+        'input_path': '../Logs/AccessIP/AccessIP.log',
+
+    },
+    'AccessPy': {
+        'dataset_name': 'AccessPy',
+        'input_path': '../Logs/AccessPy/AccessPy.log',
+
+    },
 }
diff --git a/denum_compress.cpp b/denum_compress.cpp
index ccace36..1e776cc 100644
--- a/denum_compress.cpp
+++ b/denum_compress.cpp
@@ -39,2 +39,3 @@ Part five: Main function
 #include <cmath>
+#include <cstring>
 
@@ -159,2 +160,43 @@ public:
         regex_map["Zookeeper"] = { {  R"((\d+)\.(\d+)\.(\d+)\.(\d+))",R"((\d+)-(\d+)-(\d+) (\d+):(\d+):(\d+),(\d+))", R"((\d+):(\d+):(\d+))"}, {"<I>","<T>","<D>"} };
+        // Access logs (Common and Combined Log Format). The digits of a match are stored as one number and the tag takes their place,
+        // so every tag has to say how they were written: as a picture, in which # is a digit; as one number without leading zeros;
+        // or, for <IP>, as four numbers that are filled up to three digits (process_with_pattern). The numbers of the tags that begin
+        // with <I are stored as they are, those of the others as differences (processLogBlock).
+        RegexPattern &access = regex_map["Access"];
+        auto add = [&access](const std::string &tag, const std::string &pattern) {
+            access.patterns.push_back(pattern);
+            access.substitutions.push_back("<" + tag + ">");
+        };
+        auto picture = [&add](const std::string &tag, const std::string &text, const std::string &before = "", const std::string &after = R"((?!\d))") {
+            std::string pattern;
+            for (char c : text) pattern += c == '#' ? R"(\d)" : std::isalnum(c) ? std::string(1, c) : std::string("\\") + c;
+            add(tag, before + pattern + after);
+        };
+        for (const std::string month : {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"})
+            picture("T" + month, "##/" + month + "/####:##:##:##");
+        picture("Z", "####", "(?<=> [-+])", R"((?=\]))");                                       // the time zone
+        picture("HN", R"(HTTP/#.#" 304 0)", "", R"((?![\w.]))");                                // protocol version and status; 304 with its size
+        picture("H", R"(HTTP/#.#" ###)");
+        add("IP", R"(^(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})(?= ))");
+        const std::string size = R"((0|[1-9]\d{0,13})(?![\w.]))";                               // the size of the response, by the type of the file
+        for (const std::string type : {"gif", "jpg", "jpeg", "png", "ico", "html", "htm", "css", "js", "txt", "xbm", "mpg", "pl"}) {
+            std::string tag = "I";
+            for (char c : type) tag += char(std::toupper(c));
+            add(tag, R"((?<=\.)" + type + " <H> )" + size);
+        }
+        add("IDIR", "(?<=/ <H> )" + size);
+        add("IS", "(?<=<H> )" + size);
+        picture("IUA", "Mozilla/#.# (compatible; MSIE #.#; Windows NT #.#");                    // the versions in common user agents
+        picture("IUB", "Mozilla/#.# (compatible; MSIE #.#; Windows ##");
+        picture("IUC", "Mozilla/#.#");
+        picture("IUD", ".NET CLR #.#.####");
+        picture("IUE", "AppleWebKit/###.## (KHTML, like Gecko) Chrome/##.#.####");
+        picture("IUF", "; rv:##.#) Gecko/######## Firefox/##.#");
+        const std::string number = R"((?<![a-zA-Z0-9])(0|[1-9]\d{0,13})(?![a-zA-Z0-9]))";       // the other numbers, by where they are:
+        add("IU", number + R"((?=[^"]*"$))");                                                   // in the user agent (the last field, in quotes)
+        add("IK", number + "(?=.*<T[A-Z][a-z][a-z]>)");                                         // before the time, i.e. in the name of the client
+        add("IN", number);
+        picture("IZ", "0#", "(?<![a-zA-Z0-9])", "(?![a-zA-Z0-9])");                             // two digits, the first of them 0
+        // In the manner of the entries above, with every IPv4 address as <I>: "1.12.3.4" and "11.2.3.4" are both stored as 11234.
+        regex_map["AccessIP"] = { { R"((?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.]))", R"((\d{4}):(\d{2}):(\d{2}):(\d{2}))", R"~(HTTP/(\d)\.(\d)" (\d{3})(?!\d))~"}, {"<I>", "<T>", "<H>"} };
         // Compile the regular expression based on the log name.
@@ -252,2 +294,4 @@ private:
                 std::string num_str;
+                // README: "The number represented by<*>may be 1-3, so we will fill it with 0". compress.py does it, this program did not.
+                if (substitution == "<IP>") match += '.';
                 for (char c : match) {
@@ -255,2 +299,4 @@ private:
                         num_str += c;
+                    } else if (substitution == "<IP>") {
+                        num_str.insert(num_str.size() / 3 * 3, (3 - num_str.size() % 3) % 3, '0');
                     }
@@ -619,3 +665,3 @@ void processLogBlock(const std::vector<std::string>& block, int block_id, const
         // This part of codes can be modified based on your empirical kownledge on your datasets. 
-        if (pair.first != "<I>" && pair.first != "<a>" && pair.first != "<b>"&& pair.first != "<c>") {
+        if (pair.first.compare(0, 2, "<I") != 0 && pair.first != "<a>" && pair.first != "<b>"&& pair.first != "<c>") {
             // Perform delta_transform when there is no arthimtic relationship.
'''

# What the README leaves to the user: how a stored number is written back (completed/ is a copy of Denum_python_package/).
RECOVERY = r'''--- a/completed/Denum_simplel.py
+++ b/completed/Denum_simplel.py
@@ -769,20 +769,20 @@
                     match = re.search(num_pattern, file)
                     t_id=match.group(1)
 
-                    if t_id == 'I':
-                        ph = '<I>'
+                    if t_id[0] == 'I':                       # as in denum_compress.cpp: no differences
+                        ph = '<'+str(t_id)+'>'
                         with open(file, 'rb') as bfile:
                             binary = bfile.read()
                             id_list = elastic_decoder_bytes(binary)
-                        replacements = id_list
+                        replacements = [recover(self.logname, t_id, n) for n in id_list]
                         replacement_iter = iter(replacements)
                         no_num_logs = self.replace_placeholders( ph, no_num_logs, replacement_iter)
-                    if t_id == 'a' or t_id == 'b':
+                    elif t_id in ('a', 'b', 'c') and self.logname != 'AccessPy':
                         ph='<'+str(t_id)+'>'
                         with open(file, 'rb') as bfile:
                             binary = bfile.read()
                             id_list = elastic_decoder_bytes(binary)
-                        replacements = id_list
+                        replacements = [recover(self.logname, t_id, n) for n in id_list]
                         replacement_iter = iter(replacements)
 
                         no_num_logs = self.replace_placeholders( ph, no_num_logs, replacement_iter)
@@ -793,7 +793,7 @@
                         with open(file, 'rb') as bfile:
                             binary = bfile.read()
                             id_list = elastic_decoder_bytes(binary)
-                        replacements=delta_transform_inverse(id_list)
+                        replacements=[recover(self.logname, t_id, n) for n in delta_transform_inverse(id_list)]
                         replacement_iter = iter(replacements)
                         print(ph)
                         no_num_logs=self.replace_placeholders(ph,no_num_logs,replacement_iter)
@@ -905,6 +905,33 @@
 
 
 
+# How the numbers of a tag are written in the log (# is a digit): the pictures of denum_compress.cpp for the entry Access; T of AccessIP
+PICTURES = {'Z': '####', 'HN': 'HTTP/#.#" ### #', 'H': 'HTTP/#.#" ###', 'IUA': 'Mozilla/#.# (compatible; MSIE #.#; Windows NT #.#',
+            'IUB': 'Mozilla/#.# (compatible; MSIE #.#; Windows ##', 'IUC': 'Mozilla/#.#', 'IUD': '.NET CLR #.#.####',
+            'IUE': 'AppleWebKit/###.## (KHTML, like Gecko) Chrome/##.#.####', 'IUF': '; rv:##.#) Gecko/######## Firefox/##.#',
+            'IZ': '##', 'T': '####:##:##:##'}
+for month in ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'):
+    PICTURES['T' + month] = '##/' + month + '/####:##:##:##'
+PICTURES = {tag: (text.count('#'), text.replace('#', '%s')) for tag, text in PICTURES.items()}
+
+
+def recover(logname, tag, number):
+    """The text that a stored number stands for. README: "users may need to mimic the function of line809 to design
+    recovery functions". For the data sets Access and AccessIP of denum_compress.cpp and for AccessPy (compress.py)."""
+    if tag.islower():                                # a pure number: the first letter is its length (a = 1)
+        return str(number).zfill(ord(tag[0]) - ord('a') + 1)
+    if tag == ('I' if logname == 'AccessPy' else 'IP'):                    # an address: four times three digits
+        return '%d.%d.%d.%d' % (number // 10 ** 9, number // 10 ** 6 % 1000, number // 1000 % 1000, number % 1000)
+    if logname == 'AccessPy':
+        digits = str(number).zfill(8 if tag == 'T' else 3)
+        if tag == 'T':                               # year:hour:minute
+            return digits[:-4] + ':' + digits[-4:-2] + ':' + digits[-2:]
+        return digits[:-2] + ':' + digits[-2:]       # TT, hour:minute
+    if tag in PICTURES:
+        length, text = PICTURES[tag]
+        return text % tuple(str(number).zfill(length))
+    return str(number)                               # one number. I of AccessIP: where the dots were is not in the archive
+
 def delta_transform(num_list):
         initial=int(num_list[0])
         new_list=[initial]
'''

PATCHES = (('Denum-repairs.patch', REPAIRS), ('Denum-recovery.patch', RECOVERY))

UNPACK = ('set -e; k=1; while [ $k -le $1 ]; do mkdir -p Output/$2/$k decompress_output/$2 x/$k; '
          'tar -xJf "$3/$k.xz" -C x/$k; if [ -d x/$k/output ]; then mv x/$k/output/$2/* decompress_output/$2/$k; '
          'else mv x/$k decompress_output/$2/$k; fi; k=$((k+1)); done')
JOIN = 'set -e; k=1; while [ $k -le $1 ]; do cat decompress_output/$2/$k/Decompressed$2.log; k=$((k+1)); done > "$3"'


def _dir(tools):
    return os.path.join(tools, 'Denum')


def _options(param):
    m = re.match(r'(?:([1-9]\d*)(/ip)?(/9e)?|(python))(/mt)?(/published)?$', param)
    if not m:
        raise ValueError('denum=%s: <lines per block>[/ip][/9e][/mt][/published] or python[/mt][/published]' % param)
    lines, ip, xz9e, python, mt, published = m.groups()
    return lines, 'AccessPy' if python else 'AccessIP' if ip else 'Access', bool(xz9e), bool(mt), bool(published)


def install(tools):
    d = _dir(tools)
    src = os.path.join(d, 'src')
    os.makedirs(d, exist_ok=True)
    if not os.path.isdir(os.path.join(src, '.git')):
        subprocess.check_call(['git', 'clone', '-q', URL, src])
    git = ['git', '-C', src]
    subprocess.check_call(git + ['checkout', '-q', '-f', COMMIT])
    done = os.path.join(src, 'completed')
    shutil.rmtree(done, ignore_errors=True)
    for name, text in PATCHES:
        patch = os.path.join(d, name)
        with open(patch, 'w', encoding='utf-8') as f:
            f.write(text)
        subprocess.check_call(git + ['apply', patch])
        if text is REPAIRS:
            os.mkdir(done)
            for py in glob.glob(os.path.join(src, 'Denum_python_package', '*.py')):
                shutil.copy(py, done)
    # the command of the README
    subprocess.check_call(['g++', '-O3', '-std=c++17', '-w', '-o', 'denum_compress', 'denum_compress.cpp',
                           '-lboost_iostreams', '-lpthread', '-lpcre2-8'], cwd=src)
    venv = os.path.join(d, 'venv')
    py = os.path.join(venv, 'bin', 'python')
    if not _say([py, '-c', PROBE]):
        shutil.rmtree(venv, ignore_errors=True)
        pip = [py, '-m', 'pip']
        if subprocess.call([sys.executable, '-m', 'venv', venv], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
            shutil.rmtree(venv, ignore_errors=True)     # no ensurepip here: the pip of this Python installs into it
            subprocess.check_call([sys.executable, '-m', 'venv', '--without-pip', venv])
            pip = [sys.executable, '-m', 'pip', '--python', py]
        subprocess.check_call(pip + ['install', '-q'] + list(PACKAGES))


def _text(path):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except OSError:
        return ''


def _say(cmd):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return ''
    return p.stdout.decode(errors='replace').strip() if p.returncode == 0 else ''


def version(tools):
    d = _dir(tools)
    src = os.path.join(d, 'src')
    commit = _say(['git', '-C', src, 'rev-parse', '--short=10', 'HEAD']) if os.path.isdir(os.path.join(src, '.git')) else ''
    packages = _say([os.path.join(d, 'venv', 'bin', 'python'), '-c', PROBE])
    usage = _say(['sh', '-c', '"$0" 2>&1; true', os.path.join(src, 'denum_compress')])
    if not commit or not packages or not usage.startswith('Usage') or not os.path.isfile(os.path.join(src, 'completed', 'decompress.py')):
        return ''
    if any(_text(os.path.join(d, name)) != text for name, text in PATCHES):       # built by another version of this file
        return ''
    xz = re.search(r'\d+\.\d+\.\d+', _say(['xz', '--version']))
    pcre = _say(['pcre2-config', '--version'])
    patches = ', '.join('%s (%s)' % (name, hashlib.sha256(text.encode()).hexdigest()[:8]) for name, text in PATCHES)
    return 'Denum %s + %s, %s, %s, PCRE2 %s, xz %s, Python %s with %s' % (
        commit, patches, _say(['g++', '--version']).split('\n')[0], _say(['tar', '--version']).split('\n')[0], pcre or '?',
        xz.group() if xz else '?', _say([os.path.join(d, 'venv', 'bin', 'python'), '--version']).split()[-1], packages)


def check(param):
    _options(param)


def run(r, param):
    lines, name, xz9e, mt, published = _options(param)
    src, py = os.path.join(_dir(r.tools), 'src'), os.path.join(_dir(r.tools), 'venv', 'bin', 'python')
    env = dict(os.environ, XZ_OPT='-T1' + (' -9e' if xz9e else ''), PYTHONDONTWRITEBYTECODE='1', PYTHONWARNINGS='ignore')
    env.pop('XZ_DEFAULTS', None)
    core = [] if mt else ['taskset', '-c', str(max(os.sched_getaffinity(0)))]
    c, d, r.archive, out = r.path('c'), r.path('d'), r.path('arc'), r.path('out')
    for x in (os.path.join(c, 'Logs', name), os.path.join(c, 'output'), os.path.join(c, 'Denum_python_package'),
              os.path.join(d, 'Denum_python_package'), r.archive, out):
        os.makedirs(x)
    os.symlink(r.src, os.path.join(c, 'Logs', name, name + '.log'))      # both programs look for Logs/<name>/<name>.log
    if lines:
        if not r.step('comp', core + [os.path.join(src, 'denum_compress'), name, lines, '1'], c, env):
            return
        made = os.path.join(c, 'output', name, 'compressed%d.xz')
        first = 0
    else:
        if not r.step('comp', core + [py, os.path.join(src, 'Denum_python_package', 'compress.py'), name],
                      os.path.join(c, 'Denum_python_package'), env):
            return
        made = os.path.join(c, 'Output', name, '%d', 'lzma', 'temp.tar.xz')
        first = 1
    n = 0
    while os.path.isfile(made % (first + n)):
        n += 1
        shutil.copy(made % (first + n - 1), os.path.join(r.archive, '%d.xz' % n))
    if not n:
        return r.fail('comp: no archive written %s' % r.output()[-300:], 'comp', 0)
    shutil.rmtree(c)                                    # nothing of the compression is there while the log is restored
    r.stored({'blocks_tar_xz': sum(os.path.getsize(os.path.join(r.archive, x)) for x in os.listdir(r.archive))})
    r.e.update(blocks=n, entry=name, decompressor='published' if published else 'completed')
    script = os.path.join(src, 'Denum_python_package' if published else 'completed', 'decompress.py')
    if not r.step('decomp', core + ['sh', '-c', UNPACK, 'sh', str(n), name, r.archive], d, env):
        return
    if not r.step('decomp', core + [py, script, name], os.path.join(d, 'Denum_python_package'), env):
        return
    if r.step('decomp', core + ['sh', '-c', JOIN, 'sh', str(n), name, os.path.join(out, 'restored.log')], d, env):
        shutil.rmtree(d)
        r.restored = os.path.join(out, 'restored.log')
