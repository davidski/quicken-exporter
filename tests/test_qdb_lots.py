import sqlite3
import struct
import subprocess
from decimal import Decimal

import pytest
from test_qdb_annotations import _export, _extraction

from qdf_tools.qdb_lots import share_value


def _share(whole, fraction=0):
    return (1 << 63) | (fraction << 32) | whole


def _lot(ref, seq, *entries):
    record = bytearray(248)
    struct.pack_into("<IHH", record, 0, ref, seq, len(entries))
    for index, (close_ref, lot, close) in enumerate(entries):
        struct.pack_into("<BBHIQQ", record, 8 + 24 * index, 14, 12, 126, close_ref, lot, close)
    return record


def _fixed(path, size, records):
    path.write_bytes(struct.pack("<II", size, len(records)) + b"".join(map(bytes, records)))


def _lots(tmp_path, *, share=_share(69)):
    """Ref 2 is a flagged acquisition, closed by refs 3 and 4 (4 in a continuation)."""
    source = _extraction(tmp_path / "extract")
    registers = bytearray((source / "qdb-type-0f7.bin").read_bytes())
    struct.pack_into("<I", registers, 8 + 95, 0x10084)  # ref 2: has lots
    (source / "qdb-type-0f7.bin").write_bytes(registers)
    _fixed(
        source / "qdb-type-0f9.bin",
        248,
        [
            bytes(248),  # empty slot
            # Skipped records are not decoded: 99 is not exported, ref 3 is not flagged.
            _lot(2, 0, (3, share, _share(138)), (99, 1, 1)),
            _lot(3, 0, (4, 1, 1)),
        ],
    )
    _fixed(
        source / "qdb-type-0f9-continued.bin", 248, [_lot(2, 1, (4, _share(0, 1), _share(0, 1)))]
    )
    security = bytearray(390)
    struct.pack_into("<I4s", security, 0, 5, b"Fund")
    security[0xB4] = 0x20
    _fixed(source / "qdb-type-0f2.bin", 390, [security])
    (source / "qdb-securities.tsv").write_text("qdb_security_ref\tname\tsymbol\n5\tFund\tFND\n")
    (source / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n"
    )
    return source


def test_security_lot_sales_and_average_cost(tmp_path):
    output = tmp_path / "quicken.sqlite"
    _export(_lots(tmp_path), output)

    with sqlite3.connect(output) as db:
        assert db.execute(
            "SELECT a.qdb_register_ref, l.seq, l.entry_index, c.qdb_register_ref, l.close_date, "
            "l.shares_in_lot_terms, l.shares_in_close_terms FROM security_lot_sales l "
            "JOIN transactions a ON a.id = l.acquisition_transaction_id "
            "JOIN transactions c ON c.id = l.closing_transaction_id ORDER BY 2, 3"
        ).fetchall() == [
            (2, 0, 0, 3, "2026-12-14", "69.00000000", "138.00000000"),
            (2, 1, 0, 4, "2026-12-14", "0.00000001", "0.00000001"),
        ]
        assert db.execute("SELECT name, uses_average_cost FROM securities").fetchall() == [
            ("Fund", 1)
        ]
        # The export runs the open-lot replay; this fixture has no investment history.
        assert db.execute("SELECT COUNT(*) FROM security_open_lots").fetchone() == (0,)


def test_espp_security_links_to_its_underlying_security(tmp_path):
    source = _lots(tmp_path)
    plain, espp = bytearray(390), bytearray(390)
    struct.pack_into("<I4s", plain, 0, 5, b"Fund")
    struct.pack_into("<I4s", espp, 0, 6, b"ESPP")
    struct.pack_into("<H", espp, 0x109, 5)
    _fixed(source / "qdb-type-0f2.bin", 390, [plain, espp])
    (source / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n5\tFund\tFND\n6\tFund ESPP\tFND\n"
    )
    output = tmp_path / "quicken.sqlite"
    _export(source, output)

    with sqlite3.connect(output) as db:
        assert db.execute(
            "SELECT s.name, u.name FROM securities s LEFT JOIN securities u "
            "ON u.id = s.underlying_security_id ORDER BY s.name"
        ).fetchall() == [("Fund", None), ("Fund ESPP", "Fund")]


def test_unknown_share_encoding_fails_the_export(tmp_path):
    with pytest.raises(subprocess.CalledProcessError) as error:
        _export(_lots(tmp_path, share=69), tmp_path / "quicken.sqlite")
    assert "unknown share encoding" in error.value.stderr


def test_share_value():
    assert share_value(_share(191, 64_400_000)) == Decimal("191.644")
    with pytest.raises(ValueError, match="unknown share encoding 0x85f5e10000000001"):
        share_value(_share(1, 10**8))
