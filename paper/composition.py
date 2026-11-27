#!/usr/bin/env python3
"""What an HCCLog 3.0 archive consists of: every stored column compressed on its own (zstd level 10).

usage: composition.py <directory holding hcclog.py> <log file> [<log file> ...]
       e.g.  python3 paper/composition.py . benchmarks/data/ds2_apache_logs.txt > paper/composition.txt

Prints, per log, the share of each column and the share of the "text of distinct values": the dictionaries
and once-only values of the URL / request / referrer / user-agent / extra columns and the host dictionary.
That text has to be stored once whatever the column encoder is. The parts are compressed separately, so the
shares are approximate (their sum differs from the real archive body by a few per cent at most).
"""
import os, sys
sys.path.insert(0, sys.argv[1])
import zstandard as zstd
import hcclog as H

C = zstd.ZstdCompressor(level=10)
z = lambda b: len(C.compress(bytes(b)))


def text_of_values(col):
    """compressed size of the string lists inside one stored column (see FORMAT.md)"""
    kind = col[0]
    if kind == 'smart':
        return z(col[2]) + z(col[4])
    if kind == 'dict':
        return z(col[2])
    if kind == 'pred' and isinstance(col[2], tuple):      # ua / ref: the inner column holds the values
        return text_of_values(col[2])
    if kind == 'mtf':
        return z(col[3])
    return 0


def main(path):
    opt = dict(H.DEFAULT_ENC)
    payload = H._build_payload(H._read_columns(path, opt, 0, os.path.getsize(path)), opt)
    whole = z(H._dumps(payload))
    parts = {k: z(H._dumps(v)) for k, v in payload.items()}
    total = sum(parts.values())
    text = {k: text_of_values(payload[k]) for k in ('url', 'req0', 'extra', 'ua', 'ref', 'host')}
    print('%s: archive body %d bytes; columns compressed separately %d bytes' % (os.path.basename(path), whole, total))
    for k, v in sorted(parts.items(), key=lambda kv: -kv[1])[:8]:
        print('   %-8s %9d  %5.1f%%' % (k, v, 100.0 * v / total))
    print('   text of distinct values: %d bytes = %.1f%% of the archive body  %s'
          % (sum(text.values()), 100.0 * sum(text.values()) / whole, text))


for p in sys.argv[2:]:
    main(p)
