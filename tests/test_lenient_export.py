import datetime as dt
import sqlite3
import struct
import subprocess
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest
from qdb_fixtures import write_catalog

from qdf_tools.qdb_financial import (
    export_qdb_financial_to_sqlite,
    write_qdb_investment_transactions_to_sqlite,
    write_qdb_security_prices_to_sqlite,
)
from qdf_tools.qif import QifTransaction
from qdf_tools.sqlite_export import write_transactions

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_financial_sqlite.py"
INVESTMENT_HEADER = (
    "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
    "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
    "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
    "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
)


def _extraction(directory, bad_price=False, bad_investment=False, account="Example Brokerage"):
    """Synthetic extraction: one brokerage, known security 7, optional unknown security 99."""
    directory.mkdir()
    write_catalog(directory, (42, 8, account))
    (directory / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))
    (directory / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    (directory / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (directory / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (directory / "qdb-string-map.tsv").write_text("", encoding="utf-8")
    (directory / "qdb-type-144.bin").write_bytes(struct.pack("<II", 256, 0))
    (directory / "qdb-type-14b-full.bin").write_bytes(struct.pack("<4sIII", b"QVAR", 1, 512, 0))
    (directory / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n7\tExample Fund\tEXF\n", encoding="utf-8"
    )
    prices = "7\t2024-01-02\t10.5\t\t\t\n"
    if bad_price:
        prices += "99\t2024-01-03\t3.25\t\t\t\n"
    (directory / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n" + prices, encoding="utf-8"
    )
    rows = (
        "9001\t42\t1\t7\t2\t10.5\t-2100\t-2100\t0\t0\t0\t0\t\t\t-2100\t17\tBought\t0\t2024-01-02\n"
    )
    if bad_investment:
        rows += (
            "9002\t42\t2\t99\t1\t5\t-500\t-500\t0\t0\t0\t0\t\t\t-2600\t17\tBought\t0\t2024-01-03\n"
        )
    (directory / "qdb-investment-transactions.tsv").write_text(
        INVESTMENT_HEADER + rows, encoding="utf-8"
    )
    return directory


def _query(path, sql):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"bad_price": True}, "price references unknown QDB security 99"),
        ({"bad_investment": True}, "investment row references unknown security 99"),
    ],
)
def test_strict_mode_still_fails(tmp_path, bad, message):
    source = _extraction(tmp_path / "extract", **bad)
    with pytest.raises(ValueError, match=message):
        export_qdb_financial_to_sqlite(source, tmp_path / "out.sqlite")


def test_clean_export_is_complete(tmp_path):
    source = _extraction(tmp_path / "extract")
    export_qdb_financial_to_sqlite(source, tmp_path / "out.sqlite", lenient=True)
    metadata = dict(_query(tmp_path / "out.sqlite", "SELECT key, value FROM metadata"))
    assert (metadata["export_status"], metadata["export_issue_count"]) == ("complete", "0")
    assert _query(tmp_path / "out.sqlite", "SELECT COUNT(*) FROM export_issues") == [(0,)]


def test_lenient_mode_records_and_skips_both_sites(tmp_path):
    source = _extraction(tmp_path / "extract", bad_price=True, bad_investment=True)
    out = tmp_path / "out.sqlite"
    export_qdb_financial_to_sqlite(source, out, lenient=True)

    assert _query(
        out,
        "SELECT code, severity, account, native_ref, issue_date, amount FROM export_issues ORDER BY id",
    ) == [
        ("price_unknown_security", "error", None, "99", "2024-01-03", "3.25000000"),
        (
            "investment_unknown_security",
            "error",
            "Example Brokerage",
            "42/2",
            "2024-01-03",
            "-5.00",
        ),
    ]
    metadata = dict(_query(out, "SELECT key, value FROM metadata"))
    assert (metadata["export_status"], metadata["export_issue_count"]) == ("degraded", "2")
    assert _query(out, "SELECT COUNT(*) FROM security_prices") == [(1,)]
    assert _query(out, "SELECT register_key FROM investment_transactions") == [(1,)]
    assert metadata["investment_transaction_count"] == "1"


@pytest.mark.parametrize(
    ("bad", "message", "warning"),
    [
        (
            {"bad_price": True},
            "price references unknown QDB security 99",
            "WARNING: skipped price_unknown_security: account=- ref=99 "
            "date=2024-01-03 amount=3.25000000",
        ),
        (
            {"bad_investment": True},
            "investment row references unknown security 99",
            "WARNING: skipped investment_unknown_security: account=Example Brokerage "
            "ref=42/2 date=2024-01-03 amount=-5.00",
        ),
    ],
)
def test_cli_strict_fails_and_lenient_exits_3(tmp_path, bad, message, warning):
    source = _extraction(tmp_path / "extract", **bad)

    def run(*flags):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(source), str(tmp_path / "out.sqlite"), *flags],
            capture_output=True,
            text=True,
        )

    strict = run()
    assert strict.returncode == 1, strict.stderr
    assert message in strict.stderr
    lenient = run("--lenient")
    assert lenient.returncode == 3, lenient.stderr
    assert "degraded export: 1 rows were skipped" in lenient.stdout
    assert lenient.stdout.splitlines().count(warning) == 1
    assert _query(tmp_path / "out.sqlite", "SELECT COUNT(*) FROM export_issues") == [(1,)]


def test_issue_in_an_internal_account_is_dropped_with_the_account(tmp_path):
    source = _extraction(
        tmp_path / "extract", bad_investment=True, account="Tax Impact of 401(k) Accounts"
    )
    out = tmp_path / "out.sqlite"
    export_qdb_financial_to_sqlite(source, out, lenient=True)
    assert _query(out, "SELECT COUNT(*) FROM export_issues") == [(0,)]
    metadata = dict(_query(out, "SELECT key, value FROM metadata"))
    assert (metadata["export_status"], metadata["export_issue_count"]) == ("complete", "0")


def test_cli_caps_per_issue_warnings(tmp_path):
    source = _extraction(tmp_path / "extract", bad_price=True)
    prices = source / "qdb-price-history.tsv"
    extra = "".join(f"99\t2024-02-{day:02d}\t1\t\t\t\n" for day in range(1, 25))
    prices.write_text(prices.read_text(encoding="utf-8") + extra, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(source), str(tmp_path / "out.sqlite"), "--lenient"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 3, result.stderr
    lines = result.stdout.splitlines()
    assert "WARNING: degraded export: 25 rows were skipped; see the export_issues table" in lines
    assert sum(line.startswith("WARNING: skipped ") for line in lines) == 20
    assert "WARNING: ...and 5 more issues" in lines


def test_cli_clean_lenient_export_exits_zero(tmp_path):
    source = _extraction(tmp_path / "extract")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(source), str(tmp_path / "out.sqlite"), "--lenient"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("bad", "name", "old", "new"),
    [
        ("bad_price", "qdb-price-history.tsv", "99\t2024-01-03", "99\tnot-a-date"),
        ("bad_investment", "qdb-investment-transactions.tsv", "\t2024-01-03\n", "\tnot-a-date\n"),
    ],
)
def test_malformed_rows_stay_fatal_in_lenient_mode(tmp_path, bad, name, old, new):
    source = _extraction(tmp_path / "extract", **{bad: True})
    path = source / name
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match="not-a-date"):
        export_qdb_financial_to_sqlite(source, tmp_path / "out.sqlite", lenient=True)


def test_skipped_investment_row_keeps_its_linked_register_row(tmp_path):
    out = tmp_path / "export.sqlite"
    write_transactions(
        out,
        [
            QifTransaction(
                account="Example Brokerage",
                account_type="Investing",
                date=dt.date(2024, 1, 2),
                amount=Decimal("-250.00"),
                number="native-fit",
                raw={"qdb_account_handle": 77, "qdb_internal_id": 123},
            )
        ],
    )
    (tmp_path / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n7\tExample Fund\tEXF\n", encoding="utf-8"
    )
    (tmp_path / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n", encoding="utf-8"
    )
    record = bytearray(211)
    struct.pack_into("<I", record, 0, 123)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 77, 3) + record
    )
    legacy = bytearray(961)
    struct.pack_into("<I", legacy, 0, 9001)
    legacy[0x81 : 0x81 + len("native-fit")] = b"native-fit"
    (tmp_path / "qdb-type-086.bin").write_bytes(struct.pack("<II", 961, 1) + legacy)
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        INVESTMENT_HEADER
        + "9001\t77\t3\t99\t-2.5\t101.25\t-25000\t-25000\t0\t0\t0\t0\t\t\t-25000\t17\tSold\t0\t2024-01-02\n",
        encoding="utf-8",
    )

    write_qdb_security_prices_to_sqlite(tmp_path, out)
    assert write_qdb_investment_transactions_to_sqlite(tmp_path, out, lenient=True) == (0, 0)

    (transaction_id,) = _query(out, "SELECT id FROM transactions")[0]
    assert _query(out, "SELECT transaction_id, native_ref FROM export_issues") == [
        (transaction_id, "77/3")
    ]
    assert _query(out, "SELECT COUNT(*) FROM investment_transactions") == [(0,)]
