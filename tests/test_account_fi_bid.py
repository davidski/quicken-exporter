"""Synthetic checks for account FI BID, positions-only and reconciliation fields, and securities.cusip_id.

All handles, record IDs, BIDs and security IDs are invented.
"""

import sqlite3
import struct

from qdb_fixtures import write_catalog

from qdf_tools.qdb_financial import _security_record_columns, export_qdb_financial_to_sqlite


def _records(directory, kind, size, records):
    data = struct.pack("<II", size, len(records)) + b"".join(r.ljust(size, b"\0") for r in records)
    (directory / f"qdb-type-{kind}.bin").write_bytes(data)


def _account(qid, handle, positions_only=False, recon_flags=0):
    record = bytearray(struct.pack("<IH", qid, handle).ljust(278, b"\0"))
    record[0x73] = 0x80 if positions_only else 0x7F  # other bits must not matter
    record[0x3F] = recon_flags
    return bytes(record)


def _export(tmp_path, a7, ae, recon_flags=()):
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
            _account(7001 + n, 101 + n, positions_only=n in (3, 4), recon_flags=flags)
            for n, flags in enumerate(list(recon_flags) or [0] * 6)
        ],  # 104 is a bank account, so its positions-only bit is ignored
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


def _date(year, month, day):
    return struct.pack("<BBH", day, month, year - 1900)


def test_reconciliation_columns_and_history(tmp_path):
    def statement(qid, date, cents):
        record = bytearray(132)
        struct.pack_into("<I", record, 0, qid)
        record[0x5C:0x60] = date
        struct.pack_into("<q", record, 0x68, cents)
        return bytes(record)

    def reconciliation(key, qid, date, opening, ending):
        return struct.pack("<II", key, qid) + date + bytes(4) + struct.pack("<qq", opening, ending)

    _records(
        tmp_path,
        "0a6",
        132,
        [
            statement(7001, _date(2025, 1, 31), 712655),
            statement(7002, _date(2025, 2, 28), 1000),  # unfinished
            statement(7003, bytes(4), 0),  # never reconciled
            statement(7005, _date(2025, 3, 31), 0),  # investment: no balance
        ],
    )
    _records(
        tmp_path,
        "09c",
        100,
        [
            reconciliation(1, 7001, _date(2025, 1, 5), 500000, 712655),
            reconciliation(2, 9999, _date(2020, 6, 1), 0, -2500),  # deleted account
            reconciliation(3, 7002, bytes(4), 0, 0),  # created with the account
            reconciliation(4, 7002, bytes(4), 1000, 1000),  # later, no date: not opening
            # Built over rows already reconciled: dated, with their sum as ending.
            reconciliation(5, 7005, _date(2025, 3, 1), 0, 250000),
        ],
    )
    _export(tmp_path, a7=[], ae=[], recon_flags=[0x04, 0x0C, 0, 0, 0x04, 0])
    with sqlite3.connect(tmp_path / "out.sqlite") as db:
        accounts = {
            row[0]: row[1:]
            for row in db.execute(
                "SELECT qdb_handle, is_reconciled, has_unfinished_reconciliation, "
                "last_statement_date, last_statement_balance_cents FROM accounts"
            )
        }
        history = db.execute(
            "SELECT r.id, a.qdb_handle, r.account_record_qid, r.last_cleared_date, "
            "r.opening_balance_cents, r.ending_balance_cents, r.is_opening_statement "
            "FROM account_reconciliations r "
            "LEFT JOIN accounts a ON a.id = r.account_id ORDER BY r.id"
        ).fetchall()
    assert accounts[101] == (1, 0, "2025-01-31", 712655)
    assert accounts[102] == (1, 1, "2025-02-28", 1000)
    assert accounts[103] == (0, 0, None, None)
    assert accounts[104] == (0, 0, None, None)  # no 0x0a6 record
    assert accounts[105] == (1, 0, "2025-03-31", None)
    assert history == [
        (1, 101, 7001, "2025-01-05", 500000, 712655, 0),
        (2, None, 9999, "2020-06-01", 0, -2500, 1),  # its only statement
        (3, 102, 7002, None, 0, 0, 1),
        (4, 102, 7002, None, 1000, 1000, 0),
        (5, 105, 7005, "2025-03-01", 0, 250000, 1),
    ]
