#!/usr/bin/env python3
"""Single-threaded, in-process driver for general-purpose compressors.

usage: codec.py <codec> <param> <input>

  gzip   <level 1-9>                 zlib with a gzip container (whatever zlib your Python links)
  bzip2  <level 1-9>
  xz     <preset 0-9 | 0e-9e>        liblzma, .xz container, "e" = extreme
  zstd   <level 1-22>                libzstd through python-zstandard
  zstd   <level>L<windowLog>         same + long-distance matching, e.g. 19L27 (128 MB window), 19L31
  brotli <quality 0-11>              window 2^24
  ppmd   <H|I>:<order>:<mem MiB>     PPMd var.H (the PPMd of 7-Zip's 7z format) or var.I, e.g. H:8:256

Reads the whole input into memory, compresses it in one call, then decompresses it piece by piece and
compares every piece with the input. Prints one JSON line:
  codec, param, in_size, out_size, ratio, comp_s, decomp_s, comp_peak_rss_MB, ok
comp_s / decomp_s are in-process times; they exclude file I/O, interpreter start-up and the comparison.
comp_peak_rss_MB is the peak resident memory (MiB) when compression
ends; it includes the input buffer and the compressed output, so subtract those to get the codec's own memory.
Decompression is streamed, so verifying needs no second full copy of the input in memory.
"""
import argparse, sys, time, json, zlib, bz2, lzma, resource

IN_PIECE = 1 << 18     # compressed bytes fed per call when streaming decompression
OUT_PIECE = 1 << 22    # decompressed bytes requested per call where the API takes a size


def _feed(dec, blob):
    """Drive a decompressor object that returns output for every chunk of input it is given."""
    mv = memoryview(blob)
    for i in range(0, len(mv), IN_PIECE):
        o = dec(mv[i:i + IN_PIECE])
        if o:
            yield o


def get(codec, param):
    """Return (compress(data) -> bytes, decompress(blob, n) -> iterator over decompressed pieces)."""
    if codec == 'gzip':
        lvl = int(param)

        def c(d):
            co = zlib.compressobj(lvl, zlib.DEFLATED, 31)
            return co.compress(d) + co.flush()

        def dd(b, n):
            do = zlib.decompressobj(31)
            yield from _feed(do.decompress, b)
            o = do.flush()
            if o:
                yield o
        return c, dd
    if codec == 'bzip2':
        lvl = int(param)
        return (lambda d: bz2.compress(d, lvl)), (lambda b, n: _feed(bz2.BZ2Decompressor().decompress, b))
    if codec == 'xz':
        preset = (int(param[:-1]) | lzma.PRESET_EXTREME) if param.endswith('e') else int(param)
        return ((lambda d: lzma.compress(d, format=lzma.FORMAT_XZ, preset=preset)),
                (lambda b, n: _feed(lzma.LZMADecompressor(format=lzma.FORMAT_XZ).decompress, b)))
    if codec == 'zstd':
        import zstandard as zstd
        if 'L' in param:
            lvl, wl = param.split('L'); lvl = int(lvl); wl = int(wl)
            p = zstd.ZstdCompressionParameters.from_level(lvl, window_log=wl, enable_ldm=True, threads=0)
            cctx = zstd.ZstdCompressor(compression_params=p)
            dctx = zstd.ZstdDecompressor(max_window_size=1 << wl)
        else:
            cctx = zstd.ZstdCompressor(level=int(param), threads=0)
            dctx = zstd.ZstdDecompressor(max_window_size=1 << 31)
        return cctx.compress, (lambda b, n: dctx.read_to_iter(b, read_size=IN_PIECE, write_size=OUT_PIECE))
    if codec == 'brotli':
        import brotli
        q = int(param)
        return (lambda d: brotli.compress(d, quality=q, lgwin=24)), (lambda b, n: _feed(brotli.Decompressor().process, b))
    if codec == 'ppmd':
        import pyppmd
        var, order, mem = param.split(':'); order = int(order); mem = int(mem) << 20
        if var == 'H':   # raw PPMd7 stream; the uncompressed length is kept out of band, as 7z does
            def c(d):
                enc = pyppmd.Ppmd7Encoder(order, mem)
                return enc.encode(d) + enc.flush()

            def dd(b, n):
                dec = pyppmd.Ppmd7Decoder(order, mem)
                got = 0; first = True
                while got < n:
                    part = dec.decode(b if first else b'', min(OUT_PIECE, n - got)); first = False
                    if not part:
                        break
                    got += len(part)
                    yield part
            return c, dd

        def c(d):
            return pyppmd.compress(d, max_order=order, mem_size=mem, variant=var)

        def dd(b, n):   # var.I: one-shot API only
            yield pyppmd.decompress(b, max_order=order, mem_size=mem, variant=var)
        return c, dd
    raise SystemExit('unknown codec ' + codec)


def peak_rss_mb():
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(r / (1024 * 1024 if sys.platform == 'darwin' else 1024), 1)   # macOS: bytes, Linux: kB


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('codec'); ap.add_argument('param'); ap.add_argument('input')
    a = ap.parse_args()
    with open(a.input, 'rb') as f:
        data = f.read()
    c, d = get(a.codec, a.param)
    t0 = time.perf_counter(); out = c(data); comp_s = time.perf_counter() - t0
    rss = peak_rss_mb()
    # streamed decompression; only the decompressor calls are timed, the comparison is not
    pieces = d(out, len(data)); pos = 0; ok = True; decomp_s = 0.0
    while True:
        t = time.perf_counter()
        piece = next(pieces, None)
        decomp_s += time.perf_counter() - t
        if piece is None:
            break
        if data[pos:pos + len(piece)] != piece:
            ok = False
            break
        pos += len(piece)
    ok = ok and pos == len(data)
    e = {'codec': a.codec, 'param': a.param, 'in_size': len(data), 'out_size': len(out),
         'ratio': round(len(data) / len(out), 3), 'comp_s': round(comp_s, 3),
         'decomp_s': round(decomp_s, 3), 'comp_peak_rss_MB': rss, 'ok': ok}
    print(json.dumps(e), flush=True)


if __name__ == '__main__':
    main()
