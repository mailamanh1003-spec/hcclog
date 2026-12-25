#!/usr/bin/env python3
"""Cross-field prediction against field merging, inside one framework.

usage: merge_probe.py <directory containing hcclog.py> <log> [<log> ...] [--json FILE] [--level 10]

Grabowski and Deorowicz (Automatyka 11(3), 2007) exploited the dependence of the response size on the request
and of the user agent on the client address by MERGING each pair of fields into one field before coding it.
HCCLog keeps the fields apart and PREDICTS the dependent field from the value last seen with the same key.
This script measures the two mechanisms on the same parsed columns, with everything else identical:

  independent   every field on its own: size as text, user agent and referrer through the dictionary
                (what `hcclog.py --enc size=text,ua=plain,ref=plain` stores)
  size: merged, strings   the request column (URL column for Combined lines) and the size column are replaced
                          by one column whose values are the two texts joined by a space, coded as the request
                          column is coded (a dictionary of the values that occur at least twice, the others
                          written once in place). This is merging as the 2007 transform did it: a known
                          request that appears with a new size is a new value and is stored again in full.
  size: merged, indices   the same, but a merged value is stored as two indices into the dictionaries of its
                          two fields, so a new combination costs two integers. Generous to merging.
  size: predicted, request only   a last-value predictor keyed by the request alone
  size: predicted    HCCLog's predictor, keyed by (request, status)       (`--enc ua=plain,ref=plain`)
  agent: merged, strings / indices   the host column and the user-agent column replaced by one column of pairs,
                          coded as the host column is coded (rank among the 255 most recent values)
  agent: predicted   HCCLog's predictor keyed by the host                 (`--enc size=text,ref=plain`)
  both merged, strings / both merged, indices / both predicted
  default            both predicted, and the referrer predicted from the host as well

The merged variants are analysis payloads, not a mode of the tool, and are not restored; each holds everything
a decoder would need. Every payload is serialized with the tool's own layout and compressed with Zstandard at
the given level, exactly as the tool compresses a member.

Self-check: the "predicted" and "independent" payloads are built here from one parse of the file; on logs of at
most 300 MB each of them is compared, byte for byte, with the payload the tool itself builds with the
corresponding --enc setting. A difference stops the script.
"""
import argparse, importlib.util, json, os, sys
from array import array
from collections import Counter

import zstandard as zstd

CHECK_LIMIT = 300 * 1000 * 1000


def load_tool(repo):
    spec = importlib.util.spec_from_file_location('hcclog', os.path.join(repo, 'hcclog.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pair_ids(a, b):
    """Two parallel index sequences -> (array of pair ids in order of first appearance, list of the pairs)."""
    seen = {}; ids = array('i'); get = seen.get
    for k in zip(a, b):
        i = get(k)
        if i is None:
            i = seen[k] = len(seen)
        ids.append(i)
    return ids, list(seen)


def smart_pairs(H, ids, pairs):
    """Code a column of pair ids as HCCLog's 'smart' dictionary codes a column of strings: pairs that occur at
    least twice get a dictionary slot, the others are written once, in line order, with index -1."""
    cnt = Counter(ids)
    remap = []; keep_a = array('i'); keep_b = array('i'); once_a = array('i'); once_b = array('i'); n = 0
    for i, (a, b) in enumerate(pairs):
        if cnt[i] > 1:
            remap.append(n); n += 1; keep_a.append(a); keep_b.append(b)
        else:
            remap.append(-1); once_a.append(a); once_b.append(b)
    return ('smartpairs', H.A(array('i', map(remap.__getitem__, ids))), H.A(keep_a), H.A(keep_b), H.A(once_a), H.A(once_b))


def mtf_pairs(H, ids, pairs):
    """Code a column of pair ids as HCCLog's 'mtf' codes the host column."""
    recent = []; inside = bytearray(len(pairs)); ranks = bytearray(); esc = array('i')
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
    return ('mtfpairs', bytes(ranks), H.A(esc), H.A(array('i', [p[0] for p in pairs])), H.A(array('i', [p[1] for p in pairs])))


def merged_strings(a_items, b_items, pairs):
    """The dictionary (value -> index) of the merged texts 'a b' of the pairs; b may be missing (index -1)."""
    return {(a_items[a] + b' ' + b_items[b]) if b >= 0 else a_items[a]: i for i, (a, b) in enumerate(pairs)}


def strings(d):
    """A plain list of the distinct values of a field (joined, with its length), in order of first appearance."""
    return (b'\n'.join(d), len(d))


def variants(H, c, cache=True):
    """c: the columns of one parse made with size=text, ua=plain, ref=plain (index arrays for every field).
    Yields (name, payload dictionary). The payloads share every column that the variant does not concern.
    cache=False builds the columns of each variant when it is needed and drops them afterwards: slower, but
    only one variant is in memory at a time (for the 3.5 GB log)."""
    lo, hi = 'dict', 'smart'
    fb_idx, fb_lens, fb_parts = c['fallback']
    schema = c['schema']
    base = {'v': 3, 'tool': H.__version__, 'n_lines': c['n_lines'], 'n_bytes': c['n_bytes'], 'crc32': c['crc32'],
            'schema': H.A(schema), 'eol': H.A(c['eol']),
            'fallback': H.enc_fallback(fb_idx, fb_lens, fb_parts, c['n_lines'])}
    for name in ('ident', 'user', 'method', 'proto'):
        base[name] = H.enc_ids(*c[name], lo)
    base['extra'] = H.enc_ids(*c['extra'], hi)
    base['status'] = H.enc_status(*c['status'], 'bytes')
    base['ts'] = H.enc_epochs(c['epochs'], 'auto')
    base['tz'] = H.enc_ids(*c['tz'], lo)

    host_x, host_d = c['host']; url_x, url_d = c['url']; req_x, req_d = c['req0']
    ua_x, ua_d = c['ua']; ref_x, ref_d = c['ref']; size_x, size_d = c['size']; status_x = c['status'][0]
    method_x = c['method'][0]

    # per-line views of the per-schema columns
    host23 = array('i'); size23 = array('i'); size0 = array('i')
    k0 = k1 = 0
    for pi, sid in enumerate(schema):
        if sid == 0:
            size0.append(size_x[pi]); k0 += 1
        else:
            host23.append(host_x[pi]); size23.append(size_x[pi]); k1 += 1
    size_items = list(size_d)

    def size_keys(with_status):             # the predictor's key of every parsed line, as the tool forms it
        k0 = k1 = 0
        for pi, sid in enumerate(schema):
            if sid == 0:
                yield (req_x[k0], -1, status_x[pi]) if with_status else (req_x[k0], -1); k0 += 1
            else:
                yield (method_x[k1], url_x[k1], status_x[pi]) if with_status else (method_x[k1], url_x[k1]); k1 += 1

    def predicted_size(with_status):
        flags, lit = H.predict(size_keys(with_status), map(size_items.__getitem__, size_x))
        return ('pred', flags, b'\n'.join(lit), len(lit))

    def predicted_from_host(x, d):
        f, lit = H.predict(host23, x)
        return ('pred', f, H.enc_ids(array('i', lit), d, hi))

    def plain_request():
        return {'url': H.enc_ids(url_x, url_d, hi), 'req0': H.enc_ids(req_x, req_d, hi)}

    def merged_size(as_strings):
        out = {}
        for name, x, d, sizes in (('url', url_x, url_d, size23), ('req0', req_x, req_d, size0)):
            ids, pairs = pair_ids(x, sizes)
            if as_strings:
                out[name] = H.enc_ids(ids, merged_strings(list(d), size_items, pairs), hi)
            else:
                out[name] = ('merged', smart_pairs(H, ids, pairs), strings(d))
        out['size'] = b'' if as_strings else strings(size_d)
        return out

    def merged_agent(as_strings):
        ua_all = array('i'); it = iter(ua_x)        # user agent of every parsed line; -1 where the schema has none
        for sid in schema:
            ua_all.append(next(it) if sid != 0 else -1)
        ids, pairs = pair_ids(host_x, ua_all)
        if as_strings:
            return {'host': H.enc_host(ids, merged_strings(list(host_d), list(ua_d), pairs), 'mtf'), 'ua': b''}
        return {'host': ('merged', mtf_pairs(H, ids, pairs), strings(host_d)), 'ua': strings(ua_d)}

    makers = {
        'size/independent': lambda: dict(plain_request(), size=H.enc_ids(size_x, size_d, 'text')),
        'size/merged, strings': lambda: merged_size(True),
        'size/merged, indices': lambda: merged_size(False),
        'size/predicted, request only': lambda: dict(plain_request(), size=predicted_size(False)),
        'size/predicted': lambda: dict(plain_request(), size=predicted_size(True)),
        'agent/independent': lambda: {'host': H.enc_host(host_x, host_d, 'mtf'), 'ua': H.enc_ids(ua_x, ua_d, hi)},
        'agent/merged, strings': lambda: merged_agent(True),
        'agent/merged, indices': lambda: merged_agent(False),
        'agent/predicted': lambda: {'host': H.enc_host(host_x, host_d, 'mtf'), 'ua': predicted_from_host(ua_x, ua_d)},
        'ref/independent': lambda: {'ref': H.enc_ids(ref_x, ref_d, hi)},
        'ref/predicted': lambda: {'ref': predicted_from_host(ref_x, ref_d)},
    }
    made = {}

    def part(name):
        if name in made:
            return made[name]
        v = makers[name]()
        if cache:
            made[name] = v
        return v

    ORDER = ('v', 'tool', 'enc', 'n_lines', 'n_bytes', 'crc32', 'schema', 'eol', 'fallback', 'host', 'ident', 'user',
             'method', 'proto', 'url', 'req0', 'extra', 'status', 'ts', 'tz', 'ua', 'ref', 'size')

    def build(size, agent, ref, enc):
        p = dict(base); p['enc'] = enc
        p.update(part('size/' + size)); p.update(part('agent/' + agent)); p.update(part('ref/' + ref))
        return {k: p[k] for k in ORDER}     # the order in which the tool writes the fields

    E = 'high=smart,host=mtf,low=dict,ref=%s,size=%s,status=bytes,ts=auto,ua=%s'
    I, P = 'independent', 'predicted'
    for name, size, agent, ref, enc in (
            ('independent', I, I, I, E % ('plain', 'text', 'plain')),
            ('size: merged, strings', 'merged, strings', I, I, 'probe'),
            ('size: merged, indices', 'merged, indices', I, I, 'probe'),
            ('size: predicted, request only', 'predicted, request only', I, I, 'probe'),
            ('size: predicted', P, I, I, E % ('plain', 'pred', 'plain')),
            ('agent: merged, strings', I, 'merged, strings', I, 'probe'),
            ('agent: merged, indices', I, 'merged, indices', I, 'probe'),
            ('agent: predicted', I, P, I, E % ('plain', 'text', 'pred')),
            ('both merged, strings', 'merged, strings', 'merged, strings', I, 'probe'),
            ('both merged, indices', 'merged, indices', 'merged, indices', I, 'probe'),
            ('both predicted', P, P, I, E % ('plain', 'pred', 'pred')),
            ('default', P, P, P, E % ('pred', 'pred', 'pred'))):
        yield name, build(size, agent, ref, enc)


TOOL_ENC = {'independent': {'size': 'text', 'ua': 'plain', 'ref': 'plain'},
            'size: predicted': {'ua': 'plain', 'ref': 'plain'},
            'agent: predicted': {'size': 'text', 'ref': 'plain'},
            'both predicted': {'ref': 'plain'},
            'default': {}}


def tool_payload(H, path, enc):
    opt = dict(H.DEFAULT_ENC); opt.update(enc)
    return H._dumps(H._build_payload(H._read_columns(path, opt, 0, os.path.getsize(path)), opt))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('repo'); ap.add_argument('logs', nargs='+')
    ap.add_argument('--json', default=None); ap.add_argument('--level', type=int, default=10)
    a = ap.parse_args()
    H = load_tool(a.repo)
    out = {'tool': H.__version__, 'zstd_level': a.level, 'logs': {}}
    for path in a.logs:
        n = os.path.getsize(path)
        opt = dict(H.DEFAULT_ENC); opt.update(size='text', ua='plain', ref='plain')
        cols = H._read_columns(path, opt, 0, n)
        check = n <= CHECK_LIMIT
        rows = []
        print('%s: %d bytes%s' % (os.path.basename(path), n, '' if check else '  (too large for the self-check)'))
        for name, payload in variants(H, cols, cache=check):
            ser = H._dumps(payload)
            del payload
            if check and name in TOOL_ENC:
                if ser != tool_payload(H, path, TOOL_ENC[name]):
                    sys.exit('SELF-CHECK FAILED: the payload built here for %r differs from the tool\'s' % name)
            size = len(zstd.ZstdCompressor(level=a.level, write_checksum=True).compress(ser))
            rows.append({'variant': name, 'payload': len(ser), 'bytes': size, 'ratio': round(n / size, 3),
                         'checked_against_tool': bool(check and name in TOOL_ENC)})
            del ser
        base = rows[0]['bytes']
        for r in rows:
            r['vs_independent_pct'] = round(100.0 * (r['bytes'] - base) / base, 2)
            print('    %-30s %12d B   ratio %7.2f   %+7.2f%% vs independent%s' % (
                r['variant'], r['bytes'], r['ratio'], r['vs_independent_pct'], '   = tool' if r['checked_against_tool'] else ''))
        out['logs'][os.path.basename(path)] = {'in_size': n, 'rows': rows}
        del cols
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(out, f, indent=1)
        print('wrote', a.json)


if __name__ == '__main__':
    main()
