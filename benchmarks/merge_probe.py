#!/usr/bin/env python3
"""Cross-field prediction against field merging, inside one framework.

usage: merge_probe.py <directory containing hcclog.py> <log> [<log> ...] [--json FILE] [--level 10] [--bytes N] [--orders N]

Grabowski and Deorowicz (Automatyka 11(3), 2007) exploited the dependence of the response size on the request
and of the user agent on the client address by MERGING each pair of fields into one field before coding it.
HCCLog keeps the fields apart and PREDICTS the dependent field from the value last seen with the same key.
This script measures the two mechanisms on the same parsed columns, with everything else identical:

  independent   every field on its own: size as text, user agent and referrer through the dictionary
                (what `hcclog.py --enc size=text,ua=plain,ref=plain` stores)
  size: merged, strings   the request column (URL column for Combined lines) and the size column are replaced
                          by one column whose values are the two texts joined by a space, coded as the tool codes
                          the request column: a dictionary of the values that occur at least twice, the others
                          written once in place. A known request that appears with a new size is a new value and is
                          stored again in full.
  size: merged, references   the same column, but its distinct values are not stored as text. Every distinct pair is
                          stored as a reference to the request, which is 0 for a request that has not occurred before
                          and otherwise its number, and the size as text. A new pair of a known request costs an
                          integer and the size, a new request nothing but its text and the size.
  size: predicted, request only   a last-value predictor keyed by the request alone
  size: merged with the status, strings / references   merging with the information that HCCLog's predictor has:
                          the merged value holds the status as well, and the column of the status is dropped
  size: predicted    HCCLog's predictor, keyed by (request, status)       (`--enc ua=plain,ref=plain`)
  agent: merged, strings / references   the host column and the user-agent column replaced by one column of pairs,
                          coded as the tool codes the host column (rank among the 255 most recent values)
  agent: predicted   HCCLog's predictor keyed by the host                 (`--enc size=text,ref=plain`)
  agent and referrer: merged, strings / references   host, user agent, and referrer in one column, coded as before
  agent and referrer: predicted   both from the host                      (`--enc size=text`)
  both merged, strings / both merged, references / both predicted
  default            both predicted, and the referrer predicted from the host as well
  best merging       the smallest of the four merged forms of the size together with the smallest form of the host
                     group (host and agent merged, or host, agent and referrer merged); "made_of" names them
  default, size merged   the default with the size predictor replaced by the smallest merged form of the size
  default, implied flags left out   the default without the flags that carry no information: where a key occurs for the
                     first time, the decoder knows that a value follows. HCCLog stores these flags.

In Combined lines the method keeps its own column when the URL is merged, and it is part of the predictor's key. A log
without a user agent and a referrer (Common Log Format) has no variants that concern these fields.

The variants are analysis payloads; each holds everything a decoder needs. Every payload is serialized with the tool's
own layout and compressed with Zstandard at the given level, exactly as the tool compresses a member.

Self-check, on logs of at most 300 MB: the "predicted" and "independent" payloads are built here from one parse of
the file, and each of them is compared, byte for byte, with the payload the tool itself builds with the
corresponding --enc setting; every merged column, and every predicted column without the implied flags, is decoded and
compared with the fields it was made from. A difference stops the script.

--bytes N reads only the first N bytes of each log, up to the next end of a line (for a log that does not fit
into memory: the script keeps the columns of the whole input).

--orders N also compresses every payload with its columns in N random orders, the same orders for all variants (with a
fixed seed). How much the size changes shows which differences between the variants of a small log mean something. The
sizes are stored under "orders".
"""
import argparse, importlib.util, json, os, random, statistics, sys
from array import array
from collections import Counter
from itertools import count

import zstandard as zstd

CHECK_LIMIT = 300 * 1000 * 1000


def load_tool(repo):
    spec = importlib.util.spec_from_file_location('hcclog', os.path.join(repo, 'hcclog.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------- merged columns: coding and decoding ----------------

def merge(*columns):
    """Parallel index sequences -> (array of ids, one per line, in order of first appearance; the list of the
    distinct tuples)."""
    seen = {}; ids = array('i'); get = seen.get
    for k in zip(*columns):
        i = get(k)
        if i is None:
            i = seen[k] = len(seen)
        ids.append(i)
    return ids, list(seen)


def lines_smart(H, ids, n):
    """Which of the n distinct values stands in which line, coded as HCCLog's 'smart' dictionary codes it: a value that
    occurs at least twice has a slot, one that occurs once is marked by -1. -> (column, the order in which the
    distinct values have to be listed)."""
    cnt = Counter(ids)
    keep = [i for i in range(n) if cnt[i] > 1]; once = [i for i in range(n) if cnt[i] == 1]
    slot = array('i', [-1]) * n
    for k, i in enumerate(keep):
        slot[i] = k
    return ('smart', H.A(array('i', map(slot.__getitem__, ids)))), keep + once


def lines_mtf(H, ids, n):
    """The same, coded as HCCLog's 'mtf' codes the host column."""
    recent = []; inside = bytearray(n); ranks = bytearray(); esc = array('i')
    for i in ids:
        if inside[i]:
            r = recent.index(i)
            ranks.append(r)
            if r:
                recent.insert(0, recent.pop(r))
        else:
            ranks.append(255); esc.append(i)
            recent.insert(0, i); inside[i] = 1
            if len(recent) > H.MTF_WINDOW:
                inside[recent.pop()] = 0
    return ('mtf', bytes(ranks), H.A(esc)), range(n)


def decode_lines(H, col):
    """For every line the place of its value in the list of the distinct values."""
    if col[0] == 'smart':
        slots = H.U(col[1]); once = count(max(slots, default=-1) + 1)
        return [i if i >= 0 else next(once) for i in slots]
    esc = iter(H.U(col[2])); recent = []; out = []
    for r in col[1]:
        i = next(esc) if r == 255 else recent.pop(r)
        recent.insert(0, i)
        if len(recent) > H.MTF_WINDOW:
            recent.pop()
        out.append(i)
    return out


def refer(H, column, items):
    """Indices into `items` as references: 0 for a value that has not occurred before in the column, which is then the
    next one of the dictionary, n for the n-th value of the dictionary, and -1 where the line has no such field (index
    -1). -> (references, dictionary)."""
    at = {-1: -1}; refs = array('i'); new = []
    for i in column:
        n = at.get(i, 0)
        if not n:
            new.append(items[i]); at[i] = len(new)
        refs.append(n)
    return H.A(refs), strings(new)


def dereference(H, refs, dictionary):
    items = items_of(dictionary); new = iter(items)
    return [None if n < 0 else items[n - 1] if n else next(new) for n in H.U(refs)]


def texts(tuples, *items):
    """The dictionary (text -> index) of the merged values: the texts of the fields joined by spaces. An index of
    -1 means that the line has no such field; it is left out."""
    d = {b' '.join([x[i] for x, i in zip(items, t) if i >= 0]): k for k, t in enumerate(tuples)}
    if len(d) != len(tuples):
        sys.exit('two different merged values have the same text')
    return d


def strings(values):
    """A list of values, joined, with its length."""
    return (b'\n'.join(values), len(values))


def items_of(col):
    """The values of a list stored by strings()."""
    return col[0].split(b'\n') if col[1] else []


# ---------------- prediction without the flags that the decoder does not need ----------------

def predict_implied(keys, values):
    """As predict() of the tool, but a line whose key has not occurred before gets no flag."""
    last = {}; flags = bytearray(); lit = []
    for k, v in zip(keys, values):
        if k not in last:
            lit.append(v); last[k] = v
        elif last[k] == v:
            flags.append(1)
        else:
            flags.append(0); lit.append(v); last[k] = v
    return bytes(flags), lit


def unpredict_implied(keys, flags, lit):
    last = {}; out = []; flags = iter(flags); lit = iter(lit)
    for k in keys:
        if k not in last or not next(flags):
            last[k] = next(lit)
        out.append(last[k])
    return out


# ---------------- the variants ----------------

I, P, Q = 'independent', 'predicted', 'predicted, implied flags left out'
STR, REF, KSTR, KREF = 'merged, strings', 'merged, references', 'merged with the status, strings', 'merged with the status, references'
E = 'high=smart,host=mtf,low=dict,ref=%s,size=%s,status=bytes,ts=auto,ua=%s'
ENC = E % ('pred', 'pred', 'pred')          # the text in the archive's "enc" entry; the same for all variants
HOST = 'the log has a user agent and a referrer'
# (name, how the size is stored, how the host group is stored, how the referrer is stored, condition)
VARIANTS = (
    ('independent', I, I, I, None),
    ('size: merged, strings', STR, I, I, None),
    ('size: merged, references', REF, I, I, None),
    ('size: predicted, request only', 'predicted, request only', I, I, None),
    ('size: merged with the status, strings', KSTR, I, I, None),
    ('size: merged with the status, references', KREF, I, I, None),
    ('size: predicted', P, I, I, None),
    ('agent: merged, strings', I, STR, I, HOST),
    ('agent: merged, references', I, REF, I, HOST),
    ('agent: predicted', I, P, I, HOST),
    ('agent and referrer: merged, strings', I, 'with referrer, strings', None, HOST),
    ('agent and referrer: merged, references', I, 'with referrer, references', None, HOST),
    ('agent and referrer: predicted', I, P, P, HOST),
    ('both merged, strings', STR, STR, I, HOST),
    ('both merged, references', REF, REF, I, HOST),
    ('both predicted', P, P, I, HOST),
    ('default', P, P, P, None),
    ('default, implied flags left out', Q, Q, Q, None))
MERGED_SIZE = ('size: merged, strings', 'size: merged, references', 'size: merged with the status, strings',
               'size: merged with the status, references')
MERGED_HOST = ('agent: merged, strings', 'agent: merged, references', 'agent and referrer: merged, strings',
               'agent and referrer: merged, references')

# the variants that the tool can write itself: the --enc setting, and the text of the "enc" entry of its archive
TOOL_ENC = {'independent': ({'size': 'text', 'ua': 'plain', 'ref': 'plain'}, E % ('plain', 'text', 'plain')),
            'size: predicted': ({'ua': 'plain', 'ref': 'plain'}, E % ('plain', 'pred', 'plain')),
            'agent: predicted': ({'size': 'text', 'ref': 'plain'}, E % ('plain', 'text', 'pred')),
            'agent and referrer: predicted': ({'size': 'text'}, E % ('pred', 'text', 'pred')),
            'both predicted': ({'ref': 'plain'}, E % ('plain', 'pred', 'pred')),
            'default': ({}, ENC)}


class Probe:
    """The payloads that can be built from one parse of a log.

    c: the columns of one parse made with size=text, ua=plain, ref=plain (index arrays for every field). The
    payloads share every column that a variant does not concern. cache=False builds the columns of each variant when
    it is needed and drops them afterwards: slower, but only one variant is in memory at a time (for the 3.5 GB log).
    check=True decodes every merged column as soon as it is built and compares it with the fields it replaces."""

    ORDER = ('v', 'tool', 'enc', 'n_lines', 'n_bytes', 'crc32', 'schema', 'eol', 'fallback', 'host', 'ident', 'user',
             'method', 'proto', 'url', 'req0', 'extra', 'status', 'ts', 'tz', 'ua', 'ref', 'size')

    def __init__(self, H, c, cache=True, check=False):
        self.H, self.cache, self.check, self.made = H, cache, check, {}
        lo, hi = 'dict', 'smart'
        fb_idx, fb_lens, fb_parts = c['fallback']
        schema = self.schema = c['schema']
        base = self.base = {
            'v': 3, 'tool': H.__version__, 'n_lines': c['n_lines'], 'n_bytes': c['n_bytes'], 'crc32': c['crc32'],
            'schema': H.A(schema), 'eol': H.A(c['eol']),
            'fallback': H.enc_fallback(fb_idx, fb_lens, fb_parts, c['n_lines'])}
        for name in ('ident', 'user', 'method', 'proto'):
            base[name] = H.enc_ids(*c[name], lo)
        base['extra'] = H.enc_ids(*c['extra'], hi)
        base['status'] = H.enc_status(*c['status'], 'bytes')
        base['ts'] = H.enc_epochs(c['epochs'], 'auto')
        base['tz'] = H.enc_ids(*c['tz'], lo)
        for name in ('host', 'url', 'req0', 'ua', 'ref', 'size', 'status', 'method'):
            x, d = c[name]
            setattr(self, name, (x, d)); setattr(self, name + '_items', list(d))
        self.has_agent = len(self.ua[0]) > 0

    # ---- views of the columns

    def by_schema(self, x):
        """A column with one entry per parsed line -> (entries of the Common lines, entries of the Combined lines)."""
        common = array('i'); combined = array('i')
        for sid, v in zip(self.schema, x):
            (combined if sid else common).append(v)
        return common, combined

    def every_line(self, x):
        """A column of the Combined lines -> one entry per parsed line, -1 where the line has no such field."""
        it = iter(x)
        return array('i', [next(it) if sid else -1 for sid in self.schema])

    def size_keys(self, with_status):
        """The predictor's key of every parsed line, as the tool forms it."""
        req = iter(self.req0[0]); method = iter(self.method[0]); url = iter(self.url[0])
        for sid, st in zip(self.schema, self.status[0]):
            k = (next(method), next(url)) if sid else (next(req), -1)
            yield k + (st,) if with_status else k

    # ---- the parts of a payload that differ between the variants

    def plain_request(self):
        H = self.H
        return {'url': H.enc_ids(*self.url, 'smart'), 'req0': H.enc_ids(*self.req0, 'smart')}

    def predicted_size(self, with_status, implied=False):
        flags, lit = self.predict(lambda: self.size_keys(with_status), lambda: map(self.size_items.__getitem__, self.size[0]), implied)
        return dict(self.plain_request(), size=('pred', flags, b'\n'.join(lit), len(lit)))

    def predicted_from_host(self, x, d, implied=False):
        host = self.by_schema(self.host[0])[1]
        flags, lit = self.predict(lambda: host, lambda: x, implied)
        return ('pred', flags, self.H.enc_ids(array('i', lit), d, 'smart'))

    def predict(self, keys, values, implied):
        if not implied:
            return self.H.predict(keys(), values())
        flags, lit = predict_implied(keys(), values())
        if self.check and unpredict_implied(keys(), flags, lit) != list(values()):
            sys.exit('SELF-CHECK FAILED: a predicted column without the implied flags is not restored')
        return flags, lit

    def plain_host(self):
        return self.H.enc_host(*self.host, 'mtf')

    def merged_size(self, as_strings, with_status):
        H = self.H
        if with_status:                                             # the distinct pairs of status and size
            ids, pairs = merge(self.status[0], self.size[0])
            last = [self.status_items[a] + b' ' + self.size_items[b] for a, b in pairs]
            out = {'size': b'', 'status': b''}
        else:
            ids, last = self.size[0], self.size_items
            out = {'size': b''}
        common, combined = self.by_schema(ids); ends = []
        for name, values in (('url', combined), ('req0', common)):
            items = getattr(self, name + '_items')
            ids, tuples = merge(getattr(self, name)[0], values)
            if as_strings:
                out[name] = H.enc_ids(ids, texts(tuples, items, last), 'smart')
            else:
                lines, order = lines_smart(H, ids, len(tuples))
                out[name] = ('merged', lines) + refer(H, [tuples[i][0] for i in order], items)
                ends.append(strings([last[tuples[i][1]] for i in order]))
        if not as_strings:
            out['size'] = ('merged',) + tuple(ends)
        if self.check:
            got = {}
            for k, name in enumerate(('url', 'req0')):
                if as_strings:
                    got[name] = [v.rsplit(b' ', 2 if with_status else 1) for v in H.dec_strings(out[name])]
                else:
                    _, lines, refs, dictionary = out[name]
                    values = list(zip(dereference(H, refs, dictionary), items_of(out['size'][1 + k])))
                    got[name] = [[values[i][0]] + values[i][1].split(b' ') for i in decode_lines(H, lines)]
            columns = {name: [v[0] for v in got[name]] for name in got}
            for k, name in enumerate(('status', 'size') if with_status else ('size',)):
                columns[name] = self.in_line_order([v[1 + k] for v in got['req0']], [v[1 + k] for v in got['url']])
            self.compare('size', as_strings, **columns)
        return out

    def merged_host(self, as_strings, with_referrer):
        H = self.H
        cols = [self.host[0], self.every_line(self.ua[0])]; items = [self.host_items, self.ua_items]
        if with_referrer:                       # the quotation mark shows where the user agent ends: inside a field
            cols.append(self.every_line(self.ref[0]))               # it stands behind a backslash
            items.append([b'"' + v for v in self.ref_items] if as_strings else self.ref_items)
        ids, tuples = merge(*cols)
        if as_strings:
            out = {'host': H.enc_host(ids, texts(tuples, *items), 'mtf'), 'ua': b'', 'ref': b''}
        else:
            lines, _ = lines_mtf(H, ids, len(tuples))
            coded = [refer(H, [t[k] for t in tuples], items[k]) for k in range(len(cols))]
            out = {'host': ('merged', lines) + coded[0], 'ua': coded[1], 'ref': coded[-1]}
        if not with_referrer:
            del out['ref']
        if self.check:
            if as_strings:
                got = [v.split(b' ', 1) for v in H.dec_host(out['host'])]
                if with_referrer:
                    got = [v[:1] + v[1].split(b' "', 1) if len(v) > 1 else v for v in got]
            else:
                values = list(zip(*[dereference(H, *c) for c in [out['host'][2:], out['ua']] + ([out['ref']] if with_referrer else [])]))
                got = [[v for v in values[i] if v is not None] for i in decode_lines(H, out['host'][1])]
            more = {'ref': [v[2] for v in got if len(v) > 1]} if with_referrer else {}
            self.compare('host group', as_strings, host=[v[0] for v in got], ua=[v[1] for v in got if len(v) > 1], **more)
        return out

    # ---- checks

    def in_line_order(self, common, combined):
        common, combined = iter(common), iter(combined)
        return [next(combined) if sid else next(common) for sid in self.schema]

    def compare(self, what, as_strings, **columns):
        for name, got in columns.items():
            items = getattr(self, name + '_items')
            if got != [items[i] for i in getattr(self, name)[0]]:
                sys.exit('SELF-CHECK FAILED: %s, merged as %s: the column %s is not restored'
                         % (what, 'strings' if as_strings else 'references', name))

    # ---- payloads

    def part(self, name):
        if name in self.made:
            return self.made[name]
        kind, _, how = name.partition('/')
        H = self.H
        if kind == 'size':
            v = (dict(self.plain_request(), size=H.enc_ids(*self.size, 'text')) if how == I else
                 self.predicted_size(how != 'predicted, request only', how == Q) if how.startswith(P) else
                 self.merged_size(how in (STR, KSTR), how in (KSTR, KREF)))
        elif kind == 'agent':
            v = ({'host': self.plain_host(), 'ua': H.enc_ids(*self.ua, 'smart')} if how == I else
                 {'host': self.plain_host(), 'ua': self.predicted_from_host(*self.ua, how == Q)} if how in (P, Q) else
                 self.merged_host(how.endswith('strings'), how.startswith('with referrer')))
        else:
            v = {'ref': H.enc_ids(*self.ref, 'smart') if how == I else self.predicted_from_host(*self.ref, how == Q)}
        if self.cache:
            self.made[name] = v
        return v

    def payload(self, size, agent, ref, enc=ENC):
        p = dict(self.base); p['enc'] = enc
        p.update(self.part('size/' + size)); p.update(self.part('agent/' + agent))
        if ref is not None:
            p.update(self.part('ref/' + ref))
        return {k: p[k] for k in self.ORDER}    # the order in which the tool writes the fields


def tool_payload(H, path, enc, end):
    opt = dict(H.DEFAULT_ENC); opt.update(enc)
    return H._dumps(H._build_payload(H._read_columns(path, opt, 0, end), opt))


def cut(path, limit):
    """The size of the log, or the end of the line that contains byte number `limit`."""
    n = os.path.getsize(path)
    if limit and limit < n:
        with open(path, 'rb') as f:
            f.seek(limit); f.readline()
            return f.tell()
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('repo'); ap.add_argument('logs', nargs='+')
    ap.add_argument('--json', default=None); ap.add_argument('--level', type=int, default=10)
    ap.add_argument('--bytes', type=int, default=0, metavar='N', help='use only the first N bytes, up to the end of a line')
    ap.add_argument('--orders', type=int, default=0, metavar='N', help='also try N random orders of the columns')
    a = ap.parse_args()
    H = load_tool(a.repo)
    out = {'tool': H.__version__, 'zstd_level': a.level, 'logs': {}}
    for path in a.logs:
        n = cut(path, a.bytes)
        opt = dict(H.DEFAULT_ENC); opt.update(size='text', ua='plain', ref='plain')
        cols = H._read_columns(path, opt, 0, n)
        check = n <= CHECK_LIMIT
        print('%s: %d bytes%s' % (os.path.basename(path), n, '' if check else '  (too large for the self-check)'), flush=True)
        probe = Probe(H, cols, cache=check, check=check)
        del cols
        rows = []; by = {}; how = {}

        def compress(payload):
            ser = H._dumps(payload)
            return len(ser), len(zstd.ZstdCompressor(level=a.level, write_checksum=True).compress(ser))

        def measure(name, size, agent, ref, made_of=None):
            tool = check and name in TOOL_ENC
            if tool:
                enc, text = TOOL_ENC[name]
                if H._dumps(probe.payload(size, agent, ref, text)) != tool_payload(H, path, enc, n):
                    sys.exit('SELF-CHECK FAILED: the payload built here for %r differs from the tool\'s' % name)
            size_, z = compress(probe.payload(size, agent, ref)); how[name] = (size, agent, ref)
            r = {'variant': name, 'payload': size_, 'bytes': z, 'ratio': round(n / z, 3), 'checked_against_tool': tool,
                 'columns_decoded': bool(check and ('merged' in size + agent or 'with referrer' in agent or size == Q))}
            if made_of:
                r['made_of'] = made_of
            r['vs_independent_pct'] = round(100.0 * (z / (rows[0]['bytes'] if rows else z) - 1), 2)
            rows.append(r); by[name] = r
            print('    %-42s %12d B   ratio %7.2f   %+7.2f%% vs independent%s%s' % (
                name, z, r['ratio'], r['vs_independent_pct'], '   = tool' if tool else
                '   decoded' if r['columns_decoded'] else '', '   (%s)' % ' + '.join(made_of) if made_of else ''), flush=True)

        for name, size, agent, ref, condition in VARIANTS:
            if condition is None or probe.has_agent:
                measure(name, size, agent, ref)
        parts = {v[0]: v for v in VARIANTS}
        s = parts[min(MERGED_SIZE, key=lambda name: by[name]['bytes'])]
        if probe.has_agent:
            h = parts[min(MERGED_HOST, key=lambda name: by[name]['bytes'])]
            measure('best merging', s[1], h[2], h[3], [s[0], h[0]])
        else:
            measure('best merging', s[1], I, I, [s[0]])
        measure('default, size merged', s[1], P, P, [s[0]] + (['agent: predicted', 'referrer: predicted'] if probe.has_agent else []))
        out['logs'][os.path.basename(path)] = {'in_size': n, 'rows': rows}
        if a.orders:
            rnd = random.Random(1); columns = list(Probe.ORDER); sizes = {name: [] for name in how}
            for _ in range(a.orders):
                rnd.shuffle(columns)
                for name, parts in how.items():
                    p = probe.payload(*parts)
                    sizes[name].append(compress({k: p[k] for k in columns})[1])
            out['logs'][os.path.basename(path)]['orders'] = {'n': a.orders, 'seed': 1, 'bytes': sizes}
            print('    %d random orders of the columns: mean size (standard deviation) in %% of the size above' % a.orders)
            for name, z in sizes.items():
                b = by[name]['bytes']; sd = statistics.stdev(z) if len(z) > 1 else 0
                print('    %-42s %8.2f (%.2f)' % (name, 100.0 * statistics.mean(z) / b, 100.0 * sd / b))
        del probe
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(out, f, indent=1)
        print('wrote', a.json)


if __name__ == '__main__':
    main()
