#!/usr/bin/env python3
"""The archiver zpaq as a baseline: its strongest method mixes the predictions of many context models.

usage: zpaqcli.py --name DATASET --input FILE --out results.jsonl [--jobs "5,5:f10,58:f10,5:f10:mt4"] [--reps 1] [...]
       zpaqcli.py --program            print the program that is used and its version

Jobs:
  <m>                  zpaq a -m<m> -t1    method <m>: 1 (its default) to 5 (the strongest), one thread
  <m><b>               the same with blocks of 2^<b> MiB, e.g. 58 = method 5 with blocks of 256 MiB. Without <b> the
                       blocks have 64 MiB (methods 2 to 5). Each block is modeled on its own, so larger blocks can
                       give smaller archives; method 5 needs up to 16 times the block size as memory per thread, for
                       compression and for restoration.
  <m>[<b>]:f<n>        with -fragment <n>: the file is cut into fragments of 2^<n> KiB on average (zpaq's default is
                       n = 6, 64 KiB) for the detection of duplicates, and every fragment adds about 28 bytes to the
                       archive. In a log, whose lines all differ, the search finds nothing, and the list of the
                       fragments is a noticeable part of a small archive; f10 (1 MiB) makes that part negligible.
  <m>[<b>][:f<n>]:mt<t>   with -t<t>. The archive has the same size with any number of threads. zpaq 7.15 starts
                       2t-1 threads for compression, of which more than t can compute at the same time, so that up to
                       2t-1 blocks are in memory; restoration uses t threads.
  tok<b>[:f<n>][:mt<t>]   not a method of zpaq but a model composed with its option -method x (see TOKENS below): that of
                       method 5 and four more contexts, made of whole tokens, the text between two spaces. For the
                       remark in the article on what a model made for logs can reach; run_all.sh does not run it.

An archive also holds the name, the date and the permissions of the file. The name is set to "access.log", so that
the result does not depend on where the log lies. The archive is restored with "zpaq x", with as many threads as it
was written with.

This is a front end of bench.py: the jobs are those bench.py knows as zpaq=<job>, they are measured by its protocol
(bench.measure), and every other option of bench.py is passed on. Result lines have codec "zpaq".

The program is the one named by the environment variable ZPAQ, or zpaq on the PATH, or run/tools/zpaq beside this
script, where download_datasets.sh puts it when it builds version 7.15 from its source for DS-5
(bash download_datasets.sh zpaq builds it without downloading a log). Exits with status 3 if there is none.
"""
import os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

NAME = 'access.log'                 # the name under which the archive stores the log
# method 5 as "zpaq a" prints it for text is  x<b>,0w2c0,1010,255i1...mm16ts19t0;  here "w4,33,94,255,171" comes in between:
# a chain of contexts made of the last 1 to 4 words, where a word is a run of the 94 characters from ! (33) to ~ (126)
TOKENS = 'x%s,0w2w4,33,94,255,171c0,1010,255i1c256ci1,1,1,1,1,1,2ac0,2,0,255i1c0,3,0,0,255i1c0,4,0,0,0,255i1mm16ts19t0'
_found = []


def program():
    """-> (path of the zpaq program, its version, e.g. 'zpaq 7.15'), or (None, None)"""
    if not _found:
        names = [os.environ['ZPAQ']] if os.environ.get('ZPAQ') else ['zpaq', os.path.join(HERE, 'run', 'tools', 'zpaq')]
        exe = next((shutil.which(x) for x in names if shutil.which(x)), None)
        version = None
        if exe:                                         # without a command it prints its banner and the usage
            said = subprocess.run([exe], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).stdout
            m = re.search(r'zpaq v(\d+\.\d+)', said.decode(errors='replace'))
            version = 'zpaq ' + m.group(1) if m else 'zpaq, unknown version'
        _found.append((exe, version))
    return _found[0]


def options(job):
    """(switches of "zpaq a", switches of "zpaq x") for a job"""
    m = re.match(r'(?:([1-5](?:1[01]|\d)?)|tok(1[01]|\d))(?::f(\d{1,2}))?(?::mt(\d{1,2}))?$', job)
    if not m:
        raise ValueError('unknown zpaq job: ' + job)
    model = ['-m' + m.group(1)] if m.group(1) else ['-method', TOKENS % m.group(2)]
    threads = ['-t' + (m.group(4) or '1')]
    return model + (['-fragment', m.group(3)] if m.group(3) else []) + threads, threads


def command(exe, job, src, arc):
    return [exe, 'a', arc, src] + options(job)[0] + ['-to', NAME]


def extract(exe, job, arc, rest):
    return [exe, 'x', arc, NAME] + options(job)[1] + ['-to', rest]


def main():
    exe, version = program()
    if exe is None:
        print('zpaqcli.py: no zpaq program found%s - build version 7.15 with:  bash download_datasets.sh zpaq' % (
            ' under the name given in ZPAQ (%s)' % os.environ['ZPAQ'] if os.environ.get('ZPAQ') else ''), file=sys.stderr)
        return 3
    argv = sys.argv[1:]
    if argv == ['--program']:
        print(exe, version)
        return 0
    import bench
    jobs = '5,5:f10'
    for i, x in enumerate(argv):                    # --jobs a,b  ->  --jobs zpaq=a,zpaq=b
        if x == '--jobs' and i + 1 < len(argv):
            jobs = argv[i + 1]; del argv[i:i + 2]
            break
        if x.startswith('--jobs='):
            jobs = x[len('--jobs='):]; del argv[i]
            break
    sys.argv = [sys.argv[0]] + argv + ['--jobs', ','.join('zpaq=' + j.strip() for j in jobs.split(',') if j.strip())]
    return bench.main()


if __name__ == '__main__':
    sys.exit(main())
