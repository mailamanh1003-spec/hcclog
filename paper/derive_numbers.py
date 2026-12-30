#!/usr/bin/env python3
"""Every number and table of the article, derived from the measurement results.

usage: derive_numbers.py RESULTS_DIR OUT.json [--final] [--text OUT.txt] [--readme TEMPLATE:OUT]
       e.g.  python3 paper/derive_numbers.py benchmarks/results/paper-2026-12 paper/tables.json --text paper/tables.txt

RESULTS_DIR is what benchmarks/run_all.sh leaves behind. Files are recognised by what they contain, not by an exact
name:
  env.json                   the machine, the versions and the protocol of the campaign, and "provisional"
  *.jsonl                    rows of bench.py, sevenzip.py, zpaqcli.py, logtools.py and newer_tools.py: one line per
                             job and repetition
  ablation_<dataset>.json    ablation.py
  field_stats*.json          field_stats.py
  fidelity*.json             fidelity.py
  merge_probe*.json          merge_probe.py
  similar_lines.json         similar_lines.py
  payload_backends*.json     payload_backends.py
  scaling*.json              scaling.py
  verbatim*.json             verbatim_probe.py
  composition*.json          paper/composition.py
  fp_original.json           fp_original.py

OUT.json holds
  "numbers"   name -> text, for the {{name}} placeholders of the manuscript
  "tables"    name -> rows of cells, for the {{rows:name}} placeholders
  "missing"   what could not be derived because a result file or a row does not exist yet
  "claims_not_supported"   statements that the prose makes in words (for instance "smaller on every log") and
              that the results in RESULTS_DIR do not support; the text must then be changed, not the script
A value that starts with "~" is provisional, and the typeset manuscript highlights it. Times and memory are provisional
when env.json says so (a campaign that was not run on the machine the article is to describe, or with fewer
repetitions than planned); sizes, ratios, entropies and fidelity outcomes never are, since they do not depend on
the machine. --final overrides the flag of env.json. --readme fills the same placeholders into another text: the
README.md of the repository is made from paper/readme_template.md, so that its numbers are those of the article.

Units: the result files record memory in MiB (ru_maxrss / 1024); the article uses decimal megabytes and
gigabytes, megabytes per second with 10^6 bytes, and bits per character = 8 x archive bytes / log bytes.
A block of numbers that cannot be derived is skipped and reported, so the script also works on a partial campaign.
"""
import argparse, glob, json, math, os, re, statistics as st, sys, traceback

MIB = 1.048576
DATASETS = [  # name in the result files, label in the article, short key, origin, period, schemas
    ('ds1_kaggle', 'DS-1', 'ds1', 'online shop [@ds_zaker]', 'Jan. 2019, 5 days', 'S3'),
    ('ds2_apache', 'DS-2', 'ds2', 'sample log from the examples of a search engine [@ds_elastic]', 'May 2015, 4 days', 'S2'),
    ('ds3_nasa_aug95', 'DS-3', 'ds3', 'NASA Kennedy Space Center [@ds_nasa]', 'Aug. 1995', 'S0'),
    ('ds4_nasa_jul95', 'DS-4', 'ds4', 'NASA Kennedy Space Center [@ds_nasa]', 'Jul. 1995', 'S0'),
    ('ds5_sis_jul18', 'DS-5', 'ds5', 'university information system [@ds_sis]', 'Jul. 2018', 'S2'),
    ('ds_fp', 'FP', 'fp', 'compression benchmark file [@ds_fp]', 'Feb. 2003, 2 days', 'S2'),
]
# The deposit of DS-5 is one zpaq archive of seven monthly files: the size of the archive as given in the Zenodo record,
# the size of the files as given in the index of the archive ("zpaq list").
DS5_DEPOSIT = {'archive': 2995604801, 'files': 207187586686}
# Share of the lines that resemble one of the last eight lines of their length, in percent, for the 21 logs with which
# LogLite was evaluated: PSL for a window of 8 in Table 1 of its article (PVLDB 18(11), 2025), from Apache to PostgreSQL.
LOGLITE_PSL8 = [95.1, 88.3, 99.6, 94.8, 96.8, 76.9, 95.7, 98.2, 88.6, 74.8, 84.2, 83.0, 97.5, 92.7, 96.5, 52.2,
                99.9, 91.4, 99.6, 93.1, 97.7]
FULL_SIZE = {'ds1_kaggle': 3502440823, 'ds2_apache': 2370789, 'ds3_nasa_aug95': 167813770, 'ds4_nasa_jul95': 205242368,
             'ds5_sis_jul18': 12305443955, 'ds_fp': 20617071}
FILE_OF = {'ds1_kaggle': 'ds1_access.log', 'ds2_apache': 'ds2_apache_logs.txt', 'ds3_nasa_aug95': 'ds3_nasa_aug95.log',
           'ds4_nasa_jul95': 'ds4_nasa_jul95.log', 'ds5_sis_jul18': 'ds5_sis_jul18.log', 'ds_fp': 'fp.log'}
NEWER = [('logshrink', 'LogShrink'), ('loglite', 'LogLite'), ('denum', 'Denum')]        # newer_tools.py: job name, tool
NEWER_TEXT = {          # their rows in the table of compressors: implementation, settings
    'logshrink': ('commit 59ce494 of its repository [@logshrinkrepo], with corrections',
                  'the values of its README; header length 11 for the Combined and 5 for the Common Log Format; three training samples'),
    'loglite': ('commit 68f851e of its repository [@logliterepo], with corrections',
                'LogLite-B and then xz: window of 8 lines, threshold of 0.85, preset 6 (default); 256 lines and 0.9, and '
                '1,024 lines and 0.75, both at preset 9 with the extreme flag'),
    'denum': ('commit a3a6975 of its repository [@denumrepo], with corrections and our entry for access logs',
              'blocks of 100,000 lines, the value of its README; the whole log in one block, xz at preset 9 with the extreme flag'),
}
LABEL = {d[0]: d[1] for d in DATASETS}
SHORT = {d[0]: d[2] for d in DATASETS}
class Words(list):
    """Small numbers in words; larger ones, such as the twelve threads of a larger machine, as digits."""
    def __getitem__(self, n):
        return list.__getitem__(self, n) if n < len(self) else str(n)


WORDS = Words(['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'])

N = {}          # numbers
T = {}          # tables
MISSING = []
FAILED = []       # statements of the prose that the results do not support
PROV = True


def put(key, text, timing=False):
    """Record a number. timing=True marks a value that depends on the machine (time, speed, memory)."""
    text = str(text)
    N[key] = ('~' if timing and PROV and text else '') + text


def cell(text, timing=False):
    return ('~' if timing and PROV else '') + str(text)


def fmt(x, d=1):
    return '{:,.{d}f}'.format(x, d=d)


def red(new, old):
    """By how many per cent `new` is smaller than `old` (positive = smaller)."""
    return 100.0 * (old - new) / old


def signed(v, d=1):
    """+1.2 / −1.2 with a real minus sign; a change that rounds to zero is written without a sign."""
    t = '%+.*f' % (d, v)
    return t[1:] if float(t) == 0 else t.replace('-', '\u2212')


def larger(p):
    """The difference of two nearly equal sizes in words; p: by how many per cent the first is larger."""
    return 'equal to it to within 0.1%' if abs(p) < 0.05 else '%s%% %s' % (fmt(abs(p), 1), 'larger' if p > 0 else 'smaller')


def zpaq_in_words(level, gap):
    """The statements on zpaq and the default configuration whose wording depends on DS-1, where zpaq's archive is larger
    by gap per cent. Below one per cent (level) the two are called level."""
    n = N['r.zpaq_ahead_n']; logs = N['r.zpaq_ahead_logs']; xz = '%s%% to %s%%' % (N['r.xz_vs_zpaq_other_min'], N['r.xz_vs_zpaq_other_max'])
    reached = ', except that zpaq with blocks of 256 MiB reaches the ratio of the default setting on DS-1; on DS-3 no other tool reaches this ratio'
    for key, yes, no in (
            ('abstract', ' and about equal on one; on %s,' % n, '; on the other %s,' % n),
            ('abstract_xz', 'with an xz back-end %s on these four' % xz, '%s with an xz back-end' % xz),
            ('intro', ' and of about the same size on the log of an online shop, where that of zpaq is %s' % larger(gap), ''),
            ('first', logs + '. On DS-1 zpaq is level with it, on DS-2 and DS-5 zpaq is ahead,', logs + '. On DS-2 and DS-5 zpaq is ahead,'),
            ('rank', 'it is ahead of HCCLog on two logs, level with it on one, and close to it on the others',
             'it comes close to HCCLog on %s logs and is ahead on two' % n),
            ('conclusion', 'on the log of an online shop the two are level, and on the %s others' % n, 'on the %s others' % n),
            ('conclusion_xz', 'is %s smaller than zpaq on these four logs, about level with it on the largest, and behind on the smallest' % xz,
             'extends this lead to between %s%% and %s%%, is about level with zpaq on the largest log, and stays behind on the smallest'
             % (N['r.xz_vs_zpaq_other_min'], N['r.xz_vs_zpaq_other_max'])),
            ('limits', ' and level with it on DS-1', ''), ('readme', '; on DS-1 the two are level', '')):
        put('zq.' + key, yes if level else no)
    put('zq.plane', reached if gap < 0 else ': on neither log does another tool reach the ratio of the default setting')


def listing(items, last='and'):
    """a and b; a, b, and c (or, with last='or': a or b; a, b, or c)"""
    items = list(items)
    return (' %s ' % last).join(items) if len(items) < 3 else ', '.join(items[:-1]) + ', %s ' % last + items[-1]


def claim(text, holds):
    """A statement that the prose of the article makes in words. If the results stop supporting it, say so."""
    if not holds:
        FAILED.append(text)


def rng(key, values, d=1, timing=False):
    """min and max of a list as <key>_min / <key>_max."""
    values = [v for v in values if v is not None]
    if not values:
        MISSING.append(key); return
    put(key + '_min', fmt(min(values), d), timing); put(key + '_max', fmt(max(values), d), timing)


def block(fn):
    """Run one derivation; a missing file or row skips it and is reported, it does not stop the others."""
    try:
        fn()
    except (KeyError, IndexError, FileNotFoundError, ZeroDivisionError, ValueError, TypeError, StopIteration,
            AttributeError) as e:
        tb = traceback.extract_tb(sys.exc_info()[2])[-1]
        MISSING.append('%s: %s %s (line %d)' % (fn.__name__, type(e).__name__, e, tb.lineno))


# ---------------------------------------------------------------- loading

def load(res):
    """Rows of the sweeps (sweep_*.jsonl, logtools_*.jsonl, ...)."""
    rows = {}           # (dataset, codec, param) -> list of result rows
    metas = {}          # dataset -> list of meta records
    for path in sorted(glob.glob(os.path.join(res, '*.jsonl'))):
        dataset = None
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line.startswith('{'):
                    continue
                e = json.loads(line)
                if 'meta' in e:
                    dataset = e['meta'].get('dataset', dataset)
                    metas.setdefault(dataset, []).append(e['meta'])
                    continue
                d = e.get('dataset', dataset)
                if d is None or 'codec' not in e:
                    continue
                if os.path.basename(path).startswith('logtools_') and e['codec'] not in ('clp', 'logreducer') + tuple(t for t, _ in NEWER):
                    continue            # HCCLog and the controls, run once more by logtools.py as a cross-check
                rows.setdefault((d, e['codec'], str(e.get('param'))), []).append(e)
    return rows, metas


def js(res, pattern):
    return [(p, json.load(open(p))) for p in sorted(glob.glob(os.path.join(res, pattern)))]


def newer_runs(raw, d, tool):
    """The runs of one of the newer log compressors on log d: setting without the training sample -> rows. Of LogShrink
    only those with the corrected decompressor count; the others wrote the same archives and show what the published one
    makes of them."""
    out = {}
    for k, v in raw.items():
        if k[0] == d and k[1] == tool and (tool != 'logshrink' or 'fixed' in k[2].split('/')):
            out.setdefault(re.sub(r'/seed\d+', '', k[2]), []).extend(v)
    return out


class Agg:
    """Mean, sample standard deviation and worst case over the repetitions of one configuration."""

    def __init__(self, runs):
        good = [r for r in runs if 'error' not in r and 'out_size' in r]
        self.runs = runs; self.n = len(good)
        self.failed = len(runs) - len(good)
        self.ok = bool(good) and self.failed == 0 and all(r.get('ok') for r in good)      # restored exactly, every time
        self.restores = bool(good) and all('decomp_s' in r for r in good)
        if not good:
            return
        sizes = sorted(r['out_size'] for r in good)
        self.size = sizes[len(sizes) // 2] if len(set(sizes)) > 1 else sizes[0]            # median if the tool is not deterministic
        self.size_min, self.size_max = sizes[0], sizes[-1]
        self.in_size = good[0]['in_size']
        self.ratio = self.in_size / self.size
        for k in ('comp_s', 'decomp_s', 'comp_cpu_s', 'decomp_cpu_s'):
            v = [r[k] for r in good if r.get(k) is not None]
            setattr(self, k, st.mean(v) if v else None)
            setattr(self, k + '_sd', st.stdev(v) if len(v) > 1 else None)
        for k in ('comp_rss_MB', 'decomp_rss_MB', 'comp_tree_rss_MB'):
            v = [r[k] for r in good if r.get(k) is not None]
            setattr(self, k, max(v) * MIB if v else None)                                  # MiB -> decimal MB
        self.comp_mbps = self.in_size / 1e6 / self.comp_s if self.comp_s else None
        self.decomp_mbps = self.in_size / 1e6 / self.decomp_s if self.decomp_s else None
        st_rows = [r['stages'] for r in good if r.get('stages')]
        self.stages = {k: st.mean(s[k] for s in st_rows) for k in st_rows[0]} if st_rows else None
        self.log = next((r['log'] for r in good if r.get('log')), None)


# ---------------------------------------------------------------- the derivations

def main():
    global PROV
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('results'); ap.add_argument('out')
    ap.add_argument('--final', action='store_true', help='times and memory are final whatever env.json says')
    ap.add_argument('--text', default=None, help='also write the tables as plain text')
    ap.add_argument('--readme', default=None, metavar='TEMPLATE:OUT',
                    help='fill the numbers into the template of the repository README, e.g. paper/readme_template.md:README.md')
    a = ap.parse_args()
    res = a.results
    env = {}
    if os.path.exists(os.path.join(res, 'env.json')):
        env = json.load(open(os.path.join(res, 'env.json')))
    else:
        MISSING.append('env.json')
    PROV = bool(env.get('provisional', True)) and not a.final
    raw, metas = load(res)
    explored = load(os.path.join(res, 'exploration'))[0]        # LogReducer with other settings; not part of the protocol
    A = {k: Agg(v) for k, v in raw.items()}
    put('results.dir', 'benchmarks/results/' + os.path.basename(os.path.normpath(res)))
    present = [d for d in DATASETS if any(k[0] == d[0] for k in A)]
    names = [d[0] for d in present]

    def get(d, codec, param):
        x = A.get((d, codec, param))
        return x if x is not None and x.n else None

    def family(d, test, exact_only=True):
        """The configuration with the best ratio among those of one family that were run on dataset d."""
        cand = [(x.ratio, k) for k, x in A.items() if k[0] == d and x.n and test(k[1], k[2]) and (x.ok or not exact_only)]
        return A[max(cand)[1]] if cand else None, (max(cand)[1] if cand else None)

    FAM = [  # row label, short key, test(codec, param)
        ('gzip', 'gzip', lambda c, p: c == 'gzip'),
        ('bzip2', 'bzip2', lambda c, p: c == 'bzip2'),
        ('LZMA2 (xz or 7-Zip)', 'xz', lambda c, p: c == 'xz' or (c == '7z' and p.startswith('lzma'))),
        ('Zstandard', 'zstd', lambda c, p: c == 'zstd'),
        ('Brotli', 'brotli', lambda c, p: c == 'brotli'),
        ('PPMd', 'ppmd', lambda c, p: c == 'ppmd' or (c == '7z' and p.startswith('ppmd'))),
        ('zpaq', 'zpaq', lambda c, p: c == 'zpaq'),
    ]
    GP = [f[1] for f in FAM]
    put('gp.n', WORDS[len(FAM)])

    def hcc(d, param='cli'):
        """HCCLog with the given back-end setting; on a log too large for one piece, the chunked run."""
        x = get(d, 'hcclog3', param)
        if x:
            return x, False
        cand = sorted((k for k in A if k[0] == d and k[1] == 'hcclog3' and re.match(re.escape(param) + r'/c256/j\d+$', k[2])
                       and A[k].n), key=lambda k: -int(k[2].rsplit('j', 1)[1]))
        return (A[cand[0]], True) if cand else (None, False)

    def lr(d):
        """LogReducer under the default protocol: median size over the seeded runs."""
        runs = [r for k, v in raw.items() if k[0] == d and k[1] == 'logreducer' and not k[2].startswith('best') for r in v]
        return Agg(runs) if runs else None

    def lr_best(d):
        """The smallest archive that LogReducer wrote of log d in any run, whatever the setting and the training sample."""
        cand = [Agg([r]) for rows in (raw, explored) for k, v in rows.items() if k[0] == d and k[1] == 'logreducer' for r in v]
        return min((x for x in cand if x.n), key=lambda x: x.size, default=None)

    def newer_best(d, tool):
        """One of the newer log compressors on log d: the setting with the smallest archive (median size over the training
        samples if it draws one), and its name. Runs that do not restore the log exactly count as well."""
        cand = [(Agg(v), p) for p, v in newer_runs(raw, d, tool).items()]
        return min((c for c in cand if c[0].n), key=lambda c: c[0].size, default=(None, None))

    def clp_best(d):
        return family(d, lambda c, p: c == 'clp')

    # ---- datasets and environment
    def datasets():
        rows = []; bpl = []
        fs = {}
        def share(part, whole):
            """Per cent with three decimals in every row (99.990, not 99.99); 100 only if no line is left over."""
            t = '%.3f' % (100.0 * part / whole)
            return ('100' if part == whole else '>99.999') if t == '100.000' else t
        for _, j in js(res, 'field_stats*.json'):
            for name, e in (j.get('logs') or {}).items():
                fs[name] = e
        for d, label, short, origin, period, schema in present:
            h, _ = hcc(d)
            in_size = next(x.in_size for k, x in A.items() if k[0] == d and x.n)
            m = re.search(r'lines=(\d+) parsed=(\d+)', (h.log or '') if h else '')
            lines = int(m.group(1)) if m else None; parsed = int(m.group(2)) if m else None
            f = fs.get(d, {})
            if f and not f['meta'].get('prefix'):
                lines = f['lines']['lines']; parsed = f['lines']['parsed']
            neg = 100.0 * f['timestamps']['negative_share'] if f else None
            if lines:
                bpl.append(in_size / lines)
                put('ds.%s.lines' % short, fmt(lines, 0)); put('ds.%s.bpl' % short, fmt(in_size / lines, 1))
            put('ds.%s.bytes' % short, fmt(in_size, 0)); put('ds.%s.gb' % short, fmt(in_size / 1e9, 1))
            put('ds.%s.mb' % short, fmt(in_size / 1e6, 0))
            rows.append([label, origin, period or '—', schema, fmt(in_size, 0), fmt(lines, 0) if lines else '?',
                         fmt(in_size / lines, 1) if lines else '?',
                         share(parsed, lines) if lines and parsed is not None else '?',
                         ('%.2f' % neg) if neg is not None else '?'])
        T['datasets'] = rows
        put('n_datasets', WORDS[len(present)])
        rng('ds.bpl', bpl, 0)
        sizes = {d[0]: next(x.in_size for k, x in A.items() if k[0] == d[0] and x.n) for d in present}
        put('ds.largest_gb', fmt(max(sizes.values()) / 1e9, 1))
        put('ds.ds5.deposit_ratio', fmt(DS5_DEPOSIT['files'] / DS5_DEPOSIT['archive'], 2))
        put('ds.ds1_gb', fmt(sizes['ds1_kaggle'] / 1e9, 1))
        if 'ds5_sis_jul18' in sizes:
            put('ds.ds5_over_ds1', fmt(sizes['ds5_sis_jul18'] / sizes['ds1_kaggle'], 1))

    def size_of(d):
        return next(x.in_size for k, x in A.items() if k[0] == d and x.n)

    def environment():
        e = env
        cpu = re.sub(r'\((R|TM)\)', '', e['cpu'])
        cpu = re.sub(r'^\d+(st|nd|rd|th) Gen ', '', cpu)
        cpu = re.sub(r'\s+CPU\s*@.*$', '', cpu).replace('  ', ' ').strip()
        put('env.kind', 'a virtual machine' if e.get('virtual') else 'a server', True)
        put('env.cpu', cpu, True); put('env.cpus', e['cpus'], True); put('env.ram_gb', fmt(round(e['ram_GB']), 0), True)
        put('env.os', e['os'], True); put('env.python', e['python'], True); put('env.libzstd', e['libzstd'])
        q = e.get('parallel_queues', 1)
        put('env.parallel_note', (' To shorten the campaign, up to %s measurements ran side by side on this machine, each on a core '
                                  'of its own.' % WORDS[q]) if q > 1 else '', True)

    def minutes(sec):
        return ('%s minute%s' % (WORDS[sec // 60], '' if sec == 60 else 's')) if sec % 60 == 0 and sec // 60 < 11 else '%d s' % sec

    def protocol():
        """The sentence on repetitions, written from the rule of the campaign and checked against the rows."""
        p = env['protocol']
        R, RS, RL, SL = p['REPS'], p['REPS_SMALL'], p['REPS_SLOW'], p['SLOW_S']
        put('p.reps', WORDS[R]); put('p.reps_small', WORDS[RS]); put('p.reps_slow', WORDS[RL]); put('p.slow_threshold', minutes(SL))
        small = [d for d in names if size_of(d) < 50e6]
        huge = [d for d in names if size_of(d) > 10e9] if p.get('REPS_HUGE') else []
        once = [d for d in huge if p['REPS_HUGE'] == 1]; odd = []
        for d in names:
            counts = {}
            for k, x in A.items():
                if k[0] != d or not x.n or k[1] in ('clp', 'logreducer') + tuple(t for t, _ in NEWER):
                    continue
                first = x.runs[0]
                slow = first.get('comp_s', 0) + first.get('decomp_s', 0) > SL
                want = p['REPS_HUGE'] if d in huge else RL if slow else RS if d in small else R
                counts[x.n == want] = counts.get(x.n == want, 0) + 1
                if x.n != want and x.n != 1:
                    odd.append('%s %s=%s: %d runs, the rule asks for %d' % (LABEL[d], k[1], k[2], x.n, want))
            if counts.get(False) and not counts.get(True):
                once.append(d)                  # every configuration of this log was run once
            elif counts.get(False):
                odd.append('%s: %d configurations with another number of runs than the rule asks for' % (LABEL[d], counts[False]))
        for m in odd[:12]:
            claim('repetitions follow the rule: ' + m, False)
        t = 'Every configuration of HCCLog and of the general-purpose compressors is run %s times on each log' % WORDS[R]
        if small and RS != R:
            t += ', %s times on %s, whose runs are short,' % (WORDS[RS], ' and '.join(LABEL[d] for d in small))
        if RL < R:
            t += ' and %s if its first run, compression and restoration together, takes longer than %s' % (
                'once' if RL == 1 else WORDS[RL] + ' times', minutes(SL))
        t = t.rstrip(',') + '.'
        single = []
        if once:
            single.append('the configurations of ' + ' and '.join(LABEL[d] for d in once))
        ab = [j.get('reps', 1) for _, j in js(res, 'ablation_*.json')]
        sc = [max([r.get('n', 1) for r in j['rows']] or [1]) for _, j in js(res, 'scaling*.json')]
        if ab and max(ab) == 1:
            single.append('the rows of the ablation')
        if sc and max(sc) == 1:
            single.append('the points of the scaling experiment')
        if single:
            s = ', '.join(single[:-1]) + ' and ' + single[-1] if len(single) > 1 else single[0]
            t += ' ' + s[0].upper() + s[1:] + ' are single runs.'
        t += (' We report the mean of the times and, where a configuration was run more than once, their sample standard '
              'deviation; for memory we report the largest value of all runs.')
        put('p.reps_sentence', t, True)

    def one_piece_ds5():
        """Memory in GB that DS-5 would need as one piece, at the rate measured on DS-1, and its share of that of the machine."""
        one = next((j for _, j in js(res, 'scaling*.json') if j.get('dataset') == 'ds1_kaggle' and not j.get('opts')), None)
        if one is None or 'ds5_sis_jul18' not in names:
            return None, None
        f = one['fit_per_GB']['comp_rss_MB']
        need = (f['a'] + f['b'] * size_of('ds5_sis_jul18') / 1e9) * MIB / 1000
        return need, need / (env.get('ram_GB', 1e9) * 1.073741824)    # env.json counts in units of 2^30 bytes

    # ---- statistics of the fields
    def fieldstats():
        fs = {}
        for _, j in js(res, 'field_stats*.json'):
            fs.update(j.get('logs') or {})
        order = [d for d in DATASETS if d[0] in fs]
        pc = lambda v, d=1: fmt(100.0 * v, d)
        b3 = lambda v: '%.3f' % v if v < 0.995 else '%.2f' % v
        TARGETS = (('size|request,status', 'Response size', 'request, status'), ('user_agent|host', 'User agent', 'client host'),
                   ('referrer|host', 'Referrer', 'client host'))
        rows = []; col = {k: {} for k, _, _ in TARGETS}
        for d in order:
            dep = fs[d[0]]['dependence']
            for k, field, key in TARGETS:
                if k not in dep or not dep[k]['lines'] or dep[k]['entropy_bits'] == 0 and dep[k]['keys'] <= 1:
                    continue
                if d[5] == 'S0' and not k.startswith('size'):
                    continue
                e = dep[k]; col[k][d[0]] = e
                rows.append([d[1], field, key, '%.2f' % e['entropy_bits'], b3(e['cond_entropy_bits']), pc(e['key_once_share']),
                             pc(e['hit_share']), pc(e['new_key_share']), pc(e['changed_share'])])
        T['fieldstats'] = rows
        for k, name in (('size|request,status', 'size'), ('user_agent|host', 'ua'), ('referrer|host', 'ref')):
            v = list(col[k].values())
            rng('fs.%s_h' % name, [e['entropy_bits'] for e in v], 1)
            rng('fs.%s_cond' % name, [e['cond_entropy_bits'] for e in v], 2)
            rng('fs.%s_hit' % name, [100 * e['hit_share'] for e in v], 0)
            rng('fs.%s_chg' % name, [100 * e['changed_share'] for e in v], 1)
            rng('fs.%s_new' % name, [100 * e['new_key_share'] for e in v], 0)
            rng('fs.%s_single' % name, [100 * e['key_once_share'] for e in v], 0)
            for d, e in col[k].items():
                put('fs.%s.%s_hit' % (SHORT[d], name), pc(e['hit_share'], 0)); put('fs.%s.%s_h' % (SHORT[d], name), '%.1f' % e['entropy_bits'])
                put('fs.%s.%s_cond' % (SHORT[d], name), '%.2f' % e['cond_entropy_bits'])
        v = list(col['size|request,status'].values())
        put('fs.size_cond_min_bits', b3(min(e['cond_entropy_bits'] for e in v)))
        put('fs.size_cond_max_bits', '%.2f' % max(e['cond_entropy_bits'] for e in v))
        claim('once request and status are known, less than one bit per line remains in the size', max(e['cond_entropy_bits'] for e in v) < 1)
        claim('the size predictor is right on more than three lines out of four', min(e['hit_share'] for e in v) > 0.75)
        rng('fs.size_chg_of_literals', [100.0 * e['changed_share'] / (e['changed_share'] + e['new_key_share']) for e in v], 0)
        newpart = {d: e['new_key_share'] / (e['new_key_share'] + e['changed_share']) for d, e in col['size|request,status'].items()}
        newdom = [d for d, x in newpart.items() if x > 0.55]; chgdom = [d for d, x in newpart.items() if x < 0.45]
        even = [d for d in newpart if d not in newdom and d not in chgdom]
        put('fs.size_new_dominates', listing(LABEL[d] for d in newdom)); put('fs.size_chg_dominates', listing(LABEL[d] for d in chgdom))
        put('fs.size_balanced', listing(LABEL[d] for d in even))
        claim('changed values outnumber new keys for the size exactly on the two NASA logs', set(chgdom) == {'ds3_nasa_aug95', 'ds4_nasa_jul95'})
        claim('new keys and changed values are about equally frequent on DS-1 only', even == ['ds1_kaggle'])
        nasa = [fmt(100 * (fs[d]['bytes']['host_share'] + fs[d]['bytes']['timestamp_share']), 0) for d in ('ds3_nasa_aug95', 'ds4_nasa_jul95')]
        put('fs.nasa_host_time_share', nasa[0])
        claim('host and timestamp have the same share of the bytes on both NASA logs, in whole percent', nasa[0] == nasa[1])
        claim('the user agent is predicted better than the referrer on every log that has both',
              all(col['user_agent|host'][d]['hit_share'] > col['referrer|host'][d]['hit_share'] for d in col['referrer|host']))
        # the choice of the key: hit rate of the size predictor under other keys
        KEYS = ('size|request,status', 'size|request', 'size|host', 'size|status', 'size|previous_line')
        rows = []
        for d in order:
            dep = fs[d[0]]['dependence']
            rows.append([d[1]] + [pc(dep[k]['hit_share']) if k in dep else '—' for k in KEYS])
        T['keys'] = rows
        gain = {d[0]: 100 * (fs[d[0]]['dependence'][KEYS[0]]['hit_share'] - fs[d[0]]['dependence'][KEYS[1]]['hit_share']) for d in order}
        rng('fs.status_gain', list(gain.values()), 0)
        top = max(gain, key=gain.get)
        put('fs.status_gain_top_log', LABEL[top])
        put('fs.status_gain_top_304', pc(fs[top]['status_values'].get('304', 0) / fs[top]['lines']['parsed'], 0))
        put('fs.status_gain_top_from', pc(fs[top]['dependence'][KEYS[1]]['hit_share'], 0)); put('fs.status_gain_top_to', pc(fs[top]['dependence'][KEYS[0]]['hit_share'], 0))
        rng('fs.size_by_host_hit', [100 * fs[d[0]]['dependence']['size|host']['hit_share'] for d in order], 0)
        rng('fs.size_by_status_hit', [100 * fs[d[0]]['dependence']['size|status']['hit_share'] for d in order], 0)
        rng('fs.size_by_prev_hit', [100 * fs[d[0]]['dependence']['size|previous_line']['hit_share'] for d in order], 0)
        claim('the status in the key never lowers the hit rate of the size predictor', min(gain.values()) >= 0)
        claim('keys that should explain little (host, status, previous line) give far lower hit rates for the size than the request',
              all(max(fs[d[0]]['dependence'][k]['hit_share'] for k in KEYS[2:]) < fs[d[0]]['dependence'][KEYS[1]]['hit_share'] for d in order))
        # host and time
        rows = []; r0 = []; esc = []; t01 = []; tesc = []
        for d in order:
            h = fs[d[0]]['host_recency']; t = fs[d[0]]['timestamps']
            e = t['escapes_' + t['code']] / max(1, fs[d[0]]['lines']['parsed'])
            rows.append([d[1], pc(h['rank0_share']), pc(h['escape_share']), pc(t['zero_share'] + t['one_share']), pc(e, 2)])
            r0.append(100 * h['rank0_share']); esc.append(100 * h['escape_share']); t01.append(100 * (t['zero_share'] + t['one_share'])); tesc.append(100 * e)
            put('fs.%s.rank0' % d[2], pc(h['rank0_share'], 0)); put('fs.%s.host_escape' % d[2], pc(h['escape_share'], 0))
            put('fs.%s.t01' % d[2], pc(t['zero_share'] + t['one_share'], 0)); put('fs.%s.negative' % d[2], pc(t['negative_share'], 1))
            put('fs.%s.unbounded_escape' % d[2], pc(h['escape_share_by_window']['unbounded'], 0))
            put('fs.%s.time_escape' % d[2], pc(e, 2))
            put('fs.%s.span_days' % d[2], fmt(t['span_days'], 1))
            put('fs.%s.lines_per_host' % d[2], fmt(fs[d[0]]['lines']['parsed'] / h['hosts'], 1))
            put('ds.%s.mb_per_day' % d[2], fmt(fs[d[0]]['lines']['bytes'] / 1e6 / t['span_days'], 0))
        T['recency'] = rows
        claim('DS-2 has fewer than six lines per client, fewer than any other log', 5 < fs['ds2_apache']['lines']['parsed'] / fs['ds2_apache']['host_recency']['hosts'] < 6 and
              min(order, key=lambda d: fs[d[0]]['lines']['parsed'] / fs[d[0]]['host_recency']['hosts'])[0] == 'ds2_apache')
        rng('fs.rank0', r0, 0); rng('fs.host_escape', esc, 0); rng('fs.t01', t01, 0); rng('fs.time_escape', tesc, 2)
        ordered = [d for d in order if fs[d[0]]['timestamps']['negative_share'] < 0.01]
        put('fs.t01_min_ordered', fmt(min(100 * (fs[d[0]]['timestamps']['zero_share'] + fs[d[0]]['timestamps']['one_share']) for d in ordered), 0))
        claim('every log except DS-2 is in time order (under 1% negative differences) and needs escapes for under 0.01% of its time differences',
              [d[0] for d in order if d not in ordered] == ['ds2_apache'] and
              all(fs[d[0]]['timestamps']['escapes_' + fs[d[0]]['timestamps']['code']] < 1e-4 * fs[d[0]]['lines']['parsed'] for d in ordered))
        t2 = fs['ds2_apache']['timestamps']
        claim('on DS-2 the unsigned code would escape about one line in two', 0.45 < t2['escapes_delta8'] / fs['ds2_apache']['lines']['parsed'] < 0.55)
        rng('fmt.sep_share', [100 * fs[d[0]]['bytes']['separators_share'] for d in order], 0)
        prefix = [d[1] for d in order if fs[d[0]]['meta'].get('prefix')]
        put('fs.prefix_logs', ', '.join(prefix))

    # ---- compression ratio
    def ratio():
        rows = []; best = {}
        table = {}
        dep = next((j for _, j in js(res, 'zpaq_deposit*.json')), None)       # zpaq on DS-5, read from the archive DS-5 was published in
        for d, label, short, *_ in present:
            col = {}
            for flabel, fkey, test in FAM:
                x, k = family(d, test)
                col[fkey] = x
                if x:
                    put('r.%s.%s' % (short, fkey), fmt(x.ratio, 2)); put('r.%s.%s_setting' % (short, fkey), '%s %s' % (k[1], k[2]))
            if not col['zpaq'] and dep and dep['log'] == FILE_OF[d]:
                col['zpaq'] = x = Agg([{'in_size': dep['in_size'], 'out_size': dep['size'], 'ok': True}]); col['zpaq_read'] = True
                put('r.%s.zpaq' % short, fmt(x.ratio, 2)); put('r.%s.zpaq_mb' % short, fmt(x.size / 1e6, 1))
                put('r.%s.zpaq_blocks' % short, dep['blocks'][1] - dep['blocks'][0] + 1)
                lists = col['zpaq_lists'] = dep['fragment_tables'] + dep['share_of_index']       # hash and size of each fragment, and which make up the file
                put('r.%s.zpaq_lists_mb' % short, fmt(lists / 1e6, 1)); put('r.%s.zpaq_lists_pct' % short, fmt(100 * lists / dep['size'], 1))
                put('r.%s.zpaq_data_mb' % short, fmt(dep['data_blocks'] / 1e6, 1))
                claim('the blocks of the deposit that hold %s hold nothing else, every fragment in them has the hash of the log, and all of them were '
                      'written with the 25 components of method 5' % label, dep['fragments_compared'] == dep['fragments_equal'] == dep['fragments'] and
                      len(dep['models']) == 1 and dep['models'][0]['components'] == 25 and 6.6e7 < dep['largest_block'] <= 2 ** 26)
            x, k = clp_best(d); col['clp'] = x
            if x:
                put('r.%s.clp' % short, fmt(x.ratio, 2)); put('r.%s.clp_level' % short, k[2])
            for tool, _ in NEWER:
                col[tool] = newer_best(d, tool)[0]
                if col[tool]:
                    put('r.%s.%s' % (short, tool), fmt(col[tool].ratio, 2))
            col['lr'] = lr(d); col['lrb'] = lr_best(d)
            if col['lr']:
                put('r.%s.lr' % short, fmt(col['lr'].ratio, 2)); put('r.%s.lr_best' % short, fmt(col['lrb'].ratio, 2))
            col['v2'] = get(d, 'hcclog', 'cli')
            col['z10'] = get(d, 'zstd', '10')
            if col['z10']:
                put('r.%s.z10' % short, fmt(col['z10'].ratio, 2))
            for key, param in (('hcc', 'cli'), ('hcc19', 'zstd:19'), ('hccxz', 'xz:6')):
                col[key], chunked = hcc(d, param)
                col[key + '_chunked'] = chunked
                if col[key]:
                    put('r.%s.%s' % (short, key), fmt(col[key].ratio, 2)); put('sz.%s.%s' % (short, key), fmt(col[key].size, 0))
            exact = [x.ratio for x in col.values() if isinstance(x, Agg) and x.ok]
            best[d] = max(exact) if exact else None
            table[d] = col
        order = [(f[0], f[1]) for f in FAM] + [('CLP', 'clp'), ('LogReducer, default', 'lr'), ('LogReducer, smallest archive obtained', 'lrb')] + [
                                               (name, tool) for tool, name in NEWER] + [
                                               ('HCCLog, default (Zstandard level 10)', 'hcc'),
                                               ('HCCLog, Zstandard level 19', 'hcc19'), ('HCCLog, xz preset 6', 'hccxz')]
        for label, key in order:
            r = [label]
            for d, *_ in DATASETS:
                if d not in table:
                    continue
                x = table[d].get(key)
                if not x:
                    r.append('—'); continue
                t = fmt(x.ratio, 2)
                if not x.ok:
                    t += '†'
                elif best[d] and abs(x.ratio - best[d]) < 1e-9:
                    t = '**%s**' % t
                if table[d].get(key + '_chunked'):
                    t += '‡'
                if table[d].get(key + '_read'):
                    t += '§'
                r.append(t)
            rows.append(r)
        T['ratio'] = rows
        chunked = sorted({LABEL[d] for d in table for k in ('hcc', 'hcc19', 'hccxz') if table[d].get(k + '_chunked')})
        share = one_piece_ds5()[1]
        put('r.chunk_reason', 'because as one piece the log would need most of the memory of the measurement machine' if share and share > 0.5
            else 'the mode intended for logs of this size')
        put('r.chunk_note', ' A double dagger marks archives of HCCLog that were written in pieces of 256 MiB (@sec:scaling), %s.'
            % N['r.chunk_reason'] if chunked else '')
        put('r.chunked_logs', ', '.join(chunked))
        put('r.read_note', ' A section sign marks a result that was not measured but read from the deposit of %s, which is a zpaq archive.'
            % listing(LABEL[d] for d in table if table[d].get('zpaq_read')) if any(c.get('zpaq_read') for c in table.values()) else '')

        big = [d for d in names if next(x.in_size for k, x in A.items() if k[0] == d and x.n) > 100e6]
        def cmp(key, other, logs):
            out = []
            for d in logs:
                a, b = table[d].get(key), table[d].get(other)
                if a and b:
                    v = red(a.size, b.size); out.append(v)
                    put('r.%s.%s_vs_%s' % (SHORT[d], key, other), fmt(v, 1))
            return out
        rng('r.vs_ppmd', cmp('hcc', 'ppmd', big)); cmp('hcc', 'ppmd', [d for d in names if d not in big])
        rng('r.vs_ppmd_but', cmp('hcc', 'ppmd', [d for d in names if d != 'ds2_apache']))
        claim('PPMd is ahead of the default configuration on DS-2, the smallest log, and on no other',
              [d for d in names if table[d]['ppmd'].size < table[d]['hcc'].size] == ['ds2_apache'])
        cmp('hcc', 'zpaq', names); cmp('hcc19', 'zpaq', names); cmp('hccxz', 'zpaq', names)
        zsize = {d: table[d]['zpaq'].size for d in names if table[d].get('zpaq')}
        gap = {d: 100.0 * (v / table[d]['hcc'].size - 1) for d, v in zsize.items()}                 # by how much zpaq's archive is larger
        ahead = {d: red(table[d]['hcc'].size, v) for d, v in zsize.items() if gap[d] >= 1}           # HCCLog, default, is smaller
        behind_z = {d: red(v, table[d]['hcc'].size) for d, v in zsize.items() if gap[d] <= -1}       # zpaq is smaller
        even = [d for d in zsize if -1 < gap[d] < 1]                                                 # a difference below one per cent
        rng('r.vs_zpaq_ahead', list(ahead.values())); put('r.zpaq_ahead_n', WORDS[len(ahead)]); put('r.zpaq_ahead_logs', listing(LABEL[d] for d in ahead))
        rng('r.zpaq_wins', list(behind_z.values())); put('r.zpaq_wins_n', WORDS[len(behind_z)]); put('r.zpaq_wins_logs', listing(LABEL[d] for d in behind_z))
        for d, v in behind_z.items():
            put('r.%s.zpaq_vs_hcc' % SHORT[d], fmt(v, 1))
        claim('zpaq is ahead of the default configuration on two logs, the largest and the smallest, and its lead is greater on the smallest',
              [d for d, _ in sorted(behind_z.items(), key=lambda x: x[1])] == ['ds5_sis_jul18', 'ds2_apache'])
        claim('zpaq is level with the default configuration on DS-1 or on no log', even in ([], ['ds1_kaggle']))
        put('r.ds2.ppmd_vs_hcc', fmt(red(table['ds2_apache']['ppmd'].size, table['ds2_apache']['hcc'].size), 1))
        weak = {d: get(d, 'hcclog3', 'zstd:3') for d in ('ds1_kaggle', 'ds3_nasa_aug95')}                # the logs of Figure 2
        for d, x in weak.items():
            put('r.%s.hcc3' % SHORT[d], fmt(x.ratio, 2))
        claim('with Zstandard at level 3 HCCLog is behind the best setting of zpaq on both logs of Figure 2', all(zsize[d] < x.size for d, x in weak.items()))
        other = [d for d in zsize if d != 'ds2_apache']
        ran_ = [d for d in other if not table[d].get('zpaq_read')]                                  # with fragments of 1 MiB
        rng('r.xz_vs_zpaq_other', [red(table[d]['hccxz'].size, zsize[d]) for d in ran_]); put('r.xz_vs_zpaq_logs', listing(LABEL[d] for d in ran_))
        zpaq_in_words(bool(even), gap['ds1_kaggle'])
        claim('the logs on which HCCLog is ahead of zpaq with its default back-end, or level with it, are those on which zpaq was run, without DS-2', set(ran_) == set(ahead) | set(even))
        claim('without the lists of the fragments the result of zpaq on DS-5 is within one per cent of that of HCCLog with xz',
              all(abs(red(zsize[d] - table[d]['zpaq_lists'], table[d]['hccxz'].size)) < 1 for d in other if d not in ran_))
        for d in other:
            if d not in ran_:
                put('r.%s.hccxz_mb' % SHORT[d], fmt(table[d]['hccxz'].size / 1e6, 1))
        claim('with its xz back-end HCCLog is ahead of zpaq on every log except DS-2', bool(other) and 'ds2_apache' in zsize and
              all(table[d]['hccxz'].size < zsize[d] for d in other) and table['ds2_apache']['hccxz'].size > zsize['ds2_apache'])
        put('r.zpaq_run_n', WORDS[len([d for d in zsize if not table[d].get('zpaq_read')])])
        rng('r.zpaq_vs_ppmd', cmp('zpaq', 'ppmd', names))
        frag_ = [(get(d, 'zpaq', '5:f10'), get(d, 'zpaq', '5')) for d in names]                 # fragments of 1 MiB against those of 64 KiB
        rng('zf.gain', [red(x.size, y.size) for x, y in frag_ if x and y])
        either = lambda d, b: next((x for k, x in A.items() if k[:2] == (d, 'zpaq') and x.n and re.match(b + r':f10(:mt\d+)?$', k[2])), None)     # with any number of threads
        block_ = {d: red(either(d, '58').size, either(d, '5').size) for d in names if either(d, '58') and either(d, '5')}      # blocks of 256 MiB against 64 MiB
        rng('zb.gain', list(block_.values()))
        if block_:
            put('zb.n', WORDS[len(block_)])
            claim('blocks of 256 MiB make the archive of zpaq smaller than blocks of 64 MiB do wherever both were run', min(block_.values()) > 0)
        claim('without the lists of its fragments the archive of zpaq on DS-5 is slightly smaller than that of HCCLog with xz',
              all(0 < red(zsize[d] - table[d]['zpaq_lists'], table[d]['hccxz'].size) < 1 for d in other if d not in ran_))
        # zpaq behind the transform: the serialized columns of HCCLog compressed with it, against the raw log compressed with it
        zrows = {n: r for _, x in js(res, 'payload_backends*.json') for n, e in x['logs'].items() for r in e['rows'] if r['backend'].startswith('zpaq')}
        behind = {n: r['payload_bytes'] for n, r in zrows.items()}
        behind = {d: next((v for n, v in behind.items() if n == FILE_OF[d]), None) for d in names}
        behind = {d: v for d, v in behind.items() if v}
        put('r.zpaq_behind_logs', listing(LABEL[d] for d in behind)); put('r.zpaq_behind_n', WORDS[len(behind)])
        rng('r.zpaq_behind', [red(v, table[d]['zpaq'].size) for d, v in behind.items()])
        rng('r.zpaq_behind_other', [red(v, table[d]['zpaq'].size) for d, v in behind.items() if d != 'ds2_apache'])
        for d, v in behind.items():
            put('r.%s.zpaq_behind' % SHORT[d], fmt(red(v, table[d]['zpaq'].size), 1)); put('r.%s.zpaq_behind_ratio' % SHORT[d], fmt(FULL_SIZE[d] / v, 1))
        rng('zp.cpu_over_hcc', [zrows[FILE_OF[d]]['payload_cpu_s'] / hcc(d)[0].comp_cpu_s for d in behind], 0, True)       # zpaq alone against all of HCCLog
        rng('zp.vs_hcc', [red(v, table[d]['hcc'].size) for d, v in behind.items()], 0); rng('zp.vs_xz', [red(v, table[d]['hccxz'].size) for d, v in behind.items()], 0)
        if not behind:
            raise KeyError('payload_backends: no result with zpaq')
        rng('zp.transform', [red(table[d]['hcc'].size, table[d]['z10'].size) for d in behind], 0)
        claim('zpaq in place of Zstandard behind the transform saves less than the transform does before Zstandard, on each of these logs',
              all(red(v, table[d]['hcc'].size) < red(table[d]['hcc'].size, table[d]['z10'].size) for d, v in behind.items()))
        claim('zpaq gives a smaller file behind the transform of HCCLog than on the raw log, on each of the four logs up to 205 MB',
              set(behind) == {'ds2_apache', 'ds_fp', 'ds3_nasa_aug95', 'ds4_nasa_jul95'} and all(v < table[d]['zpaq'].size for d, v in behind.items()))
        rng('r.vs_zstd10', cmp('hcc', 'z10', big)); cmp('hcc', 'z10', [d for d in names if d not in big])
        rng('r.vs_zstd10_all', cmp('hcc', 'z10', names))
        rng('r.vs_clp', cmp('hcc', 'clp', big)); rng('r.vs_clp_all', cmp('hcc', 'clp', names))
        rng('r.vs_lr', cmp('hcc', 'lr', big)); rng('r.vs_lr_all', cmp('hcc', 'lr', names))
        rng('r.vs_lrb', cmp('hcc', 'lrb', big)); rng('r.vs_lrb_all', cmp('hcc', 'lrb', names))
        lrbig = [d for d in big if table[d].get('lr')]
        put('r.lr_big_n', WORDS[len(lrbig)]); put('r.lr_big_logs', listing(LABEL[d] for d in lrbig)); put('r.big_n', WORDS[len(big)])
        rng('r.z19_gain', cmp('hcc19', 'hcc', names)); rng('r.xz_gain', cmp('hccxz', 'hcc', names))
        rng('r.z19_gain_big', cmp('hcc19', 'hcc', big)); rng('r.xz_gain_big', cmp('hccxz', 'hcc', big))
        cmp('hccxz', 'ppmd', names)
        put('r.big_logs', ', '.join(LABEL[d] for d in big))
        # statements of the paragraph on the ratio
        beaten = []; order_wrong = []
        for d in names:
            c = table[d]
            others = [c[k] for k in GP + ['clp', 'lr'] + [t for t, _ in NEWER] if c.get(k) and c[k].ok]
            if c.get('hcc') and any(x.size < c['hcc'].size for x in others):
                beaten.append(d)
            gp = sorted((c[k].size, k) for k in GP if c.get(k) and c[k].ok)
            if [k for _, k in gp][:2 if c.get('zpaq') else 1] != (['zpaq'] if c.get('zpaq') else []) + ['ppmd']:
                order_wrong.append('%s (%s)' % (LABEL[d], ', '.join(k for _, k in gp[:2])))
        put('r.beaten_logs', listing(LABEL[d] for d in beaten))
        claim('HCCLog with default settings gives the smallest exact archive on every log except DS-2 and DS-5 (logs where a '
              'tool that is not HCCLog is ahead: %s)' % listing(LABEL[d] for d in beaten), [d for d in beaten if d not in even] == ['ds2_apache', 'ds5_sis_jul18'])
        claim('no tool but zpaq reaches the default setting of HCCLog on DS-1',
              all(x.size > table[d]['hcc'].size for d in even for k, x in table[d].items() if k in GP + ['clp', 'lr'] and k != 'zpaq' and x and x.ok))
        claim('on DS-5 zpaq is the only tool that is ahead of HCCLog with default settings, and it is behind HCCLog with Zstandard at level 19',
              'ds5_sis_jul18' in table and [k for k in GP + ['clp'] if table['ds5_sis_jul18'][k].size < table['ds5_sis_jul18']['hcc'].size] == ['zpaq'] and
              table['ds5_sis_jul18']['hcc19'].size < table['ds5_sis_jul18']['zpaq'].size)
        claim('among the general-purpose compressors zpaq is the strongest on every log, and PPMd is the '
              'strongest of the others on every log (exceptions: %s)' % ', '.join(order_wrong), not order_wrong)
        gaps = ['%s on %s' % (k, LABEL[d]) for d in names for k in GP if not table[d].get(k) or table[d].get(k + '_read')]
        claim('each of the general-purpose compressors was run on every log, except zpaq on DS-5 (not: %s)' % ', '.join(gaps),
              gaps == ['zpaq on DS-5'])
        claim('zpaq is ahead of HCCLog in all three settings on DS-2 and behind its default setting, or level with it, on the logs other than DS-2 and DS-5',
              all((c_['zpaq'].size < min(c_[k].size for k in ('hcc', 'hcc19', 'hccxz'))) if d == 'ds2_apache' else c_['zpaq'].size > c_['hcc'].size or d in even
                  for d, c_ in table.items() if c_.get('zpaq') and d != 'ds5_sis_jul18'))
        # a model for zpaq composed by hand; an exploration, not a setting of the tables
        tok = {}
        for p in sorted(glob.glob(os.path.join(res, 'exploration', 'zpaq_tokens*.jsonl'))):
            for l in open(p):
                e = json.loads(l)
                if str(e.get('param', '')).startswith('tok') and 'out_size' in e:
                    tok[e['dataset']] = e['out_size']
                    claim('zpaq with the composed model restores %s' % LABEL[e['dataset']], bool(e.get('ok')))
        if set(tok) != {'ds2_apache', 'ds_fp', 'ds3_nasa_aug95', 'ds4_nasa_jul95'}:
            raise KeyError('zpaq with the composed model: results on %s only' % sorted(tok))
        tok = {d: tok[d] for d in names if d in tok}
        rng('zt.smaller', [red(v, zsize[d]) for d, v in tok.items()], 0)
        for key, k in (('hcc', 'hcc'), ('xz', 'hccxz')):
            win = {d: red(v, table[d][k].size) for d, v in tok.items() if v < table[d][k].size}
            lose = {d: 100.0 * (v / table[d][k].size - 1) for d, v in tok.items() if v >= table[d][k].size}
            put('zt.%s_smaller_logs' % key, listing(LABEL[d] for d in win) or 'none'); put('zt.%s_larger_logs' % key, listing(LABEL[d] for d in lose) or 'none')
            if win:
                rng('zt.%s_smaller' % key, list(win.values()), 0)
            if lose:
                rng('zt.%s_larger' % key, list(lose.values()), 0)
        for d, v in tok.items():
            put('zt.%s.smaller' % SHORT[d], fmt(red(v, zsize[d]), 0)); put('zt.%s.vs_hcc' % SHORT[d], signed(100.0 * (v / table[d]['hcc'].size - 1), 1))
            put('zt.%s.vs_xz' % SHORT[d], signed(100.0 * (v / table[d]['hccxz'].size - 1), 1)); put('zt.%s.ratio' % SHORT[d], fmt(FULL_SIZE[d] / v, 2))
        claim('with the composed model zpaq is ahead of HCCLog with its default settings on each of the four logs', N['zt.hcc_larger_logs'] == 'none')
        claim('with the composed model zpaq is still behind HCCLog with the xz back-end on every log but DS-2',
              all((v > table[d]['hccxz'].size) == (d != 'ds2_apache') for d, v in tok.items()))
        c = table.get('ds2_apache')
        if c:
            claim('on DS-2 PPMd is ahead of HCCLog with Zstandard at levels 10 and 19, and behind HCCLog with xz',
                  c['hcc'].size > c['ppmd'].size and c['hcc19'].size > c['ppmd'].size and c['hccxz'].size < c['ppmd'].size)
        bad = sorted({'%s %s=%s' % (LABEL[k[0]], k[1], k[2]) for k, x in A.items() if x.n and not x.ok
                      and k[1] not in ('logreducer',) + tuple(t for t, _ in NEWER)})
        claim('HCCLog, CLP and the general-purpose compressors restore every log byte for byte in every run (not: %s)' % bad[:6], not bad)
        claim('the archive of DS-5 was written in pieces and those of the other logs in one piece',
              chunked == (['DS-5'] if 'ds5_sis_jul18' in table else []))

    def big_ppmd():
        """The PPMd job of order 32 with the largest model that was run: 4 GiB, or what the 7-Zip of the machine accepts."""
        found = {int(m.group(1)) for k, x in A.items() if x.n and k[1] == '7z' for m in [re.match(r'ppmd:32:(\d+)$', k[2])] if m}
        return max(found or {4096})

    def mem_name(mib):
        return '%d GiB' % (mib // 1024) if mib % 1024 == 0 else '%s MiB' % fmt(mib, 0)

    BIG = big_ppmd(); PPMD = 'ppmd:32:%d' % BIG
    put('ppmd.model', mem_name(BIG))

    # ---- time and memory on DS-1
    def line(label, x):
        """One row of a table of times: ratio, time and speed in both directions, memory in both directions."""
        sd = lambda m, s: fmt(m, 1) + (' ± ' + fmt(s, 1) if s is not None else '')
        return [label, fmt(x.ratio, 2) + ('' if x.ok else '†'), cell(sd(x.comp_s, x.comp_s_sd), True), cell(fmt(x.comp_mbps, 1), True),
                cell(sd(x.decomp_s, x.decomp_s_sd), True) if x.decomp_s else '—',
                cell(fmt(x.decomp_mbps, 1 if x.decomp_mbps < 10 else 0), True) if x.decomp_s else '—',
                cell(fmt(x.comp_rss_MB, 0), True) if x.comp_rss_MB else '—', cell(fmt(x.decomp_rss_MB, 0), True) if x.decomp_rss_MB else '—']

    def ds5time():
        """The same measurements on the largest log, where HCCLog runs in pieces and every other tool on the whole file."""
        d = 'ds5_sis_jul18'; cores = env.get('cpus', 4)
        rows = []
        for label, codec, params in (
                ('gzip level 6', 'gzip', ['6']), ('bzip2 level 9', 'bzip2', ['9']), ('Brotli quality 9', 'brotli', ['9']),
                ('Zstandard level 3', 'zstd', ['3']), ('Zstandard level 10', 'zstd', ['10']),
                ('Zstandard level 19, %d threads' % cores, 'zstd', ['19T%d' % cores]),
                ('LZMA2 ultra (7-Zip), %d threads' % cores, '7z', ['lzma2:9:mt%d' % cores]),
                ('PPMd order 32, %s' % mem_name(BIG), '7z', [PPMD]),
                ('CLP, level 3 (default)', 'clp', ['3']), ('CLP, level 19', 'clp', ['19'])):
            x = next((get(d, codec, q) for q in params if get(d, codec, q)), None)
            if x:
                rows.append(line(label, x))
        for label, param in (('HCCLog, default', 'cli'), ('HCCLog, Zstandard level 19', 'zstd:19'), ('HCCLog, xz preset 6', 'xz:6')):
            x, chunked = hcc(d, param)
            if x:
                rows.append(line(label + ', 256 MiB, %d processes' % cores if chunked else label, x))
        T['ds5time'] = rows
        put('ds5.reading_note', ' The log is larger than the memory of the measurement machine, so that every run reads it from disk and the '
                                'times of the fastest tools are those of the disk.' if size_of(d) > env.get('ram_GB', 1e9) * 2 ** 30 else '', True)
        h = hcc(d)[0]; pp = get(d, '7z', PPMD)
        claim('on DS-5 HCCLog in pieces with several processes compresses faster than PPMd', bool(h and pp) and h.comp_s < pp.comp_s)

    def ds1time():
        d = 'ds1_kaggle'
        cores = env.get('cpus', 4)
        want = [('gzip level 6', 'gzip', ['6']), ('bzip2 level 9', 'bzip2', ['9']), ('xz preset 6', 'xz', ['6']),
                ('xz preset 9', 'xz', ['9']), ('xz preset 9, extreme', 'xz', ['9e']),
                ('LZMA2 ultra (7-Zip)', '7z', ['lzma2:9']),
                ('LZMA2 ultra (7-Zip), %d threads' % cores, '7z', ['lzma2:9:mt%d' % cores]),
                ('Zstandard level 3', 'zstd', ['3']), ('Zstandard level 10', 'zstd', ['10']),
                ('Zstandard level 10, %d threads' % cores, 'zstd', ['10T%d' % cores]),
                ('Zstandard level 19', 'zstd', ['19']),
                ('Zstandard level 19, window of 128 MiB', 'zstd', ['19L27']),
                ('Zstandard level 19, %d threads' % cores, 'zstd', ['19T%d' % cores]),
                ('Zstandard level 22, window of 2 GiB', 'zstd', ['22L31']),
                ('Brotli quality 9', 'brotli', ['9']), ('Brotli quality 11', 'brotli', ['11']),
                ('PPMd order 8, 256 MiB', '7z', ['ppmd:8:256']),
                ('PPMd order 32, 1 GiB', '7z', ['ppmd:32:1024']),
                ('PPMd order 32, %s' % mem_name(BIG), '7z', [PPMD]),
                ] + [
                ('zpaq method 5, blocks of %d MiB%s' % (1 << int(m.group(1) or 6), ', %s threads' % m.group(2) if m.group(2) else ''),
                 'zpaq', [q]) for m, q in sorted(((re.match(r'5(\d*):f10(?::mt(\d+))?$', k[2]), k[2]) for k in A if k[0] == d and k[1] == 'zpaq'),
                                                 key=lambda t: (int(t[0].group(1) or 6), int(t[0].group(2) or 1)) if t[0] else (0, 0)) if m] + [
                ('CLP, level 3 (default)', 'clp', ['3', 'default']), ('CLP, level 19', 'clp', ['19'])]
        rows = []
        for label, codec, params in want:
            x = next((get(d, codec, p) for p in params if get(d, codec, p)), None)
            if x:
                rows.append(line(label, x))
        x = lr(d)
        if x:
            rows.append(line('LogReducer', x))
        for label, codec, param in (('HCCLog, default', 'hcclog3', 'cli'),
                                    ('HCCLog, Zstandard level 19', 'hcclog3', 'zstd:19'), ('HCCLog, xz preset 6', 'hcclog3', 'xz:6')):
            x = get(d, codec, param)
            if x:
                rows.append(line(label, x))
        T['ds1time'] = rows
        h = get(d, 'hcclog3', 'cli'); z = get(d, 'zstd', '10')
        put('t.ds1_comp_s', fmt(h.comp_s, 1), True); put('t.ds1_decomp_s', fmt(h.decomp_s, 1), True)
        put('t.ds1_mbps', fmt(h.comp_mbps, 0), True); put('t.ds1_decomp_mbps', fmt(h.decomp_mbps, 0), True)
        put('m.ds1_gb', fmt(max(h.comp_rss_MB, h.decomp_rss_MB or 0) / 1000, 1), True)
        put('m.ds1_comp_gb', fmt(h.comp_rss_MB / 1000, 1), True); put('m.ds1_decomp_gb', fmt(h.decomp_rss_MB / 1000, 1), True)
        put('m.ds1_share', fmt(100 * h.comp_rss_MB * 1e6 / h.in_size, 0), True); put('m.ds1_decomp_share', fmt(100 * h.decomp_rss_MB * 1e6 / h.in_size, 0), True)
        if h.stages:
            put('t.parse_share_pct', fmt(100 * h.stages['parse'] / h.comp_s, 0), True)
            back = next(v for k, v in h.stages.items() if k.startswith('zstd') or k.startswith('xz'))
            put('t.backend_share_pct', fmt(100 * back / h.comp_s, 0), True)
        zt_, ht_ = get(d, 'zstd', '10T%d' % env.get('cpus', 4)), get(d, 'hcclog3', 'cli/c256/j%d' % env.get('cpus', 4))
        if zt_ and ht_:
            n_ = env.get('cpus', 4); put('t.ds1.z10mt_threads', WORDS[n_] if n_ < 11 else n_, True); put('t.ds1.z10mt_mbps', fmt(zt_.comp_mbps, 0), True)
            claim('on DS-1 Zstandard at level 10 with as many threads is faster than HCCLog in pieces with several processes, and its archive is '
                  'more than twice as large', zt_.comp_mbps > ht_.comp_mbps and zt_.size > 2 * ht_.size)
        if z:
            put('t.zstd10_mbps', fmt(z.comp_mbps, 0), True); put('t.zstd10_over_hcc', fmt(z.comp_mbps / h.comp_mbps, 1), True)
            put('r.ds1.z10_size_over_hcc', fmt(z.size / h.size, 1))
        others = [(k, x) for k, x in A.items() if k[0] == d and x.n and k[1] != 'hcclog3' and x.comp_s]
        faster = [(k, x) for k, x in others if x.comp_s < h.comp_s]
        put('t.faster_max_ratio', fmt(math.ceil(max(x.ratio for k, x in faster)), 0) if faster else '?', True)
        put('t.faster_list', ', '.join(sorted({k[1] for k, x in faster})))
        claim('on DS-1 no configuration of another tool reaches the ratio of HCCLog with default settings, or only zpaq with blocks of 256 MiB does',
              all(x.ratio < h.ratio or k[1] == 'zpaq' and k[2].startswith('58') for k, x in others))
        claim('on DS-1 every configuration faster than HCCLog has less than half its ratio... or at least a lower one',
              all(x.ratio < h.ratio for k, x in faster))
        nasa = [hcc(q)[0] for q in ('ds3_nasa_aug95', 'ds4_nasa_jul95') if hcc(q)[0]]
        if nasa:
            rng('t.nasa_mbps', [x.comp_mbps for x in nasa], 0, True)
            rng('m.nasa_comp_share', [100 * x.comp_rss_MB * 1e6 / x.in_size for x in nasa], 0, True)
            rng('m.nasa_decomp_share', [100 * x.decomp_rss_MB * 1e6 / x.in_size for x in nasa], 0, True)
            claim('in relation to the size of the log HCCLog needs more memory on the NASA logs than on DS-1, in both directions',
                  all(x.comp_rss_MB / x.in_size > h.comp_rss_MB / h.in_size and x.decomp_rss_MB / x.in_size > h.decomp_rss_MB / h.in_size for x in nasa))
            claim('HCCLog compresses the NASA logs, whose lines are short, more slowly than DS-1', all(x.comp_mbps < h.comp_mbps for x in nasa))
        d3 = 'ds3_nasa_aug95'; h3 = get(d3, 'hcclog3', 'cli')
        if h3:
            claim('on DS-3 no configuration of another tool reaches the ratio of HCCLog with default settings',
                  all(x.ratio < h3.ratio for k, x in A.items() if k[0] == d3 and x.n and k[1] != 'hcclog3'))
        x = get(d, 'hcclog3', 'xz:6')
        if x:
            put('t.xz_slowdown', fmt(x.comp_s / h.comp_s, 1), True)
        x = get(d, 'hcclog3', 'zstd:19')
        if x:
            put('t.z19_slowdown', fmt(x.comp_s / h.comp_s, 1), True)
        zq = [k for k, x in A.items() if k[0] == d and k[1] == 'zpaq' and x.n]
        if zq:
            k = max(zq, key=lambda k: A[k].ratio); x = A[k]                 # the strongest setting that was run
            mem = {}                                                                 # (MiB of a block, threads) -> peak memory
            for q in zq:
                c_ = 1 << int(re.match(r'5(\d*)', q[2]).group(1) or 6), int((re.search(r':mt(\d+)', q[2]) or [0, 1])[1])
                mem[c_] = max(mem.get(c_, 0), A[q].comp_rss_MB, A[q].decomp_rss_MB)
            conf = sorted(mem); several = [(b_, n_) for b_, n_ in conf if n_ > 1]
            put('t.ds1.zpaq_conf', listing('with %s thread%s on blocks of %d MiB, which takes %s GB%s' % (
                WORDS[n_], '' if n_ == 1 else 's', b_, ('{?%s?}' if PROV else '%s') % fmt(mem[b_, n_] / 1000, 1),
                '' if n_ == 1 else ' because version 7.15 then compresses up to %s blocks at the same time' % WORDS[2 * n_ - 1])
                for b_, n_ in conf).replace(' and with', ', and with'))
            put('t.ds1.zpaq_mt_note', '; '.join('zpaq with blocks of %d MiB ran on DS-1 with %s threads and is drawn there at its processor time' % (b_, WORDS[n_])
                                                for b_, n_ in several) or 'every point is a run with one thread')
            put('t.ds1.zpaq_comp_cpu_h', fmt(x.comp_cpu_s / 3600, 1), True); put('t.ds1.zpaq_decomp_cpu_h', fmt(x.decomp_cpu_s / 3600, 1), True)
            put('t.ds1.zpaq_cpu_mbps', fmt(x.in_size / 1e6 / x.comp_cpu_s, 1), True)
            put('t.ds1.zpaq_block_mib', 1 << int(re.match(r'5(\d*)', k[2]).group(1) or 6))
            about = lambda v: fmt(round(v / 10) * 10, 0)                             # one long run each: no exact factors
            put('t.ds1.zpaq_comp_cpu_over_hcc', about(x.comp_cpu_s / h.comp_cpu_s), True)
            put('t.ds1.zpaq_decomp_cpu_over_hcc', about(x.decomp_cpu_s / h.decomp_cpu_s), True)
            z2, h2 = min((x_ for k_, x_ in A.items() if k_[0] == 'ds2_apache' and k_[1] == 'zpaq' and x_.n), key=lambda x_: x_.size), hcc('ds2_apache')[0]
            put('t.ds2.zpaq_comp_cpu_over_hcc', about(z2.comp_cpu_s / h2.comp_cpu_s), True)       # its smallest archive of DS-2
            claim('zpaq needs more processor time than any other compressor on DS-1, in both directions, and more than twenty '
                  'times that of HCCLog', x.comp_cpu_s > 20 * h.comp_cpu_s and x.decomp_cpu_s > 20 * h.decomp_cpu_s and
                  all(x.comp_cpu_s > y.comp_cpu_s and x.decomp_cpu_s > y.decomp_cpu_s for q, y in A.items()
                      if q[0] == d and q[1] != 'zpaq' and y.n and y.comp_cpu_s and y.decomp_cpu_s))
        for key, codec, params in (('ppmd', '7z', [PPMD]), ('clp', 'clp', ['3', 'default']), ('z19', 'zstd', ['19']),
                                   ('z10', 'zstd', ['10']), ('xz6', 'xz', ['6'])):
            x = next((get(d, codec, p) for p in params if get(d, codec, p)), None)
            if x and ('t.ds1.%s_comp_s' % key) not in N:
                put('t.ds1.%s_comp_s' % key, fmt(x.comp_s, 1), True); put('t.ds1.%s_decomp_s' % key, fmt(x.decomp_s, 1), True)
                put('t.ds1.%s_comp_over_hcc' % key, fmt(x.comp_s / h.comp_s, 1), True)
                put('t.ds1.%s_decomp_over_hcc' % key, fmt(x.decomp_s / h.decomp_s, 1), True)
                put('t.ds1.hcc_comp_over_%s' % key, fmt(h.comp_s / x.comp_s, 1), True)
                put('t.ds1.hcc_decomp_over_%s' % key, fmt(h.decomp_s / x.decomp_s, 1), True)
                put('m.ds1.%s_mb' % key, fmt(x.comp_rss_MB, 0), True)
                if x.decomp_cpu_s is not None:
                    put('t.ds1.%s_decomp_cpu_s' % key, fmt(x.decomp_cpu_s, 1), True); put('t.ds1.%s_comp_cpu_s' % key, fmt(x.comp_cpu_s, 1), True)
        x = lr(d)
        if x:
            put('t.ds1.lr_comp_s', fmt(x.comp_s, 0), True); put('t.ds1.lr_comp_over_hcc', fmt(x.comp_s / h.comp_s, 1), True)
        slower = [N.get('t.ds1.%s_comp_over_hcc' % k) for k in ('z19', 'xz6', 'ppmd')]
        claim('on DS-1 Zstandard at level 19, xz at preset 6 and PPMd of order 32 all take longer to compress than HCCLog',
              all(v and float(v.lstrip('~').replace(',', '')) > 1 for v in slower))
        put('t.ds1_decomp_cpu_s', fmt(h.decomp_cpu_s, 1), True)
        pp_ = get(d, '7z', PPMD)
        claim('the restoration of DS-1 by PPMd takes at least half as long as its compression, and more processor time than '
              'that of any other general-purpose compressor except zpaq',
              pp_ is not None and pp_.decomp_s > 0.5 * pp_.comp_s and
              all(pp_.decomp_cpu_s >= x.decomp_cpu_s for k, x in A.items()
                  if k[0] == d and x.n and x.decomp_cpu_s and k[1] in ('gzip', 'bzip2', 'xz', 'zstd', 'brotli', '7z')))
        dec = [get(d, 'zstd', '10'), get(d, 'xz', '6'), h, get(d, '7z', PPMD)]
        claim('restoration of DS-1 in processor time: Zstandard needs less than xz, xz less than HCCLog, HCCLog less than PPMd',
              all(x is not None for x in dec) and all(a_.decomp_cpu_s < b_.decomp_cpu_s for a_, b_ in zip(dec, dec[1:])))
        if all(x is not None for x in dec):
            z_, x_, h_, p_ = dec
            walls = [z_.decomp_s, x_.decomp_s, h_.decomp_s]
            if max(walls) < 2 * min(walls) and h_.decomp_cpu_s > 3 * z_.decomp_cpu_s:
                put('t.restore_wall_sentence', ' In wall-clock time the first three do not differ by much on the measurement machine (%s s, %s s, and %s s), '
                                               'because writing the restored file of %s GB to its disk takes longer than decoding it; PPMd needs %s s.' % (
                                                   fmt(z_.decomp_s, 1), fmt(x_.decomp_s, 1), fmt(h_.decomp_s, 1), fmt(h_.in_size / 1e9, 1), fmt(p_.decomp_s, 1)), True)
            else:
                put('t.restore_wall_sentence', ' In wall-clock time Zstandard, xz, HCCLog, and PPMd need %s s, %s s, %s s, and %s s.' % (
                    fmt(z_.decomp_s, 1), fmt(x_.decomp_s, 1), fmt(h_.decomp_s, 1), fmt(p_.decomp_s, 1)), True)

    def slow_settings():
        """The three slowest settings: where they were run, what they gain there, and what they would cost on DS-1."""
        pairs = (('zstd', ('19',), ('22L31', '22')), ('xz', ('9',), ('9e',)), ('brotli', ('9',), ('11',)))
        gains = []; mbps = {}; ran = set()
        for d in names:
            for c, los, his in pairs:
                a = next((get(d, c, q) for q in los if get(d, c, q)), None)
                b = next((get(d, c, q) for q in his if get(d, c, q)), None)
                if b:
                    ran.add(d); mbps.setdefault(d, []).append(b.comp_mbps)
                if a and b:
                    gains.append(red(b.size, a.size))
        rng('r.slow_gain', gains)
        put('t.slow_logs', ', '.join(LABEL[d] for d in names if d in ran))
        put('t.slow_on_ds1', 'yes' if 'ds1_kaggle' in ran else 'no')
        ref = max(ran, key=size_of)                                   # the largest log on which they were run
        put('t.slow_ref_log', LABEL[ref])
        rng('t.slow_mbps', mbps[ref], 1, True)
        rng('t.slow_h', [size_of('ds1_kaggle') / 1e6 / v / 3600 for v in mbps[ref]], 1, True)
        big_ = {d: ([x.ratio for k, x in A.items() if k[0] == d and k[1] in ('zstd', 'xz', 'brotli') and x.n], get(d, '7z', PPMD)) for d in ('ds1_kaggle', 'ds5_sis_jul18')}
        claim('a gain as large as the largest of the three slowest settings would leave Zstandard, xz, and Brotli behind PPMd on DS-1 and DS-5',
              all(max(v) / (1 - max(gains) / 100) < p_.ratio for v, p_ in big_.values()))
        claim('the three slowest settings were run on DS-2, DS-3, DS-4 and FP only',
              ran == {'ds2_apache', 'ds3_nasa_aug95', 'ds4_nasa_jul95', 'ds_fp'})

    # ---- comparison on FP with the published results of the earlier transforms
    PUBLISHED_FP = {     # bits per character on FP as printed in the cited articles, column FP
        # Grabowski and Deorowicz 2007, Table 1: the unmodified file, "our, v1" (fields separate), "our, v2" (two pairs merged)
        'raw':    {'gzip': 0.564, 'bzip2': 0.281, 'lzma': 0.360, 'ppmd6': 0.254, 'ppmd16': 0.226},
        'sep':    {'gzip': 0.164, 'bzip2': 0.150, 'lzma': 0.155, 'ppmd6': 0.147, 'ppmd16': 0.145},
        'merged': {'gzip': 0.144, 'bzip2': 0.115, 'lzma': 0.129, 'ppmd6': 0.115, 'ppmd16': 0.110},
        # Deorowicz and Grabowski 2008, rows "current + ...": Table 2 of the conference paper and of the journal version
        'dg2008': {'gzip': 0.162, 'bzip2': 0.150, 'lzma': 0.154, 'ppmd6': 0.149, 'ppmd16': 0.150},
        'dg2008ijc': {'gzip': 0.157, 'bzip2': 0.147, 'lzma': 0.150, 'ppmd6': 0.146, 'ppmd16': 0.146},
        # the transform of Skibinski and Swacha as measured there, rows "LP5 + ..."
        'lp5': {'gzip': 0.333, 'bzip2': 0.244, 'lzma': 0.252, 'ppmd6': 0.210, 'ppmd16': 0.204},
    }

    def fp():
        j = next(e for _, x in js(res, 'payload_backends*.json') for n, e in x['logs'].items()
                 if 'fp' in n.lower() and any(r['backend'] == 'gzip -6' for r in e['rows']))
        b = {r['backend']: r for r in j['rows']}
        ours = [('gzip', 'gzip', 'gzip -6'), ('bzip2', 'bzip2', 'bzip2 -9'), ('LZMA', 'lzma', 'xz -6'),
                ('PPMd, order 6', 'ppmd6', 'PPMd order 6'), ('PPMd, order 16', 'ppmd16', 'PPMd order 16')]
        P = PUBLISHED_FP
        f3 = lambda v: '%.3f' % v if v is not None else '—'
        rows = []; vs_sep = []
        for label, key, name in ours:
            r = b[name]
            rows.append([label, f3(r['raw_bpc']), f3(P['sep'].get(key)), f3(P['merged'].get(key)), f3(P['dg2008ijc'].get(key)), f3(r['payload_bpc'])])
            put('fp.hcc_%s' % key, f3(r['payload_bpc'])); put('fp.raw_%s' % key, f3(r['raw_bpc']))
            for other in ('sep', 'dg2008', 'dg2008ijc'):
                if key in P[other]:
                    vs_sep.append(red(r['payload_bpc'], P[other][key]))
            if key in P['merged']:
                put('fp.vs_merged_%s' % key, fmt(abs(red(r['payload_bpc'], P['merged'][key])), 1))
                put('fp.vs_merged_%s_sign' % key, 'smaller' if r['payload_bpc'] < P['merged'][key] else 'larger')
        T['fp'] = rows
        put('fp.lp5_values', listing('%.3f' % P['lp5'][key] for _, key, _ in ours))
        rng('fp.lp5_over_hcc', [P['lp5'][key] / b[name]['payload_bpc'] for _, key, name in ours], 1)
        rng('fp.vs_sep', vs_sep, 0)
        claim('the HCCLog payload of FP is smaller than the transform with separate fields and than both versions of its successor '
              'under every back-end', min(vs_sep) > 0 and len(vs_sep) == 15)
        conf = [P['dg2008'][k] - P['dg2008ijc'][k] for k in P['dg2008']]
        put('fp.conf_delta_min', '%.3f' % min(conf)); put('fp.conf_delta_max', '%.3f' % max(conf))
        claim('the figures of the conference version of the successor are higher than those of the journal version', min(conf) > 0)
        weak = [N['fp.vs_merged_gzip'], N['fp.vs_merged_bzip2']]
        put('fp.merged_weak', '%s%% larger under both gzip and bzip2' % weak[0] if weak[0] == weak[1] else
            '%s%% and %s%% larger under gzip and bzip2' % tuple(weak))
        claim('against the merged variant: smaller under LZMA and PPMd, larger under gzip and bzip2',
              [N['fp.vs_merged_%s_sign' % k] for k in ('gzip', 'bzip2', 'lzma', 'ppmd6', 'ppmd16')]
              == ['larger', 'larger', 'smaller', 'smaller', 'smaller'])
        claim('our gzip, bzip2 and PPMd of orders 6 and 16 on the unmodified FP agree with the published figures within 0.002 bpc',
              all(abs(b[n]['raw_bpc'] - P['raw'][k]) <= 0.002 for k, n in (('gzip', 'gzip -6'), ('bzip2', 'bzip2 -9'),
                                                                         ('ppmd6', 'PPMd order 6'), ('ppmd16', 'PPMd order 16'))))
        claim('our LZMA back-end is stronger on the unmodified FP than the published one', b['xz -6']['raw_bpc'] < P['raw']['lzma'] - 0.01)
        put('fp.lzma_raw_gain', fmt(red(b['xz -6']['raw_bpc'], P['raw']['lzma']), 0))
        for k, v in P['raw'].items():
            put('fp.pub_raw_%s' % k, '%.3f' % v)
        put('fp.pub_best', '%.3f' % min(P['merged'].values()))
        z = next((r for _, x in js(res, 'payload_backends*.json') for n, e in x['logs'].items() if n == FILE_OF['ds_fp'] for r in e['rows'] if r['backend'].startswith('zpaq')), None)
        alone = [8.0 / x.ratio for k, x in A.items() if k[0] == 'ds_fp' and k[1] == 'zpaq' and x.n]
        if z and alone:
            put('fp.hcc_zpaq', f3(z['payload_bpc']))
            claim('on FP zpaq is stronger than every back-end used in the cited articles, on the unmodified log and behind the transform', min(alone) < min(P['raw'].values())
                  and z['payload_bpc'] < min(r['payload_bpc'] for r in j['rows']))
            claim('under zpaq the payload of FP is smaller than the output of PAQ8PX for the unmodified log (257,193 bytes, 0.100 bpc, in the list of the '
                  'Maximum Compression benchmark, [@ds_fp])', z['payload_bpc'] < 0.0995)
        claim('no archive that HCCLog itself writes for FP is as small as the best published result of a web-log transform on it, but its payload under PPMd is',
              all(8.0 / x.ratio > min(P['merged'].values()) for k, x in A.items() if k[0] == 'ds_fp' and k[1] == 'hcclog3' and x.n) and
              max(b['PPMd order 6']['payload_bpc'], b['PPMd order 16']['payload_bpc']) < min(P['merged'].values()))
        put('fp.hcc_zstd10', f3(b['zstd -10']['payload_bpc'])); put('fp.hcc_zstd19', f3(b['zstd -19']['payload_bpc'])); put('fp.hcc_xz', f3(b['xz -6']['payload_bpc']))
        h, _ = hcc('ds_fp')
        if h:
            put('fp.archive_bpc', '%.3f' % (8.0 * h.size / h.in_size))
        # the measured file is the copy of the Cowic repository; the benchmark's own file differs in a few bytes
        o = next((x for _, x in js(res, 'fp_original.json')), None)
        if o is None:
            MISSING.append('fp_original.json (the original FP against the copy that was measured)')
        else:
            put('fp.copy_diff_bytes', str(o['differing_bytes'])); put('fp.copy_diff_lines', str(o['differing_lines']))
            d = [abs(v['original'] - v['copy']) for v in o['archive_bytes'].values()]
            pc = [100.0 * abs(v['original'] - v['copy']) / v['copy'] for v in o['archive_bytes'].values()]
            put('fp.orig_delta_bytes_max', str(max(d))); put('fp.orig_delta_pct_bound', '%.2f' % (math.ceil(max(pc) * 100) / 100.0))
            claim('the copy of FP that was measured has the size of the original, and HCCLog restores the original exactly',
                  o['original']['bytes'] == o['copy']['bytes'] == size_of('ds_fp') and o.get('restored_exactly') is True)
            if h:
                claim('the archive of the copy of FP in fp_original.json is the one of the campaign',
                      o['archive_bytes']['default']['copy'] == h.size)

    # ---- prediction against field merging
    MERGE_ROWS = [  # fields, how they are stored, variant of merge_probe.py, its name on a log without a user agent
        ('Request, size', 'merged pair, strings', 'size: merged, strings', 'size: merged, strings'),
        ('Request, size', 'merged pair, references', 'size: merged, references', 'size: merged, references'),
        ('Request, size', 'size predicted from the request', 'size: predicted, request only', 'size: predicted, request only'),
        ('Request, status, size', 'merged, strings', 'size: merged with the status, strings', 'size: merged with the status, strings'),
        ('Request, status, size', 'merged, references', 'size: merged with the status, references', 'size: merged with the status, references'),
        ('Request, status, size', 'size predicted from both', 'size: predicted', 'size: predicted'),
        ('Host, user agent', 'merged pair, strings', 'agent: merged, strings', None),
        ('Host, user agent', 'merged pair, references', 'agent: merged, references', None),
        ('Host, user agent', 'agent predicted from the host', 'agent: predicted', None),
        ('Host, user agent, referrer', 'merged, strings', 'agent and referrer: merged, strings', None),
        ('Host, user agent, referrer', 'merged, references', 'agent and referrer: merged, references', None),
        ('Host, user agent, referrer', 'both predicted from the host', 'agent and referrer: predicted', None),
        ('All', 'the two pairs merged, strings', 'both merged, strings', 'size: merged, strings'),
        ('All', 'the two pairs merged, references', 'both merged, references', 'size: merged, references'),
        ('All', 'strongest merging', 'best merging', 'best merging'),
        ('All', '**predicted (HCCLog)**', 'default', 'default'),
        ('All', 'predicted, implied flags left out', 'default, implied flags left out', 'default, implied flags left out'),
        ('All', 'size merged, others predicted', 'default, size merged', 'default, size merged'),
    ]

    def merge():
        logs = {}
        for _, j in js(res, 'merge_probe*.json'):
            for n, e in j['logs'].items():
                logs[n] = e
        byfile = {n: d for d, n in FILE_OF.items()}
        V = {}; made_of = {}; shuffled = {}
        put('mg.prefix_note', '')
        for d, label, *_ in DATASETS:
            e = next((v for n, v in logs.items() if byfile.get(n) == d), None)
            if not e:
                raise KeyError('merge_probe: no result for ' + label)
            if e['in_size'] < FULL_SIZE[d]:                        # the experiment was made on the beginning of the log
                put('mg.prefix_note', ' For %s the first %.1f GB of the log were used (asterisk), because the experiment '
                                      'keeps the columns of the whole input in memory.' % (label, e['in_size'] / 1e9))
            V[d] = {r['variant']: r['bytes'] for r in e['rows']}
            made_of[d] = {r['variant']: r['made_of'] for r in e['rows'] if 'made_of' in r}
            if e.get('orders'):
                shuffled[d] = e['orders']['bytes']; put('mg.orders_n', e['orders']['n'])
        order = [d[0] for d in DATASETS]
        clf = [d[0] for d in DATASETS if d[5] == 'S0']            # the Common Log Format has no user agent and no referrer
        comb = [d for d in order if d not in clf]
        three = [d for d in comb if d != 'ds2_apache']            # the three larger logs that record a referrer
        name = lambda row, d: row[3] if d in clf else row[2]
        larger = lambda x, y: 100.0 * (x - y) / y                  # by how many per cent x is larger than y
        T['merge'] = [['None', 'independent columns (bytes)'] + [fmt(V[d]['independent'], 0) for d in order]] + [
            [r[0], r[1]] + [signed(larger(V[d][name(r, d)], V[d]['independent'])) if name(r, d) else '—' for d in order] for r in MERGE_ROWS]
        best = lambda d, *names: min(V[d][n] for n in names)
        TWO = ('merged, strings', 'merged, references')
        KEY = ('merged with the status, strings', 'merged with the status, references')
        pairs = {d: best(d, *[('size: ' if d in clf else 'both ') + w for w in TWO]) for d in order}           # the pairs of 2007
        dflt = {d: V[d]['default'] for d in order}; strong = {d: V[d]['best merging'] for d in order}
        ind = {d: V[d]['independent'] for d in order}; hybrid = {d: V[d]['default, size merged'] for d in order}
        implied = {d: V[d]['default, implied flags left out'] for d in order}
        rng('mg.pairs_gain', [red(pairs[d], ind[d]) for d in order], 0)
        rng('mg.strong_gain', [red(strong[d], ind[d]) for d in order], 0)
        rng('mg.default_gain', [red(dflt[d], ind[d]) for d in order], 0)

        def two_sides(key, a_, b_, over):
            """Where a_ (prediction) is larger than b_ (merging) and by how much, and where it is smaller."""
            x = {d: larger(a_[d], b_[d]) for d in over}
            up = [d for d in over if x[d] > 0]; down = [d for d in over if x[d] <= 0]
            put(key + '_larger_logs', listing(LABEL[d] for d in up)); put(key + '_smaller_logs', listing(LABEL[d] for d in down))
            put(key + '_larger_n', WORDS[len(up)]); put(key + '_smaller_n', WORDS[len(down)])
            put(key + '_larger_where', listing(LABEL[d] for d in up) if down else 'every log')
            put(key + '_smaller_where', listing(LABEL[d] for d in down) if up else 'every log')
            for word, some in (('larger', up), ('smaller', down)):
                v = [abs(red(a_[d], b_[d])) if word == 'smaller' else x[d] for d in some]
                lo, hi = (fmt(min(v), 1), fmt(max(v), 1)) if v else ('?', '?')
                put('%s_%s_min' % (key, word), lo); put('%s_%s_max' % (key, word), hi)
                put('%s_%s_span' % (key, word), '%s%%' % lo if lo == hi else '%s%% to %s%%' % (lo, hi))
            return x

        def span(key):
            """Both sides of a comparison in one phrase: 'between 0.4% smaller and 3.4% larger', '1.0% to 1.5% larger'."""
            side = {w: [N['%s_%s_%s' % (key, w, k)] for k in ('min', 'max')] for w in ('smaller', 'larger')}
            has_ = {w: N['%s_%s_logs' % (key, w)] != '' for w in side}
            put(key + '_span', 'between %s%% smaller and %s%% larger' % (side['smaller'][1], side['larger'][1]) if all(has_.values()) else
                next('%s%% %s' % (lo if lo == hi else '%s%% to %s' % (lo, hi), w) for w, (lo, hi) in side.items() if has_[w]))

        def exception(key, side):
            """The logs on the other side, as the end of a sentence: nothing, or ' and 1.4% smaller on DS-1'."""
            lo, hi, on = (N['%s_%s_%s' % (key, side, k)] for k in ('min', 'max', 'logs'))
            put(key + '_exception', ' and %s%% %s on %s' % (lo if lo == hi else '%s%% to %s' % (lo, hi), side, on) if on else '')

        two_sides('mg.pairs', dflt, pairs, order)
        claim('on the three larger logs that record a referrer the default configuration gives a smaller archive than merging the two '
              'pairs, in either form', all(dflt[d] < pairs[d] for d in three))
        claim('on DS-2 and the two NASA logs it does not', all(dflt[d] > pairs[d] for d in order if d not in three))
        put('mg.pairs_nasa_max', fmt(max(larger(dflt[d], pairs[d]) for d in clf), 1)); put('mg.pairs_ds2', fmt(larger(dflt['ds2_apache'], pairs['ds2_apache']), 1))
        two_sides('mg.noref', {d: V[d]['both predicted'] for d in three}, pairs, three); span('mg.noref')
        claim('the lead over the merged pairs on the three larger logs with a referrer comes from the referrer predictor: without it less '
              'than one per cent of it is left', all(red(V[d]['both predicted'], pairs[d]) < 1 for d in three))
        size = lambda how: {d: V[d]['size: ' + how] for d in order}
        same = {}
        same['request'] = two_sides('mg.req', size('predicted, request only'), {d: best(d, *['size: ' + w for w in TWO]) for d in order}, order)
        same['with status'] = two_sides('mg.full', size('predicted'), {d: best(d, *['size: ' + w for w in KEY]) for d in order}, order)
        exception('mg.req', 'smaller'); exception('mg.full', 'smaller')
        host = lambda how: {d: V[d][how] for d in comb}
        same['agent'] = two_sides('mg.agent', host('agent: predicted'), {d: best(d, *['agent: ' + w for w in TWO]) for d in comb}, comb)
        text = ([larger(V[d]['size: predicted, request only'], V[d]['size: merged, strings']) for d in order] +             # against the
                [larger(V[d]['size: predicted'], V[d]['size: merged with the status, strings']) for d in order] +      # published form
                [larger(V[d]['agent: predicted'], V[d]['agent: merged, strings']) for d in comb])
        put('mg.str_behind', WORDS[sum(x > 0 for x in text)]); put('mg.str_cases', WORDS[len(text)])
        put('mg.str_ahead_n', WORDS[sum(x <= 0 for x in text)])
        cases = [('size', d) for d in order] + [('size', d) for d in order] + [('agent', d) for d in comb]
        claim('against merged strings prediction is ahead in all three comparisons on DS-1 and for the user agent on DS-2 and FP',
              sorted(c for c, x in zip(cases, text) if x <= 0) == sorted([('size', 'ds1_kaggle')] * 2 + [('agent', d) for d in three + ['ds2_apache'] if d != 'ds5_sis_jul18']))
        rng('mg.str_ahead', [-x for x in text if x <= 0]); rng('mg.str_behind_pct', [x for x in text if x > 0])
        triple = {d: best(d, *['agent and referrer: ' + w for w in TWO]) for d in comb}
        same['agent and referrer'] = two_sides('mg.aref', host('agent and referrer: predicted'), triple, comb)
        two_sides('mg.strong', dflt, strong, order)
        claim('the strongest merging gives the smaller archive on most logs', sum(dflt[d] > strong[d] for d in order) >= 4)
        put('mg.strong_save_max', fmt(max(red(strong[d], dflt[d]) for d in order), 1))
        rng('mg.strong_save', [red(strong[d], dflt[d]) for d in order if strong[d] < dflt[d]]); put('mg.strong_save_n', WORDS[sum(strong[d] < dflt[d] for d in order)])
        one = [x for k in ('request', 'with status', 'agent') for x in same[k].values()]          # one dependent field, same information
        behind = sum(x > 0 for x in one); every = behind == len(one)
        put('mg.one_cases', WORDS[len(one)]); put('mg.one_behind', WORDS[behind])
        put('mg.one_behind_of', 'all of them' if every else '%s of them' % WORDS[behind])
        claim('for a single dependent field the column merged with references gives a smaller archive than prediction on every log', every)
        put('mg.one_behind_cases', 'all %s' % WORDS[len(one)] if every else '%s of %s' % (WORDS[behind], WORDS[len(one)]))
        put('mg.one_where', 'on every log' if every else 'on most logs')
        put('mg.one_behind_max', fmt(max(one), 1))
        used = [x for k in ('with status', 'agent') for x in same[k].values()]                    # with the keys that HCCLog uses
        put('mg.used_cases', WORDS[len(used)]); put('mg.used_behind', WORDS[sum(x > 0 for x in used)])
        rng('mg.used_behind', [x for x in used if x > 0]); rng('mg.one_behind_pct', [x for x in one if x > 0])
        claim('for one dependent field merging gives the smaller archive in most of the comparisons', sum(x > 0 for x in one) > 0.75 * len(one))
        # the referrer: merging it as well, against merging the host and the agent only and against independent columns
        agent2 = {d: best(d, *['agent: ' + w for w in TWO]) for d in comb}
        two_sides('mg.refmerge', triple, agent2, comb)
        two_sides('mg.refmerge_ind', triple, {d: ind[d] for d in comb}, comb)
        two_sides('mg.hostbest', host('agent and referrer: predicted'), {d: min(triple[d], agent2[d]) for d in comb}, comb)
        lossy = [d for d in comb if triple[d] > ind[d]]; close = [d for d in comb if triple[d] < agent2[d]]
        claim('merging the user agent and the referrer with the host makes the archive larger than independent columns do on DS-2 and FP, '
              'and there prediction gives a much smaller archive; on the two large logs merging the referrer pays off and both mechanisms '
              'are within 1.5% of each other', lossy == ['ds2_apache', 'ds_fp'] and close == ['ds1_kaggle', 'ds5_sis_jul18'] and
              all(same['agent and referrer'][d] < -3 for d in lossy) and all(abs(same['agent and referrer'][d]) < 1.5 for d in close))
        rng('mg.aref_lost', [-same['agent and referrer'][d] for d in lossy])
        put('mg.aref_lost_each', ' and '.join('%s%% (%s)' % (fmt(-same['agent and referrer'][d], 1), LABEL[d]) for d in lossy))
        v = [same['agent and referrer'][d] for d in close]
        if len({x > 0 for x in v}) == 1:                                        # the same direction on both logs
            lo, hi = (fmt(f(abs(x) for x in v), 1) for f in (min, max))
            put('mg.aref_close_span', '%s%% %s on both' % (lo if lo == hi else '%s%% to %s' % (lo, hi), 'larger' if v[0] > 0 else 'smaller'))
        else:
            put('mg.aref_close_span', listing('%s%% %s on %s' % (fmt(abs(x), 1), 'larger' if x > 0 else 'smaller', LABEL[d]) for x, d in zip(v, close)))
        claim('the predicted user agent is behind the merged one on every log that records it', all(x > 0 for x in same['agent'].values()))
        claim('where merging the referrer does not pay off it is best to merge the host with the user agent only', not N['mg.refmerge_larger_logs'] or
              set(N['mg.refmerge_ind_larger_logs'].replace(' and', ',').split(', ')) <= set(N['mg.refmerge_larger_logs'].replace(' and', ',').split(', ')))
        claim('the predicted user agent and referrer never make the archive larger than independent columns do',
              all(V[d]['agent and referrer: predicted'] < ind[d] for d in comb))
        withref = [d for d in comb if any('referrer' in m for m in made_of[d]['best merging'])]
        put('mg.strong_with_ref', listing(LABEL[d] for d in withref))
        claim('the strongest merging includes the referrer exactly where merging it helps', withref == [d for d in comb if triple[d] < agent2[d]])
        claim('the references are the smaller form of the merged size and of the merged host on every log',
              all('references' in m for d in order for m in made_of[d]['best merging']))
        # what the status in the key and the referrer as a third target bring
        rng('mg.status_key', [red(V[d]['size: predicted'], V[d]['size: predicted, request only']) for d in order])
        claim('the status in the key of the size reduces the archive on every log',
              all(V[d]['size: predicted'] < V[d]['size: predicted, request only'] for d in order))
        ref = {d: red(dflt[d], V[d]['both predicted']) for d in comb}
        gain = {d: v for d, v in ref.items() if v > 0.05}; loss = {d: v for d, v in ref.items() if v < -0.05}
        put('mg.ref_gain_logs', listing(LABEL[d] for d in gain)); rng('mg.ref_gain', list(gain.values()))
        put('mg.ref_loss_logs', listing(LABEL[d] for d in loss)); rng('mg.ref_loss', [-v for v in loss.values()])
        claim('the referrer predictor helps on the three larger logs that record the field and costs a little on DS-2 only',
              set(gain) == set(three) and set(loss) == {'ds2_apache'})
        # the flags that carry no information
        rng('mg.implied', [red(implied[d], dflt[d]) for d in order])
        two_sides('mg.implied_pairs', implied, pairs, order); two_sides('mg.implied_strong', implied, strong, order)
        # the mixture of both mechanisms
        two_sides('mg.hybrid', hybrid, dflt, order); exception('mg.hybrid', 'larger')
        claim('the smallest merged form of the size is the same on every log, with the status and by reference, and with it the archive is smaller than '
              'that of the default configuration on every log', all(hybrid[d] < dflt[d] for d in order) and
              {made_of[d]['default, size merged'][0] for d in order} == {'size: merged with the status, references'})
        # the same experiment with xz in place of Zstandard
        x_ = {byfile[n]: {r['variant']: r['bytes'] for r in e['rows']} for _, j in js(res, 'exploration/merge_probe_xz*.json') for n, e in j['logs'].items()}
        if not x_:
            raise KeyError('merge_backends: no result with xz')
        xs = [d for d in order if d in x_]; XZ = lambda name: {d: x_[d][name] for d in xs}
        put('mx.n', WORDS[len(xs)]); put('mx.logs', listing(LABEL[d] for d in xs))
        claim('merging was compared with prediction under xz on the four logs up to 205 MB', set(xs) == {'ds2_apache', 'ds_fp', 'ds3_nasa_aug95', 'ds4_nasa_jul95'})
        two_sides('mx.strong', XZ('default'), XZ('best merging'), xs); two_sides('mx.hybrid', XZ('default, size merged'), XZ('default'), xs)
        claim('with xz the default configuration is ahead of the strongest merging on FP and behind it on the three others, as with Zstandard',
              N['mx.strong_smaller_logs'] == 'FP' == N['mg.strong_smaller_logs'] and all(x_[d]['default, size merged'] < x_[d]['default'] for d in xs))
        cx = [d for d in xs if d in comb]
        claim('with xz, too, adding the referrer to the merged column of the host and the user agent makes the archive larger on DS-2 and FP',
              set(cx) == {'ds2_apache', 'ds_fp'} and all(min(x_[d]['agent and referrer: ' + w] for w in TWO) > min(x_[d]['agent: ' + w] for w in TWO) for d in cx))
        all3 = {d: min(x_[d]['agent and referrer: ' + w] for w in TWO) for d in cx}; pred2 = {d: x_[d]['agent and referrer: predicted'] for d in cx}
        put('mx.ref3_vs_ind', listing('%s%%' % fmt(red(all3[d], x_[d]['independent']), 1) for d in cx))
        put('mx.aref_lost', listing('%s%%' % fmt(red(pred2[d], all3[d]), 1) for d in cx))
        put('mx.aref_lost_each', ' and '.join('%s%% (%s)' % (fmt(red(pred2[d], all3[d]), 1), LABEL[d]) for d in cx))
        put('mg.aref_lost_pair', listing('%s%%' % fmt(-same['agent and referrer'][d], 1) for d in cx))
        shift = [abs(larger(x_[d][p], min(x_[d][m + w] for w in W)) - same[k][d]) for k, p, m, W, on in (
            ('request', 'size: predicted, request only', 'size: ', TWO, xs), ('with status', 'size: predicted', 'size: ', KEY, xs), ('agent', 'agent: predicted', 'agent: ', TWO, cx)) for d in on]
        claim('with xz no difference between prediction and merging for one dependent field moves by one percentage point or more', max(shift) < 1)
        claim('with xz merging all three fields gives a smaller archive than independent columns on DS-2 and FP, and predicting the two fields a still smaller one, '
              'but with a shorter lead than with Zstandard', cx == ['ds2_apache', 'ds_fp'] and all(pred2[d] < all3[d] < x_[d]['independent'] and
              red(pred2[d], all3[d]) < -same['agent and referrer'][d] for d in cx))
        # how much the order of the columns matters on the two smallest logs
        if set(shuffled) != {'ds2_apache', 'ds_fp'}:
            raise KeyError('merge_probe: no sizes under other orders of the columns for DS-2 and FP')
        for d, z in shuffled.items():
            k = 'mg.%s.' % SHORT[d]
            put(k + 'order_sd', fmt(100 * st.stdev(z['default']) / st.mean(z['default']), 1))
            against = lambda x, y: [larger(a_, b_) for a_, b_ in zip(z[x], z[y])]
            for word, x, y in (('ref', 'default', 'both predicted'), ('pairs', 'default', 'both merged, references'), ('hybrid', 'default, size merged', 'default')):
                v = against(x, y); put(k + 'order_%s_mean' % word, '%+.2f' % st.mean(v)); put(k + 'order_%s_smaller' % word, sum(q < 0 for q in v))
        claim('on DS-2 the effect of the referrer predictor is smaller than that of the order of the columns',
              abs(red(dflt['ds2_apache'], V['ds2_apache']['both predicted'])) < 100 * st.stdev(shuffled['ds2_apache']['default']) / st.mean(shuffled['ds2_apache']['default'])
              and abs(float(N['mg.ds2.order_ref_mean'])) < 0.3)
        for d in order:
            put('mg.%s.made_of' % SHORT[d], ' + '.join(made_of[d]['best merging']))
            for k, x, y in (('default_vs_pairs', dflt, pairs), ('default_vs_strong', dflt, strong), ('hybrid_vs_default', hybrid, dflt),
                            ('implied_vs_default', implied, dflt), ('implied_vs_pairs', implied, pairs), ('implied_vs_strong', implied, strong)):
                put('mg.%s.%s' % (SHORT[d], k), '%+.2f' % larger(x[d], y[d]))
            put('mg.%s.full_vs_merged' % SHORT[d], '%+.2f' % same['with status'][d]); put('mg.%s.req_vs_merged' % SHORT[d], '%+.2f' % same['request'][d])
        for d in comb:
            put('mg.%s.agent_vs_merged' % SHORT[d], '%+.2f' % same['agent'][d]); put('mg.%s.aref_vs_merged' % SHORT[d], '%+.2f' % same['agent and referrer'][d])
        claim('on the logs without a user agent the strongest merging is the default with the merged size',
              all(abs(larger(hybrid[d], strong[d])) < 0.01 for d in clf))

    # ---- ablation
    AB_LABEL = {
        'columns only (every field as text)': 'Columns only (every field as text)',
        '+ dictionaries: ident, user, method, protocol': '+ dictionaries for time zone, identity, user, method, and protocol',
        '+ dictionaries: request or URL, referrer, user-agent': '+ dictionaries for URL, referrer, and user agent',
        '+ dictionary: client host': '+ dictionary for the client host',
        '+ status as one byte': '+ status in one byte',
        '+ timestamp as 1-byte deltas': '+ timestamp as one-byte differences',
        '+ host as recency rank': '+ client host as recency rank',
        '+ size predicted from request and status': '+ response size predicted',
        '+ user-agent predicted from the host': '+ user agent predicted',
        '+ referrer predicted from the host = default': '+ referrer predicted (default configuration)',
        'timestamp: unsigned one-byte deltas only (v3.0)': 'Timestamp: unsigned one-byte code only',
        'timestamp: 8-byte deltas (v2.0)': 'Timestamp: 64-bit differences',
        'timestamp: text': 'Timestamp: text',
        'host: plain dictionary (v2.0)': 'Client host: dictionary index',
        'host: text': 'Client host: text',
        'size: integer array (v2.0)': 'Response size: integer array',
        'size: text': 'Response size: text',
        'status: run lengths (v2.0)': 'Status: run lengths',
        'status: text': 'Status: text',
        'request or URL, referrer, user-agent: plain dictionary': 'URL, referrer, user agent: plain dictionary',
        'request or URL, referrer, user-agent: text': 'URL, referrer, user agent: text',
        'ident, user, method, protocol: text': 'Time zone, identity, user, method, protocol: text',
        'user-agent: not predicted (v2.0)': 'User agent: not predicted',
        'referrer: not predicted (v2.0)': 'Referrer: not predicted',
        'user-agent and referrer: not predicted': 'User agent and referrer: not predicted',
    }
    AB_KEY = {'timestamp: unsigned one-byte deltas only (v3.0)': 'ts_unsigned', 'timestamp: 8-byte deltas (v2.0)': 'ts_64',
              'timestamp: text': 'ts_text', 'host: plain dictionary (v2.0)': 'host_dict', 'host: text': 'host_text',
              'size: integer array (v2.0)': 'size_int', 'size: text': 'size_text', 'status: run lengths (v2.0)': 'status_rle',
              'status: text': 'status_text', 'request or URL, referrer, user-agent: plain dictionary': 'high_dict',
              'request or URL, referrer, user-agent: text': 'high_text', 'ident, user, method, protocol: text': 'low_text',
              'user-agent: not predicted (v2.0)': 'ua', 'referrer: not predicted (v2.0)': 'ref',
              'user-agent and referrer: not predicted': 'uaref'}

    def ablation():
        ab = {}
        for p, j in js(res, 'ablation_*.json'):
            name = os.path.basename(p)[len('ablation_'):-len('.json')]
            ab[name] = j
        order = [d for d in DATASETS if d[0] in ab]
        first = ab['ds1_kaggle'] if 'ds1_kaggle' in ab else ab[order[0][0]]
        bu = [r['name'] for r in first['rows'] if r['group'] == 'build-up']
        loo = [r['name'] for r in first['rows'] if r['group'] == 'leave-one-out']
        by = {d: {r['name']: r for r in j['rows']} for d, j in ab.items()}
        timed = 'ds1_kaggle' if 'ds1_kaggle' in ab else None
        ram_mb = 1073.741824 * env.get('ram_GB', 1e9)                    # env.json counts in units of 2^30 bytes
        paged = lambda x: x['comp_rss_MB'] * MIB > 0.6 * ram_mb          # the log no longer fits into the page cache beside it
        any_paged = False
        rows = []
        for n in bu:
            r = [AB_LABEL.get(n, n)]
            for d, *_ in order:
                x = by[d].get(n)
                r.append(fmt(ab[d]['in_size'] / x['size'], 2) if x else '—')
            if timed:
                x = by[timed][n]
                mark = '§' if paged(x) else ''
                any_paged = any_paged or paged(x)
                r += [cell(fmt(x['comp_cpu_s'], 1), True) + mark, cell(fmt(x['decomp_cpu_s'], 1), True) + mark, cell(fmt(x['comp_rss_MB'] * MIB, 0), True)]
            else:
                r += ['—', '—', '—']
            rows.append(r)
        T['buildup'] = rows
        T['buildup_logs'] = [[LABEL[d[0]] for d in order]]
        put('ab.paging_note', ' A section sign marks configurations that needed more memory than the measurement machine could '
                              'give them next to the page cache, so that their processor times include paging.' if any_paged else '', True)
        claim('the build-up table has the columns DS-1, DS-2, DS-3, DS-4, FP', [LABEL[d[0]] for d in order] == ['DS-1', 'DS-2', 'DS-3', 'DS-4', 'FP'])
        default = bu[-1]
        rows = []; change = {}
        for n in loo:
            r = [AB_LABEL.get(n, n)]
            for d, *_ in order:
                x = by[d].get(n)
                v = 100.0 * (x['size'] - by[d][default]['size']) / by[d][default]['size'] if x else None
                r.append(signed(v) if x else '—')
                if x:
                    change.setdefault(AB_KEY.get(n, n), {})[d] = v
                    put('ab.%s.loo_%s' % (SHORT[d], AB_KEY.get(n, n)), signed(v))
                    put('ab.%s.loo_%s_abs' % (SHORT[d], AB_KEY.get(n, n)), '%.1f' % abs(v))
            if timed:
                x = by[timed][n]; b = by[timed][default]
                r.append(cell(signed(100.0 * (x['comp_cpu_s'] - b['comp_cpu_s']) / b['comp_cpu_s'], 0), True))
            else:
                r.append('—')
            rows.append(r)
        T['loo'] = rows
        for k, v in change.items():
            rng('ab.loo_%s' % k, list(v.values()))
        big = [d for d, *_ in order if ab[d]['in_size'] > 100e6]
        rng('ab.loo_size_int_big', [change['size_int'][d] for d in big])
        rng('ab.loo_high_text_big', [change['high_text'][d] for d in big])
        two = [d for d, *_ in order if change['uaref'][d] > 0.05]              # logs that record user agent and referrer
        put('ab.loo_uaref_logs', listing(LABEL[d] for d in two if d != 'ds2_apache'))
        rng('ab.loo_uaref_big', [change['uaref'][d] for d in two if d != 'ds2_apache'])
        put('ab.loo_uaref_each', listing('%s%%' % fmt(change['uaref'][d], 1) for d in two if d != 'ds2_apache'))
        put('ab.ds2.loo_uaref', '%.1f' % change['uaref'].get('ds2_apache', 0))
        nasa = [d for d in ('ds3_nasa_aug95', 'ds4_nasa_jul95') if d in change['ts_text']]
        rng('ab.loo_ts_text_nasa', [change['ts_text'][d] for d in nasa]); rng('ab.loo_host_text_nasa', [change['host_text'][d] for d in nasa])
        small = ['status_rle', 'status_text', 'low_text']
        put('ab.loo_small_max', fmt(max(abs(v) for k in small for v in change[k].values()), 1))
        claim('replacing the size predictor by an integer array costs more than any other single replacement on the two NASA logs, '
              'and text for the long fields costs most on DS-1',
              all(max(change, key=lambda k: change[k].get(d, -1e9)) == 'size_int' for d in nasa) and
              max(change, key=lambda k: change[k].get('ds1_kaggle', -1e9)) == 'high_text')
        claim('the integer array for the size is worse than text on every log', all(change['size_int'][d] > change['size_text'][d] for d, *_ in order))
        claim('the signed timestamp code matters on DS-2 only', [d for d, v in change['ts_unsigned'].items() if abs(v) > 0.05] == ['ds2_apache'])
        claim('status and the small dictionaries change the archive by less than 2% on every log',
              max(abs(v) for k in small for v in change[k].values()) < 2)
        neg = sorted((k, d) for k, v in change.items() for d, x in v.items() if x < -0.05)
        claim('a replacement makes the archive smaller in exactly two cases, both on DS-2: the host as text and no referrer '
              'predictor (found: %s)' % neg, neg == [('host_text', 'ds2_apache'), ('ref', 'ds2_apache')])
        claim('on DS-2 the referrer predictor makes the archive slightly larger; nowhere else does a predictor cost space',
              change['ref'].get('ds2_apache', 0) < 0 and all(v > -0.05 for k in ('ua', 'ref', 'uaref') for d, v in change[k].items() if not (k == 'ref' and d == 'ds2_apache')))
        # the three groups of steps: dictionaries, the transforms known from earlier work, the predictors
        share = []; g_dict = []; g_inh = []; g_pred = []; g_cols = []
        for d, *_ in order:
            s0 = by[d][bu[0]]['size']; s_dict = by[d][bu[3]]['size']; s_nopred = next(by[d][n]['size'] for n in bu if 'recency' in n)
            s1 = by[d][default]['size']
            g_dict.append(red(s_dict, s0)); g_inh.append(red(s_nopred, s_dict)); g_pred.append(red(s1, s_nopred))
            if s0 > s1:
                share.append(100.0 * (s_nopred - s1) / (s0 - s1))
                put('ab.%s.pred_share' % SHORT[d], fmt(100.0 * (s_nopred - s1) / (s0 - s1), 0))
            put('ab.%s.columns_ratio' % SHORT[d], fmt(ab[d]['in_size'] / s0, 2))
            put('ab.%s.dict_ratio' % SHORT[d], fmt(ab[d]['in_size'] / s_dict, 2))
            put('ab.%s.nopred_ratio' % SHORT[d], fmt(ab[d]['in_size'] / s_nopred, 2))
            put('ab.%s.default_ratio' % SHORT[d], fmt(ab[d]['in_size'] / s1, 2))
            put('ab.%s.pred_gain' % SHORT[d], fmt(red(s1, s_nopred), 1))
            put('ab.%s.encoders_gain' % SHORT[d], fmt(red(s1, s0), 1))
            z = get(d, 'zstd', '10')
            if z:
                g_cols.append(red(s0, z.size)); put('ab.%s.columns_vs_z10' % SHORT[d], fmt(red(s0, z.size), 1))
        rng('ab.pred_share', share, 0); rng('ab.dict_gain', g_dict, 0); rng('ab.inherit_gain', g_inh, 0); rng('ab.pred_gain', g_pred, 0)
        claim('of the three dictionary steps, the one for the long fields reduces the archive most on every log',
              all(by[d][bu[1]]['size'] - by[d][bu[2]]['size'] > max(by[d][bu[0]]['size'] - by[d][bu[1]]['size'],
                                                                     by[d][bu[2]]['size'] - by[d][bu[3]]['size']) for d, *_ in order))
        top2 = sorted(order, key=lambda d: -g_inh[order.index(d)])[:2]
        claim('the transforms known from earlier work gain most on the two NASA logs', {d[0] for d in top2} == {'ds3_nasa_aug95', 'ds4_nasa_jul95'})
        rng('ab.columns_vs_z10', g_cols, 0)
        claim('plain columnar storage already gives a smaller archive than Zstandard level 10 on the raw log, on every log', min(g_cols) > 0)
        claim('each of the three groups of encoders (dictionaries, known transforms, predictors) reduces the archive on every log',
              min(g_dict) > 0 and min(g_inh) > 0 and min(g_pred) > 0)
        back = []                          # single steps of the build-up that make an archive larger
        for d, *_ in order:
            for a_, b_ in zip(bu, bu[1:]):
                if by[d][b_]['size'] > by[d][a_]['size'] * 1.0005:
                    back.append((d, b_))
        put('ab.steps_back_logs', listing(sorted({LABEL[d] for d, _ in back})))
        put('ab.steps_back_n', WORDS[len(back)] if len(back) < 11 else len(back))
        put('ab.steps_back_max', fmt(max([100.0 * (by[d][b_]['size'] / by[d][bu[bu.index(b_) - 1]]['size'] - 1) for d, b_ in back] or [0]), 1))
        claim('a single step of the build-up makes the archive noticeably larger only on DS-2', {d for d, _ in back} <= {'ds2_apache'})
        tiny = [100.0 * (by[d][b_]['size'] / by[d][a_]['size'] - 1) for d, *_ in order for a_, b_ in zip(bu, bu[1:]) if d != 'ds2_apache']
        tiny += [-v for ch_ in change.values() for d, v in ch_.items() if d != 'ds2_apache']
        put('ab.negligible_pct', '%.2f' % (math.ceil(100.0 * max(max(tiny), 0)) / 100.0))
        if timed:
            T_ = by[timed]
            sane = [n for n in bu[2:] if not paged(T_[n])]         # from the dictionaries of the long fields on
            # processor time: every configuration is one process with one thread, and the wall-clock time of the largest
            # ones measures the disk (the log does not stay in the file cache beside them)
            t_nopred = next(T_[n]['comp_cpu_s'] for n in bu if 'recency' in n); t1 = T_[default]['comp_cpu_s']; t0 = T_[bu[0]]['comp_cpu_s']
            pct = 100.0 * (t1 - t_nopred) / t_nopred
            put('ab.pred_time_pct', signed(pct, 0), True)
            put('ab.pred_time_bound', max(1, int(abs(pct)) + 1), True)
            claim('the three predictors change the compression time of DS-1 by less than 10%', abs(pct) < 10)
            c0 = next(T_[n]['decomp_cpu_s'] for n in bu if 'recency' in n); c1 = T_[default]['decomp_cpu_s']
            put('ab.ds1.pred_restore_cpu_pct', fmt(100.0 * (c1 - c0) / c0, 0), True)
            claim('the predictors cost processor time in restoration (DS-1)', c1 > c0)
            claim('the predictors lower the peak memory of compression and of restoration (DS-1)', all(
                T_[default][k] < next(T_[n][k] for n in bu if 'recency' in n) for k in ('comp_rss_MB', 'decomp_rss_MB')))
            rng('ab.sane_time_s', [T_[n]['comp_cpu_s'] for n in sane], 0, True)
            rng('ab.sane_decomp_s', [T_[n]['decomp_cpu_s'] for n in sane], 0, True)
            put('ab.sane_first', AB_LABEL[sane[0]].lstrip('+ ') if sane else '', True)
            claim('from the dictionaries of the long fields on, the compression time of DS-1 varies by less than 15% between the rows of the build-up',
                  bool(sane) and max(T_[n]['comp_cpu_s'] for n in sane) < 1.15 * min(T_[n]['comp_cpu_s'] for n in sane))
            lt = [100.0 * (T_[n]['comp_cpu_s'] - t1) / t1 for n in loo]
            rng('ab.loo_time_pct', lt, 0, True)
            put('ab.loo_time_bound', max(1, int(max(abs(v) for v in lt)) + 1), True)
            put('ab.ds1.time_columns_s', fmt(t0, 1), True); put('ab.ds1.time_default_s', fmt(t1, 1), True)
            m0 = T_[bu[0]]['comp_rss_MB']; m1 = T_[default]['comp_rss_MB']; md = T_[bu[3]]['comp_rss_MB']
            put('ab.ds1.mem_columns_gb', fmt(m0 * MIB / 1000, 1), True); put('ab.ds1.mem_default_gb', fmt(m1 * MIB / 1000, 1), True)
            put('ab.ds1.mem_dict_gb', fmt(md * MIB / 1000, 1), True)
            claim('memory falls from plain columns to the default configuration (DS-1)', m0 > md > m1)
            st_ = T_[default].get('stages') or {}
            if st_:
                tot = sum(v for k, v in st_.items() if k != 'wall')
                put('ab.ds1.parse_share', fmt(100 * st_['parse'] / tot, 0), True)
            put('ab.reps', WORDS[first.get('reps', 1)])
            npaged = sum(1 for n in bu if paged(T_[n]))
            put('ab.paged_rows', WORDS[npaged], True)
            put('ab.paging_sentence', (' The first %s rows of @tab:buildup left too little memory for the page cache of the measurement '
                                       'machine; their processor times include paging and cannot be compared with those of the other rows.' % WORDS[npaged])
                if npaged else '', True)
            claim('the configurations that exceed the memory are the first rows of the build-up', all(paged(T_[n]) for n in bu[:npaged]))

    # ---- the log compressors from the literature, on the logs
    LR_WORDS = {'"-" restored as "0"': 'a hyphen in place of a number comes back as the digit 0',
                'final line feed added': 'a line feed is added to a last line that has none',
                'bytes >= 0x80 re-encoded (read as ISO-8859-1, written as UTF-8)': 'bytes above 0x7F are written back in another encoding',
                'leading zeros lost': 'leading zeros of numbers are lost',
                'blanks at the ends of the line removed': 'spaces at the ends of a line are removed',
                'white space changed': 'white space is changed',
                'token restored as the number it starts with (0 if none)': 'a field that is not a number is replaced by the number it starts with, or by 0',
                'beginning of the line lost': 'the beginning of a line is lost',
                'line cut short': 'the end of a line is lost',
                'empty line added': 'an empty line is added',
                'line missing': 'lines are missing',
                'line added': 'lines appear that the log does not have',
                'CR LF restored as LF': 'carriage returns before line feeds are dropped',
                'line broken at its carriage returns': 'lines are broken at carriage returns',
                'number beyond 64 bits restored as -1': 'numbers beyond 64 bits come back as −1',
                'number reduced modulo 2^32': 'large numbers are reduced modulo 2^32^',
                'timestamp changed': 'timestamps are changed',
                'other change': 'a few lines are changed in other ways'}      # always named last, never as an example

    def logtools():
        vers = {}
        for ms in metas.values():
            for m in ms:
                vers.update(m.get('tools') or {})
        ran = {t: [d for d in names if any(k[0] == d and k[1] == t and x.n for k, x in A.items())] for t in ('clp', 'logreducer')}
        # --- CLP
        cl = ran['clp']
        put('clp.version', (vers.get('clp') or 'CLP ?').replace('CLP ', ''))
        put('clp.n_logs', WORDS[len(cl)]); put('clp.logs', listing(LABEL[d] for d in cl))
        put('clp.scope', 'all %s logs' % WORDS[len(cl)] if cl == names else listing(LABEL[d] for d in cl))
        lv = sorted({int(k[2]) for k, x in A.items() if k[1] == 'clp' and x.n and k[2].isdigit()})
        put('clp.levels', listing(str(v) for v in lv))
        few = {d: sorted(int(k[2]) for k, x in A.items() if k[0] == d and k[1] == 'clp' and x.n and k[2].isdigit()) for d in cl}
        part = [d for d in cl if few[d] != lv]
        put('clp.levels_note', (' (on %s only %s)' % (listing(LABEL[d] for d in part), ' and '.join(
            'levels ' + listing(str(v) for v in few[d]) for d in part[:1]))) if part else '')
        notexact = sorted({LABEL[k[0]] for k, x in A.items() if k[1] == 'clp' and x.n and not x.ok})
        claim('CLP restores every log on which it ran byte for byte, at every level (not exact on: %s)' % notexact, bool(cl) and not notexact)
        over = []; same = []; z10 = []
        for d in cl:
            h, _ = hcc(d)
            x, k = clp_best(d)
            if h and x:
                over.append(x.size / h.size); put('clp.%s.over_hcc' % SHORT[d], fmt(x.size / h.size, 1))
            for L in ('3', '19'):
                c = get(d, 'clp', L)
                if c:
                    put('r.%s.clp%s' % (SHORT[d], L), fmt(c.ratio, 2))
            z = get(d, 'zstd', '19') or get(d, 'zstd', '19T%d' % env.get('cpus', 4))      # the same level; threads change little
            if x and z:
                same.append(100.0 * (x.size / z.size - 1))
            z = get(d, 'zstd', '10')
            if x and z:
                z10.append(100.0 * (x.size / z.size - 1))
        rng('clp.over_hcc', over, 1)
        rng('clp.over_z19_pct', same, 0)
        claim('even at its strongest level the archive of CLP is larger than that of Zstandard at level 19 on the raw log, on every log',
              bool(same) and min(same) > 0)
        put('clp.vs_z10', 'larger' if z10 and min(z10) > 0 else 'smaller' if z10 and max(z10) < 0 else 'mixed')
        d = 'ds1_kaggle'
        c3 = get(d, 'clp', '3'); h, _ = hcc(d)
        if c3 and h:
            put('clp.ds1.comp_s', fmt(c3.comp_s, 0), True); put('clp.ds1.decomp_s', fmt(c3.decomp_s, 0), True)
            put('clp.ds1.mem_mb', fmt(c3.comp_rss_MB, 0), True)
            put('clp.ds1.speedup', fmt(h.comp_s / c3.comp_s, 1), True)
            put('clp.ds1.ratio3', fmt(c3.ratio, 2))
            claim('CLP at its default level compresses DS-1 faster than HCCLog', c3.comp_s < h.comp_s)
        c5, h5 = get('ds5_sis_jul18', 'clp', '3'), hcc('ds5_sis_jul18')[0]
        if c3 and h and c5 and h5:
            put('clp.ds1.decomp_cpu_s', fmt(c3.decomp_cpu_s, 1), True); put('clp.ds5.decomp_cpu_s', fmt(c5.decomp_cpu_s, 1), True)
            put('sc.ds5.hcc_decomp_cpu_s', fmt(h5.decomp_cpu_s, 1), True)
            claim('CLP at its default level restores DS-1 and DS-5 with less processor time than HCCLog', c3.decomp_cpu_s < h.decomp_cpu_s and c5.decomp_cpu_s < h5.decomp_cpu_s)
        cs = [(k, x) for k, x in A.items() if k[1] == 'clp' and x.n]
        multi = sorted({x.n for k, x in cs if x.n > 1})
        once = [d for d in cl if all(x.n == 1 for k, x in cs if k[0] == d)]
        reps_t = ' CLP was run '
        if multi and len(multi) == 1:
            reps_t += '%s times at each level' % WORDS[multi[0]] + (', except on %s, where it was run once' % listing(LABEL[d] for d in once) if once else '')
        elif not multi:
            reps_t += 'once at each level'
        else:
            reps_t += '%s times at each level' % listing(str(x) for x in multi)
        put('clp.speed_clause', ', and at its default level it compresses DS-1 at %s times the speed of HCCLog' % fmt(h.comp_s / c3.comp_s, 1)
            if c3 and h and c3.comp_s < h.comp_s else '', True)
        put('clp.ds1.tradeoff_sentence', ' CLP at its default level is %s times as fast and writes an archive %s times as large.' % (
            fmt(h.comp_s / c3.comp_s, 1), fmt(c3.size / h.size, 1)) if c3 and h and c3.comp_s < h.comp_s else '', True)
        # --- LogReducer
        lg = ran['logreducer']
        put('lr.n_logs', WORDS[len(lg)]); put('lr.logs', listing(LABEL[d] for d in lg))
        put('lr.version', (vers.get('logreducer') or 'LogReducer ?').split(' + ')[0].replace('LogReducer ', '')[:7])
        notrun = [d for d in names if d not in lg]
        put('lr.not_run', listing(LABEL[d] for d in notrun))
        tried = sorted({k[0] for k, v in raw.items() if k[1] == 'logreducer' and not any('out_size' in r for r in v)}, key=names.index)
        t = ''
        if tried:
            why = sorted({str(r.get('error', '')) for k, v in raw.items() if k[1] == 'logreducer' and k[0] in tried for r in v})
            t += ' On %s it did not produce an archive (%s).' % (listing(LABEL[d] for d in tried), '; '.join(w[:80] for w in why))
        rest = [d for d in notrun if d not in tried]
        if rest:
            t += ' LogReducer was not run on %s, because it needs about three times the size of a log as scratch space, more than the measurement machine had free.' % listing(LABEL[d] for d in rest)
        put('lr.not_run_sentence', t)
        seeds = {}
        for k, v in raw.items():
            if k[1] == 'logreducer' and not k[2].startswith('best'):
                seeds.setdefault(k[0], []).extend(r for r in v if 'out_size' in r)
        exact = [d for d in lg if seeds.get(d) and all(r.get('ok') for r in seeds[d])]
        claim('LogReducer restores none of the logs byte for byte (exact on: %s)' % exact, bool(lg) and not exact)
        nseed = sorted({len(v) for v in seeds.values()})
        put('lr.n_seeds', WORDS[nseed[-1]] if nseed else '?')
        put('lt.reps_sentence', reps_t + ('; each training sample of LogReducer was used for one run.' if lg else '.'), True)
        claim('LogReducer was run with the same number of training samples on every log', len(nseed) == 1)
        classes = {}; dl = []; share = []; spread = []; under = []
        for d in lg:
            rs = seeds.get(d) or []
            for r in rs:
                for c, n in (r.get('diff_classes') or {}).items():
                    for part in c.split(' + '):          # a line may show two kinds of difference
                        classes[part] = classes.get(part, 0) + n
            n = [r['diff_lines'] for r in rs if r.get('diff_lines') is not None]
            if n:
                dl += n
                put('lr.%s.diff_lines' % SHORT[d], fmt(min(n), 0) if min(n) == max(n) else '%s to %s' % (fmt(min(n), 0), fmt(max(n), 0)))
                share += [100.0 * x / r['src_lines'] for x, r in zip(n, rs) if r.get('src_lines')]
            sz = sorted(r['out_size'] for r in rs)
            if len(sz) > 1:
                spread.append(100.0 * (sz[-1] / sz[0] - 1))
            h, _ = hcc(d); x = lr(d)
            if h and x:
                under.append(red(h.size, x.size)); put('lr.%s.hcc_smaller_pct' % SHORT[d], fmt(red(h.size, x.size), 0))
        rng('lr.diff_lines', dl, 0); rng('lr.size_spread_pct', spread, 1); rng('lr.hcc_smaller_pct', under, 0)
        put('lr.diff_share_max', '%.2g' % max(share) if share else '?')
        rng('lr.ratio', [lr(d).ratio for d in lg if lr(d)], 2)
        kinds = [LR_WORDS.get(c, c) for c, _ in sorted(classes.items(), key=lambda kv: -kv[1]) if c != 'other change']
        put('lr.kinds', '; '.join(kinds[:4]) + '; and ' + kinds[4] if len(kinds) > 4 else '; '.join(kinds))      # the five most frequent
        put('lr.n_kinds', WORDS[len(kinds)] if len(kinds) < 11 else len(kinds))
        claim('every kind of difference that LogReducer shows has a wording in the article (%s)' % [c for c in classes if c not in LR_WORDS],
              all(c in LR_WORDS for c in classes))
        claim('the archive of HCCLog is smaller than that of LogReducer on every log', bool(under) and min(under) > 0)
        mem = [r['comp_rss_MB'] * MIB for v in seeds.values() for r in v if r.get('comp_rss_MB')]
        span = [fmt(f(mem) / 1000, 1) for f in (min, max)] if mem else ['?']
        put('lr.encoder_gb', ' to '.join(sorted(set(span))), True)
        modes = {r.get('lr_mode') for v in seeds.values() for r in v}
        put('lr.mode_note', ' Because four of them do not fit into the memory of the measurement machine, the encoders ran one after '
                            'the other, on the same blocks as with four threads; the archive holds the same data and only the time is longer.'
            if modes == {'one-worker'} else '', True)
        # other settings than the default: L = header length (default 4), R = sampling rate (0.001), F = blocks per worker
        # process (a quarter of them), T1 alone = all blocks in one process
        tried = {}
        for k in list(raw) + list(explored):
            if k[1] == 'logreducer' and 'TLN' not in k[2].split('/'):
                part = dict(re.findall(r'(?:^|/)([LRFT])([\d.]+)(?=/|$)', k[2]))
                for o, v in part.items():
                    if (o, v) not in (('L', '4'), ('R', '0.001')) and (o != 'F' or v == '1') and (o != 'T' or 'F' not in part):
                        tried.setdefault(o, set()).add(v)
        some = []
        if tried.get('L'):
            some.append('header lengths of %s tokens instead of four' % listing(WORDS[int(v)] for v in sorted(tried['L'])))
        if tried.get('R'):
            some.append('sampling rates of %s instead of 0.001' % listing(sorted(tried['R'], key=float)))
        if tried.get('F') or tried.get('T'):
            some.append('%s per worker process instead of a quarter of them' % ' or '.join(
                (['one block'] if tried.get('F') else []) + (['all blocks'] if tried.get('T') else [])))
        rel = [r for k, v in explored.items() if k[1] == 'logreducer' and 'TLN' in k[2].split('/') for r in v]
        claim('LogReducer stops during the training in every run in which the mining of arithmetic relations (-TL N) was requested (%d runs)'
              % len(rel), bool(rel) and all(str(r.get('error', '')).startswith('train') for r in rel))
        gain = [red(lr_best(d).size, lr(d).size) for d in lg]
        if some and gain:
            still = all(hcc(d)[0] and hcc(d)[0].size < lr_best(d).size for d in lg)
            put('lr.best_sentence', ' We also tried %s, though not every combination on every log. The smallest archive obtained in any run, '
                                    'those with default settings included, is %s%% to %s%% smaller than the median with default settings, '
                                    'depending on the log%s.' % (
                                        '; '.join(some[:-1]) + ('; and ' if len(some) > 1 else '') + some[-1],
                                        fmt(min(gain), 1 if min(gain) < 1 else 0), fmt(max(gain), 0),
                                        ', and larger than that of HCCLog on each of the %s logs' % WORDS[len(lg)] if still else ''))
        else:
            put('lr.best_sentence', '')
        d3 = 'ds3_nasa_aug95'
        if seeds.get(d3):
            x = lr(d3); h, _ = hcc(d3)
            put('lr.ds3.comp_s', fmt(x.comp_s, 0), True); put('lr.ds3.decomp_s', fmt(x.decomp_s, 0), True)
            put('lr.ds3.hcc_comp_s', fmt(h.comp_s, 1), True)

    def newer():
        """LogShrink, LogLite, and Denum on the logs on which they were run: size against HCCLog, exactness, time."""
        on = {t: [d for d in names if newer_best(d, t)[0]] for t, _ in NEWER}
        logs = [d for d in names if any(d in v for v in on.values())]
        if not logs:
            raise KeyError('no results of the newer log compressors')
        put('nw.n', WORDS[len(NEWER)]); put('nw.names', listing(n for _, n in NEWER))
        put('nw.n_logs', WORDS[len(logs)]); put('nw.logs', listing(LABEL[d] for d in logs))
        put('nw.not_run', listing(LABEL[d] for d in names if d not in logs))
        put('nw.largest_mb', fmt(max(size_of(d) for d in logs) / 1e6, 0))
        claim('each of the newer log compressors was run on the four logs up to 205 MB and on no other',
              all(set(v) == {'ds2_apache', 'ds_fp', 'ds3_nasa_aug95', 'ds4_nasa_jul95'} for v in on.values()))
        every = []; order = {}; above = []; lost = {}
        for t, name in NEWER:
            over = []; ratio = []; exact = {}; vs_lz = []
            for d in on[t]:
                x, setting = newer_best(d, t); h = hcc(d)[0]; q = 'nw.%s.%s.' % (t, SHORT[d])
                over.append(x.size / h.size); ratio.append(x.ratio); every.append(x.size / h.size)
                order.setdefault(d, []).append((x.size, name))
                put(q + 'over_hcc', fmt(x.size / h.size, 1)); put(q + 'setting', setting); put(q + 'bytes', fmt(x.size, 0))
                put(q + 'smaller_pct', fmt(red(h.size, x.size), 0))
                exact[d] = x.ok
                lz = family(d, lambda c, p: c == 'xz' or (c == '7z' and p.startswith('lzma')))[0]
                vs_lz.append(red(x.size, lz.size)); put(q + 'vs_lzma', signed(-vs_lz[-1], 0))
                if x.size > lz.size:
                    above.append((name, LABEL[d]))
                lines = [r['diff_lines'] for r in x.runs if r.get('diff_lines') is not None]
                if lines:
                    put(q + 'diff_lines_min', fmt(min(lines), 0)); put(q + 'diff_lines_max', fmt(max(lines), 0))
                    lo, hi = min(lines), max(lines)
                    put(q + 'diff_lines_span', WORDS[lo] if lo == hi else '%s %s %s' % (WORDS[lo], 'or' if hi == lo + 1 else 'to', WORDS[hi]))
                    kinds = {}
                    for r in x.runs:
                        for c, n in (r.get('diff_classes') or {}).items():
                            kinds[c] = max(kinds.get(c, 0), n)
                    put(q + 'kinds', '; '.join('%s: %d' % kv for kv in sorted(kinds.items(), key=lambda kv: -kv[1])))
                put(q + 'comp_s', fmt(x.comp_s, 0 if x.comp_s >= 10 else 1), True)
                put(q + 'decomp_s', fmt(x.decomp_s, 0 if x.decomp_s >= 10 else 1) if x.decomp_s else '?', True)
                put(q + 'mem_mb', fmt(max(x.comp_rss_MB, x.decomp_rss_MB or 0), 0), True)
                put(q + 'comp_over_hcc', fmt(x.comp_s / h.comp_s, 0), True); put(q + 'decomp_over_hcc', fmt(x.decomp_s / h.decomp_s, 1) if x.decomp_s else '?', True)
            rng('nw.%s.over_hcc' % t, over, 1); rng('nw.%s.ratio' % t, ratio, 1)
            put('nw.%s.exact_logs' % t, listing(LABEL[d] for d in on[t] if exact[d]) or 'none')
            put('nw.%s.inexact_logs' % t, listing(LABEL[d] for d in on[t] if not exact[d]) or 'none')
            lost[t] = [d for d in on[t] if any('unrestorable' in r for r in newer_best(d, t)[0].runs)]     # no file comes back
            put('nw.%s.lost_logs' % t, listing(LABEL[d] for d in lost[t]) or 'none')
        claim('each of the newer log compressors fails to restore at least one log exactly', all(N['nw.%s.inexact_logs' % t] != 'none' for t, _ in NEWER))
        rng('nw.over_hcc', every, 1); rng('nw.smaller', [red(1, v) for v in every], 0)
        claim('the archives of the newer log compressors are larger than those of HCCLog with default settings on every log', min(every) > 1)
        put('nw.above_lzma', '; '.join('%s on %s' % x for x in above) or 'none')
        pair = {d: [newer_best(d, t)[0].size for t in ('logshrink', 'denum')] for d in logs}
        rng('nw.best', [red(hcc(d)[0].size, min(v)) for d, v in pair.items()], 0)
        rest = {d: [x.size for x in (clp_best(d)[0], lr(d), lr_best(d), newer_best(d, 'loglite')[0]) if x] for d in logs}
        claim('of the five other compressors built for logs, Denum gives the smallest archives on each of the four logs and LogShrink the second smallest',
              all(pair[d][1] < pair[d][0] < min(rest[d]) for d in logs))
        gp = lambda d, without: min(x.size for k, x in A.items() if k[0] == d and x.n and x.ok and k[1] not in
                                    ('hcclog3', 'hcclog', 'clp', 'logreducer', 'logshrink', 'loglite', 'denum') and not any(w(k) for w in without))
        lzma2 = family('ds2_apache', lambda c, p: c == 'xz' or (c == '7z' and p.startswith('lzma')))[0].size
        is_zpaq = lambda k: k[1] == 'zpaq'; is_ppmd = lambda k: k[1] == 'ppmd' or k[1] == '7z' and k[2].startswith('ppmd')
        claim('the archives of Denum are smaller than those of every general-purpose compressor except zpaq and, on DS-2, PPMd',
              all(gp(d, []) < pair[d][1] < gp(d, [is_zpaq]) for d in logs if d != 'ds2_apache') and
              gp('ds2_apache', [is_zpaq]) < pair['ds2_apache'][1] < gp('ds2_apache', [is_zpaq, is_ppmd]))
        claim('the archives of LogShrink are smaller than those of every general-purpose compressor except zpaq on the two NASA logs and except zpaq and '
              'PPMd on FP; on DS-2 they are within two per cent of those of LZMA',
              all(gp(d, []) < pair[d][0] < gp(d, [is_zpaq]) for d in ('ds3_nasa_aug95', 'ds4_nasa_jul95')) and
              gp('ds_fp', [is_zpaq]) < pair['ds_fp'][0] < gp('ds_fp', [is_zpaq, is_ppmd]) and abs(pair['ds2_apache'][0] / lzma2 - 1) < 0.02)
        times = {len(v) for t in ('loglite', 'denum') for d in on[t] for v in newer_runs(raw, d, t).values()}
        need = [Agg(v).comp_rss_MB * 1e6 / size_of(d) for t in ('loglite', 'denum') for d in ('ds3_nasa_aug95', 'ds4_nasa_jul95') for v in newer_runs(raw, d, t).values()]
        rng('nw.mem_over_log', need, 0, True)
        claim('LogLite and Denum would need more memory for DS-1 than the measurement machine has', min(need) * size_of('ds1_kaggle') / 1e9 > 2 * env.get('ram_GB', 8))
        put('nw.reps', WORDS[max(times)]); claim('every setting of LogLite and Denum ran equally often on every log', len(times) == 1)
        d = 'ds3_nasa_aug95'; h = hcc(d)[0]; there = [newer_best(d, t)[0] for t in on if d in on[t]]
        best, setting = newer_best(d, 'loglite'); alone = {}                                            # LogLite without the compressor behind it
        for e in (json.loads(l) for p in sorted(glob.glob(os.path.join(res, 'exploration', 'loglite_alone*.jsonl'))) for l in open(p)):
            if e.get('dataset') == d and 'out_size' in e:
                alone.setdefault(e['param'], []).append(e['comp_cpu_s'])
        same = 'B/' + '/'.join(setting.split('/')[1:-1])                                                # with the window and the threshold of that setting
        if 'B' not in alone or same not in alone:
            raise KeyError('LogLite-B alone on DS-3 as %s' % same)
        mean = {k: sum(v) / len(v) for k, v in alone.items()}
        put('nw.ll_alone_over_hcc', fmt(mean['B'] / h.comp_cpu_s, 1), True); put('nw.ll_back_pct', fmt(100 * (1 - mean[same] / best.comp_cpu_s), 0), True)
        claim('more than half of the processor time of LogLite with the setting of its smallest archive is that of the compressor behind it',
              mean[same] < 0.5 * best.comp_cpu_s)
        if there and h:
            rng('nw.ds3.comp_over_hcc', [x.comp_s / h.comp_s for x in there], 0, True)
            rng('nw.ds3.decomp_over_hcc', [x.decomp_s / h.decomp_s for x in there if x.decomp_s], 1, True)
            claim('on DS-3 each of the newer log compressors takes longer than HCCLog, in both directions',
                  all(x.comp_s > h.comp_s and x.decomp_s and x.decomp_s > h.decomp_s for x in there))
        if on.get('loglite'):
            claim('the archives of LogLite are larger than those of LZMA2 applied to the raw log, on every log',
                  all(('LogLite', LABEL[d]) in above for d in on['loglite']))
            kinds = {d: {c for r in newer_best(d, 'loglite')[0].runs for c in (r.get('diff_classes') or {})} for d in on['loglite']}
            j = next(j for _, j in js(res, 'similar_lines*.json'))
            alike = [j['logs'][d]['similar_pct']['8'] for d in on['loglite']]
            rng('nw.similar', alike, 1)
            second = sorted(LOGLITE_PSL8)[1]
            put('nw.similar_pub', fmt(second, 1)); put('nw.similar_pub_n', len([v for v in LOGLITE_PSL8 if v >= second]))
            put('nw.similar_pub_of', len(LOGLITE_PSL8))
            claim('a line resembles one of the last eight lines of its length less often in our logs than in all but one of the '
                  'logs with which LogLite was evaluated', max(alike) < second)
            tried = {d: [] for d in on['loglite']}                      # our search for its window and threshold: sizes only
            values = []; full = []                                      # window and threshold of every run, and of those on DS-2
            for p in sorted(glob.glob(os.path.join(res, 'exploration', 'loglite_search*.jsonl'))):
                for e in map(json.loads, open(p)):
                    tried[e['dataset']].append(e['out_size'])
                    values.append(re.match(r'BL/k(\d+)/t([\d.]+)/', e['param']).groups())
                    if e['dataset'] == 'ds2_apache':
                        full.append(values[-1])
            if not all(tried.values()):
                raise KeyError('the search for the parameters of LogLite is not complete')
            ours = {p for d in on['loglite'] for p in newer_runs(raw, d, 'loglite') if p != 'BL'}
            claim('LogLite was run with its defaults, with a window of 256 lines and threshold 0.9, and with 1024 lines and 0.75',
                  ours == {'BL/k256/t0.9/xz9e', 'BL/k1024/t0.75/xz9e'} and all(len(newer_runs(raw, d, 'loglite')) == 3 for d in on['loglite']))
            ends = lambda v: [f_(t(x[i]) for x in v) for i, t in ((0, int), (1, float)) for f_ in (min, max)]
            claim('the search for the parameters of LogLite covered its whole range on DS-2', ends(full) == ends(values))
            put('nw.search_k_min', min(int(k) for k, _ in values)); put('nw.search_k_max', fmt(max(int(k) for k, _ in values), 0))
            put('nw.search_t_min', '%g' % min(float(t) for _, t in values)); put('nw.search_t_max', '%g' % max(float(t) for _, t in values))
            put('nw.search_within', '%.1f' % (math.ceil(max(1000 * (newer_best(d, 'loglite')[0].size / min(v) - 1) for d, v in tried.items())) / 10))
            claim('the smaller archive of the two settings of LogLite is within one per cent of the smallest of the search on every log',
                  float(N['nw.search_within']) < 1)
            claim('LogLite restores every log exactly except DS-4, to which it adds a line feed at the end',
                  all(newer_best(d, 'loglite')[0].ok for d in on['loglite'] if d != 'ds4_nasa_jul95') and
                  kinds.get('ds4_nasa_jul95') == {'final line feed added'})
        if on.get('denum'):
            claim('Denum restores DS-2, DS-3, and FP exactly, and adds a line feed at the end of DS-4', not lost['denum'] and
                  N['nw.denum.inexact_logs'] == 'DS-4' and all(r.get('diff_classes') == {'final line feed added': 1}
                                                               for r in newer_best('ds4_nasa_jul95', 'denum')[0].runs))
            spread = max(100.0 * (max(z) / min(z) - 1) for d in on['denum'] for v in newer_runs(raw, d, 'denum').values() for z in [[r['out_size'] for r in v]])
            put('nw.denum.spread_below', next(x for x in ('0.5', '1') if spread < float(x)))        # its archives contain the times of its files
            ip = {}                       # an entry with a single tag for all addresses, like those of the authors, which loses where their dots were
            for p in sorted(glob.glob(os.path.join(res, 'exploration', 'denum_ip*.jsonl'))):
                for l in open(p):
                    e = json.loads(l)
                    if e.get('param') == '100000/ip' and 'out_size' in e:
                        ip[e['dataset']] = e['out_size']
                        claim('with a single tag for all addresses Denum does not restore %s' % LABEL[e['dataset']], not e.get('ok'))
                        if e['dataset'] == 'ds4_nasa_jul95':
                            claim('with this entry the restoration of DS-4 ends with an error', 'unrestorable' in e)
            if set(ip) != set(on['denum']):
                raise KeyError('no results of Denum with a single tag for all addresses')
            less = [red(v, get(d, 'denum', '100000').size) for d, v in ip.items()]
            side = lambda v, w: '%s%% %s' % (fmt(min(v), 0) if fmt(min(v), 0) == fmt(max(v), 0) else '%s%% to %s' % (fmt(min(v), 0), fmt(max(v), 0)), w)
            up, down = [-x for x in less if x < 0], [x for x in less if x >= 0]
            put('nw.denum_ip.span', side(down, 'smaller') if not up else side(up, 'larger') if not down else
                'between %s%% smaller and %s%% larger' % (fmt(max(down), 0), fmt(max(up), 0)))
            rng('nw.denum_ip.over_hcc', [v / hcc(d)[0].size for d, v in ip.items()], 1)
        if on.get('logshrink'):
            kinds = {d: {c for r in newer_best(d, 'logshrink')[0].runs for c in (r.get('diff_classes') or {})} for d in on['logshrink']}
            coded = 'bytes >= 0x80 re-encoded (read as ISO-8859-1, written as UTF-8)'
            claim('LogShrink with the corrected decompressor restores FP exactly, changes numbers in DS-2, and in DS-3 and DS-4 re-encodes '
                  'bytes above 0x7F or adds the final line feed: %s' % {LABEL[d]: sorted(k) for d, k in kinds.items()},
                  N['nw.logshrink.exact_logs'] == 'FP' and 'token restored as another number' in kinds.get('ds2_apache', ()) and
                  kinds.get('ds3_nasa_aug95') == {coded} and kinds.get('ds4_nasa_jul95') == {coded, 'final line feed added'})
            more = {d: {e['param']: e for v in newer_runs(raw, d, 'logshrink').values() for e in v} for d in on['logshrink']}
            for p in sorted(glob.glob(os.path.join(res, 'exploration', 'logshrink_seeds*.jsonl'))):     # further training samples
                for e in map(json.loads, open(p)):
                    if 'out_size' in e:
                        more[e['dataset']].setdefault(e['param'], e)
            ten = {k: list(more[d].values()) for k, d in (('ds2', 'ds2_apache'), ('fp', 'ds_fp'))}
            claim('LogShrink was run on DS-2 and FP with the same ten training samples', set(more['ds2_apache']) == set(more['ds_fp']) ==
                  {'readme/fixed/seed%d' % n for n in range(1, 11)})
            for k, runs in ten.items():
                bad = [e['diff_lines'] for e in runs if not e['ok']]
                put('nw.ls.%s_exact' % k, WORDS[len(runs) - len(bad)]); put('nw.ls.%s_lines' % k, '%d to %d' % (min(bad), max(bad)))
            put('nw.ls.samples', WORDS[len(ten['fp'])])
            put('nw.ls.fp_further', WORDS[len(ten['fp']) - 3]); put('nw.ls.fp_inexact', WORDS[sum(not e['ok'] for e in ten['fp'])])
            claim('LogShrink restores FP exactly with most of the ten training samples and DS-2 with few', all(ten.values()) and
                  5 < sum(e['ok'] for e in ten['fp']) < 10 and 0 < sum(e['ok'] for e in ten['ds2']) < 3)
            claim('all changes of LogShrink in DS-2 are numbers, but for one token or two', all(
                n <= 2 or c == 'token restored as another number' for e in ten['ds2'] for c, n in (e.get('diff_classes') or {}).items()))
            asis = {}                     # its archives restored with the decompressor as it is in the repository
            for p in sorted(glob.glob(os.path.join(res, 'exploration', 'logshrink_published*.jsonl'))):
                asis.update({e['dataset']: bool(e.get('ok')) for e in map(json.loads, open(p)) if e.get('param') == 'readme/seed1' and 'out_size' in e})
            claim('the published decompressor of LogShrink restores none of the logs exactly',
                  set(asis) == set(on['logshrink']) and not any(asis.values()))
        put('nw.order', '; '.join('%s: %s' % (LABEL[d], ' < '.join(n for _, n in sorted(v))) for d, v in order.items()))

    # ---- fidelity test
    FID_GROUPS = [('line structure', 'Line structure'), ('spacing', 'Spacing'), ('numbers and times', 'Numbers and times'),
                  ('bytes', 'Bytes'), ('content', 'Content')]

    def fidelity():
        j = json.load(open(os.path.join(res, 'fidelity.json')))
        test = [c for c in j['cases'] if c['group'] != 'control']
        cols = [t['column'] for t in j['tools']]
        out = {(o['case'], o['tool']): o for o in j['outcomes']}
        def count(tool, ids, what='exact'):
            return sum(1 for i in ids if out.get((i, tool), {}).get('outcome') == what)
        def which(tool, what, ids=None):
            return sorted(i for i in (ids or [c['id'] for c in test]) if out.get((i, tool), {}).get('outcome') == what)
        ids = [c['id'] for c in test]
        n = len(ids)
        put('fid.n_cases', n); put('fid.n_groups', WORDS[len({c['group'] for c in test})])
        put('fid.base_lines', fmt(j['meta'].get('base_lines_used', 2000), 0))
        prior = [c['id'] for c in test if not c.get('post_hoc')]
        put('fid.n_posthoc', WORDS[n - len(prior)] if n - len(prior) < 11 else n - len(prior)); put('fid.n_prior', len(prior))
        claim('the fidelity corpus has the five groups of the article', {c['group'] for c in test} == {g for g, _ in FID_GROUPS})
        claim('the unmodified control file is part of the run', any(c['group'] == 'control' for c in j['cases']))
        hc = [c for c in cols if c.startswith('hcclog')]
        ctl = [c for c in cols if c in ('gzip', 'xz', 'zstd')]
        allids = [c['id'] for c in j['cases']]
        claim('HCCLog restores every test file exactly in each of its configurations (%s)' % ', '.join(hc),
              bool(hc) and all(count(c, allids) == len(allids) for c in hc))
        claim('the control compressors restore every test file exactly', bool(ctl) and all(count(c, allids) == len(allids) for c in ctl))
        claim('HCCLog was tested with default settings, in small pieces with two processes and with the xz back-end',
              set(hc) == {'hcclog', 'hcclog-pieces', 'hcclog-xz'})
        has_lr = 'logreducer' in cols
        rows = []
        for g, label in FID_GROUPS + [(None, 'All files')]:
            gi = [c['id'] for c in test if g is None or c['group'] == g]
            rows.append([label, str(len(gi)), str(count('hcclog', gi)), str(count('clp', gi)) if 'clp' in cols else '—',
                         str(count('logreducer', gi)) if has_lr else '—'])
        T['fidelity'] = rows
        put('fid.hcc_exact', count('hcclog', ids))
        # CLP
        ce, cd, cr = count('clp', ids), which('clp', 'differs'), which('clp', 'refused')
        other = n - ce - len(cd) - len(cr)
        put('fid.clp_exact', ce); put('fid.clp_differs', WORDS[len(cd)]); put('fid.clp_refused', WORDS[len(cr)])
        put('fid.clp_differs_cap', WORDS[len(cd)].capitalize())
        post = sorted(c['id'] for c in test if c.get('post_hoc'))
        put('fid.posthoc_cap', WORDS[len(post)].capitalize() if len(post) < 11 else len(post))
        claim('every test file that was added after the tools had been examined is one that CLP does not restore exactly',
              set(post) <= set(cd) | set(cr))
        put('fid.clp_not_exact', WORDS[n - ce] if n - ce < 11 else n - ce)
        put('fid.clp_prior_exact', count('clp', prior)); put('fid.clp_prior_refused', WORDS[len(which('clp', 'refused', prior))])
        put('fid.clp_prior_differs', WORDS[len(which('clp', 'differs', prior))])
        claim('CLP either restores a test file exactly, restores a different file or refuses it (other outcomes: %d)' % other, other == 0)
        claim('CLP restores the unmodified control file exactly', out.get(('unmodified', 'clp'), {}).get('outcome') == 'exact')
        claim('the files that CLP restores differently are the leap second, the sentinel date and the millisecond numbers (found: %s)' % cd,
              cd == ['date-sentinel', 'format-msec', 'time-leap-second'])
        claim('the files that CLP refuses are the three whose first bytes are not valid UTF-8 (found: %s)' % cr,
              cr == ['binary-file', 'latin1-first-line', 'utf8-split-4096'])
        for i in cd:
            o = out[(i, 'clp')]
            put('fid.clp.%s.lines' % i, fmt(o.get('diff_lines', 0), 0)); put('fid.clp.%s.of' % i, fmt(o.get('src_lines', 0), 0))
        claim('on the prior files CLP is exact on all but one, which it refuses',
              count('clp', prior) == len(prior) - 1 and which('clp', 'refused', prior) == ['binary-file'])
        np_ = len(prior); cp_ = count('clp', prior)
        put('fid.clp_cell', 'no (%d of the %d test files fixed in advance, %d of all %d)' % (cp_, np_, ce, n))
        # LogReducer
        if has_lr:
            le = count('logreducer', ids)
            kinds = {}
            for i in ids:
                k = out.get((i, 'logreducer'), {}).get('outcome', 'not run')
                kinds[k] = kinds.get(k, 0) + 1
            put('fid.logreducer_exact', le)
            for k in ('differs', 'refused', 'unrestorable', 'crash', 'hang'):
                put('fid.lr_%s' % k, kinds.get(k, 0))
            put('fid.lr_outcomes', listing('%d %s' % (v, {'differs': 'restored differently', 'refused': 'refused', 'exact': 'restored exactly',
                                                              'unrestorable': 'not restorable', 'crash': 'ended by a crash',
                                                              'hang': 'stopped at the time limit'}.get(k, k))
                                               for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])))
            ctl_o = out.get(('unmodified', 'logreducer'), {})
            put('fid.lr_control', ctl_o.get('outcome', '?'))
            put('fid.lr_control_lines', fmt(ctl_o.get('diff_lines', 0), 0))
            beyond = [i for i in ids if out.get((i, 'logreducer'), {}).get('beyond_unmodified')]
            put('fid.lr_beyond', len(beyond))
            lost = [i for i in ids if out.get((i, 'logreducer'), {}).get('outcome') in ('refused', 'unrestorable', 'crash', 'hang')]
            put('fid.lr_lost', len(lost))
            put('fid.logreducer_cell', 'no (%d of %d test files)' % (le, n))
            words = {'differs': 'restored with differences', 'refused': 'refused with an error', 'unrestorable': 'compressed but not restorable',
                     'crash': 'ended by a crash of the tool', 'hang': 'stopped at the time limit', 'exact': 'restored exactly'}
            t = 'With its default settings and one training sample per file, LogReducer restores %s of the %d files byte for byte' % (
                'none' if le == 0 else 'only %d' % le, n)
            if ctl_o.get('outcome') == 'differs':
                t += ('; even in a file that holds the first %s lines of DS-2 without any modification, which is not counted among '
                      'the %d, %s lines come back changed' % (
                          fmt(ctl_o.get('src_lines', 0), 0), n, fmt(ctl_o.get('diff_lines', 0), 0)))
            t += '. '
            rest = [(k, v) for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]) if k != 'exact']
            if len(rest) == 1:
                t += '%s %d files are %s.' % ('All' if rest[0][1] == n else 'The other', rest[0][1], words.get(rest[0][0], rest[0][0]))
            else:
                t += 'Of the %d files, %s.' % (n, listing('%d are %s' % (v, words.get(k, k)) for k, v in rest))
            lp_ = {k: len(which('logreducer', k, prior)) for k in ('exact', 'differs', 'refused')}
            if sum(lp_.values()) == np_:
                t += ' On the %d files that were fixed beforehand, it restores %d, changes %d, and refuses %d.' % (
                    np_, lp_['exact'], lp_['differs'], lp_['refused'])
            cls = {}
            for i in ids:
                for c in out.get((i, 'logreducer'), {}).get('beyond_unmodified') or []:
                    cls[c] = cls.get(c, 0) + 1
            top = [LR_WORDS[c] for c, _ in sorted(cls.items(), key=lambda kv: -kv[1]) if c in LR_WORDS and c != 'other change'][:4]
            if len(top) > 1:
                t += (' In %d files the restored text differs in ways that this unmodified file does not show, for example: %s; and %s.'
                      % (len(beyond), '; '.join(top[:-1]), top[-1]))
            put('fid.lr_paragraph', t)
            put('fid.lr_beyond_classes', '; '.join('%s (%d)' % kv for kv in sorted(cls.items(), key=lambda kv: -kv[1])))
            put('abs.fidelity_sentence', 'HCCLog restores all %d irregular test files; CLP restores %d of the %d fixed in advance.' % (n, cp_, np_))
            put('fid.conclusion_sentence', 'In the fidelity test HCCLog restores all %d files exactly. CLP, which restores all %s logs exactly, restores %d of the %d files that were '
                                           'fixed in advance and none of the %s that were added to isolate its failures; LogReducer restores %s of '
                                           'the %d.' % (n, N['n_datasets'], cp_, np_, WORDS[n - np_], 'none' if le == 0 else str(le), n))
            claim('CLP restores none of the files that were added later', count('clp', post) == 0)
        else:
            put('fid.logreducer_exact', '—'); put('fid.logreducer_cell', 'no (logs of @tab:ratio)')
            put('fid.lr_paragraph', 'LogReducer is not part of this test: it does not restore the logs themselves (@sec:ratio).')
            put('abs.fidelity_sentence', 'HCCLog restores all %d irregular test files; CLP restores %d.' % (n, ce))
            put('fid.conclusion_sentence', 'In the fidelity test HCCLog restores all %d files exactly and CLP %d.' % (n, ce))

    # ---- chunked mode
    def chunk():
        rows = []
        S_ = S5 = A
        for d in ('ds1_kaggle', 'ds5_sis_jul18'):
            whole = S_.get((d, 'hcclog3', 'cli'))
            whole = whole if whole is not None and whole.n else None
            items = []
            if whole:
                items.append((1 << 40, 1, 'one piece', whole))
            for k, x in S_.items():
                m = re.match(r'cli/c(\d+)/j(\d+)$', k[2])
                if k[0] == d and k[1] == 'hcclog3' and m and x.n:
                    items.append((int(m.group(1)), int(m.group(2)), fmt(int(m.group(1)), 0), x))
            for size, jobs, label, x in sorted(items, key=lambda t: (-t[0], t[1])):
                rows.append([LABEL[d], label, str(jobs), fmt(x.ratio, 2) + ('' if x.ok else '†'), cell(fmt(x.comp_mbps, 0), True),
                             cell(fmt(x.decomp_mbps, 0), True), cell(fmt(x.comp_rss_MB, 0), True)])
                key = 'sc.%s.%s_j%d' % (SHORT[d], 'whole' if label == 'one piece' else 'c%d' % size, jobs)
                put(key + '_ratio', fmt(x.ratio, 2)); put(key + '_mbps', fmt(x.comp_mbps, 0), True)
                put(key + '_comp_s', fmt(x.comp_s, 0), True); put(key + '_decomp_s', fmt(x.decomp_s, 0), True)
                put(key + '_decomp_mbps', fmt(x.decomp_mbps, 0), True)
                put(key + '_mem_mb', fmt(x.comp_rss_MB, 0), True); put(key + '_decomp_mem_mb', fmt(x.decomp_rss_MB, 0), True)
                if whole:
                    put(key + '_ratio_loss', fmt(red(x.ratio, whole.ratio), 1))
                    put(key + '_speedup', fmt(whole.comp_s / x.comp_s, 1), True)
                claim('every chunked archive restores the log exactly (%s %s)' % (LABEL[d], label), x.ok)
        T['chunk'] = rows
        d = 'ds1_kaggle'
        whole = S_[(d, 'hcclog3', 'cli')]
        c256 = sorted(((int(k[2].rsplit('j', 1)[1]), S_[k]) for k in S_ if k[0] == d and k[1] == 'hcclog3'
                       and re.match(r'cli/c256/j\d+$', k[2]) and S_[k].n))
        jmax, top = c256[-1]
        put('sc.c256_ratio_loss_pct', fmt(red(top.ratio, whole.ratio), 1)); put('sc.c256_jmax', WORDS[jmax] if jmax < 11 else jmax, True)
        put('sc.c256_jmax_mbps', fmt(top.comp_mbps, 0), True); put('sc.c256_ratio', fmt(top.ratio, 2))
        put('sc.c256_j1_mem_mb', fmt(c256[0][1].comp_rss_MB, 0), True); put('sc.c256_jmax_mem_mb', fmt(top.comp_rss_MB, 0), True)
        # the archive is the same whatever the number of processes, and restoration uses one: all runs measure the same
        put('sc.c256_restore_mem_mb', fmt(max(x.decomp_rss_MB for _, x in c256), 0), True)
        put('sc.c256_jmax_speedup', fmt(whole.comp_s / top.comp_s, 1), True)
        put('sc.c256_same_speedup', fmt(c256[0][1].comp_s / top.comp_s, 1), True)
        put('sc.whole_mem_gb', fmt(whole.comp_rss_MB / 1000, 1), True)
        put('sc.whole_mbps', fmt(whole.comp_mbps, 0), True)
        loss = {}
        for k, x in S_.items():
            m = re.match(r'cli/c(\d+)/j1$', k[2])
            if k[0] == d and k[1] == 'hcclog3' and m and x.n:
                loss[int(m.group(1))] = red(x.ratio, whole.ratio)
        for size, v in loss.items():
            put('sc.c%d_ratio_loss_pct' % size, fmt(v, 1))
        claim('smaller pieces cost more ratio (DS-1)', [loss[k] for k in sorted(loss)] == sorted(loss.values(), reverse=True))
        others = [x.size for k, x in A.items() if k[0] == d and x.n and x.ok and k[1] not in ('hcclog3', 'zpaq')]
        smallest = min((x for k, x in S_.items() if k[0] == d and k[1] == 'hcclog3' and re.match(r'cli/c\d+/j\d+$', k[2]) and x.n),
                       key=lambda x: -x.size)
        put('sc.c64_vs_best_other_pct', fmt(red(smallest.size, min(others)), 1))
        claim('even in the smallest pieces that were run, the archive of DS-1 is smaller than that of every other tool except zpaq',
              smallest.size < min(others))
        ppmd = min(x.size for k, x in A.items() if k[0] == d and x.n and x.ok and (k[1] == 'ppmd' or k[1] == '7z' and k[2].startswith('ppmd')))
        claim('the best of these other tools on DS-1 is PPMd', ppmd == min(others))
        z64 = [x for k, x in A.items() if k[0] == d and k[1] == 'zpaq' and re.match(r'5(:|$)', k[2]) and x.n]       # blocks of 64 MiB
        c64 = [x for k, x in S_.items() if k[0] == d and k[1] == 'hcclog3' and re.match(r'cli/c64/j\d+$', k[2]) and x.n]
        if z64 and c64:
            z64 = min(z64, key=lambda x: x.size)
            put('sc.zpaq64_vs_c64_pct', fmt(red(z64.size, c64[0].size), 1)); put('sc.zpaq64_ratio', fmt(z64.ratio, 2))
            put('sc.whole_vs_zpaq64_pct', fmt(red(whole.size, z64.size), 1))
            claim('on DS-1 zpaq with blocks of 64 MiB is ahead of HCCLog in pieces of 64 MiB and behind HCCLog in one piece',
                  whole.size < z64.size < c64[0].size)
        z256 = min((x for k, x in A.items() if k[0] == d and k[1] == 'zpaq' and re.match(r'58(:|$)', k[2]) and x.n), key=lambda x: x.size, default=None)
        if z256 and z64:
            g = 100.0 * (z256.size / whole.size - 1)                        # zpaq's archive against that of HCCLog in one piece
            put('r.ds1.zpaq_blocks_note', ' On DS-1 the result depends on the size of the blocks. %s With still larger blocks zpaq would probably be ahead of the '
                'default configuration on this log as well.' % (
                    'In blocks of 64 MiB the archive of zpaq is %s%% larger than that of HCCLog; in blocks of 256 MiB, the largest for which our machine has '
                    'enough memory, it is %s.' % (fmt(100.0 * (z64.size / whole.size - 1), 1), larger(g)) if abs(g) < 1 else
                    'Blocks of 256 MiB, the largest for which our machine has enough memory, make the archive of zpaq %s%% smaller than blocks of 64 MiB do; '
                    'that of HCCLog is still %s%% smaller.' % (fmt(red(z256.size, z64.size), 1), fmt(red(whole.size, z256.size), 1))))
            claim('on DS-1 zpaq with blocks of 256 MiB is behind HCCLog in one piece or level with it', g > -1)
        else:
            put('r.ds1.zpaq_blocks_note', '')
        if z64 and c64:
            put('sc.zpaq_pieces', 'with %s, the archive of zpaq is %s%% smaller than that of HCCLog, and with 64 MiB for both, %s%%' %
                ((('256 MiB for the pieces of HCCLog and the blocks of zpaq', fmt(red(z256.size, top.size), 1)) if z256 else
                  ('pieces of 256 MiB and blocks of 64 MiB', fmt(red(z64.size, top.size), 1))) + (N['sc.zpaq64_vs_c64_pct'],)))
            claim('on DS-1 zpaq is ahead of HCCLog in pieces of 256 MiB, also with blocks of 256 MiB if they were run', all(z.size < top.size for z in (z64, z256) if z))
        claim('with pieces of 256 MiB the speed grows with the number of processes (DS-1)',
              all(a_[1].comp_s > b_[1].comp_s for a_, b_ in zip(c256, c256[1:])))
        d5 = 'ds5_sis_jul18'
        c5 = sorted(((int(k[2].rsplit('j', 1)[1]), S5[k]) for k in S5 if k[0] == d5 and k[1] == 'hcclog3'
                     and re.match(r'cli/c256/j\d+$', k[2]) and S5[k].n))
        if c5:
            j5, x5 = c5[-1]
            put('sc.ds5.c256_jobs', WORDS[j5] if j5 < 11 else j5, True)
            put('sc.ds5.c256_comp_s', fmt(x5.comp_s, 0), True); put('sc.ds5.c256_decomp_s', fmt(x5.decomp_s, 0), True)
            put('sc.ds5.c256_mbps', fmt(x5.comp_mbps, 0), True); put('sc.ds5.c256_mem_mb', fmt(x5.comp_rss_MB, 0), True)
            put('sc.ds5.c256_ratio', fmt(x5.ratio, 2))
            fast = lambda v: 'as fast' if abs(v - 1) < 0.05 else '%s times as fast' % fmt(v, 1)
            for key, x in (('clp3', get(d5, 'clp', '3')), ('z3', get(d5, 'zstd', '3'))):                # what is as fast with one process
                put('sc.ds5.%s_fast' % key, fast(x5.comp_s / x.comp_s), True); put('sc.ds5.%s_size' % key, fmt(x.size / x5.size, 1))
            r5 = {}
            for k, x in S5.items():
                m = re.match(r'cli/c(\d+)/j\d+$', k[2])
                if k[0] == d5 and k[1] == 'hcclog3' and m and x.n:
                    r5[int(m.group(1))] = x.ratio
                    put('sc.ds5.c%s_ratio' % m.group(1), fmt(x.ratio, 2))
            rng('sc.ds5.ratio_by_piece', list(r5.values()), 2)
            put('sc.ds5.piece_spread_pct', fmt(100.0 * (max(r5.values()) / min(r5.values()) - 1), 1))
            put('sc.ds1.piece_spread_pct', fmt(100.0 * (max(S_[k].ratio for k in S_ if k[0] == d and k[1] == 'hcclog3' and re.match(r'cli/c\d+/j1$', k[2]))
                                                           / min(S_[k].ratio for k in S_ if k[0] == d and k[1] == 'hcclog3' and re.match(r'cli/c\d+/j1$', k[2])) - 1), 1))
            claim('on DS-5 the ratio grows with the piece size, and by less than on DS-1',
                  [r5[k] for k in sorted(r5)] == sorted(r5.values()) and
                  float(N['sc.ds5.piece_spread_pct']) < float(N['sc.ds1.piece_spread_pct']))
        claim('the size of a chunked archive does not depend on the number of processes',
              len({x.size for n_, x in c256}) == 1)

    def tools():
        """Table of the compressors: versions from env.json, settings from the rows that exist."""
        lib = env.get('libraries', {})
        seven = (env.get('tools', {}).get('7z') or '').split(' (')[0].split(' :')[0] or '7-Zip'
        def params(codec, test=lambda q: True, logs=None):
            return {k[2] for k, x in A.items() if k[1] == codec and x.n and test(k[2]) and (logs is None or k[0] in logs)}
        def levels(codec, word, pattern=r'\d+$'):
            """'levels 1 to 22 on DS-3; 1, 3, 6 on the other logs' from the plain levels that were run."""
            per = {d: sorted(int(q) for q in params(codec, lambda q: re.match(pattern, q), [d])) for d in names}
            per = {d: v for d, v in per.items() if v}
            full = max(per.values(), key=len)
            rest = sorted(set(x for d, v in per.items() if v != full and d != 'ds5_sis_jul18' for x in v))
            span = lambda v: '%d to %d' % (v[0], v[-1]) if v == list(range(v[0], v[-1] + 1)) and len(v) > 2 else ', '.join(map(str, v))
            where = [LABEL[d] for d, v in per.items() if v == full]
            t = '%s %s' % (word, span(full))
            if rest and rest != full:
                t += ' on %s; %s on the other logs' % (listing(where), span(rest))
            return t
        def where(codec, q):
            """' on DS-2, DS-3, ...' if the setting was not run on every log that is not huge, else ''"""
            on = [d for d in names if (d, codec, q) in A and A[(d, codec, q)].n and d != 'ds5_sis_jul18']
            return '' if len(on) == len([d for d in names if d != 'ds5_sis_jul18']) else ' on ' + listing(LABEL[d] for d in on)
        rows = []
        rows.append(['gzip', 'zlib %s' % lib.get('zlib', '?'), levels('gzip', 'levels')])
        rows.append(['bzip2', 'libbzip2 %s' % lib.get('libbz2', '?'), levels('bzip2', 'levels')])
        t = levels('xz', 'presets')
        if params('xz', lambda q: q.endswith('e')):
            t += '; preset %s with the extreme flag' % listing(sorted(q[:-1] for q in params('xz', lambda q: q.endswith('e'))))
        rows.append(['xz', 'liblzma %s' % lib.get('liblzma', '?'), t])
        t = levels('zstd', 'levels')
        for q in sorted(params('zstd', lambda q: re.match(r'\d+L\d+$', q)), key=lambda q: int(q.split('L')[0])):
            lv, w = q.split('L'); w = int(w)
            t += '; level %s with a window of %s' % (lv, '%d GiB' % (1 << (w - 30)) if w >= 30 else '%d MiB' % (1 << (w - 20)))
        th = sorted(params('zstd', lambda q: re.match(r'\d+T\d+$', q)), key=lambda q: int(q.split('T')[0]))
        if th:
            t += '; level%s %s with %s threads' % ('s' if len(th) > 1 else '', listing(q.split('T')[0] for q in th), WORDS[int(th[0].split('T')[1])])
        rows.append(['Zstandard', 'libzstd %s through python-zstandard %s' % (lib.get('libzstd', '?'), lib.get('zstandard', '?')), t])
        rows.append(['Brotli', 'Brotli %s' % lib.get('brotli', '?'), levels('brotli', 'qualities') + '; window of 16 MiB'])
        pp = sorted(params('7z', lambda q: q.startswith('ppmd')), key=lambda q: [int(x) for x in q.split(':')[1:]])
        mem = lambda m: '%d GiB' % (int(m) // 1024) if int(m) % 1024 == 0 else '%s MiB' % m
        t = listing('order %s with a model of %s' % (q.split(':')[1], mem(q.split(':')[2])) for q in pp)
        impl = seven
        if params('ppmd'):
            impl += '; pyppmd %s [@pyppmd]' % lib.get('pyppmd', '?')
            t += '; through the library, %s' % listing('order %s with %s%s' % (q.split(':')[1], mem(q.split(':')[2]), where('ppmd', q))
                                                       for q in sorted(params('ppmd')))
        rows.append(['PPMd (variant H)', impl, t])
        lz = params('7z', lambda q: q.startswith('lzma2'))
        if lz:
            rows.append(['LZMA2 (7-Zip)', seven, 'level 9 (ultra)' + ''.join(
                '; with %s%s' % ('%s threads' % WORDS[int(q.split('mt')[1])] if 'mt' in q else 'one thread', where('7z', q)) for q in sorted(lz, reverse=True))])
        zq = params('zpaq')
        if zq:
            plain = sorted(q for q in zq if re.match(r'\d$', q))
            t = 'method%s %s' % ('s' if len(plain) > 1 else '', listing(plain)) if plain else ''
            frag = {q for q in zq if ':f' in q}
            claim('zpaq was run with fragments of the default size or of 1 MiB', all(':f10' in q for q in frag))
            if any(re.match(r'5:f10$', q) for q in frag):
                t += '; method 5 with fragments of 1 MiB'
            for b_ in sorted({int(m.group(1)) for q in zq for m in [re.match(r'5(\d+)', q)] if m}):
                on = {d: sorted(int(m.group(1)) for q in params('zpaq', lambda q: q.startswith('5%d' % b_), [d]) for m in [re.search(r':mt(\d+)', q)] if m) for d in names}
                on = {d: v for d, v in on.items() if params('zpaq', lambda q: q.startswith('5%d' % b_), [d]) and params('zpaq', lambda q: q == '3', [d])}
                t += '' if not on else '; the same with blocks of %d MiB on %s' % (1 << b_, listing(LABEL[d] + (' (%s threads)' % WORDS[v[-1]] if v else '') for d, v in on.items()))
            for d in names:                     # a log on which no other method was run
                q = params('zpaq', logs=[d])
                if q and all(re.match(r'5\d*:f10', x) for x in q):
                    how = sorted((1 << int(re.match(r'5(\d*)', x).group(1) or 6), int((re.search(r':mt(\d+)', x) or [0, 1])[1])) for x in q)
                    t += '; on %s only method 5 with fragments of 1 MiB, with blocks of %s' % (LABEL[d], ' and of '.join(
                        '%d MiB (%s thread%s)' % (b_, WORDS[n_], '' if n_ == 1 else 's') for b_, n_ in how))
            ver = (env.get('tools', {}).get('zpaq') or 'zpaq ?').split(' ')
            rows.append(['zpaq', 'zpaq %s [@zpaq]' % (ver[1] if len(ver) > 1 else '?'), t])
        T['tools_gp'] = rows
        d5 = 'ds5_sis_jul18'
        if d5 in names:
            mem_ = lambda m: '%d GiB' % (int(m) // 1024) if int(m) % 1024 == 0 else '%s MiB' % m
            parts = []
            q = sorted(int(x) for x in params('gzip', lambda x: x.isdigit(), [d5]))
            if q:
                parts.append('gzip at level%s %s' % ('s' if len(q) > 1 else '', listing(str(x) for x in q)))
            for codec, word in (('bzip2', 'bzip2 at level'), ('xz', 'xz at preset'), ('brotli', 'Brotli at quality')):
                q = sorted(int(x) for x in params(codec, lambda x: x.isdigit(), [d5]))
                if q:
                    parts.append('%s %s' % (word, listing(str(x) for x in q)))
            q = sorted(int(x) for x in params('zstd', lambda x: x.isdigit(), [d5]))
            qt = sorted(params('zstd', lambda x: re.match(r'\d+T\d+$', x), [d5]), key=lambda x: int(x.split('T')[0]))
            if q or qt:
                t = 'Zstandard'
                if q:
                    t += ' at level%s %s' % ('s' if len(q) > 1 else '', listing(str(x) for x in q))
                if qt:
                    t += '%s at level %s with %s threads' % (' and' if q else '', listing(x.split('T')[0] for x in qt), WORDS[int(qt[0].split('T')[1])])
                parts.append(t)
            for x in sorted(params('7z', lambda x: x.startswith('lzma2'), [d5])):
                parts.append('LZMA2 at its ultra level' + (' with %s threads' % WORDS[int(x.split('mt')[1])] if 'mt' in x else ''))
            for x in sorted(params('7z', lambda x: x.startswith('ppmd'), [d5])):
                parts.append('PPMd of order %s with a model of %s' % (x.split(':')[1], mem_(x.split(':')[2])))
            count5 = sum(len(params(c, logs=[d5])) for c in ('gzip', 'bzip2', 'xz', 'zstd', 'brotli', 'ppmd', '7z'))
            put('ds5.short_list_sentence', (' On DS-5, on which every run is long, only the following settings were run: %s.' % (
                '; '.join(parts[:-1]) + '; and ' + parts[-1] if len(parts) > 1 else '; '.join(parts))) if count5 <= 10 else '')
            claim('on DS-5 only a short list of general-purpose settings was run', count5 <= 10)
        else:
            put('ds5.short_list_sentence', '')
        hp = params('hcclog3')
        back = []
        if 'zstd:3' in hp or 'zstd:19' in hp:
            back.append('Zstandard level%s %s' % ('s' if {'zstd:3', 'zstd:19'} <= hp else '', listing(q.split(':')[1] for q in ('zstd:3', 'zstd:19') if q in hp)))
        back += ['xz preset %s' % q.split(':')[1] for q in sorted(hp) if re.match(r'xz:\d+$', q)]
        pieces = sorted({int(m.group(1)) for q in hp for m in [re.search(r'/c(\d+)/', q)] if m})
        procs = sorted({int(m.group(1)) for q in hp for m in [re.search(r'/j(\d+)$', q)] if m})
        t = 'default (Zstandard level 10); ' + '; '.join(back)
        if pieces:
            t += '; pieces of %s MiB with %s' % (listing(fmt(x, 0) for x in pieces), '%s processes' % listing((str(x) for x in procs), 'or') if len(procs) > 1 else '%d process' % procs[0])
        T['tools_hcclog'] = [['HCCLog', 'version %s, Python %s' % (env.get('tools', {}).get('hcclog3', {}).get('version', '?'), env.get('python', '?')), t]]
        vers = {}
        for ms in metas.values():
            for m in ms:
                vers.update(m.get('tools') or {})
        extra = []
        cp = sorted(int(q) for q in params('clp', lambda q: q.isdigit()))
        if cp:
            extra.append(['CLP', 'version %s, its program for unstructured text' % (vers.get('clp') or 'CLP ?').replace('CLP ', ''),
                          'levels %s of its Zstandard back-end (%s is its default); built-in parsing rules, no schema file' % (
                              listing(str(v) for v in cp), '3' if 3 in cp else '?')])
        lp = params('logreducer')
        if lp:
            v = (vers.get('logreducer') or '')
            commit = v.split(' + ')[0].replace('LogReducer ', '')[:7] or '?'
            zip7 = next((x.strip() for x in v.split(',') if '7-Zip' in x), seven)
            sd = sorted({int(m.group(1)) for q in lp for m in [re.search(r'seed(\d+)$', q)] if m and not q.startswith('best')})
            extra.append(['LogReducer', 'commit %s of its repository with a one-line correction; %s' % (commit, zip7),
                          ('default settings, with %s training samples (seeds %s)' % (WORDS[len(sd)], listing(str(x) for x in sd))
                           if sd else 'default settings') + ('; other settings in an exploration (@sec:threats)' if explored else '')])
        for tool, name in NEWER:
            if params(tool):
                extra.append([name, NEWER_TEXT[tool][0], NEWER_TEXT[tool][1]])
        T['tools'] = T['tools_gp'] + extra + T['tools_hcclog']

    def scaling():
        """Time and memory against the size of the log: prefixes of DS-1, as one piece and in pieces."""
        files = [j for _, j in js(res, 'scaling*.json') if j.get('dataset') == 'ds1_kaggle']
        one = next(j for j in files if not j.get('opts')); rows = sorted(one['rows'], key=lambda r: r['bytes'])
        f = one['fit_per_GB']
        put('sc.time_per_gb_s', fmt(f['comp_s']['b'], 1), True); put('sc.time_r2', '%.3f' % f['comp_s']['r2'], True)
        put('sc.mem_per_gb', fmt(f['comp_rss_MB']['b'] * MIB / 1000, 2), True); put('sc.mem_r2', '%.3f' % f['comp_rss_MB']['r2'], True)
        r2 = (f['comp_s']['r2'], f['comp_rss_MB']['r2'])
        put('sc.r2_text', 'above 0.999 for both' if min(r2) > 0.999 else '%.3f and %.3f' % r2, True)
        put('sc.decomp_mem_per_gb', fmt(f['decomp_rss_MB']['b'] * MIB / 1000, 2), True)
        put('sc.decomp_time_per_gb_s', fmt(f['decomp_s']['b'], 1), True)
        put('sc.n_prefixes', WORDS[len(rows)]); put('sc.prefix_min_mb', fmt(rows[0]['bytes'] / 1e6, 0)); put('sc.prefix_max_gb', fmt(rows[-1]['bytes'] / 1e9, 1))
        speed = [r['bytes'] / 1e6 / r['comp_s'] for r in rows]
        rng('sc.speed', speed, 0, True)
        rng('sc.ratio_by_prefix', [r['bytes'] / r['out_size'] for r in rows], 1)
        put('sc.ratio_first', fmt(rows[0]['bytes'] / rows[0]['out_size'], 1)); put('sc.ratio_last', fmt(rows[-1]['bytes'] / rows[-1]['out_size'], 1))
        claim('the ratio grows with every doubling of the prefix of DS-1',
              all(a['bytes'] / a['out_size'] < b['bytes'] / b['out_size'] for a, b in zip(rows, rows[1:])))
        claim('time and memory of the one-piece mode are linear in the size of the log (r2 above 0.99)',
              f['comp_s']['r2'] > 0.99 and f['comp_rss_MB']['r2'] > 0.99)
        if 'ds5_sis_jul18' in names:
            need, share = one_piece_ds5()
            put('sc.ds5_whole_mem_gb', fmt(need, 0), True)
            pct = fmt(100.0 * share, 0)
            put('sc.ds5_pieces_only', ', %s%% of what the measurement machine has, so this log was compressed in pieces only'
                % ('{?%s?}' % pct if PROV else pct) if share > 0.5 else '; it was compressed in pieces only')
        ch = next((j for j in files if j.get('opts')), None)
        if ch:
            crows = sorted(ch['rows'], key=lambda r: r['bytes'])
            big = [r for r in crows if r['bytes'] > 1.1 * 256 * 2 ** 20 * 4] or crows
            worst = max(r['comp_rss_MB'] * MIB for r in crows); jobs = int(re.search(r'--jobs[ =](\d+)', ch['opts']).group(1))
            put('sc.chunk_mem_mb_max', fmt(worst, 0), True); put('sc.chunk_mem_jobs', WORDS[jobs])
            put('sc.chunk_mem_mb_min', fmt(min(r['comp_rss_MB'] * MIB for r in crows), 0), True)
            x5 = get('ds5_sis_jul18', 'hcclog3', 'cli/c256/j%d' % jobs)
            claim('in pieces of 256 MiB the shortest prefix of DS-1, which is smaller than one piece, needs the least memory, and DS-5 no more than all of DS-1',
                  crows[0]['bytes'] < 256 * 2 ** 20 and crows[0]['comp_rss_MB'] == min(r['comp_rss_MB'] for r in crows) and x5.comp_rss_MB <= worst)
            put('sc.chunk_mem_total_gb', fmt(worst * jobs / 1000, 1), True)
            put('sc.chunk_opts', ch['opts'])
            claim('in pieces, the memory of the largest process does not grow with the log (within 15%) once the log exceeds the pieces',
                  max(r['comp_rss_MB'] for r in big) < 1.15 * min(r['comp_rss_MB'] for r in big))

    def composition():
        logs = {}
        put('co.prefix_note', '')
        for _, j in js(res, 'composition*.json'):
            for n, e in j['logs'].items():
                if n == 'ds5_prefix':
                    n = 'ds5_sis_jul18'
                    put('co.prefix_note', ' For DS-5 the first %.1f GB of the log were used (asterisk).' % (e['in_size'] / 1e9))
                logs[n] = e
        order = [d for d in DATASETS if d[0] in logs]
        star = lambda d: d[1] + ('*' if logs[d[0]]['in_size'] < FULL_SIZE.get(d[0], 0) else '')
        names_ = [('request', 'Request line'), ('host', 'Client host'), ('referrer', 'Referrer'), ('agent', 'User agent'),
                  ('size', 'Response size'), ('time', 'Timestamp'), ('status', 'Status'), ('other', 'Other')]
        rows = []
        for key, label in names_:
            rows.append([label] + ['—' if key in ('referrer', 'agent') and d[5] == 'S0' else
                                   '%.1f' % logs[d[0]]['share_pct'][key] for d in order])
            for d in order:
                put('co.%s.%s' % (d[2], key), '%.1f' % logs[d[0]]['share_pct'][key])
        T['composition'] = rows
        T['composition_logs'] = [[star(d) for d in order]]
        rng('co.request', [logs[d[0]]['share_pct']['request'] for d in order], 0)
        rng('co.distinct', [logs[d[0]]['distinct_text_share_pct'] for d in order], 0)
        two = [d[0] for d in order if d[0] in ('ds2_apache', 'ds5_sis_jul18')]; rest = [d[0] for d in order if d[0] not in two]
        rng('co.distinct_other', [logs[d]['distinct_text_share_pct'] for d in rest], 0)
        claim('the text of distinct values has a larger share of the archive on DS-2 and DS-5 than on the other logs, and is about half of it there',
              len(two) == 2 and min(logs[d]['distinct_text_share_pct'] for d in two) > 1.5 * max(logs[d]['distinct_text_share_pct'] for d in rest) and
              all(40 < logs[d]['distinct_text_share_pct'] < 60 for d in two))
        for d in order:
            put('co.%s.distinct' % d[2], '%.0f' % logs[d[0]]['distinct_text_share_pct'])
        top = max(order, key=lambda d: logs[d[0]]['distinct_text_share_pct'])
        claim('the text of distinct values makes up more than half of the archive of DS-2', logs['ds2_apache']['distinct_text_share_pct'] > 50)
        claim('the text of distinct values has its largest share on DS-2 and its smallest on the NASA logs',
              top[0] == 'ds2_apache' and min(order, key=lambda d: logs[d[0]]['distinct_text_share_pct'])[0] in ('ds3_nasa_aug95', 'ds4_nasa_jul95'))
        rng('co.host', [logs[d[0]]['share_pct']['host'] for d in order], 0)
        rng('co.size', [logs[d[0]]['share_pct']['size'] for d in order], 0)
        lines = {k: v['lines']['parsed'] for _, j in js(res, 'field_stats*.json') for k, v in (j.get('logs') or {}).items()}
        whole = [d[0] for d in order if logs[d[0]]['in_size'] == FULL_SIZE[d[0]]]
        bits = {k: 8.0 * logs[k]['groups']['size'] / lines[k] for k in whole}
        rng('co.size_bits', list(bits.values()), 1); put('co.whole_logs', listing(LABEL[k] for k in whole)); put('co.whole_n', WORDS[len(whole)])
        rng('co.ts_status', [logs[d[0]]['share_pct']['time'] + logs[d[0]]['share_pct']['status'] for d in order], 0)
        rng('co.text', [logs[d[0]]['share_pct']['request'] + logs[d[0]]['share_pct']['host'] + logs[d[0]]['share_pct']['referrer']
                        + logs[d[0]]['share_pct']['agent'] for d in order], 0)

    def verbatim():
        j = next(x for _, x in js(res, 'verbatim*.json'))
        over = [e['variants']['all']['hcclog_vs_backend_pct'] for e in j['logs'].values()]
        half = [-e['variants']['half']['hcclog_vs_backend_pct'] for e in j['logs'].values()]
        rng('fb.overhead', over, 2); rng('fb.half_gain', half, 1)

    for fn in (datasets, environment, protocol, tools, fieldstats, ratio, logtools, newer, fidelity, ds1time, ds5time, slow_settings, fp,
               merge, ablation, composition, chunk, scaling, verbatim):
        block(fn)

    def readme():
        """The paragraph on time and memory of the repository README."""
        g = lambda k: N[k].lstrip('~')
        t = ('Time and memory on DS-1, on %s with %s cores of an %s processor and %s GB of memory: with one process HCCLog '
             'compresses at %s MB/s and restores at %s MB/s, using %s GB. Cut into pieces of 256 MiB and compressed with %s '
             'processes, it reaches %s MB/s with at most %s MB per process, at a ratio of %s. Zstandard at level 19 takes %s times as '
             'long as HCCLog to compress the same log, and xz at preset 6 %s times.' % (
                 g('env.kind'), g('env.cpus'), g('env.cpu'), g('env.ram_gb'), g('t.ds1_mbps'), g('t.ds1_decomp_mbps'), g('m.ds1_gb'),
                 g('sc.c256_jmax'), g('sc.c256_jmax_mbps'), g('sc.c256_jmax_mem_mb'), g('sc.c256_ratio'),
                 g('t.ds1.z19_comp_over_hcc'), g('t.ds1.xz6_comp_over_hcc')))
        if PROV:
            t += (' These times and memory figures are provisional: they were measured on a small virtual machine. Sizes and '
                  'ratios do not depend on the machine.')
        N['readme.timing'] = t

    block(readme)

    for k in [k for k, v in N.items() if str(v).lstrip('~') in ('?', '?%')]:      # a range over no log at all
        del N[k]
    out = {'numbers': dict(sorted(N.items())), 'tables': T, 'missing': MISSING, 'claims_not_supported': FAILED,
           'provisional_timings': PROV, 'results': os.path.basename(os.path.normpath(res))}
    with open(a.out, 'w') as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
        f.write('\n')
    text = []
    for name, rows in T.items():
        text.append('== %s' % name)
        w = [max(len(r[i]) for r in rows if i < len(r)) for i in range(max(len(r) for r in rows))] if rows else []
        for r in rows:
            text.append('  '.join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(r)))
        text.append('')
    text.append('== numbers')
    text += ['%-34s %s' % kv for kv in sorted(N.items())]
    if MISSING:
        text += ['', '== not derived (results missing)'] + ['  ' + m for m in MISSING]
    if FAILED:
        text += ['', '== STATEMENTS OF THE ARTICLE THAT THESE RESULTS DO NOT SUPPORT'] + ['  ' + m for m in FAILED]
    text = '\n'.join(text) + '\n'
    if a.text:
        with open(a.text, 'w') as f:
            f.write(text)
    if a.readme:
        template, target = a.readme.split(':', 1)
        doc = open(template, encoding='utf-8').read()
        doc = re.sub(r'\{\{rows:(\w+)\}\}', lambda m: '\n'.join('| ' + ' | '.join(c.lstrip('~') for c in r) + ' |' for r in T[m.group(1)]), doc)
        unknown = sorted(set(re.findall(r'\{\{([^{}]+)\}\}', doc)) - set(N))
        if unknown:
            sys.exit('derive_numbers.py: the README template uses values that were not derived: ' + ', '.join(unknown))
        doc = re.sub(r'\{\{([^{}]+)\}\}', lambda m: N[m.group(1)].lstrip('~'), doc)
        with open(target, 'w', encoding='utf-8') as f:
            f.write(doc)
    sys.stdout.write(text)


if __name__ == '__main__':
    main()
