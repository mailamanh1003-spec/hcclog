#!/usr/bin/env python3
"""The 7-Zip command line as a baseline (LZMA2 "Ultra" and PPMd).

usage: sevenzip.py --name DATASET --input FILE --out results.jsonl
                   [--jobs "lzma2:5,lzma2:9,ppmd:8:256,ppmd:32:1024,ppmd:32:4096"] [--reps 1] [--tmp DIR] [...]
       sevenzip.py --largest-ppmd      print the job with the largest PPMd model this 7-Zip accepts, e.g. ppmd:32:4096

Jobs:
  lzma2:<x>            7z a -t7z -m0=LZMA2 -mx=<x> -mmt=1      x=9 is "Ultra"; one thread, like every other codec here
  lzma2:<x>:mt<n>      the same with n threads (-mmt=<n>); the archive depends on n
  lzma2:<x>:mt         the same with 7-Zip's default multi-threading (what a user gets by default; as many
                       threads as the machine has cores)
  ppmd:<order>:<MiB>   7z a -t7z -m0=PPMd:o=<order>:mem=<MiB>m -mmt=1   PPMd var.H, single-threaded by nature.
                       7-Zip 26 accepts orders 2 to 32 and up to 4096 MiB (which it takes as 4 GiB minus a few
                       bytes): ppmd:32:4096 is its largest model. Other versions may stop earlier;
                       --largest-ppmd asks the installed program. For a small file 7-Zip allocates less than
                       asked (the archives of ppmd:32:1024 and ppmd:32:4096 are the same for a log of 20 MB);
                       for a large one the compressing and the extracting process each need the whole model.
The archive is restored with "7z x" (with -mmt=1 unless the job is multi-threaded).

This is a front end of bench.py: the jobs are those bench.py knows as 7z=<job>, they are measured by its
protocol (bench.measure: "7z a" is one process and "7z x" is another, wall-clock time of the whole process
including reading and writing the files, peak resident memory of each process, the input read once before the
first job so that it is in the page cache, SHA-256 of the extracted file compared with that of the input), and
every other option of bench.py (--reps-slow, --slow-s, --resume, ...) is passed on. Result lines have codec "7z".

The program is the first of 7z, 7zz and 7za on the PATH, or the one named by the environment variable SEVENZIP
(a path or a name). Archive sizes depend on its version, which every result line records ("sevenzip").
Exits with status 3 if no 7z program is installed (sudo apt install -y p7zip-full).
"""
import os, shutil, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_found = []
PPMD_MODELS = (4096, 4095, 2048, 2047, 1024, 512, 256)     # MiB, tried in this order by largest_ppmd()


def program():
    """-> (path of the 7-Zip program, the line of its banner that names the version), or (None, None)"""
    if not _found:
        names = [os.environ['SEVENZIP']] if os.environ.get('SEVENZIP') else ['7z', '7zz', '7za']
        exe = next((shutil.which(x) for x in names if shutil.which(x)), None)
        version = None
        if exe:
            banner = subprocess.run([exe], stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout
            version = next((l.strip() for l in banner.decode(errors='replace').splitlines() if '7-Zip' in l), '?')
        _found.append((exe, version))
    return _found[0]


def threads(job):
    """The -mmt switch for a job: one thread unless the job ends in :mt (7-Zip's default) or :mt<n>."""
    last = job.split(':')[-1]
    if last == 'mt':
        return []
    if last.startswith('mt') and last[2:].isdigit():
        return ['-mmt=' + last[2:]]
    return ['-mmt=1']


def command(exe, job, src, arc):
    p = job.split(':')
    if p[0] == 'lzma2' and len(p) >= 2:
        return [exe, 'a', '-t7z', '-m0=LZMA2', '-mx=' + p[1], '-bd', '-y'] + threads(job) + [arc, src]
    if p[0] == 'ppmd' and len(p) == 3:
        return [exe, 'a', '-t7z', '-m0=PPMd:o=%s:mem=%sm' % (p[1], p[2]), '-mmt=1', '-bd', '-y', arc, src]
    raise ValueError('unknown 7z job: ' + job)


def extract(exe, job, arc, outdir):
    return [exe, 'x', '-y', '-bd'] + threads(job) + ['-o' + outdir, arc]


def largest_ppmd(exe, order=32):
    """The job with the largest PPMd model that this program accepts: it is asked to compress a few bytes with
    each size of PPMD_MODELS in turn (for so small an input it allocates little, whatever is asked). None if it
    accepts none of them."""
    tmp = tempfile.mkdtemp(prefix='7zprobe_')
    try:
        src = os.path.join(tmp, 'probe.txt')
        with open(src, 'wb') as f:
            f.write(b'probe\n' * 100)
        for mem in PPMD_MODELS:
            job = 'ppmd:%d:%d' % (order, mem)
            arc = os.path.join(tmp, 'p%d.7z' % mem)
            p = subprocess.run(command(exe, job, src, arc), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if p.returncode == 0 and os.path.isfile(arc):
                return job
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return None


def main():
    if program()[0] is None:
        print('sevenzip.py: no 7z program found%s - install it with:  sudo apt install -y p7zip-full' % (
            ' under the name given in SEVENZIP (%s)' % os.environ['SEVENZIP'] if os.environ.get('SEVENZIP') else ''),
              file=sys.stderr)
        return 3
    argv = sys.argv[1:]
    if argv == ['--largest-ppmd']:
        job = largest_ppmd(program()[0])
        if job is None:
            print('this 7z program accepts none of the PPMd models tried (%s)' % program()[1], file=sys.stderr)
            return 1
        print(job)
        return 0
    import bench
    jobs = 'lzma2:5,lzma2:9,ppmd:8:256,ppmd:32:1024,ppmd:32:4096'
    for i, x in enumerate(argv):                    # --jobs a,b  ->  --jobs 7z=a,7z=b
        if x == '--jobs' and i + 1 < len(argv):
            jobs = argv[i + 1]; del argv[i:i + 2]
            break
        if x.startswith('--jobs='):
            jobs = x[len('--jobs='):]; del argv[i]
            break
    sys.argv = [sys.argv[0]] + argv + ['--jobs', ','.join('7z=' + j.strip() for j in jobs.split(',') if j.strip())]
    return bench.main()


if __name__ == '__main__':
    sys.exit(main())
