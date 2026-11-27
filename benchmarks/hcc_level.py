#!/usr/bin/env python3
"""Run the unmodified hcclog.compress_file with a different zstd back-end level.

usage: hcc_level.py <hcclog.py> <level> <input> <output.hcc>

hcclog.py v2.0.1 hard-codes level 10. This wrapper swaps the compressor factory at import time, so the
parsing and column encoding are exactly the released code; only the final zstd level changes. The archive
is a normal .hcc file and decompresses with the released `hcclog.py decompress`.
"""
import sys, importlib.util
import zstandard

if len(sys.argv) != 5:
    raise SystemExit(__doc__)
spec = importlib.util.spec_from_file_location('hcclog_ref', sys.argv[1])
H = importlib.util.module_from_spec(spec); spec.loader.exec_module(H)
LEVEL = int(sys.argv[2])


class _Z:
    ZstdDecompressor = zstandard.ZstdDecompressor

    @staticmethod
    def ZstdCompressor(level=10):
        return zstandard.ZstdCompressor(level=LEVEL)


H.zstd = _Z
H.compress_file(sys.argv[3], sys.argv[4])
