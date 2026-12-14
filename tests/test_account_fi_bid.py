"""Synthetic checks for accounts.fi_bid, accounts.is_positions_only and securities.cusip_id.

All handles, record IDs, BIDs and security IDs are invented.
"""

import sqlite3
import struct

from qdb_fixtures import write_catalog

from qdf_tools.qdb_financial import _security_record_columns, export_qdb_financial_to_sqlite


def _records(directory, kind, size, records):
    data = struct.pack("<II", size, len(records)) + b"".join(r.ljust(size, b"\0") for r in records)
    (directory / f"qdb-type-{kind}.bin").write_bytes(data)


def _account(qid, handle, positions_only=False):
    record = bytearray(struct.pack("<IH", qid, handle).ljust(278, b"\0"))
    record[0x73] = 0x80 if positions_only else 0x7F  # other bits must not matter
    return bytes(record)


def _export(tmp_path, a7, ae):
    # Handles 101-104 bank, 105-106 investment.
    write_catalog(tmp_path, *[(100 + n, 3 if n < 5 else 8, f"Account {n}") for n in range(1, 7)])
    for kind, size in [("13c", 961), ("134", 211), ("0c6", 97)]:
        _records(tmp_path, kind, size, [])
    (tmp_path / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        + "".join(f"{100 + n}\t{0 if n < 5 else 5}\t0\t0\t0\t0\t0\n" for n in range(1, 7)),
        encoding="utf-8",
    )
    _records(
        tmp_path,
        "0a3",
        278,
        [
            _account(7001, 101),
            _account(7002, 102),
            _account(7003, 103),
            _account(7004, 104, positions_only=True),  # bank account: flag ignored
            _account(7005, 105, positions_only=True),
            _account(7006, 106),
        ],
    )
    if a7 is not None:
        _records(
            tmp_path,
            "0a7",
            266,
            [struct.pack("<I", q).ljust(0x8A) + struct.pack("<I", b) for q, b in a7],
        )
    if ae is not None:
        _records(tmp_path, "0ae", 191, [struct.pack("<IHI", q, 0, b) for q, b in ae])
    destination = tmp_path / "out.sqlite"
    export_qdb_financial_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as db:
        return {
            handle: (bid, positions_only)
            for handle, bid, positions_only in db.execute(
                "SELECT qdb_handle, fi_bid, is_positions_only FROM accounts"
            )
        }


def test_fi_bid_prefers_0a7_then_falls_back_to_0ae(tmp_path):
    rows = _export(
        tmp_path,
        a7=[(7001, 4321), (7002, 0), (7003, 0), (7005, 8765)],
        ae=[(7001, 1111), (7002, 2468)],
    )
    assert {handle: bid for handle, (bid, _) in rows.items()} == {
        101: 4321,  # 0x0a7 wins over 0x0ae
        102: 2468,  # 0x0a7 zero: 0x0ae fallback
        103: None,  # zero in both
        104: None,  # no record
        105: 8765,
        106: None,
    }


def test_fi_bid_null_without_0a7_or_0ae_extract(tmp_path):
    rows = _export(tmp_path, a7=None, ae=None)
    assert {bid for bid, _ in rows.values()} == {None}


def test_positions_only_flag_set_only_for_investment_accounts(tmp_path):
    rows = _export(tmp_path, a7=[], ae=[])
    assert {handle: flag for handle, (_, flag) in rows.items()} == {
        101: None,
        102: None,
        103: None,
        104: None,  # bit set, but not an investment account
        105: 1,
        106: 0,
    }


def test_cusip_id_is_the_current_security_list_id(tmp_path):
    records = []
    for ref, string_ref in [(20, 1001), (21, 0), (22, 0xFFFFFFFF), (23, 4242)]:
        record = bytearray(390)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<I", record, 0xD4, string_ref)
        records.append(bytes(record))
    _records(tmp_path, "0f2", 390, records)
    rows = _security_record_columns(tmp_path, {1001: "AAA000001"})
    assert {row["qdb_security_ref"]: row["cusip_id"] for row in rows} == {
        20: "AAA000001",
        21: None,
        22: None,
        23: None,  # unmapped string ref
    }
