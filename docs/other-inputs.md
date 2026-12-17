# Other export inputs

The usual export runs end to end on a Windows host with Quicken installed (see the
[README](../README.md#getting-started)). These workflows cover the Python step on its own.

## Materialize an existing Windows extraction

Run the Windows export with `-KeepExtraction`. It leaves the extraction in a
`qdb-financial-extract` directory beside the database. You can then convert
that complete directory to SQLite on another Python-supported platform. The
`--tax-schedule` line is optional: copy `TAX.SCD` from the Quicken directory
to fill category tax-line labels.

```sh
uv run --script scripts/export_financial_sqlite.py \
  qdb-financial-extract output/quicken.sqlite --format qdb \
  --tax-schedule path/to/TAX.SCD
```

[docs/extraction-files.md](extraction-files.md) lists every file in the
directory and which ones are required.

## Read an already-decrypted QDF

If you already have a decrypted copy of a QDF, the exporter can read its
records directly, with no Windows host. Pass the original QDF's modification
time so the metadata is accurate. Attachment metadata is always exported; add
`--export-attachments` to copy attachment streams that are present and decrypted
in the input QDF into a directory beside the database. Without it, only the
metadata is exported. Streams that are missing or are not decrypted are skipped
and reported in the command's warning.

```sh
uv run --script scripts/export_financial_sqlite.py \
  --decrypted-qdf path/to/decrypted.QDF output/quicken.sqlite \
  --export-attachments \
  --source-as-of 2026-01-31T18:00:00
```
