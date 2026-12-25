# GnuCash 5 with its Python bindings and SQLite backend, to check books from
# quicken_to_gnucash.py. Debian trixie ships GnuCash 5.10.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update \
 && apt-get install -y --no-install-recommends gnucash python3-gnucash libdbd-sqlite3 sqlite3 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work
