#!/usr/bin/env python3
"""The HCCLog transform in front of other general-purpose compressors.

usage: payload_backends.py <directory containing hcclog.py> <log> [<log> ...] [--json FILE] [--tmp DIR]
                           [--backends NAME,NAME,...] [--payload-only]

HCCLog itself offers two back-ends, Zstandard and xz. Earlier field-wise transforms for web logs were
published with gzip, bzip2, LZMA and PPMd behind them, so to compare the transforms themselves this script
takes the payload HCCLog builds for a log (the serialized columns of one member holding the whole file, exactly
the bytes the tool hands to its back-end; default encoders) and compresses it with each of:

  gzip -6, gzip -9        zlib, gzip container
  bzip2 -9                900 kB blocks
  xz -6, xz -9e           liblzma, .xz container (LZMA2)
  zstd -10, zstd -19      libzstd; -10 is what the tool does by default
  PPMd order 6 and 16     the 7-Zip program (found as in sevenzip.py), 192 MB of model memory, .7z container
  zpaq                    the zpaq program (found as in zpaqcli.py), job 5:f10 of zpaqcli.py, one thread; only if it is
                          named in --backends, because it needs seconds per megabyte

--backends takes the names, or beginnings of names, of the compressors to run; without it all but zpaq are run.
Unless --payload-only is given, the same compressors are also run on the raw log, which shows how close they are to the
programs and versions used in the earlier papers. Sizes are reported in bytes and in bits per character of the ORIGINAL log
(8 * compressed bytes / log bytes), the unit of those papers. Sizes include each format's container. The processor time of
each compressor, in seconds, is written to the JSON file only; the time of the transform itself is not part of it.

The gzip, bzip2, PPMd and zpaq rows are not modes of the released tool: nothing restores such a file. They only
answer "how well does this back-end compress the transformed data". The zstd -10 row differs from the size
of the real archive by the 13 bytes of the member header and by the frame checksum.
"""
import argparse, bz2, importlib.util, json, lzma, os, resource, shutil, subprocess, sys, tempfile, zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sevenzip  # noqa: E402
import zpaqcli  # noqa: E402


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


def cpu():
    """Processor time used so far by this process and by the programs that it ran."""
    return sum(r.ru_utime + r.ru_stime for r in map(resource.getrusage, (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)))


def gz(data, level):
    c = zlib.compressobj(level, zlib.DEFLATED, 31)
    return len(c.compress(data)) + len(c.flush())


def zs(data, level):
    import zstandard
    return len(zstandard.ZstdCompressor(level=level).compress(data))


def archived(command, data, suffix, tmp):
    """Size of the archive that a program writes for a file holding `data`; command(file, archive) -> its command line."""
    d = tempfile.mkdtemp(prefix='payload_', dir=tmp)
    try:
        src = os.path.join(d, 'data.bin'); arc = os.path.join(d, 'a' + suffix)
        with open(src, 'wb') as f:
            f.write(data)
        cmd = command(src, arc)
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode != 0:
            raise RuntimeError('%s failed: %s' % (os.path.basename(cmd[0]), r.stderr.decode(errors='replace')[-200:]))
        return os.path.getsize(arc)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def ppmd(exe, data, order, mem_mb, tmp):
    """PPMd (variant H) of the given order, in a .7z archive."""
    return archived(lambda src, arc: [exe, 'a', '-t7z', '-m0=PPMd:o=%d:mem=%dm' % (order, mem_mb), '-mmt=1', '-bd', '-y', arc, src],
                    data, '.7z', tmp)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('repo'); ap.add_argument('logs', nargs='+')
    ap.add_argument('--json', default=None); ap.add_argument('--tmp', default=None)
    ap.add_argument('--backends', default=None); ap.add_argument('--payload-only', action='store_true')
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
    if a.backends:
        wanted = [x.strip() for x in a.backends.split(',') if x.strip()]
        jobs = [j for j in jobs if any(j[0].startswith(x) for x in wanted)]
        if 'zpaq' in wanted:
            zp = zpaqcli.program()[0] or sys.exit('no zpaq program found - build it with:  bash download_datasets.sh zpaq')
            jobs.append(('zpaq 5:f10', lambda d: archived(lambda src, arc: zpaqcli.command(zp, '5:f10', src, arc), d, '.zpaq', a.tmp)))
    out = {'tool': tool.__version__, 'logs': {}}
    if any(j[0].startswith('PPMd') for j in jobs):
        out['sevenzip'] = version
    if any(j[0].startswith('zpaq') for j in jobs):
        out['zpaq'] = zpaqcli.program()[1]
    for path in a.logs:
        n = os.path.getsize(path); raw = None
        if not a.payload_only:
            with open(path, 'rb') as f:
                raw = f.read()
        pay = payload_of(tool, path)
        rows = []
        print('%s: %d bytes, payload %d bytes' % (os.path.basename(path), n, len(pay)))
        print('    %-14s %12s %8s   %12s %8s' % ('back-end', 'raw log (B)', 'bpc', 'payload (B)', 'bpc'))
        for name, fn in jobs:
            row = {'backend': name}
            for what, data in (('raw', raw), ('payload', pay)):
                if data is not None:
                    t = cpu(); z = fn(data)
                    row[what + '_bytes'] = z; row[what + '_bpc'] = round(8.0 * z / n, 4); row[what + '_cpu_s'] = round(cpu() - t, 3)
            rows.append(row)
            print('    %-14s %12s %8s   %12d %8.3f' % ((name,) + (('-', '-') if raw is None else (row['raw_bytes'], '%.3f' % (8.0 * row['raw_bytes'] / n)))
                                                       + (row['payload_bytes'], 8.0 * row['payload_bytes'] / n)), flush=True)
        out['logs'][os.path.basename(path)] = {'in_size': n, 'payload_size': len(pay), 'rows': rows}
        del raw, pay
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(out, f, indent=1)
        print('wrote', a.json)


if __name__ == '__main__':
    main()
