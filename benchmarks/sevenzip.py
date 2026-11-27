#!/usr/bin/env python3
"""The 7-Zip command line as a baseline (LZMA2 "Ultra" and PPMd).

usage: sevenzip.py --name DATASET --input FILE --out results.jsonl
                   [--jobs "lzma2:5,lzma2:9,ppmd:8:256,ppmd:32:1024"] [--reps 1] [--tmp DIR]

Jobs:
  lzma2:<x>            7z a -t7z -m0=LZMA2 -mx=<x> -mmt=1      x=9 is "Ultra"; one thread, like every other codec here
  lzma2:<x>:mt         the same with 7-Zip's default multi-threading (what a user gets by default)
  ppmd:<order>:<MiB>   7z a -t7z -m0=PPMd:o=<order>:mem=<MiB>m   PPMd is single-threaded
Every archive is extracted again and the SHA-256 of the result is compared with the input.
Times are wall-clock times of the 7z process (they include reading and writing the files), so they compare
directly with the hcclog=... / hcclog3=... rows, and are slightly pessimistic next to the in-process codecs.
Results use the same JSON-lines layout as bench.py (codec "7z"), so summarize.py lists them together.
Exits with status 3 if no 7z program is installed (sudo apt install -y p7zip-full).
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bench import run, sha256  # noqa: E402


def command(exe, job, src, arc):
    p = job.split(':')
    if p[0] == 'lzma2':
        return [exe, 'a', '-t7z', '-m0=LZMA2', '-mx=' + p[1], '-bd', '-y'] + ([] if p[2:] == ['mt'] else ['-mmt=1']) + [arc, src]
    if p[0] == 'ppmd':
        return [exe, 'a', '-t7z', '-m0=PPMd:o=%s:mem=%sm' % (p[1], p[2]), '-mmt=1', '-bd', '-y', arc, src]
    raise SystemExit('unknown 7z job: ' + job)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--name', required=True); ap.add_argument('--input', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--jobs', default='lzma2:5,lzma2:9,ppmd:8:256,ppmd:32:1024')
    ap.add_argument('--reps', type=int, default=1)
    ap.add_argument('--tmp', default=None)
    a = ap.parse_args()
    exe = next((shutil.which(x) for x in ('7z', '7zz', '7za') if shutil.which(x)), None)
    if exe is None:
        print('no 7z program found - install it with:  sudo apt install -y p7zip-full')
        return 3
    src = os.path.abspath(a.input)
    banner = subprocess.run([exe], capture_output=True).stdout.decode(errors='replace').strip().splitlines()
    version = next((l.strip() for l in banner if '7-Zip' in l), '?')
    in_size = os.path.getsize(src); in_sha = sha256(src)
    tmp = tempfile.mkdtemp(prefix='sevenzip_', dir=a.tmp)

    def rec(e):
        with open(a.out, 'a') as f:
            f.write(json.dumps(e) + '\n')

    rec({'meta': {'dataset': a.name, 'input': os.path.basename(src), 'in_size': in_size, 'sha256': in_sha,
                  'sevenzip': version, 'program': exe, 'started': time.strftime('%Y-%m-%d %H:%M:%S')}})
    bad = 0
    try:
        for rep in range(a.reps):
            for job in [j.strip() for j in a.jobs.split(',') if j.strip()]:
                arc = os.path.join(tmp, 'x.7z'); outdir = os.path.join(tmp, 'x')
                e = {'dataset': a.name, 'codec': '7z', 'param': job, 'rep': rep, 'timing': 'cli-wall', 'sevenzip': version}
                rc, _, err, w, cpu, rss = run(command(exe, job, src, arc), capture=True)
                if rc != 0:
                    e['error'] = 'compress: exit %d %s' % (rc, err.decode(errors='replace')[-300:])
                else:
                    e.update(in_size=in_size, out_size=os.path.getsize(arc), comp_s=w, comp_cpu_s=cpu, comp_rss_MB=rss)
                    e['ratio'] = round(in_size / e['out_size'], 3)
                    rc, _, err, w, cpu, rss = run([exe, 'x', '-y', '-bd', '-o' + outdir, arc], capture=True)
                    if rc != 0:
                        e['error'] = 'extract: exit %d %s' % (rc, err.decode(errors='replace')[-300:])
                    else:
                        e.update(decomp_s=w, decomp_rss_MB=rss,
                                 ok=sha256(os.path.join(outdir, os.path.basename(src))) == in_sha)
                shutil.rmtree(outdir, ignore_errors=True)
                if os.path.exists(arc):
                    os.remove(arc)
                rec(e)
                if 'error' in e:
                    bad += 1
                    print(f'{a.name} 7z {job} rep{rep}: ERROR {e["error"]}', flush=True)
                else:
                    print(f'{a.name} 7z {job} rep{rep}: {e["out_size"]:,} B  ratio {e["ratio"]:.2f}  comp {e["comp_s"]:.2f}s  '
                          f'decomp {e["decomp_s"]:.2f}s  ok={e["ok"]}', flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
