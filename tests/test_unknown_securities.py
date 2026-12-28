"""Synthetic end-to-end tests for missing investment security identities."""

import json
import sqlite3
import struct
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from qdb_fixtures import write_catalog

from qdf_tools.qdb_financial import (
    NATIVE_INVESTMENT_SIDECAR_FIELDS,
    export_qdb_financial_to_sqlite,
    write_qdb_investment_balance_periods_to_sqlite,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_financial_sqlite.py"


def extraction(directory, trades):
    write_catalog(directory, (11, 8, "Example A"), (22, 8, "Example B"))
    for kind, size in (("0c6", 97), ("13c", 961), ("134", 211), ("144", 256)):
        (directory / f"qdb-type-{kind}.bin").write_bytes(struct.pack("<II", size, 0))
    (directory / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (directory / "qdb-type-14b-full.bin").write_bytes(struct.pack("<4sIII", b"QVAR", 1, 512, 0))
    (directory / "qdb-string-map.tsv").touch()
    (directory / "qdb-securities.tsv").write_text("qdb_security_ref\tname\tsymbol\n7\tFund\tFND\n")
    (directory / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n"
    )
    rows = ["\t".join(NATIVE_INVESTMENT_SIDECAR_FIELDS)]
    for key, (account, ref) in enumerate(trades, 1):
        rows.append(
            f"{100 + key}\t{account}\t{key}\t{ref}\t1.25\t20\t-2500\t-2500\t\t0\t0\t0"
            f"\t\t\t7500\t1\tBought\t0\t2025-03-{key:02d}"
        )
    (directory / "qdb-investment-transactions.tsv").write_text("\n".join(rows) + "\n")


def cli(directory, *options):
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(directory), str(directory / "out.sqlite"), *options],
        capture_output=True,
        text=True,
    )


def test_default_still_rejects_unknown_reference(tmp_path):
    extraction(tmp_path, [(11, 71)])
    result = cli(tmp_path)
    assert result.returncode != 0
    assert "investment row references unknown security 71" in result.stderr


def test_recovery_preserves_trades_and_withholds_affected_balances(tmp_path):
    extraction(tmp_path, [(11, 7), (11, 71), (11, 71), (11, 81), (22, 7)])
    result = cli(tmp_path, "--recover-unknown-securities")
    assert result.returncode == 0, result.stderr
    assert "WARNING: 2 unresolved" in result.stdout
    assert "Example A" not in result.stdout
    path = tmp_path / "out.sqlite"
    with closing(sqlite3.connect(path)) as db:
        meta = dict(db.execute("SELECT key, value FROM metadata"))
        assert json.loads(meta["unresolved_security_refs"]) == [71, 81]
        assert meta["security_count"] == "3"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute(
            "SELECT qdb_security_ref, name, symbol FROM securities ORDER BY qdb_security_ref"
        ).fetchall() == [
            (7, "Fund", "FND"),
            (71, "[Unresolved security 71]", None),
            (81, "[Unresolved security 81]", None),
        ]
        rows = db.execute(
            """SELECT s.qdb_security_ref, i.shares, i.price, i.transaction_amount,
                      i.transaction_type, i.transaction_date, i.investment_amount
               FROM investment_transactions i JOIN securities s ON s.id = i.security_id
               ORDER BY i.register_key"""
        ).fetchall()
        assert [r[0] for r in rows] == [7, 71, 71, 81, 7]
        assert rows[1][4:6] == ("Bought", "2025-03-02")
        assert tuple(map(float, rows[1][1:4])) == (1.25, 20, -25)
        assert float(rows[1][6]) == -25
        for rebuild in (False, True):
            if rebuild:
                write_qdb_investment_balance_periods_to_sqlite(tmp_path, path)
            for table in (
                "investment_account_balance_periods",
                "investment_position_balance_periods",
            ):
                assert db.execute(
                    f"SELECT DISTINCT a.name FROM {table} b JOIN accounts a ON a.id=b.account_id"
                ).fetchall() == [("Example B",)]


def test_known_and_zero_references_do_not_trigger_recovery(tmp_path):
    extraction(tmp_path, [(11, 7), (11, 0)])
    result = cli(tmp_path, "--recover-unknown-securities")
    assert result.returncode == 0, result.stderr
    assert "unresolved" not in result.stdout
    with closing(sqlite3.connect(tmp_path / "out.sqlite")) as db:
        assert db.execute("SELECT count(*) FROM securities").fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM investment_transactions WHERE security_id IS NULL"
        ).fetchone() == (1,)
        assert "unresolved_security_refs" not in dict(db.execute("SELECT key, value FROM metadata"))


def test_invalid_negative_reference_still_fails(tmp_path):
    extraction(tmp_path, [(11, -1)])
    with pytest.raises(ValueError, match="unknown security -1"):
        export_qdb_financial_to_sqlite(
            tmp_path, tmp_path / "out.sqlite", recover_unknown_securities=True
        )


def test_placeholder_shared_across_accounts(tmp_path):
    extraction(tmp_path, [(11, 71), (22, 71)])
    path = tmp_path / "out.sqlite"
    export_qdb_financial_to_sqlite(tmp_path, path, recover_unknown_securities=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT count(DISTINCT security_id), count(DISTINCT account_id) "
            "FROM investment_transactions"
        ).fetchone() == (1, 2)
        assert db.execute("SELECT count(*) FROM investment_account_balance_periods").fetchone() == (
            0,
        )


def test_unknown_account_still_fails_and_rolls_back(tmp_path):
    extraction(tmp_path, [(11, 71), (88, 81)])
    path = tmp_path / "out.sqlite"
    with pytest.raises(ValueError, match="unknown account"):
        export_qdb_financial_to_sqlite(tmp_path, path, recover_unknown_securities=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM securities").fetchone() == (1,)


def test_closed_account_with_unknown_security_preserves_active_balances(tmp_path):
    extraction(tmp_path, [(11, 71), (22, 7)])
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        "11\t5\t0\t1\t0\t0\t0\n"
        "22\t5\t0\t0\t0\t0\t0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="investment row references unknown security 71"):
        export_qdb_financial_to_sqlite(tmp_path, tmp_path / "strict.sqlite")

    path = tmp_path / "recovered.sqlite"
    export_qdb_financial_to_sqlite(tmp_path, path, recover_unknown_securities=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            """SELECT a.qdb_handle, a.is_closed, s.qdb_security_ref, i.transaction_amount_cents
               FROM investment_transactions i JOIN accounts a ON a.id = i.account_id
               JOIN securities s ON s.id = i.security_id ORDER BY a.qdb_handle"""
        ).fetchall() == [(11, 1, 71, -2500), (22, 0, 7, -2500)]
        assert db.execute(
            """SELECT a.qdb_handle, b.cash_balance_cents, b.investment_value_cents,
                      b.total_value_cents
               FROM investment_account_balance_periods b JOIN accounts a ON a.id = b.account_id"""
        ).fetchall() == [(22, 7500, 2500, 10000)]
        assert db.execute(
            """SELECT a.qdb_handle, s.qdb_security_ref, p.shares_numeric, p.market_value_cents
               FROM investment_position_balance_periods p JOIN accounts a ON a.id = p.account_id
               JOIN securities s ON s.id = p.security_id"""
        ).fetchall() == [(22, 7, 1.25, 2500)]
