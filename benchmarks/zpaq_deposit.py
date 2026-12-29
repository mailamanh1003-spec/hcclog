#!/usr/bin/env python3
"""What zpaq makes of DS-5, read from the archive in which DS-5 is published; nothing is compressed or decompressed.

usage: zpaq_deposit.py sis-log.zpaq ds5_sis_jul18.log [--json OUT.json] [--every N]

The deposit from which DS-5 comes (doi.org/10.5281/zenodo.3241445, download_datasets.sh) is one zpaq archive of seven monthly
files. A journaling archive of zpaq 7 consists of one c block, which holds the total size of the data blocks; the data blocks
(d); one h block per data block, with its compressed size and the SHA-1 and the length of every fragment in it; and the i
blocks, the index that says which fragments make up which file. The h blocks tell which data blocks hold a file: those whose
fragments have the hashes of its pieces. If these blocks hold nothing else, what the file takes in the archive is known:

  its data blocks + their h blocks + its share of the index, by the number of fragments + the c block

This is the size of an archive of that file alone, up to a few bytes for the name of the file. The script checks the hashes of
every N-th fragment (default 1: all of them, which reads the whole log) and that the blocks hold the log and nothing else, and
it prints the context model that is written in the header of each block, from which the method and the block size are known:
"zpaq a -m5" writes the same 25 components for a block of 64 MiB."""
import argparse, collections, hashlib, json, os, re, struct

TAG = bytes.fromhex('376b5374a03183d38cb228b0d3') + b'zPQ'          # begins every block of a zpaq archive
NAMES = {1: 'CONST', 2: 'CM', 3: 'ICM', 4: 'MATCH', 5: 'AVG', 6: 'MIX2', 7: 'MIX', 8: 'ISSE', 9: 'SSE'}
SIZES = {1: 2, 2: 3, 3: 2, 4: 3, 5: 4, 6: 6, 7: 6, 8: 3, 9: 5}      # bytes of a component in the header


def header(f, at):
    """-> (kind: c, d, h or i; components of the model; offset of the coded bytes) of the block at an offset"""
    f.seek(at); b = f.read(8192)
    if not b.startswith(TAG):
        raise SystemExit('no block at offset %d' % at)
    h = len(TAG); hsize = b[h + 2] | b[h + 3] << 8; c = h + 9; model = []
    for _ in range(b[h + 8]):
        model.append('%s(%s)' % (NAMES[b[c]], ','.join(map(str, b[c + 1:c + SIZES[b[c]]])))); c += SIZES[b[c]]
    p = h + 4 + hsize; e1 = b.index(b'\0', p + 1); e2 = b.index(b'\0', e1 + 1)      # name and comment of the segment
    return re.match(r'jDC\d{14}([cdhi])\d{10}$', b[p + 1:e1].decode()).group(1), model, at + e2 + 2


def stored(f, q):
    """-> (content of a block that is stored without a model, offset of the next block)"""
    out = []
    while True:
        f.seek(q); n = struct.unpack('>I', f.read(4))[0]; q += 4
        if n == 0:
            break
        out.append(f.read(n)); q += n
    f.seek(q); q += 21 if f.read(1) == b'\xfd' else 1               # with or without a checksum
    d = b''.join(out)
    if d[0] != 0:
        raise SystemExit('unexpected content in a stored block')
    return d[1:], q + 1


def fragments(d):
    """[(SHA-1, length)] from the content of an h block"""
    return [(d[i:i + 20], struct.unpack('<i', d[i + 20:i + 24])[0]) for i in range(4, len(d), 24)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('archive'); ap.add_argument('log'); ap.add_argument('--json'); ap.add_argument('--every', type=int, default=1)
    a = ap.parse_args()
    size = os.path.getsize(a.archive); n_log = os.path.getsize(a.log)
    f = open(a.archive, 'rb'); g = open(a.log, 'rb')
    d, first = stored(f, header(f, 0)[2])                           # the c block; the data blocks begin behind it
    data = struct.unpack('<q', d)[0]
    Block = collections.namedtuple('Block', 'data table fragments bytes first at start')
    blocks = []; at = first + data; start = first
    while at < size and header(f, at)[0] == 'h':
        d, nxt = stored(f, header(f, at)[2]); fr = fragments(d); n = struct.unpack('<I', d[:4])[0]
        blocks.append(Block(n, nxt - at, len(fr), sum(u for _, u in fr), fr[0], at, start)); at = nxt; start += n
    index = size - at; total = sum(b.fragments for b in blocks)

    def holds(i):                                                   # does block i begin with the first bytes of the log?
        g.seek(0)
        return hashlib.sha1(g.read(blocks[i].first[1])).digest() == blocks[i].first[0]
    lo = next((i for i in range(len(blocks)) if holds(i)), None)
    if lo is None:
        raise SystemExit('no data block begins with the first bytes of the log')
    pos = n = tried = same = 0; hi = lo; g.seek(0)
    while pos < n_log and hi < len(blocks):
        for sha, u in fragments(stored(f, header(f, blocks[hi].at)[2])[0]):
            if n % a.every == 0:
                g.seek(pos); same += hashlib.sha1(g.read(u)).digest() == sha; tried += 1
            n += 1; pos += u
        hi += 1
    if pos != n_log or same != tried:
        raise SystemExit('the blocks %d to %d do not hold the log and nothing else' % (lo + 1, hi))
    mine = blocks[lo:hi]; models = collections.Counter(' '.join(header(f, b.start)[1]) for b in mine)
    r = {'archive': os.path.basename(a.archive), 'archive_bytes': size, 'archive_blocks': len(blocks), 'archive_fragments': total,
         'files_bytes': sum(b.bytes for b in blocks), 'log': os.path.basename(a.log), 'in_size': n_log,
         'blocks': [lo + 1, hi], 'fragments': n, 'fragments_compared': tried, 'fragments_equal': same,
         'largest_block': max(b.bytes for b in mine), 'models': [{'blocks': k, 'components': len(m.split()), 'model': m} for m, k in models.most_common()],
         'data_blocks': sum(b.data for b in mine), 'fragment_tables': sum(b.table for b in mine),
         'share_of_index': round(index * n / total), 'c_block': first}
    r['size'] = r['data_blocks'] + r['fragment_tables'] + r['share_of_index'] + r['c_block']; r['ratio'] = round(n_log / r['size'], 3)
    print(json.dumps(r, indent=1))
    if a.json:
        with open(a.json, 'w') as o:
            json.dump(r, o, indent=1); o.write('\n')


if __name__ == '__main__':
    main()
