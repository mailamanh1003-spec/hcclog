#!/usr/bin/env python3
"""What an HCCLog archive consists of: every stored column compressed on its own (Zstandard level 10).

usage: composition.py HCCLOG_DIR OUT.json NAME=LOG [NAME=LOG ...]
       e.g.  python3 paper/composition.py . benchmarks/results/paper-2026-12/composition.json \\
                     ds2_apache=benchmarks/data/ds2_apache_logs.txt ds_fp=benchmarks/data/fp.log

For each log the payload of the default configuration is built as the tool builds it (one piece), and each of
its parts is serialized and compressed separately. The output gives the size of every part, the size of the
whole payload compressed in one call (the body of the real archive), and the shares of the groups of columns
that the article reports:

  host        client host (recency ranks and the host names)
  time        timestamp differences and time zones
  request     request line: method, URL, protocol, or the whole request where it is not of that form
  status      status code
  size        response size (prediction flags and the mispredicted values)
  referrer    prediction flags and the mispredicted values
  agent       user agent, likewise
  other       identity, user, the appended field, line endings, schema numbers, verbatim lines, header

The output also gives the "text of distinct values": the compressed size of the string lists inside the columns
(the dictionaries and the values that occur once, for URL, request, referrer, user agent, appended field and
host name). This text has to be stored once whatever the encoder of the column is; the rest of a column says
which value stands on which line.

Compressing the parts separately loses what the back-end gains across parts, so the parts add up to slightly
more than the real archive body (the output states both); the shares are relative to the sum of the parts.
A log is parsed in one piece and needs about half of its size as memory.
"""
import json, os, sys

sys.path.insert(0, sys.argv[1])
import zstandard as zstd
import hcclog as H

GROUPS = {'host': ('host',), 'time': ('ts', 'tz'), 'request': ('method', 'url', 'proto', 'req0'), 'status': ('status',),
          'size': ('size',), 'referrer': ('ref',), 'agent': ('ua',)}
C = zstd.ZstdCompressor(level=10)
z = lambda b: len(C.compress(bytes(b)))


def text_of_values(col):
    """Compressed size of the string lists inside one stored column (see FORMAT.md)."""
    kind = col[0]
    if kind == 'smart':
        return z(col[2]) + z(col[4])
    if kind == 'dict':
        return z(col[2])
    if kind == 'pred' and isinstance(col[2], tuple):      # user agent, referrer: the inner column holds the values
        return text_of_values(col[2])
    if kind == 'mtf':
        return z(col[3])
    return 0


def main():
    out = {'tool': H.__version__ if hasattr(H, '__version__') else None, 'backend': 'Zstandard level 10', 'logs': {}}
    for item in sys.argv[3:]:
        name, _, path = item.partition('=')
        opt = dict(H.DEFAULT_ENC)
        size = os.path.getsize(path)
        payload = H._build_payload(H._read_columns(path, opt, 0, size), opt)
        parts = {k: len(C.compress(H._dumps(v))) for k, v in payload.items()}
        whole = len(C.compress(H._dumps(payload)))
        total = sum(parts.values())
        groups = {g: sum(parts.get(k, 0) for k in keys) for g, keys in GROUPS.items()}
        groups['other'] = total - sum(groups.values())
        text = {k: text_of_values(payload[k]) for k in ('url', 'req0', 'extra', 'ua', 'ref', 'host')}
        out['logs'][name] = {'input': os.path.basename(path), 'in_size': size, 'body': whole, 'sum_of_parts': total,
                             'parts': parts, 'groups': groups,
                             'share_pct': {g: round(100.0 * v / total, 2) for g, v in groups.items()},
                             'distinct_text': text, 'distinct_text_share_pct': round(100.0 * sum(text.values()) / total, 2)}
        print('%s: archive body %d bytes; parts compressed separately %d bytes (%+.1f%%)'
              % (name, whole, total, 100.0 * (total - whole) / whole))
        for g, v in sorted(groups.items(), key=lambda kv: -kv[1]):
            print('   %-9s %11d  %5.1f%%' % (g, v, 100.0 * v / total))
        print('   text of distinct values: %d bytes = %.1f%% of the parts' % (sum(text.values()), 100.0 * sum(text.values()) / total))
        del payload
    with open(sys.argv[2], 'w') as f:
        json.dump(out, f, indent=1, sort_keys=True)
        f.write('\n')


if __name__ == '__main__':
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    main()
