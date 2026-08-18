"""Round-trip and security tests for HCCLog.
Run from the repository root:  python3 tests/test_roundtrip.py
"""
import os, pickle, subprocess, sys, tempfile

import zstandard as zstd

TOOL = os.path.join(os.path.dirname(__file__), '..', 'hcclog.py')

CASES = {
    'mixed_schemas_and_edge_cases': b''.join([
        b'54.36.149.41 - - [22/Jan/2019:03:56:14 +0330] "GET /a HTTP/1.1" 200 30577 "-" "Mozilla/5.0" "-"\n',
        b'83.149.9.216 - - [17/May/2015:10:05:03 +0000] "GET /b HTTP/1.1" 200 203023 "http://x.com/" "Mozilla/5.0 (X11)"\n',
        b'in24.inetnebr.com - - [01/Aug/1995:00:00:01 -0400] "GET /c.txt HTTP/1.0" 200 1839\n',
        b'weird \xff\xfe binary line\n',
        b'1.2.3.4 - - [22/Jan/2019:03:56:15 +0330] "GET /m\xc3\x28alformed HTTP/1.1" 304 - "-" "UA\xff" "-"\r\n',
        b'9.9.9.9 - - [22/Jan/2019:03:56:18 +0330] "GET /noeol HTTP/1.1" 200 7 "-" "B" "-"',  # no trailing newline
    ]),
    'empty_file': b'',
    'binary_junk_only': b'\x00\x01\x02binary\nstuff\n',
}


def run(args):
    return subprocess.run([sys.executable, TOOL] + args, capture_output=True, text=False)


def test_bit_exact_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        for name, content in CASES.items():
            src = os.path.join(d, name)
            arc = src + '.hcc'
            out = src + '.out'
            open(src, 'wb').write(content)
            assert run(['compress', src, arc]).returncode == 0, name
            assert run(['decompress', arc, out]).returncode == 0, name
            assert open(out, 'rb').read() == content, f'NOT bit-exact: {name}'
    print('bit-exact round-trip: OK (%d cases)' % len(CASES))


def test_malicious_archive_is_blocked():
    class Evil:
        def __reduce__(self):
            return (os.system, ('echo pwned > /tmp/hcclog_pwned',))

    with tempfile.TemporaryDirectory() as d:
        evil = os.path.join(d, 'evil.hcc')
        payload = zstd.ZstdCompressor(level=10).compress(
            pickle.dumps({'v': 2, 'x': Evil()}, protocol=5))
        open(evil, 'wb').write(b'HCCv2' + payload)
        r = run(['decompress', evil, os.path.join(d, 'out')])
        assert r.returncode != 0, 'malicious archive was not rejected'
        assert b'forbidden object in archive' in r.stderr
        assert not os.path.exists('/tmp/hcclog_pwned'), 'CODE EXECUTED — vulnerability!'
    print('malicious archive blocked: OK')


if __name__ == '__main__':
    test_bit_exact_roundtrip()
    test_malicious_archive_is_blocked()
    print('ALL TESTS PASSED')
