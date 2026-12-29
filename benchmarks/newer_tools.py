#!/usr/bin/env python3
"""Newer compressors for logs (LogShrink, LogLite, Denum) on the same files as HCCLog, measured by the code of logtools.py.

usage:
  newer_tools.py --name DATASET --input FILE --out results.jsonl [--jobs "<tool>=<setting>,..."] [--reps 1] [...]
  newer_tools.py --list                      the tools that can be run here, with their versions
  newer_tools.py --install [<tool>,...]      fetch and build them (default: all of them) below --tools (default: run/tools)
  newer_tools.py --default-jobs              print the jobs that are run without --jobs

Every tool has a module of its own in newer/. The text at the top of a module says which settings the tool has, which
corrections were needed before it could be built and run here, and what was not changed; its SETTINGS are the jobs that
are run without --jobs. How a job is started, timed and compared with the log, all other options and the result lines
are those of logtools.py: a job is a sequence of commands, the archive counts with everything the tool needs for
restoration, and where the restored file differs from the log the line says in how many lines and in which way. If the
decompressor reports that it cannot restore what its compressor has written (UNRESTORABLE in the module), this is an
outcome as well and not a failed measurement: the line has "ok": false and the message under "unrestorable".
"""
import glob, importlib.util, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import logtools as L

MODULES = {}
for path in sorted(glob.glob(os.path.join(HERE, 'newer', '*.py'))):
    spec = importlib.util.spec_from_file_location('newer_' + os.path.basename(path)[:-3], path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    MODULES[m.NAME] = m
    L.RUNNERS[m.NAME] = m.run
    L.SPACE[m.NAME] = m.SPACE
L.DEFAULT_JOBS = ','.join('%s=%s' % (m.NAME, s) for m in MODULES.values() for s in m.SETTINGS)
_find, _how, _install, _check, _roundtrip, _report = (L.find_tools, L.how_to_install, L.install, L.check_job,
                                                      L.roundtrip, L.report)


def find_tools(tools=L.TOOLS):
    found = _find(tools)
    for name, m in MODULES.items():
        v = m.version(os.path.abspath(tools))
        if v:
            found[name] = v
    return found


def how_to_install(name, tools=L.TOOLS):
    if name in MODULES:
        return '%s is not installed: python3 benchmarks/newer_tools.py --install %s' % (name, name)
    return _how(name, tools)


def install(names, tools=L.TOOLS):
    for name in names:
        if name in MODULES:
            try:
                MODULES[name].install(os.path.abspath(tools))
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:      # the others can still be built
                print('%s could not be installed: %s' % (name, e), file=sys.stderr)
    old = [n for n in names if n not in MODULES]
    if old:
        _install(old, tools)
    found = find_tools(tools)
    for n in names:
        print('%-11s %s' % (n, found.get(n, 'NOT USABLE')))
    return 0 if all(n in found for n in names) else 3


def check_job(tool, param):
    if tool in MODULES:
        return MODULES[tool].check(param)
    return _check(tool, param)


def roundtrip(tool, *args, **kw):
    e = _roundtrip(tool, *args, **kw)
    says = getattr(MODULES.get(tool), 'UNRESTORABLE', None)
    if says and e.get('error_phase') == 'decomp' and 'out_size' in e and re.search(says, e['error']):
        e.update(ok=False, unrestorable=e['error'])
        for k in [k for k in e if k.startswith(('error', 'decomp_'))]:      # the times of an unfinished restoration
            del e[k]
    return e


def report(name, tool, param, rep, e):
    if 'unrestorable' in e:
        print('%s %s=%s rep%d: %s B  ratio %.2f  comp %.2fs  cannot be restored: %s' % (
            name, tool, param, rep, format(e['out_size'], ','), e['ratio'], e['comp_s'], e['unrestorable'][-200:]), flush=True)
        return 0
    return _report(name, tool, param, rep, e)


L.find_tools, L.how_to_install, L.install, L.check_job = find_tools, how_to_install, install, check_job
L.roundtrip, L.report = roundtrip, report


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print(__doc__.strip() + '\n\nJobs without --jobs: ' + L.DEFAULT_JOBS)
        return 0 if len(sys.argv) > 1 else 2
    if sys.argv[1:] == ['--default-jobs']:
        print(L.DEFAULT_JOBS)
        return 0
    if '--install' in sys.argv:
        i = sys.argv.index('--install') + 1
        if i == len(sys.argv) or sys.argv[i].startswith('-'):
            sys.argv.insert(i, ','.join(MODULES))
    return L.main()


if __name__ == '__main__':
    sys.exit(main())
