#!/usr/bin/env bash
# =====================================================================================================
# Runs the whole evaluation of the HCCLog article on one Linux machine.
#
#   bash benchmarks/run_all.sh            run everything; safe to re-run: steps that finished are skipped
#   bash benchmarks/run_all.sh status     which steps are done / failed, and the last log lines
#   bash benchmarks/run_all.sh stop       stop a running instance (run it again later to continue)
#   bash benchmarks/run_all.sh summary    rebuild the summaries from whatever results exist so far
#
# Optional settings (environment variables):
#   DATA=/dir        directory holding the datasets, named as download_datasets.sh names them:
#                    ds1_access.log  ds2_apache_logs.txt  ds3_nasa_aug95.log  ds4_nasa_jul95.log
#                    (default: benchmarks/data; missing files are downloaded there once)
#   RUN=/dir         where everything is written (default: benchmarks/run)
#   NEW=/path/hcclog.py   the tool under test (default: ../hcclog.py, HCCLog 3.0)
#   OLD=/path/hcclog.py   the previous release, for the comparison rows (default: baseline/hcclog_v2_0_1.py)
#   SKIP_DS1=1       leave the 3.5 GB log out
#   SLOW=1           also run the slowest settings on the 3.5 GB log (zstd 22, xz 9e, brotli 11, long-window zstd)
#   SMOKE=1          tiny job lists: a test of this script itself, a few minutes
#   PYFLAGS="..."    extra interpreter flags for every Python call (normally empty)
#
# Needs python3 with venv and pip; the 7-Zip rows also need a 7z program (sudo apt install -y p7zip-full).
# Nothing outside RUN is modified, except the dataset download into DATA.
#
# A full run takes five to six hours on the machine described in results/paper-2026-11/env.txt and needs about
# 14 GB of free RAM for the 3.5 GB log (HCCLog 2.0.1 alone uses 10 GB); steps that do not fit are skipped and
# reported. Afterwards:
#   python3 paper/derive_numbers.py benchmarks/run/results paper/tables.json     # Tables 2-5 and quoted numbers
#   python3 paper/make_figures.py   benchmarks/run/results paper                 # Figures 2 and 3
# =====================================================================================================
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
RUN="${RUN:-$HERE/run}"
CMD="${1:-run}"
mkdir -p "$RUN"
RUN="$(cd "$RUN" && pwd)"
RES="$RUN/results"; LOGS="$RUN/logs"; DONE="$RUN/done"; TMPD="$RUN/tmp"
mkdir -p "$RES" "$LOGS" "$DONE" "$TMPD"
export TMPDIR="$TMPD"
export BENCH_PYFLAGS="${PYFLAGS:-}"
V201_SHA=254005da7d8f412192f4114044a94aa35bcf1069d908a501a8b05c475b7139f0   # sha256 of hcclog.py, release 2.0.1

# ---- job lists ---------------------------------------------------------------------------------------
# General-purpose compressors (in-process, one thread) and HCCLog 2.0.1 (hcclog=...); see bench.py, codec.py
JOBS_ALL="hcclog=cli,hcclog=3,hcclog=19,gzip=1,gzip=6,gzip=9,bzip2=9,zstd=1,zstd=3,zstd=10,zstd=15,zstd=19,zstd=22,zstd=19L27,zstd=22L27,xz=0,xz=3,xz=6,xz=9,xz=9e,ppmd=H:6:16,ppmd=H:8:256,ppmd=H:16:1024,ppmd=H:32:1024,ppmd=I:8:256,brotli=5,brotli=9,brotli=11"
JOBS_FAST="hcclog=cli,hcclog=3,hcclog=19,gzip=1,gzip=6,gzip=9,bzip2=9,zstd=1,zstd=3,zstd=10,zstd=15,xz=0,xz=3,ppmd=H:6:16,ppmd=H:8:256,ppmd=H:16:1024,ppmd=H:32:1024,ppmd=I:8:256,brotli=5,brotli=9"
JOBS_SLOW="zstd=19,zstd=22,zstd=19L27,zstd=22L27,xz=6,xz=9,xz=9e,brotli=11"
# 3.5 GB log: one job per step, most informative first, so an early stop still leaves the key numbers
DS1_CORE="hcclog=cli zstd=10 ppmd=H:8:256 ppmd=H:8:1024 ppmd=H:32:1024 bzip2=9 gzip=6 gzip=9 xz=6 hcclog=19 hcclog=3 zstd=19 ppmd=H:6:16 ppmd=H:16:1024 gzip=1 zstd=1 zstd=3 zstd=15 xz=0 xz=3 brotli=5 brotli=9"
DS1_SLOW="zstd=19L27 xz=9e zstd=22 zstd=22L27 brotli=11"
REPS_SMALL=5; REPS_MID=3
# HCCLog 3.0 (hcclog3=...), with HCCLog 2.0.1 and Zstandard level 10 measured again in the same session
V3_JOBS="hcclog3=cli,hcclog3=zstd:3,hcclog3=zstd:19,hcclog3=xz:6,hcclog=cli,zstd=10"
V3_DS1="hcclog3=zstd:19 hcclog3=xz:6 hcclog3=xz:9 hcclog3=zstd:3 hcclog=cli zstd=10"
V3_SCALE_SMALL="hcclog3=cli/c32/j1,hcclog3=cli/c32/j2,hcclog3=cli/c32/j4"
NCPU=$(nproc 2> /dev/null || echo 1); [ "$NCPU" -gt 16 ] && NCPU=16
JMAX=$NCPU; [ "$JMAX" -gt 8 ] && JMAX=8
V3_SCALE_DS1="hcclog3=cli/c256/j1 hcclog3=cli/c256/j2 hcclog3=cli/c256/j4 hcclog3=cli/c256/j$JMAX hcclog3=cli/c256/j$NCPU hcclog3=cli/c512/j$JMAX hcclog3=cli/c1024/j4 hcclog3=cli/c64/j$JMAX"
Z7_SMALL="lzma2:5,lzma2:9,ppmd:8:256,ppmd:32:1024"; Z7_MID="lzma2:9,ppmd:8:256,ppmd:32:1024"; Z7_DS1="ppmd:32:1024,lzma2:9:mt"
ABLATION_ONLY=""
if [ "${SMOKE:-0}" = 1 ]; then    # tiny lists, only for testing this script itself
  JOBS_ALL="hcclog=cli,hcclog=19,zstd=10,xz=0,ppmd=H:8:256"; JOBS_FAST="hcclog=cli,zstd=10,ppmd=H:8:256"; JOBS_SLOW="xz=0"
  DS1_CORE="hcclog=cli zstd=10 ppmd=H:8:256"; DS1_SLOW="zstd=3L27"; REPS_SMALL=2; REPS_MID=1
  V3_JOBS="hcclog3=cli,hcclog3=xz:6,hcclog=cli,zstd=10"; V3_DS1="hcclog3=zstd:3 zstd=10"; V3_SCALE_SMALL="hcclog3=cli/c1/j2"
  V3_SCALE_DS1="hcclog3=cli/c1/j1 hcclog3=cli/c1/j2"; Z7_SMALL="ppmd:8:256"; Z7_MID="ppmd:8:256"; Z7_DS1="ppmd:8:256"
  ABLATION_ONLY="columns only,= default,size: integer,all encoders"
fi

DS_KEYS=(ds2 ds3 ds4 ds1)
declare -A DS_NAME=([ds1]=ds1_kaggle [ds2]=ds2_apache [ds3]=ds3_nasa_aug95 [ds4]=ds4_nasa_jul95)
declare -A DS_FILE=([ds1]=ds1_access.log [ds2]=ds2_apache_logs.txt [ds3]=ds3_nasa_aug95.log [ds4]=ds4_nasa_jul95.log)
declare -A DS_SIZE=([ds1]=3502440823 [ds2]=2370789 [ds3]=167813770 [ds4]=205242368)
declare -A DS_PATH=()            # filled in for the datasets that are present

# ---- helpers -----------------------------------------------------------------------------------------
log() { echo "[$(date '+%F %T')] $*" | tee -a "$LOGS/run.log"; }
die() { log "ERROR: $*"; exit 1; }
san() { echo "$1" | tr '=:/' '___'; }
fsize() { stat -L -c %s "$1"; }
mem_avail_gb() { awk '/MemAvailable/ {printf "%d", $2 / 1048576}' /proc/meminfo; }
have() { [ -n "${DS_PATH[$1]:-}" ]; }

have_mem() {   # have_mem <dataset key> <RAM needed as a multiple of the file size, x10> <what>
  local need have_gb
  need=$(( $(fsize "${DS_PATH[$1]}") * $2 / 10 / 1073741824 + 3 ))
  have_gb=$(mem_avail_gb)
  if [ "$have_gb" -lt "$need" ]; then
    log "SKIP  $3: needs about ${need} GB of free RAM, ${have_gb} GB available"
    return 1
  fi
}

step() {       # step <name> <command...>: run once, remember success, never abort the whole run
  local name="$1" t0=$SECONDS; shift
  if [ -e "$DONE/$name" ]; then log "skip  $name (already done)"; return 0; fi
  log "start $name"
  if "$@" > "$LOGS/$name.log" 2>&1; then
    touch "$DONE/$name"; rm -f "$DONE/$name.FAILED"
    log "done  $name ($((SECONDS - t0)) s)"
  else
    touch "$DONE/$name.FAILED"
    log "FAIL  $name ($((SECONDS - t0)) s) - see $LOGS/$name.log"
  fi
}

# ---- set-up ------------------------------------------------------------------------------------------
pick_python() {      # for 'status' / 'summary' without a full set-up
  if [ -x "$RUN/venv/bin/python" ]; then PY=("$RUN/venv/bin/python"); else PY=(python3); fi
  # shellcheck disable=SC2206
  [ -n "$BENCH_PYFLAGS" ] && PY+=($BENCH_PYFLAGS)
  return 0
}

setup_python() {
  command -v python3 > /dev/null 2>&1 || die "python3 not found. Run:  sudo apt install -y python3 python3-venv python3-pip"
  if [ ! -x "$RUN/venv/bin/python" ]; then
    log "creating a virtualenv in $RUN/venv"
    python3 -m venv "$RUN/venv" >> "$LOGS/setup.log" 2>&1 \
      || die "cannot create a virtualenv. Run:  sudo apt install -y python3-venv   (details: $LOGS/setup.log)"
  fi
  if ! "$RUN/venv/bin/python" -c "import zstandard, brotli, pyppmd" > /dev/null 2>&1; then
    log "installing zstandard, brotli, pyppmd into the virtualenv"
    if ! "$RUN/venv/bin/python" -m pip install -q "zstandard==0.25.0" "brotli==1.2.1" "pyppmd==1.3.1" >> "$LOGS/setup.log" 2>&1; then
      log "the pinned versions are not available for this Python - installing the latest ones (sizes may differ slightly)"
      "$RUN/venv/bin/python" -m pip install -q zstandard brotli pyppmd >> "$LOGS/setup.log" 2>&1 \
        || die "pip install failed (details: $LOGS/setup.log)"
    fi
  fi
  pick_python
}

setup_code() {
  NEW="${NEW:-$REPO/hcclog.py}"; OLD="${OLD:-$HERE/baseline/hcclog_v2_0_1.py}"
  [ -f "$NEW" ] || die "hcclog.py not found: $NEW"
  [ -f "$OLD" ] || die "the previous release was not found: $OLD"
  NEW="$(cd "$(dirname "$NEW")" && pwd)/$(basename "$NEW")"
  OLD="$(cd "$(dirname "$OLD")" && pwd)/$(basename "$OLD")"
  log "tool under test: $("${PY[@]}" "$NEW" --version 2>&1 | head -n 1) ($NEW)"
  if [ "$(sha256sum "$OLD" | cut -d' ' -f1)" = "$V201_SHA" ]; then
    log "previous release: hcclog.py 2.0.1 (sha256 matches)"
  else
    log "WARNING: $OLD differs from release 2.0.1 - the comparison rows will not match the article"
  fi
}

setup_data() {
  local k f sz missing=0
  DATA="${DATA:-$HERE/data}"
  for k in "${DS_KEYS[@]}"; do [ -f "$DATA/${DS_FILE[$k]}" ] || missing=1; done
  if [ "$missing" = 1 ] && [ "$DATA" = "$HERE/data" ] && [ ! -e "$DONE/download_tried" ]; then
    log "datasets missing in $DATA - running download_datasets.sh (about 320 MB to download, 3.7 GB on disk)"
    bash "$HERE/download_datasets.sh" > "$LOGS/download.log" 2>&1 \
      || log "the download did not finish cleanly (details: $LOGS/download.log); continuing with the files that are there. Delete $DONE/download_tried to try again."
    touch "$DONE/download_tried"
  fi
  for k in "${DS_KEYS[@]}"; do
    f="$DATA/${DS_FILE[$k]}"
    if [ "$k" = ds1 ] && [ "${SKIP_DS1:-0}" = 1 ]; then log "dataset ds1: left out on request (SKIP_DS1=1)"; continue; fi
    if [ -f "$f" ]; then
      sz=$(fsize "$f"); DS_PATH[$k]="$f"
      if [ "$sz" = "${DS_SIZE[$k]}" ]; then log "dataset $k: ${DS_FILE[$k]}, $sz bytes, same as in the article"
      else log "WARNING dataset $k: ${DS_FILE[$k]} has $sz bytes, the article's file has ${DS_SIZE[$k]}"; fi
    else
      log "dataset $k: MISSING ($f) - its steps are skipped. Put the file there and run this script again."
    fi
  done
  [ "${#DS_PATH[@]}" -gt 0 ] || die "no dataset found in $DATA"
}

machine_info() {
  local k s largest=0 need free_gb
  for k in "${DS_KEYS[@]}"; do have "$k" && { s=$(fsize "${DS_PATH[$k]}"); [ "$s" -gt "$largest" ] && largest=$s; }; done
  log "machine: $(nproc) cores, $(mem_avail_gb) GB RAM available"
  free_gb=$(df -Pk "$RUN" | awk 'NR==2 {printf "%d", $4 / 1048576}')
  need=$(( largest * 3 / 1073741824 + 3 ))
  [ "$free_gb" -lt "$need" ] && log "WARNING: only ${free_gb} GB of disk free in $RUN; about ${need} GB may be needed for temporary files"
  return 0
}

env_info() {
  {
    echo "date: $(date '+%F %T %z')"
    echo "kernel: $(uname -srm)"
    ( . /etc/os-release 2> /dev/null && echo "os: ${PRETTY_NAME:-unknown}" )
    echo "settings: SLOW=${SLOW:-0} SKIP_DS1=${SKIP_DS1:-0} SMOKE=${SMOKE:-0}"
    echo "--- cpu"; lscpu 2> /dev/null | grep -E '^(Model name|CPU\(s\)|Thread|Core|Socket|CPU max MHz|L2 cache|L3 cache|Hypervisor)'
    echo "--- memory"; free -h
    echo "--- disk (run directory)"; df -h "$RUN" | tail -n 1
    echo "--- python"; "${PY[@]}" -VV; "${PY[@]}" -m pip freeze 2> /dev/null
    echo "--- hcclog"
    echo "tool under test: $("${PY[@]}" "$NEW" --version 2>&1 | head -n 1)  sha256 $(sha256sum "$NEW" | cut -d' ' -f1)"
    echo "previous release: sha256 $(sha256sum "$OLD" | cut -d' ' -f1)  (2.0.1 is $V201_SHA)"
    echo "7z: $( (7z 2> /dev/null || 7zz 2> /dev/null || 7za 2> /dev/null) | grep -m1 7-Zip || echo 'not installed')"
    git -C "$REPO" rev-parse HEAD 2> /dev/null | sed 's/^/commit /'
    echo "--- datasets"
    local k; for k in "${DS_KEYS[@]}"; do have "$k" && echo "${DS_NAME[$k]}  $(fsize "${DS_PATH[$k]}") bytes  (article: ${DS_SIZE[$k]})"; done
  } > "$RES/env.txt" 2>&1
}

# ---- the individual jobs (each one is called through `step`) -----------------------------------------
do_tests() { "${PY[@]}" "$REPO/tests/test_roundtrip.py"; }
do_bench() {      # <step name> <dataset key> <jobs> <repetitions>
  local out="$RES/sw_$1.jsonl"
  rm -f "$out"
  "${PY[@]}" "$HERE/bench.py" --new "$NEW" --old "$OLD" --name "${DS_NAME[$2]}" \
      --input "${DS_PATH[$2]}" --out "$out" --jobs "$3" --reps "$4" --tmp "$TMPD"
}
do_7z() {         # <step name> <dataset key> <jobs> <repetitions>
  local out="$RES/sw_$1.jsonl"
  rm -f "$out"
  "${PY[@]}" "$HERE/sevenzip.py" --name "${DS_NAME[$2]}" --input "${DS_PATH[$2]}" --out "$out" --jobs "$3" --reps "$4" --tmp "$TMPD"
}
do_ablation() {   # <dataset key> <settings run at the same time>
  "${PY[@]}" "$HERE/ablation.py" "$NEW" "${DS_PATH[$1]}" "$RES/ablation_${DS_NAME[$1]}.json" --workers "$2" --tmp "$TMPD" \
      ${ABLATION_ONLY:+--only "$ABLATION_ONLY"}
}
check_log() { "${PY[@]}" "$HERE/check_sizes.py" --brief "$RES"/sw_*.jsonl 2> /dev/null | while read -r l; do log "$l"; done; }

# ---- 1. general-purpose compressors and HCCLog 2.0.1 --------------------------------------------------
lane_baselines() {
  local k j s
  have ds2 && have_mem ds2 35 "sweep ds2" && step sweep_ds2 do_bench sweep_ds2 ds2 "$JOBS_ALL" "$REPS_SMALL"
  have ds3 && have_mem ds3 35 "sweep ds3" && step sweep_ds3_fast do_bench sweep_ds3_fast ds3 "$JOBS_FAST" "$REPS_MID"
  check_log
  if have ds1 && have_mem ds1 35 "sweep ds1 (3.5 GB log)"; then
    for j in $DS1_CORE; do s="sweep_ds1_$(san "$j")"; step "$s" do_bench "$s" ds1 "$j" 1; done
    check_log
  fi
  have ds4 && have_mem ds4 35 "sweep ds4" && step sweep_ds4_fast do_bench sweep_ds4_fast ds4 "$JOBS_FAST" "$REPS_MID"
  for k in ds3 ds4; do
    have "$k" && have_mem "$k" 35 "slow sweep $k" && step "sweep_${k}_slow" do_bench "sweep_${k}_slow" "$k" "$JOBS_SLOW" 1
  done
  if [ "${SLOW:-0}" = 1 ] && have ds1 && have_mem ds1 35 "slow sweep ds1"; then
    for j in $DS1_SLOW; do s="sweep_ds1_$(san "$j")"; step "$s" do_bench "$s" ds1 "$j" 1; done
  fi
  return 0
}

# ---- 2. HCCLog 3.0: back-ends, pieces and processes; 7-Zip ---------------------------------------------
lane_v3() {
  local k j s reps
  for k in ds2 ds3 ds4; do
    have "$k" || continue
    reps=$REPS_MID; [ "$k" = ds2 ] && reps=$REPS_SMALL
    have_mem "$k" 35 "HCCLog 3.0, $k" && step "v3_sweep_$k" do_bench "v3_sweep_$k" "$k" "$V3_JOBS" "$reps"
  done
  check_log
  if have ds1 && have_mem ds1 15 "HCCLog 3.0, ds1 (3.5 GB log)"; then
    step v3_ds1_hcclog3_cli do_bench v3_ds1_hcclog3_cli ds1 "hcclog3=cli" "$REPS_MID"
    for j in $V3_DS1 $(echo "$V3_SCALE_DS1" | tr ' ' '\n' | awk '!seen[$0]++'); do
      s="v3_ds1_$(san "$j")"
      case "$j" in hcclog3=*) ;; *) have_mem ds1 35 "$j on ds1" || continue ;; esac   # the reference rows need more RAM
      step "$s" do_bench "$s" ds1 "$j" 1
    done
  fi
  have ds4 && step v3_scale_ds4 do_bench v3_scale_ds4 ds4 "$V3_SCALE_SMALL" "$REPS_MID"
  if command -v 7z > /dev/null 2>&1 || command -v 7zz > /dev/null 2>&1 || command -v 7za > /dev/null 2>&1; then
    have ds2 && step sevenzip_ds2 do_7z sevenzip_ds2 ds2 "$Z7_SMALL" "$REPS_MID"
    for k in ds3 ds4; do have "$k" && step "sevenzip_$k" do_7z "sevenzip_$k" "$k" "$Z7_MID" 1; done
    have ds1 && step sevenzip_ds1 do_7z sevenzip_ds1 ds1 "$Z7_DS1" 1
  else
    log "NOTE: 7z is not installed - the 7-Zip rows are skipped (sudo apt install -y p7zip-full, then run again)"
  fi
  return 0
}

# ---- 3. ablation (sizes only, so several settings may run at the same time) ----------------------------
ablation_workers() {   # <dataset key> -> how many settings fit side by side (at most 4)
  local w m
  w=$(( $(nproc) / 2 )); [ "$w" -gt 4 ] && w=4
  m=$(( $(mem_avail_gb) * 1073741824 / ( $(fsize "${DS_PATH[$1]}") * 2 + 1073741824 ) ))
  [ "$m" -lt "$w" ] && w=$m
  [ "$w" -lt 1 ] && w=1
  echo "$w"
}
lane_ablation() {
  local k
  for k in ds2 ds3 ds4 ds1; do
    have "$k" && have_mem "$k" 15 "ablation $k" && step "ablation_$k" do_ablation "$k" "$(ablation_workers "$k")"
  done
  return 0
}

# ---- status / stop / summary --------------------------------------------------------------------------
descendants() { local c; for c in $(pgrep -P "$1" 2> /dev/null); do echo "$c"; descendants "$c"; done; }
running_pid() { local p; p=$(cat "$RUN/pid" 2> /dev/null) && [ -n "$p" ] && kill -0 "$p" 2> /dev/null && echo "$p"; }
stop_run() {
  local p all
  p=$(running_pid) || { echo "no run_all.sh is running in $RUN"; return 0; }
  all="$p $(descendants "$p" | tr '\n' ' ')"
  # shellcheck disable=SC2086
  kill -TERM $all 2> /dev/null
  echo "stopped (run 'bash benchmarks/run_all.sh' again to continue where it left off)"
}

status() {
  echo "run directory: $RUN"
  if running_pid > /dev/null; then echo "state: RUNNING (pid $(running_pid))"; else echo "state: not running"; fi
  echo "done:";   ls "$DONE" 2> /dev/null | grep -v -e '\.FAILED$' -e '^download_tried$' | sed 's/^/  /'
  echo "FAILED:"; ls "$DONE" 2> /dev/null | grep '\.FAILED$' | sed 's/\.FAILED$//; s/^/  /'
  echo "last log lines:"; tail -n 12 "$LOGS/run.log" 2> /dev/null | sed 's/^/  /'
}

summary() {
  local f
  rm -f "$RES/sweep_all.jsonl"
  cat "$RES"/sw_*.jsonl > "$RES/sweep_all.jsonl" 2> /dev/null
  if [ -s "$RES/sweep_all.jsonl" ]; then
    "${PY[@]}" "$HERE/summarize.py" "$RES/sweep_all.jsonl" --csv "$RES/sweep_all.csv" > "$RES/summary_sweep.txt" 2>&1
    "${PY[@]}" "$HERE/check_sizes.py" "$RES/sweep_all.jsonl" > "$RES/check_sizes.txt" 2>&1
  fi
  : > "$RES/summary_ablation.txt"
  for f in "$RES"/ablation_*.json; do
    [ -f "$f" ] && "${PY[@]}" "$HERE/show_ablation.py" "$f" >> "$RES/summary_ablation.txt" 2>&1
  done
  [ -f "$LOGS/tests.log" ] && cp "$LOGS/tests.log" "$RES/tests.txt"
  status > "$RES/status.txt"
  log "summaries written to $RES (sweep_all.csv, summary_sweep.txt, summary_ablation.txt, check_sizes.txt)"
}

# ---- main ---------------------------------------------------------------------------------------------
on_signal() {
  trap - INT TERM
  log "interrupted - run 'bash benchmarks/run_all.sh' again to continue where it left off"
  # shellcheck disable=SC2046
  kill -TERM $(descendants $$) 2> /dev/null
  exit 130
}

case "$CMD" in
  status)  status ;;
  stop)    stop_run ;;
  summary) pick_python; summary ;;
  run)
    if command -v flock > /dev/null 2>&1; then
      exec 9> "$RUN/lock"
      flock -n 9 || { echo "run_all.sh is already running in $RUN (see: bash benchmarks/run_all.sh status)"; exit 1; }
    fi
    echo $$ > "$RUN/pid"
    trap on_signal INT TERM
    log "==== run_all.sh started ===="
    setup_python; setup_code; setup_data; machine_info; env_info
    step tests do_tests
    if [ ! -e "$DONE/tests" ]; then
      log "hcclog.py did not pass its own tests on this machine - nothing is measured (see $LOGS/tests.log)"
    else
      lane_baselines         # every timing step runs alone, one after the other
      lane_v3
      lane_ablation
    fi
    rm -f "$RUN/pid"
    summary
    missing=""; for k in "${DS_KEYS[@]}"; do have "$k" || missing="$missing $k"; done
    [ -n "$missing" ] && log "NOTE: no results for these datasets (missing or left out):$missing"
    nfail=$(ls "$DONE" 2> /dev/null | grep -c '\.FAILED$')
    [ "$nfail" -gt 0 ] && log "NOTE: $nfail step(s) failed - see: bash benchmarks/run_all.sh status"
    nskip=$(grep -c ' SKIP ' "$LOGS/run.log" 2> /dev/null)
    [ "${nskip:-0}" -gt 0 ] && log "NOTE: some steps were skipped for lack of RAM - see the SKIP lines in $LOGS/run.log"
    log "==== run_all.sh finished ===="
    ;;
  *) echo "usage: bash benchmarks/run_all.sh [run|status|stop|summary]"; exit 2 ;;
esac
