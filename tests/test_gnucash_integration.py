import importlib.util
import sqlite3
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import test_monize_integration as monize

FOLDER = Path(__file__).parents[1] / "integrations" / "gnucash"


def load(name):
    spec = importlib.util.spec_from_file_location(f"gnucash_{name}", FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


quicken_to_gnucash = load("quicken_to_gnucash")
compare_balances = load("compare_balances")


def build(path=":memory:"):
    """The Monize test's synthetic export, plus the columns this converter reads."""
    db = monize.build(path)
    db.executescript(
        """
        alter table categories add column is_income;
        alter table categories add column is_hidden;
        alter table securities add column cusip_id;
        alter table securities add column download_quotes;
        alter table investment_transactions add column register_key;
        update securities set download_quotes = 1 where symbol = 'EXF';
        update categories set is_income = (group_name like '%Income%');
        update categories set is_hidden = 1 where name = 'Dividends';
        update securities set cusip_id = '000000AA0' where symbol = 'EXF';
        """
    )
    # Quicken data the Monize test doesn't have; each case is checked in test_quicken_quirks.
    ins = monize.insert
    ins(
        db,
        "accounts",
        [
            dict(id=6, name="Mortgage", account_type="Loan", record_qid=106, qdb_handle=16),
            dict(id=7, name="Plan", account_type="Investing", record_qid=107, qdb_handle=17),
        ],
    )
    ins(
        db,
        "securities",
        [  # an ESPP lot kept as its own security, with the stock's symbol
            dict(id=9, name="Sample Corp ESPP", symbol="SMPL", qdb_security_ref=703),
            dict(id=10, name="Cash Reserve", security_type="Mutual Fund", qdb_security_ref=704),
        ],
    )

    def t(id, account, date, amount, ref, **kw):
        return (
            dict(
                id=id,
                account_id=account,
                transaction_date=date,
                amount=amount,
                qdb_register_ref=ref,
            )
            | kw
        )

    ins(
        db,
        "transactions",
        [
            # A split paycheck: salary, two lines to the one loan row for both, a 401(k) deposit
            # that names the paycheck but has no link back, and a deposit that is 5.00 off.
            t(120, 1, "2020-08-14", "690.00", 9101, payee="Paycheck"),
            t(
                121,
                6,
                "2020-08-14",
                "200.00",
                9102,
                transfer_account_id=1,
                transfer_transaction_id=120,
            ),
            t(122, 7, "2020-08-14", "80.00", 9103, transfer_account_id=1),
            t(123, 4, "2020-08-14", "25.00", 9104, transfer_account_id=1),
            # A transfer whose two legs are dated two days apart.
            t(
                124,
                1,
                "2020-09-01",
                "-300.00",
                9105,
                transfer_account_id=4,
                transfer_transaction_id=125,
            ),
            t(
                125,
                4,
                "2020-09-03",
                "300.00",
                9106,
                transfer_account_id=1,
                transfer_transaction_id=124,
            ),
            t(126, 6, "2020-01-01", "-1000.00", 9107),  # split with an opening-balance line
            t(127, 7, "2020-02-03", "60.00", 9108),  # BoughtX that names no account
            t(128, 7, "2020-03-02", "0.00", 9109),  # SMPL 2:1 split, which splits the ESPP lot too
            t(129, 7, "2020-04-02", "0.00", 9110),  # ReinvDiv of shares for $0.00
            t(130, 7, "2020-04-03", "0.01", 9111),  # Div paid in cash and shares
            t(131, 7, "2020-04-04", "-2.00", 9112),  # Bought of 0 shares: cost basis only
            # IntIncX paid out to Checking: its own row nets to 0.00.
            t(
                132,
                7,
                "2020-04-05",
                "0.00",
                9113,
                transfer_account_id=1,
                transfer_transaction_id=133,
            ),
            t(
                133,
                1,
                "2020-04-05",
                "1.25",
                9114,
                transfer_account_id=7,
                transfer_transaction_id=132,
            ),
            t(134, 7, "2020-04-06", "-5.00", 9115),  # XOut that names no account
        ],
    )
    line = lambda id, tid, n, amount, **kw: dict(  # noqa: E731
        id=id, transaction_id=tid, line_number=n, amount=amount, **kw
    )
    ins(
        db,
        "transaction_splits",
        [
            line(10, 120, 0, "1000.00", category_id=10),
            line(11, 120, 1, "-150.00", transfer_account_id=6),
            line(12, 120, 2, "-50.00", transfer_account_id=6),
            line(13, 120, 3, "-80.00", transfer_account_id=7),
            line(14, 120, 4, "-20.00", transfer_account_id=4),
            line(15, 120, 5, "-10.00", memo="no category"),
            line(16, 126, 0, "-1000.00", transfer_account_id=6),
        ],
    )
    ins(
        db,
        "investment_transactions",
        [
            dict(
                id=20 + n,
                account_id=7,
                transaction_id=tid,
                transaction_date=date,
                transaction_type=kind,
                security_id=sec,
                shares=shares,
                price="0",
                investment_amount=ia,
                cash_transfer_leg=leg,
            )
            for n, (tid, date, kind, sec, shares, ia, leg) in enumerate(
                [
                    (122, "2020-08-14", "XIn", None, "0", "80.00", "80.00"),
                    (127, "2020-02-03", "BoughtX", 9, "6", "-60.00", "60.00"),
                    (128, "2020-03-02", "StkSplit", 8, "2", "0.00", "0.00"),
                    (129, "2020-04-02", "ReinvDiv", 10, "0.004", "0.00", "0.00"),
                    (130, "2020-04-03", "Div", 10, "0.01", "0.01", "0.00"),
                    (131, "2020-04-04", "Bought", 10, "0", "-2.00", "0.00"),
                    (132, "2020-04-05", "IntIncX", None, "0", "1.25", "-1.25"),
                    (134, "2020-04-06", "XOut", None, "0", "-5.00", "-5.00"),
                ]
            )
        ],
    )
    # Cash: 80 + 0.01 - 2 - 5 (the BoughtX and IntIncX net to nothing). ESPP 6, doubled.
    ins(
        db,
        "investment_account_balance_periods",
        [dict(account_id=7, balance_date="2020-08-14", cash_balance="73.01")],
    )
    ins(
        db,
        "investment_position_balance_periods",
        [
            dict(account_id=7, security_id=9, balance_date="2020-03-02", shares="12.00000000"),
            dict(account_id=7, security_id=10, balance_date="2020-04-03", shares="0.01400000"),
        ],
    )
    db.commit()
    return db


def convert(db=None):
    book = sqlite3.connect(":memory:")
    counts, warn = quicken_to_gnucash.convert(db or build(), book)
    return book, counts, warn


def by_name(book):
    return {
        name: (guid, typ, parent, hidden, placeholder)
        for guid, name, typ, parent, hidden, placeholder in book.execute(
            "select guid, name, account_type, parent_guid, hidden, placeholder from accounts"
        )
    }


def splits(book, kind, ref, value=False):
    """Return a transaction's sorted (account name, quantity or value) splits."""
    col = "value" if value else "quantity"
    return sorted(
        (name, Fraction(n, d))
        for name, n, d in book.execute(
            f"select a.name, s.{col}_num, s.{col}_denom from splits s"
            " join accounts a on a.guid = s.account_guid where s.tx_guid = ?",
            (quicken_to_gnucash.gid(kind, ref),),
        )
    )


def written(book, kind, ref):
    key = quicken_to_gnucash.gid(kind, ref)
    return book.execute("select post_date from transactions where guid = ?", (key,)).fetchone()


def test_balances_and_holdings_match_the_export():
    book, counts, warn = convert()
    assert compare_balances.compare(build(), book) == []
    balances, holdings = compare_balances.from_book(book)
    assert balances["Checking"] == Fraction("2060.75")
    assert balances["Brokerage"] == 39  # the investment account's own balance is its cash
    assert balances["Card"] == 120 and balances["Old Savings"] == 425
    assert balances["Plan"] == Fraction("73.01") and balances["Mortgage"] == -800
    assert holdings == {
        ("Brokerage", "Example Fund"): Fraction("27.5"),
        ("Brokerage", "Sample Corp"): 3,
        ("Plan", "Sample Corp"): 0,
        ("Plan", "Sample Corp ESPP"): 12,
        ("Plan", "Cash Reserve"): Fraction("0.014"),
    }
    assert counts == dict(accounts=7, categories=4, securities=4, prices=2, transactions=28)
    assert dict(warn) == {
        "uncategorized row (in Uncategorized)": 2,  # the house purchase and row 119
        "uncategorized split line (in Uncategorized)": 1,
        "BoughtX with no transfer account (cash in Untracked Transfers)": 1,
        "SoldX with no transfer account (cash in Untracked Transfers)": 1,
        "cash move with no transfer account (in Untracked Transfers)": 1,
        "transfer without a matching row (remainder in Imbalance-USD)": 1,
        "split line and its transfer row disagree in amount (remainder in Imbalance-USD)": 1,
    }
    # Only those two are left in Imbalance-USD: the orphan transfer's 10 and the paycheck's -5.
    assert compare_balances.imbalance(book) == (5, 2)


def test_every_transaction_balances_and_transfers_are_not_doubled():
    book, _, _ = convert()
    values = defaultdict(Fraction)
    for tx, n, d in book.execute("select tx_guid, value_num, value_denom from splits"):
        values[tx] += Fraction(n, d)
    assert set(values.values()) == {0}
    # The card payment's two register rows are one transaction.
    assert splits(book, "transaction", 9002) == [("Card", 120), ("Checking", -120)]
    assert not written(book, "transaction", 9003)
    # The split paycheck holds its category line and the brokerage deposit it transferred.
    assert splits(book, "transaction", 9004) == [
        ("Brokerage", 100),
        ("Checking", 900),
        ("Salary", -1000),
    ]
    # The 2:1 stock split adds the 15 shares held before it.
    assert splits(book, "investment", 9010) == [("Example Fund", 15)]


def test_quicken_quirks():
    book, _, _ = convert()
    # One loan row for two lines, a deposit with no link back, an uncategorized line, and a
    # deposit 5.00 more than its line: each side keeps its amount, the 5.00 is Imbalance-USD.
    assert splits(book, "transaction", 9101) == [
        ("Checking", 690),
        ("Imbalance-USD", -5),
        ("Mortgage", 50),
        ("Mortgage", 150),
        ("Old Savings", 25),
        ("Plan", 80),
        ("Salary", -1000),
        ("Uncategorized", 10),
    ]
    assert not any(written(book, "transaction", r) for r in (9102, 9103, 9104))
    # Legs dated apart are one transaction, on the earlier date.
    assert splits(book, "transaction", 9105) == [("Checking", -300), ("Old Savings", 300)]
    assert written(book, "transaction", 9105) == ("2020-09-01 10:59:00",)
    assert splits(book, "transaction", 9107) == [("Mortgage", -1000), ("Opening Balances", 1000)]
    # A BoughtX that names no account: its cash comes from outside the file.
    assert splits(book, "investment", 9108) == [
        ("Sample Corp ESPP", 6),
        ("Untracked Transfers", -60),
    ]
    # Splitting SMPL splits the ESPP lot with the same symbol in the account.
    assert splits(book, "investment", 9109) == [("Sample Corp", 0), ("Sample Corp ESPP", 6)]
    assert splits(book, "investment", 9110) == [("Cash Reserve", Fraction("0.004"))]
    assert splits(book, "investment", 9111) == [
        ("Cash Reserve", Fraction("0.01")),
        ("Investment Income", Fraction("-0.01")),
        ("Plan", Fraction("0.01")),
    ]
    # A Bought of 0 shares adds to the holding's cost, not its shares.
    assert splits(book, "investment", 9112) == [("Cash Reserve", 0), ("Plan", -2)]
    assert splits(book, "investment", 9112, value=True) == [("Cash Reserve", 2), ("Plan", -2)]
    # An IntIncX whose row nets to 0.00 still pairs with the deposit it paid out.
    assert splits(book, "investment", 9113) == [
        ("Checking", Fraction("1.25")),
        ("Investment Income", Fraction("-1.25")),
    ]
    assert not written(book, "transaction", 9114)
    assert splits(book, "transaction", 9115) == [("Plan", -5), ("Untracked Transfers", 5)]


def test_accounts_categories_and_securities():
    book, _, _ = convert()
    a = by_name(book)
    parent = lambda name: next(n for n, v in a.items() if v[0] == a[name][2])  # noqa: E731
    assert a["Checking"][1] == "BANK" and a["Card"][1] == "CREDIT"
    assert parent("Card") == "Liabilities" and parent("Cottage") == "Assets"
    assert a["Brokerage"][1] == "ASSET" and a["Old Savings"][3:] == (1, 0)  # closed: hidden only
    assert (a["Example Fund"][1], parent("Example Fund")) == ("MUTUAL", "Brokerage")
    assert a["Sample Corp"][1] == "STOCK"
    assert (a["Groceries"][1], parent("Groceries"), parent("Food")) == (
        "EXPENSE",
        "Food",
        "Expenses",
    )
    assert (a["Salary"][1], a["Dividends"][3]) == ("INCOME", 1)
    assert book.execute(
        "select namespace, mnemonic, fullname, cusip, fraction, quote_flag, quote_source"
        " from commodities where mnemonic = 'EXF'"
    ).fetchone() == ("FUND", "EXF", "Example Fund", "000000AA0", 10**8, 1, "yahoo_json")
    assert book.execute("select count(*) from prices").fetchone() == (2,)


def test_guids_are_stable_across_exports():
    dump = lambda book: list(book.iterdump())  # noqa: E731
    assert dump(convert()[0]) == dump(convert()[0]) == dump(convert(monize.renumber(build()))[0])


def test_command_line_refuses_to_overwrite(tmp_path, monkeypatch):
    import pytest  # here, so docker/run.sh can import build() without pytest

    source, out = tmp_path / "quicken.sqlite", tmp_path / "book.gnucash"
    build(source).close()
    monkeypatch.setattr(sys, "argv", ["quicken_to_gnucash.py", str(source), str(out)])
    quicken_to_gnucash.main()
    book = sqlite3.connect(out)
    assert compare_balances.compare(build(), book) == []
    with pytest.raises(SystemExit):
        quicken_to_gnucash.main()
