#!/usr/bin/env python3
"""Compare the compressed sizes in result files with those of the article's campaign.

usage: check_sizes.py [--brief] results/*.jsonl      compare; --brief prints only what differs and the summary
       check_sizes.py --make results/*.jsonl         print VERSIONS, SHA256 and EXPECT below, rebuilt from these files

A compressed size does not depend on the machine: the same input, the same version of the compressor and the
same setting give the same bytes. EXPECT holds the size of every configuration that the campaign of December
2026 measured (results/paper-2026-12; written by --make from its sweep files), VERSIONS the versions they were
measured with. A line of a result file is compared if its dataset and job are in the table and if it was
measured with the same version of everything its size depends on:

  gzip    zlib           bzip2   libbzip2         xz      liblzma          zstd    libzstd
  brotli  the Brotli library     ppmd    pyppmd   7z      the 7-Zip program       zpaq    the zpaq program
  hcclog3 hcclog.py (the first 16 digits of the SHA-256 of the file) and libzstd, or liblzma for the xz back-end. Two
          versions were measured (results/paper-2026-12/README.md), and the hcclog.py of this repository is always
          compared, since it has to write the same archives.

The versions are those of the "meta" line that precedes the line in its file (a file may hold several, one per
start of a script; any number of files can be given) and, for 7-Zip and zpaq, the one recorded in the line itself.
A line measured with another version is listed as such and not counted: its size may differ legitimately. So is a
line whose versions are not recorded, "?" in the list: the HCCLog rows of logtools.py. A dataset is the published
file only if its SHA-256 is the one in the table; other inputs are not compared.

Three parts of a job name do not change the size and are ignored in the comparison: the number of worker
threads of zstd (T4, T12; with worker threads the file differs from the single-thread one, but not with their
number), the number of processes of HCCLog in pieces (/j1, /j4), and the number of threads of zpaq (:mt4), which
always cuts the log into blocks of the same size. The thread count of 7-Zip does change the archive and stays part
of the name.

Also reported, for the compressors of this table: repetitions of one configuration, measured with the same
versions, that differ in size, and lines whose restored file was not identical to the input.

Exit status: 0 if every compared size matches (also if there was nothing to compare), 1 if one does not, if
repetitions differ or if a line was not restored exactly, 2 for a usage error.
What a mismatch means: with hcclog3=cli alone, another hcclog.py; with every job of a dataset, another input
file; with one general-purpose compressor, look at its library first.
"""
import hashlib, json, os, re, sys

# ---- written by: check_sizes.py --make benchmarks/results/paper-2026-12/sweep_*.jsonl ----
VERSIONS = {
    '7z': ['26.01'], 'brotli': ['1.2.1'], 'hcclog3': ['f992eb46c6ed7d90', '6d6c55d078fc32f0'], 'libbz2': ['1.0.8'],
    'liblzma': ['5.8.3'], 'libzstd': ['1.5.7'], 'pyppmd': ['1.3.1'], 'zlib': ['1.3.2'], 'zpaq': ['7.15'],
}
SHA256 = {
    'ds1_kaggle': '552fedf1865952f600d72675d88000c63162d63f080e52f667282bb689d75112',
    'ds2_apache': 'f15c31e905f86c7b4b6ab44aee74d0a2086dce89f010187d983edea7ef0364ef',
    'ds3_nasa_aug95': 'c656a5665fcf9c8442bc9e09762de1411f1b97e7bbee65803c6738cdde4cf302',
    'ds4_nasa_jul95': '96551161b5bdcaacbc3c17fa108191c478fb35dfe87895c16e34a8f6552bf29a',
    'ds5_sis_jul18': 'e46ca8efeabeb92305c58494e1975bf60aab719f2a36bd0830c817ff2625b690',
    'ds_fp': 'c873696e4b72cc48c8413c05a9441b284556c69b856f263d6934019afc609b60',
}
EXPECT = {
    'ds1_kaggle': {
        '7z=lzma2:9:mt4': 113227707, '7z=ppmd:32:1024': 74656265, '7z=ppmd:32:4096': 73081541,
        '7z=ppmd:8:256': 114807228, 'brotli=1': 253459446, 'brotli=5': 141285719, 'brotli=9': 125360751,
        'bzip2=1': 277309319, 'bzip2=9': 142159734, 'gzip=1': 380144003, 'gzip=6': 274021378, 'gzip=9': 260656293,
        'hcclog3=cli': 52243571, 'hcclog3=cli/c1024/j*': 55734760, 'hcclog3=cli/c256/j*': 61185669,
        'hcclog3=cli/c64/j*': 69415879, 'hcclog3=xz:6': 43554385, 'hcclog3=zstd:19': 45446085,
        'hcclog3=zstd:3': 61121101, 'xz=0': 201933344, 'xz=3': 140773528, 'xz=6': 120946416, 'xz=9': 113581428,
        'zpaq=58:f10': 53487121, 'zpaq=5:f10': 58070619, 'zstd=1': 210709670, 'zstd=10': 136935991,
        'zstd=10T*': 137545509, 'zstd=15': 128299427, 'zstd=19': 113438827, 'zstd=19L27': 104411705,
        'zstd=19T*': 113513697, 'zstd=3': 190710413, 'zstd=6': 156647761,
    },
    'ds2_apache': {
        '7z=lzma2:9': 130499, '7z=lzma2:9:mt4': 130499, '7z=ppmd:32:1024': 87540, '7z=ppmd:32:4096': 87540,
        '7z=ppmd:8:256': 98835, 'brotli=1': 233565, 'brotli=11': 118610, 'brotli=5': 150830, 'brotli=9': 136622,
        'bzip2=1': 227442, 'bzip2=9': 129196, 'gzip=1': 310129, 'gzip=6': 236956, 'gzip=9': 224654,
        'hcclog3=cli': 95930, 'hcclog3=xz:6': 82621, 'hcclog3=zstd:19': 88064, 'hcclog3=zstd:3': 106176,
        'ppmd=H:8:256': 98697, 'xz=0': 186092, 'xz=3': 144008, 'xz=6': 130292, 'xz=9': 130292, 'xz=9e': 118072,
        'zpaq=3': 106149, 'zpaq=4': 88092, 'zpaq=5': 78102, 'zpaq=5:f10': 77016, 'zstd=1': 204860,
        'zstd=10': 146136, 'zstd=10T*': 146146, 'zstd=15': 137120, 'zstd=19': 126798, 'zstd=19L27': 126797,
        'zstd=19T*': 126829, 'zstd=22L31': 126375, 'zstd=3': 194874, 'zstd=6': 159671,
    },
    'ds3_nasa_aug95': {
        '7z=lzma2:9': 11032356, '7z=lzma2:9:mt4': 11032406, '7z=ppmd:32:1024': 7763787, '7z=ppmd:32:4096': 7958597,
        '7z=ppmd:8:256': 8243910, 'brotli=0': 21284240, 'brotli=1': 20176335, 'brotli=10': 10199697,
        'brotli=11': 10007601, 'brotli=2': 17838898, 'brotli=3': 16797108, 'brotli=4': 14882919,
        'brotli=5': 13339296, 'brotli=6': 12799018, 'brotli=7': 12368567, 'brotli=8': 12039285,
        'brotli=9': 11730939, 'bzip2=1': 13740051, 'bzip2=2': 12017510, 'bzip2=3': 11294524, 'bzip2=4': 10847514,
        'bzip2=5': 10528828, 'bzip2=6': 10287856, 'bzip2=7': 10085815, 'bzip2=8': 9921933, 'bzip2=9': 9791303,
        'gzip=1': 23152153, 'gzip=2': 21621627, 'gzip=3': 20182474, 'gzip=4': 19021749, 'gzip=5': 17274366,
        'gzip=6': 16648772, 'gzip=7': 16264591, 'gzip=8': 15706335, 'gzip=9': 15691963, 'hcclog3=cli': 4637242,
        'hcclog3=xz:6': 3906689, 'hcclog3=zstd:19': 4190795, 'hcclog3=zstd:3': 5020557, 'ppmd=H:8:256': 8243772,
        'xz=0': 16132496, 'xz=1': 14405028, 'xz=2': 13339004, 'xz=3': 12781620, 'xz=4': 14261712, 'xz=5': 12201688,
        'xz=6': 10899132, 'xz=7': 10916844, 'xz=8': 10949028, 'xz=9': 10994448, 'xz=9e': 9610144, 'zpaq=3': 7894091,
        'zpaq=4': 6385741, 'zpaq=5': 5235194, 'zpaq=58:f10': 5015031, 'zpaq=5:f10': 5125135, 'zstd=1': 18041778,
        'zstd=10': 12955879, 'zstd=10T*': 12971861, 'zstd=11': 12586160, 'zstd=12': 12580534, 'zstd=13': 12101922,
        'zstd=14': 11829404, 'zstd=15': 11712815, 'zstd=16': 11580995, 'zstd=17': 11175529, 'zstd=18': 11202055,
        'zstd=19': 10379252, 'zstd=19L27': 10203223, 'zstd=19T*': 10375270, 'zstd=2': 18155016, 'zstd=20': 10189989,
        'zstd=21': 10115045, 'zstd=22': 10060098, 'zstd=22L31': 10059968, 'zstd=3': 17120921, 'zstd=4': 17118747,
        'zstd=5': 15193425, 'zstd=6': 14310011, 'zstd=7': 13803812, 'zstd=8': 13532509, 'zstd=9': 13421249,
    },
    'ds4_nasa_jul95': {
        '7z=lzma2:9': 13669123, '7z=lzma2:9:mt4': 13669158, '7z=ppmd:32:1024': 9512277, '7z=ppmd:32:4096': 9753079,
        '7z=ppmd:8:256': 9982395, 'brotli=1': 25275858, 'brotli=11': 12423483, 'brotli=5': 16581320,
        'brotli=9': 14553243, 'bzip2=1': 17144370, 'bzip2=9': 11960479, 'gzip=1': 29129230, 'gzip=6': 20695672,
        'gzip=9': 19545044, 'hcclog3=cli': 5833608, 'hcclog3=xz:6': 4937217, 'hcclog3=zstd:19': 5330806,
        'hcclog3=zstd:3': 6259963, 'ppmd=H:8:256': 9982257, 'xz=0': 20077904, 'xz=3': 15831200, 'xz=6': 13457996,
        'xz=9': 13599780, 'xz=9e': 11930420, 'zpaq=3': 9661063, 'zpaq=4': 7790131, 'zpaq=5': 6365142,
        'zpaq=58:f10': 6142101, 'zpaq=5:f10': 6294170, 'zstd=1': 22349598, 'zstd=10': 16051966,
        'zstd=10T*': 16071494, 'zstd=15': 14439339, 'zstd=19': 12835056, 'zstd=19L27': 12606376,
        'zstd=19T*': 12836486, 'zstd=22L31': 12426420, 'zstd=3': 21168253, 'zstd=6': 17790143,
    },
    'ds5_sis_jul18': {
        '7z=lzma2:9:mt4': 368543921, '7z=ppmd:32:4096': 220250246, 'brotli=9': 379270994, 'bzip2=9': 447097738,
        'gzip=6': 897751199, 'hcclog3=cli/c1024/j*': 193984209, 'hcclog3=cli/c256/j*': 195457846,
        'hcclog3=cli/c64/j*': 197041426, 'hcclog3=xz:6/c256/j*': 161437890, 'hcclog3=zstd:19/c256/j*': 165755804,
        'zstd=10': 414284919, 'zstd=19T*': 349088510, 'zstd=3': 589734622,
    },
    'ds_fp': {
        '7z=lzma2:9': 839731, '7z=lzma2:9:mt4': 839731, '7z=ppmd:32:1024': 519045, '7z=ppmd:32:4096': 519045,
        '7z=ppmd:8:256': 611568, 'brotli=1': 1580786, 'brotli=11': 742780, 'brotli=5': 1004019, 'brotli=9': 884285,
        'bzip2=1': 1164586, 'bzip2=9': 723481, 'gzip=1': 1937293, 'gzip=6': 1449422, 'gzip=9': 1333077,
        'hcclog3=cli': 344575, 'hcclog3=xz:6': 291281, 'hcclog3=zstd:19': 314115, 'hcclog3=zstd:3': 403158,
        'ppmd=H:8:256': 611454, 'xz=0': 1209696, 'xz=3': 979216, 'xz=6': 842028, 'xz=9': 839212, 'xz=9e': 709056,
        'zpaq=3': 560747, 'zpaq=4': 457131, 'zpaq=5': 393789, 'zpaq=5:f10': 387954, 'zstd=1': 1384799,
        'zstd=10': 1002977, 'zstd=10T*': 1004240, 'zstd=15': 921563, 'zstd=19': 802317, 'zstd=19L27': 796796,
        'zstd=19T*': 802330, 'zstd=22L31': 794990, 'zstd=3': 1360245, 'zstd=6': 1075517,
    },
}
# ---- end of the generated part ----

DEPENDS = {'gzip': ('zlib',), 'bzip2': ('libbz2',), 'xz': ('liblzma',), 'zstd': ('libzstd',), 'brotli': ('brotli',),
           'ppmd': ('pyppmd',), '7z': ('7z',), 'zpaq': ('zpaq',)}


def depends(codec, param):
    """The entries of VERSIONS that decide the size of a job, or None for a job this table does not cover."""
    if codec == 'hcclog3':
        return ('hcclog3', 'liblzma' if param.startswith('xz') else 'libzstd')
    return DEPENDS.get(codec)


def accepted():
    """The versions whose sizes have to equal the table: the measured ones and, for HCCLog, also the hcclog.py of this
    repository, which has to write the same archives."""
    ok = {k: list(v) for k, v in VERSIONS.items()}
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'hcclog.py')
    if os.path.exists(here):
        with open(here, 'rb') as f:
            ok['hcclog3'].append(hashlib.sha256(f.read()).hexdigest()[:16])
    return ok


def norm(codec, param):
    """The job name without the parts that do not change the archive."""
    if codec == 'zstd':
        param = re.sub(r'T\d+$', 'T*', param)
    elif codec == 'hcclog3':
        param = re.sub(r'/j\d+$', '/j*', param)
    elif codec == 'zpaq':
        param = re.sub(r':mt\d+$', '', param)
    return '%s=%s' % (codec, param)


def seven(text):
    """'26.01' from the banner of any 7-Zip build ('7-Zip 26.01 (x64) ...', '7-Zip [64] 16.02 ...', '7-Zip (a) ...')."""
    m = re.search(r'7-Zip(?: \[\d+\]| \(\w+\))* (\d+\.\d+)', text or '')
    return m.group(1) if m else None


def versions_of(meta, row):
    """What a line was measured with, in the terms of VERSIONS (None: not recorded)."""
    tools = meta.get('tools') or {}
    v = {k: meta.get(k) for k in ('zlib', 'libbz2', 'liblzma', 'libzstd', 'brotli', 'pyppmd')}
    v['7z'] = seven(row.get('sevenzip') or tools.get('7z'))
    v['zpaq'] = (row.get('zpaq') or tools.get('zpaq') or '').replace('zpaq ', '') or None
    v['hcclog3'] = (tools['hcclog3'].get('sha256') or '')[:16] or None if isinstance(tools.get('hcclog3'), dict) else None
    return v


def read(paths):
    """-> list of (meta, row) for every result line with a size, in the order of the files."""
    out = []
    for path in paths:
        meta = {}                               # dataset -> the latest meta record of this file
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line.startswith('{'):
                    continue
                e = json.loads(line)
                if 'meta' in e:
                    meta[e['meta'].get('dataset')] = e['meta']
                elif 'out_size' in e and 'error' not in e and e.get('dataset') and e.get('codec'):
                    out.append((meta.get(e['dataset'], {}), e))
    return out


def make(paths):
    """Print the generated part of this file from result files that agree with each other."""
    versions = {}; shas = {}; expect = {}
    for meta, e in read(paths):
        dep = depends(e['codec'], str(e['param']))
        if dep is None:
            continue
        have = versions_of(meta, e)
        if None in [have[k] for k in dep]:
            continue
        for k in dep:
            if have[k] not in versions.setdefault(k, []):
                versions[k].append(have[k])
            if len(versions[k]) > 1 and k != 'hcclog3':     # two versions of HCCLog are fine if no size contradicts
                sys.exit('check_sizes.py --make: %s was measured with two versions: %s and %s' % (k, *versions[k]))
        if shas.setdefault(e['dataset'], meta.get('sha256')) != meta.get('sha256'):
            sys.exit('check_sizes.py --make: two different inputs are called %s' % e['dataset'])
        job = norm(e['codec'], str(e['param']))
        if expect.setdefault(e['dataset'], {}).setdefault(job, e['out_size']) != e['out_size']:
            sys.exit('check_sizes.py --make: %s %s has two sizes: %d and %d' % (
                e['dataset'], job, expect[e['dataset']][job], e['out_size']))

    def block(items, indent):
        line = indent
        for k, v in items:
            item = ' %r: %r,' % (k, v)
            if len(line) + len(item) > 116:
                print(line); line = indent
            line += item
        print(line)

    for name, d in (('VERSIONS', versions), ('SHA256', shas)):
        print('%s = {' % name); block(sorted(d.items()), '   '); print('}')
    print('EXPECT = {')
    for ds in sorted(expect):
        print('    %r: {' % ds); block(sorted(expect[ds].items()), '       '); print('    },')
    print('}')


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    flags = [a for a in sys.argv[1:] if a.startswith('--')]
    if not args or any(f not in ('--brief', '--make') for f in flags):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    if '--make' in flags:
        make(args)
        return 0
    brief = '--brief' in flags
    same = accepted()
    seen = {}                                   # (dataset, job, versions) -> sizes, exactness, why it is not comparable
    order = []
    for meta, e in read(args):
        dep = depends(e['codec'], str(e['param']))
        if dep is None:
            continue
        have = versions_of(meta, e)
        key = (e['dataset'], norm(e['codec'], str(e['param'])), tuple(have[k] for k in dep))
        if key not in seen:
            other = ['%s %s here, %s in the table' % (k, (have[k] or '?')[:12], (VERSIONS.get(k) or ['?'])[-1][:12])
                     for k in dep if have[k] not in same.get(k, ())]
            if e['dataset'] in SHA256 and meta.get('sha256') not in (None, SHA256[e['dataset']]):
                other.append('the input is not the published file')
            seen[key] = {'sizes': [], 'exact': [], 'other': other}
            order.append(key)
        seen[key]['sizes'].append(e['out_size']); seen[key]['exact'].append(e.get('ok') is True)

    compared = bad = unknown = elsewhere = elsewhere_diff = 0
    for key in order:
        s = seen[key]; ds, job, _ = key
        size = s['sizes'][0]
        notes = []; problem = False
        if len(set(s['sizes'])) > 1:
            problem = True; notes.append('REPETITIONS DIFFER IN SIZE: %s' % sorted(set(s['sizes'])))
        if not all(s['exact']):
            problem = True
            notes.append('NOT RESTORED EXACTLY in %d of %d repetitions' % (s['exact'].count(False), len(s['exact'])))
        want = EXPECT.get(ds, {}).get(job)
        if want is None:
            unknown += 1; word = 'not in the table'
        elif s['other']:
            elsewhere += 1; elsewhere_diff += size != want
            word = 'other version'
            notes.append('%s (%s)' % ('same size' if size == want else 'the table has %s, %+d' % (format(want, ','), size - want),
                                      '; '.join(s['other'])))
        else:
            compared += 1
            word = 'ok'
            if size != want:
                problem = True; word = 'MISMATCH'
                notes.append('expected %s, %+d bytes' % (format(want, ','), size - want))
        bad += problem
        if problem or not brief:
            print('%-16s %-15s %-26s %15s  %s' % (word, ds, job, format(size, ','), '; '.join(notes)))
    if not seen:
        print('check_sizes: no result lines of a compressor of the table in these files')
        return 0
    print('check_sizes: %d configurations compared, %s; %d measured with other or unrecorded versions%s; %d not in the table' % (
        compared, 'all match' if not bad else '%d WITH A PROBLEM' % bad, elsewhere,
        ' (%d of them with another size)' % elsewhere_diff if elsewhere else '', unknown))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
