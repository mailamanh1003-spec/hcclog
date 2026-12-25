#!/usr/bin/env python3
"""HCCLog v3.1.0 - schema-aware columnar compression for bit-exact archival of web access logs.

Reference implementation of the Hybrid Columnar Compression (HCC) method:
- pure byte-level parsing (no UTF-8 decode) -> true bit-exact preservation
- multi-schema parser: S3 = combined + extra quoted field, S2 = combined, S0 = Common Log Format
- every line that does not parse, or whose timestamp does not re-render to the same bytes, is kept verbatim
- timezone-independent UTC epoch timestamps (machine TZ never consulted)
- per-field encoders: dictionaries (plain / "smart" with a frequency threshold), one-byte timestamp deltas
  (signed when the lines are not in time order), recency-rank coding of the client host, and last-value
  prediction of the response size (from the request and status) and of the user-agent and referrer (from the
  client host)
- field values are replaced by dictionary indices while the file is read, so only a few small integers are kept
  per line (v2.0 kept every field of every line as a separate object)
- container: a small documented binary layout (no pickle) compressed with Zstandard or xz; optionally cut into
  independent members so that memory stays bounded and several processes can work at once
- every member stores the length and CRC-32 of the text it holds; decompression fails loudly if they are not
  reproduced, and a failed run never leaves a partial output file behind

Changes from v2.0.1 (see CHANGELOG.md): archive format 3 with the new encoders; linear-time parsing that
splits every line exactly as v2.0.1 did; selectable back-end; chunked / multi-process mode; archives written
by v2.0.x are still read, including those v2.0.1 itself could not read back (a dictionary whose only entry is
the empty string). v3.1.0 adds the signed one-byte timestamp code (sdelta8) and chooses between it and the
unsigned one for every archive member (the timestamps of a log in time order are stored as before); stores
the verbatim lines of a member compactly when they are more than 1% of its lines, so that a log in a format the
parser does not know costs no more than the back-end alone; and no longer keeps the data of a finished member
alive, which lowers peak memory and makes the memory of the chunked mode independent of the number of pieces.

usage:
  hcclog.py compress   <input.log> <output.hcc> [--backend zstd|xz] [--level N] [--chunk-mb M] [--jobs N]
                                                [--verify] [--enc key=value,...]
  hcclog.py decompress <input.hcc> <output.log>          (output "-" writes to standard output)
"""
__version__ = "3.1.0"

import sys, os, pickle, re, io, lzma, time, argparse, struct, multiprocessing
from array import array
from collections import Counter, defaultdict
from datetime import date
from zlib import crc32
import zstandard as zstd


class ArchiveError(Exception):
    """Not an HCCLog archive, a damaged archive, or a failed verification."""


class _SafeUnpickler(pickle.Unpickler):
    """Only used to read archives written by v2.0.x, which stored a pickle. Those hold nothing but primitive
    built-in types (dict/list/tuple/bytes/str/int/bool); refusing every class lookup means opening an
    untrusted or tampered archive can never execute code. This version writes no pickle (see _dumps)."""

    def find_class(self, module, name):
        raise pickle.UnpicklingError(f'forbidden object in archive: {module}.{name}')


def _safe_loads(data):
    return _SafeUnpickler(io.BytesIO(data)).load()


# An archive is one or more members, one after the other; each member restores a run of whole lines.
#   member (this version):  b'HCCv3' + length of the rest as 8 bytes little-endian + zstd(payload) or xz(payload)
#   v2.0.x archive:         b'HCCv2' + zstd(pickle of the payload), always a single member
MAGIC_V2 = b'HCCv2'
MAGIC = b'HCCv3'


# ---------------- payload serialization (format 3) ----------------
# The payload of a member is a map from field names to values, written with five length-prefixed types
# (integers little-endian). It can be read without Python, and reading it never allocates more than its own size.
#   01 <int64>                       integer
#   02 <uint64 n> <n bytes>          byte string
#   03 <uint64 n> <n bytes UTF-8>    text
#   04 <uint32 n> <n values>         tuple
#   05 <uint32 n> <n (key, value)>   map

# _put and _get are module-level functions on purpose. Written as functions nested in _dumps and _loads they
# would refer to themselves through a closure, a reference cycle that kept the list of serialized parts (or the
# whole payload being read) alive until the next run of the cycle collector.

def _put(o, add):
    if isinstance(o, int) and not isinstance(o, bool):
        add(b'\x01' + struct.pack('<q', o))
    elif isinstance(o, (bytes, bytearray)):
        add(b'\x02' + struct.pack('<Q', len(o))); add(o)
    elif isinstance(o, str):
        b = o.encode('utf-8')
        add(b'\x03' + struct.pack('<Q', len(b)) + b)
    elif isinstance(o, tuple):
        add(b'\x04' + struct.pack('<I', len(o)))
        for x in o:
            _put(x, add)
    elif isinstance(o, dict):
        add(b'\x05' + struct.pack('<I', len(o)))
        for k, v in o.items():
            _put(k, add); _put(v, add)
    else:
        raise TypeError('cannot store %r' % type(o))


def _dumps(obj):
    out = []
    _put(obj, out.append)
    return b''.join(out)


def _get(data, end, pos):
    tag = data[pos]; pos += 1
    if tag == 1:
        return struct.unpack_from('<q', data, pos)[0], pos + 8
    if tag == 2 or tag == 3:
        n = struct.unpack_from('<Q', data, pos)[0]; pos += 8
        if n > end - pos:
            raise ValueError('a field runs past the end of the payload')
        b = data[pos:pos + n]
        return (b if tag == 2 else b.decode('utf-8')), pos + n
    if tag == 4 or tag == 5:
        n = struct.unpack_from('<I', data, pos)[0]; pos += 4
        if n > end - pos:
            raise ValueError('a field runs past the end of the payload')
        if tag == 4:
            items = []
            for _ in range(n):
                v, pos = _get(data, end, pos); items.append(v)
            return tuple(items), pos
        d = {}
        for _ in range(n):
            k, pos = _get(data, end, pos); v, pos = _get(data, end, pos); d[k] = v
        return d, pos
    raise ValueError('unknown field type %d' % tag)


def _loads(data):
    end = len(data)
    obj, pos = _get(data, end, 0)
    if pos != end:
        raise ValueError('unexpected bytes after the payload')
    return obj


MONTHS = [b'Jan', b'Feb', b'Mar', b'Apr', b'May', b'Jun', b'Jul', b'Aug', b'Sep', b'Oct', b'Nov', b'Dec']
MONTH_NUM = {m: i + 1 for i, m in enumerate(MONTHS)}

# Encoder choices. The first value of each tuple is the default; the others exist for ablation studies.
ENC_CHOICES = {
    'ts':     ('auto', 'delta8', 'sdelta8', 'delta64', 'text'),
    #          timestamps: delta8 or sdelta8, whichever needs fewer escapes / 1-byte deltas 0..254 with escape /
    #          1-byte signed deltas -127..127 with escape / 8-byte deltas / raw text
    'host':   ('mtf', 'dict', 'text'),         # client host: recency rank / plain dictionary / raw text
    'size':   ('pred', 'int', 'text'),         # response size: last-value prediction / integer array / raw text
    'status': ('bytes', 'rle', 'text'),        # status: one byte per line / run-length / raw text
    'high':   ('smart', 'dict', 'text'),       # URL, request, referrer, user-agent, extra field
    'low':    ('dict', 'text'),                # ident, user, method, protocol, time zone
    'ua':     ('pred', 'plain'),               # user-agent: the one this host sent last time / as the other fields
    'ref':    ('pred', 'plain'),               # referrer: the one this host sent last time / as the other fields
}
DEFAULT_ENC = {k: v[0] for k, v in ENC_CHOICES.items()}

# ---------------- line parsing ----------------
# QF is the body of a quoted field: any bytes except an unescaped double quote. It is the same language as the
# v2.0 pattern ((?:[^"\\]|\\.)*), written so the regex engine does not branch on every byte.
QF = rb'([^"\\]*(?:\\.[^"\\]*)*)'
PRE = rb'(\S+) (\S+) (\S+) \[([^\]]*)\] '
RE_S3 = re.compile(PRE + rb'"' + QF + rb'" (\d+|-) (\d+|-) "' + QF + rb'" "' + QF + rb'" "' + QF + rb'"\Z')
RE_S2 = re.compile(PRE + rb'"' + QF + rb'" (\d+|-) (\d+|-) "' + QF + rb'" "' + QF + rb'"\Z')
RE_S0 = re.compile(PRE + rb'"' + QF + rb'" (\d+|-) (\d+|-)\Z')
# Fast path: when method, URL and protocol contain no space, quote or backslash, the request can be split in
# only one way, so these patterns return the same groups as the general path below without any backtracking.
RP = rb'([^" \\]*)'
RE_S3F = re.compile(PRE + rb'"' + RP + rb' ' + RP + rb' ' + RP + rb'" (\d+|-) (\d+|-) "' + QF + rb'" "' + QF + rb'" "' + QF + rb'"\Z')
RE_S2F = re.compile(PRE + rb'"' + RP + rb' ' + RP + rb' ' + RP + rb'" (\d+|-) (\d+|-) "' + QF + rb'" "' + QF + rb'"\Z')
_ESCAPE = re.compile(rb'\\.')
_ORDER = [3, 2, 0]           # the schema of the previous parsed line is tried first


def split_request(req):
    """b'GET /a b HTTP/1.1' -> (b'GET /a', b'b', b'HTTP/1.1'): split at the last two spaces that are not the
    second byte of a backslash escape. None if there are fewer than two such spaces.
    This is what v2.0's greedy three-part pattern produced, computed in linear time."""
    s = req if b'\\' not in req else _ESCAPE.sub(b'\x00\x00', req)     # hide escaped bytes, keep positions
    i = s.rfind(b' ')
    if i < 0:
        return None
    j = s.rfind(b' ', 0, i)
    if j < 0:
        return None
    return req[:j], req[j + 1:i], req[i + 1:]


def parse_line(body):
    """One log line without its line ending ->
    (sid, host, ident, user, timestamp, a, b, c, status, size, referrer, user_agent, extra), or None.
    sid 3 / 2: a, b, c = method, URL, protocol.   sid 0: a = the whole request, b = c = None."""
    for sid in _ORDER:
        if sid == 0:
            m = RE_S0.match(body)
            if m is None:
                continue
            g = m.groups()
            r = (0, g[0], g[1], g[2], g[3], g[4], None, None, g[5], g[6], None, None, None)
        elif sid == 3:
            m = RE_S3F.match(body)
            if m is not None:
                r = (3,) + m.groups()
            else:
                m = RE_S3.match(body)
                if m is None:
                    continue
                g = m.groups()
                q = split_request(g[4])
                if q is None:
                    continue
                r = (3, g[0], g[1], g[2], g[3], q[0], q[1], q[2], g[5], g[6], g[7], g[8], g[9])
        else:
            m = RE_S2F.match(body)
            if m is not None:
                r = (2,) + m.groups() + (None,)
            else:
                m = RE_S2.match(body)
                if m is None:
                    continue
                g = m.groups()
                q = split_request(g[4])
                if q is None:
                    continue
                r = (2, g[0], g[1], g[2], g[3], q[0], q[1], q[2], g[5], g[6], g[7], g[8], None)
        if _ORDER[0] != sid:
            _ORDER.remove(sid); _ORDER.insert(0, sid)
        return r
    return None


# ---------------- timestamp helpers (machine-TZ independent) ----------------
_day_cache = {}
_tz_cache = {}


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


def _tz_offset(tzb):
    off = _tz_cache.get(tzb)
    if off is None:
        off = (int(tzb[1:3]) * 3600 + int(tzb[3:5]) * 60) * (1 if tzb[0:1] == b'+' else -1)
        _tz_cache[tzb] = off
    return off


# ---------------- column encoders ----------------
# While the file is read, every column is held as an array of indices into a dictionary of its distinct values
# (in order of first appearance). Each encoder turns that into a tuple whose first item names the encoding, so the
# decoder needs no other information. Lists of byte strings are stored joined by b'\n' (a field never contains a
# newline) TOGETHER WITH THEIR LENGTH: without it, a list holding one empty string looks like an empty list.

_BIG_ENDIAN = sys.byteorder == 'big'


def A(a):
    """array -> (type code, bytes). Integers are always stored little-endian, whatever machine writes the archive."""
    if _BIG_ENDIAN:
        a = array(a.typecode, a); a.byteswap()
    return (a.typecode, a.tobytes())


def U(t):
    a = array(t[0]); a.frombytes(t[1])
    if _BIG_ENDIAN:
        a.byteswap()
    return a


def _join(items):
    return b'\n'.join(items)


def _split(blob, n):
    return blob.split(b'\n') if n else []


def enc_ids(x, d, how):
    """x: array of dictionary indices, one per line; d: the dictionary (value -> index). Stored column:
    'text'  - the values themselves, one per line (no dictionary; for ablation)
    'dict'  - the indices and the dictionary
    'smart' - a dictionary only for values that occur at least twice; a value that occurs once is written once,
              in line order, and its index is -1."""
    items = list(d)
    if how == 'text':
        return ('text', _join(map(items.__getitem__, x)), len(x))
    if how == 'dict':
        return ('dict', A(x), _join(items), len(items))
    cnt = Counter(x)
    remap = []; keep = []; once = []
    for i, v in enumerate(items):
        if cnt[i] > 1:
            remap.append(len(keep)); keep.append(v)
        else:
            remap.append(-1); once.append(v)
    return ('smart', A(array('i', map(remap.__getitem__, x))), _join(keep), len(keep), _join(once), len(once))


def smart_dict_decode(idx, items, over):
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


def dec_strings(col):
    kind = col[0]
    if kind == 'text':
        return _split(col[1], col[2])
    if kind == 'dict':
        items = _split(col[2], col[3])
        return [items[i] for i in U(col[1])]
    if kind == 'smart':
        return smart_dict_decode(U(col[1]), _split(col[2], col[3]), _split(col[4], col[5]))
    raise ValueError('unknown string encoding %r' % (kind,))


MTF_WINDOW = 255


def enc_host(x, d, how):
    """mtf: the position of the host among the 255 most recently seen distinct hosts (one byte; requests from one
    client arrive in bursts), or 255 followed by its dictionary index in a side array."""
    if how != 'mtf':
        return enc_ids(x, d, how)
    recent = []; inside = bytearray(len(d)); ranks = bytearray(); esc = array('i')
    for i in x:
        if inside[i]:
            r = recent.index(i)
            ranks.append(r)
            if r:
                recent.insert(0, recent.pop(r))
        else:
            ranks.append(255); esc.append(i)
            recent.insert(0, i); inside[i] = 1
            if len(recent) > MTF_WINDOW:
                inside[recent.pop()] = 0
    return ('mtf', bytes(ranks), A(esc), _join(d), len(d))


def dec_host(col):
    if col[0] != 'mtf':
        return dec_strings(col)
    items = _split(col[3], col[4]); esc = iter(U(col[2]))
    recent = []; out = []
    for r in col[1]:
        if r == 255:
            i = next(esc); recent.insert(0, i)
            if len(recent) > MTF_WINDOW:
                recent.pop()
        else:
            i = recent[r]
            if r:
                recent.insert(0, recent.pop(r))
        out.append(items[i])
    return out


def enc_status(x, d, how):
    if how == 'text':
        return enc_ids(x, d, 'text')
    if how == 'rle':
        v, c = rle_encode(x)
        return ('rle', A(v), A(c), _join(d), len(d))
    if len(d) <= 256:
        return ('bytes', array('B', x).tobytes(), _join(d), len(d))    # one byte per line
    return ('dict', A(x), _join(d), len(d))


def dec_status(col):
    kind = col[0]
    if kind == 'bytes':
        items = _split(col[2], col[3])
        return [items[i] for i in col[1]]
    if kind == 'rle':
        items = _split(col[3], col[4])
        return [items[i] for i in rle_decode(U(col[1]), U(col[2]))]
    return dec_strings(col)


def _enc_sdelta8(epochs):
    b = bytearray(); esc = array('q'); prev = 0
    for e in epochs:
        x = e - prev; prev = e
        if -128 < x < 128:
            b.append(x + x if x >= 0 else -x - x - 1)       # 0, -1, 1, -2, 2, ... -> 0, 1, 2, 3, 4, ...
        else:
            b.append(255); esc.append(x)
    return ('sdelta8', bytes(b), A(esc))


def enc_epochs(epochs, how):
    """Timestamps (seconds since 1970-01-01 UTC) as differences from the previous parsed line.
    delta8  - one byte for a difference of 0..254 seconds; 255 = escape, the difference is in a side array
    sdelta8 - one byte for a difference of -127..127 seconds (0, -1, 1, -2, ... stored as 0, 1, 2, 3, ...);
              255 = escape. For logs whose lines are not in time order.
    auto    - sdelta8 if it needs fewer escapes than delta8, otherwise delta8. Decided for each archive member;
              a log in time order is therefore stored exactly as version 3.0 stored it.
    delta64 - every difference as a 64-bit integer (version 2.0)"""
    if how == 'delta64':
        d = array('q'); prev = 0
        for e in epochs:
            d.append(e - prev); prev = e
        return ('delta64', A(d))
    if how == 'sdelta8':
        return _enc_sdelta8(epochs)
    b = bytearray(); esc = array('q'); prev = 0
    far = 0                                 # the number of escapes sdelta8 would need
    for e in epochs:
        x = e - prev; prev = e
        if 0 <= x < 255:
            b.append(x)
            if x > 127:
                far += 1
        else:
            b.append(255); esc.append(x)
            if not -128 < x < 0:
                far += 1
    if how == 'auto' and far < len(esc):
        return _enc_sdelta8(epochs)
    return ('delta8', bytes(b), A(esc))


_UNSIGN = [(v >> 1) if v % 2 == 0 else -((v + 1) >> 1) for v in range(255)]      # sdelta8 byte -> difference


def dec_epochs(col):
    out = array('q'); cur = 0
    kind = col[0]
    if kind == 'delta64':
        for x in U(col[1]):
            cur += x; out.append(cur)
        return out
    if kind == 'delta8':
        esc = iter(U(col[2]))
        for x in col[1]:
            cur += next(esc) if x == 255 else x
            out.append(cur)
        return out
    if kind == 'sdelta8':
        esc = iter(U(col[2])); signed = _UNSIGN
        for x in col[1]:
            cur += next(esc) if x == 255 else signed[x]
            out.append(cur)
        return out
    raise ValueError('unknown timestamp encoding %r' % (kind,))


def predict(keys, vals):
    """Last-value prediction: flag 1 = "same value as the last line with this key", else 0 and the value is kept."""
    last = {}; flags = bytearray(); lit = []
    for k, v in zip(keys, vals):
        if last.get(k) == v:
            flags.append(1)
        else:
            flags.append(0); lit.append(v); last[k] = v
    return bytes(flags), lit


def unpredict(keys, flags, lit):
    last = {}; out = []; it = iter(lit)
    for k, f in zip(keys, flags):
        if f:
            v = last[k]
        else:
            v = next(it); last[k] = v
        out.append(v)
    return out


INT_MAX_DIGITS = 18          # longer digit strings are kept as text (no int overflow, no parsing cost)


def enc_sizes_int(raw):
    """v2.0-style: an integer array plus the exceptions ('-' and renderings such as leading zeros)."""
    sizes = array('q'); miss = bytearray(); where = array('q'); odd = []
    for n, sz in enumerate(raw):
        if sz == b'-':
            sizes.append(0); miss.append(1); continue
        miss.append(0)
        if len(sz) > INT_MAX_DIGITS:
            sizes.append(0); where.append(n); odd.append(sz); continue
        v = int(sz); sizes.append(v)
        if b'%d' % v != sz:
            where.append(n); odd.append(sz)
    return ('int', A(sizes), bytes(miss), A(where), _join(odd), len(odd))


def dec_sizes_int(col):
    sizes = U(col[1]); miss = col[2]; anom = dict(zip(U(col[3]), _split(col[4], col[5])))
    return [b'-' if miss[n] else anom[n] if n in anom else b'%d' % sizes[n] for n in range(len(sizes))]


# ---------------- compress ----------------

def enc_fallback(idx, lens, parts, n_lines):
    """The lines kept verbatim: their line numbers (idx), their lengths (lens) and the lines themselves (parts),
    each with its line ending. Stored as
    (line numbers, lengths, text)          when at most 1% of the lines of the member are verbatim, as in v3.0;
    ('runs', first lines, counts, text)    otherwise: the runs of consecutive verbatim lines. The lengths are not
                                           stored, since every verbatim line ends at the next line feed (the last
                                           one may end with the text). A file in which no line parses then costs
                                           two numbers on top of its text, instead of sixteen bytes per line."""
    blob = b''.join(parts)
    if len(idx) * 100 <= n_lines:
        return (A(idx), A(lens), blob)
    starts = array('q'); counts = array('q'); prev = -2
    for i in idx:
        if i == prev + 1:
            counts[-1] += 1
        else:
            starts.append(i); counts.append(1)
        prev = i
    return ('runs', A(starts), A(counts), blob)


def dec_fallback(fb):
    """-> {line number: the line as it was read, with its line ending}"""
    out = {}
    if fb[0] != 'runs':
        blob = fb[2]; off = 0
        for i, ln in zip(U(fb[0]), U(fb[1])):
            out[i] = blob[off:off + ln]; off += ln
        return out
    starts = U(fb[1]); counts = U(fb[2]); blob = fb[3]
    n = blob.count(b'\n') + (1 if blob and not blob.endswith(b'\n') else 0)
    if len(starts) != len(counts) or min(counts, default=1) < 1 or sum(counts) != n:
        raise ValueError('the runs of verbatim lines do not match their text')
    pos = 0; find = blob.find; end = len(blob)
    for s, c in zip(starts, counts):
        for i in range(s, s + c):
            j = find(b'\n', pos) + 1 or end      # no line feed left: the unterminated last line of the file
            out[i] = blob[pos:j]; pos = j
    return out


class _Range(io.RawIOBase):
    """Read-only view of the bytes [start, end) of an open binary file."""

    def __init__(self, f, start, end):
        f.seek(start)
        self.f = f; self.left = end - start; self.pos = 0

    def readable(self):
        return True

    def readinto(self, b):
        n = min(len(b), self.left)
        if n <= 0:
            return 0
        n = self.f.readinto(memoryview(b)[:n])
        self.left -= n; self.pos += n
        return n


def _read_columns(inp, opt, start, end):
    """Parse stage: one pass over the bytes [start, end) of the file. A field value is replaced by its dictionary
    index as soon as it is parsed, so nothing but small integers is kept per line."""
    cols = {}

    def col(name):
        d = defaultdict(); d.default_factory = d.__len__    # d[value] -> its index; a new value gets the next one
        x = array('i'); cols[name] = (x, d)
        return d, x.append

    d_host, add_host = col('host')
    d_ident, add_ident = col('ident')
    d_user, add_user = col('user')
    d_tz, add_tz = col('tz')
    d_ts, add_ts = col('ts')                            # used only with ts=text
    d_method, add_method = col('method')
    d_url, add_url = col('url')
    d_proto, add_proto = col('proto')
    d_req0, add_req0 = col('req0')                      # S0: the whole request
    d_ref, add_ref = col('ref')
    d_ua, add_ua = col('ua')
    d_extra, add_extra = col('extra')
    d_status, add_status = col('status')
    d_size, add_size = col('size')                      # used only with size=int or size=text
    schema_ids = array('b'); add_sid = schema_ids.append
    eol = array('b'); add_eol = eol.append              # per parsed line: 0=\n 1=\r\n 2=none
    epochs = array('q'); add_ep = epochs.append
    host23 = array('i'); add_host23 = host23.append     # host index of the S2/S3 lines, for ua=pred / ref=pred
    fb_idx = array('q'); fb_lens = array('q'); fb_parts = []
    size_flags = bytearray(); add_flag = size_flags.append
    size_lit = []; add_lit = size_lit.append
    last_size = {}; seen_size = last_size.get           # (request, status) -> the size it had last time
    size_pred = opt['size'] == 'pred'
    keep_ts_text = opt['ts'] == 'text'
    need_host23 = opt['ua'] == 'pred' or opt['ref'] == 'pred'
    parse = parse_line; tz_off = _tz_cache
    last_ts = None; ep = tzi = tsi = 0
    n = 0; crc = 0

    with open(inp, 'rb') as f0:
        piece = _Range(f0, start, end)
        for raw in io.BufferedReader(piece, 1 << 20):
            crc = crc32(raw, crc)
            if raw.endswith(b'\n'):
                if raw.endswith(b'\r\n'):
                    body = raw[:-2]; e = 1
                else:
                    body = raw[:-1]; e = 0
            else:
                body = raw; e = 2

            p = parse(body)
            if p is not None:
                ts = p[4]
                if ts != last_ts:           # consecutive lines usually carry the same timestamp
                    te = ts_to_epoch(ts)
                    if te is None or epoch_to_ts(te[0], te[1], tz_off[te[1]]) != ts:
                        p = None            # nonstandard rendering -> keep the line verbatim
                    else:
                        ep = te[0]; last_ts = ts
                        tzi = d_tz[te[1]]
                        if keep_ts_text:
                            tsi = d_ts[ts]
            if p is None:
                fb_idx.append(n); fb_lens.append(len(raw)); fb_parts.append(raw)
                n += 1
                continue

            sid, h, idn, usr, ts, a, b, c, st, sz, rf, uag, ex = p
            add_sid(sid)
            ih = d_host[h]; add_host(ih)
            add_ident(d_ident[idn]); add_user(d_user[usr])
            add_ep(ep); add_tz(tzi)
            if keep_ts_text:
                add_ts(tsi)
            if sid == 0:
                ia = d_req0[a]; add_req0(ia); ib = -1
            else:
                ia = d_method[a]; add_method(ia)
                ib = d_url[b]; add_url(ib)
                add_proto(d_proto[c])
                add_ref(d_ref[rf]); add_ua(d_ua[uag])
                if need_host23:
                    add_host23(ih)
                if sid == 3:
                    add_extra(d_extra[ex])
            ist = d_status[st]; add_status(ist)
            if size_pred:
                k = (ia, ib, ist)
                if seen_size(k) == sz:
                    add_flag(1)
                else:
                    add_flag(0); add_lit(sz); last_size[k] = sz
            else:
                add_size(d_size[sz])
            add_eol(e)
            n += 1

    for _x, d in cols.values():
        d.default_factory = None    # d -> d.__len__ -> d is a reference cycle; broken here, the dictionaries of a
                                    # piece are freed as soon as it is encoded, not at the next cycle collection
    cols.update(n_lines=n, n_bytes=piece.pos, crc32=crc, schema=schema_ids, eol=eol, epochs=epochs, host23=host23,
                fallback=(fb_idx, fb_lens, fb_parts), size_flags=size_flags, size_lit=size_lit)
    return cols


def _build_payload(c, opt):
    """Encode stage: parse-stage columns -> the dictionary that is serialized. Empties `c` as it goes, so the
    index arrays are released as soon as they have been encoded."""
    hi, lo = opt['high'], opt['low']
    fb_idx, fb_lens, fb_parts = c.pop('fallback')
    p = {'v': 3, 'tool': __version__, 'enc': ','.join('%s=%s' % kv for kv in sorted(opt.items())),
         'n_lines': c.pop('n_lines'), 'n_bytes': c.pop('n_bytes'), 'crc32': c.pop('crc32'),
         'schema': A(c.pop('schema')), 'eol': A(c.pop('eol'))}
    p['fallback'] = enc_fallback(fb_idx, fb_lens, fb_parts, p['n_lines'])
    del fb_idx, fb_lens, fb_parts
    host23 = c.pop('host23')
    p['host'] = enc_host(*c.pop('host'), opt['host'])
    for name in ('ident', 'user', 'method', 'proto'):
        p[name] = enc_ids(*c.pop(name), lo)
    for name in ('url', 'req0', 'extra'):
        p[name] = enc_ids(*c.pop(name), hi)
    p['status'] = enc_status(*c.pop('status'), opt['status'])
    if opt['ts'] == 'text':
        p['ts'] = enc_ids(*c.pop('ts'), 'text')
    else:
        p['ts'] = enc_epochs(c.pop('epochs'), opt['ts'])
        p['tz'] = enc_ids(*c.pop('tz'), lo)
    for name in ('ua', 'ref'):
        x, d = c.pop(name)
        if opt[name] == 'pred':
            flags, lit = predict(host23, x)
            p[name] = ('pred', flags, enc_ids(array('i', lit), d, hi))
        else:
            p[name] = enc_ids(x, d, hi)
    if opt['size'] == 'pred':
        lit = c.pop('size_lit')
        p['size'] = ('pred', bytes(c.pop('size_flags')), _join(lit), len(lit))
    else:
        x, d = c.pop('size')
        if opt['size'] == 'int':
            items = list(d)
            p['size'] = enc_sizes_int([items[i] for i in x])
        else:
            p['size'] = enc_ids(x, d, 'text')
    c.clear()
    return p


def _output(path):
    """-> (name to write to, name to rename it to when complete). Writing under a temporary name means a failed
    run never leaves a truncated file under the final name. Devices and pipes are written to directly."""
    if os.path.exists(path) and not os.path.isfile(path):
        return path, None
    return path + '.part', path


def _compress_member(task):
    """One piece of the input -> one archive member. Runs in a worker process when jobs > 1.
    -> (member bytes, [lines, parsed, s3, s2, s0, payload bytes], [parse, encode, serialize, back-end seconds])"""
    inp, start, end, opt, backend, level = task
    t0 = time.perf_counter()
    cols = _read_columns(inp, opt, start, end)
    schema = cols['schema']
    stats = [cols['n_lines'], len(schema), schema.count(3), schema.count(2), schema.count(0)]
    del schema
    t1 = time.perf_counter()
    payload = _build_payload(cols, opt)
    t2 = time.perf_counter()
    ser = _dumps(payload)
    del payload
    t3 = time.perf_counter()
    if backend == 'zstd':
        comp = zstd.ZstdCompressor(level=level, write_checksum=True).compress(ser)
    else:
        comp = lzma.compress(ser, format=lzma.FORMAT_XZ, preset=level)
    t4 = time.perf_counter()
    return MAGIC + struct.pack('<Q', len(comp)) + comp, stats + [len(ser)], [t1 - t0, t2 - t1, t3 - t2, t4 - t3]


def _split_points(path, size, chunk):
    """Offsets that cut the file into pieces of about `chunk` bytes, each ending at the end of a line."""
    cuts = [0]
    if chunk > 0:
        with open(path, 'rb') as f:
            while cuts[-1] + chunk < size:
                f.seek(cuts[-1] + chunk)
                f.readline()                # the line that straddles the cut stays in the piece before it
                if f.tell() >= size:
                    break
                cuts.append(f.tell())
    cuts.append(size)
    return cuts


def compress_file(inp, outp, backend='zstd', level=None, enc=None, verify=False, chunk_mb=0, jobs=1):
    """Compress the log file `inp` into the archive `outp`.
    chunk_mb=0 (default): the whole file becomes one member - best ratio, memory grows with the file.
    chunk_mb=M: the file is cut at line ends into pieces of about M MiB, each compressed on its own - bounded
    memory, and with jobs=N the pieces are compressed by N processes. jobs > 1 alone implies chunk_mb=256."""
    opt = dict(DEFAULT_ENC)
    opt.update(enc or {})
    for k, v in opt.items():
        if k not in ENC_CHOICES or v not in ENC_CHOICES[k]:
            raise ValueError('unknown encoder option %s=%s' % (k, v))
    if backend not in ('zstd', 'xz'):
        raise ValueError('unknown back-end %r' % (backend,))
    if level is None:
        level = 10 if backend == 'zstd' else 6
    if not (1 <= level <= 22 if backend == 'zstd' else 0 <= level <= 9):
        raise ValueError('level %r is out of range for %s' % (level, backend))
    if jobs < 1 or chunk_mb < 0:
        raise ValueError('jobs must be at least 1 and chunk_mb must not be negative')
    if jobs > 1 and not chunk_mb:
        chunk_mb = 256

    t0 = time.perf_counter()
    size = os.path.getsize(inp)
    cuts = _split_points(inp, size, int(chunk_mb * 1048576))
    tasks = [(inp, a, b, opt, backend, level) for a, b in zip(cuts, cuts[1:])]
    jobs = min(jobs, len(tasks))
    stats = [0] * 6; times = [0.0] * 4; n_out = 0
    tmp, final = _output(outp)
    try:
        with open(tmp, 'wb') as f:
            pool = multiprocessing.Pool(jobs) if jobs > 1 else None
            try:
                for member, st, tm in (pool.imap(_compress_member, tasks) if pool else map(_compress_member, tasks)):
                    f.write(member); n_out += len(member)
                    stats = [x + y for x, y in zip(stats, st)]; times = [x + y for x, y in zip(times, tm)]
            finally:
                if pool:
                    pool.terminate(); pool.join()
        if final:
            os.replace(tmp, final)
    finally:
        if final and os.path.exists(tmp):
            os.remove(tmp)
    t1 = time.perf_counter()
    extra = ''
    if verify:
        _verify(inp, outp)
        extra = ' verify=%.2fs' % (time.perf_counter() - t1)
    n_lines, n_parsed, s3, s2, s0, n_ser = stats
    members = '' if len(tasks) == 1 else ' members=%d jobs=%d' % (len(tasks), jobs)
    sys.stderr.write(f'[hcclog] lines={n_lines} parsed={n_parsed} fallback={n_lines - n_parsed} '
                     f'(s3={s3} s2={s2} s0={s0}){members}\n')
    sys.stderr.write(f'[hcclog-time] parse={times[0]:.2f}s encode={times[1]:.2f}s serialize={times[2]:.2f}s '
                     f'{backend}-{level}={times[3]:.2f}s wall={t1 - t0:.2f}s{extra} payload={n_ser} archive={n_out}\n')
    print('Compression done.' + (' Verified: the archive restores the input byte for byte.' if verify else ''))


def _verify(original, archive):
    """Restore the archive in memory, piece by piece, and compare it with the original byte for byte."""
    failed = ArchiveError('verification FAILED: %s does not restore %s exactly' % (archive, original))
    with open(original, 'rb') as f:
        def same(chunk):
            if f.read(len(chunk)) != chunk:
                raise failed
        _members(archive, same)
        if f.read(1):
            raise failed


# ---------------- decompress ----------------

def _columns_v3(p):
    """Payload version 3 -> per-parsed-line columns. Each stored column is removed from p once decoded, so its
    memory is released before the next one is expanded."""
    take = p.pop
    schema = U(take('schema'))
    host = dec_host(take('host'))
    method = dec_strings(take('method')); url = dec_strings(take('url')); proto = dec_strings(take('proto'))
    req0 = dec_strings(take('req0')); extra = dec_strings(take('extra'))
    status = dec_status(take('status'))
    host23 = None
    out = {'schema': schema, 'eol': U(take('eol')), 'host': host,
           'ident': dec_strings(take('ident')), 'user': dec_strings(take('user')), 'status': status,
           'method': method, 'url': url, 'proto': proto, 'req0': req0, 'extra': extra}
    for name in ('ua', 'ref'):
        col = take(name)
        if col[0] == 'pred':
            if host23 is None:
                host23 = [h for h, s in zip(host, schema) if s != 0]
            out[name] = unpredict(host23, col[1], dec_strings(col[2]))
        else:
            out[name] = dec_strings(col)
    col = take('ts')
    if col[0] == 'text':
        out['ts'] = dec_strings(col)
    else:
        out['epochs'] = dec_epochs(col); out['tz'] = dec_strings(take('tz'))
    col = take('size')
    if col[0] == 'pred':
        def keys():                     # what the size was predicted from: the request and the status
            k0 = k1 = 0
            for pi, sid in enumerate(schema):
                if sid == 0:
                    yield (req0[k0], None, status[pi]); k0 += 1
                else:
                    yield (method[k1], url[k1], status[pi]); k1 += 1
        out['size'] = unpredict(keys(), col[1], _split(col[2], col[3]))
    elif col[0] == 'int':
        out['size'] = dec_sizes_int(col)
    else:
        out['size'] = dec_strings(col)
    return out


def _columns_v2(p):
    """Payload version 2 (HCCLog 2.0.x) -> per-parsed-line columns.
    v2 did not store list lengths; a non-empty index with an empty blob can only mean one empty string."""
    def items_of(blob, used):
        return blob.split(b'\n') if blob else ([b''] if used else [])

    def simple(t):
        idx = U(t[0]); items = items_of(t[1], len(idx) > 0)
        return [items[i] for i in idx]

    def smart(t):
        idx = U(t[0])
        n_over = sum(1 for i in idx if i < 0)
        return smart_dict_decode(idx, items_of(t[1], len(idx) > n_over), items_of(t[2], n_over > 0))

    status_i = rle_decode(U(p['status_rle'][0]), U(p['status_rle'][1]))
    status_items = items_of(p['status_dict'], len(status_i) > 0)
    sizes = U(p['sizes'])
    miss = rle_decode(U(p['size_miss_rle'][0]), U(p['size_miss_rle'][1]))
    anom = p['size_anom']
    return {'schema': U(p['schema']), 'eol': U(p['eol']),
            'host': simple(p['host']), 'ident': simple(p['ident']), 'user': simple(p['user']),
            'epochs': dec_epochs(('delta64', p['deltas'])), 'tz': simple(p['tz']),
            'method': simple(p['method']), 'proto': simple(p['proto']),
            'url': smart(p['url']), 'req0': smart(p['req0']),
            'ref': smart(p['ref']), 'ua': smart(p['ua']), 'extra': smart(p['extra']),
            'status': [status_items[i] for i in status_i],
            'size': [b'-' if miss[n] else anom[n] if n in anom else b'%d' % sizes[n] for n in range(len(sizes))]}


def _members(inp, write):
    """Decode the members of the archive file inp one after the other; the restored bytes go to write()."""
    try:
        with open(inp, 'rb') as f:
            total = os.fstat(f.fileno()).st_size
            magic = f.read(5)
            if magic not in (MAGIC, MAGIC_V2):
                raise ArchiveError('not an HCCLog archive (expected magic HCCv3 or HCCv2)')
            while True:
                if magic == MAGIC:
                    head = f.read(8)
                    n = struct.unpack('<Q', head)[0] if len(head) == 8 else -1
                    if not 0 <= n <= total - f.tell():
                        raise ArchiveError('damaged archive: it ends in the middle of a member')
                    body = f.read(n)
                else:
                    body = f.read()         # a v2.0.x archive is a single member that runs to the end of the file
                _decode_member(magic, body, write)
                del body
                magic = f.read(5)
                if not magic:
                    break
                if magic != MAGIC:
                    raise ArchiveError('damaged archive: unexpected data after the last member')
    except (ArchiveError, OSError):
        raise
    except MemoryError:
        raise ArchiveError('damaged archive, or not enough memory to restore it')
    except Exception as e:      # whatever a damaged archive trips over: report it as such, not as a traceback
        raise ArchiveError('damaged or unsupported archive (%s: %s)' % (type(e).__name__, e))


def _restore(inp, outp):
    """Restore the archive to the file outp ('-' = standard output, written as it is decoded)."""
    if outp == '-':
        _members(inp, sys.stdout.buffer.write)
        sys.stdout.buffer.flush()
        return
    tmp, final = _output(outp)
    try:
        with open(tmp, 'wb') as out:
            _members(inp, out.write)
        if final:
            os.replace(tmp, final)
    finally:
        if final and os.path.exists(tmp):
            os.remove(tmp)


def _decode_member(magic, body, write):
    """Decode one member and pass the lines it holds to write(), a few thousand lines at a time."""
    if body[:6] == b'\xfd7zXZ\x00':
        ser = lzma.decompress(body, format=lzma.FORMAT_XZ)
    else:
        ser = zstd.ZstdDecompressor().decompress(body)
    payload = _safe_loads(ser) if magic == MAGIC_V2 else _loads(ser)
    del body, ser
    version = payload.get('v') if isinstance(payload, dict) else None
    if magic == MAGIC_V2 and version == 2:
        c = _columns_v2(payload)
    elif magic == MAGIC and version == 3:
        c = _columns_v3(payload)
    else:
        raise ArchiveError('unsupported archive version %r' % (version,))

    fb_map = dec_fallback(payload['fallback'])

    schema = c['schema']; eol = c['eol']
    host = c['host']; ident = c['ident']; user = c['user']
    method = c['method']; url = c['url']; proto = c['proto']; req0 = c['req0']
    status = c['status']; size = c['size']; ref = c['ref']; ua = c['ua']; extra = c['extra']
    ts_text = c.get('ts'); epochs = c.get('epochs'); tzv = c.get('tz')
    EOLS = (b'\n', b'\r\n', b'')
    F0 = b'%b %b %b [%b] "%b" %b %b%b'
    F2 = b'%b %b %b [%b] "%b %b %b" %b %b "%b" "%b"%b'
    F3 = b'%b %b %b [%b] "%b %b %b" %b %b "%b" "%b" "%b"%b'
    pi = 0        # index over parsed lines
    k0 = 0        # index within the S0 request column
    k1 = 0        # index within the S2/S3 columns
    k3 = 0        # index within the S3-only extra column
    last_ep = None; last_tz = None; ts = b''
    crc = 0; n_out = 0; buf = []; add = buf.append
    for i in range(payload['n_lines']):
        line = fb_map.get(i)
        if line is None:
            sid = schema[pi]
            if ts_text is not None:
                ts = ts_text[pi]
            else:
                e = epochs[pi]; tzb = tzv[pi]
                if e != last_ep or tzb != last_tz:
                    ts = epoch_to_ts(e, tzb, _tz_offset(tzb)); last_ep = e; last_tz = tzb
            if sid == 3:
                line = F3 % (host[pi], ident[pi], user[pi], ts, method[k1], url[k1], proto[k1], status[pi],
                             size[pi], ref[k1], ua[k1], extra[k3], EOLS[eol[pi]])
                k1 += 1; k3 += 1
            elif sid == 2:
                line = F2 % (host[pi], ident[pi], user[pi], ts, method[k1], url[k1], proto[k1], status[pi],
                             size[pi], ref[k1], ua[k1], EOLS[eol[pi]])
                k1 += 1
            else:
                line = F0 % (host[pi], ident[pi], user[pi], ts, req0[k0], status[pi], size[pi], EOLS[eol[pi]])
                k0 += 1
            pi += 1
        add(line)
        if not i & 8191:
            chunk = b''.join(buf); del buf[:]
            crc = crc32(chunk, crc); n_out += len(chunk)
            write(chunk)
    chunk = b''.join(buf)
    crc = crc32(chunk, crc); n_out += len(chunk)
    write(chunk)
    if version == 3 and (n_out != payload['n_bytes'] or crc != payload['crc32'] or pi != len(schema)):
        raise ArchiveError('damaged archive: the restored data does not match the stored length and CRC-32')


def decompress_file(inp, outp):
    """Restore the archive `inp` to the file `outp`; '-' writes the log to standard output instead."""
    _restore(inp, outp)
    print('Decompression done.', file=sys.stderr if outp == '-' else sys.stdout)


# ---------------- command line ----------------

def _parse_enc(text):
    enc = {}
    for part in filter(None, (text or '').split(',')):
        k, _, v = part.partition('=')
        if k not in ENC_CHOICES or v not in ENC_CHOICES[k]:
            raise SystemExit('bad --enc item %r; choices: %s' % (
                part, '; '.join('%s=%s' % (key, '|'.join(vals)) for key, vals in ENC_CHOICES.items())))
        enc[k] = v
    return enc


def main(argv=None):
    ap = argparse.ArgumentParser(prog='hcclog.py', description='Bit-exact columnar compression of web access logs.')
    ap.add_argument('--version', action='version', version='HCCLog ' + __version__)
    sub = ap.add_subparsers(dest='mode')
    c = sub.add_parser('compress', help='log file -> archive')
    c.add_argument('input'); c.add_argument('output')
    c.add_argument('--backend', choices=('zstd', 'xz'), default='zstd', help='final compressor (default: zstd)')
    c.add_argument('--level', type=int, default=None, help='zstd level 1-22 (default 10) or xz preset 0-9 (default 6)')
    c.add_argument('--chunk-mb', type=float, default=0, metavar='M',
                   help='cut the input at line ends into pieces of about M MiB and compress each on its own: '
                        'bounded memory, slightly larger archive (default: 0 = one piece)')
    c.add_argument('--jobs', type=int, default=1, metavar='N',
                   help='compress the pieces with N processes (implies --chunk-mb 256 if not given)')
    c.add_argument('--verify', action='store_true', help='restore the archive and compare it with the input before reporting success')
    c.add_argument('--enc', default='', help='override column encoders, e.g. size=int,host=dict (for ablation studies)')
    d = sub.add_parser('decompress', help='archive -> the original log file, byte for byte')
    d.add_argument('input'); d.add_argument('output', help='file to write, or - for standard output')
    a = ap.parse_args(argv)
    try:
        if a.mode == 'compress':
            compress_file(a.input, a.output, backend=a.backend, level=a.level, enc=_parse_enc(a.enc), verify=a.verify,
                          chunk_mb=a.chunk_mb, jobs=a.jobs)
        elif a.mode == 'decompress':
            decompress_file(a.input, a.output)
        else:
            ap.print_usage(sys.stderr)
            return 2
    except (ArchiveError, OSError, ValueError) as e:
        sys.stderr.write('hcclog: %s\n' % e)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
