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


def test_balances_and_holdings_match_the_export():
    book, counts, warn = convert()
    assert compare_balances.compare(build(), book) == []
    balances, holdings = compare_balances.from_book(book)
    assert balances["Checking"] == Fraction("1669.50")
    assert balances["Brokerage"] == 39  # the investment account's own balance is its cash
    assert balances["Card"] == 120 and balances["Old Savings"] == 100
    assert holdings == {
        ("Brokerage", "Example Fund"): Fraction("27.5"),
        ("Brokerage", "Sample Corp"): 3,
    }
    assert counts == dict(accounts=5, categories=4, securities=2, prices=2, transactions=18)
    suffix = " (remainder in Imbalance-USD)"
    assert dict(warn) == {
        "uncategorized row" + suffix: 2,  # the house purchase and row 119
        "transfer without a matching row" + suffix: 1,
        "SoldX trade" + suffix: 1,  # its cash went to an account the export lacks
    }


def test_every_transaction_balances_and_transfers_are_not_doubled():
    book, _, _ = convert()
    values = defaultdict(Fraction)
    for tx, n, d in book.execute("select tx_guid, value_num, value_denom from splits"):
        values[tx] += Fraction(n, d)
    assert set(values.values()) == {0}
    accounts = by_name(book)
    splits = lambda tx: sorted(  # noqa: E731
        (name, Fraction(n, d))
        for name, (guid, *_) in accounts.items()
        for n, d in book.execute(
            "select quantity_num, quantity_denom from splits where tx_guid = ? and account_guid = ?",
            (tx, guid),
        )
    )
    # The card payment's two register rows are one transaction.
    card = quicken_to_gnucash.gid("transaction", 9002)
    assert splits(card) == [("Card", 120), ("Checking", -120)]
    assert not book.execute(
        "select 1 from transactions where guid = ?", (quicken_to_gnucash.gid("transaction", 9003),)
    ).fetchone()
    # The split paycheck holds its category line and the brokerage deposit it transferred.
    paycheck = quicken_to_gnucash.gid("transaction", 9004)
    assert splits(paycheck) == [("Brokerage", 100), ("Checking", 900), ("Salary", -1000)]
    # The 2:1 stock split adds the 15 shares held before it.
    split = quicken_to_gnucash.gid("investment", 9010)
    assert splits(split) == [("Example Fund", 15)]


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
