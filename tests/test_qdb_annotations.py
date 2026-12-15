import hashlib
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from qdb_fixtures import write_catalog

from qdf_tools.qdb_annotations import safe_attachment_name

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_financial_sqlite.py"
PDF = b"%PDF-1.7 synthetic attachment\n%%EOF\n"


def _qvar(path, base_size, records):
    data = struct.pack("<4sIII", b"QVAR", 1, base_size, len(records))
    for key, record in records:
        record = bytes(record).ljust(base_size, b"\0")
        data += struct.pack("<II", key, len(record)) + record
    path.write_bytes(data)


def _note(register_ref, note=b"", flagged=0, flag_type=0):
    record = bytearray(
        struct.pack("<IIIII", register_ref, int(bool(note)), flagged, flag_type, len(note))
    )
    return record.ljust(0x54, b"\0") + note + b"\0"


def _extraction(directory, decrypted=True):
    """Synthetic extraction: Checking with register refs 2 (attachment) and 3."""
    directory.mkdir()
    write_catalog(directory, (42, 3, "Checking"))
    (directory / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))
    (directory / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    (directory / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (directory / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (directory / "qdb-string-map.tsv").write_text("", encoding="utf-8")
    (directory / "qdb-register-splits.tsv").write_text("register_ref\n", encoding="utf-8")
    (directory / "qdb-type-144.bin").write_bytes(struct.pack("<II", 256, 0))
    _qvar(directory / "qdb-type-14b-full.bin", 512, [])
    registers = []
    for register_ref in (2, 3, 4):
        record = bytearray(211)
        struct.pack_into("<IH", record, 0, register_ref, 42)
        record[6:9] = bytes((15, 12, 126))
        registers.append(record)
    (directory / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(registers)) + b"".join(registers)
    )
    _qvar(
        directory / "qdb-type-113-full.bin",
        0x55,
        [
            # The QVAR key is qdb.dll's slot number, not the register ref.
            (1, _note(4, flagged=1, flag_type=0)),
            (2, _note(3)),  # saved but empty: no row
            (3, _note(2, b"First paycheck from Examplecorp.", 1, 2)),
            (4, _note(99, b"not an exported transaction")),
        ],
    )
    entries = bytearray(struct.pack("<II", 2, 1)).ljust(0x80, b"\0")
    entries += struct.pack("<IBBHI", 7, 13, 12, 126, 1).ljust(0x80, b"\0")
    _qvar(directory / "qdb-type-14e-full.bin", 0x100, [(1, entries)])
    metadata = bytearray(0x600)
    struct.pack_into("<IIII", metadata, 0, 7, 1, 2, 3)
    stored = b"...\\Attach\\Txn\\00000002\\receipt01022026_1.pdf"
    metadata[0x14 : 0x14 + len(stored)] = stored
    struct.pack_into("<BBHBBH", metadata, 0x526, 13, 12, 126, 14, 12, 126)
    original = b"../..\\Pay stub: Dec?.pdf"
    metadata[0x53B : 0x53B + len(original)] = original
    _qvar(directory / "qdb-type-14d-full.bin", 0x600, [(1, metadata)])
    if not decrypted:  # the helper reads no attachment stream without -ExportAttachments
        return directory
    (directory / "attachments").mkdir()
    (directory / "attachments" / "1.bin").write_bytes(PDF)
    (directory / "qdb-attachment-files.tsv").write_text(
        "stream_path\tsize\tsha256\tfile\n"
        f"Attach/Txn/00000002/receipt01022026_1.pdf\t{len(PDF)}\t"
        f"{hashlib.sha256(PDF).hexdigest()}\tattachments/1.bin\n",
        encoding="utf-8",
    )
    return directory


def _export(source, output, *flags):
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(source), str(output), "--format", "qdb", *flags],
        capture_output=True,
        text=True,
        check=True,
    )


def test_notes_flags_and_attachment_metadata_without_files(tmp_path):
    output = tmp_path / "out" / "quicken.sqlite"
    result = _export(_extraction(tmp_path / "extract", decrypted=False), output)

    assert "WARNING: 1 of 1 transaction attachments were not exported" in result.stdout
    assert "-ExportAttachments" in result.stdout
    assert not (tmp_path / "out" / "quicken-attachments").exists()
    with sqlite3.connect(output) as db:
        assert db.execute(
            "SELECT t.qdb_register_ref, n.note, n.is_flagged, n.flag_color "
            "FROM transaction_notes n JOIN transactions t ON t.id = n.transaction_id "
            "ORDER BY 1"
        ).fetchall() == [
            (2, "First paycheck from Examplecorp.", 1, "Green"),
            (4, None, 1, "Red"),
        ]
        assert db.execute(
            "SELECT t.qdb_register_ref, a.qdb_qid, a.attachment_type, a.original_filename, "
            "a.extension, a.attachment_date, a.second_date, a.size_bytes, a.sha256, "
            "a.exported_path FROM transaction_attachments a "
            "JOIN transactions t ON t.id = a.transaction_id"
        ).fetchall() == [
            (
                2,
                7,
                "receipt",
                "../..\\Pay stub: Dec?.pdf",
                "pdf",
                "2026-12-13",
                "2026-12-14",
                None,
                None,
                None,
            )
        ]
        assert db.execute("SELECT value FROM metadata WHERE key = 'schema_version'").fetchone() == (
            "74",
        )


def test_export_attachments_writes_sanitized_files_beside_the_database(tmp_path):
    output = tmp_path / "out" / "quicken.sqlite"
    result = _export(_extraction(tmp_path / "extract"), output, "--export-attachments")

    assert "WARNING" not in result.stdout
    with sqlite3.connect(output) as db:
        path, size, sha256 = db.execute(
            "SELECT exported_path, size_bytes, sha256 FROM transaction_attachments"
        ).fetchone()
    assert path == "quicken-attachments/7_Pay stub_ Dec_.pdf"
    assert (size, sha256) == (len(PDF), hashlib.sha256(PDF).hexdigest())
    assert (output.parent / path).read_bytes() == PDF


def test_unknown_flag_colour_fails_the_export(tmp_path):
    source = _extraction(tmp_path / "extract")
    _qvar(source / "qdb-type-113-full.bin", 0x55, [(2, _note(2, flagged=1, flag_type=9))])

    with pytest.raises(subprocess.CalledProcessError) as error:
        _export(source, tmp_path / "quicken.sqlite")
    assert "unknown flag colour 9" in error.value.stderr


@pytest.mark.parametrize(
    ("name", "extension", "expected"),
    [
        ("Receipt.pdf", "pdf", "7_Receipt.pdf"),
        ("..\\..\\Windows\\evil.exe", None, "7_evil.exe"),
        ("../../etc/passwd", None, "7_passwd"),
        ("..", "jpg", "7_attachment.jpg"),
        (None, None, "7_attachment"),
        ("café<1>.png", "png", "7_caf__1_.png"),
    ],
)
def test_safe_attachment_name(name, extension, expected):
    assert safe_attachment_name(7, name, extension) == expected
