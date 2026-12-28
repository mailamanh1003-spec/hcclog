#!/usr/bin/env python3
"""What the verbatim path costs: HCCLog on logs in a format that its parser does not know.

usage: verbatim_probe.py <hcclog.py> <out.json> <name>=<log>[:<max bytes>] [<name>=<log>[:<max bytes>] ...] [--tmp DIR]
       e.g.  verbatim_probe.py ../hcclog.py results/verbatim.json ds2_apache=data/ds2_apache_logs.txt \\
                               ds3_nasa_aug95=data/ds3_nasa_aug95.log:40000000 ds_fp=data/fp.log

A line that matches none of the three schemas is stored verbatim, so a log in another dialect is restored exactly
but is compressed by the back-end only. To measure this, every line of a real log is given a virtual-host field
in front ("www.example.org:80 " + line: the "vhost_combined" format of the Apache HTTP Server), which makes
every line unparsable while leaving its content realistic. Two variants are built from each input:

  all     every line carries the prefix        -> no line is parsed
  half    every second line carries the prefix -> half of the lines are parsed, the others are verbatim

For each variant the script records the size of the HCCLog archive (default settings, written by the command
line with --verify, so the archive is known to restore the variant byte for byte) and the size of what the
back-end alone makes of the same file (Zstandard level 10 with a checksum, one call, as HCCLog itself uses it).
With ":<max bytes>" only the beginning of the log is used, cut at a line end. Sizes only: nothing is timed.
"""
import argparse, hashlib, json, os, re, subprocess, sys, tempfile

import zstandard as zstd

PREFIX = b'www.example.org:80 '
STAT = re.compile(r'lines=(\d+) parsed=(\d+) fallback=(\d+)')


def variants(raw):
    lines = raw.split(b'\n')
    tail = lines.pop()                       # b'' if the file ends with a line feed
    eol = [l + b'\n' for l in lines] + ([tail] if tail else [])
    yield 'all', b''.join(PREFIX + l for l in eol)
    yield 'half', b''.join(PREFIX + l if i % 2 else l for i, l in enumerate(eol))


def hcclog(tool, data, tmp):
    src = os.path.join(tmp, 'in.log'); arc = os.path.join(tmp, 'a.hcc')
    with open(src, 'wb') as f:
        f.write(data)
    r = subprocess.run([sys.executable, '-B', tool, 'compress', src, arc, '--verify'], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit('hcclog failed: ' + r.stderr[-400:])
    m = STAT.search(r.stderr)
    size = os.path.getsize(arc)
    os.remove(src); os.remove(arc)
    return size, int(m.group(1)), int(m.group(2)), int(m.group(3))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tool'); ap.add_argument('out'); ap.add_argument('logs', nargs='+'); ap.add_argument('--tmp', default=None)
    a = ap.parse_args()
    version = subprocess.run([sys.executable, '-B', a.tool, '--version'], capture_output=True, text=True).stdout.strip()
    out = {'meta': {'tool': version, 'zstandard': zstd.__version__, 'libzstd': '.'.join(map(str, zstd.ZSTD_VERSION)),
                    'prefix': PREFIX.decode(), 'backend': 'Zstandard level 10, checksum, one call'}, 'logs': {}}
    with tempfile.TemporaryDirectory(dir=a.tmp) as tmp:
        for item in a.logs:
            name, _, spec = item.partition('=')
            path, _, limit = spec.partition(':')
            with open(path, 'rb') as f:
                raw = f.read()
            sha = hashlib.sha256(raw).hexdigest()
            if limit:
                raw = raw[:raw.rfind(b'\n', 0, int(limit)) + 1]
            entry = {'input': os.path.basename(path), 'sha256': sha, 'bytes_used': len(raw), 'variants': {}}
            for kind, data in variants(raw):
                alone = len(zstd.ZstdCompressor(level=10, write_checksum=True).compress(data))
                size, n, parsed, verbatim = hcclog(a.tool, data, tmp)
                entry['variants'][kind] = {'bytes': len(data), 'lines': n, 'parsed': parsed, 'verbatim': verbatim,
                                           'hcclog': size, 'backend_alone': alone,
                                           'hcclog_vs_backend_pct': round(100.0 * (size - alone) / alone, 3)}
                print('%-16s %-4s %11d B  %8d lines, %8d parsed   back-end alone %9d B   HCCLog %9d B  %+7.2f%%'
                      % (name, kind, len(data), n, parsed, alone, size, 100.0 * (size - alone) / alone))
            out['logs'][name] = entry
    with open(a.out, 'w') as f:
        json.dump(out, f, indent=1, sort_keys=True)
        f.write('\n')
    print('wrote', a.out)


if __name__ == '__main__':
    main()
