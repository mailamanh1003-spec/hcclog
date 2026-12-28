#!/usr/bin/env python3
"""Every number and table of the article, derived from the measurement results.

usage: derive_numbers.py RESULTS_DIR OUT.json [--final] [--text OUT.txt] [--readme TEMPLATE:OUT]
       e.g.  python3 paper/derive_numbers.py benchmarks/results/paper-2026-12 paper/tables.json --text paper/tables.txt

RESULTS_DIR is what benchmarks/run_all.sh leaves behind. Files are recognised by what they contain, not by an exact
name:
  env.json                   the machine, the versions and the protocol of the campaign, and "provisional"
  *.jsonl                    rows of bench.py, sevenzip.py and logtools.py: one line per job and repetition
  ablation_<dataset>.json    ablation.py
  field_stats*.json          field_stats.py
  fidelity*.json             fidelity.py
  merge_probe*.json          merge_probe.py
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
FULL_SIZE = {'ds1_kaggle': 3502440823, 'ds2_apache': 2370789, 'ds3_nasa_aug95': 167813770, 'ds4_nasa_jul95': 205242368,
             'ds5_sis_jul18': 12305443955, 'ds_fp': 20617071}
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


def listing(items):
    """a and b; a, b, and c"""
    items = list(items)
    return ' and '.join(items) if len(items) < 3 else ', '.join(items[:-1]) + ', and ' + items[-1]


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
                if os.path.basename(path).startswith('logtools_') and e['codec'] not in ('clp', 'logreducer'):
                    continue            # HCCLog and the controls, run once more by logtools.py as a cross-check
                rows.setdefault((d, e['codec'], str(e.get('param'))), []).append(e)
    return rows, metas


def js(res, pattern):
    return [(p, json.load(open(p))) for p in sorted(glob.glob(os.path.join(res, pattern)))]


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
    ]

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

    def clp_best(d):
        return family(d, lambda c, p: c == 'clp')

    # ---- datasets and environment
    def datasets():
        rows = []; bpl = []
        fs = {}
        def share(part, whole):
            t = ('%.3f' % (100.0 * part / whole)).rstrip('0').rstrip('.')
            return '>99.999' if t == '100' and part < whole else t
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
                if k[0] != d or not x.n or k[1] in ('clp', 'logreducer'):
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
        t = 'Every configuration is run %s times on each log' % WORDS[R]
        if small and RS != R:
            t += ', %s times on %s, whose runs last seconds or less,' % (WORDS[RS], ' and '.join(LABEL[d] for d in small))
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
            put('ds.%s.mb_per_day' % d[2], fmt(fs[d[0]]['lines']['bytes'] / 1e6 / t['span_days'], 0))
        T['recency'] = rows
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
        for d, label, short, *_ in present:
            col = {}
            for flabel, fkey, test in FAM:
                x, k = family(d, test)
                col[fkey] = x
                if x:
                    put('r.%s.%s' % (short, fkey), fmt(x.ratio, 2)); put('r.%s.%s_setting' % (short, fkey), '%s %s' % (k[1], k[2]))
            x, k = clp_best(d); col['clp'] = x
            if x:
                put('r.%s.clp' % short, fmt(x.ratio, 2)); put('r.%s.clp_level' % short, k[2])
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
            exact = [x.ratio for k, x in col.items() if not k.endswith('_chunked') and x and x.ok]
            best[d] = max(exact) if exact else None
            table[d] = col
        order = [(f[0], f[1]) for f in FAM] + [('CLP', 'clp'), ('LogReducer, default', 'lr'), ('LogReducer, smallest archive obtained', 'lrb'),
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
        beaten = []; ppmd_not_best = []
        for d in names:
            c = table[d]
            others = [c[k] for k in ('gzip', 'bzip2', 'xz', 'zstd', 'brotli', 'ppmd', 'clp', 'lr') if c.get(k) and c[k].ok]
            if c.get('hcc') and any(x.size < c['hcc'].size for x in others):
                beaten.append(d)
            gp = {k: c[k].size for k in ('gzip', 'bzip2', 'xz', 'zstd', 'brotli', 'ppmd') if c.get(k) and c[k].ok}
            if gp and min(gp, key=gp.get) != 'ppmd':
                ppmd_not_best.append('%s (%s)' % (LABEL[d], min(gp, key=gp.get)))
        put('r.beaten_logs', listing(LABEL[d] for d in beaten))
        claim('HCCLog with default settings gives the smallest exact archive on every log except DS-2 (other logs where a '
              'tool that is not HCCLog is ahead: %s)' % listing(LABEL[d] for d in beaten if d != 'ds2_apache'), beaten == ['ds2_apache'])
        claim('PPMd is the strongest general-purpose compressor on every log (exceptions: %s)' % ', '.join(ppmd_not_best), not ppmd_not_best)
        gaps = ['%s on %s' % (k, LABEL[d]) for d in names for k in ('gzip', 'bzip2', 'xz', 'zstd', 'brotli', 'ppmd') if not table[d].get(k)]
        claim('each of the six general-purpose compressors was run on every log (not: %s)' % ', '.join(gaps), not gaps)
        c = table.get('ds2_apache')
        if c:
            claim('on DS-2 PPMd is ahead of HCCLog with Zstandard at levels 10 and 19, and behind HCCLog with xz',
                  c['hcc'].size > c['ppmd'].size and c['hcc19'].size > c['ppmd'].size and c['hccxz'].size < c['ppmd'].size)
        bad = sorted({'%s %s=%s' % (LABEL[k[0]], k[1], k[2]) for k, x in A.items() if x.n and not x.ok and k[1] != 'logreducer'})
        claim('every tool except LogReducer restores every log byte for byte in every run (not: %s)' % bad[:6], not bad)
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
                cell(sd(x.decomp_s, x.decomp_s_sd), True) if x.decomp_s else '—', cell(fmt(x.decomp_mbps, 0), True) if x.decomp_s else '—',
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
        put('m.ds1_share', fmt(100 * h.comp_rss_MB * 1e6 / h.in_size, 0), True)
        if h.stages:
            tot = sum(v for k, v in h.stages.items() if k != 'wall')
            put('t.parse_share_pct', fmt(100 * h.stages['parse'] / tot, 0), True)
            back = next(v for k, v in h.stages.items() if k.startswith('zstd') or k.startswith('xz'))
            put('t.backend_share_pct', fmt(100 * back / tot, 0), True)
        if z:
            put('t.zstd10_mbps', fmt(z.comp_mbps, 0), True); put('t.zstd10_over_hcc', fmt(z.comp_mbps / h.comp_mbps, 1), True)
            put('r.ds1.z10_size_over_hcc', fmt(z.size / h.size, 1))
        others = [(k, x) for k, x in A.items() if k[0] == d and x.n and k[1] != 'hcclog3' and x.comp_s]
        faster = [(k, x) for k, x in others if x.comp_s < h.comp_s]
        put('t.faster_max_ratio', fmt(math.ceil(max(x.ratio for k, x in faster)), 0) if faster else '?', True)
        put('t.faster_list', ', '.join(sorted({k[1] for k, x in faster})))
        claim('on DS-1 no configuration of another tool reaches the ratio of HCCLog with default settings',
              all(x.ratio < h.ratio for k, x in others))
        claim('on DS-1 every configuration faster than HCCLog has less than half its ratio... or at least a lower one',
              all(x.ratio < h.ratio for k, x in faster))
        nasa = [hcc(q)[0] for q in ('ds3_nasa_aug95', 'ds4_nasa_jul95') if hcc(q)[0]]
        if nasa:
            rng('t.nasa_mbps', [x.comp_mbps for x in nasa], 0, True)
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
                    put('t.ds1.%s_decomp_cpu_s' % key, fmt(x.decomp_cpu_s, 1), True)
        x = lr(d)
        if x:
            put('t.ds1.lr_comp_s', fmt(x.comp_s, 0), True); put('t.ds1.lr_comp_over_hcc', fmt(x.comp_s / h.comp_s, 1), True)
        slower = [N.get('t.ds1.%s_comp_over_hcc' % k) for k in ('z19', 'xz6', 'ppmd')]
        claim('on DS-1 Zstandard at level 19, xz at preset 6 and PPMd of order 32 all take longer to compress than HCCLog',
              all(v and float(v.lstrip('~').replace(',', '')) > 1 for v in slower))
        put('t.ds1_decomp_cpu_s', fmt(h.decomp_cpu_s, 1), True)
        pp_ = get(d, '7z', PPMD)
        claim('the restoration of DS-1 by PPMd takes at least half as long as its compression, and more processor time than '
              'that of any other general-purpose compressor',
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
                put('t.restore_wall_sentence', ' In wall-clock time the four need %s s, %s s, %s s, and %s s.' % (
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
    }

    def fp():
        j = next(e for _, x in js(res, 'payload_backends*.json') for n, e in x['logs'].items() if 'fp' in n.lower())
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
    def merge():
        logs = {}
        for _, j in js(res, 'merge_probe*.json'):
            for n, e in j['logs'].items():
                logs[n] = e
        byfile = {'ds1_access.log': 'ds1_kaggle', 'ds2_apache_logs.txt': 'ds2_apache', 'ds3_nasa_aug95.log': 'ds3_nasa_aug95',
                  'ds4_nasa_jul95.log': 'ds4_nasa_jul95', 'fp.log': 'ds_fp', 'ds5_sis_jul18.log': 'ds5_sis_jul18',
                  'ds5_prefix.log': 'ds5_sis_jul18'}
        rows = []; m_str = []; m_idx = []; merged = []; pred = []; refgain = {}; skey = []; d_best = {}
        parts = []; samekey = {}; agentkey = {}
        put('mg.prefix_note', '')
        for d, label, short, _, _, schema in DATASETS:
            e = next((v for n, v in logs.items() if byfile.get(n) == d or n == d), None)
            if not e:
                continue
            if e['in_size'] < FULL_SIZE.get(d, 0):                 # the experiment was made on the beginning of the log
                label += '*'
                put('mg.prefix_note', ' For %s the first %.1f GB of the log were used (asterisk), because the experiment '
                                      'keeps the whole input in memory.' % (label[:-1], e['in_size'] / 1e9))
            v = {r['variant']: r['bytes'] for r in e['rows']}
            both = schema != 'S0'                     # the Common Log Format has no user agent: only the size pair can be merged
            pair = 'both' if both else 'size:'
            ind = v['independent']; s, i, p, dflt = v[pair + ' merged, strings'], v[pair + ' merged, indices'], v[pair + ' predicted'], v['default']
            ch = lambda x: signed(100.0 * (x - ind) / ind)
            rows.append([label, fmt(ind, 0), ch(s), ch(i), ch(p), ch(dflt) if both else '—'])
            size = {k: v['size: ' + k] for k in ('merged, strings', 'merged, indices', 'predicted, request only', 'predicted')}
            parts.append([label] + [ch(x) for x in size.values()] + (
                [ch(v['agent: ' + k]) for k in ('merged, strings', 'merged, indices', 'predicted')] if both else ['—'] * 3))
            best = min(size['merged, strings'], size['merged, indices'])
            samekey[d] = 100.0 * (size['predicted, request only'] - best) / best        # same information: the request alone
            if both:
                best = min(v['agent: merged, strings'], v['agent: merged, indices'])
                agentkey[d] = 100.0 * (v['agent: predicted'] - best) / best
            m_str.append(red(p, s)); m_idx.append(red(p, i)); merged.append(red(s, ind)); pred.append(red(p, ind))
            put('mg.%s.vs_str' % short, fmt(red(p, s), 1)); put('mg.%s.vs_idx' % short, fmt(red(p, i), 1))
            put('mg.%s.default_vs_str' % short, fmt(red(dflt, s), 1)); put('mg.%s.default_vs_idx' % short, fmt(red(dflt, i), 1))
            put('mg.%s.ref_gain' % short, fmt(red(dflt, p), 2)); refgain[d] = red(dflt, p)
            d_best[d] = red(dflt, min(s, i))
            put('mg.%s.default_vs_best_merge' % short, fmt(d_best[d], 1))
            for name in ('size', 'agent'):
                a, bq, c = v['%s: predicted' % name], v['%s: merged, strings' % name], v['%s: merged, indices' % name]
                put('mg.%s.%s_vs_str' % (short, name), '%+.2f' % (100.0 * (a - bq) / bq)); put('mg.%s.%s_vs_idx' % (short, name), '%+.2f' % (100.0 * (a - c) / c))
            put('mg.%s.size_key_status' % short, fmt(red(v['size: predicted'], v['size: predicted, request only']), 2))
            skey.append(red(v['size: predicted'], v['size: predicted, request only']))
        T['merge'] = rows
        T['mergeparts'] = parts
        put('mg.samekey_smaller_logs', listing(LABEL[d] for d, x in samekey.items() if x < 0))
        put('mg.samekey_smaller_max', '%.1f' % max([-x for x in samekey.values() if x < 0] or [0]))
        rng('mg.samekey_larger', [x for x in samekey.values() if x > 0])
        put('mg.samekey_top_log', LABEL[max(samekey, key=samekey.get)])
        rng('mg.agentkey_larger', [x for x in agentkey.values()])
        same = list(samekey.values()) + list(agentkey.values())            # all comparisons in which both have the same key
        put('mg.same_cases', WORDS[len(same)]); put('mg.same_behind', WORDS[sum(x > 0 for x in same)])
        put('mg.same_behind_max', '%.1f' % max(100.0 * x / (100.0 + x) for x in same))   # base: the archive with prediction
        claim('with the request alone as the key, prediction of the size is smaller than merging on DS-1 only',
              [d for d, x in samekey.items() if x < 0] == ['ds1_kaggle'])
        claim('on every log that records it, predicting the user agent gives a slightly larger archive than the better form of merging',
              min(agentkey.values()) > 0 and max(agentkey.values()) < 1)
        rng('mg.margin_str', m_str); rng('mg.margin_idx', m_idx); rng('mg.merged', merged); rng('mg.pred', pred)
        rng('mg.status_key', skey)
        rng('mg.default_vs_best_merge', list(d_best.values()))
        claim('the default configuration gives a smaller archive than either way of merging on every log', min(d_best.values()) > 0)
        claim('the status in the key of the size reduces the archive on every log', min(skey) > 0)
        claim('with its own keys, prediction gives a smaller archive than merging on every log', min(m_str) > 0 and min(m_idx) > 0)
        claim('the lower end of the distance to merging is reached on a log without a referrer',
              min(d_best, key=d_best.get) in ('ds3_nasa_aug95', 'ds4_nasa_jul95'))
        gain = {d: v for d, v in refgain.items() if v > 0.05}; loss = {d: v for d, v in refgain.items() if v < -0.05}
        put('mg.ref_gain_logs', listing([LABEL[d] for d in gain])); rng('mg.ref_gain', list(gain.values()))
        put('mg.ref_loss_logs', listing([LABEL[d] for d in loss])); rng('mg.ref_loss', [-v for v in loss.values()])
        claim('the referrer predictor helps on the three larger logs that record the field and costs a little on DS-2 only',
              len(gain) >= 2 and 'ds2_apache' not in gain and set(loss) == {'ds2_apache'})
        put('mg.default_top_log', LABEL[max(d_best, key=d_best.get)])
        e5 = next((v for n, v in logs.items() if byfile.get(n) == 'ds5_sis_jul18' or n == 'ds5_sis_jul18'), None)
        if e5:
            put('mg.ds5_prefix_gb', fmt(e5['in_size'] / 1e9, 1))
        ahead = lambda name, kind: {d: float(N['mg.%s.%s_vs_%s' % (SHORT[d], name, kind)]) for d in refgain
                                    if float(N['mg.%s.%s_vs_%s' % (SHORT[d], name, kind)]) > 0.05}
        a = ahead('agent', 'idx')
        put('mg.agent_idx_ahead_logs', listing([LABEL[d] for d in a])); rng('mg.agent_idx_ahead', list(a.values()), 1)
        put('mg.agent_idx_ahead_n', WORDS[len(a)])
        b = ahead('size', 'str')
        put('mg.size_str_ahead_logs', listing([LABEL[d] for d in b])); rng('mg.size_str_ahead', list(b.values()), 1)
        claim('merged index pairs beat prediction for the user agent on some logs; merged strings beat prediction for the size on DS-2 only',
              len(a) >= 1 and set(b) == {'ds2_apache'})

    # ---- ablation
    AB_LABEL = {
        'columns only (every field as text)': 'Columns only (every field as text)',
        '+ dictionaries: ident, user, method, protocol': '+ dictionaries for identity, user, method, and protocol',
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
        'ident, user, method, protocol: text': 'Identity, user, method, protocol: text',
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
                              'give them next to the file cache, so that their processor times include paging.' if any_paged else '', True)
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
            put('ab.paging_sentence', (' The first %s rows of @tab:buildup left too little memory for the file cache of the measurement '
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
        cs = [(k, x) for k, x in A.items() if k[1] == 'clp' and x.n]
        multi = sorted({x.n for k, x in cs if x.n > 1})
        once = [d for d in cl if all(x.n == 1 for k, x in cs if k[0] == d)]
        reps_t = ' The runs of CLP were '
        if multi and len(multi) == 1:
            reps_t += 'repeated %s times' % WORDS[multi[0]] + (', except on %s, where they were made once' % listing(LABEL[d] for d in once) if once else '')
        elif not multi:
            reps_t += 'made once'
        else:
            reps_t += 'repeated %s times' % listing(str(x) for x in multi)
        put('clp.speed_clause', ', and at its default level it compresses DS-1 %s times as fast as HCCLog' % fmt(h.comp_s / c3.comp_s, 1)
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
            t += ' It was not run on %s, because it needs about three times the size of a log as scratch space, more than the measurement machine had free.' % listing(LABEL[d] for d in rest)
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
                            'the other, on the same blocks as with four threads; the archive is the same and only the time is longer.'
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
                t += '; even in the unmodified sample, which is not counted among the %d, %s of the %s lines come back changed' % (
                    n, fmt(ctl_o.get('diff_lines', 0), 0), fmt(ctl_o.get('src_lines', 0), 0))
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
                t += (' In %d files the restored text differs in ways that the unmodified sample does not show, for example: %s; and %s.'
                      % (len(beyond), '; '.join(top[:-1]), top[-1]))
            put('fid.lr_paragraph', t)
            put('fid.lr_beyond_classes', '; '.join('%s (%d)' % kv for kv in sorted(cls.items(), key=lambda kv: -kv[1])))
            put('abs.fidelity_sentence', 'HCCLog restores all %d irregular test files; CLP restores %d of the %d fixed in advance and none of the %s '
                                         'added to isolate its failures.' % (n, cp_, np_, WORDS[n - np_]))
            put('fid.conclusion_sentence', 'In the fidelity test HCCLog restored all %d files exactly. CLP restored %d of the %d files that were '
                                           'fixed in advance and none of the %s that were added to isolate its failures; LogReducer restored %s of '
                                           'the %d.' % (n, cp_, np_, WORDS[n - np_], 'none' if le == 0 else str(le), n))
            claim('CLP restores none of the files that were added later', count('clp', post) == 0)
        else:
            put('fid.logreducer_exact', '—'); put('fid.logreducer_cell', 'no (logs of @tab:ratio)')
            put('fid.lr_paragraph', 'LogReducer is not part of this test: it does not restore the logs themselves (@sec:ratio).')
            put('abs.fidelity_sentence', 'HCCLog restores all %d irregular test files; CLP restores %d.' % (n, ce))
            put('fid.conclusion_sentence', 'In the fidelity test HCCLog restored all %d files exactly and CLP %d.' % (n, ce))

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
        others = [x.size for k, x in A.items() if k[0] == d and x.n and x.ok and k[1] != 'hcclog3']
        smallest = min((x for k, x in S_.items() if k[0] == d and k[1] == 'hcclog3' and re.match(r'cli/c\d+/j\d+$', k[2]) and x.n),
                       key=lambda x: -x.size)
        put('sc.c64_vs_best_other_pct', fmt(red(smallest.size, min(others)), 1))
        claim('even in the smallest pieces that were run, the archive of DS-1 is smaller than that of every other tool',
              smallest.size < min(others))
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
            t += '; level%s %s with %s threads' % ('s' if len(th) > 1 else '', listing(q.split('T')[0] for q in th), th[0].split('T')[1])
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
                '; with %s%s' % ('%s threads' % q.split('mt')[1] if 'mt' in q else 'one thread', where('7z', q)) for q in sorted(lz, reverse=True))])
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
            put('ds5.short_list_sentence', (' On DS-5, on which every run is long, only the following settings were run: %s.' % '; '.join(parts)) if count5 <= 10 else '')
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
            t += '; pieces of %s MiB with %s' % (listing(fmt(x, 0) for x in pieces), '%d to %d processes' % (procs[0], procs[-1]) if len(procs) > 1 else '%d process' % procs[0])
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
        for d in order:
            put('co.%s.distinct' % d[2], '%.0f' % logs[d[0]]['distinct_text_share_pct'])
        top = max(order, key=lambda d: logs[d[0]]['distinct_text_share_pct'])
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

    for fn in (datasets, environment, protocol, tools, fieldstats, ratio, logtools, fidelity, ds1time, ds5time, slow_settings, fp, merge,
               ablation, composition, chunk, scaling, verbatim):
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
