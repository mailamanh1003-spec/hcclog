#!/usr/bin/env bash
# Downloads the four public datasets used in the paper into benchmarks/data/.
# Total download ~320 MB; DS-1 unpacks to 3.3 GiB.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p data && cd data

echo "== DS-2: apache_logs (2.37 MB) =="
curl -sSL -o ds2_apache_logs.txt \
  "https://raw.githubusercontent.com/elastic/examples/master/Common%20Data%20Formats/apache_logs/apache_logs"

echo "== DS-3 / DS-4: NASA-HTTP traces (Internet Traffic Archive) =="
# ita.ee.lbl.gov is frequently unreachable; fall back to the web.archive.org mirror.
dl_nasa() { # $1 = filename
  curl -sSL --connect-timeout 20 -o "$1.gz" "https://ita.ee.lbl.gov/traces/$1.gz" \
    || curl -sSL -o "$1.gz" "https://web.archive.org/web/2020id_/http://ita.ee.lbl.gov/traces/$1.gz"
  gunzip -f "$1.gz"
}
dl_nasa NASA_access_log_Aug95 && mv NASA_access_log_Aug95 ds3_nasa_aug95.log
dl_nasa NASA_access_log_Jul95 && mv NASA_access_log_Jul95 ds4_nasa_jul95.log

echo "== DS-1: Kaggle web-server-access-logs (3.3 GiB unpacked) =="
curl -sSL -o ds1.zip "https://www.kaggle.com/api/v1/datasets/download/eliasdabbas/web-server-access-logs"
unzip -o -q ds1.zip access.log && mv access.log ds1_access.log && rm ds1.zip

echo "== verify sizes =="
expected() { echo "$2  $1"; }
{ expected ds1_access.log 3502440823; expected ds2_apache_logs.txt 2370789; \
  expected ds3_nasa_aug95.log 167813770; expected ds4_nasa_jul95.log 205242368; } | \
while read -r sz f; do
  real=$(stat -c%s "$f" 2>/dev/null || stat -f%z "$f")
  [ "$real" = "$sz" ] && echo "OK   $f ($real bytes)" || echo "WARN $f: $real bytes (expected $sz)"
done
