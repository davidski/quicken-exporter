"""Transaction notes, flags and attachments from the native extraction.

Records (see ``docs/extraction-files.md``). Each file's QVAR key is only the
``qdb.dll`` slot number; a record's own key is its first ``uint32``.

- ``0x113``, keyed by register ref: note and flag. ``+0x08`` flagged,
  ``+0x0c`` flag colour (meaningful only when flagged), ``+0x10`` note length,
  note text (cp1252) at ``+0x54``.
- ``0x14e``, keyed by register ref: ``+0x04`` entry count, then one
  ``0x80``-byte entry per attachment starting at ``+0x80``; entry ``+0x00`` is
  the attachment qid.
- ``0x14d``, keyed by attachment qid: metadata (offsets below).

With ``-ExportAttachments`` the Windows helper has ``qdb.dll`` decrypt each
attachment and lists the files in ``qdb-attachment-files.tsv``; without it that
file is absent and nothing is decrypted.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
import shutil
import sqlite3
import struct
from pathlib import Path, PurePosixPath, PureWindowsPath

from .qdb_budgets import _read_variable_records
from .text import decode_cp1252

NOTE_FLAG_FILE = "qdb-type-113-full.bin"
ATTACHMENT_LIST_FILE = "qdb-type-14e-full.bin"
ATTACHMENT_FILE = "qdb-type-14d-full.bin"
ATTACHMENT_STREAMS_FILE = "qdb-attachment-files.tsv"

# TRANS_FLAG_TYPE_ENUM, the 0-based index of Quicken's flag colour list. Green
# is confirmed from a saved file; the others follow the list order.
FLAG_COLORS = {0: "Red", 1: "Yellow", 2: "Green", 3: "Blue", 4: "White"}
# ItemAttachment attach type, which is also the stored file-name prefix.
ATTACHMENT_TYPES = {
    1: "statement",
    2: "check",
    3: "receipt",
    4: "invoice",
    5: "confirmation",
    6: "warranty",
    7: "other",
}
TRANSACTION_ITEM_TYPE = 1


def _cstring(record: bytes, start: int, length: int) -> str | None:
    text = decode_cp1252(record[start : start + length].split(b"\0", 1)[0])
    return text or None


def _qdb_date(record: bytes, offset: int) -> str | None:
    """Decode a 4-byte QDB date: day, month, then year - 1900 as uint16."""
    day, month, year = struct.unpack_from("<BBH", record, offset)
    try:
        return dt.date(year + 1900, month, day).isoformat()
    except ValueError:
        return None


def _records(directory: Path, name: str, base_size: int) -> list[bytes]:
    path = directory / name
    return (
        [record for _, record in _read_variable_records(path, base_size)] if path.is_file() else []
    )


def safe_attachment_name(qid: int, original_name: str | None, extension: str | None) -> str:
    """Return ``<qid>_<name>``, a single path component safe on any filesystem."""
    # The name comes from file data: keep only its last component, then only
    # characters that are portable and inert in a path.
    name = PureWindowsPath(PurePosixPath(original_name or "").name).name
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")[:100]
    if not name:
        name = "attachment" + (f".{extension}" if extension else "")
    return f"{qid}_{name}"


def write_qdb_transaction_annotations_to_sqlite(
    source: str | Path,
    connection: sqlite3.Connection,
    destination: str | Path,
    attachments_directory: str | Path | None = None,
) -> None:
    """Fill ``transaction_notes`` and ``transaction_attachments``.

    Rows link through ``transactions.qdb_register_ref``; records for
    transactions that were not exported are skipped. With
    ``attachments_directory``, each decrypted attachment is copied there and
    ``exported_path`` is set relative to the database's directory.
    """
    directory = Path(source)
    transaction_ids = dict(
        connection.execute(
            "SELECT qdb_register_ref, id FROM transactions WHERE qdb_register_ref IS NOT NULL"
        )
    )

    for record in _records(directory, NOTE_FLAG_FILE, 0x55):
        register_ref, _, flagged, flag_type, note_length = struct.unpack_from("<IIIII", record)
        transaction_id = transaction_ids.get(register_ref)
        note = _cstring(record, 0x54, min(note_length, len(record) - 0x54))
        if transaction_id is None or not (note or flagged):
            continue
        if flagged and flag_type not in FLAG_COLORS:
            raise ValueError(f"unknown flag colour {flag_type} on register ref {register_ref}")
        connection.execute(
            "INSERT INTO transaction_notes(transaction_id, note, is_flagged, flag_color) "
            "VALUES (?, ?, ?, ?)",
            (transaction_id, note, int(bool(flagged)), FLAG_COLORS[flag_type] if flagged else None),
        )

    metadata = {
        struct.unpack_from("<I", record)[0]: record
        for record in _records(directory, ATTACHMENT_FILE, 0x600)
    }
    streams: dict[str, dict[str, str]] = {}
    streams_path = directory / ATTACHMENT_STREAMS_FILE
    if streams_path.is_file():
        with streams_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(
                handle, delimiter="\t", quoting=csv.QUOTE_NONE, escapechar="\\"
            ):
                streams[row["stream_path"].casefold()] = row
    target = Path(attachments_directory) if attachments_directory else None
    database_directory = Path(destination).resolve().parent

    for entries in _records(directory, ATTACHMENT_LIST_FILE, 0x100):
        register_ref = struct.unpack_from("<I", entries)[0]
        transaction_id = transaction_ids.get(register_ref)
        if transaction_id is None:
            continue
        count = struct.unpack_from("<I", entries, 4)[0]
        for index in range(1, count + 1):
            if 0x80 * index + 4 > len(entries):
                raise ValueError(f"truncated attachment list for register ref {register_ref}")
            qid = struct.unpack_from("<I", entries, 0x80 * index)[0]
            record = metadata.get(qid)
            if record is None:
                continue
            item_type, _, attach_type = struct.unpack_from("<III", record, 4)
            if item_type != TRANSACTION_ITEM_TYPE:
                continue
            if attach_type not in ATTACHMENT_TYPES:
                raise ValueError(f"unknown attachment type {attach_type} on attachment {qid}")
            # Stored as "...\Attach\Txn\<ref>\<name>", where "..." is the
            # QDF's own compound file; Quicken builds <name> with the extension.
            stored_path = _cstring(record, 0x14, 0x105) or ""
            stored_name = PureWindowsPath(stored_path).name
            extension = PurePosixPath(stored_name).suffix[1:].lower() or None
            original_name = _cstring(record, 0x53B, 0x64)
            stream = streams.get(stored_path.removeprefix("...\\").replace("\\", "/").casefold())
            size = int(stream["size"]) if stream and stream["size"] else None
            sha256 = (stream["sha256"] or None) if stream else None
            exported_path = None
            if target is not None and stream and stream["file"]:
                name = safe_attachment_name(qid, original_name, extension)
                output = (target / name).resolve()
                if output.parent != target.resolve():
                    raise ValueError(f"unsafe attachment path: {output}")
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(directory / stream["file"], output)
                exported_path = output.relative_to(database_directory).as_posix()
            connection.execute(
                """INSERT INTO transaction_attachments(
                    transaction_id, qdb_qid, attachment_type, original_filename, extension,
                    attachment_date, second_date, size_bytes, sha256, exported_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    transaction_id,
                    qid,
                    ATTACHMENT_TYPES[attach_type],
                    original_name,
                    extension,
                    _qdb_date(record, 0x526),
                    _qdb_date(record, 0x52A),
                    size,
                    sha256,
                    exported_path,
                ),
            )
