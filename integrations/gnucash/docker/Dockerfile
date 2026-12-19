# GnuCash 5 with its Python bindings and SQLite backend, to check books from
# quicken_to_gnucash.py. Debian trixie ships GnuCash 5.10.
FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends gnucash python3-gnucash libdbd-sqlite3 sqlite3 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work
