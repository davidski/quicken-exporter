#!/bin/sh
# Check quicken_to_gnucash.py against GnuCash 5 in Docker.
#
# Usage: integrations/gnucash/docker/run.sh [quicken.sqlite]
#
# With no argument, it builds the synthetic export from tests/test_gnucash_integration.py.
# It converts the export, runs compare_balances.py, opens the book with GnuCash's Python
# bindings (check_book.py), and runs a Balance Sheet report with gnucash-cli. The source
# checkout is mounted read-only; the book is written inside the container and discarded.
set -eu
repo=$(cd "$(dirname "$0")/../../.." && pwd)
image=quicken-gnucash-check
docker build -q -t "$image" "$repo/integrations/gnucash/docker" >/dev/null

mount=""
export_path=/tmp/quicken.sqlite
if [ $# -gt 0 ]; then
  mount="-v $(cd "$(dirname "$1")" && pwd)/$(basename "$1"):/data/quicken.sqlite:ro"
  export_path=/data/quicken.sqlite
fi

# shellcheck disable=SC2086 # $mount is empty or one -v option
docker run --rm -v "$repo":/repo:ro $mount -e EXPORT="$export_path" "$image" sh -euc '
  cd /repo
  if [ "$EXPORT" = /tmp/quicken.sqlite ]; then
    python3 -B -c "import sys; sys.path.insert(0, \"tests\")
from test_gnucash_integration import build
build(\"/tmp/quicken.sqlite\").close()"
  fi
  python3 -B integrations/gnucash/quicken_to_gnucash.py "$EXPORT" /tmp/book.gnucash
  python3 -B integrations/gnucash/compare_balances.py "$EXPORT" /tmp/book.gnucash
  python3 -B integrations/gnucash/docker/check_book.py "$EXPORT" /tmp/book.gnucash 2>/tmp/gnucash.err \
    || { cat /tmp/gnucash.err; exit 1; }
  gnucash-cli --report run --name "Balance Sheet" /tmp/book.gnucash >/tmp/report.html 2>/tmp/cli.err \
    || { cat /tmp/cli.err; exit 1; }
  grep -q "Balance Sheet" /tmp/report.html
  echo "gnucash-cli ran the Balance Sheet report ($(wc -c </tmp/report.html) bytes)"
  grep -iE "error|crit" /tmp/gnucash.err /tmp/cli.err && exit 1 || true
'
