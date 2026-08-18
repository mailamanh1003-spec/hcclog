#!/usr/bin/env python3
"""Benchmark harness for HCCLog. Usage: python3 benchmarks/measure_v2.py <job>\nDatasets are read from benchmarks/data/ (override with HCCLOG_DATA=...). See benchmarks/README.md.
Jobs: v2ds1 (1 rep), v2small (5 reps DS-2/3/4), zstdpy (3 reps all), sevenzip (3 reps all)
Appends into v2_measure.json: {job_key: [...runs...]}"""
import subprocess, time, json, hashlib, os, sys, fcntl

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get('HCCLOG_DATA', os.path.join(HERE, 'data'))
TMP = os.path.join(HERE, 'bench_tmp')
RES = os.path.join(HERE, 'results', 'v2_measure.json')
HCC2 = os.path.join(HERE, '..', 'hcclog.py')
os.makedirs(TMP, exist_ok=True)
os.makedirs(os.path.dirname(RES), exist_ok=True)
DS = {
    'DS-1': os.path.join(DATA, 'ds1_access.log'),
    'DS-2': os.path.join(DATA, 'ds2_apache_logs.txt'),
    'DS-3': os.path.join(DATA, 'ds3_nasa_aug95.log'),
    'DS-4': os.path.join(DATA, 'ds4_nasa_jul95.log'),
}
SHA = {
    'DS-1': None, 'DS-2': None, 'DS-3': None, 'DS-4': None,
}

def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 22), b''):
            h.update(c)
    return h.hexdigest()

def run_timed(cmd):
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _, wstatus, ru = os.wait4(p.pid, 0)
    wall = time.perf_counter() - t0
    rc = os.waitstatus_to_exitcode(wstatus)
    assert rc == 0, f'rc={rc}: {cmd}'
    cpu = (ru.ru_utime + ru.ru_stime) / wall * 100
    return round(wall, 3), round(ru.ru_maxrss / 1024, 1), round(cpu, 1)

def record(key, entry):
    with open(RES, 'a+') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        try:
            d = json.load(f)
        except Exception:
            d = {}
        d.setdefault(key, []).append(entry)
        f.seek(0); f.truncate()
        json.dump(d, f, indent=1)

def hcc_run(k):
    p = DS[k]
    hf = os.path.join(TMP, f'{k}.m.hcc2')
    rest = os.path.join(TMP, f'{k}.m.rest')
    w, rss, cpu = run_timed(['python3', HCC2, 'compress', p, hf])
    e = {'comp_s': w, 'comp_rss_MB': rss, 'comp_cpu': cpu, 'size': os.path.getsize(hf)}
    w, rss, cpu = run_timed(['python3', HCC2, 'decompress', hf, rest])
    e.update({'decomp_s': w, 'decomp_rss_MB': rss, 'decomp_cpu': cpu})
    e['bit_exact'] = sha256(rest) == (SHA[k] or sha256(p))
    os.remove(rest)
    record(f'hcc2_{k}', e)
    print(k, e, flush=True)

missing = [k for k, path in DS.items() if not os.path.exists(path)]
if missing:
    sys.exit(f'Missing datasets: {", ".join(missing)} — run benchmarks/download_datasets.sh first '
             f'(or set HCCLOG_DATA to your dataset directory).')

job = sys.argv[1]
# cache shas once
for k in DS:
    SHA[k] = sha256(DS[k])

if job == 'v2ds1':
    hcc_run('DS-1')
elif job == 'v2small':
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    for rep in range(reps):
        for k in ['DS-2', 'DS-3', 'DS-4']:
            hcc_run(k)
elif job == 'zstdpy':
    import zstandard as zstd
    for rep in range(3):
        for k, p in DS.items():
            data = open(p, 'rb').read()
            t0 = time.perf_counter()
            c = zstd.ZstdCompressor(level=10).compress(data)
            ct = time.perf_counter() - t0
            t0 = time.perf_counter()
            d2 = zstd.ZstdDecompressor().decompress(c)
            dt = time.perf_counter() - t0
            assert d2 == data
            record(f'zstd10_{k}', {'comp_s': round(ct, 3), 'decomp_s': round(dt, 3), 'size': len(c)})
            print('zstd', k, round(ct, 2), round(dt, 2), len(c), flush=True)
            del data, c, d2
elif job == 'sevenzip':
    for rep in range(3):
        for k, p in DS.items():
            sf = os.path.join(TMP, f'{k}.m.7z')
            if os.path.exists(sf):
                os.remove(sf)
            w, _, _ = run_timed(['7z', 'a', '-t7z', '-mx=5', '-bd', '-y', sf, p])
            w2, _, _ = run_timed(['7z', 'e', '-y', '-bd', f'-o{TMP}/m7z', sf])
            subprocess.run(['rm', '-rf', f'{TMP}/m7z'])
            record(f'7z_{k}', {'comp_s': w, 'decomp_s': w2, 'size': os.path.getsize(sf)})
            print('7z', k, w, w2, flush=True)
print('JOB', job, 'DONE', flush=True)
