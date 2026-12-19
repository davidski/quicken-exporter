import hashlib
import sqlite3
import struct

import pytest
from qdb_fixtures import write_catalog

from qdf_tools.qdb_financial import export_qdb_financial_to_sqlite
from qdf_tools.sqlite_export import write_transactions
from qdf_tools.tax_schedule import read_tax_schedule, write_tax_line_labels

# Invented references and labels; the layout matches Quicken's TAX.SCD only in shape.
TAX_SCD = (
    "1 SNN Header with no level\r\n"
    "100 SNN Sample schedule\r\n"
    "101 LYA Sample income line\r\n"
    "102 LNN Sample expense line   \r\n"
    "this line does not match\r\n"
    "101 SYN Duplicate that must lose\r\n"
    "150 PNP Sample part\r\n"
    "203 QWE Café allowance\r\n"
    "End\r\n"
).encode("cp1252")
TAX_LABELS = {
    1: "Header with no level",
    100: "Sample schedule",
    101: "Sample income line",
    102: "Sample expense line",
    150: "Sample part",
    203: "Café allowance",
}
TAX_LEVELS = {100: "section", 101: "line", 102: "line", 150: "part"}


@pytest.fixture
def schedule(tmp_path):
    path = tmp_path / "TAX.SCD"
    path.write_bytes(TAX_SCD)
    return read_tax_schedule(path)


def _extraction_with_tax_refs(directory):
    """A minimal QDB directory with categories Food (ref 101) and Rent (ref 999)."""
    directory.mkdir()
    (directory / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))
    (directory / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(directory, (1, 1, "Food"), (2, 1, "Rent"))
    catalog = bytearray((directory / "qdb-type-080.bin").read_bytes())
    # Each record is 850 bytes after the 8-byte header; the tax field is 0x2AD and
    # holds the reference shifted left by four bits.
    for index, ref in enumerate((101, 999)):
        struct.pack_into("<H", catalog, 8 + index * 850 + 0x2AD, ref << 4)
    (directory / "qdb-type-080.bin").write_bytes(bytes(catalog))
    (directory / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (directory / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    return directory


def test_read_tax_schedule_keeps_the_first_line_per_reference(tmp_path):
    path = tmp_path / "TAX.SCD"
    path.write_bytes(TAX_SCD)

    schedule = read_tax_schedule(path)

    assert schedule.labels == TAX_LABELS
    assert schedule.levels == TAX_LEVELS
    assert schedule.sha256 == hashlib.sha256(TAX_SCD).hexdigest()


def test_read_tax_schedule_rejects_a_file_with_no_matching_lines(tmp_path):
    path = tmp_path / "TAX.SCD"
    path.write_bytes(b"End\r\n\r\n")

    with pytest.raises(ValueError, match="no '<ref> <code> <label>' lines"):
        read_tax_schedule(path)


def test_read_tax_schedule_raises_os_error_for_a_missing_file(tmp_path):
    with pytest.raises(OSError):
        read_tax_schedule(tmp_path / "TAX.SCD")


def test_write_tax_line_labels_leaves_absent_references_null(tmp_path, schedule):
    destination = tmp_path / "financial.sqlite"
    write_transactions(destination, [], categories=["Food", "Rent"])
    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "UPDATE categories SET tax_line_item_ref = ? WHERE name = ?",
            [(101, "Food"), (999, "Rent")],
        )
        write_tax_line_labels(connection, schedule)
        rows = connection.execute(
            "SELECT name, tax_line_item_ref, tax_line_item_label, tax_line_item_level "
            "FROM categories WHERE tax_line_item_ref IS NOT NULL ORDER BY name"
        ).fetchall()

    assert rows == [("Food", 101, "Sample income line", "line"), ("Rent", 999, None, None)]


def test_export_fills_labels_and_hash_only_when_a_schedule_is_given(tmp_path, schedule):
    source = _extraction_with_tax_refs(tmp_path / "extract")

    with_labels = tmp_path / "with.sqlite"
    export_qdb_financial_to_sqlite(source, with_labels, tax_schedule=schedule)
    without_labels = tmp_path / "without.sqlite"
    export_qdb_financial_to_sqlite(source, without_labels)

    query = (
        "SELECT name, tax_line_item_ref, tax_line_item_label, tax_line_item_level "
        "FROM categories WHERE tax_line_item_ref IS NOT NULL ORDER BY name"
    )
    with sqlite3.connect(with_labels) as db:
        assert db.execute(query).fetchall() == [
            ("Food", 101, "Sample income line", "line"),
            ("Rent", 999, None, None),
        ]
        metadata = dict(db.execute("SELECT key, value FROM metadata"))
    assert metadata["tax_schedule_sha256"] == schedule.sha256

    with sqlite3.connect(without_labels) as db:
        assert db.execute(query).fetchall() == [
            ("Food", 101, None, None),
            ("Rent", 999, None, None),
        ]
        metadata = dict(db.execute("SELECT key, value FROM metadata"))
    assert "tax_schedule_sha256" not in metadata
