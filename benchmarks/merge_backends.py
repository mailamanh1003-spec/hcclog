#!/usr/bin/env python3
"""merge_probe.py with another back-end: do its results depend on Zstandard at level 10?

usage: merge_backends.py <back-end>:<level> <directory containing hcclog.py> <log> [<log> ...] [--json FILE] [--bytes N]

<back-end>:<level> is xz:<preset>, the other back-end that HCCLog offers, or zstd:<level>. The variants, the self-check and
the other options are those of merge_probe.py; only the compressor of the serialized payload is replaced. An xz payload is
compressed as `hcclog.py --backend xz --level <preset>` compresses a member.
"""
import json, lzma, os, sys, types

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_probe


def main():
    if len(sys.argv) < 4 or sys.argv[1].partition(':')[0] not in ('xz', 'zstd') or not sys.argv[1].partition(':')[2].isdigit():
        sys.exit(__doc__.strip())
    name, _, level = sys.argv.pop(1).partition(':')
    if name == 'xz':
        class Compressor:
            def __init__(self, level, write_checksum):
                pass

            def compress(self, data):
                return lzma.compress(data, preset=int(level))
        merge_probe.zstd = types.SimpleNamespace(ZstdCompressor=Compressor)
    else:
        sys.argv += ['--level', level]
    merge_probe.main()
    if '--json' in sys.argv:
        path = sys.argv[sys.argv.index('--json') + 1]
        with open(path, encoding='utf-8') as f:
            out = json.load(f)
        del out['zstd_level']
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(dict(backend=name, level=int(level), **out), f, indent=1)


if __name__ == '__main__':
    main()
