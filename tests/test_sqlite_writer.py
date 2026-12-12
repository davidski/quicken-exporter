import datetime as dt
import sqlite3
from decimal import Decimal

import pytest

from qdf_tools.qdb_reports import REPORT_SCHEMA
from qdf_tools.qif import QifCategory, QifSplit, QifTransaction
from qdf_tools.sqlite_export import (
    SCHEMA,
    _money,
    _quantity,
    link_transfers,
    write_transactions,
)


def _write_linked(destination, rows):
    write_transactions(destination, rows)
    with sqlite3.connect(destination) as db:
        link_transfers(db)


def test_records_export_with_splits_accounts_and_schema_metadata(tmp_path):
    destination = tmp_path / "export.sqlite"
    # Read the clock on both sides of the export so a run across midnight still passes.
    today_before = dt.date.today().isoformat()
    count = write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                account_type="Banking",
                date=dt.date(2024, 12, 31),
                amount=Decimal("-42.50"),
                payee="Market",
                memo="Weekly shop",
                address=["123 Main Street"],
                category="Food:Groceries",
                splits=[
                    QifSplit(category="Food:Groceries", memo="Produce", amount=Decimal("-30.00")),
                    QifSplit(category="Food:Household", memo="Household", amount=Decimal("-12.50")),
                ],
            )
        ],
        accounts=[("Checking", "Banking")],
        categories=[QifCategory(name="Food:Groceries"), QifCategory(name="Food:Household")],
    )
    assert count == 1
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM transaction_splits").fetchone()[0] == 2
        row = db.execute(
            "SELECT transaction_date, amount, amount_numeric, payee, downloaded_payee, "
            "payee_source, memo "
            "FROM transactions"
        ).fetchone()
        assert row == (
            "2024-12-31",
            "-42.50",
            -42.5,
            "Market",
            None,
            None,
            "Weekly shop",
        )
        assert db.execute("SELECT value FROM metadata WHERE key = 'schema_version'").fetchone() == (
            "49",
        )
        extract_date = db.execute(
            "SELECT value FROM metadata WHERE key = 'extract_date'"
        ).fetchone()[0]
        assert extract_date in {today_before, dt.date.today().isoformat()}
        columns = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
        assert "address" not in columns
        assert db.execute(
            "SELECT account_name, balance_cents "
            "FROM banking_account_balance_intervals "
            "WHERE balance_date = '2024-12-31'"
        ).fetchone() == ("Checking", -4250)


def test_transactions_are_physically_ordered_by_date_desc(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(account="Checking", date=dt.date(2024, 1, 1), payee="Old"),
            QifTransaction(account="Checking", date=dt.date(2024, 1, 3), payee="New"),
            QifTransaction(account="Checking", date=dt.date(2024, 1, 2), payee="Middle"),
        ],
    )

    with sqlite3.connect(destination) as db:
        rows = db.execute("SELECT transaction_date, payee FROM transactions").fetchall()

    assert rows == [
        ("2024-01-03", "New"),
        ("2024-01-02", "Middle"),
        ("2024-01-01", "Old"),
    ]


def test_categories_are_physically_ordered_by_name(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                date=dt.date(2024, 1, 1),
                category="middle",
                splits=[QifSplit(category="alpha")],
            )
        ],
        categories=["zebra", "Apple"],
    )

    with sqlite3.connect(destination) as db:
        rows = db.execute("SELECT id, name FROM categories NOT INDEXED").fetchall()

    assert rows == [(1, "Apple"), (2, "alpha"), (3, "middle"), (4, "zebra")]


def test_banking_transaction_balances_view_is_removed(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        view = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'view' "
            "AND name = 'banking_transaction_balances'"
        ).fetchone()

    assert view is None


def test_write_transactions_drops_legacy_address_column(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        db.execute("ALTER TABLE transactions ADD COLUMN address TEXT")
        db.execute("UPDATE transactions SET address = 'discard me'")

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
    assert "address" not in columns


def test_write_transactions_removes_legacy_raw_price_date_column(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        db.execute("ALTER TABLE security_prices ADD COLUMN qdb_date_word INTEGER")

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(security_prices)")}
        version = db.execute("SELECT value FROM metadata WHERE key = 'schema_version'").fetchone()
    assert "qdb_date_word" not in columns
    assert version == ("49",)


def test_write_transactions_removes_legacy_account_raw_json_column(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        db.execute("ALTER TABLE accounts ADD COLUMN raw_json TEXT")
        db.execute(
            "INSERT INTO accounts(name, account_type, raw_json) VALUES (?, ?, ?)",
            ("Legacy", "Banking", "{}"),
        )

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(accounts)")}
        version = db.execute("SELECT value FROM metadata WHERE key = 'schema_version'").fetchone()
    assert "raw_json" not in columns
    assert version == ("49",)


def test_account_transaction_balances_view_is_removed(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        assert (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'view' "
                "AND name = 'account_transaction_balances'"
            ).fetchone()
            is None
        )


def test_banking_account_balance_intervals_accept_as_of_date_and_account_id(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                account_type="Banking",
                date=dt.date(2024, 1, 1),
                amount=Decimal("100.00"),
            ),
            QifTransaction(
                account="Checking",
                account_type="Banking",
                date=dt.date(2024, 1, 1),
                amount=Decimal("-20.10"),
            ),
            QifTransaction(
                account="Checking",
                account_type="Banking",
                date=dt.date(2024, 1, 3),
                amount=Decimal("5.25"),
            ),
            QifTransaction(
                account="Wallet",
                account_type="Cash",
                date=dt.date(2024, 1, 1),
                amount=Decimal("999.00"),
            ),
        ],
    )

    query = """
        SELECT balance_date, next_balance_date, balance_cents, balance
        FROM banking_account_balance_intervals
        WHERE account_id = :account_id
          AND date(:as_of_date) IS NOT NULL
          AND (balance_date IS NULL OR balance_date <= date(:as_of_date))
          AND (next_balance_date IS NULL OR date(:as_of_date) < next_balance_date)
    """
    with sqlite3.connect(destination) as db:
        checking_id = db.execute("SELECT id FROM accounts WHERE name = 'Checking'").fetchone()[0]
        assert db.execute(
            query, {"account_id": checking_id, "as_of_date": "2023-12-31"}
        ).fetchone() == (None, "2024-01-01", 0, 0.0)
        assert db.execute(
            query, {"account_id": checking_id, "as_of_date": "2024-01-01"}
        ).fetchone() == ("2024-01-01", "2024-01-03", 7990, 79.9)
        assert db.execute(
            query, {"account_id": checking_id, "as_of_date": "2024-01-02"}
        ).fetchone() == ("2024-01-01", "2024-01-03", 7990, 79.9)
        assert db.execute(
            query, {"account_id": checking_id, "as_of_date": "2024-01-03"}
        ).fetchone() == ("2024-01-03", None, 8515, 85.15)
        assert (
            db.execute(query, {"account_id": checking_id, "as_of_date": "not-a-date"}).fetchone()
            is None
        )
        assert db.execute(query, {"account_id": -1, "as_of_date": "2024-01-03"}).fetchone() is None


def test_category_and_tag_are_stored_in_separate_columns(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                date=dt.date(2021, 5, 6),
                amount=Decimal("-45"),
                payee="Example Airline",
                category="Travel:Air Travel",
                tag="Vacation",
                splits=[
                    QifSplit(category="Travel:Air Travel", tag="Vacation", amount=Decimal("-45"))
                ],
            )
        ],
    )

    with sqlite3.connect(destination) as db:
        transaction = db.execute("SELECT category, tag FROM transactions").fetchone()
        split = db.execute("SELECT category, tag FROM transaction_splits").fetchone()

    assert transaction == ("Travel:Air Travel", "Vacation")
    assert split == ("Travel:Air Travel", "Vacation")


def test_categories_link_by_id_with_parent_hierarchy(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                date=dt.date(2024, 1, 1),
                category="Food:Dining:Lunch",
                splits=[QifSplit(category="Auto"), QifSplit(category="[Savings]")],
            )
        ],
    )

    with sqlite3.connect(destination) as db:
        hierarchy = db.execute(
            "SELECT child.name, parent.name, child.depth FROM categories AS child "
            "LEFT JOIN categories AS parent ON parent.id = child.parent_id ORDER BY child.name"
        ).fetchall()
        transaction_category = db.execute(
            "SELECT categories.name FROM transactions "
            "JOIN categories ON categories.id = transactions.category_id"
        ).fetchone()
        split_categories = db.execute(
            "SELECT category, category_id IS NOT NULL FROM transaction_splits ORDER BY line_number"
        ).fetchall()

    assert hierarchy == [
        ("Auto", None, 0),
        ("Food", None, 0),
        ("Food:Dining", "Food", 1),
        ("Food:Dining:Lunch", "Food:Dining", 2),
    ]
    assert transaction_category == ("Food:Dining:Lunch",)
    assert split_categories == [("Auto", 1), ("[Savings]", 0)]


def _register_row(account, ref, transfer_ref, amount, category=None):
    return QifTransaction(
        account=account,
        date=dt.date(2024, 1, 1),
        amount=Decimal(amount),
        category=category,
        raw={"qdb_register_ref": ref, "qdb_transfer_register_ref": transfer_ref},
    )


def test_transfer_legs_pair_by_register_ref(tmp_path):
    destination = tmp_path / "export.sqlite"
    _write_linked(
        destination,
        [
            # Reciprocal pair.
            _register_row("Checking", 1, 2, "-100", "[Savings]"),
            _register_row("Savings", 2, 1, "100", "[Checking]"),
            # Loan leg points at a split checking row that carries no ref.
            _register_row("Loan", 3, 4, "50", "[Checking]"),
            _register_row("Checking", 4, None, "-60", "--Split--"),
            # Reused ref field on a non-transfer row must not link.
            _register_row("Checking", 5, 2, "-5", "Food"),
            # Opening balance names its own account.
            _register_row("House", 6, None, "1000", "[House]"),
            # Opening balance whose stray ref hits another row in its own account.
            _register_row("Brokerage", 7, 8, "-0.08", "[Brokerage]"),
            _register_row("Brokerage", 8, 9, "-40", "Food"),
        ],
    )

    with sqlite3.connect(destination) as db:
        links = db.execute(
            "SELECT t.qdb_register_ref, o.qdb_register_ref FROM transactions t "
            "LEFT JOIN transactions o ON o.id = t.transfer_transaction_id ORDER BY 1"
        ).fetchall()
        unpaired = db.execute("SELECT COUNT(*) FROM unpaired_transfers").fetchone()[0]

    assert links == [(1, 2), (2, 1), (3, 4), (4, None), (5, None), (6, None), (7, None), (8, None)]
    assert unpaired == 0
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT name FROM categories ORDER BY name").fetchall() == [("Food",)]


def _split_parent(account, ref, amount, lines):
    return QifTransaction(
        account=account,
        date=dt.date(2024, 1, 2),
        amount=Decimal(amount),
        category="--Split--",
        splits=[QifSplit(category=category, amount=Decimal(value)) for category, value in lines],
        raw={"qdb_register_ref": ref, "qdb_transfer_register_ref": None},
    )


# (parent ref, line number, leg ref, leg points at line's parent) per split line.
SPLIT_LINK_SQL = (
    "SELECT p.qdb_register_ref, s.line_number, leg.qdb_register_ref, "
    "leg.transfer_transaction_id = s.transaction_id "
    "FROM transaction_splits s JOIN transactions p ON p.id = s.transaction_id "
    "LEFT JOIN transactions leg ON leg.id = s.transfer_transaction_id "
    "ORDER BY 1, 2"
)


def test_split_line_links_to_its_own_transfer_leg(tmp_path):
    destination = tmp_path / "export.sqlite"
    _write_linked(
        destination,
        [
            _split_parent("Checking", 10, "-100", [("[Savings]", "-60"), ("[Brokerage]", "-40")]),
            _register_row("Savings", 11, 10, "60", "[Checking]"),
            _register_row("Brokerage", 12, 10, "40", "[Checking]"),
        ],
    )

    with sqlite3.connect(destination) as db:
        links = db.execute(SPLIT_LINK_SQL).fetchall()

    assert links == [(10, 1, 11, 1), (10, 2, 12, 1)]


def test_identical_split_lines_leave_line_links_null(tmp_path):
    destination = tmp_path / "export.sqlite"
    _write_linked(
        destination,
        [
            _split_parent("Checking", 20, "-50", [("[Savings]", "-25"), ("[Savings]", "-25")]),
            _register_row("Savings", 21, 20, "25", "[Checking]"),
        ],
    )

    with sqlite3.connect(destination) as db:
        links = db.execute(SPLIT_LINK_SQL).fetchall()
        parent_link = db.execute(
            "SELECT o.qdb_register_ref FROM transactions t "
            "JOIN transactions o ON o.id = t.transfer_transaction_id WHERE t.qdb_register_ref = 21"
        ).fetchall()

    assert links == [(20, 1, None, None), (20, 2, None, None)]
    assert parent_link == [(20,)]


def test_two_legs_claiming_one_split_line_leave_line_link_null(tmp_path):
    destination = tmp_path / "export.sqlite"
    _write_linked(
        destination,
        [
            _split_parent("Checking", 30, "-50", [("[Savings]", "-50")]),
            _register_row("Savings", 31, 30, "50", "[Checking]"),
            _register_row("Savings", 32, 30, "50", "[Checking]"),
        ],
    )

    with sqlite3.connect(destination) as db:
        links = db.execute(SPLIT_LINK_SQL).fetchall()
        parent_links = db.execute(
            "SELECT COUNT(*) FROM transactions t JOIN transactions o "
            "ON o.id = t.transfer_transaction_id WHERE o.qdb_register_ref = 30"
        ).fetchone()

    assert links == [(30, 1, None, None)]
    assert parent_links == (2,)


def test_leg_equal_to_sum_of_same_account_lines_leaves_line_links_null(tmp_path):
    destination = tmp_path / "export.sqlite"
    _write_linked(
        destination,
        [
            _split_parent("Checking", 40, "-50", [("[Savings]", "-25"), ("[Savings]", "-25")]),
            _register_row("Savings", 41, 40, "50", "[Checking]"),
        ],
    )

    with sqlite3.connect(destination) as db:
        links = db.execute(SPLIT_LINK_SQL).fetchall()
        parent_link = db.execute(
            "SELECT o.qdb_register_ref FROM transactions t "
            "JOIN transactions o ON o.id = t.transfer_transaction_id WHERE t.qdb_register_ref = 41"
        ).fetchall()

    assert links == [(40, 1, None, None), (40, 2, None, None)]
    assert parent_link == [(40,)]


def test_split_transfer_column_migrates_from_previous_shape(tmp_path):
    destination = tmp_path / "export.sqlite"
    rows = [
        _split_parent("Checking", 10, "-100", [("[Savings]", "-60"), ("[Brokerage]", "-40")]),
        _register_row("Savings", 11, 10, "60", "[Checking]"),
        _register_row("Brokerage", 12, 10, "40", "[Checking]"),
    ]
    _write_linked(destination, rows)
    # Rebuild transaction_splits in the shape written before this column existed.
    with sqlite3.connect(destination) as db:
        db.execute("DROP INDEX IF EXISTS ix_splits_transfer")
        db.execute("ALTER TABLE transaction_splits RENAME TO transaction_splits_current")
        db.execute(
            """CREATE TABLE transaction_splits (
                id INTEGER PRIMARY KEY,
                transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
                line_number INTEGER NOT NULL,
                category TEXT,
                category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
                transfer_account TEXT,
                memo TEXT,
                tag TEXT,
                amount TEXT,
                amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
                UNIQUE(transaction_id, line_number)
            )"""
        )
        db.execute(
            "INSERT INTO transaction_splits SELECT id, transaction_id, line_number, category, "
            "category_id, transfer_account, memo, tag, amount FROM transaction_splits_current"
        )
        db.execute("DROP TABLE transaction_splits_current")

    _write_linked(destination, rows)

    with sqlite3.connect(destination) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(transaction_splits)")}
        index = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'ix_splits_transfer'"
        ).fetchall()
        links = db.execute(SPLIT_LINK_SQL).fetchall()

    assert "transfer_transaction_id" in columns
    assert index == [("ix_splits_transfer",)]
    assert links == [(10, 1, 11, 1), (10, 2, 12, 1)]


def test_unexpected_cleared_value_is_rejected(tmp_path):
    destination = tmp_path / "export.sqlite"
    with pytest.raises(sqlite3.IntegrityError, match=r"CHECK constraint failed: .*cleared"):
        write_transactions(
            destination,
            [QifTransaction(account="Checking", date=dt.date(2024, 1, 1), cleared="?")],
        )


def test_old_unconstrained_tables_are_recreated_with_checks(tmp_path):
    destination = tmp_path / "export.sqlite"
    with sqlite3.connect(destination) as db:
        db.execute("CREATE TABLE fi_transactions (id INTEGER PRIMARY KEY, link_method TEXT)")

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'fi_transactions'").fetchone()[
            0
        ]
    assert "CHECK (link_method" in sql


def test_deleting_an_account_cascades_to_its_rows(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Internal",
                date=dt.date(2024, 1, 1),
                category="--Split--",
                splits=[QifSplit(category="Food")],
            ),
            QifTransaction(account="Checking", date=dt.date(2024, 1, 1)),
        ],
    )

    with sqlite3.connect(destination) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("DELETE FROM accounts WHERE name = 'Internal'")
        assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM transaction_splits").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM pragma_foreign_key_check").fetchone()[0] == 0


def test_money_and_quantities_have_fixed_scale(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                date=dt.date(2024, 1, 2),
                amount=Decimal(4210) / Decimal(100),
                commission=Decimal("-0.001"),
                price=Decimal("1E+1"),
                quantity=Decimal("2.5"),
                splits=[QifSplit(category="Food", amount=Decimal(42))],
            )
        ],
    )

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT amount, commission, price, quantity FROM transactions"
        ).fetchone() == ("42.10", "0.00", "10.00000000", "2.50000000")
        assert db.execute("SELECT amount FROM transaction_splits").fetchone() == ("42.00",)
        assert db.execute(
            "SELECT amount_cents, commission_cents, typeof(amount_cents) FROM transactions"
        ).fetchone() == (4210, 0, "integer")
        assert db.execute("SELECT amount_cents FROM transaction_splits").fetchone() == (4200,)
        # The documented money columns, listed independently of CENTS_SOURCE_COLUMNS
        # so dropping one from that constant fails here.
        for table, cents_columns in {
            "budgets": {"budget_amount_cents", "secondary_amount_cents"},
            "investment_transactions": {
                "investment_amount_cents",
                "transaction_amount_cents",
                "native_cash_balance_cents",
            },
            "investment_account_balance_periods": {
                "cash_balance_cents",
                "investment_value_cents",
                "total_value_cents",
            },
            "investment_position_balance_periods": {"market_value_cents"},
            "transactions": {"amount_cents", "commission_cents"},
            "transaction_splits": {"amount_cents"},
            "scheduled_transactions": {"amount_cents", "stored_amount_cents"},
            "scheduled_transaction_splits": {"amount_cents"},
            "fi_transactions": {"amount_cents"},
        }.items():
            columns = {row[1] for row in db.execute(f"PRAGMA table_xinfo({table})")}
            assert cents_columns <= columns, table


@pytest.mark.parametrize("value", ["NaN", "sNaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("formatter", [_money, _quantity])
def test_non_finite_values_are_rejected(formatter, value):
    with pytest.raises(ValueError, match=value):
        formatter(Decimal(value))


def test_fi_and_stored_amounts_have_numeric_and_cents_columns(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        db.execute("INSERT INTO fi_transactions(amount, qdb_internal_id) VALUES ('-42.10', 1)")
        db.execute(
            "INSERT INTO scheduled_transactions(qdb_qid, stored_amount, entry_mode) "
            "VALUES (1, '0.29', 'remind')"
        )
        assert db.execute(
            "SELECT amount_numeric, amount_cents FROM fi_transactions"
        ).fetchone() == (
            -42.1,
            -4210,
        )
        assert db.execute(
            "SELECT stored_amount_numeric, stored_amount_cents FROM scheduled_transactions"
        ).fetchone() == (0.29, 29)


def test_old_cleared_check_is_rebuilt(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        db.execute("PRAGMA writable_schema = ON")
        db.execute(
            "UPDATE sqlite_master SET sql = REPLACE(sql, ?, ?) "
            "WHERE name IN ('transactions', 'fi_transactions')",
            ("IN ('c', 'R')", "IN ('*', 'c', 'X', 'R')"),
        )
    # A column the writer still has to drop, so an ALTER runs after the rebuild.
    with sqlite3.connect(destination) as db:
        db.execute("ALTER TABLE investment_transactions ADD COLUMN register_ref INTEGER")

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        for table in ("transactions", "fi_transactions"):
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
            assert "cleared IN ('c', 'R')" in sql
        assert db.execute("SELECT COUNT(*) FROM unpaired_transfers").fetchone() == (0,)


def test_transaction_without_an_account_is_rejected(tmp_path):
    with pytest.raises(sqlite3.IntegrityError, match="transactions.account_id"):
        write_transactions(tmp_path / "export.sqlite", [QifTransaction(account=None)])


def test_duplicate_register_ref_fails_the_export(tmp_path):
    rows = [_register_row("Checking", 1, None, "1", "Food") for _ in range(2)]

    with pytest.raises(sqlite3.IntegrityError, match="qdb_register_ref"):
        write_transactions(tmp_path / "export.sqlite", rows)


def test_non_strict_export_is_rebuilt_as_strict(tmp_path):
    destination = tmp_path / "export.sqlite"
    with sqlite3.connect(destination) as db:
        db.executescript((SCHEMA + REPORT_SCHEMA).replace(") STRICT;", ");"))

    write_transactions(destination, [_register_row("Checking", 1, None, "1", "Food")])

    with sqlite3.connect(destination) as db:
        tables = db.execute("SELECT name, strict FROM pragma_table_list WHERE type = 'table'")
        assert {name for name, strict in tables if not strict} <= {
            "sqlite_schema",
            "sqlite_temp_schema",
        }
        for (view,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'view'").fetchall():
            db.execute(f"SELECT * FROM {view}").fetchall()
        assert db.execute("SELECT amount_cents, amount_numeric FROM transactions").fetchone() == (
            100,
            1.0,
        )


def test_rewrite_drops_qdb_record_type(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        for table in ("transactions", "fi_transactions"):
            db.execute(f"ALTER TABLE {table} ADD COLUMN qdb_record_type TEXT NOT NULL DEFAULT 'x'")

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        for table in ("transactions", "fi_transactions"):
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            assert "qdb_record_type" not in columns


def test_export_without_reports_has_empty_report_tables(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT COUNT(*) FROM reports").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM report_readable").fetchone() == (0,)
        assert db.execute("SELECT value FROM metadata WHERE key = 'schema_version'").fetchone() == (
            "49",
        )


def test_rewrite_recreates_scheduled_transactions_without_entry_mode(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        db.execute("DROP TABLE scheduled_transaction_splits")
        db.execute("DROP TABLE scheduled_transactions")
        db.execute(
            "CREATE TABLE scheduled_transactions (id INTEGER PRIMARY KEY, "
            "qdb_qid INTEGER NOT NULL UNIQUE, reminder_lead_days INTEGER) STRICT"
        )

    write_transactions(destination, [])

    with sqlite3.connect(destination) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(scheduled_transactions)")}
    assert {"entry_mode", "lead_days"} <= columns
    assert "reminder_lead_days" not in columns
