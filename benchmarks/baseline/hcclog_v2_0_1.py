#!/usr/bin/env python3
"""HCCLog v2.0.1 — schema-aware columnar compression for bit-exact archival of web access logs.
Reference implementation of the Hybrid Columnar Compression (HCC) method:
- pure byte-level parsing (no UTF-8 decode) -> true bit-exact preservation
- multi-schema parser: S3 = combined + extra quoted field, S2 = combined, S0 = Common Log Format
- Ident/User columns, Size missing-flag ('-' vs 0), per-line EOL preservation
- timezone-independent UTC epoch delta encoding (machine TZ never consulted)
- Smart Dictionary (threshold >= 2, sentinel -1, raw overflow) for URL/Referer/UA/Request
- columns serialized as flat byte blobs / typed arrays; fallback lines kept verbatim as one blob
- container: pickle protocol 5 (loaded through a restricted unpickler) + Zstandard level 10
"""
__version__ = "2.0.1"

import sys, pickle, re, io
from array import array
from collections import Counter
import zstandard as zstd


class _SafeUnpickler(pickle.Unpickler):
    """Archives contain only primitive built-in types (dict/list/tuple/bytes/str/int/bool).
    Refusing every class lookup means opening an untrusted or tampered archive can
    never execute code."""

    def find_class(self, module, name):
        raise pickle.UnpicklingError(f'forbidden object in archive: {module}.{name}')


def _safe_loads(data):
    return _SafeUnpickler(io.BytesIO(data)).load()

MAGIC = b'HCCv2'
MONTHS = [b'Jan', b'Feb', b'Mar', b'Apr', b'May', b'Jun', b'Jul', b'Aug', b'Sep', b'Oct', b'Nov', b'Dec']
MONTH_NUM = {m: i + 1 for i, m in enumerate(MONTHS)}

QF = rb'((?:[^"\\]|\\.)*)'
PRE = rb'(\S+) (\S+) (\S+) \[([^\]]*)\] '
RE_S3 = re.compile(PRE + rb'"' + QF + rb' ' + QF + rb' ' + QF + rb'" (\d+|-) (\d+|-) "' + QF + rb'" "' + QF + rb'" "' + QF + rb'"\Z')
RE_S2 = re.compile(PRE + rb'"' + QF + rb' ' + QF + rb' ' + QF + rb'" (\d+|-) (\d+|-) "' + QF + rb'" "' + QF + rb'"\Z')
RE_S0 = re.compile(PRE + rb'"' + QF + rb'" (\d+|-) (\d+|-)\Z')

# ---------------- timestamp helpers (machine-TZ independent) ----------------
_day_cache = {}
_tz_cache = {}
from datetime import date

def ts_to_epoch(ts):
    """b'22/Jan/2019:03:56:14 +0330' -> (utc_epoch, tz_bytes) or None if nonstandard."""
    if len(ts) < 21 or ts[2:3] != b'/' or ts[6:7] != b'/' or ts[11:12] != b':' or ts[14:15] != b':' or ts[17:18] != b':' or ts[20:21] != b' ':
        return None
    daykey = ts[:11]
    day_epoch = _day_cache.get(daykey)
    if day_epoch is None:
        try:
            d = int(ts[0:2]); mon = MONTH_NUM.get(ts[3:6]); y = int(ts[7:11])
            if mon is None: return None
            day_epoch = (date(y, mon, d).toordinal() - 719163) * 86400
        except ValueError:
            return None
        _day_cache[daykey] = day_epoch
    tzb = ts[21:]
    off = _tz_cache.get(tzb)
    if off is None:
        if len(tzb) != 5 or tzb[0:1] not in (b'+', b'-'):
            return None
        try:
            off = (int(tzb[1:3]) * 3600 + int(tzb[3:5]) * 60) * (1 if tzb[0:1] == b'+' else -1)
        except ValueError:
            return None
        _tz_cache[tzb] = off
    try:
        sec = int(ts[12:14]) * 3600 + int(ts[15:17]) * 60 + int(ts[18:20])
    except ValueError:
        return None
    return day_epoch + sec - off, tzb

_rday_cache = {}

def epoch_to_ts(epoch, tzb, tz_off):
    local = epoch + tz_off
    days, sec = divmod(local, 86400)
    pref = _rday_cache.get(days)
    if pref is None:
        dt = date.fromordinal(days + 719163)
        pref = b'%02d/%s/%04d:' % (dt.day, MONTHS[dt.month - 1], dt.year)
        _rday_cache[days] = pref
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return b'%s%02d:%02d:%02d %s' % (pref, h, m, s, tzb)

# ---------------- encoders ----------------

def simple_dict_encode(vals):
    d = {}
    items = []
    idx = array('i')
    for v in vals:
        i = d.get(v)
        if i is None:
            i = len(d); d[v] = i; items.append(v)
        idx.append(i)
    return idx, b'\n'.join(items)

def simple_dict_decode(idx, blob):
    items = blob.split(b'\n') if blob else []
    return [items[i] for i in idx]

def smart_dict_encode(vals, threshold=2):
    cnt = Counter(vals)
    d = {}
    items = []
    idx = array('i')
    overflow = []
    for v in vals:
        if cnt[v] >= threshold:
            i = d.get(v)
            if i is None:
                i = len(d); d[v] = i; items.append(v)
            idx.append(i)
        else:
            idx.append(-1)
            overflow.append(v)
    return idx, b'\n'.join(items), b'\n'.join(overflow)

def smart_dict_decode(idx, blob, oblob):
    items = blob.split(b'\n') if blob else []
    over = oblob.split(b'\n') if oblob else []
    out = []
    oi = 0
    for i in idx:
        if i < 0:
            out.append(over[oi]); oi += 1
        else:
            out.append(items[i])
    return out

def rle_encode(arr):
    vals = array('q'); cnts = array('q')
    prev = None; c = 0
    for x in arr:
        if x == prev:
            c += 1
        else:
            if prev is not None:
                vals.append(prev); cnts.append(c)
            prev = x; c = 1
    if prev is not None:
        vals.append(prev); cnts.append(c)
    return vals, cnts

def rle_decode(vals, cnts):
    out = array('q')
    for v, c in zip(vals, cnts):
        out.extend(array('q', [v]) * c)
    return out

# ---------------- compress ----------------

def compress_file(inp, outp):
    schema_ids = array('b')
    host = []; ident = []; user = []
    epochs = array('q'); tz_vals = []
    method = []; proto = []; url = []; req0 = []
    status = []; sizes = array('q'); size_miss = array('b')
    size_anom = {}
    ref = []; ua = []; extra = []
    eol = array('b')          # per parsed line: 0=\n 1=\r\n 2=none
    fb_idx = array('q'); fb_lens = array('i'); fb_parts = []
    n_parsed = 0
    idx = 0

    with open(inp, 'rb') as f:
        for raw in f:
            if raw.endswith(b'\r\n'):
                body = raw[:-2]; e = 1
            elif raw.endswith(b'\n'):
                body = raw[:-1]; e = 0
            else:
                body = raw; e = 2

            m = RE_S3.match(body); sid = 3
            if m is None:
                m = RE_S2.match(body); sid = 2
            if m is None:
                m = RE_S0.match(body); sid = 0

            ok = m is not None
            if ok:
                g = m.groups()
                te = ts_to_epoch(g[3])
                if te is None:
                    ok = False
                else:
                    ep, tzb = te
                    if epoch_to_ts(ep, tzb, _tz_cache[tzb]) != g[3]:
                        ok = False   # nonstandard rendering -> preserve via fallback
            if ok:
                if sid == 0:
                    st, sz = g[5], g[6]
                elif sid == 2:
                    st, sz = g[7], g[8]
                else:
                    st, sz = g[7], g[8]
                if sz == b'-':
                    szv, sm = 0, 1
                else:
                    szv, sm = int(sz), 0
                    if b'%d' % szv != sz:
                        size_anom[n_parsed] = sz   # e.g. leading zeros
            if ok:
                schema_ids.append(sid)
                host.append(g[0]); ident.append(g[1]); user.append(g[2])
                epochs.append(ep); tz_vals.append(tzb)
                if sid == 0:
                    req0.append(g[4])
                else:
                    method.append(g[4]); url.append(g[5]); proto.append(g[6])
                    ref.append(g[9]); ua.append(g[10])
                    if sid == 3:
                        extra.append(g[11])
                status.append(st)
                sizes.append(szv); size_miss.append(sm)
                eol.append(e)
                n_parsed += 1
            else:
                fb_idx.append(idx); fb_lens.append(len(raw)); fb_parts.append(raw)
            idx += 1

    # deltas (first absolute)
    deltas = array('q')
    prev = 0
    for epv in epochs:
        deltas.append(epv - prev); prev = epv

    host_i, host_b = simple_dict_encode(host)
    ident_i, ident_b = simple_dict_encode(ident)
    user_i, user_b = simple_dict_encode(user)
    tz_i, tz_b = simple_dict_encode(tz_vals)
    meth_i, meth_b = simple_dict_encode(method)
    proto_i, proto_b = simple_dict_encode(proto)
    status_i, status_b = simple_dict_encode(status)
    url_i, url_b, url_o = smart_dict_encode(url)
    req_i, req_b, req_o = smart_dict_encode(req0)
    ref_i, ref_b, ref_o = smart_dict_encode(ref)
    ua_i, ua_b, ua_o = smart_dict_encode(ua)
    extra_i, extra_b, extra_o = smart_dict_encode(extra)
    st_rle_v, st_rle_c = rle_encode(status_i)
    sm_rle_v, sm_rle_c = rle_encode(size_miss)

    def A(a):
        return (a.typecode, a.tobytes())

    payload = {
        'v': 2,
        'n_lines': idx,
        'schema': A(schema_ids), 'eol': A(eol),
        'host': (A(host_i), host_b), 'ident': (A(ident_i), ident_b), 'user': (A(user_i), user_b),
        'deltas': A(deltas), 'tz': (A(tz_i), tz_b),
        'method': (A(meth_i), meth_b), 'proto': (A(proto_i), proto_b),
        'url': (A(url_i), url_b, url_o), 'req0': (A(req_i), req_b, req_o),
        'ref': (A(ref_i), ref_b, ref_o), 'ua': (A(ua_i), ua_b, ua_o), 'extra': (A(extra_i), extra_b, extra_o),
        'status_rle': (A(st_rle_v), A(st_rle_c)), 'status_dict': status_b,
        'sizes': A(sizes), 'size_miss_rle': (A(sm_rle_v), A(sm_rle_c)), 'size_anom': size_anom,
        'fallback': (A(fb_idx), A(fb_lens), b''.join(fb_parts)),
    }
    ser = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
    comp = zstd.ZstdCompressor(level=10).compress(ser)
    with open(outp, 'wb') as f:
        f.write(MAGIC + comp)
    sys.stderr.write(f'[hcclog] lines={idx} parsed={n_parsed} fallback={len(fb_lens)} '
                     f'(s3={sum(1 for s in schema_ids if s==3)} s2={sum(1 for s in schema_ids if s==2)} s0={sum(1 for s in schema_ids if s==0)})\n')
    print('Compression done.')

# ---------------- decompress ----------------

def compress_stats(path):
    pass

def decompress_file(inp, outp):
    with open(inp, 'rb') as f:
        blob = f.read()
    assert blob[:5] == MAGIC, 'not an HCCv2 file'
    payload = _safe_loads(zstd.ZstdDecompressor().decompress(blob[5:]))

    def U(t):
        a = array(t[0]); a.frombytes(t[1]); return a

    schema_ids = U(payload['schema']); eol = U(payload['eol'])
    host = simple_dict_decode(U(payload['host'][0]), payload['host'][1])
    ident = simple_dict_decode(U(payload['ident'][0]), payload['ident'][1])
    user = simple_dict_decode(U(payload['user'][0]), payload['user'][1])
    tzv = simple_dict_decode(U(payload['tz'][0]), payload['tz'][1])
    method = simple_dict_decode(U(payload['method'][0]), payload['method'][1])
    proto = simple_dict_decode(U(payload['proto'][0]), payload['proto'][1])
    url = smart_dict_decode(U(payload['url'][0]), payload['url'][1], payload['url'][2])
    req0 = smart_dict_decode(U(payload['req0'][0]), payload['req0'][1], payload['req0'][2])
    ref = smart_dict_decode(U(payload['ref'][0]), payload['ref'][1], payload['ref'][2])
    ua = smart_dict_decode(U(payload['ua'][0]), payload['ua'][1], payload['ua'][2])
    extra = smart_dict_decode(U(payload['extra'][0]), payload['extra'][1], payload['extra'][2])
    status_i = rle_decode(U(payload['status_rle'][0]), U(payload['status_rle'][1]))
    status_items = payload['status_dict'].split(b'\n') if payload['status_dict'] else []
    sizes = U(payload['sizes'])
    size_miss = rle_decode(U(payload['size_miss_rle'][0]), U(payload['size_miss_rle'][1]))
    size_anom = payload['size_anom']
    deltas = U(payload['deltas'])
    fb_idx = U(payload['fallback'][0]); fb_lens = U(payload['fallback'][1]); fb_blob = payload['fallback'][2]

    # rebuild fallback map
    fb_map = {}
    off = 0
    for i, ln in zip(fb_idx, fb_lens):
        fb_map[i] = fb_blob[off:off + ln]; off += ln

    epochs = array('q')
    cur = 0
    for d in deltas:
        cur += d; epochs.append(cur)

    EOLS = (b'\n', b'\r\n', b'')
    n_lines = payload['n_lines']
    pi = 0   # parsed index
    ci = {'m': 0}  # index within S2/S3 columns
    ri = {'r': 0}  # index within S0 requests
    ei = {'e': 0}  # index within S3-only extra column
    with open(outp, 'wb') as f:
        w = f.write
        for i in range(n_lines):
            fb = fb_map.get(i)
            if fb is not None:
                w(fb)
                continue
            sid = schema_ids[pi]
            tzb = tzv[pi]
            ts = epoch_to_ts(epochs[pi], tzb, _tz_cache.setdefault(tzb, (int(tzb[1:3]) * 3600 + int(tzb[3:5]) * 60) * (1 if tzb[0:1] == b'+' else -1)))
            st = status_items[status_i[pi]]
            if size_miss[pi]:
                sz = b'-'
            elif pi in size_anom:
                sz = size_anom[pi]
            else:
                sz = b'%d' % sizes[pi]
            head = host[pi] + b' ' + ident[pi] + b' ' + user[pi] + b' [' + ts + b'] '
            if sid == 0:
                k = ri['r']
                line = head + b'"' + req0[k] + b'" ' + st + b' ' + sz
                ri['r'] = k + 1
            else:
                k = ci['m']
                line = (head + b'"' + method[k] + b' ' + url[k] + b' ' + proto[k] + b'" ' + st + b' ' + sz +
                        b' "' + ref[k] + b'" "' + ua[k] + b'"')
                if sid == 3:
                    line += b' "' + extra[ei['e']] + b'"'
                    ei['e'] += 1
                ci['m'] = k + 1
            w(line + EOLS[eol[pi]])
            pi += 1
    print('Decompression done.')

if __name__ == '__main__':
    if len(sys.argv) < 4:
        print('Usage: python hcclog.py compress|decompress input output')
        sys.exit(1)
    if sys.argv[1] == 'compress':
        compress_file(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == 'decompress':
        decompress_file(sys.argv[2], sys.argv[3])
    else:
        print('Unknown mode')
