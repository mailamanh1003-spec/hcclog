#!/usr/bin/env bash
# The measurement campaign of the HCCLog article: every step, one results directory, resumable.
#
# usage:  [VARIABLE=value ...] bash benchmarks/run_all.sh [run | list | status | summary | setup]
#
#   run       (default) every step below that is not finished yet (env and tests at every start). A step in
#             which a job fails is reported at the end and does not stop the others; starting the script again
#             continues where it stopped and tries what failed once more.
#   list      print the plan (logs, repetitions, jobs, result files); nothing is measured or written
#   status    what the results directory holds and what is still to do; nothing is measured or written
#   summary   only rebuild sweep_all.csv, summary_sweep.txt, summary_ablation.txt and check_sizes.txt
#   setup     create benchmarks/run/venv with the Python modules in the versions of the article (zstandard
#             0.25.0 with libzstd 1.5.7, brotli 1.2.1, pyppmd 1.3.1) and numpy; needs pip and a network.
#             Other versions give archives of other sizes. MODULES="..." installs something else.
#
# Steps of "run", in this order; each writes its console output to RES/logs/<step>.log:
#   env        env.json: machine, operating system, Python, versions of the libraries and tools, the protocol
#              values below, the date, and "provisional"
#   tests      the test suite of hcclog.py
#   datasets   size and SHA-256 of every log, compared with those of the published files     datasets.json
#   sweep      per log, every compressor and setting of its tier (bench.py)                   sweep_<log>.jsonl
#   pieces     per large log, HCCLog in pieces of 1024, 256 and 64 MiB with one process and in pieces of
#              256 MiB with 2, 4, ... processes up to THREADS (bench.py)                      sweep_<log>.jsonl
#   ablation   per log, every encoder setting of ablation.py, one after the other             ablation_<log>.json
#   scaling    per large log, its first 1/16, 1/8, 1/4, 1/2 and the whole of it (scaling.py), in one piece
#              and in pieces of 256 MiB           scaling_<log>.json, scaling_<log>_c256j<THREADS>.json
#   the other experiments of the article, each only if its script exists and its result does not:
#              logtools.py                        logtools_<log>.jsonl (CLP, REPS repetitions; LogReducer with
#                                                 three training samples and one other setting; HCCLog)
#              newer_tools.py                     logtools_<log>_newer.jsonl (LogShrink, LogLite, Denum; only on
#                                                 logs of the tiers all, standard and smoke)
#              fidelity.py                        fidelity.json, fidelity.txt
#              field_stats.py                     field_stats.json, field_stats.txt
#              merge_probe.py                     merge_probe_<log>.json
#              payload_backends.py                payload_backends_fp.json, payload_backends_zpaq.json (zpaq behind
#                                                 HCCLog's transform, on the logs of the tiers all and standard)
#              verbatim_probe.py                  verbatim.json
#              similar_lines.py                   similar_lines.json (the logs that newer_tools.py runs on)
#              ../paper/composition.py            composition_<log>.json
#   summary    sweep_all.csv, summary_sweep.txt, summary_ablation.txt, check_sizes.txt
#
# Every measurement is one call of a script for one job, with all repetitions of that job, so a finished job
# is never repeated and an interrupted one is continued or measured again. What a job is and how it is timed: see
# bench.py. The experiments after newer_tools.py are one call each and start from their beginning if interrupted.
# Ctrl-C ends the running job at once. A signal that only the script itself receives (kill <its process id>)
# takes effect when the running job has ended.
#
# Variables (all optional):
#   RES=dir           results directory (default: benchmarks/results/paper-<year>-<month>; with SMOKE=1:
#                     benchmarks/run/smoke_results). Nothing is left behind outside RES and TMP.
#   DATA=dir          the logs, named as download_datasets.sh names them (default: benchmarks/data)
#   TMP=dir           scratch for archives and restored copies: a real disk, not a RAM disk such as /tmp on
#                     many systems, and for LogReducer and LogShrink a path of unaccented letters, digits and
#                     _ . / + - only (default: benchmarks/run/tmp_campaign)
#   VENV=dir          where "setup" creates the interpreter (default: benchmarks/run/venv)
#   PYTHON=path       the interpreter (default: VENV/bin/python if it exists, else python3)
#   SEVENZIP=name     the 7-Zip program (default: the first of 7z, 7zz and 7za on the PATH)
#   ZPAQ=path         the zpaq program (default: zpaq on the PATH, else run/tools/zpaq, which
#                     "bash benchmarks/download_datasets.sh zpaq" builds)
#   REPS=3            repetitions of every configuration
#   REPS_SMALL=5      the same for logs under 50 MB, whose runs are short
#   REPS_SLOW=1       the same for a configuration whose first run, compression plus restoration, took
#   SLOW_S=600        more than this many seconds. bench.py applies the rule and writes the number of
#                     repetitions it results in into every row ("planned").
#   REPS_HUGE=1       repetitions of every configuration on a log of the tier "huge"
#   REPS_ABLATION=3   repetitions of every row of the ablation (hours on DS-1)
#   REPS_SCALING=3    repetitions of every point of the scaling experiment
#   THREADS=<cores>   threads of the multi-threaded settings, and processes of HCCLog in pieces
#   PROVISIONAL=1     0 says that times and memory of this directory are final: measured on the machine the
#                     article describes, with the planned repetitions and nothing else running. Recorded in
#                     env.json; a directory that was provisional once stays so.
#   LOCK=file         every measurement on a log of the tiers "large" and "huge" is started as
#   LOCK_SMALL=file   "flock LOCK <command>", job by job; likewise with LOCK_SMALL on the other logs. For
#                     machines on which somebody else measures with the same lock files. Unset: no lock.
#                     (logtools.py and newer_tools.py take the lock themselves, and fidelity.py takes LOCK for its
#                     runs of LogReducer.)
#   SMOKE=1           a test of this script: the whole chain on DS-2 and FP with one repetition, in minutes
#   FULL=1            also run three more slow settings (zstd 22 with a long window, xz 9e, brotli 11) on the
#                     large logs, where they take about an hour each; on the smaller logs, where they are always
#                     run, they save up to 16 percent
#   DATASETS="..."    the table of logs, see below;  EXTRA_DATASETS="..."  lines added to it
#   EXTRA_JOBS=a,b    jobs added to the sweep of every log except the huge ones, e.g. hcclog=cli (release 2.0.1)
#   OPTIONAL=0        leave out the other experiments;  TESTS=0  leave out the test suite
#   ENV_CHANGE=1      continue a directory although the machine or a version is not the one env.json records
#   ALLOW_OTHER_DATA=1   measure a log although its size or SHA-256 is not that of the published file
# A protocol value (REPS ... THREADS) that is not given is taken from RES/env.json if the directory already
# exists, so that a campaign is continued with the values it was started with; otherwise the default applies.
#
# The table of logs: one line per log,  <name> <file in DATA> <tier> [<bytes> <SHA-256>]
#   tier all        every level of every compressor and the strongest settings
#   tier standard   a selection of levels, the strongest settings, and three more slow settings
#   tier large      the selection and the strongest settings; HCCLog also in pieces; scaling. The rows of the
#                   other compressors go to sweep_<log>_gp.jsonl, those of HCCLog to sweep_<log>.jsonl.
#   tier huge       a short list, HCCLog in pieces only, REPS_HUGE repetitions; no ablation, no other
#                   experiments. Left out with a message if the file is absent or TMP has no room for it.
# A log that is absent is left out and named at the end. "bash benchmarks/run_all.sh list" shows the jobs.
#
# Afterwards:   python3 paper/derive_numbers.py RES paper/tables.json --text paper/tables.txt
#               python3 paper/make_figures.py   RES paper
# Needs bash 4, Python 3.8 or later with zstandard (brotli, pyppmd, numpy, 7-Zip and zpaq for the jobs and
# experiments that use them: what is missing is left out and named), and flock if a lock is used. Linux.
set -u

if [ -z "${BASH_VERSINFO:-}" ] || [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
  echo "run_all.sh needs bash 4 or later" >&2; exit 2
fi
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
CMD="${1:-run}"
case "$CMD" in
  run|list|status|summary|setup) ;;
  *) sed -n '2,/^set -u$/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; exit 2 ;;
esac
SMOKE="${SMOKE:-0}"; FULL="${FULL:-0}"; OPTIONAL="${OPTIONAL:-1}"; TESTS="${TESTS:-1}"
if [ "$SMOKE" = 1 ]; then RES="${RES:-$HERE/run/smoke_results}"; else RES="${RES:-$HERE/results/paper-$(date +%Y-%m)}"; fi
DATA="${DATA:-$HERE/data}"; TMP="${TMP:-$HERE/run/tmp_campaign}"
HCCLOG="$ROOT/hcclog.py"
LOCK="${LOCK:-}"; LOCK_SMALL="${LOCK_SMALL:-}"
LOGS="$RES/logs"
SMALL_BYTES=50000000                      # logs below this size are "small" (REPS_SMALL)
CHUNKS="1024 256 64"                      # piece sizes of the table of pieces, MiB
CHUNK=256                                 # piece size for several processes and for the scaling in pieces
FRACTIONS="0.0625 0.125 0.25 0.5 1"       # the prefixes of the scaling experiment
LOGTOOLS="clp=1,clp=3,clp=9,clp=19,logreducer=default/seed1,logreducer=default/seed2,logreducer=default/seed3,logreducer=best/F1/seed1,hcclog3=cli"
export PYTHONDONTWRITEBYTECODE=1

# ---------------------------------------------------------------- setup: the interpreter
VENV="${VENV:-$HERE/run/venv}"
if [ "$CMD" = setup ]; then
  base="$(command -v python3)" || { echo "run_all.sh: python3 not found" >&2; exit 2; }
  if [ ! -x "$VENV/bin/python" ]; then
    if ! "$base" -m venv "$VENV" > /dev/null 2>&1; then          # some systems ship venv without ensurepip
      rm -rf "$VENV"
      "$base" -m venv --without-pip --system-site-packages "$VENV" || exit 2
      echo "created $VENV without pip: it uses the modules installed for $base"
    fi
  fi
  if "$VENV/bin/python" -m pip --version > /dev/null 2>&1; then
    # shellcheck disable=SC2086
    "$VENV/bin/python" -m pip install ${MODULES:-zstandard==0.25.0 brotli==1.2.1 pyppmd==1.3.1 numpy} ||
      echo "pip could not install every module" >&2
  else
    echo "$VENV/bin/python has no pip: install the modules for it by hand" >&2
  fi
  for m in zstandard brotli pyppmd numpy; do
    "$VENV/bin/python" -c "import $m; print('  %-10s %s' % ('$m', $m.__version__))" 2> /dev/null ||
      echo "  $m  MISSING: install it for $VENV/bin/python (zstandard is required, the others are used by some jobs)"
  done
  "$VENV/bin/python" -c "import zstandard; print('  libzstd    %d.%d.%d' % zstandard.ZSTD_VERSION)" 2> /dev/null || exit 2
  exit 0
fi
if [ -n "${PYTHON:-}" ]; then PY="$PYTHON"; elif [ -x "$VENV/bin/python" ]; then PY="$VENV/bin/python"; else PY="$(command -v python3 || true)"; fi
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2> /dev/null; then
  echo "run_all.sh: no Python 3.8 or later found (PYTHON=${PY:-unset}). Set PYTHON=/path/to/python3." >&2; exit 2
fi
if ! "$PY" -c 'import zstandard' 2> /dev/null; then
  echo "run_all.sh: $PY has no module zstandard, which hcclog.py and the zstd jobs need." >&2
  echo "  Install it (pip install zstandard), or run: bash benchmarks/run_all.sh setup" >&2; exit 2
fi
have() { "$PY" -c "import $1" 2> /dev/null && echo 1 || echo 0; }
HAVE_BROTLI=$(have brotli); HAVE_PPMD=$(have pyppmd); HAVE_NUMPY=$(have numpy)
PPMD_MAX="$("$PY" -B "$HERE/sevenzip.py" --largest-ppmd 2> /dev/null)" || PPMD_MAX=""     # empty: no 7-Zip program
case "$PPMD_MAX" in ppmd:*:*) ;; *) PPMD_MAX="" ;; esac
HAVE_ZPAQ=$("$PY" -B "$HERE/zpaqcli.py" --program > /dev/null 2>&1 && echo 1 || echo 0)
NEWER="$("$PY" -B "$HERE/newer_tools.py" --default-jobs 2> /dev/null)" || NEWER=""      # LogShrink, LogLite, Denum
if { [ -n "$LOCK" ] || [ -n "$LOCK_SMALL" ]; } && ! command -v flock > /dev/null; then
  echo "run_all.sh: LOCK is set but the program flock (util-linux) is not installed" >&2; exit 2
fi
MEM_MIB=$(awk '/^MemTotal/ {print int($2 / 1024)}' /proc/meminfo 2> /dev/null || echo 0); MEM_MIB=${MEM_MIB:-0}

# ---------------------------------------------------------------- the protocol
recorded() {      # the protocol value $1 that env.json of the results directory records, or nothing
  [ -f "$RES/env.json" ] || return 0
  "$PY" -B -c 'import json, sys
v = json.load(open(sys.argv[1])).get("protocol", {}).get(sys.argv[2])
print("" if v is None else v)' "$RES/env.json" "$1" 2> /dev/null
}
conf() {          # conf NAME DEFAULT: the environment, else what the directory records, else the default
  local v
  [ -n "${!1:-}" ] && return 0
  v="$(recorded "$1")"
  printf -v "$1" '%s' "${v:-$2}"
}
if [ "$SMOKE" = 1 ]; then conf REPS 1; conf REPS_SMALL 1; conf REPS_ABLATION 1; conf REPS_SCALING 1
else conf REPS 3; conf REPS_SMALL 5; conf REPS_ABLATION 3; conf REPS_SCALING 3; fi
conf REPS_SLOW 1; conf SLOW_S 600; conf REPS_HUGE 1
conf THREADS "$(nproc 2> /dev/null || getconf _NPROCESSORS_ONLN 2> /dev/null || echo 1)"
for v in REPS REPS_SMALL REPS_SLOW SLOW_S REPS_HUGE REPS_ABLATION REPS_SCALING THREADS; do
  case "${!v}" in ''|*[!0-9]*|0) echo "run_all.sh: $v must be a positive whole number, not '${!v}'" >&2; exit 2 ;; esac
done

# ---------------------------------------------------------------- the logs
DEFAULT_DATASETS="
ds2_apache      ds2_apache_logs.txt  standard  2370789      f15c31e905f86c7b4b6ab44aee74d0a2086dce89f010187d983edea7ef0364ef
ds_fp           fp.log               standard  20617071     c873696e4b72cc48c8413c05a9441b284556c69b856f263d6934019afc609b60
ds3_nasa_aug95  ds3_nasa_aug95.log   all       167813770    c656a5665fcf9c8442bc9e09762de1411f1b97e7bbee65803c6738cdde4cf302
ds4_nasa_jul95  ds4_nasa_jul95.log   standard  205242368    96551161b5bdcaacbc3c17fa108191c478fb35dfe87895c16e34a8f6552bf29a
ds1_kaggle      ds1_access.log       large     3502440823   552fedf1865952f600d72675d88000c63162d63f080e52f667282bb689d75112
ds5_sis_jul18   ds5_sis_jul18.log    huge      12305443955  e46ca8efeabeb92305c58494e1975bf60aab719f2a36bd0830c817ff2625b690
"
if [ "$SMOKE" = 1 ]; then      # two small logs; FP also stands in for a large one, with pieces of a few MiB
  DEFAULT_DATASETS="
ds2_apache      ds2_apache_logs.txt  standard  2370789      f15c31e905f86c7b4b6ab44aee74d0a2086dce89f010187d983edea7ef0364ef
ds_fp           fp.log               smoke     20617071     c873696e4b72cc48c8413c05a9441b284556c69b856f263d6934019afc609b60
"
  CHUNKS="8 4 2"; CHUNK=4
fi
NAMES=(); declare -A FILE TIER BYTES SHA
while read -r name file tier bytes sha _; do
  case "$name" in ''|'#'*) continue ;; esac
  case "$tier" in
    all|standard|large|huge|smoke) ;;
    *) echo "run_all.sh: log $name: unknown tier '$tier' (all, standard, large or huge)" >&2; exit 2 ;;
  esac
  [ -n "${FILE[$name]:-}" ] || NAMES+=("$name")
  FILE[$name]="$file"; TIER[$name]="$tier"; BYTES[$name]="${bytes:-}"; SHA[$name]="${sha:-}"
done <<< "${DATASETS:-$DEFAULT_DATASETS}
${EXTRA_DATASETS:-}"

# ---------------------------------------------------------------- job lists
levels() { local out="" i; for ((i = $2; i <= $3; i++)); do out+="${out:+,}$1=$i"; done; printf '%s' "$out"; }
HCC="hcclog3=cli,hcclog3=zstd:3,hcclog3=zstd:19,hcclog3=xz:6"
SELECTION="zstd=1,zstd=3,zstd=6,zstd=10,gzip=1,gzip=6,gzip=9,brotli=1,brotli=5,brotli=9,xz=0,xz=3,xz=6,bzip2=1,bzip2=9,zstd=15,7z=ppmd:8:256,7z=ppmd:32:1024,xz=9,zstd=19,zstd=19L27"
SLOW="xz=9e,zstd=22L31,brotli=11"
BIGPPMD="7z=${PPMD_MAX:-ppmd:32:4096}"                 # the largest PPMd model the installed 7-Zip accepts
THREADED="zstd=10T$THREADS,zstd=19T$THREADS"
ZPAQS="zpaq=3,zpaq=4,zpaq=5,zpaq=5:f10"                # f10: fragments of 1 MiB instead of 64 KiB, see zpaqcli.py
LZMA="7z=lzma2:9,7z=lzma2:9:mt$THREADS"

zpaq_mt() {       # zpaq_mt <MiB of a block>: ":mt<t>" for as many threads as cores and memory allow
  local n=$(( ((MEM_MIB - 1500) / (12 * $1 + 230) + 1) / 2 ))        # 1.5 GB for the system; t threads: up to 2t-1 blocks
  [ "$n" -gt "$THREADS" ] && n=$THREADS
  [ "$n" -gt 1 ] && printf ':mt%s' "$n"
}
bytes_of() { stat -c %s "$DATA/${FILE[$1]}" 2> /dev/null || echo "${BYTES[$1]:-0}"; }       # size of a log
sweep_jobs() {    # sweep_jobs <log>: the jobs of its sweep, by its tier
  local tier=${TIER[$1]}
  case "$tier" in
    standard|smoke) printf '%s' "$HCC,$SELECTION,ppmd=H:8:256,$BIGPPMD,$LZMA,$THREADED,$SLOW,$ZPAQS" ;;
    all)   printf '%s' "$HCC,$(levels gzip 1 9),$(levels bzip2 1 9),$(levels xz 0 9),$(levels zstd 1 22),$(levels brotli 0 11)"
           printf '%s' ",ppmd=H:8:256,7z=ppmd:8:256,7z=ppmd:32:1024,$BIGPPMD,$LZMA,$THREADED,zstd=19L27,zstd=22L31,xz=9e,$ZPAQS" ;;
    large) printf '%s' "$HCC,$SELECTION,$THREADED,7z=lzma2:9:mt$THREADS,$BIGPPMD,zpaq=5:f10$(zpaq_mt 64),zpaq=58:f10$(zpaq_mt 256)"
           [ "$FULL" = 1 ] && printf '%s' ",$SLOW" ;;
    huge)  printf '%s' "hcclog3=cli/c$CHUNK/j$THREADS,hcclog3=zstd:19/c$CHUNK/j$THREADS,hcclog3=xz:6/c$CHUNK/j$THREADS"
           printf '%s' ",hcclog3=cli/c1024/j2,hcclog3=cli/c64/j$THREADS,zstd=3,zstd=10,gzip=6,bzip2=9,brotli=9,zstd=19T$THREADS,$BIGPPMD,7z=lzma2:9:mt$THREADS" ;;
  esac
  case "$tier" in standard|smoke|all) [ "$(bytes_of "$1")" -gt 67108864 ] && printf ',zpaq=58:f10' ;; esac      # more than one block
  [ -n "${EXTRA_JOBS:-}" ] && [ "$tier" != huge ] && printf ',%s' "$EXTRA_JOBS"
}
pieces_jobs() {   # HCCLog in pieces: every size with one process, the size CHUNK with 2, 4, ... THREADS
  local out="" s n=2
  for s in $CHUNKS; do out+="${out:+,}hcclog3=cli/c$s/j1"; done
  while [ "$n" -lt "$THREADS" ]; do out+=",hcclog3=cli/c$CHUNK/j$n"; n=$((n * 2)); done
  [ "$THREADS" -gt 1 ] && out+=",hcclog3=cli/c$CHUNK/j$THREADS"
  printf '%s' "$out"
}
part() {          # part hcclog|other <jobs>: the jobs of HCCLog, or those of the other compressors
  local out="" j IFS=,
  for j in $2; do
    case "$j" in hcclog*) [ "$1" = hcclog ] && out+="${out:+,}$j" ;; *) [ "$1" = other ] && out+="${out:+,}$j" ;; esac
  done
  printf '%s' "$out"
}
need_mib() {      # need_mib <job> <bytes of the log>: rough upper bound of the memory the job needs, MiB
  local mib=$(( $2 / 1048576 )) m w
  case "$1" in
    hcclog3=*/c*) echo 0 ;;                                     # pieces bound the memory
    hcclog3=*)    echo $(( mib + 100 )) ;;                      # one piece: 0.55 (3.5 GB) to 1.05 (0.2 GB) times the log
    hcclog=*)     echo $(( mib * 3 + 100 )) ;;                  # release 2.0.1 keeps the lines as objects
    7z=ppmd:*)    m=${1##*:}; w=$(( mib * 17 )); [ "$w" -gt "$m" ] && w=$m; echo $(( w + 100 )) ;;
    zstd=*L*)     w=${1#*L}; w=${w%%T*}; m=$(( 1 << (w - 20) )); [ "$m" -gt "$mib" ] && m=$mib; echo $(( m + 900 )) ;;
    zpaq=*)       w=1; while [ "$w" -lt "$mib" ]; do w=$((w * 2)); done                   # a block: at most the log, as a
                  m=64; [[ "$1" =~ ^zpaq=[0-9]([0-9]+) ]] && m=$(( 1 << BASH_REMATCH[1] ))          # power of two
                  [ "$w" -gt "$m" ] && w=$m; m=1
                  [[ "$1" =~ :mt([0-9]+)$ ]] && m=$(( 2 * BASH_REMATCH[1] - 1 ))                  # blocks at the same time
                  echo $(( m * (12 * w + 230) )) ;;                                               # measured: 943 to 992 for 64
    *)            echo 0 ;;
  esac
}
LEFT=()           # what was left out, and why
left() { local x; for x in ${LEFT[@]+"${LEFT[@]}"}; do [ "$x" = "$1" ] && return; done; LEFT+=("$1"); }
usable() {        # usable <dataset> <jobs>: sets USABLE to the jobs that can run on this machine
  local ds=$1 j why need size IFS=,
  USABLE=""
  size=$(stat -c %s "$DATA/${FILE[$ds]}" 2> /dev/null || echo 0)
  for j in $2; do
    why=""
    case "$j" in
      brotli=*) [ "$HAVE_BROTLI" = 1 ] || why="the brotli jobs: $PY has no module brotli" ;;
      ppmd=*)   [ "$HAVE_PPMD" = 1 ] || why="the ppmd jobs: $PY has no module pyppmd" ;;
      7z=*)     [ -n "$PPMD_MAX" ] || why="the 7z jobs: no 7-Zip program (7z, 7zz or 7za) is installed" ;;
      zpaq=*)   [ "$HAVE_ZPAQ" = 1 ] || why="the zpaq jobs: no zpaq program (bash benchmarks/download_datasets.sh zpaq builds it)" ;;
      hcclog=*) [ -f "$HERE/baseline/hcclog_v2_0_1.py" ] || why="the hcclog jobs: baseline/hcclog_v2_0_1.py is missing" ;;
    esac
    if [ -z "$why" ] && [ "$MEM_MIB" -gt 0 ]; then
      need=$(need_mib "$j" "$size")
      [ "$need" -gt "$MEM_MIB" ] && why="$ds $j: needs about $need MiB of memory, this machine has $MEM_MIB"
    fi
    if [ -n "$why" ]; then left "$why"; else USABLE+="${USABLE:+,}$j"; fi
  done
}
reps_of() {       # repetitions of a configuration on a log
  local size
  if [ "${TIER[$1]}" = huge ]; then echo "$REPS_HUGE"; return; fi
  size=$(stat -c %s "$DATA/${FILE[$1]}" 2> /dev/null || echo "${BYTES[$1]:-$SMALL_BYTES}")
  if [ "$size" -lt "$SMALL_BYTES" ]; then echo "$REPS_SMALL"; else echo "$REPS"; fi
}
lock_of() { case "${TIER[$1]}" in large|huge) printf '%s' "$LOCK" ;; *) printf '%s' "$LOCK_SMALL" ;; esac; }
gp_file() {       # the results file of the compressors other than HCCLog
  case "${TIER[$1]}" in large|huge) printf '%s' "$RES/sweep_$1_gp.jsonl" ;; *) printf '%s' "$RES/sweep_$1.jsonl" ;; esac
}
has_pieces() { case "${TIER[$1]}" in large|smoke) return 0 ;; *) return 1 ;; esac; }
has_newer() { case "${TIER[$1]}" in large|huge) return 1 ;; *) [ -n "$NEWER" ] ;; esac; }
count() { local n=0 j IFS=,; for j in $1; do n=$((n + 1)); done; echo "$n"; }
present() { [ -f "$DATA/${FILE[$1]}" ]; }

# ---------------------------------------------------------------- list
if [ "$CMD" = list ]; then
  echo "results: $RES"
  echo "logs:    $DATA"
  echo "repetitions: $REPS; $REPS_SMALL on logs under 50 MB; $REPS_SLOW when the first run takes more than $SLOW_S s;" \
       "$REPS_HUGE on huge logs; ablation $REPS_ABLATION; scaling $REPS_SCALING. Threads and processes: $THREADS"
  echo "lock for large and huge logs: ${LOCK:-none}; for the others: ${LOCK_SMALL:-none}"
  for ds in "${NAMES[@]}"; do
    echo
    echo "$ds  ${FILE[$ds]}  tier ${TIER[$ds]}  $(present "$ds" && echo present || echo ABSENT)  repetitions $(reps_of "$ds")"
    jobs="$(sweep_jobs "$ds")"
    echo "  sweep_$ds.jsonl: $(part hcclog "$jobs")"
    if [ "$(gp_file "$ds")" = "$RES/sweep_$ds.jsonl" ]; then echo "    and: $(part other "$jobs")"
    else echo "  sweep_${ds}_gp.jsonl: $(part other "$jobs")"; fi
    has_pieces "$ds" && echo "  sweep_$ds.jsonl, pieces: $(pieces_jobs)"
    [ "${TIER[$ds]}" != huge ] && echo "  ablation_$ds.json: $("$PY" -B "$HERE/ablation.py" --list | wc -l) settings, one call each"
    has_pieces "$ds" && echo "  scaling_$ds.json and scaling_${ds}_c${CHUNK}j$THREADS.json: fractions $FRACTIONS"
    [ "${TIER[$ds]}" != huge ] && [ "$OPTIONAL" = 1 ] && echo "  logtools_$ds.jsonl: $LOGTOOLS"
    has_newer "$ds" && [ "$OPTIONAL" = 1 ] && echo "  logtools_${ds}_newer.jsonl: $NEWER"
  done
  echo
  echo "other experiments (OPTIONAL=$OPTIONAL):"
  for s in logtools.py newer_tools.py fidelity.py field_stats.py merge_probe.py payload_backends.py verbatim_probe.py similar_lines.py \
           ../paper/composition.py; do
    echo "  $s: $([ -f "$HERE/$s" ] && echo present || echo absent)"
  done
  for ds in "${NAMES[@]}"; do usable "$ds" "$(sweep_jobs "$ds")"; done
  for x in ${LEFT[@]+"${LEFT[@]}"}; do echo "left out on this machine: $x"; done
  exit 0
fi

# ---------------------------------------------------------------- helpers of run, status and summary
FAILED=()         # steps in which something failed
say() { local line; line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"; echo "$line"; [ -d "$LOGS" ] && echo "$line" >> "$LOGS/run.log"; }
fail() { FAILED+=("$1: $2"); say "FAILED $1: $2"; }
run_job() {       # run_job <step> <lock> <command ...>: one measurement, alone under its lock; output to the log
  local step=$1 lock=$2 rc
  shift 2
  printf '\n[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOGS/$step.log"
  if [ -n "$lock" ]; then flock "$lock" "$@"; else "$@"; fi > "$LOGS/last_output.txt" 2>&1
  rc=$?
  cat "$LOGS/last_output.txt" >> "$LOGS/$step.log"
  grep -v '^$' "$LOGS/last_output.txt" | tail -n 4 | sed 's/^/    /'
  rm -f "$LOGS/last_output.txt"
  return $rc
}
room() {          # room <bytes>: true if TMP has that much free space
  local free
  free=$(df -Pk "$TMP" 2> /dev/null | awk 'NR == 2 {print $4}')
  [ -z "$free" ] || [ "$free" -ge $(( $1 / 1024 )) ]
}
bench_args() {    # the arguments that decide what "complete" means for a results file
  ARGS=(--name "$1" --out "$2" --reps "$3" --reps-slow "$REPS_SLOW" --slow-s "$SLOW_S")
}
todo_bench() { bench_args "$1" "$2" "$3"; "$PY" -B "$HERE/bench.py" "${ARGS[@]}" --jobs "$4" --todo; }

# sweep <step> <dataset> <results file> <jobs>: every job of the list that the file does not hold completely
sweep() {
  local step=$1 ds=$2 out=$3 jobs=$4 reps lock todo j rc
  [ -n "$jobs" ] || return 0
  reps=$(reps_of "$ds"); lock=$(lock_of "$ds")
  todo=$(todo_bench "$ds" "$out" "$reps" "$jobs") || { fail "$step" "bench.py --todo did not run"; return; }
  if [ -z "$todo" ]; then
    say "$step: complete ($(count "$jobs") configurations in $(basename "$out"))"
  else
    say "$step: $(wc -w <<< "$todo") of $(count "$jobs") configurations to measure, $reps repetition(s) unless slow"
    for j in $todo; do
      echo "  $ds $j"
      bench_args "$ds" "$out" "$reps"
      run_job "$step" "$lock" "$PY" -B "$HERE/bench.py" "${ARGS[@]}" --input "$DATA/${FILE[$ds]}" --new "$HCCLOG" \
              --tmp "$TMP" --jobs "$j" --resume
      rc=$?
      if [ "$rc" = 2 ]; then fail "$step" "$(basename "$out") cannot be continued, see $LOGS/$step.log"; return; fi
    done
  fi
  bench_args "$ds" "$out" "$reps"
  "$PY" -B "$HERE/bench.py" "${ARGS[@]}" --jobs "$jobs" --verdict >> "$LOGS/$step.log" 2>&1 ||
    fail "$step" "a configuration is missing or was not restored exactly, see the end of $LOGS/$step.log"
}

# held <pattern> <key>: true if a JSON file of the results directory that matches the pattern has logs[key]
held() {
  "$PY" -B -c 'import glob, json, os, sys
for path in glob.glob(os.path.join(sys.argv[1], sys.argv[2])):
    try:
        if sys.argv[3] in (json.load(open(path)).get("logs") or {}):
            sys.exit(0)
    except (OSError, ValueError, AttributeError):
        pass
sys.exit(1)' "$RES" "$1" "$2"
}
# other <step> <lock> <command ...>: an experiment of another script; status 3 means "tool not installed"
other() {
  local step=$1 rc
  say "$step"
  run_job "$@"; rc=$?
  case "$rc" in
    0) ;;
    3) left "$step: a tool it needs is not installed (see $LOGS/$step.log)" ;;
    *) fail "$step" "exit status $rc, see $LOGS/$step.log" ;;
  esac
  return $rc
}

# logtools <dataset> <log> <lock> [newer]: like sweep, one call of logtools.py (or newer_tools.py) for every job that
# has no result yet
logtools() {
  local ds=$1 step="logtools_$1${4:+_$4}" script=logtools.py jobs=$LOGTOOLS out todo j reps rc absent=" "
  [ -n "${4:-}" ] && script=newer_tools.py && jobs=$NEWER
  out="$RES/$step.jsonl"
  todo=$(todo_bench "$ds" "$out" 1 "$jobs") || { fail "$step" "bench.py --todo did not run"; return; }
  if [ -z "$todo" ]; then say "$step: complete ($(count "$jobs") jobs in $(basename "$out"))"; return; fi
  say "$step: $(wc -w <<< "$todo") of $(count "$jobs") jobs to measure"
  for j in $todo; do
    case "$absent" in *" ${j%%=*} "*) continue ;; esac
    echo "  $ds $j"
    case "$j" in clp=*) reps=$REPS ;; *seed*|hcclog3=*) reps=1 ;; *) reps=$REPS ;; esac       # a seed: another sample each
    rc=0                          # a job enters the results file when all its repetitions are done
    if [ -n "$(todo_bench "$ds" "$out.part" "$reps" "$j")" ]; then     # else a run that was stopped had finished it
      rm -f "$out.part"
      run_job "$step" "" "$PY" -B "$HERE/$script" --name "$ds" --input "$2" --out "$out.part" --tmp "$TMP/logtools" \
              --reps "$reps" --jobs "$j" ${3:+--lock "$3"}
      rc=$?
    fi
    case $rc in
      0) cat "$out.part" >> "$out" ;;
      3) absent+="${j%%=*} "; left "$step: ${j%%=*} is not installed (see $LOGS/$step.log)" ;;
      *) fail "$step" "$j could not be completed, see $LOGS/$step.log" ;;
    esac
    rm -f "$out.part"
  done
}

summaries() {
  local files=() f
  for f in "$RES"/*.jsonl; do [ -f "$f" ] && files+=("$f"); done
  if [ "${#files[@]}" -gt 0 ]; then
    "$PY" -B "$HERE/summarize.py" "${files[@]}" --csv "$RES/sweep_all.csv" > "$RES/summary_sweep.txt" 2>&1 ||
      fail summary "summarize.py failed, see $RES/summary_sweep.txt"
    if ! "$PY" -B "$HERE/check_sizes.py" "${files[@]}" > "$RES/check_sizes.txt" 2>&1; then
      if grep -q '^check_sizes: ' "$RES/check_sizes.txt"; then
        fail check_sizes "a size is not the expected one, or a file was not restored exactly, see $RES/check_sizes.txt"
      else fail check_sizes "check_sizes.py did not run, see $RES/check_sizes.txt"; fi
    fi
    tail -n 1 "$RES/check_sizes.txt"
  fi
  files=()
  for f in "$RES"/ablation_*.json; do [ -f "$f" ] && files+=("$f"); done
  if [ "${#files[@]}" -gt 0 ]; then
    "$PY" -B "$HERE/show_ablation.py" "${files[@]}" > "$RES/summary_ablation.txt" 2>&1 ||
      fail summary "show_ablation.py failed, see $RES/summary_ablation.txt"
  fi
  say "summaries written: sweep_all.csv, summary_sweep.txt, summary_ablation.txt, check_sizes.txt"
}

# ---------------------------------------------------------------- status
if [ "$CMD" = status ]; then
  echo "results: $RES$([ -d "$RES" ] || echo '  (does not exist yet)')"
  for ds in "${NAMES[@]}"; do
    reps=$(reps_of "$ds"); jobs="$(sweep_jobs "$ds")"
    usable "$ds" "$jobs"; jobs="$USABLE"
    line="$ds$(present "$ds" || echo ' (file absent)'):"
    a="$(part hcclog "$jobs")"; b="$(part other "$jobs")"
    if [ "$(gp_file "$ds")" = "$RES/sweep_$ds.jsonl" ]; then
      line+=" sweep $(todo_bench "$ds" "$RES/sweep_$ds.jsonl" "$reps" "$jobs" | wc -l) of $(count "$jobs") to do;"
    else
      line+=" sweep $(todo_bench "$ds" "$RES/sweep_$ds.jsonl" "$reps" "$a" | wc -l) of $(count "$a") and"
      line+=" $(todo_bench "$ds" "$(gp_file "$ds")" "$reps" "$b" | wc -l) of $(count "$b") to do;"
    fi
    if has_pieces "$ds"; then
      line+=" pieces $(todo_bench "$ds" "$RES/sweep_$ds.jsonl" "$reps" "$(pieces_jobs)" | wc -l) of $(count "$(pieces_jobs)") to do;"
    fi
    if [ "${TIER[$ds]}" != huge ]; then
      line+=" ablation $("$PY" -B "$HERE/ablation.py" "$HCCLOG" "$DATA/${FILE[$ds]}" "$RES/ablation_$ds.json" --reps "$REPS_ABLATION" --todo | wc -l) settings to do;"
    fi
    if has_pieces "$ds" && present "$ds"; then
      for pair in ":" "_c${CHUNK}j$THREADS:--chunk-mb $CHUNK --jobs $THREADS"; do
        if left_=$("$PY" -B "$HERE/scaling.py" --name "$ds" --input "$DATA/${FILE[$ds]}" --new "$HCCLOG" \
              --out "$RES/scaling_$ds${pair%%:*}.json" --fractions "${FRACTIONS// /,}" --reps "$REPS_SCALING" --opts "${pair#*:}" --todo 2> /dev/null)
        then line+=" scaling${pair%%:*} $(wc -w <<< "$left_") points to do;"
        else line+=" scaling${pair%%:*} cannot be continued (another hcclog.py, log or options);"; fi
      done
    fi
    if [ "${TIER[$ds]}" != huge ] && [ "$OPTIONAL" = 1 ]; then
      line+=" logtools $(todo_bench "$ds" "$RES/logtools_$ds.jsonl" 1 "$LOGTOOLS" | wc -l) of $(count "$LOGTOOLS") to do;"
      has_newer "$ds" && line+=" newer tools $(todo_bench "$ds" "$RES/logtools_${ds}_newer.jsonl" 1 "$NEWER" | wc -l) of $(count "$NEWER") to do;"
    fi
    echo "$line"
  done
  echo "other result files: $(cd "$RES" 2> /dev/null && ls fidelity.json field_stats*.json merge_probe*.json \
        payload_backends*.json verbatim*.json similar_lines*.json composition*.json 2> /dev/null | tr '\n' ' ')"
  for x in ${LEFT[@]+"${LEFT[@]}"}; do echo "left out on this machine: $x"; done
  exit 0
fi

if [ "$CMD" = summary ]; then
  [ -d "$RES" ] || { echo "run_all.sh: there is no results directory $RES" >&2; exit 2; }
  summaries; [ "${#FAILED[@]}" -eq 0 ]; exit $?
fi
mkdir -p "$RES" "$LOGS" "$TMP" || exit 2

# ---------------------------------------------------------------- run
exec 9> "$LOGS/run.lock"
if command -v flock > /dev/null && ! flock -n 9; then
  echo "run_all.sh: another run_all.sh is already working on $RES" >&2; exit 2
fi
exec 8> "$TMP/run_all.lock"
if command -v flock > /dev/null; then
  if ! flock -n 8; then
    echo "run_all.sh: another run_all.sh uses the scratch directory $TMP; give this one another TMP" >&2; exit 2
  fi
  # what a run that was killed left behind: a restored copy of a large log would otherwise stay on the disk
  rm -rf "$TMP"/hccbench_* "$TMP"/ablation_* "$TMP"/hccscale_*
fi
export TMPDIR="$TMP"                       # for the small temporary files of the scripts and of the test suite
exec 3>&1                                 # a job's output goes to a file; the message of the trap must not
trap 'say "interrupted; start the same command again to continue" >&3; rm -f "$LOGS/last_output.txt"; exit 130' INT TERM
say "run_all.sh run: results in $RES, scratch in $TMP, interpreter $PY"

# ---- env
sets=()
for v in REPS REPS_SMALL REPS_SLOW SLOW_S REPS_HUGE REPS_ABLATION REPS_SCALING THREADS; do sets+=(--set "$v=${!v}"); done
[ "$SMOKE" = 1 ] && sets+=(--set SMOKE=1)
[ "$FULL" = 1 ] && sets+=(--set FULL=1)
[ "${ENV_CHANGE:-0}" = 1 ] && sets+=(--allow-change)
[ "$SMOKE" = 1 ] && PROVISIONAL=1
"$PY" -B "$HERE/bench.py" --write-env "$RES/env.json" --new "$HCCLOG" --provisional "${PROVISIONAL:-1}" "${sets[@]}" > "$LOGS/env.log" 2>&1
rc=$?
sed 's/^/    /' "$LOGS/env.log"
if [ "$rc" != 0 ]; then say "env.json could not be written (see above): nothing was measured"; exit 2; fi

# ---- tests
if [ "$TESTS" = 1 ] && [ -f "$ROOT/tests/test_roundtrip.py" ]; then
  say "tests"
  run_job tests "" "$PY" -B "$ROOT/tests/test_roundtrip.py" || fail tests "the test suite of hcclog.py failed, see $LOGS/tests.log"
fi

# ---- datasets: size and SHA-256; a log that is not the published file is not measured
MEASURE=()
: > "$LOGS/datasets.tsv"
for ds in "${NAMES[@]}"; do
  f="$DATA/${FILE[$ds]}"
  if [ ! -f "$f" ]; then
    left "$ds: $f does not exist (see benchmarks/download_datasets.sh)"; continue
  fi
  size=$(stat -c %s "$f"); stamp="$size $(stat -c %Y "$f")"; marker="$LOGS/dataset_$ds.txt"
  if [ -f "$marker" ] && [ "$(sed -n 1p "$marker")" = "$stamp" ]; then
    sha=$(sed -n 2p "$marker")
  else
    say "datasets: SHA-256 of ${FILE[$ds]} ($size bytes)"
    lock=$(lock_of "$ds")
    sha=$(if [ -n "$lock" ]; then flock "$lock" "$PY" -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import bench; print(bench.sha256(sys.argv[2]))' "$HERE" "$f"
          else "$PY" -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import bench; print(bench.sha256(sys.argv[2]))' "$HERE" "$f"; fi)
    [ -n "$sha" ] || { fail datasets "$ds: could not read $f"; continue; }
    printf '%s\n%s\n' "$stamp" "$sha" > "$marker"
  fi
  ok=true
  if [ -n "${BYTES[$ds]}" ] && [ "$size" != "${BYTES[$ds]}" ]; then ok=false; fi
  if [ -n "${SHA[$ds]}" ] && [ "$sha" != "${SHA[$ds]}" ]; then ok=false; fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ds" "${FILE[$ds]}" "${TIER[$ds]}" "$size" "$sha" "${BYTES[$ds]:--}" "${SHA[$ds]:--}" "$ok" >> "$LOGS/datasets.tsv"
  if [ "$ok" = false ] && [ "${ALLOW_OTHER_DATA:-0}" != 1 ]; then
    fail datasets "$ds: $f has $size bytes and SHA-256 $sha, the published file ${BYTES[$ds]} bytes and ${SHA[$ds]}: not measured"
    continue
  fi
  MEASURE+=("$ds")
done
"$PY" -B -c 'import json, sys
out = {}
for line in open(sys.argv[1]):
    name, file, tier, size, sha, want_size, want_sha, ok = line.rstrip("\n").split("\t")
    out[name] = {"file": file, "tier": tier, "bytes": int(size), "sha256": sha, "is_the_published_file": ok == "true"}
    if want_sha != "-":
        out[name]["published"] = {"bytes": int(want_size), "sha256": want_sha}
json.dump(out, open(sys.argv[2], "w"), indent=1, sort_keys=True)
open(sys.argv[2], "a").write("\n")' "$LOGS/datasets.tsv" "$RES/datasets.json" || fail datasets "datasets.json could not be written"
say "datasets: ${MEASURE[*]:-none}"

# ---- sweep, pieces, ablation, scaling: log by log
for ds in ${MEASURE[@]+"${MEASURE[@]}"}; do
  f="$DATA/${FILE[$ds]}"; tier=${TIER[$ds]}; lock=$(lock_of "$ds"); size=$(stat -c %s "$f")
  if ! room $(( size + size / 2 )); then
    left "$ds: $TMP has no room for a restored copy and an archive of it ($(( (size + size / 2) >> 20 )) MiB)"; continue
  fi
  usable "$ds" "$(sweep_jobs "$ds")"; jobs="$USABLE"
  if [ "$(gp_file "$ds")" = "$RES/sweep_$ds.jsonl" ]; then
    sweep "sweep_$ds" "$ds" "$RES/sweep_$ds.jsonl" "$jobs"
  else
    sweep "sweep_$ds" "$ds" "$RES/sweep_$ds.jsonl" "$(part hcclog "$jobs")"
    sweep "sweep_${ds}_gp" "$ds" "$(gp_file "$ds")" "$(part other "$jobs")"
  fi
  has_pieces "$ds" && sweep "pieces_$ds" "$ds" "$RES/sweep_$ds.jsonl" "$(pieces_jobs)"

  if [ "$tier" != huge ]; then
    step="ablation_$ds"; out="$RES/ablation_$ds.json"
    todo=$("$PY" -B "$HERE/ablation.py" "$HCCLOG" "$f" "$out" --reps "$REPS_ABLATION" --todo)
    if [ -n "$todo" ]; then
      say "$step: $(wc -w <<< "$todo") settings to measure, $REPS_ABLATION repetition(s)"
      for i in $todo; do
        run_job "$step" "$lock" "$PY" -B "$HERE/ablation.py" "$HCCLOG" "$f" "$out" --reps "$REPS_ABLATION" --resume \
                --index "$i" --tmp "$TMP"
        [ $? = 2 ] && break
      done
    fi
    missing=$("$PY" -B "$HERE/ablation.py" "$HCCLOG" "$f" "$out" --reps "$REPS_ABLATION" --todo 2>> "$LOGS/$step.log") || missing="?"
    if [ -n "$missing" ]; then
      fail "$step" "$(wc -w <<< "$missing") setting(s) could not be measured, see the end of $LOGS/$step.log"
    elif "$PY" -B "$HERE/ablation.py" "$HCCLOG" "$f" "$out" --reps "$REPS_ABLATION" --resume >> "$LOGS/$step.log" 2>&1; then
      [ -z "$todo" ] && say "$step: complete"        # with nothing left to measure the call above only gives the verdict
    else
      fail "$step" "a setting was not restored exactly, or the file is of another input, see the end of $LOGS/$step.log"
    fi
  fi

  if has_pieces "$ds"; then
    for pair in ":" "_c${CHUNK}j$THREADS:--chunk-mb $CHUNK --jobs $THREADS"; do
      suffix=${pair%%:*}; opts=${pair#*:}; step="scaling_$ds$suffix"; out="$RES/$step.json"
      sc=("$PY" -B "$HERE/scaling.py" --name "$ds" --input "$f" --out "$out" --new "$HCCLOG" --reps "$REPS_SCALING" --opts "$opts")
      if ! room $(( size * 2 + size / 2 )); then left "$step: $TMP has no room for a prefix and a restored copy"; continue; fi
      todo=$("${sc[@]}" --fractions "${FRACTIONS// /,}" --todo 2>> "$LOGS/$step.log") || { fail "$step" "$(basename "$out") cannot be continued, see $LOGS/$step.log"; continue; }
      if [ -z "$todo" ]; then say "$step: complete"; continue; fi
      say "$step: $(wc -w <<< "$todo") prefixes to measure, $REPS_SCALING repetition(s)"
      bad=0
      for fr in $todo; do
        run_job "$step" "$lock" "${sc[@]}" --fractions "$fr" --resume --tmp "$TMP" || bad=1
      done
      [ "$bad" = 0 ] || fail "$step" "a prefix was not measured or not restored exactly, see $LOGS/$step.log"
    done
  fi
done

# ---- the other experiments: scripts of their own, called as their documentation says
if [ "$OPTIONAL" = 1 ]; then
  for ds in ${MEASURE[@]+"${MEASURE[@]}"}; do
    [ "${TIER[$ds]}" = huge ] && continue            # these experiments keep the log, or tools that copy it, in memory
    f="$DATA/${FILE[$ds]}"; lock=$(lock_of "$ds")
    [ -f "$HERE/logtools.py" ] && logtools "$ds" "$f" "$lock"
    has_newer "$ds" && logtools "$ds" "$f" "$lock" newer
    if [ -f "$HERE/field_stats.py" ] && ! held 'field_stats*.json' "$ds"; then
      if [ "$HAVE_NUMPY" = 1 ]; then
        other "field_stats_$ds" "$lock" "$PY" -B "$HERE/field_stats.py" --out "$RES/field_stats.json" --txt "$RES/field_stats.txt" \
              --tool "$HCCLOG" "$ds=$f"
      else left "field_stats.py: $PY has no module numpy"; fi
    fi
    if [ -f "$HERE/merge_probe.py" ] && ! held 'merge_probe*.json' "${FILE[$ds]}"; then
      orders=(); [ "$(stat -c %s "$f")" -lt "$SMALL_BYTES" ] && orders=(--orders 60)      # seconds on a small log, hours on a large one
      other "merge_probe_$ds" "$lock" "$PY" -B "$HERE/merge_probe.py" "$ROOT" "$f" --json "$RES/merge_probe_$ds.json" ${orders[@]+"${orders[@]}"}
    fi
    if [ -f "$ROOT/paper/composition.py" ] && ! held 'composition*.json' "$ds"; then
      other "composition_$ds" "$lock" "$PY" -B "$ROOT/paper/composition.py" "$ROOT" "$RES/composition_$ds.json" "$ds=$f"
    fi
  done
  small=""; fp=""; base=""
  for ds in ${MEASURE[@]+"${MEASURE[@]}"}; do
    case "$ds" in ds2_apache) base="$DATA/${FILE[$ds]}"; small+=" $ds=$base" ;;
                  ds3_nasa_aug95) small+=" $ds=$DATA/${FILE[$ds]}:40000000" ;;
                  ds_fp) fp="$DATA/${FILE[$ds]}"; small+=" $ds=$fp" ;; esac
  done
  if [ -f "$RES/fidelity.json" ]; then             # complete; what it found is said at every start
    "$PY" -B -c 'import json, sys
s = json.load(open(sys.argv[1]))["summary"]
sys.exit(any(n["all"].get("exact") != n["all"]["files"] for c, n in s.items() if c.startswith("hcclog")))' "$RES/fidelity.json" ||
      fail fidelity "HCCLog did not restore every test file exactly, see $RES/fidelity.txt (remove fidelity.json to repeat the test)"
  elif [ -f "$HERE/fidelity.py" ] && [ -n "$base" ]; then
    fd=("$PY" -B "$HERE/fidelity.py" --base "$base" --out "$RES" --tmp "$TMP/fidelity")
    [ -n "$LOCK" ] && fd+=(--lock "$LOCK")         # for the runs of LogReducer, which need 1.8 GB each
    other fidelity "" "${fd[@]}"
  fi
  if [ -f "$HERE/payload_backends.py" ] && [ -n "$fp" ] && ! held 'payload_backends_fp*.json' "$(basename "$fp")"; then
    if [ -n "$PPMD_MAX" ]; then
      other payload_backends "$LOCK_SMALL" "$PY" -B "$HERE/payload_backends.py" "$ROOT" "$fp" --json "$RES/payload_backends_fp.json" --tmp "$TMP"
    else left "payload_backends.py: no 7-Zip program is installed"; fi
  fi
  if [ -f "$HERE/verbatim_probe.py" ] && [ -n "$small" ] && ! ls "$RES"/verbatim*.json > /dev/null 2>&1; then
    # shellcheck disable=SC2086
    other verbatim "$LOCK_SMALL" "$PY" -B "$HERE/verbatim_probe.py" "$HCCLOG" "$RES/verbatim.json" $small --tmp "$TMP"
  fi
  alike=(); middle=()
  for ds in ${MEASURE[@]+"${MEASURE[@]}"}; do
    case "${TIER[$ds]}" in large|huge) ;; *) alike+=("$ds=$DATA/${FILE[$ds]}"); middle+=("$DATA/${FILE[$ds]}") ;; esac
  done
  if [ -f "$HERE/payload_backends.py" ] && [ "${#middle[@]}" -gt 0 ] && [ ! -s "$RES/payload_backends_zpaq.json" ]; then
    if [ "$HAVE_ZPAQ" = 1 ]; then
      other payload_backends_zpaq "$LOCK_SMALL" "$PY" -B "$HERE/payload_backends.py" "$ROOT" "${middle[@]}" --backends zpaq --payload-only \
            --json "$RES/payload_backends_zpaq.json" --tmp "$TMP"
    else left "payload_backends.py with zpaq: no zpaq program (bash benchmarks/download_datasets.sh zpaq builds it)"; fi
  fi
  if [ -f "$HERE/similar_lines.py" ] && [ "${#alike[@]}" -gt 0 ] && ! ls "$RES"/similar_lines*.json > /dev/null 2>&1; then
    if [ "$HAVE_NUMPY" = 1 ]; then
      other similar_lines "$LOCK_SMALL" "$PY" -B "$HERE/similar_lines.py" --out "$RES/similar_lines.json" "${alike[@]}"
    else left "similar_lines.py: $PY has no module numpy"; fi
  fi
fi

# ---- summary and report
summaries
rm -f "$TMP/run_all.lock"; rmdir "$TMP/logtools" "$TMP/fidelity" "$TMP" 2> /dev/null
for x in ${LEFT[@]+"${LEFT[@]}"}; do say "left out: $x"; done
if [ "${#FAILED[@]}" -gt 0 ]; then
  for x in "${FAILED[@]}"; do say "failed: $x"; done
  say "${#FAILED[@]} step(s) failed. Their logs are in $LOGS; start the script again to try them once more."
  exit 1
fi
if [ "${#LEFT[@]}" -gt 0 ]; then say "done, except for what was left out (see above)"; else say "done: every step is complete"; fi
exit 0
