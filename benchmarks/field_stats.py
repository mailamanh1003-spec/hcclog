#!/usr/bin/env python3
"""Why the HCCLog encoders work: measured statistics of the fields of an access log.

usage:
  field_stats.py --out results/field_stats.json [--txt results/field_stats.txt] [--tool ../hcclog.py]
                 [--check] [--max-bytes N] ds3_nasa_aug95=data/ds3_nasa_aug95.log [<name>=<log> ...]
  field_stats.py --out results/field_stats.json --txt results/field_stats.txt     (no log: only rewrite the text)

Every <name>=<log> is read once and its statistics are stored under <name> in the JSON file --out. Entries that
the file already holds under other names are kept, so the logs can be measured one at a time; --txt writes all
entries of the JSON file as text tables. Nothing here is a timing: every number is a count or is computed from
counts and is the same on every machine. Only the "meta" record of an entry also notes how long the run took
and its peak memory. With --check both include the check, which needs several times the memory. The memory is
the peak of the process, so it is recorded for the first log of a call only: measure one log per call.

The file is cut into lines and the lines into fields by the tool's own parser (hcclog.parse_line and the test
that the timestamp is reproduced, in the loop of hcclog._read_columns), so a line is "parsed" here exactly when
HCCLog stores it field by field. All statistics are over the parsed lines.

  a. lines      bytes, lines, parsed lines per schema, verbatim lines and their share of the bytes; first and
                last timestamp; the differences between the timestamps of successive parsed lines by class
                (negative, 0, 1, 2..254, 255 or more), and the escapes that the unsigned one-byte code (delta8)
                and the signed one (sdelta8) need for the whole file, counted as the tool counts them (the first
                line, whose difference is taken from zero, included).
  b. bytes      how the bytes of the parsed lines divide into the fields and into the separators that the schema
                implies: the blanks between fields, the two blanks at which the request of a Combined line is cut
                into method, URL and protocol, brackets, quotes and line endings. In the Common Log Format the
                request is one field and its blanks belong to it. The parts add up to the bytes of the parsed
                lines; the script stops if they do not.
  c. fields     per field: distinct values, values that occur once, and the order-0 empirical entropy
                H(Y) = - sum p(y) log2 p(y) in bits per line that carries the field, p being the relative
                frequency in the file (plug-in estimate). Also the most frequent value of the field and the
                lines that carry it (the client address itself is not copied into the results), and for the
                status its most frequent values, since the status is what separates the full responses to a
                request from the empty ones.
  d. keys       per pair "field | key": the conditional empirical entropy
                H(Y | K) = - sum p(k, y) log2 p(y | k) = H(K, Y) - H(K)
                for the predictors of the tool (size | request and status, user agent | host, referrer | host),
                for the size keyed by the request without the status, and for keys that the tool does not use:
                controls that should explain little (size | host, size | status, user agent | request,
                referrer | status), the referrer keyed by the request, and "previous line", a constant key, for
                which H(Y | K) = H(Y). The request is what the tool puts into the key of the size: method and URL
                in a Combined line, the whole request in a Common Log Format line. User agent and referrer exist
                only in Combined lines.
  e. predictor  what the adaptive last-value predictor (hcclog.predict) does with the same pair: lines predicted
                correctly (hit: the flag is 1), lines whose key occurs for the first time (new key), lines whose
                key is known but whose value differs from the one seen last with it (changed). With a constant
                key the predictor proposes the value of the previous line. For the hits also how far back the
                predictor reaches: the number of lines between a hit and the line whose value it repeats (the
                latest earlier line with the same key), by powers of ten. Lines here are the lines that carry
                the field. A coder that only looks back over a window cannot find what lies beyond it.
  f. host       the recency rank of the client host as the tool's coder sees it: lines at rank 0, at rank 1..15,
                at rank 16..254, and escaped (the host is not among the 255 most recently seen distinct hosts);
                and the escape share for lists of 15, 63, 255, 1023 and 4095 hosts and for an unbounded list.

How to read d and e. H(Y | K) is the plug-in estimate: it measures what a coder could reach that already knew how
often every pair of key and value occurs in the file. It is biased low, and the more so the more keys there are.
A key that occurs on one line contributes exactly zero, whatever value it has, so a key that cuts the lines into
many small groups looks informative even when it is not: with the line number as the key, H(Y | K) is zero for
every field. Each conditional entropy is therefore reported together with the share of lines whose key occurs only
once, and with the same entropy per line whose key occurs at least twice (the lines that can contribute). What
an encoder really obtains is in e: it has to pay for every new key with a literal, so its hit rate is not
flattered by rare keys. The row "previous line" shows what the predictor obtains without any key.

Memory. One pass over the file. Per parsed line the script keeps only dictionary indices in arrays (host, status
and size, and the request or the method, URL, referrer and user agent: 17 to 29 bytes), the timestamps as runs of
equal values, and for the remaining fields one counter per distinct value. The dictionaries hold every distinct
value once, as in the tool, and are dropped before the statistics are computed from the index arrays with numpy.
For a log of a million lines or more the peak is about 100 bytes of memory per line, dictionaries and sorting
included.
--max-bytes N analyses the first N bytes of the file, extended to the end of the line in which the cut falls; the
entry then says that it describes a prefix.

--check verifies the results against the tool and against a second, direct computation, and stops with a list of
the differences if there are any. It builds the columns and the payload of the log with the tool itself
(hcclog._build_payload(hcclog._read_columns(...)), default encoders) and compares: the line counts, every index
array and dictionary, the timestamps, the flags of the three predictors byte for byte and the literals of the size,
the ranks of the host column, and the timestamp code and its escapes. The entropies and the hit, new and changed
counts of every pair are computed again from Python dictionaries and with hcclog.predict, and the escape count of
every window size by running a list of that size. Every share is computed again from these counts, the bytes of a
field from its values, and the bytes of the separators as what the fields leave of the parsed lines. This keeps
several copies of the columns in memory and is meant for logs up to a few hundred megabytes.

Needs numpy, and zstandard because hcclog.py imports it. Python 3.8 or later.
"""
import argparse, hashlib, importlib.util, io, itertools, json, math, os, platform, sys, time
from array import array
from collections import Counter, defaultdict

sys.dont_write_bytecode = True      # loading hcclog.py must not leave a __pycache__ directory next to it
try:
    import numpy as np
except ImportError:
    sys.exit('field_stats.py needs numpy (python3 -m pip install numpy)')

HERE = os.path.dirname(os.path.abspath(__file__))
FORMAT = 1                          # layout of the JSON file
WINDOWS = (15, 63, 255, 1023, 4095)
STATUSES = 12                       # how many of the most frequent status values are listed by name
SHOWN = 100                         # characters of a most frequent value that are copied into the results
# classes of the distance, in lines, between a correct prediction and the line whose value it repeats
REACH = tuple(10 ** i for i in range(8))
REACH_NAMES = ('1',) + tuple('%d-%d' % (a + 1, b) for a, b in zip(REACH, REACH[1:])) + ('>%d' % REACH[-1],)
# Separator bytes that a schema implies in every line, without the line ending:
#            blanks between fields, blanks inside the request, brackets, quotes
SEPARATORS = {0: (6, 0, 2, 2), 2: (8, 2, 2, 6), 3: (9, 2, 2, 8)}
SEP_NAMES = (('sep_blank', 'blanks between fields'), ('sep_request_blank', 'blanks inside the request'),
             ('sep_bracket', 'brackets'), ('sep_quote', 'quotes'), ('sep_line_end', 'line endings'))
FIELDS = ('host', 'ident', 'user', 'timestamp', 'request', 'method', 'url', 'protocol', 'status', 'size',
          'referrer', 'user_agent', 'extra')
NAME = {'req0': 'request', 'ref': 'referrer', 'ua': 'user_agent', 'proto': 'protocol'}      # column -> field
# field | key, and what the pair is: 'tool' = a predictor of HCCLog, 'variant' = its key without the status,
# 'control' = a key that should explain little, 'other' = reported for comparison
PAIRS = (('size', 'request,status', 'tool'), ('size', 'request', 'variant'), ('size', 'host', 'control'),
         ('size', 'status', 'control'), ('size', 'previous_line', 'other'),
         ('user_agent', 'host', 'tool'), ('user_agent', 'request', 'control'), ('user_agent', 'previous_line', 'other'),
         ('referrer', 'host', 'tool'), ('referrer', 'status', 'control'), ('referrer', 'request', 'other'),
         ('referrer', 'previous_line', 'other'))


def load_tool(path):
    if not os.path.isfile(path):
        sys.exit('field_stats.py: %s not found; give the path of hcclog.py with --tool' % path)
    spec = importlib.util.spec_from_file_location('hcclog', path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except ImportError as e:
        sys.exit('field_stats.py: cannot load %s (%s); hcclog.py needs the zstandard package' % (path, e))
    if mod.MTF_WINDOW != 255 or 255 not in WINDOWS:
        sys.exit('field_stats.py: the rank classes reported here are those of a list of 255 hosts')
    return mod


# ---------------- reading ----------------

class _Source(io.RawIOBase):
    """The first `end` bytes of an open file. Every byte that passes is hashed, so the SHA-256 of what was
    analysed costs no second pass over the file."""

    def __init__(self, f, end, sha):
        self.f = f; self.left = end; self.sha = sha

    def readable(self):
        return True

    def readinto(self, b):
        n = min(len(b), self.left)
        if n <= 0:
            return 0
        part = memoryview(b)[:n]
        n = self.f.readinto(part)
        self.left -= n
        self.sha.update(part[:n])
        return n


def cut_point(path, max_bytes):
    """How many bytes of the file to analyse: all of it, or the first max_bytes bytes extended to the end of the
    line in which the cut falls (a prefix of a log is a log)."""
    size = os.path.getsize(path)
    if max_bytes <= 0 or max_bytes >= size:
        return size
    with open(path, 'rb') as f:
        f.seek(max_bytes - 1)
        if f.read(1) != b'\n':
            f.readline()
        return f.tell()


def read_log(H, path, end):
    """The parse stage. Same loop as hcclog._read_columns: the same cut into body and line ending, the same
    parser, the same test of the timestamp. It keeps less: per parsed line the dictionary indices of the fields
    that are a key or a predicted value, per run of equal timestamps its epoch, and for ident, user, protocol and
    the appended field a counter per value. --check compares all of it with what the tool keeps."""
    def index():                    # value -> its index; a new value gets the next one, as in the tool
        d = defaultdict(); d.default_factory = d.__len__
        return d

    names = ('host', 'status', 'size', 'method', 'url', 'req0', 'ref', 'ua')
    D = {k: index() for k in names}; X = {k: array('i') for k in names}
    d_host, d_status, d_size, d_method, d_url, d_req0, d_ref, d_ua = (D[k] for k in names)
    add_host, add_status, add_size, add_method, add_url, add_req0, add_ref, add_ua = (X[k].append for k in names)
    d_tz = index()
    C = {k: defaultdict(int) for k in ('ident', 'user', 'proto', 'extra')}
    c_ident, c_user, c_proto, c_extra = (C[k] for k in ('ident', 'user', 'proto', 'extra'))
    schema = array('b'); add_sid = schema.append
    # one entry per run of parsed lines with the same timestamp text: epoch, number of the first line of the
    # run among the parsed lines, time zone, length of the text
    run_epoch = array('q'); run_at = array('q'); run_tz = array('i'); run_chars = array('i')
    eol = [0, 0, 0]                 # parsed lines that end in \r\n (1) or in nothing (2); the others end in \n
    no_schema = bad_ts = verb_bytes = 0
    first_ts = last_ts = None
    sha = hashlib.sha256()
    H._ORDER[:] = [3, 2, 0]         # as in a new process of the tool (the order decides the speed only: a line
                                    # matches at most one schema)
    parse = H.parse_line; ts_to_epoch = H.ts_to_epoch; epoch_to_ts = H.epoch_to_ts; tz_off = H._tz_cache

    with open(path, 'rb', buffering=0) as f0:
        for raw in io.BufferedReader(_Source(f0, end, sha), 1 << 20):
            if raw.endswith(b'\n'):
                if raw.endswith(b'\r\n'):
                    body = raw[:-2]; e = 1
                else:
                    body = raw[:-1]; e = 0
            else:
                body = raw; e = 2

            p = parse(body)
            if p is None:
                no_schema += 1; verb_bytes += len(raw)
                continue
            ts = p[4]
            if ts != last_ts:           # consecutive lines usually carry the same timestamp
                te = ts_to_epoch(ts)
                if te is None or epoch_to_ts(te[0], te[1], tz_off[te[1]]) != ts:
                    bad_ts += 1; verb_bytes += len(raw)     # the tool keeps such a line verbatim
                    continue
                last_ts = ts
                if first_ts is None:
                    first_ts = ts
                run_epoch.append(te[0]); run_at.append(len(schema)); run_tz.append(d_tz[te[1]]); run_chars.append(len(ts))

            sid, h, idn, usr, ts, a, b, c, st, sz, rf, uag, ex = p
            add_sid(sid)
            add_host(d_host[h])
            c_ident[idn] += 1; c_user[usr] += 1
            if sid == 0:
                add_req0(d_req0[a])
            else:
                add_method(d_method[a]); add_url(d_url[b]); c_proto[c] += 1
                add_ref(d_ref[rf]); add_ua(d_ua[uag])
                if sid == 3:
                    c_extra[ex] += 1
            add_status(d_status[st]); add_size(d_size[sz])
            if e:
                eol[e] += 1

    for d in list(D.values()) + [d_tz]:
        d.default_factory = None    # d -> d.__len__ -> d is a reference cycle; without it a dictionary is freed
                                    # as soon as it is dropped
    return {'D': D, 'X': X, 'C': C, 'd_tz': d_tz, 'schema': schema, 'run_epoch': run_epoch, 'run_at': run_at,
            'run_tz': run_tz, 'run_chars': run_chars, 'eol': eol, 'no_schema': no_schema, 'bad_ts': bad_ts,
            'verb_bytes': verb_bytes, 'first_ts': first_ts, 'last_ts': last_ts, 'sha256': sha.hexdigest()}


# ---------------- statistics on index arrays ----------------

def view(a, dtype):
    """An array.array as a numpy array, without a copy."""
    return np.frombuffer(a, dtype=dtype) if len(a) else np.zeros(0, dtype)


def run_lengths(s):
    """Lengths of the runs of equal values in a sorted array: how often each distinct value occurs."""
    if not len(s):
        return np.zeros(0, np.int64)
    edge = np.flatnonzero(s[1:] != s[:-1]) + 1
    return np.diff(np.concatenate((np.zeros(1, np.int64), edge, np.array([len(s)], np.int64))))


def xlog2x(c):
    c = c[c > 1].astype(np.float64)
    return float((c * np.log2(c)).sum())


def entropy(c, n):
    """Order-0 empirical entropy, bits per symbol, of n symbols whose distinct values occur c[0], c[1], ... times."""
    return max(0.0, math.log2(n) - xlog2x(c) / n) if n else 0.0


def share(x, n):
    return round(x / n, 6) if n else 0.0


def describe(c, nbytes):
    """One field: c[i] = the number of lines that carry its i-th distinct value."""
    c = c[c > 0]
    n = int(c.sum()); once = int(np.count_nonzero(c == 1))
    return {'lines': n, 'bytes': int(nbytes), 'distinct': int(len(c)), 'once': once,
            'once_share_of_values': share(once, len(c)), 'once_share_of_lines': share(once, n),
            'top_lines': int(c.max()), 'top_share': share(int(c.max()), n),
            'entropy_bits': round(entropy(c, n), 6)}


def shown(value):
    """A field value as text for the results: ASCII, at most SHOWN characters."""
    t = value.decode('ascii', 'backslashreplace')
    return t if len(t) <= SHOWN else t[:SHOWN] + '...'


def dense(key):
    """Integer keys -> (group numbers 0..g-1 as 32-bit integers, g); equal keys get equal numbers."""
    n = len(key)
    if not n:
        return np.zeros(0, np.int32), 0
    order = np.argsort(key, kind='stable')
    s = key[order]
    step = np.zeros(n, np.int32)
    np.not_equal(s[1:], s[:-1], out=step[1:])
    del s
    np.cumsum(step, out=step)
    out = np.empty(n, np.int32); out[order] = step
    return out, int(step[-1]) + 1


def dependence(k, y, n_y, want_flags=False):
    """A field (value indices y, all below n_y) against a key (integers k), both in line order.
    -> the entropies of d and the predictor counts of e; with want_flags also the predictor's flag of every line.

    The table of a last-value predictor always holds, for a key, the value of the latest line with that key:
    after a hit it is unchanged and equal to that value, after a miss it is set to it. So the flag of a line is 1
    exactly when an earlier line with the same key exists and the latest of them has the same value. Sorting the
    lines by key, in line order within a key, puts that earlier line directly before each line."""
    n = len(y)
    if not n:
        return None
    order = np.argsort(k, kind='stable')
    ks = k[order]
    same = ks[1:] == ks[:-1]                    # the line before, in sorted order, has the same key
    del ks
    ys = y[order]
    hit = same & (ys[1:] == ys[:-1])
    hits = int(np.count_nonzero(hit))
    # How far back the predictor reaches: a hit repeats the value of the line before it in sorted order, the
    # latest earlier line with its key. The distances are counted by class, a few million lines at a time.
    reach = np.zeros(len(REACH) + 1, np.int64)
    for lo in range(0, n - 1, 1 << 22):
        hi = min(lo + (1 << 22), n - 1)
        back = order[lo + 1:hi + 1][hit[lo:hi]] - order[lo:hi][hit[lo:hi]]
        reach += np.bincount(np.searchsorted(REACH, back), minlength=len(REACH) + 1)
    flags = None
    if want_flags:
        flags = np.zeros(n, np.uint8); flags[order[1:][hit]] = 1
    del order, hit
    first = np.ones(n, bool); np.logical_not(same, out=first[1:])       # the first line of every key
    del same
    per_key = np.diff(np.append(np.flatnonzero(first), n))              # lines per key
    group = np.cumsum(first, dtype=np.int64)    # number of the key of each line, counted from 1
    del first
    group *= n_y; group += ys                   # one number per pair of key and value; below 2**62
    del ys
    group.sort()
    per_pair = run_lengths(group)
    del group
    keys = int(len(per_key)); once = int(np.count_nonzero(per_key == 1))
    h_cond = max(0.0, (xlog2x(per_key) - xlog2x(per_pair)) / n)
    miss = (n - hits) / n
    r = {'lines': n, 'keys': keys, 'pairs': int(len(per_pair)),
         'entropy_bits': round(entropy(np.bincount(y, minlength=n_y), n), 6),
         'cond_entropy_bits': round(h_cond, 6), 'key_entropy_bits': round(entropy(per_key, n), 6),
         'key_once_lines': once, 'key_once_share': share(once, n),
         'cond_entropy_bits_repeated_keys': round(h_cond * n / (n - once), 6) if n > once else 0.0,
         'hit': hits, 'new_key': keys, 'changed': n - hits - keys,
         'hit_share': share(hits, n), 'new_key_share': share(keys, n), 'changed_share': share(n - hits - keys, n),
         'flag_entropy_bits': round(-sum(q * math.log2(q) for q in (miss, 1 - miss) if q > 0), 6),
         'hit_distance': dict(zip(REACH_NAMES, reach.tolist()))}
    return r, flags


def recency(host, n_hosts, wmax):
    """The recency rank of the host of every line in a list of the wmax most recently seen distinct hosts, kept
    as hcclog.enc_host keeps its list of 255. -> (hist, escapes): hist[r] lines at rank r, and the lines whose
    host is not in the list. A list of w < wmax hosts is the front of this one (the w most recent distinct hosts
    are the same however long the list is), so it escapes every line that is not at a rank below w."""
    n = len(host)
    hist = [0] * wmax
    if not n:
        return hist, 0
    moved = np.ones(n, bool)
    np.not_equal(host[1:], host[:-1], out=moved[1:])
    seq = host[moved]                           # a line with the host of the line before it is at rank 0
    hist[0] = n - len(seq)
    recent = []; inside = bytearray(n_hosts); esc = 0
    index = recent.index; insert = recent.insert; pop = recent.pop
    for lo in range(0, len(seq), 1 << 20):
        for i in seq[lo:lo + (1 << 20)].tolist():
            if inside[i]:
                r = index(i); hist[r] += 1
                insert(0, pop(r))
            else:
                esc += 1
                insert(0, i); inside[i] = 1
                if len(recent) > wmax:
                    inside[pop()] = 0
    return hist, esc


def timestamps(R, n):
    """Section a, the part about time, and the timestamp as a field. -> (statistics, field, lines per run)"""
    ep = view(R['run_epoch'], np.int64); at = view(R['run_at'], np.int64); tz = view(R['run_tz'], np.intc)
    lines = np.diff(np.append(at, n))           # lines per run
    d = np.diff(ep)                             # differences between successive runs; inside a run they are 0
    inside = n - len(ep)
    count = lambda m: int(np.count_nonzero(m))
    cls = {'negative': count(d < 0), 'zero': inside + count(d == 0), 'one': count(d == 1),
           '2_254': count((d >= 2) & (d < 255)), 'ge_255': count(d >= 255)}
    first = int(ep[0])                          # the tool takes the difference of the first line from zero
    esc8 = count((d < 0) | (d >= 255)) + (not 0 <= first < 255)
    escs = count((d <= -128) | (d >= 128)) + (not -128 < first < 128)
    v, c = np.unique(d, return_counts=True)     # how often each difference occurs
    c = c.astype(np.int64)
    if inside:
        if (v == 0).any():
            c[v == 0] += inside
        else:
            c = np.append(c, inside)
    t = {'first': R['first_ts'].decode('ascii', 'replace'), 'last': R['last_ts'].decode('ascii', 'replace'),
         'earliest_utc': time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(int(ep.min()))),
         'latest_utc': time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(int(ep.max()))),
         'span_days': round((int(ep.max()) - int(ep.min())) / 86400.0, 3),
         'time_zones': len(R['d_tz']), 'differences': n - 1,
         'difference_entropy_bits': round(entropy(c, n - 1), 6),
         'fits_signed_only': count((d > -128) & (d < 0)), 'fits_unsigned_only': count((d >= 128) & (d < 255)),
         'escapes_delta8': int(esc8), 'escapes_sdelta8': int(escs),
         'code': 'sdelta8' if escs < esc8 else 'delta8'}        # what ts=auto, the default of the tool, stores
    for k, x in cls.items():
        t[k] = x; t[k + '_share'] = share(x, n - 1)
    # The timestamp as a field: its text is a function of the epoch and the time zone, and the other way round.
    key = ep * len(R['d_tz']) + tz
    order = np.argsort(key, kind='stable')
    per_run = run_lengths(key[order])           # runs per distinct timestamp, then the lines of those runs
    per_value = np.add.reduceat(lines[order], np.cumsum(per_run) - per_run)
    nbytes = (view(R['run_chars'], np.intc).astype(np.int64) * lines).sum()
    return t, describe(per_value, nbytes), lines


def analyse(H, path, end, check=False, say=lambda s: None):
    """-> the statistics of the first `end` bytes of the file (everything but the meta record)."""
    R = read_log(H, path, end)
    schema = view(R['schema'], np.int8)
    n = len(schema)
    n0 = int(np.count_nonzero(schema == 0)); n2 = int(np.count_nonzero(schema == 2)); n3 = n - n0 - n2
    verbatim = R['no_schema'] + R['bad_ts']
    lines = n + verbatim
    parsed_bytes = end - R['verb_bytes']
    say('read: %d lines, %d parsed' % (lines, n))
    out = {'sha256': R['sha256'],
           'lines': {'bytes': end, 'lines': lines, 'bytes_per_line': round(end / lines, 3) if lines else 0.0,
                     'parsed': n, 'parsed_share': share(n, lines), 'parsed_s0': n0, 'parsed_s2': n2, 'parsed_s3': n3,
                     'parsed_bytes': parsed_bytes, 'parsed_bytes_per_line': round(parsed_bytes / n, 3) if n else 0.0,
                     'verbatim': verbatim, 'verbatim_share': share(verbatim, lines),
                     'verbatim_no_schema': R['no_schema'], 'verbatim_timestamp': R['bad_ts'],
                     'verbatim_bytes': R['verb_bytes'], 'verbatim_byte_share': share(R['verb_bytes'], end),
                     'end_lf': n - R['eol'][1] - R['eol'][2], 'end_crlf': R['eol'][1], 'end_none': R['eol'][2]}}
    if not n:
        return out

    # ---- the dictionaries: keep the number of values and the bytes they account for, drop the values ----
    D = R.pop('D'); C = R.pop('C')
    X = {k: view(a, np.intc) for k, a in R['X'].items()}
    N = {k: len(d) for k, d in D.items()}
    counts = {k: np.bincount(X[k], minlength=N[k]) for k in D}
    nbytes = {k: (np.fromiter(map(len, d), np.int64, len(d)) * counts[k]).sum() for k, d in D.items()}
    small = {k: (np.fromiter(c.values(), np.int64, len(c)), sum(len(v) * x for v, x in c.items())) for k, c in C.items()}
    by_lines = sorted(zip(counts['status'].tolist(), D['status']), key=lambda t: (-t[0], t[1]))
    out['status_values'] = {v.decode('ascii', 'replace'): c for c, v in by_lines[:STATUSES]}
    # the most frequent value of a field (the one seen first, if several are); a client address is not copied
    top = {NAME.get(k, k): next(itertools.islice(d, int(counts[k].argmax()), None)) for k, d in D.items() if d and k != 'host'}
    top.update((NAME.get(k, k), max(c, key=c.get)) for k, c in C.items() if c)
    kept = (D, C) if check else None
    del D, C

    # ---- a: timestamps ----
    out['timestamps'], f_ts, run_lines = timestamps(R, n)

    # ---- b, c: bytes and entropy of every field ----
    F = {'host': describe(counts['host'], nbytes['host']), 'ident': describe(*small['ident']),
         'user': describe(*small['user']), 'timestamp': f_ts,
         'status': describe(counts['status'], nbytes['status']), 'size': describe(counts['size'], nbytes['size'])}
    if n0:
        F['request'] = describe(counts['req0'], nbytes['req0'])
    if n2 + n3:
        F.update(method=describe(counts['method'], nbytes['method']), url=describe(counts['url'], nbytes['url']),
                 protocol=describe(*small['proto']), referrer=describe(counts['ref'], nbytes['ref']),
                 user_agent=describe(counts['ua'], nbytes['ua']))
    if n3:
        F['extra'] = describe(*small['extra'])
    sep = [sum(SEPARATORS[s][i] * m for s, m in ((0, n0), (2, n2), (3, n3))) for i in range(4)]
    sep.append(out['lines']['end_lf'] + 2 * R['eol'][1])
    B = {k: f['bytes'] for k, f in F.items()}
    B.update(zip((k for k, _ in SEP_NAMES), sep))
    if sum(B.values()) != parsed_bytes:
        raise RuntimeError('the bytes of the fields and separators (%d) are not the bytes of the parsed lines (%d)'
                           % (sum(B.values()), parsed_bytes))
    B['separators'] = sum(sep)
    out['bytes'] = dict(B, **{k + '_share': share(v, parsed_bytes) for k, v in B.items()})
    for k, v in top.items():
        F[k]['top_value'] = shown(v)
    out['fields'] = F
    total = sum(f['entropy_bits'] * f['lines'] for f in F.values()) / n
    as_difference = out['timestamps']['difference_entropy_bits'] * (n - 1) / n - f_ts['entropy_bits']
    out['fields_entropy_sum_bits'] = round(total, 6)
    out['fields_entropy_sum_bits_ts_difference'] = round(total + as_difference, 6)
    del counts, small

    # ---- d, e: the predicted fields against their keys ----
    combined = schema != 0                      # the lines that carry method, URL, referrer and user agent
    rq = np.empty(n, np.int64)                  # the request as the tool puts it into the key of the size
    rq[combined] = X['method'].astype(np.int64) * N['url'] + X['url']
    rq[~combined] = np.int64(N['method']) * N['url'] + X['req0']
    rq, out['requests'] = dense(rq)
    if not check:                               # only the request number is needed from here on
        for k in ('method', 'url', 'req0'):
            del X[k], R['X'][k]
    line_key = {'request': rq, 'host': X['host'], 'status': X['status']}
    value = {'size': ('size', None), 'user_agent': ('ua', combined), 'referrer': ('ref', combined)}
    out['dependence'] = {}; flags = {}
    for target, k, role in PAIRS:
        name, where = value[target]
        y = X[name]
        if k == 'request,status':
            key = rq.astype(np.int64) * N['status'] + X['status']
        elif k == 'previous_line':
            key = np.zeros(len(y), np.int8)
        else:
            key = line_key[k] if where is None else line_key[k][where]
        r = dependence(key, y, N[name], want_flags=check)
        del key
        if r is not None:
            r[0]['role'] = role
            out['dependence'][target + '|' + k], flags[target + '|' + k] = r
            say('%s | %s' % (target, k))

    # ---- f: recency rank of the host ----
    hist, deep = recency(X['host'], N['host'], WINDOWS[-1])
    cum = np.cumsum(hist).tolist()
    esc = {str(w): n - cum[w - 1] for w in WINDOWS}
    esc['unbounded'] = N['host']                # only the first line of every host
    edges = [0, 1] + [2 ** i for i in range(1, 12)] + [WINDOWS[-1]]     # ranks 0, 1, 2-3, 4-7, ..., 2048-4094
    out['host_recency'] = {
        'lines': n, 'hosts': N['host'],
        'rank0': hist[0], 'rank1_15': cum[15] - cum[0], 'rank16_254': cum[254] - cum[15], 'escape': n - cum[254],
        'rank0_share': share(hist[0], n), 'rank1_15_share': share(cum[15] - cum[0], n),
        'rank16_254_share': share(cum[254] - cum[15], n), 'escape_share': share(n - cum[254], n),
        'escapes_by_window': esc, 'escape_share_by_window': {w: share(x, n) for w, x in esc.items()},
        'ranks_log2': {('%d' % a if b - a == 1 else '%d-%d' % (a, b - 1)): sum(hist[a:b]) for a, b in zip(edges, edges[1:])},
        'seen_before_but_deeper': deep - N['host']}
    say('host recency')
    if check:
        verify(H, path, end, R, kept, X, out, flags, hist, run_lines, say)
    return out


# ---------------- --check: the same numbers from the tool and from a direct computation ----------------

def verify(H, path, end, R, kept, X, out, flags, hist, run_lines, say):
    bad = []
    D, C = kept
    L = out['lines']; T = out['timestamps']; F = out['fields']; B = out['bytes']; P = out['dependence']
    Rh = out['host_recency']; n = L['parsed']

    def same(what, mine, theirs):
        if mine != theirs:
            show = lambda v: '<%d bytes>' % len(v) if isinstance(v, bytes) else repr(v)[:200]
            bad.append('%s: %s here, %s expected' % (what, show(mine), show(theirs)))

    def close(what, mine, theirs, tol=2e-6):    # the results are rounded to six decimals
        if abs(mine - theirs) > tol:
            bad.append('%s: %r here, %r expected' % (what, mine, theirs))

    def plain_entropy(counter, m):
        return -math.fsum(x / m * math.log2(x / m) for x in counter.values())

    once = lambda counter: sum(1 for x in counter.values() if x == 1)

    # 1. the parse stage of the tool
    H._ORDER[:] = [3, 2, 0]
    opt = dict(H.DEFAULT_ENC)
    c = H._read_columns(path, opt, 0, end)
    schema = c['schema']; fb_idx, fb_lens, _ = c['fallback']; eol = c['eol']
    n_lines = c['n_lines']; n_bytes = c['n_bytes']; parsed_bytes = n_bytes - sum(fb_lens)
    same('lines', L['lines'], n_lines); same('bytes', L['bytes'], n_bytes)
    same('parsed lines', (L['parsed'], L['parsed_s0'], L['parsed_s2'], L['parsed_s3']),
         (len(schema), schema.count(0), schema.count(2), schema.count(3)))
    same('verbatim lines', (L['verbatim'], L['verbatim_bytes'], L['parsed_bytes']), (len(fb_idx), sum(fb_lens), parsed_bytes))
    same('line endings', (L['end_lf'], L['end_crlf'], L['end_none']), (eol.count(0), eol.count(1), eol.count(2)))
    close('share of the parsed lines', L['parsed_share'], len(schema) / n_lines)
    close('share of the verbatim lines', L['verbatim_share'], len(fb_idx) / n_lines)
    close('share of the bytes in verbatim lines', L['verbatim_byte_share'], sum(fb_lens) / n_bytes)
    close('bytes per line', L['bytes_per_line'], n_bytes / n_lines, 6e-4)                   # three decimals
    close('bytes per parsed line', L['parsed_bytes_per_line'], parsed_bytes / len(schema), 6e-4)
    for k in ('host', 'status', 'method', 'url', 'req0', 'ref', 'ua'):
        same('index array of ' + k, X[k].tobytes(), c[k][0].tobytes())
        same('values of ' + k, list(D[k]), list(c[k][1]))
    for k in ('ident', 'user', 'proto', 'extra'):
        x, d = c[k]
        same('values of ' + k, dict(C[k]), dict(zip(d, np.bincount(x, minlength=len(d)).tolist())))
    x, d = c['status']; names = list(d)
    top = sorted(Counter(x).items(), key=lambda t: (-t[1], names[t[0]]))[:STATUSES]
    same('most frequent values of the status', out['status_values'], {names[i].decode('ascii', 'replace'): m for i, m in top})
    epochs = c['epochs']; zone = list(c['tz'][1])
    same('epochs', np.repeat(view(R['run_epoch'], np.int64), run_lines).tobytes(), epochs.tobytes())
    tz = np.repeat(view(R['run_tz'], np.intc), run_lines)
    same('time zones', (tz.tobytes(), list(R['d_tz']), T['time_zones']), (c['tz'][0].tobytes(), zone, len(zone)))
    text = lambda e, z: H.epoch_to_ts(e, zone[z], H._tz_offset(zone[z]))      # as the decoder writes it
    same('first and last timestamp', (T['first'], T['last']),
         tuple(text(epochs[i], c['tz'][0][i]).decode('ascii', 'replace') for i in (0, -1)))
    utc = lambda t: time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(t))
    same('time span', (T['earliest_utc'], T['latest_utc'], T['span_days']),
         (utc(min(epochs)), utc(max(epochs)), round((max(epochs) - min(epochs)) / 86400.0, 3)))
    same('escapes of delta8', T['escapes_delta8'], H.enc_epochs(epochs, 'delta8')[1].count(255))
    same('escapes of sdelta8', T['escapes_sdelta8'], H.enc_epochs(epochs, 'sdelta8')[1].count(255))
    host_x = array('i', c['host'][0]); n_hosts = len(c['host'][1])
    say('check: columns of the tool')

    # 2. the payload of the tool
    p = H._build_payload(c, opt)
    f_size = flags['size|request,status']
    same('timestamp code', T['code'], p['ts'][0])
    same('escapes of the stored timestamp code', T['escapes_' + p['ts'][0]], p['ts'][1].count(255))
    same('flags of the size', f_size.tobytes(), p['size'][1])
    same('number of literals of the size', P['size|request,status']['new_key'] + P['size|request,status']['changed'], p['size'][3])
    sizes = list(D['size'])
    same('literals of the size', b'\n'.join(sizes[i] for i in X['size'][f_size == 0].tolist()), p['size'][2])
    for name, target in (('ua', 'user_agent'), ('ref', 'referrer')):
        f = flags.get(target + '|host')
        same('flags of the ' + target, b'' if f is None else f.tobytes(), p[name][1])
    for k, r in P.items():
        same('hits of ' + k, r['hit'], int(flags[k].sum()))
    ranks = np.bincount(np.frombuffer(p['host'][1], np.uint8), minlength=256).tolist()
    same('ranks of the host', hist[:255], ranks[:255])
    classes = (ranks[0], sum(ranks[1:16]), sum(ranks[16:255]), ranks[255])
    same('rank classes of the host', (Rh['rank0'], Rh['rank1_15'], Rh['rank16_254'], Rh['escape']), classes)
    for k, x in zip(('rank0_share', 'rank1_15_share', 'rank16_254_share', 'escape_share'), classes):
        close(k + ' of the host', Rh[k], x / n)
    del p, c
    say('check: payload of the tool')

    # 3. every pair again, with dictionaries and with the tool's predictor
    sid = view(R['schema'], np.int8).tolist()
    it = {k: iter(X[k].tolist()) for k in ('method', 'url', 'req0')}
    req = [(-1, next(it['req0'])) if s == 0 else (next(it['method']), next(it['url'])) for s in sid]
    host = X['host'].tolist(); status = X['status'].tolist()
    comb = [i for i, s in enumerate(sid) if s != 0]
    pick = lambda v: [v[i] for i in comb]
    keys = {'size': {'request,status': list(zip(req, status)), 'request': req, 'host': host, 'status': status,
                     'previous_line': [0] * n},
            'user_agent': {'host': pick(host), 'request': pick(req), 'previous_line': [0] * len(comb)},
            'referrer': {'host': pick(host), 'request': pick(req), 'status': pick(status),
                         'previous_line': [0] * len(comb)}}
    vals = {'size': X['size'].tolist(), 'user_agent': X['ua'].tolist(), 'referrer': X['ref'].tolist()}
    same('requests', out['requests'], len(set(req)))
    for target, k, _ in PAIRS:
        name = target + '|' + k
        kk = keys[target][k]; yy = vals[target]; m = len(yy)
        if name not in P:
            same('lines of ' + name, 0, m)
            continue
        r = P[name]
        f, lit = H.predict(kk, yy)
        same('flags of %s against hcclog.predict' % name, flags[name].tobytes(), f)
        ck = Counter(kk); cj = Counter(zip(kk, yy))
        counts = (f.count(1), len(ck), len(lit) - len(ck), once(ck))        # hit, new key, changed, key once
        same('counts of ' + name, (r['lines'], r['keys'], r['pairs'], r['hit'], r['new_key'], r['changed'], r['key_once_lines']),
             (m, len(ck), len(cj)) + counts)
        for x, v in zip(('hit_share', 'new_key_share', 'changed_share', 'key_once_share'), counts):
            close('%s of %s' % (x, name), r[x], v / m)
        h_key = plain_entropy(ck, m); h_cond = plain_entropy(cj, m) - h_key; miss = len(lit) / m; rep = m - once(ck)
        close('H(Y) of ' + name, r['entropy_bits'], plain_entropy(Counter(yy), m))
        close('H(K) of ' + name, r['key_entropy_bits'], h_key)
        close('H(Y|K) of ' + name, r['cond_entropy_bits'], h_cond)
        close('H(Y|K) of %s per line with a repeated key' % name, r['cond_entropy_bits_repeated_keys'], h_cond * m / rep if rep else 0.0)
        close('h(m) of ' + name, r['flag_entropy_bits'], -sum(q * math.log2(q) for q in (miss, 1 - miss) if q > 0))
        last = {}; back = [0] * (len(REACH) + 1)        # the line on which each key was seen last
        for i, key in enumerate(kk):
            if f[i]:
                back[sum(i - last[key] > edge for edge in REACH)] += 1
            last[key] = i
        same('distances of the hits of ' + name, [r['hit_distance'][x] for x in REACH_NAMES], back)
    say('check: pairs')

    # 4. the fields and the timestamps again
    total = [0, 0.0]                            # bytes of all fields, sum of their entropies times their lines

    def field(name, cnt, nbytes, top=None):     # cnt: value -> lines that carry it; top: its most frequent value
        if name not in F:
            same('lines of field ' + name, 0, len(cnt))
            return
        f = F[name]; m = sum(cnt.values()); h = plain_entropy(cnt, m)
        same('field ' + name, (f['lines'], f['distinct'], f['once'], f['bytes']), (m, len(cnt), once(cnt), nbytes))
        same('most frequent value of field ' + name, (f['top_lines'], f.get('top_value')),
             (max(cnt.values()), None if top is None else shown(top)))
        close('share of the lines with the most frequent value of field ' + name, f['top_share'], max(cnt.values()) / m)
        close('entropy of field ' + name, f['entropy_bits'], h)
        close('values of field %s that occur once' % name, f['once_share_of_values'], once(cnt) / len(cnt))
        close('lines of field %s whose value occurs once' % name, f['once_share_of_lines'], once(cnt) / m)
        close('share of the bytes in field ' + name, B[name + '_share'], nbytes / parsed_bytes)
        total[0] += nbytes; total[1] += h * m

    for k, name in (('host', 'host'), ('status', 'status'), ('size', 'size'), ('req0', 'request'),
                    ('method', 'method'), ('url', 'url'), ('ref', 'referrer'), ('ua', 'user_agent')):
        cnt = Counter(X[k].tolist()); v = list(D[k]); most = max(cnt.values(), default=0)
        top = v[min(i for i, x in cnt.items() if x == most)] if cnt and k != 'host' else None
        field(name, cnt, sum(len(v[i]) * x for i, x in cnt.items()), top)
    for k, name in (('ident', 'ident'), ('user', 'user'), ('proto', 'protocol'), ('extra', 'extra')):
        most = max(C[k].values(), default=0)
        top = next(v for v, x in C[k].items() if x == most) if C[k] else None
        field(name, C[k], sum(len(v) * x for v, x in C[k].items()), top)
    cnt = Counter(zip(epochs, tz.tolist()))     # a timestamp is its instant and its zone; its text is rendered here
    field('timestamp', cnt, sum(len(text(e, z)) * x for (e, z), x in cnt.items()))
    h_ts = plain_entropy(cnt, n)
    same('bytes of the separators', B['separators'], parsed_bytes - total[0])
    close('share of the bytes in separators', B['separators_share'], (parsed_bytes - total[0]) / parsed_bytes)
    d = [b - a for a, b in zip(epochs, epochs[1:])]
    cls = (sum(x < 0 for x in d), d.count(0), d.count(1), sum(2 <= x < 255 for x in d), sum(x >= 255 for x in d))
    same('timestamp differences', (T['differences'],) + tuple(T[k] for k in ('negative', 'zero', 'one', '2_254', 'ge_255')),
         (len(d),) + cls)
    for k, x in zip(('negative', 'zero', 'one', '2_254', 'ge_255'), cls):
        close('share of the timestamp differences that are ' + k, T[k + '_share'], x / len(d) if d else 0.0)
    same('differences only one code holds', (T['fits_signed_only'], T['fits_unsigned_only']),
         (sum(-128 < x < 0 for x in d), sum(128 <= x < 255 for x in d)))
    h_d = plain_entropy(Counter(d), len(d)) if d else 0.0
    close('entropy of the timestamp differences', T['difference_entropy_bits'], h_d)
    close('sum of the field entropies', out['fields_entropy_sum_bits'], total[1] / n, 2e-5)     # a sum of rounded terms
    close('the same sum with the timestamp as a difference', out['fields_entropy_sum_bits_ts_difference'],
          (total[1] - h_ts * n + h_d * len(d)) / n, 2e-5)

    # 5. the list of recent hosts, run once for every window size
    for w in WINDOWS:
        recent = []; inside = bytearray(n_hosts); esc = 0
        for i in host_x:
            if inside[i]:
                r = recent.index(i)
                if r:
                    recent.insert(0, recent.pop(r))
            else:
                esc += 1
                recent.insert(0, i); inside[i] = 1
                if len(recent) > w:
                    inside[recent.pop()] = 0
        same('escapes of the host with a list of %d' % w, Rh['escapes_by_window'][str(w)], esc)
        close('share of the escapes of the host with a list of %d' % w, Rh['escape_share_by_window'][str(w)], esc / n)
    same('distinct hosts', (Rh['hosts'], Rh['escapes_by_window']['unbounded']), (len(set(host)), len(set(host))))
    close('share of the first lines of the hosts', Rh['escape_share_by_window']['unbounded'], len(set(host)) / n)
    same('hosts seen before but beyond the longest list', Rh['seen_before_but_deeper'], esc - len(set(host)))
    same('lines by rank class', (Rh['lines'], sum(Rh['ranks_log2'].values())), (n, n - esc))
    say('check: host windows')
    if bad:
        sys.exit('CHECK FAILED for %s:\n  ' % path + '\n  '.join(bad))


# ---------------- output ----------------

def versions():
    v = {'python': platform.python_version(), 'numpy': np.__version__, 'platform': platform.platform(),
         'cpus': os.cpu_count()}
    try:
        with open('/proc/cpuinfo') as f:
            v['cpu'] = next(l.split(':', 1)[1].strip() for l in f if l.startswith('model name'))
        with open('/proc/meminfo') as f:
            v['mem_total_kB'] = int(next(l.split()[1] for l in f if l.startswith('MemTotal')))
    except Exception:
        pass
    return v


def peak_mib():
    """Peak resident memory of this process so far, in MiB (None where the system does not report it)."""
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1048576.0 if sys.platform == 'darwin' else 1024.0), 1)
    except Exception:
        return None


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def load(path):
    if not os.path.exists(path):
        return {'meta': {'script': 'benchmarks/field_stats.py', 'format': FORMAT,
                         'units': 'counts are lines or bytes; *_share is a fraction of the lines the row is about '
                                  '(of the bytes of the parsed lines in "bytes"); *_bits is bits per line'},
                'logs': {}}
    with open(path) as f:
        doc = json.load(f)
    if doc.get('meta', {}).get('format') != FORMAT:
        sys.exit('field_stats.py: %s was not written by this version of the script' % path)
    return doc


def save(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path + '.part', 'w') as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.write('\n')
    os.replace(path + '.part', path)


def pct(x, digits=2):
    return '%.*f%%' % (digits, 100.0 * x)


def num(x):
    return format(x, ',')


def render_log(name, e):
    m = e['meta']; L = e['lines']; out = []; add = out.append
    add('=' * 126)
    add('%s    %s    %s bytes    sha256 %s' % (name, m['input'], num(m['in_size']), m['sha256']))
    if m['prefix']:
        add('PREFIX: only the first %s bytes of the file were analysed (%s of it); the SHA-256 is that of the prefix'
            % (num(L['bytes']), pct(L['bytes'] / m['in_size'])))
    add('HCCLog %s    measured %s    checked against the tool (--check): %s' % (
        m['tool'], m['date'][:10], 'yes' if m['checked'] else 'no'))
    add('')
    add('a. lines and timestamps')
    add('   lines      %15s   %.2f bytes per line' % (num(L['lines']), L['bytes_per_line']))
    add('   parsed     %15s   %s of the lines    (S3 %s, S2 %s, S0 %s)' % (
        num(L['parsed']), pct(L['parsed_share'], 4), num(L['parsed_s3']), num(L['parsed_s2']), num(L['parsed_s0'])))
    add('   verbatim   %15s   %s of the lines, %s of the bytes    (no schema %s, timestamp not reproduced %s)' % (
        num(L['verbatim']), pct(L['verbatim_share'], 4), pct(L['verbatim_byte_share'], 4),
        num(L['verbatim_no_schema']), num(L['verbatim_timestamp'])))
    if 'timestamps' not in e:
        add('   no line was parsed: nothing else to report')
        return out
    T = e['timestamps']
    add('   first timestamp  %s    last  %s' % (T['first'], T['last']))
    add('   earliest  %s UTC    latest  %s UTC    span %.2f days' % (T['earliest_utc'], T['latest_utc'], T['span_days']))
    add('   differences between the timestamps of successive parsed lines, in seconds (%s differences, %.3f bits each)'
        % (num(T['differences']), T['difference_entropy_bits']))
    add('       ' + '    '.join('%s %s' % (label, pct(T[k + '_share'])) for k, label in (
        ('negative', 'negative:'), ('zero', '0:'), ('one', '1:'), ('2_254', '2 to 254:'), ('ge_255', '255 or more:'))))
    add('   escapes over the whole file: unsigned code (delta8) %s = %s of the lines, signed code (sdelta8) %s = %s; the tool stores %s'
        % (num(T['escapes_delta8']), pct(T['escapes_delta8'] / L['parsed'], 4), num(T['escapes_sdelta8']),
           pct(T['escapes_sdelta8'] / L['parsed'], 4), T['code']))
    add('')
    add('b, c. fields of the parsed lines: bytes, distinct values, values that occur once, order-0 entropy')
    add('   %-26s %13s %15s %8s %9s %11s %11s %9s %9s %10s' % (
        'field', 'lines', 'bytes', 'share', 'per line', 'distinct', 'once', 'of values', 'of lines', 'bits/line'))
    F = e['fields']; B = e['bytes']
    for k in FIELDS:
        if k in F:
            f = F[k]
            add('   %-26s %13s %15s %8s %9.2f %11s %11s %9s %9s %10.3f' % (
                k, num(f['lines']), num(f['bytes']), pct(B[k + '_share']), f['bytes'] / f['lines'], num(f['distinct']),
                num(f['once']), pct(f['once_share_of_values']), pct(f['once_share_of_lines']), f['entropy_bits']))
    add('   %-26s %13s %15s %8s %9.2f' % ('separators', '', num(B['separators']), pct(B['separators_share']),
                                         B['separators'] / L['parsed']))
    for k, label in SEP_NAMES:
        add('     %-24s %13s %15s %8s' % (label, '', num(B[k]), pct(B[k + '_share'])))
    add('   %-26s %13s %15s %8s %9.2f' % ('total', '', num(L['parsed_bytes']), pct(1.0), L['parsed_bytes_per_line']))
    add('   sum of the field entropies: %.3f bits per line; %.3f with the timestamp taken as its difference from the line before'
        % (e['fields_entropy_sum_bits'], e['fields_entropy_sum_bits_ts_difference']))
    add('   most frequent values of the status: ' + '    '.join(
        '%s %s' % (k, pct(v / L['parsed'])) for k, v in sorted(e['status_values'].items(), key=lambda t: (-t[1], t[0]))))
    add('   most frequent value of a field, with the share of the lines that carry it')
    for k in FIELDS:
        if 'top_value' in F.get(k, ()):
            add('     %-12s %8s   %s' % (k, pct(F[k]['top_share']), F[k]['top_value']))
    add('')
    add('d, e. a field against a key: empirical entropy and the last-value predictor (%s distinct requests)' % num(e['requests']))
    add('   %-28s %-8s %12s %8s %8s %11s %9s %9s %8s %8s %8s %7s' % (
        'field | key', '', 'lines', 'H(Y)', 'H(Y|K)', 'keys', 'key once', 'H rep.', 'hit', 'new key', 'changed', 'h(m)'))
    for target, k, role in PAIRS:
        r = e['dependence'].get(target + '|' + k)
        if r:
            add('   %-28s %-8s %12s %8.3f %8.3f %11s %9s %9.3f %8s %8s %8s %7.3f' % (
                '%s | %s' % (target, k.replace('_', ' ')), role, num(r['lines']), r['entropy_bits'], r['cond_entropy_bits'],
                num(r['keys']), pct(r['key_once_share']), r['cond_entropy_bits_repeated_keys'], pct(r['hit_share']),
                pct(r['new_key_share']), pct(r['changed_share']), r['flag_entropy_bits']))
    add('   tool: a predictor of HCCLog; variant: its key without the status; control: a key that should explain little.')
    add('   H(Y), H(Y|K): bits per line. key once: lines whose key occurs on no other line (they add nothing to H(Y|K)).')
    add('   H rep.: H(Y|K) per line whose key occurs at least twice. hit, new key, changed: the lines the predictor gets')
    add('   right, those with a key not seen before, those whose value differs from the last one seen with the key.')
    add('   h(m): entropy of the flags in bits per line, m = new key + changed.')
    add('   how many lines back the line lies whose value a hit repeats (the latest earlier line with the same key), share of the hits')
    add('   %-37s' % 'field | key' + ''.join('%9s' % x for x in ('1', '2-10', '11-100') + tuple('-1e%d' % i for i in range(3, 8)) + ('>1e7',)))
    for target, k, role in PAIRS:
        r = e['dependence'].get(target + '|' + k)
        if r and role in ('tool', 'variant'):
            add('   %-37s' % ('%s | %s' % (target, k)) + ''.join(
                '%9s' % (pct(r['hit_distance'][x] / r['hit']) if r['hit'] else '-') for x in REACH_NAMES))
    add('')
    R = e['host_recency']
    add('f. recency rank of the client host (%s distinct hosts)' % num(R['hosts']))
    add('   rank 0: %s    rank 1 to 15: %s    rank 16 to 254: %s    escaped (not among the 255 most recent hosts): %s' % (
        pct(R['rank0_share']), pct(R['rank1_15_share']), pct(R['rank16_254_share']), pct(R['escape_share'])))
    add('   escaped with a list of  ' + '    '.join('%d hosts: %s' % (w, pct(R['escape_share_by_window'][str(w)])) for w in WINDOWS)
        + '    any length: %s' % pct(R['escape_share_by_window']['unbounded']))
    return out


def render(doc):
    logs = doc['logs']
    out = ['HCCLog field statistics (benchmarks/field_stats.py). All shares and entropies are over the lines that HCCLog',
           'stores field by field; the entropies are plug-in estimates in bits per line. Definitions are in the script.',
           '']
    done = [k for k in sorted(logs) if 'dependence' in logs[k]]
    if done:
        add = out.append
        add('Summary')
        add('   %-17s %12s %7s | %7s %8s %8s %7s %7s %7s | %7s %7s %7s | %7s %7s %7s | %7s %7s | %6s' % (
            'log', 'parsed', 'sep.', 'H(size)', 'H(s|r,s)', 'key once', 'hit', 'new', 'changed',
            'ua hit', 'new', 'changed', 'ref hit', 'new', 'changed', 'host r0', 'escaped', 'dt<0'))
        for k in done:
            e = logs[k]; d = e['dependence']; s = d['size|request,status']
            cells = []
            for t in ('user_agent|host', 'referrer|host'):
                r = d.get(t)
                cells += [pct(r[x]) for x in ('hit_share', 'new_key_share', 'changed_share')] if r else ['-'] * 3
            add('   %-17s %12s %7s | %7.3f %8.3f %8s %7s %7s %7s | %7s %7s %7s | %7s %7s %7s | %7s %7s | %6s' % (
                (k + ('*' if e['meta']['prefix'] else ''), num(e['lines']['parsed']), pct(e['bytes']['separators_share']),
                 s['entropy_bits'], s['cond_entropy_bits'], pct(s['key_once_share']), pct(s['hit_share']),
                 pct(s['new_key_share']), pct(s['changed_share'])) + tuple(cells) +
                (pct(e['host_recency']['rank0_share']), pct(e['host_recency']['escape_share']),
                 pct(e['timestamps']['negative_share']))))
        add('   sep.: share of the bytes that are separators. H(size), H(s|r,s): entropy of the size, and of the size given the')
        add('   request and the status; key once: lines whose (request, status) occurs once. hit / new / changed: the last-value')
        add('   predictor of the size, of the user agent and of the referrer. host r0 / escaped: lines whose host is at rank 0 /')
        add('   not among the 255 most recent. dt<0: negative timestamp differences.'
            + ('  * = a prefix of the file.' if any(logs[k]['meta']['prefix'] for k in done) else ''))
        add('')
    for k in sorted(logs):
        out += render_log(k, logs[k]); out.append('')
    return '\n'.join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='*', metavar='name=log', help='label for the results and the log file')
    ap.add_argument('--out', required=True, help='JSON file of the results (entries under other names are kept)')
    ap.add_argument('--txt', default=None, help='text tables of everything in --out')
    ap.add_argument('--tool', default=os.path.join(HERE, '..', 'hcclog.py'), help='the hcclog.py whose parser is used')
    ap.add_argument('--check', action='store_true', help='verify against the tool and a direct computation (small logs)')
    ap.add_argument('--max-bytes', type=int, default=0, metavar='N', help='analyse only the first N bytes, cut at a line end')
    a = ap.parse_args()
    jobs = []
    for item in a.logs:
        name, eq, path = item.partition('=')
        if not eq or not name or not os.path.isfile(path):
            sys.exit('field_stats.py: %r is not <name>=<existing log file>' % item)
        jobs.append((name, path))
    doc = load(a.out)
    if jobs:
        tool_path = os.path.abspath(a.tool)
        H = load_tool(tool_path)
        tool_sha = sha256(tool_path)
    for i, (name, path) in enumerate(jobs):
        t0 = time.time()
        size = os.path.getsize(path); end = cut_point(path, a.max_bytes)
        print('%s: %s, %d bytes%s' % (name, os.path.basename(path), size, '' if end == size else ', the first %d analysed' % end))
        sys.stdout.flush()

        def say(s, t0=t0):
            print('    %-44s %7.1f s  %8.1f MiB' % (s, time.time() - t0, peak_mib() or 0)); sys.stdout.flush()

        e = analyse(H, path, end, check=a.check, say=say)
        peak = peak_mib() if i == 0 else None       # of the process: after the first log it says nothing about this one
        e['meta'] = dict(versions(), tool=H.__version__, tool_sha256=tool_sha, dataset=name,
                         input=os.path.basename(path), in_size=size, sha256=e.pop('sha256'), prefix=end != size,
                         checked=a.check, date=time.strftime('%Y-%m-%d %H:%M:%S'),
                         elapsed_s=round(time.time() - t0, 1), peak_rss_mib=peak)
        doc = load(a.out)               # read again: another run may have added a log in the meantime
        doc['logs'][name] = e
        save(a.out, doc)
        print('    wrote %s    elapsed %.0f s%s%s' % (
            a.out, time.time() - t0, '' if peak is None else ', peak RSS %s MiB' % peak,
            '    CHECK PASSED' if a.check else ''))
    if a.txt:
        with open(a.txt, 'w') as f:
            f.write(render(doc))
        print('wrote', a.txt)


if __name__ == '__main__':
    main()
