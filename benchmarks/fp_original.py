#!/usr/bin/env python3
"""The original file FP.LOG of the Maximum Compression benchmark against the copy that is measured.

FP is measured in the copy of the Cowic repository (download_datasets.sh fp), because everybody can fetch it.
This script compares the copy with the file that the benchmark distributed, and compresses both.

usage: fp_original.py <FP.LOG of the benchmark> data/fp.log --out <results directory>/fp_original.json

The original is in log-test.rar, https://www.maximumcompression.com/data/files/log-test.rar; the site is offline,
the Internet Archive has a capture of 2022-03-08.
"""
import argparse, hashlib, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = (('default', []), ('xz preset 6', ['--backend', 'xz', '--level', '6']))
SOURCES = ('log-test.rar, Internet Archive capture 20220308085907 of '
           'https://www.maximumcompression.com/data/files/log-test.rar',
           'https://github.com/linhao1990/cowic, dataset/fp.log')


def describe(data, source):
    return {'source': source, 'bytes': len(data), 'lines': data.count(b'\n') + (not data.endswith(b'\n')),
            'sha256': hashlib.sha256(data).hexdigest()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('original')
    ap.add_argument('copy')
    ap.add_argument('--new', default=os.path.join(HERE, '..', 'hcclog.py'), help='the hcclog.py to run')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    texts = []
    for path in (a.original, a.copy):
        with open(path, 'rb') as f:
            texts.append(f.read())
    x, y = texts
    if len(x) != len(y):
        sys.exit('the files have different sizes (%d and %d bytes); this comparison is byte by byte' % (len(x), len(y)))
    where = [i for i in range(len(x)) if x[i] != y[i]]
    high = [i for i in range(len(x)) if x[i] >= 128]
    if where == high and all(y[i] == 0x3F for i in where):
        difference = 'every byte of 128 or more in the original is a question mark (0x3F) in the copy'
    else:
        difference = 'see differing_bytes'
    sizes = {}; exact = True
    tool = [sys.executable, os.path.abspath(a.new)]
    with tempfile.TemporaryDirectory() as tmp:
        arc = os.path.join(tmp, 'a.hcc'); back = os.path.join(tmp, 'restored')
        for name, opts in SETTINGS:
            sizes[name] = {}
            for which, path, data in (('original', a.original, x), ('copy', a.copy, y)):
                subprocess.run(tool + ['compress', path, arc] + opts, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                subprocess.run(tool + ['decompress', arc, back], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                sizes[name][which] = os.path.getsize(arc)
                with open(back, 'rb') as f:
                    exact = exact and f.read() == data
    version = subprocess.run(tool + ['--version'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = {'what': 'FP.LOG as distributed by the Maximum Compression benchmark against the copy that was measured '
                   '(dataset/fp.log of the Cowic repository)',
           'original': describe(x, SOURCES[0]), 'copy': describe(y, SOURCES[1]),
           'differing_bytes': len(where), 'differing_lines': len({x.count(b'\n', 0, i) for i in where}),
           'difference': difference, 'hcclog': version.stdout.decode().strip().split()[-1] if version.stdout.strip() else None,
           'archive_bytes': sizes, 'restored_exactly': exact}
    with open(a.out + '.tmp', 'w') as f:
        json.dump(out, f, indent=1)
        f.write('\n')
    os.replace(a.out + '.tmp', a.out)
    print('%d bytes in %d lines differ; archives %s; restored exactly: %s' % (
        out['differing_bytes'], out['differing_lines'], sizes, exact))
    return 0 if exact else 1


if __name__ == '__main__':
    sys.exit(main())
