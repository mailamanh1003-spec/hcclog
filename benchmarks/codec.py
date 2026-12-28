#!/usr/bin/env python3
"""General-purpose compressors behind one command line: file to file, or (the earlier protocol) in memory.

usage: codec.py c <codec> <param> <input> <output>       compress a file
       codec.py d <codec> <param> <archive> <output>     restore it
       codec.py check <input> [--jobs a=b,c=d] [--tmp DIR] [--out FILE]    self-test, see below
       codec.py <codec> <param> <input>                  in-process measurement, see the end of this text

  gzip   <level 1-9>                 zlib with a gzip container (whatever zlib your Python links)
  bzip2  <level 1-9>                 libbz2
  xz     <preset 0-9 | 0e-9e>        liblzma, .xz container, "e" = extreme (xz -9e)
  zstd   <level 1-22>                libzstd through python-zstandard, one thread (zstd --ultra -22)
  zstd   <level>L<windowLog>         same + long-distance matching with a window of 2^windowLog bytes, e.g. 19L27
                                     (128 MiB) or 22L31 (2 GiB, the largest; zstd --ultra -22 --long=31)
  zstd   <level>T<n>                 same with n worker threads, e.g. 10T8; also <level>L<windowLog>T<n>. The
                                     bytes do not depend on n (they differ from those of the mode without worker)
  brotli <quality 0-11>              window 2^24 bytes, the largest of RFC 7932. The Python module accepts no larger
                                     one (its "large window" extension, 2^30, exists only in the C library and the
                                     brotli program)
  ppmd   <H|I>:<order>:<mem MiB>     PPMd var.H (the PPMd of 7-Zip's 7z format, order 2-64) or var.I, e.g. H:8:256
  copy   0                           no compression: what start-up, reading and writing cost by themselves

File to file (c, d). This is what bench.py measures: one process per compression and one per restoration. The
input is read and the output is written in pieces (PIECE bytes of text, IN_PIECE bytes of compressed data), so
the memory of the process is the compressor's own state plus a few pieces, whatever the size of the file.
Nothing is timed here and nothing is printed; the exit status is 0 on success. What is written:
  gzip, bzip2, xz   an ordinary .gz / .bz2 / .xz file; gzip -d, bzip2 -d and xz -d restore it. The .bz2 and .xz
                    files are, byte for byte, what "bzip2 -<level>" and "xz -<preset> -T1" write.
  zstd              one Zstandard frame without a checksum; zstd -d restores it (with --long=<windowLog> if the
                    window is larger than 2^27). The size of the input is declared before the first byte
                    (pledged source size), so the frame header and the window are those of a one-shot call. The
                    file is, byte for byte, what "zstd --no-check --single-thread -<level>" writes (with T<n>:
                    "zstd --no-check -T<n>").
  brotli            the bare Brotli stream (RFC 7932), the format of the brotli program. It marks its own end,
                    so no length is stored.
  ppmd              the length of the input as 8 bytes little-endian, then the raw PPMd stream. A var.H stream has
                    no end mark (7z keeps the length in its own header for the same reason).
  copy              the input, unchanged
Compared with ONE call of the same library on the whole file held in memory (the in-process mode below), the
bytes are the same for gzip, bzip2, xz and ppmd (ppmd: after the 8 bytes of the length), for brotli at quality 2
to 11 and for zstd with worker threads. In two cases the library decides from what one call hands it, and the
streamed file differs:
  brotli 0 and 1     the streamed file is larger when the log does not fit into one piece: for fp.log 1,685,577
                     against 1,677,708 bytes at quality 0 (0.47 %) and 1,580,786 against 1,577,168 at quality 1
                     (0.23 %)
  zstd, no workers   by 0.08 % of the size at most, in either direction, wherever we compared (DS-2: levels 1, 3,
                     10, 19, 22 and the long-window settings 19L27 and 22L31; fp.log: the same and ten more
                     levels; DS-3: thirteen levels from 1 to 19), with one exception: at levels 3 and 4 the
                     streamed file of the two larger logs is 0.88 % to 1.05 % larger (fp.log at level 3:
                     1,360,245 against 1,346,158 bytes)
"codec.py check" prints the two sizes side by side. The zstd program compresses in the same streaming way and
writes the bytes of the file mode, so the sizes reported are those a user of the program gets.

PPMd and pyppmd. pyppmd (1.3.1 and earlier) loses compressed bytes: its encoder writes into output blocks of 32,
64, 256, ... KiB, makes room for the next block only between two input bytes, and silently drops what one input
byte produces beyond the end of a block (a byte of text can produce several compressed bytes). The result is
then one byte short and cannot be decoded ("Corrupted input data"); how often this happens grows with the number
of blocks, so a large file fed in pieces of some MiB almost always failed, and a one-shot call fails now and then.
Here the encoder gets PPMD_PIECE (8 KiB) of text per call. A call then returns far less than the 32 KiB of its
first block (about 1 KiB for a web log, 8.3 KiB for random bytes), and nothing can be dropped while a block is
not full. Every call is checked: should one ever return 32 KiB or more, the compression stops with an error
instead of writing a stream that may be damaged. Memory stays bounded (the model plus a few pieces).

Self-test (check). For every job: compresses <input> file to file, restores it with "d" and compares the
SHA-256; lets the standard program (gzip, bzip2, xz, zstd) restore the archive, and where that program is known
to write the same bytes (bzip2, xz, zstd) compares its output with ours; compresses the whole file with one call
and reports the difference in size. Use a file of more than 100 MB to exercise every buffer. Prints a table,
writes JSON lines to --out, exits with 1 if anything but the one-shot size differs. Not a measurement of time.

In-process (no c, d or check). Reads the whole input into memory, compresses it in one call, then decompresses
it piece by piece and compares every piece with the input. Prints one JSON line:
  codec, param, in_size, out_size, ratio, comp_s, decomp_s, comp_peak_rss_MB, ok
comp_s / decomp_s are in-process times; they exclude file I/O, interpreter start-up and the comparison.
comp_peak_rss_MB is the peak resident memory (MiB) when compression
ends; it includes the input buffer and the compressed output, so subtract those to get the codec's own memory.
Decompression is streamed, so verifying needs no second full copy of the input in memory.
Kept so that the two protocols can be compared (bench.py --inprocess).
"""
import sys

PIECE = 1 << 22        # bytes of text read per call when compressing, and requested per call when restoring
IN_PIECE = 1 << 18     # bytes of compressed data read per call when restoring
PPMD_PIECE = 1 << 13   # bytes of text given to the PPMd encoder per call (see "PPMd and pyppmd" above)
PPMD_BLOCK = 1 << 15   # the first output block of one call of the pyppmd encoder


def _xz_preset(param):
    import lzma
    return (int(param[:-1]) | lzma.PRESET_EXTREME) if param.endswith('e') else int(param)


def _zstd_param(param):
    """<level>[L<windowLog>][T<threads>] -> (level, windowLog or 0, threads; 0 threads: no worker, the calling thread)"""
    head, _, threads = param.partition('T')
    lvl, _, wl = head.partition('L')
    return int(lvl), int(wl or 0), int(threads or 0)


def _zstd(param):
    """-> (compressor, decompressor)"""
    import zstandard as zstd
    lvl, wl, threads = _zstd_param(param)
    if wl:
        p = zstd.ZstdCompressionParameters.from_level(lvl, window_log=wl, enable_ldm=True, threads=threads)
        return zstd.ZstdCompressor(compression_params=p), zstd.ZstdDecompressor(max_window_size=1 << wl)
    return zstd.ZstdCompressor(level=lvl, threads=threads), zstd.ZstdDecompressor(max_window_size=1 << 31)


def _ppmd(param):
    """<H|I>:<order>:<mem MiB> -> (encoder class, decoder class, order, memory in bytes)"""
    import pyppmd
    var, order, mem = param.split(':')
    if var not in ('H', 'I'):
        raise ValueError('ppmd variant must be H or I, not %r' % var)
    enc, dec = (pyppmd.Ppmd7Encoder, pyppmd.Ppmd7Decoder) if var == 'H' else (pyppmd.Ppmd8Encoder, pyppmd.Ppmd8Decoder)
    return enc, dec, int(order), int(mem) << 20


def _ppmd_whole(out):
    """What one call of a pyppmd encoder returned -> the same, if no byte of it can have been dropped."""
    if len(out) >= PPMD_BLOCK:
        raise ValueError('pyppmd returned %d bytes for one call, which fills a block of its output buffer; it '
                         'drops bytes in that case, so this stream cannot be trusted' % len(out))
    return out


def _ppmd_feed(co):
    """-> feed(text) -> compressed bytes, for a pyppmd encoder that must not get much text in one call."""
    def feed(piece):
        mv = memoryview(piece)
        return b''.join([_ppmd_whole(co.encode(mv[i:i + PPMD_PIECE])) for i in range(0, len(mv), PPMD_PIECE)])
    return feed


# ---------------- file to file ----------------

def _pieces(f, n):
    return iter(lambda: f.read(n), b'')


def _copy(fi, fo):
    for piece in _pieces(fi, PIECE):
        fo.write(piece)


def _squeeze(fi, fo, feed, finish):
    """Compress fi into fo with a compressor that takes the text in pieces (feed) and is closed by finish()."""
    for piece in _pieces(fi, PIECE):
        fo.write(feed(piece))
    fo.write(finish())


def _expand(fi, fo, dec):
    """Restore fi into fo with a decompressor of the bz2 / lzma kind (needs_input, eof, a limit per call)."""
    while not dec.eof:
        chunk = b''
        if dec.needs_input:
            chunk = fi.read(IN_PIECE)
            if not chunk:
                raise ValueError('the compressed file ends early')
        fo.write(dec.decompress(chunk, PIECE))
    if dec.unused_data or fi.read(1):
        raise ValueError('data after the end of the compressed stream')


def compress_file(codec, param, fi, fo, size):
    """Compress the open file fi, which holds size bytes, into the open file fo."""
    if codec == 'gzip':
        import zlib
        co = zlib.compressobj(int(param), zlib.DEFLATED, 31)
        _squeeze(fi, fo, co.compress, co.flush)
    elif codec == 'bzip2':
        import bz2
        co = bz2.BZ2Compressor(int(param))
        _squeeze(fi, fo, co.compress, co.flush)
    elif codec == 'xz':
        import lzma
        co = lzma.LZMACompressor(format=lzma.FORMAT_XZ, preset=_xz_preset(param))
        _squeeze(fi, fo, co.compress, co.flush)
    elif codec == 'zstd':
        _zstd(param)[0].copy_stream(fi, fo, size=size, read_size=PIECE, write_size=PIECE)
    elif codec == 'brotli':
        # No size hint can be given through the Python module; the encoder takes the bytes of the first call
        # instead and only asks whether they reach 1 MiB. PIECE is larger, so it decides as a one-shot call does.
        import brotli
        co = brotli.Compressor(quality=int(param), lgwin=24)
        _squeeze(fi, fo, co.process, co.finish)
    elif codec == 'ppmd':
        import struct
        enc, _, order, mem = _ppmd(param)
        co = enc(order, mem)
        fo.write(struct.pack('<Q', size))
        _squeeze(fi, fo, _ppmd_feed(co), lambda: _ppmd_whole(co.flush()))
    elif codec == 'copy':
        _copy(fi, fo)
    else:
        raise ValueError('unknown codec ' + codec)


def restore_file(codec, param, fi, fo):
    """Restore the open archive fi, written by compress_file with the same codec and parameter, into fo."""
    if codec == 'gzip':
        import zlib
        do = zlib.decompressobj(31)
        for chunk in _pieces(fi, IN_PIECE):
            while chunk:
                fo.write(do.decompress(chunk, PIECE))
                chunk = do.unconsumed_tail
        fo.write(do.flush())
        if not do.eof:
            raise ValueError('the compressed file ends early')
        if do.unused_data:
            raise ValueError('data after the end of the compressed stream')
    elif codec == 'bzip2':
        import bz2
        _expand(fi, fo, bz2.BZ2Decompressor())
    elif codec == 'xz':
        import lzma
        _expand(fi, fo, lzma.LZMADecompressor(format=lzma.FORMAT_XZ))
    elif codec == 'zstd':
        _zstd(param)[1].copy_stream(fi, fo, read_size=IN_PIECE, write_size=PIECE)
    elif codec == 'brotli':
        import brotli
        do = brotli.Decompressor()
        # From Brotli 1.2 a call can be told how much to return at most; what is left is asked for with empty
        # input: first while the module still holds input (can_accept_more_data() is false), and at the end
        # while the decoder itself still holds output. Older modules return everything a chunk expands to in
        # one piece, which for a highly compressible file is much more than the chunk; the file is restored
        # all the same.
        limit = {'output_buffer_limit': PIECE} if hasattr(do, 'can_accept_more_data') else {}
        for chunk in _pieces(fi, IN_PIECE):
            fo.write(do.process(chunk, **limit))
            while limit and not do.can_accept_more_data():
                fo.write(do.process(b'', **limit))
        while not do.is_finished():
            part = do.process(b'', **limit)
            if not part:
                raise ValueError('the compressed file ends early')
            fo.write(part)
    elif codec == 'ppmd':
        import struct
        _, dec, order, mem = _ppmd(param)
        head = fi.read(8)
        if len(head) != 8:
            raise ValueError('the compressed file ends early')
        left = struct.unpack('<Q', head)[0]
        do = dec(order, mem)
        while left:
            chunk = fi.read(IN_PIECE) if do.needs_input else b''
            part = do.decode(chunk, min(PIECE, left))
            if not part and not chunk:
                raise ValueError('the compressed file ends early')
            fo.write(part)
            left -= len(part)
    elif codec == 'copy':
        _copy(fi, fo)
    else:
        raise ValueError('unknown codec ' + codec)


def file_mode(mode, codec, param, src, dst):
    import os
    try:
        with open(src, 'rb') as fi, open(dst, 'wb') as fo:
            if mode == 'c':
                compress_file(codec, param, fi, fo, os.fstat(fi.fileno()).st_size)
            else:
                restore_file(codec, param, fi, fo)
    except Exception as e:                       # every library has its own error class
        sys.stderr.write('codec.py: %s %s=%s: %s: %s\n' % ('compress' if mode == 'c' else 'restore', codec, param,
                                                           type(e).__name__, e))
        if isinstance(e, ImportError):           # zstandard, brotli and pyppmd are not part of Python
            sys.stderr.write('codec.py: %s needs the Python module "%s", which %s does not have. Install it '
                             '(pip install %s) or leave the %s= jobs out.\n' % (codec, e.name, sys.executable,
                                                                                 e.name, codec))
        if os.path.isfile(dst):
            os.remove(dst)
        return 1
    return 0


# ---------------- in-process ----------------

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
        import zlib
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
        import bz2
        lvl = int(param)
        return (lambda d: bz2.compress(d, lvl)), (lambda b, n: _feed(bz2.BZ2Decompressor().decompress, b))
    if codec == 'xz':
        import lzma
        preset = _xz_preset(param)
        return ((lambda d: lzma.compress(d, format=lzma.FORMAT_XZ, preset=preset)),
                (lambda b, n: _feed(lzma.LZMADecompressor(format=lzma.FORMAT_XZ).decompress, b)))
    if codec == 'zstd':
        cctx, dctx = _zstd(param)
        return cctx.compress, (lambda b, n: dctx.read_to_iter(b, read_size=IN_PIECE, write_size=PIECE))
    if codec == 'brotli':
        import brotli
        q = int(param)
        return (lambda d: brotli.compress(d, quality=q, lgwin=24)), (lambda b, n: _feed(brotli.Decompressor().process, b))
    if codec == 'ppmd':
        enc, dec, order, mem = _ppmd(param)

        def c(d):       # the raw stream; the uncompressed length is kept out of band, as 7z does. The text is
            co = enc(order, mem)                # handed over in small pieces for the reason given at the top.
            return _ppmd_feed(co)(d) + _ppmd_whole(co.flush())

        def dd(b, n):
            do = dec(order, mem)
            mv = memoryview(b); pos = 0; got = 0
            while got < n:
                chunk = mv[pos:pos + IN_PIECE] if do.needs_input else b''
                pos += len(chunk)
                part = do.decode(chunk, min(PIECE, n - got))
                if not part and not len(chunk):
                    break
                got += len(part)
                yield part
        return c, dd
    if codec == 'copy':
        return (lambda d: d), (lambda b, n: iter((b,)))
    raise SystemExit('unknown codec ' + codec)


def peak_rss_mb():
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(r / (1024 * 1024 if sys.platform == 'darwin' else 1024), 1)   # macOS: bytes, Linux: kB


def in_process(argv):
    import argparse, json, time
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('codec'); ap.add_argument('param'); ap.add_argument('input')
    a = ap.parse_args(argv)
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
    return 0


# ---------------- self-test ----------------

CHECK_JOBS = ('gzip=1,gzip=6,gzip=9,bzip2=1,bzip2=9,xz=0,xz=6,xz=9e,zstd=1,zstd=3,zstd=10,zstd=19,zstd=22,'
              'zstd=19L27,zstd=22L31,zstd=10T2,zstd=10T4,zstd=19T4,brotli=1,brotli=5,brotli=11,'
              'ppmd=H:6:16,ppmd=H:8:256,ppmd=H:16:1024,ppmd=H:32:1024,ppmd=I:8:256,copy=0')


def _program(codec, param):
    """-> (command of the standard program that restores an archive of this codec from standard input to standard
    output, command that compresses a file named after it into the bytes the file mode writes, on standard
    output); None where there is none. zstd must be given the file by name: it declares the size of the input in
    the frame header, as the file mode does, only if it knows it."""
    if codec == 'gzip':             # the gzip program has its own deflate; only its reading of our file is tested
        return ['gzip', '-dc'], None
    if codec == 'bzip2':
        return ['bzip2', '-dc'], ['bzip2', '-c', '-' + param]
    if codec == 'xz':
        return ['xz', '-dc'], ['xz', '-c', '-T1', '-' + param]
    if codec == 'zstd':
        lvl, wl, threads = _zstd_param(param)
        cmd = ['zstd', '-c', '-q', '--no-check', '--ultra', '-%d' % lvl] + (['--long=%d' % wl] if wl else [])
        return ['zstd', '-dc', '--long=31'], cmd + (['-T%d' % threads] if threads else ['--single-thread'])
    return None, None


def check(argv):
    import argparse, hashlib, json, os, shutil, subprocess, tempfile
    ap = argparse.ArgumentParser(description='codec.py check: see the text at the top of codec.py')
    ap.add_argument('input'); ap.add_argument('--jobs', default=CHECK_JOBS)
    ap.add_argument('--tmp', default=None, help='scratch directory on a real disk (default: beside the input)')
    ap.add_argument('--out', default=None, help='write one JSON line per job to this file')
    a = ap.parse_args(argv)
    src = os.path.abspath(a.input)
    tmp = tempfile.mkdtemp(prefix='codeccheck_', dir=a.tmp or os.path.dirname(src))

    def sha(path):
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for c in _pieces(f, PIECE):
                h.update(c)
        return h.hexdigest()

    def sha_of_output(cmd, stdin=None):
        """SHA-256 and length of what cmd writes to standard output (when it reads the file `stdin`, if given)."""
        with open(stdin or os.devnull, 'rb') as f:
            p = subprocess.Popen(cmd, stdin=f, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            h = hashlib.sha256(); n = 0
            for c in _pieces(p.stdout, PIECE):
                h.update(c); n += len(c)
            return (h.hexdigest(), n) if p.wait() == 0 else ('exit %d' % p.returncode, n)

    size = os.path.getsize(src); want = sha(src); bad = 0; rows = []
    with open(src, 'rb') as f:
        data = f.read()                              # for the one-shot calls
    print('%s: %d bytes' % (src, size))
    print('%-7s %-10s %13s %13s %9s  %-8s %-13s %s' % ('codec', 'param', 'file mode', 'one call', 'diff', 'restored',
                                                         'program reads', 'program writes the same'))
    try:
        for job in [j.strip() for j in a.jobs.split(',') if j.strip()]:
            codec, param = job.split('=', 1)
            arc = os.path.join(tmp, 'a.cmp'); rest = os.path.join(tmp, 'a.rest')
            r = {'input': os.path.basename(src), 'in_size': size, 'codec': codec, 'param': param}
            if file_mode('c', codec, param, src, arc):
                r['error'] = 'compress failed'
            else:
                r['file'] = os.path.getsize(arc)
                r['restored'] = file_mode('d', codec, param, arc, rest) == 0 and sha(rest) == want
                reader, writer = _program(codec, param)
                if reader and shutil.which(reader[0]):
                    r['program_reads'] = sha_of_output(reader, arc)[0] == want
                if writer and shutil.which(writer[0]):
                    r['program_writes_same'] = sha_of_output(writer + ['--', src]) == (sha(arc), r['file'])
                try:
                    r['one_call'] = len(get(codec, param)[0](data)) + (8 if codec == 'ppmd' else 0)
                except Exception as e:
                    r['one_call_error'] = '%s: %s' % (type(e).__name__, e)
            for p in (arc, rest):
                if os.path.isfile(p):
                    os.remove(p)
            ok = r.get('restored') and r.get('program_reads', True) and r.get('program_writes_same', True)
            bad += not ok
            rows.append(r)

            def tell(key):
                return {True: 'yes', False: 'NO', None: '-'}[r.get(key)]
            diff = r['file'] - r['one_call'] if 'file' in r and 'one_call' in r else None
            print('%-7s %-10s %13s %13s %9s  %-8s %-13s %s%s' % (
                codec, param, r.get('file', '-'), r.get('one_call', '-'), '-' if diff is None else '%+d' % diff,
                tell('restored'), tell('program_reads'), tell('program_writes_same'),
                '  ' + r['error'] if 'error' in r else ''), flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if a.out:
        with open(a.out, 'a') as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True) + '\n')
    print('codec.py check: %d job(s), %s' % (len(rows), 'all good' if not bad else '%d FAILED' % bad))
    return 1 if bad else 0


def main():
    if len(sys.argv) == 6 and sys.argv[1] in ('c', 'd'):
        return file_mode(*sys.argv[1:])
    if len(sys.argv) > 1 and sys.argv[1] == 'check':
        return check(sys.argv[2:])
    return in_process(sys.argv[1:])


if __name__ == '__main__':
    sys.exit(main())
