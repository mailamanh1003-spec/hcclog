#!/usr/bin/env python3
"""The HCCLog transform in front of other general-purpose compressors.

usage: payload_backends.py <directory containing hcclog.py> <log> [<log> ...] [--json FILE] [--tmp DIR]

HCCLog itself offers two back-ends, Zstandard and xz. Earlier field-wise transforms for web logs were
published with gzip, bzip2, LZMA and PPMd behind them, so to compare the transforms themselves this script
takes the payload HCCLog builds for a log (the serialized columns of one member holding the whole file, exactly
the bytes the tool hands to its back-end; default encoders) and compresses it with each of:

  gzip -6, gzip -9        zlib, gzip container
  bzip2 -9                900 kB blocks
  xz -6, xz -9e           liblzma, .xz container (LZMA2)
  zstd -10, zstd -19      libzstd; -10 is what the tool does by default
  PPMd order 6 and 16     the 7-Zip program (found as in sevenzip.py), 192 MB of model memory, .7z container

The same compressors are also run on the raw log, which shows how close they are to the programs and versions
used in the earlier papers. Sizes are reported in bytes and in bits per character of the ORIGINAL log
(8 * compressed bytes / log bytes), the unit of those papers. Sizes include each format's container.

The gzip, bzip2 and PPMd rows are not modes of the released tool: nothing restores such a file. They only
answer "how well does this back-end compress the transformed data". The zstd -10 row differs from the size
of the real archive by the 13 bytes of the member header and by the frame checksum.
"""
import argparse, bz2, importlib.util, json, lzma, os, shutil, subprocess, sys, tempfile, zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sevenzip  # noqa: E402


def load_tool(repo):
    spec = importlib.util.spec_from_file_location('hcclog', os.path.join(repo, 'hcclog.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def payload_of(tool, path):
    """The serialized payload of the whole file as one member, with the default encoders."""
    opt = dict(tool.DEFAULT_ENC)
    cols = tool._read_columns(path, opt, 0, os.path.getsize(path))
    return tool._dumps(tool._build_payload(cols, opt))


def gz(data, level):
    c = zlib.compressobj(level, zlib.DEFLATED, 31)
    return len(c.compress(data)) + len(c.flush())


def zs(data, level):
    import zstandard
    return len(zstandard.ZstdCompressor(level=level).compress(data))


def ppmd(exe, data, order, mem_mb, tmp):
    """Size of a .7z archive holding `data` compressed with PPMd (variant H) of the given order."""
    d = tempfile.mkdtemp(prefix='ppmd_', dir=tmp)
    try:
        src = os.path.join(d, 'data.bin'); arc = os.path.join(d, 'a.7z')
        with open(src, 'wb') as f:
            f.write(data)
        r = subprocess.run([exe, 'a', '-t7z', '-m0=PPMd:o=%d:mem=%dm' % (order, mem_mb), '-mmt=1', '-bd', '-y', arc, src],
                           capture_output=True)
        if r.returncode != 0:
            raise RuntimeError('7z failed: ' + r.stderr.decode(errors='replace')[-200:])
        return os.path.getsize(arc)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('repo'); ap.add_argument('logs', nargs='+')
    ap.add_argument('--json', default=None); ap.add_argument('--tmp', default=None)
    a = ap.parse_args()
    tool = load_tool(a.repo)
    exe, version = sevenzip.program()
    jobs = [('gzip -6', lambda d: gz(d, 6)), ('gzip -9', lambda d: gz(d, 9)),
            ('bzip2 -9', lambda d: len(bz2.compress(d, 9))),
            ('xz -6', lambda d: len(lzma.compress(d, format=lzma.FORMAT_XZ, preset=6))),
            ('xz -9e', lambda d: len(lzma.compress(d, format=lzma.FORMAT_XZ, preset=9 | lzma.PRESET_EXTREME))),
            ('zstd -10', lambda d: zs(d, 10)), ('zstd -19', lambda d: zs(d, 19))]
    if exe:
        jobs += [('PPMd order 6', lambda d: ppmd(exe, d, 6, 192, a.tmp)),
                 ('PPMd order 16', lambda d: ppmd(exe, d, 16, 192, a.tmp))]
    else:
        print('no 7z program found: the PPMd rows are skipped (sudo apt install -y p7zip-full)')
    out = {'tool': tool.__version__, 'sevenzip': version, 'logs': {}}
    for path in a.logs:
        with open(path, 'rb') as f:
            raw = f.read()
        pay = payload_of(tool, path)
        n = len(raw)
        rows = []
        print('%s: %d bytes, payload %d bytes' % (os.path.basename(path), n, len(pay)))
        print('    %-14s %12s %8s   %12s %8s' % ('back-end', 'raw log (B)', 'bpc', 'payload (B)', 'bpc'))
        for name, fn in jobs:
            r, p = fn(raw), fn(pay)
            rows.append({'backend': name, 'raw_bytes': r, 'raw_bpc': round(8.0 * r / n, 4),
                         'payload_bytes': p, 'payload_bpc': round(8.0 * p / n, 4)})
            print('    %-14s %12d %8.3f   %12d %8.3f' % (name, r, 8.0 * r / n, p, 8.0 * p / n))
        out['logs'][os.path.basename(path)] = {'in_size': n, 'payload_size': len(pay), 'rows': rows}
        del raw, pay
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(out, f, indent=1)
        print('wrote', a.json)


if __name__ == '__main__':
    main()
