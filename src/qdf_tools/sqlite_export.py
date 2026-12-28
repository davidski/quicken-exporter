"""Transaction-focused SQLite export with stable, queryable tables."""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path

from .qdb_reports import REPORT_SCHEMA
from .qif import QifCategory, QifTransaction

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    account_type TEXT CHECK (account_type IN (
        'Banking', 'Cash', 'Credit Card', 'Loan', 'Asset', 'House', 'Vehicle', 'Investing'
    )),
    qdb_handle INTEGER UNIQUE,
    is_closed INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
    is_separate INTEGER NOT NULL DEFAULT 0 CHECK (is_separate IN (0, 1)),
    is_hidden INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden IN (0, 1)),
    is_hidden_in_bar INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden_in_bar IN (0, 1)),
    is_hidden_in_list INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden_in_list IN (0, 1)),
    account_subtype TEXT,
    ira_type TEXT,
    is_tax_deferred INTEGER CHECK (is_tax_deferred IN (0, 1)),
    is_single_mutual_fund INTEGER CHECK (is_single_mutual_fund IN (0, 1)),
    credit_limit_cents INTEGER,
    description TEXT,
    record_qid INTEGER UNIQUE,
    fi_bid INTEGER,
    is_positions_only INTEGER CHECK (is_positions_only IN (0, 1)),
    is_reconciled INTEGER CHECK (is_reconciled IN (0, 1)),
    has_unfinished_reconciliation INTEGER CHECK (has_unfinished_reconciliation IN (0, 1)),
    last_statement_date TEXT,
    last_statement_balance_cents INTEGER
) STRICT;
-- One row per completed reconciliation (0x09c). account_id is NULL when the
-- account no longer exists.
CREATE TABLE account_reconciliations (
    id INTEGER PRIMARY KEY,
    account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
    account_record_qid INTEGER NOT NULL,
    last_cleared_date TEXT,
    opening_balance TEXT NOT NULL,
    ending_balance TEXT NOT NULL,
    -- Inferred: the account's first statement, with opening balance 0.
    is_opening_statement INTEGER NOT NULL DEFAULT 0 CHECK (is_opening_statement IN (0, 1)),
    opening_balance_numeric REAL GENERATED ALWAYS AS (CAST(opening_balance AS REAL)) VIRTUAL,
    opening_balance_cents INTEGER GENERATED ALWAYS AS (
        CAST(ROUND(CAST(opening_balance AS REAL) * 100) AS INTEGER)
    ) VIRTUAL,
    ending_balance_numeric REAL GENERATED ALWAYS AS (CAST(ending_balance AS REAL)) VIRTUAL,
    ending_balance_cents INTEGER GENERATED ALWAYS AS (
        CAST(ROUND(CAST(ending_balance AS REAL) * 100) AS INTEGER)
    ) VIRTUAL
) STRICT;
CREATE TABLE categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    -- Budgets and reports join on the handle, so a duplicate fails the export.
    qdb_handle INTEGER UNIQUE,
    parent_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    -- 0x80 +0x32A; joins category_groups.id. No FK: a deleted group may linger.
    group_id INTEGER,
    group_name TEXT,
    tax_line_item_ref INTEGER,
    tax_line_item_label TEXT,
    tax_line_item_level TEXT CHECK (tax_line_item_level IN ('section', 'part', 'line')),
    is_hidden INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden IN (0, 1)),
    -- 0x80 +0x04: 1 income, 0 expense; NULL when the catalog has no type for it.
    is_income INTEGER CHECK (is_income IN (0, 1))
) STRICT;
CREATE TABLE category_groups (
    id INTEGER PRIMARY KEY,
    sort_index INTEGER NOT NULL,
    name TEXT NOT NULL
) STRICT;
CREATE TABLE budget_category_remainders (
    qdb_handle INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    parent_name TEXT NOT NULL
) STRICT;
-- Type-0x80 account records that Quicken's native account list omits, such as
-- a deleted account a budget still references.
CREATE TABLE account_orphans (
    qdb_handle INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    account_type TEXT
) STRICT;
CREATE TABLE paychecks (
    qdb_handle INTEGER PRIMARY KEY,
    record_qid INTEGER NOT NULL UNIQUE,
    name TEXT NOT NULL,
    gross_amount TEXT NOT NULL,
    gross_amount_numeric REAL GENERATED ALWAYS AS (CAST(gross_amount AS REAL)) VIRTUAL,
    gross_amount_cents INTEGER GENERATED ALWAYS AS (
        CAST(ROUND(CAST(gross_amount AS REAL) * 100) AS INTEGER)
    ) VIRTUAL
) STRICT;
CREATE TABLE paycheck_splits (
    paycheck_qdb_handle INTEGER NOT NULL REFERENCES paychecks(qdb_handle) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    target_qdb_handle INTEGER NOT NULL,
    line_type INTEGER NOT NULL,
    -- Types 0, 3, 4, 5 and 7 and up have no confirmed role and stay NULL.
    line_type_name TEXT GENERATED ALWAYS AS (
        CASE line_type
            WHEN 1 THEN 'gross_pay'
            WHEN 2 THEN 'employee_deduction'
            WHEN 6 THEN 'employer_contribution'
        END
    ) VIRTUAL,
    amount TEXT NOT NULL,
    memo TEXT,
    -- Derived from the IDs, so it stays right after ON DELETE SET NULL.
    target_kind TEXT GENERATED ALWAYS AS (
        CASE
            WHEN account_id IS NOT NULL THEN 'account'
            WHEN category_id IS NOT NULL THEN 'category'
            ELSE 'unresolved'
        END
    ) VIRTUAL,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    CHECK (account_id IS NULL OR category_id IS NULL),
    PRIMARY KEY (paycheck_qdb_handle, line_number)
) STRICT, WITHOUT ROWID;
CREATE TABLE tags (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    qdb_handle INTEGER,
    is_hidden INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden IN (0, 1)),
    description TEXT
) STRICT;
CREATE TABLE budgets (
    budget_qid INTEGER NOT NULL,
    budget_name TEXT NOT NULL,
    budget_date TEXT NOT NULL CHECK (date(budget_date) IS budget_date),
    fiscal_year INTEGER NOT NULL,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    item_count INTEGER NOT NULL,
    item_index INTEGER NOT NULL,
    target_qdb_handle INTEGER NOT NULL,
    target_kind INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    group_name TEXT,
    is_group_row INTEGER NOT NULL CHECK (is_group_row IN (0, 1)),
    is_budgeted INTEGER NOT NULL CHECK (is_budgeted IN (0, 1)),
    is_parent_rollup INTEGER NOT NULL CHECK (is_parent_rollup IN (0, 1)),
    is_everything_else INTEGER NOT NULL CHECK (is_everything_else IN (0, 1)),
    is_summary_row INTEGER NOT NULL DEFAULT 0 CHECK (is_summary_row IN (0, 1)),
    is_whole_parent INTEGER NOT NULL CHECK (is_whole_parent IN (0, 1)),
    is_income INTEGER NOT NULL CHECK (is_income IN (0, 1)),
    rollover_enabled INTEGER NOT NULL CHECK (rollover_enabled IN (0, 1)),
    budget_amount TEXT NOT NULL,
    secondary_amount TEXT NOT NULL,
    budget_amount_numeric REAL GENERATED ALWAYS AS (CAST(budget_amount AS REAL)) VIRTUAL,
    secondary_amount_numeric REAL GENERATED ALWAYS AS (CAST(secondary_amount AS REAL)) VIRTUAL,
    budget_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(budget_amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    secondary_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(secondary_amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    PRIMARY KEY (budget_qid, year, month, item_index)
) STRICT, WITHOUT ROWID;
CREATE TABLE securities (
    id INTEGER PRIMARY KEY,
    qdb_security_ref INTEGER NOT NULL UNIQUE,
    name TEXT NOT NULL,
    symbol TEXT,
    uses_average_cost INTEGER NOT NULL DEFAULT 0 CHECK (uses_average_cost IN (0, 1)),
    security_type_code INTEGER,
    security_type TEXT,
    asset_class_code INTEGER,
    asset_class TEXT,
    cusip_id TEXT,
    is_watched INTEGER CHECK (is_watched IN (0, 1)),
    is_hidden INTEGER CHECK (is_hidden IN (0, 1)),
    download_quotes INTEGER CHECK (download_quotes IN (0, 1)),
    bond_type_code INTEGER,
    bond_type TEXT,
    coupon_rate REAL,
    -- 0x0f2 +0x109: the stock an ESPP or employee stock option security is based on.
    underlying_security_id INTEGER REFERENCES securities(id) ON DELETE SET NULL
) STRICT;
CREATE TABLE security_prices (
    security_id INTEGER NOT NULL REFERENCES securities(id) ON DELETE CASCADE,
    price_date TEXT NOT NULL CHECK (date(price_date) IS price_date),
    price TEXT NOT NULL,
    high TEXT,
    low TEXT,
    volume INTEGER,
    price_numeric REAL GENERATED ALWAYS AS (CAST(price AS REAL)) VIRTUAL,
    high_numeric REAL GENERATED ALWAYS AS (CAST(high AS REAL)) VIRTUAL,
    low_numeric REAL GENERATED ALWAYS AS (CAST(low AS REAL)) VIRTUAL,
    PRIMARY KEY (security_id, price_date)
) STRICT, WITHOUT ROWID;
CREATE TABLE export_issues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL,
    severity TEXT NOT NULL,
    account TEXT,
    native_ref TEXT,
    issue_date TEXT,
    amount TEXT,
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    message TEXT NOT NULL
) STRICT;
CREATE TABLE investment_transactions (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    register_key INTEGER NOT NULL,
    transaction_date TEXT NOT NULL CHECK (date(transaction_date) IS transaction_date),
    transaction_type TEXT NOT NULL,
    security_id INTEGER REFERENCES securities(id) ON DELETE SET NULL,
    shares TEXT NOT NULL,
    price TEXT NOT NULL,
    shares_numeric REAL GENERATED ALWAYS AS (CAST(shares AS REAL)) VIRTUAL,
    price_numeric REAL GENERATED ALWAYS AS (CAST(price AS REAL)) VIRTUAL,
    investment_amount TEXT NOT NULL,
    investment_amount_numeric REAL GENERATED ALWAYS AS (CAST(investment_amount AS REAL)) VIRTUAL,
    transaction_amount TEXT NOT NULL,
    transaction_amount_numeric REAL GENERATED ALWAYS AS (CAST(transaction_amount AS REAL)) VIRTUAL,
    backfill_pair_ref INTEGER,
    is_backfill_cash INTEGER NOT NULL DEFAULT 0 CHECK (is_backfill_cash IN (0, 1)),
    transfer_qdb_register_ref INTEGER,
    transfer_account_qdb_handle INTEGER,
    is_shares_transfer_out INTEGER NOT NULL DEFAULT 0 CHECK (is_shares_transfer_out IN (0, 1)),
    acquired_date TEXT CHECK (date(acquired_date) IS acquired_date),
    cost_basis_amount TEXT,
    cash_basis_leg TEXT,
    cash_remainder_leg TEXT,
    cash_transfer_leg TEXT,
    contribution_tax_year INTEGER,
    -- Employee stock options: the register ref of the linked Grant row; NULL when none.
    grant_ref INTEGER,
    native_cash_balance TEXT NOT NULL,
    native_cash_balance_numeric REAL GENERATED ALWAYS AS (CAST(native_cash_balance AS REAL)) VIRTUAL,
    investment_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(investment_amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    transaction_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(transaction_amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    native_cash_balance_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(native_cash_balance AS REAL) * 100) AS INTEGER)) VIRTUAL,
    cost_basis_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(cost_basis_amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    cash_basis_leg_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(cash_basis_leg AS REAL) * 100) AS INTEGER)) VIRTUAL,
    cash_remainder_leg_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(cash_remainder_leg AS REAL) * 100) AS INTEGER)) VIRTUAL,
    cash_transfer_leg_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(cash_transfer_leg AS REAL) * 100) AS INTEGER)) VIRTUAL,
    -- transfer_account_qdb_handle resolved by account handle only; NULL when it matches none.
    transfer_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    UNIQUE(account_id, register_key)
) STRICT;
CREATE TABLE investment_account_balance_periods (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    balance_date TEXT NOT NULL CHECK (date(balance_date) IS balance_date),
    next_balance_date TEXT CHECK (date(next_balance_date) IS next_balance_date),
    cash_balance TEXT NOT NULL,
    cash_balance_status TEXT NOT NULL DEFAULT 'unanchored_opening_balance'
        CHECK (cash_balance_status IN ('anchored', 'unanchored_opening_balance')),
    cash_balance_source TEXT NOT NULL DEFAULT 'native_transaction_types'
        CHECK (cash_balance_source IN (
            'native_qaccess_balance_series',
            'native_transaction_types',
            'native_transaction_types+backfill_pair_metadata'
        )),
    investment_value TEXT NOT NULL,
    total_value TEXT NOT NULL,
    cash_balance_numeric REAL GENERATED ALWAYS AS (CAST(cash_balance AS REAL)) VIRTUAL,
    investment_value_numeric REAL GENERATED ALWAYS AS (CAST(investment_value AS REAL)) VIRTUAL,
    total_value_numeric REAL GENERATED ALWAYS AS (CAST(total_value AS REAL)) VIRTUAL,
    cash_balance_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(cash_balance AS REAL) * 100) AS INTEGER)) VIRTUAL,
    investment_value_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(investment_value AS REAL) * 100) AS INTEGER)) VIRTUAL,
    total_value_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(total_value AS REAL) * 100) AS INTEGER)) VIRTUAL,
    CHECK (next_balance_date > balance_date),
    PRIMARY KEY (account_id, balance_date)
) STRICT, WITHOUT ROWID;
CREATE TABLE investment_position_balance_periods (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    security_id INTEGER NOT NULL REFERENCES securities(id) ON DELETE CASCADE,
    balance_date TEXT NOT NULL CHECK (date(balance_date) IS balance_date),
    next_balance_date TEXT CHECK (date(next_balance_date) IS next_balance_date),
    shares TEXT NOT NULL,
    price TEXT,
    market_value TEXT NOT NULL,
    shares_numeric REAL GENERATED ALWAYS AS (CAST(shares AS REAL)) VIRTUAL,
    price_numeric REAL GENERATED ALWAYS AS (CAST(price AS REAL)) VIRTUAL,
    market_value_numeric REAL GENERATED ALWAYS AS (CAST(market_value AS REAL)) VIRTUAL,
    market_value_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(market_value AS REAL) * 100) AS INTEGER)) VIRTUAL,
    CHECK (next_balance_date > balance_date),
    PRIMARY KEY (account_id, security_id, balance_date)
) STRICT, WITHOUT ROWID;
CREATE TABLE transactions (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    transaction_date TEXT NOT NULL CHECK (date(transaction_date) IS transaction_date),
    amount TEXT NOT NULL,
    payee TEXT,
    downloaded_payee TEXT,
    payee_source TEXT
        CHECK (payee_source IS NULL OR payee_source = 'QDB register displayed payee'),
    memo TEXT,
    number TEXT,
    fit_id TEXT,
    security TEXT,
    security_id INTEGER REFERENCES securities(id) ON DELETE SET NULL,
    price TEXT,
    quantity TEXT,
    commission TEXT,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    quantity_numeric REAL GENERATED ALWAYS AS (CAST(quantity AS REAL)) VIRTUAL,
    price_numeric REAL GENERATED ALWAYS AS (CAST(price AS REAL)) VIRTUAL,
    commission_numeric REAL GENERATED ALWAYS AS (CAST(commission AS REAL)) VIRTUAL,
    category TEXT,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    tag TEXT,
    tag_id INTEGER REFERENCES tags(id) ON DELETE SET NULL,
    transfer_account TEXT,
    transfer_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    transfer_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    cleared TEXT CHECK (cleared IS NULL OR cleared IN ('c', 'R')),
    qdb_internal_id INTEGER,
    qdb_register_ref INTEGER,
    transfer_qdb_register_ref INTEGER,
    statement_id INTEGER REFERENCES account_reconciliations(id) ON DELETE SET NULL,
    is_paycheck INTEGER NOT NULL DEFAULT 0 CHECK (is_paycheck IN (0, 1)),
    paycheck_qdb_handle INTEGER REFERENCES paychecks(qdb_handle) ON DELETE SET NULL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    commission_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(commission AS REAL) * 100) AS INTEGER)) VIRTUAL
) STRICT;
-- Quicken's per-transaction note and flag; only transactions with either.
CREATE TABLE transaction_notes (
    transaction_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE,
    note TEXT,
    is_flagged INTEGER NOT NULL CHECK (is_flagged IN (0, 1)),
    flag_color TEXT CHECK (flag_color IN ('Red', 'Yellow', 'Green', 'Blue', 'White')),
    CHECK ((is_flagged = 1) = (flag_color IS NOT NULL)),
    CHECK (note IS NOT NULL OR is_flagged = 1)
) STRICT;
-- Stored specific-ID lot matches only; Quicken matches every other close FIFO
-- or at average cost when a report runs. security_open_lots is the replayed result.
CREATE TABLE security_lot_sales (
    acquisition_transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    entry_index INTEGER NOT NULL CHECK (entry_index BETWEEN 0 AND 9),
    closing_transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    close_date TEXT NOT NULL CHECK (date(close_date) IS close_date),
    shares_in_lot_terms TEXT NOT NULL,
    shares_in_close_terms TEXT NOT NULL,
    shares_in_lot_terms_numeric REAL GENERATED ALWAYS AS (CAST(shares_in_lot_terms AS REAL)) VIRTUAL,
    shares_in_close_terms_numeric REAL GENERATED ALWAYS AS (CAST(shares_in_close_terms AS REAL)) VIRTUAL,
    PRIMARY KEY (acquisition_transaction_id, seq, entry_index)
) STRICT, WITHOUT ROWID;
-- Open lots at the export, from the capital-gains lot replay. A holding the replay
-- cannot model is one row with NULL acquisition and basis, and a reason.
CREATE TABLE security_open_lots (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    security_id INTEGER NOT NULL REFERENCES securities(id) ON DELETE CASCADE,
    acquisition_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    acquired_date TEXT CHECK (date(acquired_date) IS acquired_date),
    shares TEXT NOT NULL,
    cost_basis_amount TEXT,
    basis_method TEXT CHECK (basis_method IN ('specific', 'fifo', 'average')),
    reason TEXT,
    shares_numeric REAL GENERATED ALWAYS AS (CAST(shares AS REAL)) VIRTUAL,
    cost_basis_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(cost_basis_amount AS REAL) * 100) AS INTEGER)) VIRTUAL
) STRICT;
-- Every lot a close consumed, from the same replay, for holdings whose whole replay
-- succeeded. Replay-derived, not read from Quicken; security_lot_sales is the stored part.
CREATE TABLE security_lot_closes (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    security_id INTEGER NOT NULL REFERENCES securities(id) ON DELETE CASCADE,
    acquisition_transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    closing_transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    close_date TEXT NOT NULL CHECK (date(close_date) IS close_date),
    shares_in_lot_terms TEXT NOT NULL,
    shares_in_close_terms TEXT NOT NULL,
    match_source TEXT NOT NULL CHECK (match_source IN ('specific', 'fifo')),
    basis_method TEXT NOT NULL CHECK (basis_method IN ('lot', 'average')),
    close_kind TEXT NOT NULL CHECK (close_kind IN ('sold', 'removed', 'transfer_out')),
    discrepancy TEXT CHECK (discrepancy IN ('over_assigned', 'split_units')),
    shares_in_lot_terms_numeric REAL GENERATED ALWAYS AS (CAST(shares_in_lot_terms AS REAL)) VIRTUAL,
    shares_in_close_terms_numeric REAL GENERATED ALWAYS AS (CAST(shares_in_close_terms AS REAL)) VIRTUAL
) STRICT;
-- One row per account and security with investment history: whether its closes are in
-- security_lot_closes, and why not or what to watch for.
CREATE TABLE security_lot_close_coverage (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    security_id INTEGER NOT NULL REFERENCES securities(id) ON DELETE CASCADE,
    is_replayed INTEGER NOT NULL CHECK (is_replayed IN (0, 1)),
    close_count INTEGER NOT NULL,
    reason TEXT,
    detail TEXT,
    PRIMARY KEY (account_id, security_id)
) STRICT;
CREATE TABLE transaction_attachments (
    id INTEGER PRIMARY KEY,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    qdb_qid INTEGER NOT NULL UNIQUE,
    attachment_type TEXT NOT NULL CHECK (attachment_type IN (
        'statement', 'check', 'receipt', 'invoice', 'confirmation', 'warranty', 'other'
    )),
    original_filename TEXT,
    extension TEXT,
    attachment_date TEXT CHECK (date(attachment_date) IS attachment_date),
    second_date TEXT CHECK (date(second_date) IS second_date),
    size_bytes INTEGER CHECK (size_bytes >= 0),
    sha256 TEXT CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    exported_path TEXT
) STRICT;
CREATE TABLE transaction_downloads (
    id INTEGER PRIMARY KEY,
    register_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    transaction_date TEXT NOT NULL CHECK (date(transaction_date) IS transaction_date),
    amount TEXT NOT NULL,
    payee TEXT,
    fit_id TEXT,
    qdb_internal_id INTEGER NOT NULL UNIQUE,
    qdb_register_ref INTEGER,
    link_method TEXT CHECK (link_method IS NULL OR link_method IN ('quicken', 'fitid_match')),
    review_status TEXT CHECK (review_status IS NULL OR review_status IN ('pending', 'accepted', 'deleted')),
    accept_method TEXT CHECK (accept_method IS NULL OR accept_method IN ('new', 'matched')),
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL
) STRICT;
CREATE TABLE transaction_splits (
    id INTEGER PRIMARY KEY,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    category TEXT,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    transfer_account TEXT,
    transfer_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    memo TEXT,
    tag TEXT,
    tag_id INTEGER REFERENCES tags(id) ON DELETE SET NULL,
    amount TEXT,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    transfer_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    UNIQUE(transaction_id, line_number)
) STRICT;
CREATE TABLE scheduled_transactions (
    id INTEGER PRIMARY KEY,
    qdb_qid INTEGER NOT NULL UNIQUE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    next_date TEXT CHECK (date(next_date) IS next_date),
    end_date TEXT CHECK (date(end_date) IS end_date),
    remaining_payments INTEGER,
    amount TEXT,
    stored_amount TEXT,
    amount_type TEXT NOT NULL CHECK (
        amount_type IN ('fixed', 'estimated', 'card_balance', 'invalid', 'prior_year', 'stored')
    ),
    payee TEXT,
    memo TEXT,
    category TEXT,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    transfer_account TEXT,
    transfer_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    frequency TEXT,
    method TEXT CHECK (method IN (
        'Payment', 'Deposit', 'Printed Check', 'Transaction Group', 'Online Payment',
        'Repeating Payment', 'Customer Invoice', 'Vendor Invoice', 'Customer Payment',
        'Vendor Payment', 'Bill Manager', 'Transfer', 'Investment Txn', 'Paycheck Deposit',
        'Dividend Deposit', 'Interest Deposit'
    )),
    entry_mode TEXT NOT NULL CHECK (entry_mode IN ('remind', 'auto_enter')),
    lead_days INTEGER,
    schedule_group INTEGER CHECK (schedule_group BETWEEN 1 AND 14),
    average_payment_count INTEGER,
    loan_id INTEGER REFERENCES loans(id) ON DELETE SET NULL,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    stored_amount_numeric REAL GENERATED ALWAYS AS (CAST(stored_amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    stored_amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(stored_amount AS REAL) * 100) AS INTEGER)) VIRTUAL
) STRICT;
CREATE TABLE scheduled_transaction_splits (
    id INTEGER PRIMARY KEY,
    scheduled_transaction_id INTEGER NOT NULL REFERENCES scheduled_transactions(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    category TEXT,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    transfer_account TEXT,
    transfer_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    amount TEXT,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    UNIQUE(scheduled_transaction_id, line_number)
) STRICT;
CREATE TABLE scheduled_transaction_amount_history (
    id INTEGER PRIMARY KEY,
    scheduled_transaction_id INTEGER NOT NULL REFERENCES scheduled_transactions(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    amount TEXT,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    UNIQUE(scheduled_transaction_id, position)
) STRICT;
CREATE TABLE scheduled_transaction_skipped_occurrences (
    id INTEGER PRIMARY KEY,
    scheduled_transaction_id INTEGER NOT NULL REFERENCES scheduled_transactions(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    occurrence_date TEXT CHECK (date(occurrence_date) IS occurrence_date),
    amount TEXT,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    UNIQUE(scheduled_transaction_id, line_number)
) STRICT;
CREATE TABLE scheduled_transaction_adjustments (
    id INTEGER PRIMARY KEY,
    scheduled_transaction_id INTEGER NOT NULL REFERENCES scheduled_transactions(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    scheduled_date TEXT CHECK (date(scheduled_date) IS scheduled_date),
    new_date TEXT CHECK (date(new_date) IS new_date),
    amount TEXT,
    category TEXT,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    transfer_account TEXT,
    transfer_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    amount_numeric REAL GENERATED ALWAYS AS (CAST(amount AS REAL)) VIRTUAL,
    amount_cents INTEGER GENERATED ALWAYS AS (CAST(ROUND(CAST(amount AS REAL) * 100) AS INTEGER)) VIRTUAL,
    UNIQUE(scheduled_transaction_id, line_number)
) STRICT;
-- Stored loan setup only; balances, current rate and next due date are computed by Quicken.
CREATE TABLE loans (
    id INTEGER PRIMARY KEY,
    record_qid INTEGER NOT NULL UNIQUE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
    lender TEXT,
    original_balance_cents INTEGER NOT NULL,
    original_years REAL,
    original_length REAL,
    length_unit TEXT NOT NULL CHECK (length_unit IN ('years', 'months', 'weeks', 'payment periods')),
    payments_per_year INTEGER NOT NULL,
    opening_date TEXT CHECK (date(opening_date) IS opening_date),
    payment_kind TEXT NOT NULL CHECK (payment_kind IN ('scheduled', 'memorized')),
    pay_from_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    compounding_period TEXT NOT NULL CHECK (compounding_period IN ('monthly', 'semi-annually', 'daily')),
    interest_category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL
) STRICT;
CREATE TABLE loan_rate_changes (
    record_qid INTEGER PRIMARY KEY,
    loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
    effective_date TEXT CHECK (date(effective_date) IS effective_date),
    rate_percent REAL NOT NULL,
    payment_cents INTEGER NOT NULL
) STRICT;
CREATE TABLE loan_payment_splits (
    loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    amount_cents INTEGER NOT NULL,
    PRIMARY KEY (loan_id, line_number)
) STRICT, WITHOUT ROWID;
CREATE TABLE banking_account_balance_periods (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    balance_date TEXT NOT NULL CHECK (date(balance_date) IS balance_date),
    next_balance_date TEXT CHECK (date(next_balance_date) IS next_balance_date),
    balance_cents INTEGER NOT NULL,
    CHECK (next_balance_date > balance_date),
    PRIMARY KEY (account_id, balance_date)
) STRICT, WITHOUT ROWID;
CREATE INDEX ix_transactions_date ON transactions(transaction_date);
CREATE INDEX ix_transactions_account_date ON transactions(account_id, transaction_date);
CREATE INDEX ix_transactions_payee ON transactions(payee);
-- Transfer linking matches on this ref, so a duplicate must fail the export.
CREATE UNIQUE INDEX ix_transactions_register_ref ON transactions(qdb_register_ref);
CREATE INDEX ix_transactions_paycheck ON transactions(paycheck_qdb_handle);
CREATE INDEX ix_transactions_transfer ON transactions(transfer_transaction_id);
CREATE INDEX ix_transaction_attachments_transaction
    ON transaction_attachments(transaction_id);
CREATE INDEX ix_security_lot_sales_closing ON security_lot_sales(closing_transaction_id);
-- One row per open lot; holding-level rows have a NULL acquisition and stay unconstrained.
CREATE UNIQUE INDEX ix_security_open_lots_holding
    ON security_open_lots(account_id, security_id, acquisition_transaction_id);
CREATE INDEX ix_security_lot_closes_acquisition ON security_lot_closes(acquisition_transaction_id);
CREATE INDEX ix_security_lot_closes_closing ON security_lot_closes(closing_transaction_id);
CREATE INDEX ix_transaction_downloads_fit_id ON transaction_downloads(fit_id);
CREATE INDEX ix_transaction_downloads_account_date ON transaction_downloads(account_id, transaction_date);
CREATE INDEX ix_transaction_downloads_register ON transaction_downloads(register_transaction_id);
CREATE INDEX ix_splits_transfer ON transaction_splits(transfer_transaction_id);
CREATE INDEX ix_transactions_category_id ON transactions(category_id);
CREATE INDEX ix_transaction_splits_category_id ON transaction_splits(category_id);
CREATE INDEX ix_scheduled_transactions_category_id ON scheduled_transactions(category_id);
CREATE INDEX ix_scheduled_transaction_splits_category_id
    ON scheduled_transaction_splits(category_id);
CREATE INDEX ix_scheduled_transaction_adjustments_category_id
    ON scheduled_transaction_adjustments(category_id);
CREATE INDEX ix_budgets_target_qdb_handle ON budgets(target_qdb_handle);
CREATE INDEX ix_security_prices_date ON security_prices(price_date);
CREATE INDEX ix_investment_transactions_account_date
    ON investment_transactions(account_id, transaction_date);
CREATE INDEX ix_investment_transactions_security_date
    ON investment_transactions(security_id, transaction_date);
CREATE INDEX ix_investment_transactions_backfill_pair
    ON investment_transactions(backfill_pair_ref);
-- One investment row per register row; also keeps the register backfill's lookups indexed.
CREATE UNIQUE INDEX ix_investment_transactions_transaction
    ON investment_transactions(transaction_id);
CREATE VIEW unpaired_transfers AS
SELECT transactions.*, accounts.name AS account_name
FROM transactions
LEFT JOIN accounts ON accounts.id = transactions.account_id
WHERE transactions.transfer_account IS NOT NULL
    AND transactions.transfer_transaction_id IS NULL
    -- An opening-balance row names its own account; it is not a transfer.
    AND transactions.transfer_account IS NOT accounts.name;
CREATE VIEW banking_account_balances AS
SELECT
    balance_periods.account_id,
    accounts.name AS account_name,
    accounts.account_type,
    balance_periods.balance_date,
    balance_periods.next_balance_date,
    balance_periods.balance_cents,
    balance_periods.balance_cents / 100.0 AS balance
FROM banking_account_balance_periods AS balance_periods
JOIN accounts ON accounts.id = balance_periods.account_id;
CREATE VIEW investment_account_balances AS
SELECT
    balance_periods.account_id,
    accounts.name AS account_name,
    accounts.account_type,
    balance_periods.balance_date,
    balance_periods.next_balance_date,
    balance_periods.cash_balance,
    balance_periods.cash_balance_numeric,
    balance_periods.cash_balance_cents,
    balance_periods.cash_balance_status,
    balance_periods.cash_balance_source,
    balance_periods.investment_value,
    balance_periods.investment_value_numeric,
    balance_periods.investment_value_cents,
    balance_periods.total_value,
    balance_periods.total_value_numeric,
    balance_periods.total_value_cents
FROM investment_account_balance_periods AS balance_periods
JOIN accounts ON accounts.id = balance_periods.account_id;
CREATE VIEW investment_position_balances AS
SELECT
    position_periods.account_id,
    accounts.name AS account_name,
    accounts.account_type,
    position_periods.security_id,
    securities.name AS security_name,
    securities.symbol,
    position_periods.balance_date,
    position_periods.next_balance_date,
    position_periods.shares,
    position_periods.shares_numeric,
    position_periods.price,
    position_periods.price_numeric,
    position_periods.market_value,
    position_periods.market_value_numeric,
    position_periods.market_value_cents
FROM investment_position_balance_periods AS position_periods
JOIN accounts ON accounts.id = position_periods.account_id
JOIN securities ON securities.id = position_periods.security_id;
CREATE VIEW budget_lines AS
SELECT
    budgets.budget_qid,
    budgets.budget_name,
    budgets.fiscal_year,
    budgets.year,
    budgets.month,
    budgets.item_index,
    budgets.target_qdb_handle,
    budgets.target_kind,
    budgets.group_id,
    budgets.group_name,
    -- A ':ZZZZZ' group sentinel resolves to its parent category; other targets stay NULL.
    COALESCE(parents.id, categories.id) AS category_id,
    COALESCE(sentinels.parent_name, categories.name) AS category_name,
    CASE WHEN sentinels.qdb_handle IS NULL THEN 0 ELSE 1 END
        AS is_parent_remainder,
    paychecks.name AS paycheck_name,
    -- Transfer, savings-goal and loan targets; an orphan has a name but no id.
    COALESCE(accounts.id, loans.id) AS account_id,
    COALESCE(accounts.name, loans.name, account_orphans.name) AS account_name,
    budgets.budget_amount,
    budgets.secondary_amount,
    budgets.budget_amount_numeric,
    budgets.secondary_amount_numeric,
    budgets.budget_amount_cents,
    budgets.secondary_amount_cents,
    budgets.is_budgeted,
    budgets.is_parent_rollup,
    budgets.is_everything_else,
    budgets.is_summary_row,
    budgets.is_whole_parent,
    budgets.is_income,
    budgets.rollover_enabled,
    CASE WHEN budgets.secondary_amount_cents <> 0 THEN 1 ELSE 0 END
        AS has_manual_rollover_amount,
    -- Every budget row is kept; this says how its target_qdb_handle resolved.
    -- Handles collide across tables, so each row looks only in the table its
    -- target_kind names (joins below); group rows resolve nowhere.
    CASE
        WHEN budgets.is_group_row = 1 THEN 'budget_group'
        WHEN sentinels.qdb_handle IS NOT NULL THEN 'group'
        WHEN categories.id IS NOT NULL THEN 'category'
        WHEN accounts.id IS NOT NULL OR loans.id IS NOT NULL THEN 'account'
        WHEN account_orphans.qdb_handle IS NOT NULL THEN 'orphaned_account'
        WHEN paychecks.qdb_handle IS NOT NULL THEN 'paycheck'
        ELSE 'unresolved'
    END AS category_status
FROM budgets
LEFT JOIN categories
    ON categories.qdb_handle = budgets.target_qdb_handle
    AND budgets.target_kind = 0 AND budgets.is_group_row = 0
LEFT JOIN budget_category_remainders AS sentinels
    ON sentinels.qdb_handle = budgets.target_qdb_handle
    AND budgets.target_kind = 0 AND budgets.is_group_row = 0
-- Loan targets store the account record ID, which can equal another account handle.
LEFT JOIN accounts
    ON accounts.qdb_handle = budgets.target_qdb_handle
    AND budgets.target_kind IN (0x01, 0x02, 0x12) AND budgets.is_group_row = 0
LEFT JOIN accounts AS loans
    ON loans.record_qid = budgets.target_qdb_handle
    AND budgets.target_kind = 0x11 AND budgets.is_group_row = 0
LEFT JOIN account_orphans
    ON account_orphans.qdb_handle = budgets.target_qdb_handle
    AND budgets.target_kind IN (0x01, 0x02, 0x12) AND budgets.is_group_row = 0
LEFT JOIN paychecks
    ON paychecks.qdb_handle = budgets.target_qdb_handle
    AND budgets.target_kind = 0x10 AND budgets.is_group_row = 0
LEFT JOIN categories AS parents
    ON parents.name = sentinels.parent_name;
"""

# The values allowed by the accounts.account_type CHECK.
ACCOUNT_TYPES = frozenset(
    {"Banking", "Cash", "Credit Card", "Loan", "Asset", "House", "Vehicle", "Investing"}
)

CATEGORY_LINKED_TABLES = (
    "transactions",
    "transaction_splits",
    "scheduled_transactions",
    "scheduled_transaction_splits",
    "scheduled_transaction_adjustments",
)

# (table, id column, name column, catalog): ids filled from the names at the end of the export.
NAME_LINKS = (
    ("transactions", "security_id", "security", "securities"),
    ("transactions", "tag_id", "tag", "tags"),
    ("transaction_splits", "tag_id", "tag", "tags"),
    *(
        (table, "transfer_account_id", "transfer_account", "accounts")
        for table in CATEGORY_LINKED_TABLES
    ),
)

BALANCE_PERIODS_SQL = """
WITH banking_accounts AS (
    SELECT id AS account_id
    FROM accounts
    WHERE account_type IN ('Banking', 'Cash', 'Credit Card')
),
daily_changes AS (
    SELECT
        transactions.account_id,
        transactions.transaction_date AS balance_date,
        SUM(transactions.amount_cents) AS balance_change_cents
    FROM transactions
    JOIN banking_accounts
        ON banking_accounts.account_id = transactions.account_id
    GROUP BY transactions.account_id, transactions.transaction_date
),
daily_balances AS (
    SELECT
        account_id,
        balance_date,
        SUM(balance_change_cents) OVER (
            PARTITION BY account_id
            ORDER BY balance_date
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS balance_cents
    FROM daily_changes
),
dated_intervals AS (
    SELECT
        account_id,
        balance_date,
        LEAD(balance_date) OVER (
            PARTITION BY account_id
            ORDER BY balance_date
        ) AS next_balance_date,
        balance_cents
    FROM daily_balances
)
INSERT INTO banking_account_balance_periods(
    account_id, balance_date, next_balance_date, balance_cents
)
SELECT account_id, balance_date, next_balance_date, balance_cents
FROM dated_intervals;
"""


def _date(value: dt.date | None) -> str | None:
    return value.isoformat() if value else None


def _finite(value: Decimal | str) -> Decimal:
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError(f"non-finite money or quantity value: {value!r}")
    return number


def _fixed(value: Decimal | str | None, scale: Decimal) -> str | None:
    # Fixed scale makes text equality reliable; "+ 0" turns "-0.00" into "0.00".
    if value is None or value == "":
        return None
    return format(_finite(value).quantize(scale) + 0, "f")


def _money(value: Decimal | str | None) -> str | None:
    return _fixed(value, Decimal("0.01"))


def _quantity(value: Decimal | str | None) -> str | None:
    """Format shares and prices (Quicken prices carry eight decimal places)."""
    return _fixed(value, Decimal("0.00000001"))


def _account_id(connection: sqlite3.Connection, name: str | None, section: str) -> int | None:
    return _account_id_with_metadata(connection, name, section)


def _account_id_with_metadata(
    connection: sqlite3.Connection,
    name: str | None,
    section: str,
    qdb_handle: int | None = None,
) -> int | None:
    if not name:
        return None
    # Placeholder sections ("Transfer", "QDB:0xf7", ...) are not account types.
    if section not in ACCOUNT_TYPES:
        section = None
    connection.execute(
        "INSERT INTO accounts(name, account_type, qdb_handle) VALUES (?, ?, ?) "
        "ON CONFLICT(name) DO NOTHING",
        (name, section, qdb_handle),
    )
    if qdb_handle is not None:
        connection.execute(
            "UPDATE accounts SET qdb_handle = COALESCE(qdb_handle, ?) WHERE name = ?",
            (qdb_handle, name),
        )
    return connection.execute("SELECT id FROM accounts WHERE name = ?", (name,)).fetchone()[0]


def _category(connection: sqlite3.Connection, name: str | None) -> None:
    # Transfers ("[Account]") and the split-parent marker are not categories.
    if not name or name.startswith("[") or name == "--Split--":
        return
    connection.execute(
        "INSERT INTO categories(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,)
    )


def _tag(connection: sqlite3.Connection, name: str | None) -> None:
    if name:
        connection.execute(
            "INSERT INTO tags(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,)
        )


def _materialize_categories(connection: sqlite3.Connection) -> None:
    """Add missing ``Parent:Child`` ancestors, then link ``parent_id``, ``depth`` and ``category_id``."""
    names = {row[0] for row in connection.execute("SELECT name FROM categories")}
    connection.executemany(
        "INSERT INTO categories(name) VALUES (?) ON CONFLICT(name) DO NOTHING",
        [
            (ancestor,)
            for name in sorted(names)
            for ancestor in (name.rsplit(":", depth)[0] for depth in range(1, name.count(":") + 1))
            if ancestor not in names
        ],
    )
    connection.execute(
        "UPDATE categories SET "
        "depth = LENGTH(name) - LENGTH(REPLACE(name, ':', '')), "
        "parent_id = (SELECT parent.id FROM categories AS parent WHERE parent.name = "
        "RTRIM(RTRIM(categories.name, REPLACE(categories.name, ':', '')), ':'))"
    )
    for table in CATEGORY_LINKED_TABLES:
        connection.execute(
            f"UPDATE {table} SET category_id = "
            f"(SELECT id FROM categories WHERE categories.name = {table}.category)"
        )


def _transfer_account(name: str | None) -> str | None:
    if name and len(name) > 2 and name.startswith("[") and name.endswith("]"):
        return name[1:-1]
    return None


def write_transactions(
    destination: str | Path,
    transactions: Iterable[QifTransaction],
    *,
    source_name: str | None = None,
    source_as_of: str | None = None,
    accounts: Iterable[tuple[str, str | None]] = (),
    categories: Iterable[QifCategory | str] = (),
    tags: Iterable[tuple[str, int | None] | str] = (),
) -> int:
    """Create/replace a SQLite export and return the transaction count."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Every export is a fresh file; there is no in-place upgrade of an older one.
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(f"{destination}{suffix}").unlink(missing_ok=True)
    with sqlite3.connect(destination) as connection:
        connection.executescript(SCHEMA)
        connection.executescript(REPORT_SCHEMA)
        connection.executemany(
            "INSERT INTO metadata(key, value) VALUES (?, ?)",
            [
                ("schema_version", "98"),
                ("export_date", dt.date.today().isoformat()),
            ]
            + ([("source_name", source_name)] if source_name else [])
            + ([("source_as_of", source_as_of)] if source_as_of else []),
        )
        for account_name, account_type in accounts:
            _account_id_with_metadata(connection, account_name, account_type or "Account")
        for category in categories:
            category_name = category.name if isinstance(category, QifCategory) else category
            _category(connection, category_name)
        for tag in tags:
            if isinstance(tag, tuple):
                tag_name, tag_handle = tag
                _tag(connection, tag_name)
                connection.execute(
                    "UPDATE tags SET qdb_handle = COALESCE(qdb_handle, ?) WHERE name = ?",
                    (tag_handle, tag_name),
                )
            else:
                _tag(connection, tag)
        count = 0
        for transaction in transactions:
            qdb_handle = transaction.raw.get("qdb_account_handle")
            if not isinstance(qdb_handle, int):
                qdb_handle = None
            account_id = _account_id_with_metadata(
                connection,
                transaction.account,
                transaction.account_type or transaction.section,
                qdb_handle,
            )
            _category(connection, transaction.category)
            _tag(connection, transaction.tag)
            if _transfer_account(transaction.category):
                _account_id_with_metadata(
                    connection, _transfer_account(transaction.category), "Transfer"
                )
            for split in transaction.splits:
                _category(connection, split.category)
                _tag(connection, split.tag)
                if _transfer_account(split.category):
                    _account_id_with_metadata(
                        connection, _transfer_account(split.category), "Transfer"
                    )
            cursor = connection.execute(
                """INSERT INTO transactions(
                    account_id, transaction_date, amount, payee, downloaded_payee,
                    payee_source, memo, number, fit_id,
                    category, tag, transfer_account, cleared,
                    security, price, quantity, commission, qdb_internal_id, qdb_register_ref,
                    transfer_qdb_register_ref
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    account_id,
                    _date(transaction.date),
                    _money(transaction.amount),
                    transaction.payee,
                    transaction.downloaded_payee,
                    transaction.payee_source,
                    transaction.memo,
                    transaction.number,
                    transaction.fit_id,
                    transaction.category,
                    transaction.tag,
                    _transfer_account(transaction.category),
                    transaction.cleared,
                    transaction.security,
                    _quantity(transaction.price),
                    _quantity(transaction.quantity),
                    _money(transaction.commission),
                    (
                        transaction.raw.get("qdb_internal_id")
                        if isinstance(transaction.raw.get("qdb_internal_id"), int)
                        else None
                    ),
                    (
                        transaction.raw.get("qdb_register_ref")
                        if isinstance(transaction.raw.get("qdb_register_ref"), int)
                        else None
                    ),
                    (
                        transaction.raw.get("qdb_transfer_register_ref")
                        if isinstance(transaction.raw.get("qdb_transfer_register_ref"), int)
                        else None
                    ),
                ),
            )
            transaction_id = cursor.lastrowid
            for line_number, split in enumerate(transaction.splits, 1):
                connection.execute(
                    """INSERT INTO transaction_splits(
                        transaction_id, line_number, category, transfer_account, memo, tag, amount
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        transaction_id,
                        line_number,
                        split.category,
                        _transfer_account(split.category),
                        split.memo,
                        split.tag,
                        _money(split.amount),
                    ),
                )
            count += 1
        _materialize_categories(connection)
        connection.execute(
            "INSERT INTO metadata(key, value) VALUES (?, ?)", ("transaction_count", str(count))
        )
        connection.execute(BALANCE_PERIODS_SQL)
    return count


def finish_export(connection: sqlite3.Connection) -> None:
    """Run the last export step: link name ids, check foreign keys, store statistics."""
    for table, id_column, name_column, catalog in NAME_LINKS:
        # A name shared by two catalog rows (securities.name is not unique) stays unlinked.
        connection.execute(
            f"UPDATE {table} SET {id_column} = (SELECT MIN(id) FROM {catalog} "
            f"WHERE name = {table}.{name_column} HAVING COUNT(*) = 1)"
        )
    # Most writers do not enable foreign_keys, so this is where they are enforced.
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise ValueError(f"foreign key violations (table, rowid, parent, fk): {violations[:5]}")
    # Readers open the file read-only, so store the planner statistics for them.
    connection.execute("ANALYZE")


def link_transfers(connection: sqlite3.Connection) -> None:
    """Link transfer legs and split lines once ``transfer_account`` is known."""
    # Quicken's transfer-ref field is reused on non-transfer rows, so a ref is
    # trusted only when the other leg points back, or sits in the account this
    # row names as its transfer target (a split leg carries no ref of its own).
    # Legs are never in the same account; an opening balance names its own.
    connection.execute(
        "UPDATE transactions SET transfer_transaction_id = ("
        "SELECT other.id FROM transactions AS other "
        "WHERE other.qdb_register_ref = transactions.transfer_qdb_register_ref "
        "AND other.account_id IS NOT transactions.account_id "
        "AND (other.transfer_qdb_register_ref = transactions.qdb_register_ref "
        "OR other.account_id = "
        "(SELECT id FROM accounts WHERE name = transactions.transfer_account))) "
        "WHERE transfer_qdb_register_ref IS NOT NULL"
    )
    # A split line links to its leg only when the pair is unique in both
    # directions: the line has one candidate leg and the leg has one candidate
    # line. Lines with no unique pair (duplicates, sums) stay NULL.
    # ponytail: sum-of-lines legs keep only the parent link; add many-to-one
    # pairing when a real case needs per-line attribution.
    connection.execute(
        "WITH pairs AS ("
        "SELECT s.id AS line_id, leg.id AS leg_id "
        "FROM transaction_splits AS s "
        "JOIN transactions AS leg ON leg.transfer_transaction_id = s.transaction_id "
        "JOIN accounts AS a ON a.id = leg.account_id AND a.name = s.transfer_account "
        "WHERE leg.category IS NOT '--Split--' "
        "AND ABS(leg.amount_numeric + s.amount_numeric) < 0.005), "
        "unique_pairs AS ("
        "SELECT line_id, leg_id FROM pairs "
        "WHERE line_id IN (SELECT line_id FROM pairs GROUP BY line_id HAVING COUNT(*) = 1) "
        "AND leg_id IN (SELECT leg_id FROM pairs GROUP BY leg_id HAVING COUNT(*) = 1)) "
        "UPDATE transaction_splits SET transfer_transaction_id = ("
        "SELECT leg_id FROM unique_pairs WHERE unique_pairs.line_id = transaction_splits.id) "
        "WHERE id IN (SELECT line_id FROM unique_pairs)"
    )
