"""Round-trip, compatibility and robustness tests for HCCLog.

Run from the repository root (or from anywhere):   python3 tests/test_roundtrip.py
No test framework is needed; pytest also collects the test_* functions.

What is checked
  1. 50 handcrafted edge cases x 24 encoder / back-end / chunking settings: restored file == original, byte for byte,
     and the number of lines that were parsed (rather than stored verbatim) is the expected one.
     The exact content of the archive of a 7-line log is pinned down as well, and so is the choice between the
     unsigned and the signed timestamp code. The two layouts of the verbatim lines are pinned down too, and a
     file in which no line parses must cost hardly more than the back-end alone. No reference cycles are created.
  2. Random files built from valid, damaged and garbage lines: bit-exact round trip.
  3. The line parser returns exactly what the v2.0 patterns returned (v2.0 patterns are embedded below).
  4. Archives written by v2.0.1 and v3.0.0 are still read, including one that v2.0.1 itself cannot read back.
  5. Damaged, truncated, tampered and malicious archives are rejected and leave no output file behind, and so are
     archives in pieces of which whole pieces are missing; the archive layout is read back by an independent reader
     written from its description.
  6. Command line: exit codes, messages, --verify, time-zone independence, determinism; inputs that change while
     they are read, inputs that are no files, processes that are killed.
  7. A request made of 800 short tokens (which took v2.0 tens of seconds) is handled instantly, and a line with
     two million escape sequences in little memory.
"""
import base64, contextlib, io, lzma, os, pickle, random, re, signal, struct, subprocess, sys, tempfile, time, zlib

import zstandard as zstd

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
TOOL = os.path.join(ROOT, 'hcclog.py')
sys.path.insert(0, ROOT)
import hcclog  # noqa: E402

PYFLAGS = ['-I'] if sys.flags.isolated else []      # child processes inherit isolated mode


# ---------------------------------------------------------------- helpers

def s0(host=b'in24.inetnebr.com', ident=b'-', user=b'-', ts=b'01/Aug/1995:00:00:01 -0400',
       req=b'GET /c.txt HTTP/1.0', st=b'200', sz=b'1839'):
    """A Common Log Format line (schema S0), without its line ending."""
    return b'%b %b %b [%b] "%b" %b %b' % (host, ident, user, ts, req, st, sz)


def s2(ref=b'http://x.com/', ua=b'Mozilla/5.0 (X11)', **kw):
    """A Combined Log Format line (schema S2)."""
    for k, v in (('host', b'83.149.9.216'), ('ts', b'17/May/2015:10:05:03 +0000'), ('req', b'GET /b HTTP/1.1'),
                 ('sz', b'203023')):
        kw.setdefault(k, v)
    return s0(**kw) + b' "%b" "%b"' % (ref, ua)


def s3(extra=b'-', **kw):
    """Combined Log Format plus one more quoted field (schema S3)."""
    for k, v in (('host', b'54.36.149.41'), ('ts', b'22/Jan/2019:03:56:14 +0330'), ('req', b'GET /a HTTP/1.1'),
                 ('sz', b'30577'), ('ref', b'-'), ('ua', b'Mozilla/5.0')):
        kw.setdefault(k, v)
    return s2(**kw) + b' "%b"' % extra


def lines(*items, eol=b'\n'):
    return b''.join(i + eol for i in items)


@contextlib.contextmanager
def captured():
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        yield err


STAT = re.compile(r'lines=(\d+) parsed=(\d+) fallback=(\d+) \(s3=(\d+) s2=(\d+) s0=(\d+)\)')


def roundtrip(content, d, **kw):
    """Compress and restore `content` through the Python API. -> (restored bytes, parsed lines, archive path)"""
    src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc'); out = os.path.join(d, 'out.log')
    with open(src, 'wb') as f:
        f.write(content)
    with captured() as err:
        hcclog.compress_file(src, arc, **kw)
        hcclog.decompress_file(arc, out)
    m = STAT.search(err.getvalue())
    n_lines, parsed, fallback = int(m.group(1)), int(m.group(2)), int(m.group(3))
    assert parsed + fallback == n_lines and parsed == sum(int(m.group(i)) for i in (4, 5, 6))
    with open(out, 'rb') as f:
        return f.read(), parsed, arc


def variants():
    yield {}                                                                # the defaults
    for key, choices in hcclog.ENC_CHOICES.items():                          # each alternative encoder on its own
        for c in choices[1:]:
            yield {'enc': {key: c}}
    yield {'enc': {k: v[-1] for k, v in hcclog.ENC_CHOICES.items()}}          # every alternative at once
    yield {'enc': {'ua': 'plain', 'high': 'dict'}}
    yield {'backend': 'xz'}
    yield {'backend': 'xz', 'level': 0, 'enc': {'size': 'int'}}
    yield {'level': 1}
    yield {'level': 19}
    yield {'chunk_mb': 0.0002}                                              # a new archive member every ~200 bytes
    yield {'chunk_mb': 0.003, 'jobs': 2, 'enc': {'ref': 'plain'}}           # ~3 kB pieces, two worker processes


def run(args, **kw):
    return subprocess.run([sys.executable] + PYFLAGS + [TOOL] + args, capture_output=True, **kw)


def member(payload_bytes, magic=b'HCCv3'):
    """Build an archive member by hand: magic, (v3 only) length of the rest, compressed payload."""
    body = zstd.ZstdCompressor(level=3).compress(payload_bytes)
    return magic + (struct.pack('<Q', len(body)) if magic == b'HCCv3' else b'') + body


def pack(obj):
    return member(hcclog._dumps(obj))


def fmt_loads(data):
    """An independent reader of the payload layout (see the comment above hcclog._dumps):
    01 int64 | 02 uint64 n + bytes | 03 uint64 n + UTF-8 text | 04 uint32 n + values | 05 uint32 n + (key, value)"""
    def get(pos):
        tag = data[pos]; pos += 1
        if tag == 1:
            return struct.unpack_from('<q', data, pos)[0], pos + 8
        if tag in (2, 3):
            n = struct.unpack_from('<Q', data, pos)[0]; pos += 8
            raw = data[pos:pos + n]
            assert len(raw) == n
            return (raw if tag == 2 else raw.decode('utf-8')), pos + n
        assert tag in (4, 5)
        n = struct.unpack_from('<I', data, pos)[0]; pos += 4
        seq = []
        for _ in range(n * (tag - 3)):
            v, pos = get(pos); seq.append(v)
        return (tuple(seq) if tag == 4 else dict(zip(seq[0::2], seq[1::2]))), pos
    obj, pos = get(0)
    assert pos == len(data)
    return obj


def unpack(path):
    """The stored fields of a single-member archive, read without any help from hcclog.py."""
    with open(path, 'rb') as f:
        blob = f.read()
    assert blob[:5] == b'HCCv3' and struct.unpack('<Q', blob[5:13])[0] == len(blob) - 13
    return fmt_loads(zstd.ZstdDecompressor().decompress(blob[13:]))


# ---------------------------------------------------------------- 1. handcrafted edge cases

def _many_hosts():
    rng = random.Random(30)
    out = []
    for _ in range(3000):
        k = min(int(rng.paretovariate(0.6)), 600)          # mostly a few busy clients, now and then a new one
        out.append(s3(host=b'10.%d.%d.%d' % (k // 256, k % 256, k % 7)))
    return lines(*out)


def _size_patterns():
    out = []
    for i in range(400):
        sz = b'%d' % ((i % 7) * 100 + (i // 50 if i % 11 == 0 else 0))
        out.append(s3(req=b'GET /p%d HTTP/1.1' % (i % 7), st=(b'200', b'304', b'404')[i % 3], sz=sz))
    return lines(*out)


BAD_TS = [b'1/Jan/2019:03:56:14 +0330', b'22/jan/2019:03:56:14 +0330', b'22/Jan/2019:03:56:14',
          b'22/Jan/2019:03:56:14 +03:30', b'31/Feb/2019:03:56:14 +0330', b'22/Jan/2019:24:00:00 +0330',
          b'22/Jan/2019:03:56:60 +0330', b'22/Jan/0000:03:56:14 +0330', b'22/Jan/2019 03:56:14 +0330', b'',
          b'22/Jan/2019:03:56:14 +0330 ', b' 2/Jan/2019:03:56:14 +0330', b'22/Jan/2019:03:56:14 0330',
          b'22/Jan/2019:3:56:14 +0330', b'22/Jan/19:03:56:14 +0330', b'2019-01-22T03:56:14+03:30',
          b'22/Jan/2019:03:56:14 +033', b'22/Jan/2019:03:56:14 +0_30', b'22/Jan/2019:03:5 :14 +0330',
          b'22/Jan/ 201:03:56:14 +0330', b'22/Jan/2019:03:56:14 + 3 5', b'22/Jan/2019:03:56:14 ++3-5',
          b'31/Dec/9999:23:59:60 +0000', b'31/Dec/9999:24:00:00 +0000', b'01/Jan/0001:-1:00:00 +0000']   # beyond the calendar
ODD_TS = [b'01/Jan/0001:00:00:00 +1400', b'31/Dec/9999:23:59:59 -1200', b'29/Feb/2020:23:59:59 +0000',
          b'01/Jan/1970:00:00:00 +0000', b'31/Dec/1969:23:59:59 -0000', b'22/Jan/2019:03:56:14 +9959']
def _ts(sec):
    """A timestamp `sec` seconds after 22/Jan/2019 03:00:00 +0330 (sec may be negative)."""
    sec += 3 * 3600
    return b'%02d/Jan/2019:%02d:%02d:%02d +0330' % (22 + sec // 86400, sec // 3600 % 24, sec // 60 % 60, sec % 60)


def _shuffled_seconds():
    """Lines in time order by the minute, but in random order within each minute (as in the Elastic sample)."""
    rng = random.Random(4)
    out = []
    for minute in range(40):
        secs = [rng.randrange(60) for _ in range(rng.randrange(1, 12))]
        out.extend(s2(ts=_ts(minute * 60 + x)) for x in secs)
    return out


# steps of exactly -129 .. -126, 126 .. 129, 253 .. 256 seconds: the limits of the two one-byte codes
STEPS = [0, 1, -1, 127, -127, 128, -128, 129, -129, 126, -126, 254, 255, 256, 253, -254, -255, -256, 0, 0]
STEP_TS = [_ts(40000 + sum(STEPS[:i + 1])) for i in range(len(STEPS))]

JUMPY_TS = [b'22/Jan/2019:03:56:14 +0330', b'22/Jan/2019:04:00:28 +0330', b'22/Jan/2019:04:04:43 +0330',
            b'22/Jan/2019:04:08:59 +0330', b'21/Jan/2019:00:00:00 +0330', b'21/Jan/2019:00:00:00 +0330',
            b'23/Jan/2019:00:00:00 +0330', b'23/Jan/2020:00:00:00 +0330', b'01/Jan/1995:00:00:00 +0330']

# (name, file content, number of lines that must be parsed - the others are stored verbatim)
CASES = [
    ('empty_file', b'', 0),
    ('single_newline', b'\n', 0),
    ('blank_lines_with_mixed_endings', b'\n\r\n\n\r\n', 0),
    ('one_line_of_each_schema', lines(s3(), s2(), s0()), 3),
    ('no_newline_at_end_of_file', lines(s3()) + s2(), 2),
    ('crlf_line_endings', lines(s3(), s2(), s0(), eol=b'\r\n'), 3),
    ('mixed_line_endings', s3() + b'\r\n' + s2() + b'\n' + s0(), 3),
    ('cr_inside_a_field_and_double_cr', lines(s2(ua=b'a\rb'), s2() + b'\r', eol=b'\r\n'), 1),
    ('binary_junk_only', b'\x00\x01\x02binary\nstuff\n', 0),
    ('nul_bytes_in_fields', lines(s3(ua=b'a\x00b', req=b'GET /\x00 HTTP/1.1'), s0(host=b'h\x00st')), 2),
    ('non_utf8_bytes', lines(s3(req=b'GET /m\xc3\x28alformed HTTP/1.1', ua=b'UA\xff\xfe'), b'weird \xff\xfe line'), 1),
    ('empty_quoted_fields', lines(s2(ua=b''), s2(ref=b''), s3(extra=b''), s0(req=b''),
                                  s3(ref=b'', ua=b'', extra=b'')), 5),
    ('only_line_has_empty_user_agent', lines(s2(ua=b'')), 1),             # v2.0.1 could not read this back
    ('only_line_has_empty_request', lines(s0(req=b'')), 1),              # nor this
    ('escaped_quotes_and_backslashes', lines(s2(ua=rb'say \"hi\" \\ there'), s3(ref=rb'http://x/\"', extra=rb'\\'),
                                             s2(req=rb'GET /a\"b HTTP/1.1')), 3),
    ('backslash_swallows_closing_quote', lines(s2(ua=b'abc\\'), s0(req=b'GET /\\')), 0),
    ('request_with_fewer_than_three_parts', lines(s2(req=b'-'), s2(req=b'GET /'), s0(req=b'-'), s0(req=b'GET /'),
                                                  s3(req=b'GET / HTTP/1.1')), 3),
    ('request_with_extra_spaces', lines(s2(req=b'GET /a b c HTTP/1.1'), s3(req=b'GET  /a  HTTP/1.1')), 2),
    ('request_with_escaped_spaces', lines(s2(req=rb'GET /a\ b HTTP/1.1'), s2(req=rb'GET /a\ b\ HTTP/1.1'),
                                          s3(req=rb'GET\ /a\ HTTP/1.1'), s2(req=rb'GET /a HTTP/1.1\ '),
                                          s2(req=rb'\\ /a HTTP/1.1')), 3),
    ('request_of_spaces_only', lines(s2(req=b'  '), s2(req=b' '), s3(req=b'   '), s0(req=b' ')), 3),
    ('dash_for_status_and_size', lines(s3(st=b'-', sz=b'-'), s0(sz=b'-'), s2(st=b'-')), 3),
    ('sizes_with_leading_zeros', lines(s0(sz=b'007'), s0(sz=b'0'), s0(sz=b'00'), s0(sz=b'0' * 19)), 4),
    ('size_of_30_digits', lines(s2(sz=b'1' * 30), s2(sz=b'1' * 30)), 2),
    ('size_of_5000_digits', lines(s0(sz=b'9' * 5000)), 1),
    ('unusual_status_values', lines(s0(st=b'000'), s2(st=b'9' * 20), s3(st=b'2'), s0(st=b'20x')), 3),
    ('nonstandard_timestamps', lines(*[s3(ts=t) for t in BAD_TS]), 0),
    ('unusual_but_canonical_timestamps', lines(*[s0(ts=t) for t in ODD_TS]), len(ODD_TS)),
    ('timestamps_backwards_and_with_gaps', lines(*[s3(ts=t) for t in JUMPY_TS]), len(JUMPY_TS)),
    ('timestamps_shuffled_within_each_minute', lines(*_shuffled_seconds()), len(_shuffled_seconds())),
    ('timestamp_steps_at_the_limits_of_the_codes', lines(*[s0(ts=t) for t in STEP_TS]), len(STEP_TS)),
    ('time_zone_changes', lines(*[s2(ts=b'22/Mar/2019:03:56:14 ' + z) for z in
                                  (b'+0330', b'+0430', b'-0400', b'+0000', b'+0330')]), 5),
    ('many_distinct_hosts', _many_hosts(), 3000),
    ('host_window_boundary', lines(*[s2(host=h) for h in [b'h%d' % i for i in range(255)] + [b'h0'] +
                                     [b'g%d' % i for i in range(256)] + [b'h0']]), 513),
    ('more_than_256_status_values', lines(*[s0(st=b'%d' % (100 + i)) for i in range(300)]), 300),
    ('one_line_repeated_5000_times', lines(s3()) * 5000, 5000),
    ('interleaved_schemas_and_junk', lines(s3(), s2(), s0(), b'-- not a log line --') * 50, 150),
    ('one_megabyte_url', lines(s2(req=b'GET /' + b'a' * 2 ** 20 + b' HTTP/1.1')), 1),
    ('one_megabyte_junk_line', lines(b'\xfe' * 2 ** 20, s0()), 1),
    ('whitespace_in_odd_places', lines(s0(host=b'a\tb'), s0(user=b''), s2().replace(b'] "', b']  "'),
                                       s0(host=b'a\x0bb'), s2(ua=b'tab\there \x0b\x0c')), 1),
    ('ipv6_hosts_and_user_names', lines(s3(host=b'2001:db8::1', user=b'alice'),
                                        s2(host=b'::1', ident=b'ident', user=b'bob@example.com'),
                                        s0(host=b'[::1]:8080')), 3),
    ('hex_escapes_as_written_by_nginx', lines(s2(ua=rb'\x22quoted\x22 \x5C', req=rb'GET /\xE2\x82\xAC HTTP/1.1'),
                                              s3(ref=rb'\x22', extra=rb'\x5C\x22')), 2),
    ('garbage_before_or_after_a_valid_line', lines(s2() + b' extra', b' ' + s3(), s3() + b' ', s0() + b' "-"',
                                                   s3() + b' "x"'), 0),
    ('brackets_and_quotes_in_odd_places', lines(s0(user=b'[u]'), s0(host=b'"h"'),
                                                s0(ts=b'22/Jan/2019:03:56:14 +0330] [x'), s2(ref=b'[]', ua=b']')), 3),
    ('request_of_800_tokens', lines(s2(req=b' '.join([b'a'] * 800))), 1),
    ('junk_block_then_valid_lines', lines(*[b'junk %d' % i for i in range(1000)]) + lines(s3(), s2(), s0()) * 5, 15),
    ('same_request_with_changing_sizes', _size_patterns(), 400),
    ('same_request_in_all_three_schemas', lines(*[f(req=b'GET /a HTTP/1.1', st=b'200', sz=b'%d' % (i % 4))
                                                  for i in range(12) for f in (s0, s2, s3)]), 36),
    ('one_host_alternating_agents_and_referrers', lines(*[s2(ua=(b'A', b'B')[i % 2], ref=b'/p%d' % (i % 3))
                                                          for i in range(60)]), 60),
    ('agent_and_referrer_fixed_per_host', lines(*[s3(host=b'h%d' % (i % 50), ua=b'UA-%d' % (i % 50 % 7),
                                                     ref=b'http://r/%d' % (i % 50 % 5)) for i in range(500)]), 500),
    ('empty_agents_and_referrers_repeat', lines(*[f(host=h, ua=b'', ref=b'') for h in (b'a', b'b', b'a', b'a')
                                                  for f in (s2, s3)]), 8),
]


def test_edge_cases():
    names = [c[0] for c in CASES]
    assert len(set(names)) == len(names)
    n = 0
    with tempfile.TemporaryDirectory() as d:
        for name, content, expected in CASES:
            for kw in variants():
                restored, parsed, _ = roundtrip(content, d, **kw)
                assert restored == content, 'NOT bit-exact: %s with %r' % (name, kw)
                assert parsed == expected, '%s with %r: %d lines parsed, expected %d' % (name, kw, parsed, expected)
                n += 1
    print('edge cases: OK (%d cases x %d settings = %d bit-exact round trips)' % (len(CASES), n // len(CASES), n))


def test_archive_layout():
    """Pins down what is stored for a 7-line log, column by column (integers are little-endian)."""
    def i32(*v):
        return ('i', struct.pack('<%di' % len(v), *v))

    def i64(*v):
        return ('q', struct.pack('<%dq' % len(v), *v))

    t = b'22/Jan/2019:03:5%d:%02d +0330'
    rows = [(b'A', t % (0, 14), b'/a', b'200', b'10'),      # first line: everything is new
            (b'B', t % (0, 15), b'/b', b'200', b'20'),      # one second later, another client
            (b'A', t % (0, 15), b'/a', b'200', b'10'),      # client seen one distinct client ago; size as last time
            (b'A', t % (9, 59), b'/c', b'404', b'0'),       # 584 s later: does not fit in one byte
            (b'C', t % (9, 59), b'/c', b'404', b'0'),
            (b'B', t % (9, 58), b'/a', b'200', b'11'),      # clock goes back one second; size of /a changed
            (b'A', t % (9, 58), b'/d', b'200', b'5')]
    content = lines(*[s3(host=h, ts=ts, req=b'GET ' + u + b' HTTP/1.1', st=st, sz=sz) for h, ts, u, st, sz in rows])
    with tempfile.TemporaryDirectory() as d:
        restored, parsed, arc = roundtrip(content, d)
        p = unpack(arc)
    assert restored == content and parsed == 7
    zeros = i32(0, 0, 0, 0, 0, 0, 0)
    expected = {
        'v': 3, 'tool': hcclog.__version__,
        'enc': 'high=smart,host=mtf,low=dict,ref=pred,size=pred,status=bytes,ts=auto,ua=pred',
        'n_lines': 7, 'n_bytes': len(content), 'crc32': zlib.crc32(content),
        'schema': ('b', b'\x03' * 7), 'eol': ('b', b'\x00' * 7), 'fallback': (i64(), i64(), b''),
        # host: rank among the most recently seen clients, 255 = not among them -> index into the dictionary
        'host': ('mtf', bytes([255, 255, 1, 0, 255, 2, 2]), i32(0, 1, 2), b'A\nB\nC', 3),
        # timestamp: seconds since the previous line, 255 = see the side array (first value: seconds since 1970 UTC).
        # One step goes backwards, so the signed code needs fewer escapes (2) than the unsigned one (3) and is
        # chosen: 0, -1, 1, -2, 2, ... are stored as 0, 1, 2, 3, 4, ...
        'ts': ('sdelta8', bytes([255, 2, 0, 255, 0, 1, 0]), i64(1548116414, 584)),
        'tz': ('dict', zeros, b'+0330', 1),
        # URL: /a and /c occur more than once -> dictionary; /b and /d occur once -> stored once, index -1
        'url': ('smart', i32(0, -1, 0, 1, 1, 0, -1), b'/a\n/c', 2, b'/b\n/d', 2),
        'status': ('bytes', bytes([0, 0, 0, 1, 1, 0, 0]), b'200\n404', 2),
        # size: 1 = same as the last time this request had this status; otherwise the size itself
        'size': ('pred', bytes([0, 0, 1, 0, 1, 0, 0]), b'10\n20\n0\n11\n5', 5),
        'ident': ('dict', zeros, b'-', 1), 'user': ('dict', zeros, b'-', 1),
        'method': ('dict', zeros, b'GET', 1), 'proto': ('dict', zeros, b'HTTP/1.1', 1),
        # user-agent, referrer: 1 = what this client sent last time; otherwise the value itself, coded like the URL
        'ua': ('pred', bytes([0, 0, 1, 1, 0, 1, 1]), ('smart', i32(0, 0, 0), b'Mozilla/5.0', 1, b'', 0)),
        'ref': ('pred', bytes([0, 0, 1, 1, 0, 1, 1]), ('smart', i32(0, 0, 0), b'-', 1, b'', 0)),
        'extra': ('smart', zeros, b'-', 1, b'', 0), 'req0': ('smart', i32(), b'', 0, b'', 0),
    }
    assert sorted(p) == sorted(expected), 'archive fields changed: %s' % sorted(set(p) ^ set(expected))
    for k in expected:
        assert p[k] == expected[k], 'archive field %r is %r, expected %r' % (k, p[k], expected[k])
    print('archive layout: OK (every stored field of a 7-line log is as documented)')


def test_timestamp_code_selection():
    """ts=auto stores the unsigned code (as v3.0 did) unless the signed one needs fewer escapes; each member of
    a chunked archive decides for itself; both codes are exact at their limits."""
    def i64(*v):
        return ('q', struct.pack('<%dq' % len(v), *v))

    first = 1548113400 + 40000                          # _ts(40000) in seconds since 1970 UTC
    in_order = lines(*[s3(ts=_ts(40000 + i // 3 + (300 if i > 51 else 0))) for i in range(100)])   # one gap of 300 s
    shuffled = lines(*_shuffled_seconds())
    with tempfile.TemporaryDirectory() as d:
        restored, _, arc = roundtrip(in_order, d)
        auto = unpack(arc)['ts']
        assert restored == in_order and auto[0] == 'delta8' and auto[2] == i64(first, 300)
        restored, _, arc = roundtrip(in_order, d, enc={'ts': 'delta8'})
        assert unpack(arc)['ts'] == auto, 'a log in time order must be stored as ts=delta8 stores it'
        restored, _, arc = roundtrip(in_order, d, enc={'ts': 'sdelta8'})
        forced = unpack(arc)['ts']
        assert restored == in_order and forced[0] == 'sdelta8' and forced[1][1:4] == bytes([0, 0, 2])

        restored, _, arc = roundtrip(shuffled, d)
        col = unpack(arc)['ts']
        assert restored == shuffled and col[0] == 'sdelta8'
        restored, _, arc = roundtrip(shuffled, d, enc={'ts': 'delta8'})
        old = unpack(arc)['ts']
        assert restored == shuffled and old[0] == 'delta8'
        assert col[1].count(255) < old[1].count(255) / 10, 'the signed code should need far fewer escapes here'

        # the limits: 0..254 fit in the unsigned byte, -127..127 in the signed one, everything else is escaped
        content = lines(*[s0(ts=t) for t in STEP_TS])
        restored, _, arc = roundtrip(content, d, enc={'ts': 'delta8'})
        u = unpack(arc)['ts']
        restored2, _, arc = roundtrip(content, d, enc={'ts': 'sdelta8'})
        g = unpack(arc)['ts']
        assert restored == content and restored2 == content
        steps = [first] + STEPS[1:]
        assert u == ('delta8', bytes(x if 0 <= x < 255 else 255 for x in steps),
                     i64(*[x for x in steps if not 0 <= x < 255]))
        assert g == ('sdelta8', bytes((2 * x if x >= 0 else -2 * x - 1) if -127 <= x <= 127 else 255 for x in steps),
                     i64(*[x for x in steps if not -127 <= x <= 127]))

        # two members: the first holds lines in time order, the second shuffled ones
        both = in_order + shuffled
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc')
        with open(src, 'wb') as f:
            f.write(both)
        with captured():
            hcclog.compress_file(src, arc, chunk_mb=len(in_order) / 1048576, verify=True)
        with open(arc, 'rb') as f:
            blob = f.read()
        kinds = []; pos = 0
        while pos < len(blob):
            n = struct.unpack('<Q', blob[pos + 5:pos + 13])[0]
            kinds.append(fmt_loads(zstd.ZstdDecompressor().decompress(blob[pos + 13:pos + 13 + n]))['ts'][0])
            pos += 13 + n
        assert kinds[0] == 'delta8' and 'sdelta8' in kinds[1:], kinds
    print('timestamp codes: OK (unsigned for a log in time order, signed for a shuffled one, per member; limits exact)')


def test_times_of_day_at_the_ends_of_the_calendar():
    """A time of day that does not exist must never raise, not even on the first and last day the calendar has:
    the line is stored verbatim. Every time of day that exists is accepted."""
    n = 0
    for day in (b'01/Jan/0001', b'02/Jan/0001', b'29/Feb/2020', b'30/Dec/9999', b'31/Dec/9999'):
        for zone in (b'+0000', b'+1400', b'-1200', b'+9959', b'-9959'):
            for h in (0, 1, 22, 23, 24, 25, 99):
                for m in (0, 1, 58, 59, 60, 99):
                    for s in (0, 1, 58, 59, 60, 61, 99):
                        ts = b'%s:%02d:%02d:%02d %s' % (day, h, m, s, zone)
                        te = hcclog.ts_to_epoch(ts)
                        accepted = te is not None and hcclog.epoch_to_ts(te[0], te[1], hcclog._tz_offset(te[1])) == ts
                        assert accepted == (h < 24 and m < 60 and s < 60), ts
                        n += 1
            for odd in (b'-1:00:00', b'00:-1:00', b'00:00:-1', b' 0:00:00', b'+0:00:00', b'23:59:+9', b'24:-1:59'):
                ts = day + b':' + odd + b' ' + zone
                te = hcclog.ts_to_epoch(ts)
                assert te is None or hcclog.epoch_to_ts(te[0], te[1], hcclog._tz_offset(te[1])) != ts, ts
                n += 1
    content = lines(s0(), s0(ts=b'31/Dec/9999:23:59:60 +0000'), s3(ts=b'31/Dec/9999:24:00:00 -0330'),
                    s2(ts=b'01/Jan/0001:-1:00:00 +0000'), s0(ts=b'31/Dec/9999:23:59:59 +0000'))
    with tempfile.TemporaryDirectory() as d:
        restored, parsed, _ = roundtrip(content, d)
    assert restored == content and parsed == 2, parsed
    print('ends of the calendar: OK (%d timestamps)' % n)


def test_verbatim_lines():
    """Lines that are kept verbatim are stored as v3.0 stored them (line number and length of each) while they are
    at most 1% of the lines of a member, and as runs of consecutive lines without lengths otherwise. A file in
    which no line parses then costs hardly more than the back-end alone."""
    def i64(*v):
        return ('q', struct.pack('<%dq' % len(v), *v))

    junk = [b'-- not a log line --', b'', b'\xff\xfe binary \x00 bytes', b'"unbalanced quote', b'trailing blank ', b'\r']
    ok = s0()
    with tempfile.TemporaryDirectory() as d:
        few = lines(*([ok] * 99 + [junk[0]] + [ok] * 99 + [junk[2]]))             # 2 of 200 lines: exactly 1%
        restored, parsed, arc = roundtrip(few, d)
        assert restored == few and parsed == 198
        assert unpack(arc)['fallback'] == (i64(99, 199), i64(len(junk[0]) + 1, len(junk[2]) + 1),
                                           junk[0] + b'\n' + junk[2] + b'\n')

        more = lines(*(junk[:3] + [ok] * 97 + [junk[3]] + [ok] * 97 + junk[4:]))  # 6 of 200 lines, in three runs
        text = lines(*(junk[:3] + [junk[3]] + junk[4:]))
        for content, blob in ((more, text), (more[:-1], text[:-1])):             # with and without a final line feed
            restored, parsed, arc = roundtrip(content, d)
            assert restored == content and parsed == 194
            assert unpack(arc)['fallback'] == ('runs', i64(0, 100, 198), i64(3, 1, 2), blob)

        for content in (lines(*junk), lines(*junk)[:-1], lines(*junk, eol=b'\r\n'), b'\n\n\n', b'\n', b'x', b'\r',
                        lines(*junk) * 300):
            restored, parsed, arc = roundtrip(content, d)
            fb = unpack(arc)['fallback']
            n = content.count(b'\n') + (not content.endswith(b'\n'))
            assert restored == content and parsed == 0
            assert fb == ('runs', i64(0), i64(n), content), 'a file without a valid line is one run'

        # no line parses (an access log with a field in front that the parser does not know):
        # the archive must not be noticeably larger than what the back-end alone makes of the file
        rng = random.Random(11)
        odd = lines(*[b'www.example.org:80 ' + s2(host=b'10.0.%d.%d' % (rng.randrange(8), rng.randrange(256)),
                                                 ts=_ts(i // 3), req=b'GET /p/%d HTTP/1.1' % rng.randrange(400),
                                                 sz=b'%d' % rng.randrange(90000)) for i in range(5000)])
        restored, parsed, arc = roundtrip(odd, d)
        alone = len(zstd.ZstdCompressor(level=10).compress(odd)); ours = os.path.getsize(arc)
        assert restored == odd and parsed == 0
        assert ours < alone * 1.01 + 300, (ours, alone)

        # every member decides for itself
        both = lines(*[ok] * 150) + lines(*junk) * 25
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc')
        with open(src, 'wb') as f:
            f.write(both)
        with captured():
            hcclog.compress_file(src, arc, chunk_mb=len(lines(*[ok] * 150)) / 1048576, verify=True)
        with open(arc, 'rb') as f:
            blob = f.read()
        kinds = []; pos = 0
        while pos < len(blob):
            n = struct.unpack('<Q', blob[pos + 5:pos + 13])[0]
            kinds.append(fmt_loads(zstd.ZstdDecompressor().decompress(blob[pos + 13:pos + 13 + n]))['fallback'][0])
            pos += 13 + n
        # (a piece ends at the first line end at or after its nominal size, so the first member also holds the
        # first verbatim line: 1 line of 151, stored the v3.0 way)
        assert kinds[0] == i64(150) and len(kinds) > 1 and set(kinds[1:]) == {'runs'}, kinds
    print('verbatim lines: OK (as in v3.0 up to 1%% of the lines, as runs beyond; a file without a valid line: '
          '%d bytes, the back-end alone %d)' % (ours, alone))


def test_no_reference_cycles():
    """Compressing and restoring leaves nothing behind that only the cycle collector could free. Up to v3.0 two
    nested recursive functions and the dictionaries of the parser formed cycles, so that the data of a finished
    member stayed in memory and the memory of a process grew with the number of members it handled."""
    import gc
    content = lines(s3(), s2(), s0(), b'-- not a log line --') * 400
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc'); out = os.path.join(d, 'out.log')
        with open(src, 'wb') as f:
            f.write(content)
        sink = io.StringIO(); so, se = sys.stdout, sys.stderr
        gc.collect()
        flags = gc.get_debug(); gc.set_debug(gc.DEBUG_SAVEALL)     # unreachable objects go to gc.garbage
        try:
            sys.stdout = sys.stderr = sink
            try:
                hcclog.compress_file(src, arc, chunk_mb=0.01)
                hcclog.compress_file(src, arc)
                hcclog.decompress_file(arc, out)
            finally:
                sys.stdout, sys.stderr = so, se
            gc.collect()
            left = sorted(set(type(o).__name__ for o in gc.garbage))
        finally:
            gc.set_debug(flags); gc.garbage.clear()
        with open(out, 'rb') as f:
            assert f.read() == content
    assert not left, 'reference cycles were created: %s' % left
    print('memory: OK (compressing and restoring create no reference cycles)')


def test_payload_serialization():
    samples = [0, -1, 2 ** 63 - 1, -2 ** 63, b'', b'\x00\xff' * 500, '', 'h\u00e9llo', (), (1, (b'a', ('x', ())), 'b'),
               {}, {'a': 1, 'b': (b'x', {'c': b''})}, {'k': tuple(range(1000))}]
    for obj in samples:
        data = hcclog._dumps(obj)
        assert hcclog._loads(data) == obj and fmt_loads(data) == obj
    for bad in (1.5, None, [1], True, 2 ** 63, {1.5: 1}):
        try:
            hcclog._dumps(bad)
        except (TypeError, struct.error):
            pass
        else:
            raise AssertionError('%r was stored' % (bad,))
    rng = random.Random(11)
    good = hcclog._dumps(samples[-2]); n = 0
    for i in range(3000):                                   # garbage in: an exception, never a hang or a crash
        if i % 2:
            data = bytes(rng.randrange(256) for _ in range(rng.randrange(60)))
        else:
            data = bytearray(good); data[rng.randrange(len(data))] = rng.randrange(256); data = bytes(data)
        try:
            hcclog._loads(data)
        except Exception:
            n += 1
    assert n > 2000
    print('payload serialization: OK (round trip; %d of 3000 malformed payloads refused, the rest still well-formed)' % n)


# ---------------------------------------------------------------- 2. random files

TRICKY = [b'"', b'\\', b' ', b'[', b']', b'-', b'0', b'7', b'a', b'/', b'\t', b'\r', b'\x00', b'\xff', b'%',
          b'\\"', b'\\\\', b'\\ ']
POOL = {
    'host': [b'10.0.0.1', b'10.0.0.2', b'2001:db8::1', b'crawler.example.net'],
    'ts': [b'22/Jan/2019:03:56:14 +0330', b'22/Jan/2019:03:56:14 +0330', b'22/Jan/2019:03:56:15 +0330',
           b'22/Jan/2019:04:10:00 +0330', b'21/Jan/2019:23:59:59 +0330', b'01/Aug/1995:00:00:01 -0400',
           b'1/Aug/1995:00:00:01 -0400', b'22/Jan/2019:03:56:61 +0330'],
    'req': [b'GET / HTTP/1.1', b'GET /a HTTP/1.1', b'GET /a HTTP/1.1', b'POST /cgi-bin/x?y=1 HTTP/1.0',
            b'GET /a b HTTP/1.1', b'-', b''],
    'st': [b'200', b'200', b'304', b'404', b'-'],
    'sz': [b'0', b'5', b'5', b'1024', b'-', b'007'],
    'ref': [b'-', b'http://x.com/', b''],
    'ua': [b'Mozilla/5.0', b'curl/7.58.0', b'', b'a \\"b\\"'],
}


def fuzz_line(rng):
    r = rng.random()
    if r < 0.05:
        return bytes(rng.randrange(256) for _ in range(rng.randrange(40))).replace(b'\n', b'')
    f = {k: (b''.join(rng.choice(TRICKY) for _ in range(rng.randrange(6))) if rng.random() < 0.05 else rng.choice(v))
         for k, v in POOL.items()}
    base = dict(host=f['host'], ts=f['ts'], req=f['req'], st=f['st'], sz=f['sz'])
    if r < 0.35:
        body = s0(**base)
    elif r < 0.65:
        body = s2(ref=f['ref'], ua=f['ua'], **base)
    else:
        body = s3(ref=f['ref'], ua=f['ua'], extra=rng.choice([b'-', b'', b'1.2.3.4']), **base)
    if rng.random() < 0.05:                                   # damage the line
        i = rng.randrange(len(body) + 1)
        body = body[:i] + rng.choice([b'', b'"', b' ', b'\\', b']']) + body[i + rng.randrange(2):]
    return body


def fuzz_file(rng, n):
    out = []
    for _ in range(n):
        out.append(fuzz_line(rng)); out.append(rng.choice([b'\n'] * 8 + [b'\r\n'] * 2))
    if out and rng.random() < 0.3:
        out.pop()                                             # no line ending at the end of the file
    return b''.join(out)


def test_random_files():
    rng = random.Random(20261126)
    settings = list(variants())
    total = parsed_total = 0
    with tempfile.TemporaryDirectory() as d:
        for i in range(60):
            content = fuzz_file(rng, rng.randrange(1, 400))
            for kw in ({}, rng.choice(settings)):
                restored, parsed, _ = roundtrip(content, d, **kw)
                assert restored == content, 'NOT bit-exact: random file %d with %r' % (i, kw)
            total += content.count(b'\n'); parsed_total += parsed
    assert 0.3 < parsed_total / total < 0.95, 'the random files should mix parsed and verbatim lines'
    print('random files: OK (60 files, %d lines, %d%% parsed)' % (total, 100 * parsed_total // total))


def test_realistic_volume():
    rng = random.Random(7)
    urls = [b'/product/%d' % i for i in range(300)] + [b'/static/app.js', b'/static/site.css', b'/']
    agents = [b'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/%d.0' % v for v in range(60, 75)]
    out = []; sec = 0
    for i in range(20000):
        sec += rng.choice((0, 0, 0, 1, 1, 2, 400))
        ts = b'22/Jan/2019:%02d:%02d:%02d +0330' % (sec // 3600 % 24, sec // 60 % 60, sec % 60)
        url = rng.choice(urls) if rng.random() < 0.9 else b'/search?q=%d' % rng.randrange(10 ** 6)
        out.append(s3(host=b'5.%d.%d.%d' % (rng.randrange(4), rng.randrange(8), int(rng.paretovariate(1)) % 256),
                      ts=ts, req=b'GET ' + url + b' HTTP/1.1', st=rng.choice((b'200',) * 8 + (b'304', b'404')),
                      sz=b'%d' % (len(url) * 37 if rng.random() < 0.9 else rng.randrange(10 ** 5)),
                      ref=rng.choice((b'-', b'https://shop.example/' + url)), ua=rng.choice(agents)))
    content = lines(*out)
    with tempfile.TemporaryDirectory() as d:
        restored, parsed, arc = roundtrip(content, d)
        assert restored == content and parsed == 20000
        ratio = len(content) / os.path.getsize(arc)
    assert ratio > 8, 'a 20,000-line synthetic log should shrink by far more than %.1fx' % ratio
    print('realistic volume: OK (20,000 lines, %.1f:1)' % ratio)


# ---------------------------------------------------------------- 3. the parser against the v2.0 patterns

V2_QF = rb'((?:[^"\\]|\\.)*)'
V2_PRE = rb'(\S+) (\S+) (\S+) \[([^\]]*)\] '
V2_REQ = rb'"' + V2_QF + rb' ' + V2_QF + rb' ' + V2_QF + rb'" (\d+|-) (\d+|-)'
V2_S3 = re.compile(V2_PRE + V2_REQ + rb' "' + V2_QF + rb'" "' + V2_QF + rb'" "' + V2_QF + rb'"\Z')
V2_S2 = re.compile(V2_PRE + V2_REQ + rb' "' + V2_QF + rb'" "' + V2_QF + rb'"\Z')
V2_S0 = re.compile(V2_PRE + rb'"' + V2_QF + rb'" (\d+|-) (\d+|-)\Z')


def v2_parse(body):
    """What HCCLog 2.0 extracted from a line, in the tuple layout of hcclog.parse_line."""
    m = V2_S3.match(body)
    if m:
        return (3,) + m.groups()
    m = V2_S2.match(body)
    if m:
        return (2,) + m.groups() + (None,)
    m = V2_S0.match(body)
    if m:
        g = m.groups()
        return (0, g[0], g[1], g[2], g[3], g[4], None, None, g[5], g[6], None, None, None)
    return None


def test_parser_matches_v2_reference():
    bodies = []
    for _, content, _ in CASES:
        for raw in content.split(b'\n'):
            bodies.append(raw[:-1] if raw.endswith(b'\r') else raw)
    rng = random.Random(2024)
    bodies.extend(fuzz_line(rng).replace(b'\n', b'') for _ in range(30000))
    checked = matched = 0
    for body in bodies:
        if len(body) > 5000 or body.count(b' ') > 60:
            continue                        # the v2.0 patterns need cubic time on such lines; see section 7
        want = v2_parse(body)
        assert hcclog.parse_line(body) == want, 'parser differs from v2.0 on %r' % body
        checked += 1; matched += want is not None
    assert checked > 25000 and 0.3 < matched / checked < 0.95
    print('parser vs v2.0 patterns: OK (%d lines, %d parsed identically, %d rejected by both)'
          % (checked, matched, checked - matched))


# ---------------------------------------------------------------- 4. archives written by earlier versions

V2_LOG_A = b''.join([
    b'54.36.149.41 - - [22/Jan/2019:03:56:14 +0330] "GET /a HTTP/1.1" 200 30577 "-" "Mozilla/5.0" "-"\n',
    b'83.149.9.216 - - [17/May/2015:10:05:03 +0000] "GET /b HTTP/1.1" 200 203023 "http://x.com/" "Mozilla/5.0 (X11)"\n',
    b'in24.inetnebr.com - - [01/Aug/1995:00:00:01 -0400] "GET /c.txt HTTP/1.0" 200 1839\n',
    b'weird \xff\xfe binary line\n',
    b'1.2.3.4 - - [22/Jan/2019:03:56:15 +0330] "GET /m\xc3\x28alformed HTTP/1.1" 304 - "-" "UA\xff" "-"\r\n',
    b'9.9.9.9 - - [22/Jan/2019:03:56:18 +0330] "GET /noeol HTTP/1.1" 200 7 "-" "B" "-"',
])
V2_ARCHIVE_A = '''
SENDdjIotS/9YP0C/REAZl1rQkBr2wa++Ybh6xheBOdAVHVzP0CAz/nPUW27DZs4bfWlm2gpII4jIYTQS50ZRyQyWlkIbHJzCeM4
r8XQr/5/NxGRAVYAXABaAJZvTw3MQi/Zgolp9KJhVCOjWkaD+6CXUlJSSklKGRm4v6P+XAQ1JUVSyupS+jswT/1BP01Smqr7mqg/
9rLexEiPdLyYv91lPkmXOj5D1K8HkVMIh2pDYOiB2eCYBnCg5tmLWKtZjGmttRfTZpm9IHA/XJIKLg+bECAchIzjOIooQHW4EGFD
cN3nRP1FzLvMRfqDKjrMYgcjoujnX+Z2daGXqdGMWig2PXCjoSZ/PH+bagHckysIc3xQYSbAMAuXNS3NqLjr9geccOBWjTtS9dTK
wINzLXErepPDyVrcw+lWLcwGR+VWTVlODqn+IfCrk8teCG46fH3w6tTUiWvFfTl2YQejWKWAwUiYgDy086GfloYQf1tjjRgtLtz5
Y+JOUJcywbBhTdfhzaQ/yHvghwGI28tISCR1qhDwwbnE/Nli1V+z2bTWIrnPt81R+oOiieJaRBTXQn/uwozY4ZiLs3+o6gBhPiBw
AhlBWA+8ZwhukjnEdPfETrsuiUDScN2KYrZGNoRzHKIgIOdsY2Jd5i+xRcQ9dgpGopMJyWOsDjAU9gKz8gAZBi5XetqrPVd7CiGM
K4zNtAybNWiOEUGq7VP3yl/EOrznrmg0Ni+E6YwyqAVMTL0s1WqLTCA+BFYgAmZzTsVAkXi0G+EWJWZ0a9sthwM=
'''
# v2.0.1 writes this archive without complaint and then fails to read it ("IndexError: list index out of range"):
# the only user-agent and the only CLF request are empty strings, which v2.0 stored as an empty list.
V2_LOG_B = b''.join([
    b'10.0.0.1 - - [22/Jan/2019:03:56:14 +0330] "GET /a HTTP/1.1" 200 007 "http://r.example/" ""\n',
    b'10.0.0.2 - alice [22/Jan/2019:03:56:15 +0330] "GET /b HTTP/1.1" 404 - "-" "curl/7.58.0" "-"\r\n',
    b'10.0.0.3 - - [22/Jan/2019:03:56:16 +0330] "" 400 0\n',
])
V2_ARCHIVE_B = '''
SENDdjIotS/9YBQCLQ0AtlVNN2BH3AYwDMMwDMMwDAoWN+fwDcqQyCISkTE5XDYBxRo0rUp1akLuDXXSrqKJMCoAD+s+8KmFtgw9
AEEAPQAPWU1eIcz3nvceVMzH4H6dNwvBFydk/2417u/8i0+cb4H7aVatlQ07Tj5XDbsV7bCfySuAW+E5LyYYRAsCVDT/NbiYq6aK
OkChGEBsesMYyoACEXFtVtfMIRBfiDb62QgIWAmM+Rm4P1N962WoFnapdBwgrplzQMm+1uqFRZD268WVzGmqs9zfLSjWmhr5FADA
JKEu5iypoNzjkFS9mIxq6oQpSgBGa7uYbi8Vx/2dW7eQZyqG9ndvoSQNE/edS/Y7bhv2E1jUci+9IHZ+iXucb/KczzaNJl7GssrB
O+S6wXK03z0iIx6R7g9pvrawS9rfgfB5jNkIMCBgAiLSeAML5Ceui01m2VLJbHS1rFhEd0Dk5Ma0CLdQ3tttU8fkulCsH8lRMWg9
ciEZUzPbxSmKaKOkcERNbVuggm/CyvO2xD5lDCDikGgjI8ZFvhzWBgjozXnDccKI2Qr2ftuOtWTzBgVQBA==
'''


def test_v2_archives_are_still_read():
    with tempfile.TemporaryDirectory() as d:
        for name, b64, want in (('normal', V2_ARCHIVE_A, V2_LOG_A), ('unreadable by v2.0.1', V2_ARCHIVE_B, V2_LOG_B)):
            arc = os.path.join(d, 'v2.hcc'); out = os.path.join(d, 'v2.out')
            with open(arc, 'wb') as f:
                f.write(base64.b64decode(b64))
            with captured():
                hcclog.decompress_file(arc, out)
            with open(out, 'rb') as f:
                assert f.read() == want, 'v2.0.1 archive (%s) not restored exactly' % name
        # format 2 has no member lengths, so archives cannot be joined: refused, not restored in part
        rejected(base64.b64decode(V2_ARCHIVE_A) + base64.b64decode(V2_ARCHIVE_B), d)
    print('archives written by v2.0.1: OK (including one that v2.0.1 cannot read back)')


# Archives of v3.0.0 have the same format number: the default back-end and xz, with lines of all three shapes, one
# time that lies before that of the line above it, and more than 1% of the lines verbatim (v3.1.0 stores such lines
# differently).
V3_LOG = b''.join([
    b'54.36.149.41 - - [22/Jan/2019:03:56:14 +0330] "GET /a HTTP/1.1" 200 30577 "-" "Mozilla/5.0" "-"\n',
    b'54.36.149.41 - - [22/Jan/2019:03:56:14 +0330] "GET /a HTTP/1.1" 200 30577 "http://x.com/a" "Mozilla/5.0" "-"\n',
    b'10.0.0.3 - alice [22/Jan/2019:03:56:10 +0330] "GET /a HTTP/1.1" 304 0 "-" "curl/7.58.0" "-"\r\n',
    b'54.36.149.41 - - [22/Jan/2019:03:56:19 +0330] "GET /a HTTP/1.1" 200 30578 "http://x.com/a" "Mozilla/5.0" "1.1.1.1"\n',
    b'83.149.9.216 - - [17/May/2015:10:05:03 +0000] "GET /b HTTP/1.1" 200 203023 "http://x.com/" "Mozilla/5.0 (X11)"\n',
    b'weird \xff\xfe binary line\n',
    b'\n',
    b'in24.inetnebr.com - - [01/Aug/1995:00:00:01 -0400] "GET /c.txt HTTP/1.0" 200 1839\n',
    b'in24.inetnebr.com - - [01/Aug/1995:24:00:01 -0400] "GET /c.txt HTTP/1.0" 200 1839\n',
    b'in24.inetnebr.com - - [01/Aug/1995:00:00:07 -0400] "GET /c.txt HTTP/1.0" 304 -\n',
    b'10.0.0.1 - - [22/Jan/2019:03:56:14 +0330] "GET /a HTTP/1.1" 200 007 "http://r.example/" ""\n',
    b'9.9.9.9 - - [22/Jan/2019:03:56:18 +0330] "GET /noeol HTTP/1.1" 200 7 "-" "B" "-"',
])
V3_ARCHIVE_ZSTD = '''
SENDdjNNAwAAAAAAACi1L/1kJQj9GQCm43tAMG3bBsONNVCdSksJ2DXAAENBQaGAgZgWWnxq+DahyXeZs3POY7uRiePd91t8N5Fs
sTGwJracqNR5r8XHt93dO2sAawBoAE9vMr4XpZQVkRMnzvJlcRMZ4kCHEVCarG19gAAglzVMd2gUEncQBnOdOxqOQ1zmIhwN13HM
8wjGQZ28PxpP3hC3sI4GZNOQh2cazm0XxDfOOM3lgV0TpKVl+fbtJJF62/iUEm54UL73DEgCGpOlLBsR6/31DvvrHp5NWk2YW/+l
evH2RhQ2mwiVh3BrRXWzwXFRM/xTX6n3M/8ZSspYqupGHp2D6P6FWqmVmm2W3Zys8axhlpI0jNIqsrGGceqJXjsbyyBXrPBeAYv4
MTVYmKM19lBkfAEYIFgLMOLH7JPeK+TkOPUT/ZegxF57CeDNQ/KASPmPvCPUW960iHIiHMXee59MvTt5KRvf9gfCzQZHRNDZLp6z
SYTZwjSmFHBnroOwEp+CObmWO9ibwMpW9GpcyVYThk72L72UrahrA++9996jwAu9/NMKnaSfXqKYi4VeLpafEsSKOaOsPxkOyXZT
HIVEUebD+WUtnidvCXxAKYN7LWBU+hZjsZdI786iby0R1hob2SRAscMXJ+4kpP//GfSn6TMCxDgCYXjoEAGiAYkSAiaHbiKAkKBR
sVSKSJOkVFrGcAKZmTLqBvVKvC8LIWa4AQLkGF9ILMyK9IcRIHYtOwWRbQl6HOsCU3+lA884awn5rObLpmE9oCTVMh0jWmRZhZPj
gfBBJie5IebeG56I+Nf7TBrywL+wjiIv+2bNsjUsj94GBpNHJBkQ9qE1CCRtW2vmGMxmG0psXU5NXITKifqHbRcZlRYApoHhvT4y
EtvvnuEkGR2kLxepUHKDBBdiWEplSDjBfMuMsd9xLrIkVmiBCgQ4iDGP1FxnZ3RPPDEweqzoaRJKU0IRpGpIJgYCNnKnAnUMWVYJ
CrOXmc6li4AcGHD8WQgKoZNWdNRL1Ah9CgrlQu6EgXJgVWnBQJbB2eA9TAIBPCu/JL8tl6bEATCcdzvDBAnEd9h7cfx41bxnN10A
8ey7zYeWZg+auBpB4lcxq2OG04TD5zAytDwG1weZ+CwF
'''
V3_ARCHIVE_XZ = '''
SENDdjNEAwAAAAAAAP03elhaAAAE5ta0RgIAIQEWAAAAdC/lo+AJJAMEXQAChl41OsTwX3vOBJtiHCckF0YeHRWZnD+gGmiSIAwD
r9trMFZKawrD3rfNoan1AW1O7cA/3GqBaPpOYzd0oD3q6XXWVHKyCcOvj4sNsk05sR7XofxOKo+jeCNuLGv+N1IwOz8MNyXNtRio
wn01Z9N24yWExjWb8vjkr/fNXCdoOcMrSqslZWoZs80pKRfcNpjLMNnmAMk6+TgTno14A7M0WHitlmZ3aHlCpBJC4ExARXQb7uLY
IZzPX78+mX5u7Tjjl1rLc9HlTAm51ol5daesMJcTOzncguHCOfg8nLOaRnoEkq5TvsVjc5FqJ3ZnNDhGf37Mtys9IcNVTOIrchIM
wUti12Dqyh37rqypC2tCRplcdUL6i7zHWVZ+dlLXCQWwjvEZw/Yoket2+n8kT6V34PeCvA5q4wked3MkHc9zFSZxAoFw4vUOGEZh
sMF+lnxWrL6M6IGC5nv9ujAuIpUQwmHmXoBY3rDwAdvaZgeyBzc649luJMeUZzhR5TRwBsc2Coh/OGnVz2yVM700z3Mdv/IayBZm
4bzHNA6v4X7kE/e17Hg3p/N/Ee0sDTqiL/ceoHhwlA6LwQILikblYE2yimHqzN3y+yW+R8GpPjNL+U9+44k3VRhZuW5nT8ZFw5Gf
BPz/3up3ko9anhBkQteeOhUPWWqlNxWvGt89SrkH8f0G8P1osURGwy32CBZ3I6IT4SO9IVvALAbROGTXPjdEA6KSyk34CMMq2Of4
G5V/+8rA74IWsyLRUmAx3MW0LLuF48PqbTgJoN0OM+pcqzXAQmX42C+qyf7PU6q5BsFyVfIjQTFQZJhBjSV5a/ave21XLCoUUNNM
mHLX/GbVn0cWiNGjqSarl9EE40c6oip4DwlrBTSsfPbuJlXPyVuLDm0DYqU5eGnAHGkiiyfwQYh5E6U6pTZMfv9mYnkN2Yxlw9/V
TJBoVsTKsgK6+FvL98ySF6yDgqDlPS/S8/3gYJrmkaC1ejOnZenVGFsAh3En+5IYeQWVWVY1lcSv8mGu7ZVZHjj0ANi35Gw/SrTD
AAGgBqUSAAC6rh4wscRn+wIAAAAABFla
'''


def test_v3_0_archives_are_still_read():
    with tempfile.TemporaryDirectory() as d:
        a, b = base64.b64decode(V3_ARCHIVE_ZSTD), base64.b64decode(V3_ARCHIVE_XZ)
        for name, blob, want in (('zstd', a, V3_LOG), ('xz', b, V3_LOG), ('both, concatenated', a + b, V3_LOG * 2)):
            arc = os.path.join(d, 'v3.hcc'); out = os.path.join(d, 'v3.out')
            with open(arc, 'wb') as f:
                f.write(blob)
            with captured():
                hcclog.decompress_file(arc, out)
            with open(out, 'rb') as f:
                assert f.read() == want, 'v3.0.0 archive (%s) not restored exactly' % name
    print('archives written by v3.0.0: OK')


def test_members_and_concatenation():
    part1 = lines(s3(), s2(), s0()) * 40; part2 = lines(b'junk', s0(sz=b'-')) * 30 + s2()      # part2: no final newline
    with tempfile.TemporaryDirectory() as d:
        blobs = []
        for content, kw in ((part1, {'chunk_mb': 0.001}), (part2, {}), (b'', {}), (part1, {'backend': 'xz'})):
            restored, _, arc = roundtrip(content, d, **kw)
            assert restored == content
            with open(arc, 'rb') as f:
                blobs.append(f.read())
        assert blobs[0].count(b'HCCv3') >= 5 and blobs[1].count(b'HCCv3') == 1      # several members / one member
        cat = os.path.join(d, 'cat.hcc'); out = os.path.join(d, 'cat.out')
        with open(cat, 'wb') as f:                                                  # like `cat a.hcc b.hcc ...`
            f.write(b''.join(blobs))
        with captured():
            hcclog.decompress_file(cat, out)
        with open(out, 'rb') as f:
            assert f.read() == part1 + part2 + part1, 'concatenated archives do not restore to the concatenated logs'
        # pieces always end at a line end, so cutting must not change which lines are parsed,
        # and the number of processes must not change the archive
        for mb in (0.0001, 0.0005, 0.002, 0.01):
            archives = set()
            for jobs in (1, 3):
                restored, parsed, arc = roundtrip(part1 + part2, d, chunk_mb=mb, jobs=jobs)
                assert restored == part1 + part2 and parsed == 120 + 31
                with open(arc, 'rb') as f:
                    archives.add(f.read())
            assert len(archives) == 1, 'the archive depends on the number of processes'
    print('members: OK (chunked archives, 1 and 3 processes, concatenated archives)')


def split_members(blob):
    out = []; pos = 0
    while pos < len(blob):
        n = struct.unpack_from('<Q', blob, pos + 5)[0]
        out.append(blob[pos:pos + 13 + n]); pos += 13 + n
    return out


def test_missing_pieces_are_noticed():
    """An archive in pieces that has lost whole members, or has them in another order, is refused. Every member is
    intact, so only the numbers of the pieces show it."""
    first = lines(s3(), s2(), s0()) * 12; second = lines(s2(), b'junk') * 25; single = lines(s0()) * 3
    with tempfile.TemporaryDirectory() as d:
        parts = []
        for content, mb in ((first, 0.001), (second, 0.0015), (single, 0)):
            _, _, arc = roundtrip(content, d, chunk_mb=mb)
            with open(arc, 'rb') as f:
                parts.append(split_members(f.read()))
        a, b, c = parts
        assert len(a) >= 4 and 2 <= len(b) != len(a) and len(c) == 1, [len(x) for x in parts]
        fields = [fmt_loads(zstd.ZstdDecompressor().decompress(m[13:])) for m in a + c]
        assert [(p.get('piece'), p.get('pieces')) for p in fields] == [
            (i + 1, len(a)) for i in range(len(a))] + [(None, None)]

        def restores(members, want):
            arc = os.path.join(d, 'j.hcc'); out = os.path.join(d, 'j.out')
            with open(arc, 'wb') as f:
                f.write(b''.join(members))
            with captured():
                hcclog.decompress_file(arc, out)
            with open(out, 'rb') as f:
                assert f.read() == want

        restores(a, first); restores(a + b, first + second); restores(c + b + c + a + a, single + second + single + first * 2)
        for i in range(len(a)):                                                 # one piece is missing
            rejected(b''.join(a[:i] + a[i + 1:]), d, 'piece %d of %d is missing' % (i + 1, len(a)))
            rejected(b''.join(b + a[:i] + a[i + 1:] + c), d, 'piece %d of %d is missing' % (i + 1, len(a)))
        rejected(a[0], d, 'piece 2 of'); rejected(a[-1], d, 'piece 1 of')
        rejected(b''.join([a[1], a[0]] + a[2:]), d, 'piece 1 of')               # exchanged
        rejected(b''.join(a[:2] + a[1:]), d, 'piece 3 of')                      # repeated
        rejected(b''.join(a[:1] + b[1:]), d, 'piece 2 of')                      # continued with another archive
        rejected(b''.join(a[:1] + c), d, 'piece 2 of')                          # an archive in one piece in between
    print('missing, exchanged and repeated pieces: OK (refused)')


# ---------------------------------------------------------------- 5. damaged and malicious archives

def rejected(blob, d, needle=None):
    """The archive must be refused with ArchiveError and must leave nothing behind."""
    arc = os.path.join(d, 'bad.hcc'); out = os.path.join(d, 'bad.out')
    with open(arc, 'wb') as f:
        f.write(blob)
    try:
        with captured():
            hcclog.decompress_file(arc, out)
    except hcclog.ArchiveError as e:
        assert needle is None or needle in str(e), 'expected %r in %r' % (needle, str(e))
    else:
        raise AssertionError('a bad archive was accepted')
    assert not [n for n in os.listdir(d) if n.startswith('bad.out')], 'a failed run left an output file behind'


def test_damaged_archives_are_rejected():
    content = lines(s3(), s2(), s0(), b'-- not a log line --') * 50
    with tempfile.TemporaryDirectory() as d:
        _, _, arc = roundtrip(content, d)
        with open(arc, 'rb') as f:
            good = f.read()
        p = unpack(arc)

        for blob in (b'', b'HCC', b'not an archive at all\n', b'HCCv9' + good[5:], content):
            rejected(blob, d, 'not an HCCLog archive')
        for cut in (5, 9, 13, len(good) // 2, len(good) - 1):           # truncated at various places
            rejected(good[:cut], d, 'ends in the middle')
        rejected(good + good[:len(good) // 2], d, 'ends in the middle')  # second member truncated
        rejected(good + b'trailing junk', d, 'unexpected data after')
        rejected(good[:5] + b'\xff' * 8 + good[13:], d, 'ends in the middle')   # absurd member length
        for back, junk in ((good[13:], b'\x28\xb5\x2f\xfd'), (lzma.compress(hcclog._dumps(p)), b'\xfd7zXZ\x00')):
            whole = lambda body: b'HCCv3' + struct.pack('<Q', len(body)) + body
            with open(os.path.join(d, 'whole.hcc'), 'wb') as f:
                f.write(whole(back))
            with captured():
                hcclog.decompress_file(os.path.join(d, 'whole.hcc'), os.path.join(d, 'whole.log'))
            assert open(os.path.join(d, 'whole.log'), 'rb').read() == content
            for more in (junk, b'\x00', back, whole(back)):             # a member that holds more than one stream
                rejected(whole(back + more), d)
            rejected(whole(back[:-1]), d)                               # ... or less
        rejected(b'HCCv3' + struct.pack('<Q', 100) + b'\x00' * 100, d)
        rejected(pack((1, 2, 3)), d, 'unsupported archive version')     # payload is not a map
        rejected(pack(dict(p, v=4)), d, 'unsupported archive version')
        rejected(b'HCCv2' + good[13:], d)                               # magic and payload disagree
        rejected(member(pickle.dumps(p, protocol=5)), d)                # a pickle where the v3 payload should be
        ser = hcclog._dumps(p)
        for cut in (0, 1, 5, len(ser) // 3, len(ser) - 1):              # payload cut short inside a valid member
            rejected(member(ser[:cut]), d)
        rejected(member(ser + b'\x00'), d)
        rejected(member(b'\x04\xff\xff\xff\xff'), d)                    # a tuple that claims 4 billion items
        rejected(member(b'\x02' + b'\xff' * 8 + b'x'), d)                # a byte string that claims 16 exabytes
        rejected(member(b'\x04\x01\x00\x00\x00' * 100000), d)           # 100,000 nested tuples
        rejected(pack({'v': 3}), d)                                     # no columns at all

        # contents changed after the fact: caught by the stored length and CRC-32
        fb = p['fallback']                                              # 50 of 200 lines: stored as runs
        assert fb[0] == 'runs' and len(fb) == 4
        rejected(pack(dict(p, fallback=fb[:3] + (fb[3].replace(b'not', b'NOT'),))), d, 'does not match')
        one_more = ('q', fb[2][1][:-8] + struct.pack('<q', 2))            # the last run claims two lines
        rejected(pack(dict(p, fallback=fb[:2] + (one_more, fb[3]))), d, 'do not match their text')
        rejected(pack(dict(p, fallback=fb[:2] + (('q', fb[2][1][8:]), fb[3]))), d, 'do not match their text')
        rejected(pack(dict(p, fallback=fb[:3] + (fb[3][:-1],))), d, 'does not match')   # last line feed removed
        host = p['host']
        rejected(pack(dict(p, host=host[:3] + (host[3].replace(b'54.36', b'54.37'),) + host[4:])), d, 'does not match')
        rejected(pack(dict(p, n_lines=p['n_lines'] - 1)), d, 'does not match')
        rejected(pack(dict(p, n_bytes=p['n_bytes'] + 1)), d, 'does not match')
        assert pack(p) != good                                          # (re-packed at another level: still valid)
        with open(arc, 'wb') as f:
            f.write(pack(p))
        with captured():
            hcclog.decompress_file(arc, os.path.join(d, 'ok.out'))

        # single flipped bits: the result is either an error or (if the bit did not matter) the exact original
        rng = random.Random(5)
        errors = 0
        for _ in range(200):
            i = rng.randrange(len(good)); flipped = bytearray(good); flipped[i] ^= 1 << rng.randrange(8)
            with open(arc, 'wb') as f:
                f.write(flipped)
            out = os.path.join(d, 'flip.out')
            try:
                with captured():
                    hcclog.decompress_file(arc, out)
            except hcclog.ArchiveError:
                errors += 1
                assert not os.path.exists(out)
            else:
                with open(out, 'rb') as f:
                    assert f.read() == content, 'a flipped bit at byte %d produced a wrong file without an error' % i
                os.remove(out)
        assert errors >= 190
    print('damaged archives: OK (truncated, tampered, wrong version, malformed payload; %d of 200 single-bit flips '
          'reported as errors, none produced a wrong file)' % errors)


def test_malicious_archive_is_blocked():
    with tempfile.TemporaryDirectory() as d:
        marker = os.path.join(d, 'pwned')

        class Evil:
            def __reduce__(self):
                return (os.system, ('echo pwned > "%s"' % marker,))

        for magic, version in ((b'HCCv2', 2), (b'HCCv3', 3)):
            evil = os.path.join(d, 'evil.hcc')
            with open(evil, 'wb') as f:
                f.write(member(pickle.dumps({'v': version, 'x': Evil()}, protocol=5), magic))
            r = run(['decompress', evil, os.path.join(d, 'out')])
            assert r.returncode != 0, 'malicious archive was not rejected'
            if version == 2:            # v2.0 archives hold a pickle: it is loaded with every class refused
                assert b'forbidden object in archive' in r.stderr
            assert b'Traceback' not in r.stderr
            assert not os.path.exists(marker), 'CODE EXECUTED - vulnerability!'
            assert not os.path.exists(os.path.join(d, 'out'))
    print('malicious archive blocked: OK (v2 archives: restricted unpickler; v3 archives hold no pickle)')


# ---------------------------------------------------------------- 6. command line

def test_command_line():
    content = lines(s3(), s2(), s0(), b'junk') * 20
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc'); out = os.path.join(d, 'out.log')
        with open(src, 'wb') as f:
            f.write(content)

        r = run(['compress', src, arc])
        assert r.returncode == 0 and b'Compression done.' in r.stdout, r.stderr
        assert b'[hcclog] lines=80 parsed=60 fallback=20 (s3=20 s2=20 s0=20)' in r.stderr
        r = run(['decompress', arc, out])
        assert r.returncode == 0 and b'Decompression done.' in r.stdout, r.stderr
        with open(out, 'rb') as f:
            assert f.read() == content
        first = open(arc, 'rb').read()

        r = run(['compress', src, arc])                                      # same input -> same archive
        assert r.returncode == 0 and open(arc, 'rb').read() == first, 'compression is not deterministic'
        for tz in ('Asia/Tokyo', 'America/New_York'):                        # the machine time zone is irrelevant
            r = run(['compress', src, arc], env=dict(os.environ, TZ=tz))
            assert r.returncode == 0 and open(arc, 'rb').read() == first, 'archive depends on TZ=%s' % tz

        r = run(['compress', src, arc, '--backend', 'xz', '--level', '9', '--verify', '--enc', 'size=int,host=dict'])
        assert r.returncode == 0 and b'Verified' in r.stdout, r.stderr
        r = run(['decompress', arc, out])
        assert r.returncode == 0 and open(out, 'rb').read() == content
        r = run(['compress', src, arc, '--chunk-mb', '0.001', '--jobs', '2', '--verify'])
        assert r.returncode == 0 and b'Verified' in r.stdout and b' members=6 jobs=2' in r.stderr, r.stderr
        r = run(['decompress', arc, '-'])                                    # "-" = standard output
        assert r.returncode == 0 and r.stdout == content and b'Decompression done.' in r.stderr
        r = run(['decompress', arc, out])
        assert r.returncode == 0 and open(out, 'rb').read() == content
        assert sorted(os.listdir(d)) == ['a.hcc', 'in.log', 'out.log'], 'temporary files were left behind'

        if os.path.exists('/dev/stdout'):       # an output that is no file: only data on it, messages elsewhere
            r = run(['compress', src, '/dev/stdout'])
            assert r.returncode == 0 and r.stdout == first and b'Compression done.' in r.stderr
            with open(arc, 'wb') as f:
                f.write(r.stdout)
            r = run(['decompress', arc, '/dev/stdout'])
            assert r.returncode == 0 and r.stdout == content and b'Decompression done.' in r.stderr
            r = run(['compress', src, '/dev/stdout', '--verify'])
            assert r.returncode == 1 and r.stdout == b'' and b'needs a regular file' in r.stderr
            # redirected to a file, it is that file: written to where it stands, neither cut off nor replaced
            link = os.path.join(d, 'link'); os.symlink('/dev/stdout', link)
            for name in ('/dev/stdout', link):
                for args, want in ((['compress', src, name], first), (['decompress', arc, name], content)):
                    with open(out, 'wb') as f:
                        f.write(b'before\n'); f.flush()
                        r = subprocess.run([sys.executable] + PYFLAGS + [TOOL] + args, stdout=f, stderr=subprocess.PIPE)
                    assert r.returncode == 0, r.stderr
                    assert open(out, 'rb').read() == b'before\n' + want, 'wrong data in a redirected %s' % name
            assert os.path.islink(link); os.remove(link)
        for name in ('', '-'):                                               # no name for the archive
            r = run(['compress', src, name], cwd=d)
            assert r.returncode == 1 and b'Traceback' not in r.stderr, r.stderr
        assert sorted(os.listdir(d)) == ['a.hcc', 'in.log', 'out.log'], os.listdir(d)

        real = hcclog._compress_member                      # the back-end runs out of memory: a message, not a traceback
        def fails(task):
            raise zstd.ZstdError('cannot compress: Allocation error : not enough memory')
        hcclog._compress_member = fails
        try:
            with captured():
                assert hcclog.main(['compress', src, arc]) == 1
        finally:
            hcclog._compress_member = real

        os.remove(out)
        for args, needle in ((['compress', src, arc, '--enc', 'size=nope'], b'choices'),
                             (['compress', src, arc, '--level', '99'], b'out of range'),
                             (['compress', src, arc, '--jobs', '0'], b'jobs must be'),
                             (['compress', src, arc, '--chunk-mb', 'inf'], b'chunk_mb must'),
                             (['compress', os.path.join(d, 'missing.log'), arc], b'missing.log'),
                             (['decompress', src, out], b'not an HCCLog archive'),
                             ([], b'usage')):
            r = run(args)
            assert r.returncode != 0 and needle in r.stderr and b'Traceback' not in r.stderr, (args, r.stderr)
        assert not os.path.exists(out)
        r = run(['--version'])
        assert r.returncode == 0 and hcclog.__version__.encode() in r.stdout + r.stderr
    print('command line: OK (exit codes, messages, --verify, deterministic, independent of TZ)')


def test_verify_catches_a_wrong_restore():
    real = hcclog._decode_member

    def broken(magic, body, write, place=None):         # a decoder that gets one byte wrong
        return real(magic, body, lambda chunk: write(chunk.replace(b'GET', b'GEt', 1)), place)

    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc')
        with open(src, 'wb') as f:
            f.write(lines(s3(), s2(), s0()))
        hcclog._decode_member = broken
        try:
            with captured():
                hcclog.compress_file(src, arc, verify=True)
        except hcclog.ArchiveError as e:
            assert 'verification FAILED: %s does not' % arc in str(e), e
            assert os.listdir(d) == ['in.log'], 'an archive that failed its verification was kept'
        else:
            raise AssertionError('--verify accepted a wrong restore')
        finally:
            hcclog._decode_member = real
        with captured():
            hcclog.compress_file(src, arc, verify=True)            # and the real decoder passes
        with open(src, 'ab') as f:
            f.write(b'one more line\n')                          # the original is longer than what was archived
        try:
            hcclog._verify(src, arc)
        except hcclog.ArchiveError:
            pass
        else:
            raise AssertionError('--verify accepted an archive of a shorter file')
        assert sorted(os.listdir(d)) == ['a.hcc', 'in.log']
    print('--verify: OK (a restore that differs by one byte is reported and its archive is not kept)')


def test_inputs_that_change_or_clash():
    content = lines(s3(), s2(), s0(), b'junk') * 50
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc'); out = os.path.join(d, 'out.log')

        def write(path, data, mode='wb'):
            with open(path, mode) as f:
                f.write(data)

        # a file that has the name of an unfinished output is not touched, even if it is the input itself
        for part in ('a.hcc.part', 'a.hcc.%d.part' % os.getpid()):
            part = os.path.join(d, part); write(part, content)
            try:
                with captured():
                    hcclog.compress_file(part, arc)
                    hcclog.decompress_file(arc, out)
            except FileExistsError:
                assert part.endswith('%d.part' % os.getpid())
            else:
                assert open(out, 'rb').read() == content
            assert open(part, 'rb').read() == content, 'the input was overwritten'
            os.remove(part)

        # a pipe cannot be measured or cut: refused, not archived in part
        r = run(['compress', '/dev/stdin', arc], input=content) if os.path.exists('/dev/stdin') else None
        assert r is None or (r.returncode == 1 and b'not a regular file' in r.stderr), r.stderr

        # a log that is written to, or cut short, while it is read: an error, and the older archive stays
        real = hcclog._compress_member; before = open(arc, 'rb').read()

        def grows(task):
            result = real(task); write(src, b'one more line\n', 'ab')
            return result

        def shrinks(task):
            write(src, content[:1000])
            return real(task)

        for change, needle in ((grows, 'longer while'), (shrinks, 'shorter while')):
            for chunk_mb in (0, 0.001):
                write(src, content)
                hcclog._compress_member = change
                try:
                    with captured():
                        hcclog.compress_file(src, arc, chunk_mb=chunk_mb)
                except hcclog.ArchiveError as e:
                    assert needle in str(e), e
                else:
                    raise AssertionError('a file that changed was archived without an error')
                finally:
                    hcclog._compress_member = real
                assert open(arc, 'rb').read() == before
        assert sorted(os.listdir(d)) == ['a.hcc', 'in.log', 'out.log'], os.listdir(d)
    print('input that changes, that is a pipe, or that has the name of an unfinished output: OK')


def test_killed_processes():
    """One of the processes that compress the pieces is killed: an error, not an endless wait, also in a program that
    ignores SIGTERM. The main process is killed: the others end as well."""
    if not hasattr(os, 'fork'):
        print('killed processes: skipped (needs fork)')
        return
    script = """if True:
        import multiprocessing, os, signal, sys, time
        multiprocessing.set_start_method('fork')
        sys.path.insert(0, sys.argv[1])
        import hcclog
        real = hcclog._compress_member; main = os.getpid()
        def member(task):
            if task[1] > 0:                             # not in the first piece
                if sys.argv[4] != 'main':
                    os.kill(os.getpid(), signal.SIGKILL)
                if os.getppid() == main:                # not yet killed; an orphan has another parent
                    os.kill(main, signal.SIGKILL)
                time.sleep(0.2)
            elif sys.argv[4] == 'service':              # still at work when the error is noticed
                time.sleep(0.5)
            result = real(task)
            return (bytes(1 << 20),) + result[1:]       # more than a pipe holds
        hcclog._compress_member = member
        if sys.argv[4] == 'service':
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        sys.exit(hcclog.main(['compress', sys.argv[2], sys.argv[3], '--chunk-mb', '0.001', '--jobs', '3']))
        """
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'in.log'); arc = os.path.join(d, 'a.hcc')
        with open(src, 'wb') as f:
            f.write(lines(s3(), s2(), s0()) * 100)
        for who in ('worker', 'service', 'main'):
            # subprocess.run returns when every process that holds the other end of the two pipes has ended
            r = subprocess.run([sys.executable] + PYFLAGS + ['-c', script, ROOT, src, arc, who], capture_output=True,
                               timeout=30)
            assert not os.path.exists(arc)
            if who != 'main':
                assert r.returncode == 1 and b'was killed' in r.stderr and b'Traceback' not in r.stderr, r.stderr
                assert os.listdir(d) == ['in.log'], 'a failed run left a file behind'
            else:
                assert r.returncode == -signal.SIGKILL, r.returncode
    print('killed processes: OK (an error instead of an endless wait; none is left over)')


# ---------------------------------------------------------------- 7. no slow path

def test_many_spaces_do_not_slow_parsing():
    # v2.0 split the request with a pattern that needs time cubic in the number of spaces: tens of seconds for
    # ONE line like these. The split is now a linear scan.
    content = lines(*[s2(req=b' '.join([b'a'] * 800)), s3(req=b'a ' * 3000), s2(req=rb'\ ' * 2000 + b'x y z'),
                      s0(req=b' ' * 5000)] * 25)
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as d:
        restored, parsed, _ = roundtrip(content, d)
    dt = time.perf_counter() - t0
    assert restored == content and parsed == 100
    assert dt < 10, 'parsing 100 lines with many spaces took %.1f s' % dt
    print('requests with thousands of spaces: OK (100 lines in %.2f s)' % dt)


def test_many_escapes_do_not_exhaust_memory():
    # The regex engine keeps over 400 bytes per escape sequence: 900 MB for one line of 4 MB like the second one.
    # Such lines are stored verbatim; the first line, with 60,000 escapes, is parsed.
    content = lines(s2(ua=rb'\\' * 60000), s2(ua=rb'\\' * 2000000), s0())
    try:
        import resource
    except ImportError:
        limit = None
    else:
        def limit():
            with contextlib.suppress(ValueError, OSError):      # macOS does not accept every limit
                resource.setrlimit(resource.RLIMIT_AS, (512 << 20,) * 2)
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'in.log')
        with open(src, 'wb') as f:
            f.write(content)
        r = run(['compress', src, os.path.join(d, 'a.hcc'), '--verify'], preexec_fn=limit)
        assert r.returncode == 0 and b'lines=3 parsed=2' in r.stderr, r.stderr
    print('a line with two million escape sequences: OK (stored verbatim)')


if __name__ == '__main__':
    t_all = time.perf_counter()
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
    print('ALL TESTS PASSED (%.0f s)' % (time.perf_counter() - t_all))
