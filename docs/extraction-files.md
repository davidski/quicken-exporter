# Windows extraction files

`Export-QdfFinancial.ps1` runs the helpers in `scripts/windows/`, which
write an extraction directory. `export_financial_sqlite.py --format qdb` turns
that directory into SQLite. This page lists what each file holds.

Type numbers are Quicken's internal QDB item types as seen through `qdb.dll`.
These may differ between Quicken builds.

## Fixed-record files (`qdb-type-XXX.bin`)

Each one holds a single item type. It starts with a little-endian `uint32`
record size and `uint32` record count, followed by `count` records numbered
from key 1. A type with no records still gets a header with count 0. If a
required type comes back with no item spec or an invalid record size, the
helper exits with code 5.

### Required

The export fails if any of these is missing.

| File | Type | Contents |
|---|---|---|
| `qdb-type-13c.bin` | 0x13c | Canonical transactions, 961-byte records: date, amount, payee, FITID, and string-pool references. Primary source for `transactions`. |
| `qdb-type-134.bin` | 0x134 | Account index, 211-byte records. One row per canonical transaction, tying it to its account. |
| `qdb-type-080.bin` | 0x80 | Account and category catalog: account names and high-level kind, plus category descriptions, group references, tax-reference codes, and hidden status (`:ZZZZZ` group sentinels are skipped). |

### Optional, decoded

The export uses these when present.

| File | Type | Contents |
|---|---|---|
| `qdb-type-0f7.bin` | 0xf7 | Native register rows. Source of displayed payees and register balances (`balance_source`). On investment rows, `int64` cents at +0x24 is the carried cost basis and bit 25 of the flags `uint32` at +0x5F marks shares transferred out. |
| `qdb-type-0f8.bin` | 0xf8 | Register companion rows, 360 bytes, keyed by the register ref at offset 0: `uint32` scheduled-transaction or paycheck ID at +336. On `Added` rows, the Date Acquired as a QDB date at +0xE0 (zero when unset). |
| `qdb-type-096.bin` | 0x96 | Identity links pairing a canonical 0x134 row with its 0xf7 register row. |
| `qdb-type-086.bin` | 0x86 | Legacy transaction records. They carry the register reference and FITID, which bridges 0xf7 and 0x13c. |
| `qdb-type-08e.bin` | 0x8e | Pending transactions, used for payee and category overrides. |
| `qdb-type-0b7.bin` | 0xb7 | Pending payees: the user-facing payee at 0x63 and the downloaded payee at 0x67. |
| `qdb-type-07f.bin` | 0x7f | Tag catalog, 135-byte records. |
| `qdb-type-146.bin` | 0x146 | Category groups, 84-byte records: `uint32` group ID, `uint32` sort index, 41-byte cp1252 name at offset 8. The helper calls qaccess `SuperCategory::RegisterItem` before opening the QDF. Without it, this type reads as empty. |
| `qdb-type-0cb.bin` | 0xcb | Loans, 2560-byte records, one per loan account. |
| `qdb-type-0cc.bin` | 0xcc | Loan rate changes, 28-byte records, joined to the loan by its record ID at offset 4. |
| `qdb-type-0a3.bin` | 0xa3 | Account records, 278 bytes: record ID at offset 0, catalog handle at 4 (loan budget targets). Bit `0x80` of `+0x73` is the positions-only flag. |
| `qdb-type-09c.bin` | 0x9c | Reconciliation history, 100 bytes: record key at 0, `uint32` account record ID (0xa3) at `+4`, 4-byte date of the latest marked row at `+8`, `int64` opening and ending balances in cents at `+0x10` and `+0x18`. |
| `qdb-type-0a6.bin` | 0xa6 | Per-account current statement, 132 bytes, keyed by the 0xa3 record ID at offset 0: 4-byte statement ending date at `+0x5c`, `int64` ending balance in cents at `+0x68`. |
| `qdb-type-0a7.bin` | 0xa7 | Per-account records, 266 bytes, keyed by the 0xa3 record ID at offset 0: `uint32` financial-institution BID at `+0x8a`. |
| `qdb-type-0ae.bin` | 0xae | Per-account records, 191 bytes, keyed by the 0xa3 record ID at offset 0: `uint32` BID at `+6`, used when the 0xa7 value is zero. |
| `qdb-type-0f2.bin` | 0xf2 | Security records, 390 bytes: `uint32` security ref at offset 0, full name as a cp1252 C string at offset 4 (restores names that `qdb-securities.tsv` cut at 32 bytes). Other decoded offsets: symbol at 0x91 (not read, since the TSV supplies it), type index at 0xB3 (raw), Watch at 0xB2 bit 0x40, Hide at 0xB4 bit 0x10, Download Quotes at 0xB4 bit 0x80, average cost at 0xB4 bit 0x20, asset-class u16 at 0xC0, CUSIP string-pool ref at 0xD4. |
| `qdb-security-types.tsv` | 0xf2 + qaccess | One row per 0xf2 record: `qdb_security_ref`, raw type index (0xB3), and the type code from `_SEC_GetTypeID@8` (blank when unresolved). Written by `Extract-QdbFinancial.exe` after `FHGetHeader`. |
| `qdb-type-144.bin` | 0x144 | Budget headers. Written by `Extract-QdbVariableType.exe`. |
| `qdb-type-14b-full.bin` | 0x14b | Budget years, in a variable-length layout (key and size per record). Written by `Extract-QdbVariableType.exe`. |
| `qdb-type-120.bin` | 0x120 | Saved report records. Written by `Extract-QdbReports.exe`. |
| `qdb-type-113-full.bin` | 0x113 | Transaction note and flag, variable length (key and size per record). The record's first `uint32` is the register ref. |
| `qdb-type-14e-full.bin` | 0x14e | Attachment list per transaction: register ref, entry count, then one 128-byte entry per attachment starting with its qid. |
| `qdb-type-14d-full.bin` | 0x14d | Attachment metadata, keyed by the qid in its first `uint32`. |
| `qdb-type-0f9.bin` | 0xf9 | Lot assignments, 248-byte records, sequence 0 only (slots follow the 0xf7 order, and the record's first `uint32` is the acquisition's register ref). Read only for acquisitions whose 0xf7 row has bit `0x10000` in the `uint32` at +95. |
| `qdb-type-0f9-continued.bin` | 0xf9 | Same layout: sequence 1 and later records, which continue an acquisition's list past 10 entries, looked up by key. |

### Optional, not decoded

`Extract-QdbFinancial.exe` also dumps about 70 transaction-family companion
types, listed in the `foreach` in `Extract-QdbFinancial.cs`. They are kept for
research and are not parsed (except 0xf9, above). 0xb1–0xb6, 0xf8, 0x113,
0x123, 0x127, 0x128, and 0x135 are scanned for string IDs when building
`qdb-string-map.tsv`.

The three `-full.bin` files share the `qdb-type-14b-full.bin` layout. Their
per-record key is `qdb.dll`'s slot number, not the record's own key.

## Other binary files

| File | Required | Contents |
|---|---|---|
| `qdb-account-map-134.bin` | yes | `QATM` v1 header, then for each 0x134 row an (account handle, account key) pair plus the 211-byte record. Written by `Extract-QdbAccountMap.exe`. |
| `qdb-reports.bin` | no | Lossless saved-report definitions, parsed by `qdb_reports.py`. |

## TSV sidecars

Written by the helpers from qaccess APIs.

| File | Required | Contents |
|---|---|---|
| `qdb-string-map.tsv` | yes | QDB string-pool ID → text for payees, category names, category descriptions, and paycheck line memos. Category names start with `=`. |
| `qdb-account-status.tsv` | no | Per account handle: type, subtype, closed, separate, hidden in bar, and hidden in list. Newer files append `ira_type` (numeric designation for IRA subtypes), `is_tax_deferred`, `is_single_mutual_fund` and `credit_limit_cents` (cards only). Inapplicable values are empty. The original seven-column header is still accepted. |
| `qdb-register-memo.tsv` | no | Memo and check number for each register reference. |
| `qdb-register-splits.tsv` | no | Split lines from qaccess's native Transaction object. |
| `qdb-canonical-check-numbers.tsv` | no | Check numbers read directly from canonical transaction objects. |
| `qdb-scheduled-transactions.tsv` | no | Scheduled transactions from qaccess's SchedTransaction object: next/end date, amounts, payee, frequency. Newer files append `is_loan_payment` (Quicken's loan-payment flag). Older files without it give no loan links. The decrypted-QDF reader also appends `schedule_group`, `average_payment_count` and `list_state` (`normal` for states 0 to 2, `candidate`, `rejected` or `other`; the export skips candidates and rejected ones). |
| `qdb-scheduled-transaction-splits.tsv` | no | Split lines of each scheduled transaction (raw category/transfer handles). |
| `qdb-scheduled-transaction-amounts.tsv` | no | Stored amount history of each scheduled transaction: `qid`, `position` (1 = newest), `amount_cents`. Only the decrypted-QDF reader writes it. |
| `qdb-scheduled-transaction-adjustments.tsv` | no | Per-occurrence adjustments: `qid`, `line`, `scheduled_date`, `new_date`, `amount_cents`, `category` (raw handle); empty where not adjusted. Only the decrypted-QDF reader writes it. |
| `qdb-scheduled-transaction-skipped.tsv` | no | Skipped occurrences: `qid`, `line`, `occurrence_date`, `amount_cents`. Only the decrypted-QDF reader writes it. |
| `qdb-investment-transactions.tsv` | no | Native investment transactions: shares, prices, and cash and transfer legs. |
| `qdb-securities.tsv` | no | Security reference, name, and symbol. `SIGetSecurityNameAndSymbol` returns at most 32 bytes of name, so the helper writes the 0xf2 name when the native one is a prefix of it. Python applies the same rule when reading older extracts. |
| `qdb-price-history.tsv` | no | Price quotes for each security. |
| `qdb-report-records.tsv` | no | Saved-report record index. |

## Helper exit codes

`Extract-QdbFinancial.exe` exits with:

| Code | Meaning |
|---|---|
| 0 | Success |
| 3 | `qdb.dll` couldn't open the QDF |
| 4 | The QDF needs a data-file password (`Export-QdfFinancial.ps1` prompts for one with `-PromptForPassword`) |
| 5 | A required record type has no item spec or an invalid record size, usually an unsupported Quicken build. The type, count and size are written to stderr. |

Any other non-zero code is an unhandled crash.
