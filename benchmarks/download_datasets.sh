#!/usr/bin/env bash
# Fetch the logs of the article into benchmarks/data/ and check each against its published size and SHA-256.
#
# usage: bash benchmarks/download_datasets.sh [check] [zpaq] [all | ds1 ds2 ds3 ds4 fp ds5 ...]
#
#   no argument     DS-1 to DS-4 and FP (340 MB to download, 3.9 GB on disk)
#   all             the same and DS-5 (3.0 GB to download, 12.3 GB on disk, hours to extract; see below)
#   <names>         only these
#   check           download nothing: say for each log whether the file in DATA is the published one
#   zpaq            build the program zpaq (see below) if there is none; zpaqcli.py measures it as a compressor.
#                   Without the name of a log this is all that is done
#
# A log that is already there with the right size and SHA-256 is not downloaded again. A file that is there
# but differs is never replaced: the script says so and goes on with the next log. A download goes to
# <file>.part and gets its name only after the check, so an interrupted run leaves no wrong file behind.
# Exit status: 0 if every log asked for is in place and verified, 1 otherwise.
#
#   name  file                  bytes           source
#   ds1   ds1_access.log         3,502,440,823  Kaggle dataset eliasdabbas/web-server-access-logs (access.log); the
#                                               copy of the original Harvard Dataverse record, whose complete log file is restricted
#   ds2   ds2_apache_logs.txt        2,370,789  github.com/elastic/examples, Common Data Formats/apache_logs
#   ds3   ds3_nasa_aug95.log       167,813,770  NASA-HTTP, August 1995 (Internet Traffic Archive, ita.ee.lbl.gov)
#   ds4   ds4_nasa_jul95.log       205,242,368  NASA-HTTP, July 1995
#   fp    fp.log                    20,617,071  FP.LOG of the Maximum Compression benchmark, as kept in
#                                               github.com/linhao1990/cowic under dataset/
#   ds5   ds5_sis_jul18.log     12,305,443,955  July 2018 of the Charles University SIS access log, the file
#                                               sis-log-201807-anonymous.txt inside sis-log.zpaq (2,995,604,801
#                                               bytes) of doi.org/10.5281/zenodo.3241445
#
# DS-5 is extracted with zpaq 7.15:  zpaq x sis-log.zpaq sis-log-201807-anonymous.txt -to <file>
# If no zpaq program is installed, version 7.15 is built from its source (needs g++ and make) below TOOLS.
# Extraction took about two hours on a 4-core virtual machine. The archive holds seven months (207 GB); only
# July 2018 is extracted. The archive is removed afterwards unless KEEP=1.
#
# Variables:  DATA=dir            where the logs go (default: benchmarks/data)
#             TOOLS=dir           where zpaq is built if needed (default: benchmarks/run/tools)
#             ZPAQ=path           a zpaq program to use
#             SIS_ARCHIVE=path    sis-log.zpaq if it has been downloaded already (it is then not removed)
#             KEEP=1              keep downloaded archives; if DS-5 is in place, fetch its archive (3.0 GB) if it is missing
#             DRY_RUN=1           say what would be downloaded and extracted, do nothing
# Needs curl or wget, gunzip, unzip (DS-1), and sha256sum or shasum.
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${DATA:-$HERE/data}"; TOOLS="${TOOLS:-$HERE/run/tools}"
KEEP="${KEEP:-0}"; DRY_RUN="${DRY_RUN:-0}"

URL_DS1="https://www.kaggle.com/api/v1/datasets/download/eliasdabbas/web-server-access-logs"
URL_DS2="https://raw.githubusercontent.com/elastic/examples/master/Common%20Data%20Formats/apache_logs/apache_logs"
URL_NASA="https://ita.ee.lbl.gov/traces"                       # often unreachable; the Wayback Machine has a copy
URL_NASA_MIRROR="https://web.archive.org/web/2020id_/http://ita.ee.lbl.gov/traces"
URL_FP="https://raw.githubusercontent.com/linhao1990/cowic/master/dataset/fp.log"
URL_SIS="https://zenodo.org/records/3241445/files/sis-log.zpaq?download=1"
SIS_BYTES=2995604801; SIS_MD5=8a48f22d0df19fb8d5044e54b66aac6e; SIS_MEMBER=sis-log-201807-anonymous.txt
URL_ZPAQ="https://github.com/zpaq/zpaq/archive/refs/tags/7.15.tar.gz"
ZPAQ_SHA=64280d86cd38ad5ebc1c6415b17eb09ee292078d772176b90e16287687191efe

declare -A FILE=( [ds1]=ds1_access.log [ds2]=ds2_apache_logs.txt [ds3]=ds3_nasa_aug95.log [ds4]=ds4_nasa_jul95.log
                  [fp]=fp.log [ds5]=ds5_sis_jul18.log )
declare -A BYTES=( [ds1]=3502440823 [ds2]=2370789 [ds3]=167813770 [ds4]=205242368 [fp]=20617071 [ds5]=12305443955 )
declare -A SHA=(
  [ds1]=552fedf1865952f600d72675d88000c63162d63f080e52f667282bb689d75112
  [ds2]=f15c31e905f86c7b4b6ab44aee74d0a2086dce89f010187d983edea7ef0364ef
  [ds3]=c656a5665fcf9c8442bc9e09762de1411f1b97e7bbee65803c6738cdde4cf302
  [ds4]=96551161b5bdcaacbc3c17fa108191c478fb35dfe87895c16e34a8f6552bf29a
  [fp]=c873696e4b72cc48c8413c05a9441b284556c69b856f263d6934019afc609b60
  [ds5]=e46ca8efeabeb92305c58494e1975bf60aab719f2a36bd0830c817ff2625b690 )

say() { printf '%s\n' "$*"; }
size_of() { stat -c %s "$1" 2> /dev/null || stat -f %z "$1"; }
sha256() {
  if command -v sha256sum > /dev/null; then sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum > /dev/null; then shasum -a 256 "$1" | cut -d' ' -f1
  else echo "download_datasets.sh: neither sha256sum nor shasum is installed" >&2; return 1; fi
}
md5_of() { if command -v md5sum > /dev/null; then md5sum "$1" | cut -d' ' -f1; else md5 -q "$1"; fi; }
fetch() {         # fetch <url> <file>: download, continuing a partial file
  if [ "$DRY_RUN" = 1 ]; then say "  would download $1"; return 0; fi
  local quiet=-sS
  [ -t 2 ] && quiet=--progress-bar                 # a progress bar only on a terminal
  if command -v curl > /dev/null; then curl -fL "$quiet" --retry 3 --connect-timeout 30 -C - -o "$2" "$1"
  elif command -v wget > /dev/null; then wget -nv -c -O "$2" "$1"
  else echo "download_datasets.sh: neither curl nor wget is installed" >&2; return 1; fi
}
room() {          # room <bytes>: true if DATA has that much free space
  local free
  [ "$DRY_RUN" = 1 ] && return 0
  free=$(df -Pk "$DATA" | awk 'NR == 2 {print $4}')
  [ -n "$free" ] && [ "$free" -ge $(( $1 / 1024 )) ]
}
# verified <name> <file>: 0 if the file has the published size and SHA-256; otherwise says why and returns 1
verified() {
  local size sum
  size=$(size_of "$2")
  if [ "$size" != "${BYTES[$1]}" ]; then say "  $(basename "$2") has $size bytes, the published file ${BYTES[$1]}"; return 1; fi
  sum=$(sha256 "$2") || return 1
  if [ "$sum" != "${SHA[$1]}" ]; then say "  $(basename "$2") has SHA-256 $sum, the published file ${SHA[$1]}"; return 1; fi
}

get_plain() { fetch "$1" "$2"; }
get_nasa() {      # get_nasa <name of the trace> <file>
  fetch "$URL_NASA/$1.gz" "$2.gz" || { rm -f "$2.gz"; fetch "$URL_NASA_MIRROR/$1.gz" "$2.gz"; } || return 1
  [ "$DRY_RUN" = 1 ] && return 0
  gunzip -c "$2.gz" > "$2" && rm -f "$2.gz"
}
get_ds1() {
  local zip="$DATA/ds1_download.zip"
  room $(( BYTES[ds1] + 400000000 )) || { say "  $DATA has no room for 3.9 GB"; return 1; }
  fetch "$URL_DS1" "$zip" || { say "  the download from Kaggle failed"; return 1; }
  [ "$DRY_RUN" = 1 ] && return 0
  command -v unzip > /dev/null || { say "  unzip is not installed"; return 1; }
  if ! unzip -p "$zip" access.log > "$1"; then
    say "  the downloaded file is not the archive (Kaggle may ask to sign in). Download access.log by hand from"
    say "  https://www.kaggle.com/datasets/eliasdabbas/web-server-access-logs, save it as $DATA/${FILE[ds1]}"
    say "  and run this script again: it will check the file."
    rm -f "$zip"; return 1
  fi
  [ "$KEEP" = 1 ] || rm -f "$zip"
}
zpaq_program() {  # prints the zpaq program to use; builds version 7.15 below TOOLS if there is none
  if [ -n "${ZPAQ:-}" ]; then printf '%s' "$ZPAQ"; return 0; fi
  if command -v zpaq > /dev/null; then command -v zpaq; return 0; fi
  if [ -x "$TOOLS/zpaq" ]; then printf '%s' "$TOOLS/zpaq"; return 0; fi
  if [ "$DRY_RUN" = 1 ]; then say "  would build zpaq 7.15 from $URL_ZPAQ in $TOOLS" >&2; printf 'zpaq'; return 0; fi
  command -v g++ > /dev/null && command -v make > /dev/null || { say "  building zpaq needs g++ and make (or install zpaq, or set ZPAQ=)" >&2; return 1; }
  mkdir -p "$TOOLS/zpaq_src" || return 1
  fetch "$URL_ZPAQ" "$TOOLS/zpaq_src/zpaq-7.15.tar.gz" >&2 || return 1
  if [ "$(sha256 "$TOOLS/zpaq_src/zpaq-7.15.tar.gz")" != "$ZPAQ_SHA" ]; then
    say "  the source archive of zpaq 7.15 does not have the expected SHA-256 ($ZPAQ_SHA): not built" >&2; return 1
  fi
  tar -xzf "$TOOLS/zpaq_src/zpaq-7.15.tar.gz" -C "$TOOLS/zpaq_src" >&2 || return 1
  make -C "$TOOLS/zpaq_src/zpaq-7.15" zpaq >&2 || return 1
  cp "$TOOLS/zpaq_src/zpaq-7.15/zpaq" "$TOOLS/zpaq" || return 1
  printf '%s' "$TOOLS/zpaq"
}
sis_archive() {  # sis_archive <file>: the archive of the Zenodo record is there and complete afterwards
  if [ ! -f "$1" ] || [ "$(size_of "$1")" != "$SIS_BYTES" ]; then
    [ -z "${SIS_ARCHIVE:-}" ] || { say "  SIS_ARCHIVE=$1 is not the archive of the record ($SIS_BYTES bytes)"; return 1; }
    [ -f "$1" ] || room $(( SIS_BYTES + 100000000 )) || { say "  $DATA has no room for 3 GB"; return 1; }
    fetch "$URL_SIS" "$1" || { say "  the download from Zenodo failed; start the script again to continue it"; return 1; }
  fi
  [ "$DRY_RUN" = 1 ] && return 0
  if [ "$(md5_of "$1")" != "$SIS_MD5" ]; then
    say "  $1 does not have the MD5 that the record publishes ($SIS_MD5); remove it and start again"; return 1
  fi
}
get_ds5() {
  local archive="${SIS_ARCHIVE:-$DATA/sis-log.zpaq}" zpaq need=$(( BYTES[ds5] + 100000000 ))
  [ -n "${SIS_ARCHIVE:-}" ] || [ -f "$archive" ] || need=$(( need + SIS_BYTES ))
  room "$need" || { say "  $DATA has no room for $(( need / 1000000000 )) GB"; return 1; }
  zpaq=$(zpaq_program) || return 1
  sis_archive "$archive" || return 1
  if [ "$DRY_RUN" = 1 ]; then say "  would extract $SIS_MEMBER from $archive with $zpaq"; return 0; fi
  say "  extracting $SIS_MEMBER (12.3 GB; this takes hours)"
  rm -f "$1"
  "$zpaq" x "$archive" "$SIS_MEMBER" -to "$1" > "$1.zpaq.log" 2>&1 || { say "  zpaq failed, see $1.zpaq.log"; return 1; }
  rm -f "$1.zpaq.log"
  [ "$KEEP" = 1 ] || [ -n "${SIS_ARCHIVE:-}" ] || rm -f "$archive"
}

# one <name>: 0 if the log is in place and verified afterwards
one() {
  local name=$1 file="$DATA/${FILE[$1]}" part="$DATA/${FILE[$1]}.part"
  if [ -f "$file" ]; then
    if verified "$name" "$file"; then
      say "$name: ${FILE[$name]} is the published file (${BYTES[$name]} bytes)"
      if [ "$name" = ds5 ] && [ "$KEEP" = 1 ] && [ "$CHECK" != 1 ]; then sis_archive "${SIS_ARCHIVE:-$DATA/sis-log.zpaq}" || return 1; fi
      return 0
    fi
    say "$name: $file exists but is not the published file. It is left as it is; remove it to download the log."
    return 1
  fi
  if [ "$CHECK" = 1 ]; then say "$name: ${FILE[$name]} is not in $DATA"; return 1; fi
  say "$name: fetching ${FILE[$name]}"
  case "$name" in
    ds1) get_ds1 "$part" ;;
    ds2) get_plain "$URL_DS2" "$part" ;;
    ds3) get_nasa NASA_access_log_Aug95 "$part" ;;
    ds4) get_nasa NASA_access_log_Jul95 "$part" ;;
    fp)  get_plain "$URL_FP" "$part" ;;
    ds5) get_ds5 "$part" ;;
  esac || { say "$name: FAILED"; return 1; }
  if [ "$DRY_RUN" = 1 ]; then return 1; fi
  if verified "$name" "$part"; then
    mv "$part" "$file"; say "$name: ${FILE[$name]} downloaded and verified (${BYTES[$name]} bytes)"; return 0
  fi
  rm -f "$part"
  say "$name: FAILED, what was downloaded is not the published file (it was removed)"
  return 1
}

CHECK=0; BUILD_ZPAQ=0; NAMES=()
for arg in "$@"; do
  case "$arg" in
    check) CHECK=1 ;;
    zpaq) BUILD_ZPAQ=1 ;;
    all) NAMES=(ds2 fp ds3 ds4 ds1 ds5) ;;
    ds1|ds2|ds3|ds4|fp|ds5) NAMES+=("$arg") ;;
    *) sed -n '2,/^set -u$/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; exit 2 ;;
  esac
done
if [ "$BUILD_ZPAQ" = 1 ]; then
  exe=$(zpaq_program) || { say "zpaq: FAILED"; exit 1; }
  say "zpaq: $exe"
  [ "${#NAMES[@]}" -gt 0 ] || [ "$CHECK" = 1 ] || exit 0
fi
[ "${#NAMES[@]}" -gt 0 ] || NAMES=(ds2 fp ds3 ds4 ds1)
[ "$CHECK" = 1 ] || [ "$DRY_RUN" = 1 ] || mkdir -p "$DATA" || exit 2
bad=0
for name in "${NAMES[@]}"; do one "$name" || bad=$((bad + 1)); done
if [ "$bad" = 0 ]; then say "all ${#NAMES[@]} log(s) are in place and verified"; exit 0; fi
[ "$DRY_RUN" = 1 ] || say "$bad of ${#NAMES[@]} log(s) are missing or not the published file"
[ "$CHECK" = 1 ] && [ "${#NAMES[@]}" = 5 ] && say "(DS-5 is fetched only when asked for: bash benchmarks/download_datasets.sh ds5)"
exit 1
