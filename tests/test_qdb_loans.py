import sqlite3
import struct

from qdb_fixtures import write_catalog

from qdf_tools.qdb_budgets import write_qdb_budgets_to_sqlite
from qdf_tools.qdb_financial import (
    write_qdb_category_catalog_to_sqlite,
    write_qdb_scheduled_transactions_to_sqlite,
)
from qdf_tools.qdb_loans import write_qdb_loans_to_sqlite
from qdf_tools.sqlite_export import write_transactions


def _qdb_date(year, month, day):
    return struct.pack("<BBH", day, month, year - 1900)


def _fixed(size, records):
    return struct.pack("<II", size, len(records)) + b"".join(records)


def test_loans_rate_changes_splits_and_schedule_link(tmp_path):
    destination = tmp_path / "out.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as connection:
        connection.execute(
            "INSERT INTO accounts(name, qdb_handle) VALUES ('Checking', 8), ('Example Mortgage', 902)"
        )
        connection.execute("INSERT INTO categories(name, qdb_handle) VALUES ('Interest', 7107)")

    loan = bytearray(2560)
    struct.pack_into("<IH", loan, 0, 500, 902)
    struct.pack_into("<qi", loan, 0x12, 25_000_000, 3000)
    struct.pack_into("<H", loan, 0x22, 12)
    struct.pack_into("<H", loan, 0x28, 2)  # daily
    struct.pack_into("<I", loan, 0x2A, 7107)  # interest category
    loan[0x9F8] = 2  # length in months
    loan[0x24:0x28] = _qdb_date(2020, 3, 1)
    loan[0x38:0x46] = b"Example Lender"
    struct.pack_into("<H", loan, 0x87, 8)
    struct.pack_into("<H", loan, 0xA1, 3)
    for line, (target, cents) in enumerate([(902, -100_000), (7107, -50_000), (902, 0)]):
        struct.pack_into("<I", loan, 0xA3 + 77 * line, target)
        struct.pack_into("<q", loan, 0xA3 + 77 * line + 0xC, cents)
    (tmp_path / "qdb-type-0cb.bin").write_bytes(_fixed(2560, [loan]))
    rates = []
    for qid, loan_qid, date, rate, cents in [
        (601, 500, (2021, 4, 1), 6.5, -110_000),
        (600, 500, (2020, 4, 1), 6.5, -100_000),
        (602, 999, (2020, 4, 1), 1.0, -1),  # no such loan
    ]:
        rates.append(struct.pack("<II4sdq", qid, loan_qid, _qdb_date(*date), rate, cents))
    (tmp_path / "qdb-type-0cc.bin").write_bytes(_fixed(28, rates))
    header = (
        "qid\taccount\ttransfer_account\tcategory\tnext_date\tend_date\tremaining_payments\t"
        "amount_cents\tstored_amount_cents\tamount_type\tpayee\tmemo\tfrequency\tmethod\t"
        "lead_days\tremind_type\tis_loan_payment\n"
    )
    (tmp_path / "qdb-scheduled-transactions.tsv").write_text(
        header + "2\t8\t902\t0\t2026-10-01\t\t999\t-150000\t-150000\t0\tExample Lender\t\t"
        "Monthly\tPayment\t5\t0\t1\n"
        "3\t8\t0\t902\t2026-10-01\t\t999\t-500\t-500\t0\tExample Lender\t\tMonthly\tPayment\t5\t0\t0\n",
        encoding="utf-8",
    )

    assert write_qdb_loans_to_sqlite(tmp_path, destination) == 1
    write_qdb_scheduled_transactions_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT l.record_qid, a.name, l.lender, l.original_balance_cents, l.original_years, "
            "l.payments_per_year, l.opening_date, l.payment_kind, p.name, l.original_length, "
            "l.length_unit, l.compounding_period, c.name FROM loans l "
            "JOIN categories c ON c.id = l.interest_category_id "
            "JOIN accounts a ON a.id = l.account_id JOIN accounts p ON p.id = l.pay_from_account_id"
        ).fetchall() == [
            (500, "Example Mortgage", "Example Lender", 25_000_000, None, 12, "2020-03-01",
             "scheduled", "Checking", 30.0, "months", "daily", "Interest"),
        ]  # fmt: skip
        assert connection.execute(
            "SELECT record_qid, effective_date, rate_percent, payment_cents "
            "FROM loan_rate_changes ORDER BY effective_date"
        ).fetchall() == [(600, "2020-04-01", 6.5, -100_000), (601, "2021-04-01", 6.5, -110_000)]
        assert connection.execute(
            "SELECT line_number, a.name, c.name, amount_cents FROM loan_payment_splits s "
            "LEFT JOIN accounts a ON a.id = s.account_id "
            "LEFT JOIN categories c ON c.id = s.category_id ORDER BY line_number"
        ).fetchall() == [
            (0, "Example Mortgage", None, -100_000),
            (1, None, "Interest", -50_000),
            (2, "Example Mortgage", None, 0),
        ]
        assert connection.execute(
            "SELECT qdb_qid, loan_id IS NOT NULL FROM scheduled_transactions ORDER BY qdb_qid"
        ).fetchall() == [(2, 1), (3, 0)]


def test_category_groups_and_budget_group_names(tmp_path):
    write_catalog(tmp_path, (7101, 1, "Groceries"), (7102, 1, "Dining"))
    catalog = bytearray((tmp_path / "qdb-type-080.bin").read_bytes())
    struct.pack_into("<H", catalog, 8 + 0x32A, 1)  # Groceries -> group 1; Dining none
    (tmp_path / "qdb-type-080.bin").write_bytes(bytes(catalog))
    groups = []
    for group_id, sort_index, name in [(1, 0, b"Example Essentials"), (10, 1, b"Example Fun")]:
        record = bytearray(84)
        struct.pack_into("<II", record, 0, group_id, sort_index)
        record[8 : 8 + len(name)] = name
        groups.append(bytes(record))
    (tmp_path / "qdb-type-146.bin").write_bytes(_fixed(84, groups))

    header = bytearray(256)
    struct.pack_into("<I", header, 0, 15)
    header[4:10] = b"CARVE\0"
    items = [  # (handle, flags, kind, group)
        (1, 0x0001, 0x00, 1),
        (7101, 0x0010, 0x00, 1),
        (9, 0x0001, 0x00, 9),  # deleted group: no 0x146 record
        (8, 0x0001, 0x11, 8),
        (4242, 0x0010, 0x11, 8),
    ]
    year = bytearray(256 * (len(items) + 1))
    struct.pack_into("<IIIH", year, 0, 101, 15, 0x007E0101, len(items))
    for index, (handle, flags, kind, group) in enumerate(items, start=1):
        struct.pack_into("<II", year, 256 * index, handle, flags)
        struct.pack_into("<BI", year, 256 * index + 0xE0, kind, group)
    (tmp_path / "qdb-type-144.bin").write_bytes(
        struct.pack("<4sIIIII", b"QVAR", 1, 256, 1, 2, 256) + header
    )
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(
        struct.pack("<4sIIIII", b"QVAR", 1, 512, 1, 109, len(year)) + year
    )

    destination = tmp_path / "out.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)
    write_qdb_budgets_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT * FROM category_groups ORDER BY id").fetchall() == [
            (1, 0, "Example Essentials"),
            (10, 1, "Example Fun"),
        ]
        assert connection.execute(
            "SELECT name, group_id, group_name FROM categories ORDER BY name"
        ).fetchall() == [("Dining", None, None), ("Groceries", 1, "Example Essentials")]
        assert connection.execute(
            "SELECT item_index, group_name FROM budget_lines WHERE month = 1 ORDER BY item_index"
        ).fetchall() == [
            (0, "Example Essentials"),
            (1, "Example Essentials"),
            (2, None),
            (3, "Loan Payments"),
            (4, "Loan Payments"),
        ]


def test_loan_defaults_years_and_unknown_interest_category(tmp_path):
    destination = tmp_path / "out.sqlite"
    write_transactions(destination, [])
    loan = bytearray(2560)
    struct.pack_into("<IH", loan, 0, 501, 903)
    struct.pack_into("<qi", loan, 0x12, 1_000_000, 1500)
    struct.pack_into("<H", loan, 0x22, 12)
    struct.pack_into("<H", loan, 0x28, 9)  # unknown code reads as monthly
    struct.pack_into("<I", loan, 0x2A, 4242)  # no such category
    loan[0x9F8] = 1
    (tmp_path / "qdb-type-0cb.bin").write_bytes(_fixed(2560, [loan]))
    assert write_qdb_loans_to_sqlite(tmp_path, destination) == 1
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT original_years, original_length, length_unit, compounding_period, "
            "interest_category_id FROM loans"
        ).fetchall() == [(15.0, 15.0, "years", "monthly", None)]
