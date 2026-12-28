"""Build an extraction directory from an already-decrypted QDF, without Quicken.

The input is a QDF whose ``.QDF`` page payloads were already stored as
plaintext by a separate tool; this module only reads it. Records are located
as the QDF format reference's record-index page describes
(https://github.com/davidski/quicken-qdf-format/blob/main/docs/record-index.md)
and written in the layouts ``docs/extraction-files.md`` lists, so the normal
SQLite stage reads them unchanged. Files that only Quicken's own APIs produce
are not written; ``NOT_PRODUCED`` says what the export lacks as a result.
"""

from __future__ import annotations

import csv
import hashlib
import struct
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import olefile

from .qdb_financial import _register_date
from .qph import handle_price_rows, read_qph_stream
from .text import decode_cp1252

MARKER = b"Q09PLAIN"
MARKER_OFFSET = 608
FORMAT_VERSION = 1
PAGE_SIZE = 0x1010
FIRST_PAYLOAD = 640  # page 0 keeps its file header before the payload
PAYLOAD = 32
LEAF_KIND = 8

# Fixed-width types the SQLite stage reads: type -> (item size, parent type).
# A sidecar's rows follow its parent's record order (qdb.dll item order).
FIXED_TYPES = {
    0x07F: (135, 0x07F),
    0x080: (850, 0x080),
    0x086: (961, 0x086),
    0x08E: (961, 0x08E),
    0x096: (50, 0x096),
    0x09C: (100, 0x09C),
    0x0A3: (278, 0x0A3),
    0x0A6: (132, 0x0A3),
    0x0A7: (266, 0x0A3),
    0x0AE: (191, 0x0A3),
    0x0B7: (211, 0x0B7),
    0x0C6: (2561, 0x0C6),
    0x0CB: (2560, 0x0CB),
    0x0CC: (28, 0x0CC),
    0x0F2: (390, 0x0F2),
    0x0F7: (211, 0x0F7),
    0x0F8: (360, 0x0F7),
    0x0F9: (248, 0x0F7),
    0x134: (211, 0x134),
    0x13C: (961, 0x13C),
    0x144: (256, 0x144),
    0x146: (84, 0x146),
}
# Variable-length types, written as QVAR ``-full.bin`` files: type -> base size.
VARIABLE_TYPES = {0x113: 0x55, 0x14B: 512, 0x14D: 0x600, 0x14E: 0x100}
REPORT_TYPE, REPORT_BASE = 0x120, 466  # saved reports, written as the QRPT qdb-reports.bin
STRING_TYPE = 0
STRING_TEXT = 10
SECURITY_SYMBOL = 0x91
# 0x080 catalog family (+0x04) -> account type (high byte of the account handle),
# the numbering Quicken's account-type API returns and qdb-account-status.tsv uses.
FAMILY_TO_HANDLE_ACCOUNT_TYPE = {3: 0, 4: 3, 5: 1, 6: 2, 7: 4, 8: 5}

REGISTER_MEMO = 0x67  # 0x0f7 u32 string ID, 0 = no memo
INVESTMENT_FAMILY = 8  # 0x080 +4
# 0x0f7 u16 +0x91 investment action codes 1..0x2D.
ACTIONS = (
    "Bought BoughtX CGLong CGLongX CGShort CGShortX Div DivX IntInc MargInt MiscExp ReinvDiv "
    "ReinvLg ReinvSh Reminder RtrnCap Sold SoldX Added Removed StkSplit XIn XOut MiscInc "
    "ReinvInt RtrnCapX IntIncX MiscExpX MiscIncX MargIntX CGMid CGMidX ReinvMd Grant Vest "
    "Exercise Expire ExercisX ShtSell ShtSellX CvrShrt CvrShrtX Reprice ContribX WithdrwX"
).split()
# Actions whose amount is the 0x0f7 +0x93 investment amount rather than +0x24.
AMOUNT_93 = {1, 2, 4, 6, 8, 0x11, 0x12, 0x13, 0x14, 0x1B, 0x1C, 0x1D, 0x1E, 0x20, 0x27, 0x28}
INVESTMENT_AMOUNT_93 = AMOUNT_93 | {0x29, 0x2A}
CASH_ACTIONS = {0x16, 0x17, 0x2C, 0x2D}  # XIn, XOut, ContribX, WithdrwX
HEADER_TYPE = 1  # file header blob; its investment-type table starts at +0x36
BLOB_DIRECTORY_KIND = 5  # page kind: (u32 slot pointer, u32 length) for type t at +22 + 8t
SECURITY_TYPE_TABLE = 0x36  # 32 six-byte entries: name string ID u32, flags u8, type code u8

# Scheduled transactions: 0x0fc (register layout), 0x105 body, 0x100 split lines
# (0x0b3 layout) and 0x0fd companion (0x0f8 layout), all keyed by schedule ID.
SCHEDULE, SCHEDULE_BODY, SCHEDULE_SPLITS, SCHEDULE_COMPANION = 0x0FC, 0x105, 0x100, 0x0FD
# Per-occurrence adjustments and the skipped-occurrence list; the +0x66 flags of the 0x105 body
# say whether the records are in use. Memorized rows (0x106) and their flag words (0x10f)
# make up the members of a schedule group.
SCHEDULE_ADJUSTMENTS, SCHEDULE_SKIPPED = 0x121, 0x158
MEMORIZED, MEMORIZED_FLAGS = 0x106, 0x10F
HAS_ADJUSTMENTS, HAS_SKIPPED = 0x80, 0x1000  # 0x105 +0x66 bits 7 and 12
SCHEDULE_MAX_LINES = 251  # FillSplitTxnInfo stops at 251 lines, 10 per record
CREDIT_CARD_FAMILY = 4  # 0x080 +4
SCHEDULE_COLUMNS = (
    "qid\taccount\ttransfer_account\tcategory\tnext_date\tend_date\tremaining_payments\t"
    "amount_cents\tstored_amount_cents\tamount_type\tpayee\tmemo\tfrequency\tmethod\t"
    "lead_days\tremind_type\tis_loan_payment\tschedule_group\t"
    "average_payment_count\tlist_state"
)
SCHEDULE_AMOUNT_COLUMNS = "qid\tposition\tamount_cents"
SCHEDULE_ADJUSTMENT_COLUMNS = "qid\tline\tscheduled_date\tnew_date\tamount_cents\tcategory"
SCHEDULE_SKIPPED_COLUMNS = "qid\tline\toccurrence_date\tamount_cents"
# 0x105 u16 +0x20 list state; only 3 (proposed) and 4 (rejected) change behaviour.
LIST_STATE = {0: "normal", 1: "normal", 2: "normal", 3: "candidate", 4: "rejected"}
# 0x105 u32 +0x6A frequency code; a callable takes the i16 interval at +0x84.
FREQUENCY = {
    0: "Only Once",
    1: lambda n: f"Every {n} weeks" if n > 1 else "Weekly",
    2: "Every 2 weeks",
    3: "Twice a month",
    4: "Every 4 weeks",
    5: lambda n: f"Every {n} months" if n > 1 else "Monthly",
    6: "Quarterly",
    7: "Twice a year",
    8: lambda n: f"Every {n} years" if n > 1 else "Yearly",
    10: "Every 2 months",
    11: "Estimated Tax",
    13: lambda n: f"Every {n} days" if n > 1 else "Daily",
}
# 0x105 u8 +0x10 transaction type, with 11/12/13 reordered, then named.
# Type 5 is "Repeating Payment"; a live schedule may be named by Quicken at run time.
METHOD = dict(
    enumerate(
        "Payment,Deposit,Printed Check,Transaction Group,Online Payment,Repeating Payment,"
        "Customer Invoice,"
        "Vendor Invoice,Customer Payment,Vendor Payment,Bill Manager,Transfer,Investment Txn,"
        "Paycheck Deposit,Dividend Deposit,Interest Deposit".split(",")
    )
)
METHOD_ORDER = {11: 12, 12: 13, 13: 11}

NOT_PRODUCED = {
    "attachment files": "use --export-attachments to copy decrypted streams into the export",
}


def read_stream(path: str | Path) -> bytes:
    """Read the ``.QDF`` stream of a decrypted QDF."""
    with olefile.OleFileIO(str(path)) as ole:
        return ole.openstream(".QDF").read()


def read_pages(data: bytes) -> dict[int, bytes]:
    """Return the plaintext payload of every intact page of a ``.QDF`` stream."""
    marker = data[MARKER_OFFSET : MARKER_OFFSET + 12]
    if len(marker) < 12 or marker[:8] != MARKER:
        raise ValueError(f"not a decrypted QDF (no {MARKER.decode()} marker)")
    version = struct.unpack_from("<I", marker, 8)[0]
    if version != FORMAT_VERSION:
        raise ValueError(f"unsupported decrypted QDF format version {version}")
    pages = {}
    for index in range(len(data) // PAGE_SIZE):
        page = data[index * PAGE_SIZE : (index + 1) * PAGE_SIZE]
        payload = page[FIRST_PAYLOAD if index == 0 else PAYLOAD :]
        # A damaged page does not carry its own index; drop it.
        if index == 0 or struct.unpack_from("<I", payload)[0] == index:
            pages[index] = payload
    return pages


def _slot(pages: dict[int, bytes], pointer: int) -> tuple[int, bytes, int] | None:
    payload = pages.get(pointer & 0xFFFFF)
    offset = 16 + (pointer >> 20)
    if payload is None or offset + 8 > len(payload):
        return None
    tag, length, link = struct.unpack_from("<HHI", payload, offset)
    return tag, payload[offset + 8 : offset + 8 + length], link


def _record(pages: dict[int, bytes], pointer: int, length: int) -> tuple[int, bytes] | None:
    first = _slot(pages, pointer)
    if first is None:
        return None
    tag, body, link = first
    for _ in range(64):  # continuation slots
        if len(body) >= length or not link:
            break
        following = _slot(pages, link)
        if following is None:
            break
        body += following[1]
        link = following[2]
    return tag & 0x7FFF, body


def index_records(pages: dict[int, bytes]) -> dict[int, dict[tuple[int, int], tuple[int, bytes]]]:
    """Map record type to ``{(id, seq): (length, body)}`` from every index leaf.

    The first entry wins if an ``(id, seq)`` repeats.
    """
    # ponytail: scans every kind-8 page rather than walking each chain from its
    # head; walk the chains if a file with freed leaf pages turns up.
    index: dict[int, dict[tuple[int, int], tuple[int, bytes]]] = defaultdict(dict)
    for page_index in sorted(pages):
        payload = pages[page_index]
        if page_index == 0 or struct.unpack_from("<H", payload, 4)[0] != LEAF_KIND:
            continue
        width, count = struct.unpack_from("<IH", payload, 16)
        if width not in (8, 12, 14):
            continue
        for entry in range(count):
            offset = 22 + width * entry
            if offset + width > len(payload):
                break
            if width == 8:
                pointer, key = struct.unpack_from("<II", payload, offset)
                length, seq = 0, 0
            elif width == 12:
                pointer, length, key = struct.unpack_from("<III", payload, offset)
                seq = 0
            else:
                pointer, length, key, seq = struct.unpack_from("<IIIH", payload, offset)
            found = _record(pages, pointer, length)
            if found is not None:
                index[found[0]].setdefault((key, seq), (length, found[1]))
    return index


def _current(records: dict[tuple[int, int], tuple[int, bytes]]) -> dict[int, tuple[int, bytes]]:
    return {key: value for (key, seq), value in records.items() if seq == 0}


def _fixed_file(rows: list[bytes], size: int) -> bytes:
    return struct.pack("<II", size, len(rows)) + b"".join(
        row[:size].ljust(size, b"\0") for row in rows
    )


def _cstring(data: bytes) -> str:
    return decode_cp1252(data.split(b"\0", 1)[0])


def share64(raw: int) -> Decimal:
    """Decode a signed share or price value.

    Bit 63 flags the form, bits 62-32 are the fraction x 1e8, bit 31 is the
    sign and bits 30-0 the whole part.
    """
    if not raw:
        return Decimal(0)
    hi, lo = raw >> 32, raw & 0xFFFFFFFF
    # ponytail: only the flagged form has been seen; others raise until one turns up
    if not hi >> 31:
        raise ValueError(f"unknown share encoding {raw:#018x}")
    value = Decimal(lo & 0x7FFFFFFF) + Decimal(hi & 0x7FFFFFFF) / Decimal(10**8)
    return -value if lo >> 31 else value


def investment_rows(index: dict[int, dict[tuple[int, int], tuple[int, bytes]]]) -> list[str]:
    """Return ``qdb-investment-transactions.tsv`` lines for every investment register row.

    ``key`` is the row's 1-based position in its account's register, ordered by
    date, i32 +0x0A and ref; ``native_cash_balance`` is the running sum of the
    three 0x0f8 cash legs (+310, +318, +326) over that register.
    """
    investment = {
        key
        for key, (_, body) in _current(index.get(0x080, {})).items()
        if len(body) > 4 and body[4] == INVESTMENT_FAMILY
    }
    companions = {
        key: body.ljust(360, b"\0") for key, (_, body) in _current(index.get(0x0F8, {})).items()
    }
    registers: dict[int, list[tuple[tuple, bytes]]] = defaultdict(list)
    for ref, (_, f7) in _current(index.get(0x0F7, {})).items():
        f7 = f7.ljust(211, b"\0")
        account = struct.unpack_from("<H", f7, 4)[0]
        if account not in investment:
            continue
        try:
            date = _register_date(f7)
        except ValueError:
            continue
        registers[account].append(((date, struct.unpack_from("<i", f7, 0x0A)[0], ref), f7))
    lines = []
    for account in sorted(registers):
        balance = 0
        for key, ((date, _, ref), f7) in enumerate(sorted(registers[account]), start=1):
            f8 = companions.get(ref)
            if f8 is None:
                continue
            balance += sum(struct.unpack_from("<3q", f8, 310))
            action = struct.unpack_from("<H", f7, 0x91)[0]
            if not action:
                continue
            amount, amount_93 = (
                struct.unpack_from("<q", f7, 0x24)[0],
                struct.unpack_from("<q", f7, 0x93)[0],
            )
            transaction_amount = amount_93 if action in AMOUNT_93 else amount
            if not transaction_amount:  # an empty +0x93 falls back to the register amount
                transaction_amount = -amount if action in (1, 2, 0x13) and amount > 0 else amount
            xfer_account = struct.unpack_from("<H", f8, 300)[0]
            fields = (
                ref,
                account,
                key,
                struct.unpack_from("<I", f7, 0x85)[0],
                share64(struct.unpack_from("<Q", f7, 0x89)[0]),  # split ratio on StkSplit
                share64(struct.unpack_from("<Q", f8, 0xB8)[0]),
                amount_93 if action in INVESTMENT_AMOUNT_93 else amount,
                transaction_amount,
                struct.unpack_from("<I", f8, 296)[0],
                int(bool(struct.unpack_from("<I", f7, 0x5F)[0] & 1 << 20)),
                struct.unpack_from("<I", f7, 0x56)[0],
                0 if xfer_account == 0xFFFF else xfer_account,
                "",  # start and destination locations are not decoded
                "",
                balance,
                action,
                ACTIONS[action - 1] if action <= len(ACTIONS) else "",
                int(action in CASH_ACTIONS),
                date.isoformat(),
                struct.unpack_from("<I", f7, 0xB3)[0],  # register ref of the row's Grant
            )
            lines.append("\t".join(map(str, fields)) + "\n")
    return lines


def security_type_codes(pages: dict[int, bytes]) -> dict[int, int]:
    """Map 1-based investment-type index to type code from the file header blob."""
    for page_index, payload in sorted(pages.items()):
        if page_index and struct.unpack_from("<H", payload, 4)[0] == BLOB_DIRECTORY_KIND:
            pointer, length = struct.unpack_from("<II", payload, 22 + 8 * HEADER_TYPE)
            header = _record(pages, pointer, length) if pointer else None
            if header is None or header[0] != HEADER_TYPE:
                return {}
            table = header[1][SECURITY_TYPE_TABLE:length]
            return {n + 1: table[6 * n + 5] for n in range(min(32, len(table) // 6))}
    return {}


def _schedule_date(day: int, month: int, year: int) -> str:
    """Format a schedule date; year 5000 means none."""
    if year == 5000 or not 1 <= month <= 12 or not 1 <= day <= 31:
        return ""
    return f"{year + 1900 if year < 1900 else year:04}-{month:02}-{day:02}"


def _schedule_lines(records: dict[tuple[int, int], tuple[int, bytes]], qid: int) -> list[bytes]:
    """Split lines of a schedule: records ``(qid, 0), (qid, 1), ...`` until one is missing."""
    lines: list[bytes] = []
    seq = 0
    while (qid, seq) in records and len(lines) < SCHEDULE_MAX_LINES:
        body = records[(qid, seq)][1].ljust(778, b"\0")
        count = max(0, min(struct.unpack_from("<h", body, 6)[0], 10))
        lines += [body[8 + 77 * n : 85 + 77 * n] for n in range(count)]
        seq += 1
    return lines[:SCHEDULE_MAX_LINES]


def _packed_date(value: int) -> str:
    return _schedule_date(*struct.unpack("<BBH", struct.pack("<I", value)))


def _adjustment_rows(qid: int, body: bytes) -> list[str]:
    """Entries of a ``0x121`` record: count at +4, 0x34-byte entries from +0x28.

    Entry: flags (bit 0 date moved, bit 1 amount overridden, bit 4 category overridden),
    scheduled date +4, replacement date +8, amount +0x0C, category +0x14. The split data
    that goes with them (``0x175``) is not read.
    """
    count = min(struct.unpack_from("<I", body.ljust(8, b"\0"), 4)[0], (len(body) - 0x28) // 0x34)
    rows = []
    for line in range(max(count, 0)):
        at = 0x28 + 0x34 * line
        flags, scheduled, replacement, amount, category = struct.unpack_from("<IIIqI", body, at)
        rows.append(
            "\t".join(
                (
                    str(qid),
                    str(line),
                    _packed_date(scheduled),
                    _packed_date(replacement) if flags & 1 else "",
                    str(amount) if flags & 2 else "",
                    str(category) if flags & 0x10 else "",
                )
            )
        )
    return rows


def _skipped_rows(qid: int, body: bytes) -> list[str]:
    """Entries of a ``0x158`` record: count at +4 (at most 100), 0x7B-byte entries from +0x28.

    Entry: amount +0, date +8. A second date and a flag byte at +0x18 are not read.
    """
    body = body.ljust(0x28 + 0x7B * 100, b"\0")
    count = min(struct.unpack_from("<I", body, 4)[0], 100)
    rows = []
    for line in range(count):
        at = 0x28 + 0x7B * line
        amount = struct.unpack_from("<q", body, at)[0]
        date = _packed_date(struct.unpack_from("<I", body, at + 8)[0])
        rows.append(f"{qid}\t{line}\t{date}\t{amount}")
    return rows


def scheduled_rows(
    index: dict[int, dict[tuple[int, int], tuple[int, bytes]]], strings: dict[int, str]
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    """Return the scheduled-transaction TSV lines, in schedule ID order.

    The lists are ``qdb-scheduled-transactions.tsv``, the splits, the stored amount history,
    the per-occurrence adjustments and the skipped occurrences. The split ``transfer``
    column carries each line's second handle (the tag slot), as the Windows extraction
    writes it. A schedule with a group number takes its amount from the memorized
    transactions in that group.
    """
    families = {
        key: body[4] for key, (_, body) in _current(index.get(0x080, {})).items() if len(body) > 4
    }
    balances: dict[int, list[tuple[tuple[int, int, int], int]]] = defaultdict(list)
    for _, (_, f7) in _current(index.get(0x0F7, {})).items():
        f7 = f7.ljust(211, b"\0")
        account, day, month, year = struct.unpack_from("<HBBH", f7, 4)
        balances[account].append(((year, month, day), struct.unpack_from("<q", f7, 0x24)[0]))
    group_totals: dict[int, int] = defaultdict(int)
    memorized_flags = _current(index.get(MEMORIZED_FLAGS, {}))
    for qid, (_, memorized) in _current(index.get(MEMORIZED, {})).items():
        word_a = struct.unpack_from("<I", memorized_flags.get(qid, (0, b""))[1].ljust(8, b"\0"), 4)[
            0
        ]
        group_totals[word_a & 0xF] += struct.unpack_from("<q", memorized.ljust(0x2C, b"\0"), 0x24)[
            0
        ]
    bodies = _current(index.get(SCHEDULE_BODY, {}))
    split_records = index.get(SCHEDULE_SPLITS, {})
    companions = _current(index.get(SCHEDULE_COMPANION, {}))
    adjustments = _current(index.get(SCHEDULE_ADJUSTMENTS, {}))
    skipped = _current(index.get(SCHEDULE_SKIPPED, {}))

    def text(string_id: int) -> str:
        return strings.get(string_id, "").replace("\t", " ")

    rows, split_rows, amount_rows, adjustment_rows, skipped_rows = [], [], [], [], []
    for qid, (_, row) in sorted(_current(index.get(SCHEDULE, {})).items()):
        row = row.ljust(211, b"\0")
        body = bodies.get(qid, (0, b""))[1].ljust(280, b"\0")
        account, day, month, year = struct.unpack_from("<HBBH", row, 4)
        stored = struct.unpack_from("<q", row, 0x24)[0]
        target = struct.unpack_from("<I", row, 0x4E)[0]
        lines = _schedule_lines(split_records, qid)
        count = len(lines)

        transfer = 0
        if families.get(account) == INVESTMENT_FAMILY and struct.unpack_from("<H", row, 0x91)[0]:
            companion = companions.get(qid, (0, b""))[1].ljust(360, b"\0")
            transfer = struct.unpack_from("<H", companion, 0x12C)[0]
            transfer = transfer if transfer in families else 0
        if not transfer and target and target & 0xFFFF < 0x1000 and target & 0xFFFF in families:
            transfer = target & 0xFFFF

        trans_type = body[0x10]
        amount_type = 0 if trans_type == 5 else struct.unpack_from("<H", body, 0x22)[0]
        amount_type = amount_type if amount_type <= 5 else 0
        # ponytail: loan-payment pricing and per-occurrence overrides need Quicken's loan
        # engine; the stored amount is used for them. Add if such a schedule turns up.
        if amount_type == 1:  # estimated: mean of the recent amounts, truncated toward zero
            n = min(struct.unpack_from("<HH", body, 0x24))
            total = sum(struct.unpack_from(f"<{n}q", body, 0x28)) if n > 0 else 0
            amount = (abs(total) // n) * (1 if total >= 0 else -1) if n > 0 else 0
        elif amount_type == 2:  # credit card balance on the due date
            due = (year, month, day)
            amount = (
                sum(cents for date, cents in balances.get(transfer, ()) if date <= due)
                if families.get(transfer) == CREDIT_CARD_FAMILY
                else 0
            )
        elif amount_type in (3, 4):  # ponytail: type 4 is unseen
            amount = 0
        else:
            amount = stored
        group = struct.unpack_from("<H", body, 0x0E)[0]
        if 1 <= group <= 14:  # the amount is the sum of the group's memorized transactions
            amount = group_totals.get(group, 0)
        flags = struct.unpack_from("<I", body, 0x66)[0]

        code, every = (
            struct.unpack_from("<I", body, 0x6A)[0],
            struct.unpack_from("<h", body, 0x84)[0],
        )
        frequency = FREQUENCY.get(code, "")
        frequency = frequency(every) if callable(frequency) else frequency
        method = 0 if trans_type > 15 else METHOD_ORDER.get(trans_type, trans_type)
        fields = (
            qid,
            account,
            transfer,
            0 if count > 0 or target == 0xFFFFFFFF else target,
            _schedule_date(day, month, year),
            _schedule_date(*struct.unpack_from("<BBH", body, 0x72)),
            struct.unpack_from("<H", body, 7)[0],
            amount,
            stored,
            amount_type,
            text(struct.unpack_from("<I", row, 0x63)[0]),
            text(struct.unpack_from("<I", row, 0x67)[0]),
            frequency,
            METHOD[method],
            struct.unpack_from("<H", body, 0xC3)[0],
            {0: 1, 1: 0}.get(body[0xB], 0),
            (struct.unpack_from("<H", body, 5)[0] >> 11) & 1,
            group if 1 <= group <= 14 else 0,
            struct.unpack_from("<H", body, 0x24)[0],
            LIST_STATE.get(struct.unpack_from("<H", body, 0x20)[0], "other"),
        )
        rows.append("\t".join(map(str, fields)))
        for line, raw in enumerate(lines):
            category, tag, _, cents = struct.unpack_from("<IIIq", raw)
            split_rows.append(f"{qid}\t{line}\t{category}\t{tag}\t{cents}")
        stored_count = min(struct.unpack_from("<H", body, 0x26)[0], 6)
        for position, cents in enumerate(struct.unpack_from(f"<{stored_count}q", body, 0x28), 1):
            amount_rows.append(f"{qid}\t{position}\t{cents}")
        if flags & HAS_ADJUSTMENTS and qid in adjustments:
            length, record = adjustments[qid]
            adjustment_rows += _adjustment_rows(qid, record.ljust(length, b"\0"))
        if flags & HAS_SKIPPED and qid in skipped:
            skipped_rows += _skipped_rows(qid, skipped[qid][1])
    return rows, split_rows, amount_rows, adjustment_rows, skipped_rows


def _write_attachment_streams(decrypted_qdf: str | Path, directory: Path) -> None:
    files = directory / "attachments"
    with olefile.OleFileIO(str(decrypted_qdf)) as ole:
        with (directory / "qdb-attachment-files.tsv").open(
            "w", encoding="utf-8", newline=""
        ) as handle:
            writer = csv.writer(
                handle, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, escapechar="\\"
            )
            writer.writerow(("stream_path", "size", "sha256", "file"))
            index = 0
            for path in ole.listdir():
                if len(path) < 4 or [part.casefold() for part in path[:2]] != ["attach", "txn"]:
                    continue
                stream_path = "/".join(path)
                raw = ole.openstream(path).read()
                padding = raw[-1] if raw else 0
                if (
                    not raw
                    or len(raw) % 16
                    or not 1 <= padding <= 16
                    or raw[-padding:] != bytes([padding]) * padding
                ):
                    writer.writerow((stream_path, "", "", ""))
                    continue
                # shortcut: padding is the only success marker; add producer status if false positives appear.
                data = raw[:-padding]
                index += 1
                name = f"attachments/{index}.bin"
                files.mkdir(exist_ok=True)
                (directory / name).write_bytes(data)
                writer.writerow((stream_path, len(data), hashlib.sha256(data).hexdigest(), name))


def write_extraction(
    decrypted_qdf: str | Path,
    directory: str | Path,
    *,
    export_attachments: bool = False,
) -> dict[str, str]:
    """Write an extraction directory; return the features unavailable in it."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    pages = read_pages(read_stream(decrypted_qdf))
    index = index_records(pages)

    for record_type, (size, parent) in FIXED_TYPES.items():
        records = _current(index.get(record_type, {}))
        parent_keys = sorted(_current(index.get(parent, {})))
        rows = [records.get(key, (0, b""))[1] for key in parent_keys]
        (directory / f"qdb-type-{record_type:03x}.bin").write_bytes(_fixed_file(rows, size))
    # 0x0f9 records with seq >= 1 continue a lot list; the reader keys them by (ref, seq).
    continued = [body for (_, seq), (_, body) in sorted(index.get(0x0F9, {}).items()) if seq]
    (directory / "qdb-type-0f9-continued.bin").write_bytes(_fixed_file(continued, 248))

    # Each record at its full length (at least the base size), keyed by a dense
    # 1-based ordinal in ascending record ID.
    envelopes = [
        (record_type, base, b"QVAR", f"qdb-type-{record_type:03x}-full.bin")
        for record_type, base in VARIABLE_TYPES.items()
    ] + [(REPORT_TYPE, REPORT_BASE, b"QRPT", "qdb-reports.bin")]
    for record_type, base, magic, name in envelopes:
        records = sorted(_current(index.get(record_type, {})).items())
        out = bytearray(struct.pack("<4sIII", magic, 1, base, len(records)))
        for slot, (_, (length, body)) in enumerate(records, start=1):
            size = max(length, base)
            out += struct.pack("<II", slot, size) + body[:size].ljust(size, b"\0")
        (directory / name).write_bytes(bytes(out))

    strings = {
        key: _cstring(body[STRING_TEXT:]).replace("\r", " ").replace("\n", " ")
        for key, (_, body) in _current(index.get(STRING_TYPE, {})).items()
    }
    (directory / "qdb-string-map.tsv").write_text(
        "".join(f"{key}\t{text}\n" for key, text in sorted(strings.items())), encoding="utf-8"
    )

    memos = ["register_ref\tmemo_ref\tmemo\n"]
    for ref, (_, body) in sorted(_current(index.get(0x0F7, {})).items()):
        memo_id = struct.unpack_from("<I", body.ljust(211, b"\0"), REGISTER_MEMO)[0]
        memo = strings.get(memo_id, "").replace("\t", " ").strip() if memo_id else ""
        if memo:
            memos.append(f"{ref}\t{memo_id}\t{memo}\n")
    (directory / "qdb-register-memo.tsv").write_text("".join(memos), encoding="utf-8-sig")
    (directory / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\txfer_account\t"
        "start_location\tdestination_location\tnative_cash_balance\tinv_txn_type\t"
        "inv_txn_type_name\tis_cash\ttransaction_date\tgrant_ref\n"
        + "".join(investment_rows(index)),
        encoding="utf-8",
    )

    # Account map: each 0x134 row with its account handle (u16 at +4) and its
    # ordinal within that account.
    out = bytearray(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    ordinals: dict[int, int] = defaultdict(int)
    rows_134 = _current(index.get(0x134, {}))
    for key in sorted(rows_134):
        row = rows_134[key][1][:211].ljust(211, b"\0")
        handle = struct.unpack_from("<H", row, 4)[0]
        ordinals[handle] += 1
        out += struct.pack("<II", handle, ordinals[handle]) + row
    struct.pack_into("<I", out, 12, len(rows_134))
    (directory / "qdb-account-map-134.bin").write_bytes(bytes(out))

    # Account status from the 0x080 family (+4) and the 0x0a3 account record,
    # in Quicken's native type numbering.
    families = {
        key: body[4] for key, (_, body) in _current(index.get(0x080, {})).items() if len(body) > 4
    }
    status = [
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\tira_type\tis_tax_deferred\t"
        "is_single_mutual_fund\tcredit_limit_cents\tdescription\n"
    ]
    for _, (_, body) in sorted(_current(index.get(0x0A3, {})).items()):
        body = body.ljust(278, b"\0")
        handle = struct.unpack_from("<H", body, 4)[0]
        native = FAMILY_TO_HANDLE_ACCOUNT_TYPE.get(families.get(handle))
        if native is None:
            continue
        subtype = body[0x66]
        ira = struct.unpack_from("<H", body, 0xB8)[0] if (native, subtype) == (5, 2) else ""
        limit = struct.unpack_from("<q", body, 0x36)[0] if native == 3 else ""
        description_id = struct.unpack_from("<I", body, 0x1E)[0]
        description = " ".join(strings.get(description_id, "").split()) if description_id else ""
        flags = (
            body[0x45] & 0x40,  # closed
            body[0x40] & 0x80,  # separate
            body[0x40] & 0x40,  # hidden in the account bar
            body[0x3E] & 0x10,  # hidden in the account list
        )
        status.append(
            f"{handle}\t{native}\t{subtype}\t"
            + "\t".join(str(int(bool(flag))) for flag in flags)
            + f"\t{ira}\t{int(bool(body[0x42] & 0x40))}\t{int(bool(body[0x42] & 0x10))}\t{limit}\t{description}\n"
        )
    (directory / "qdb-account-status.tsv").write_text("".join(status), encoding="utf-8")

    # Split lines from 0x0b3: up to 10 77-byte lines per record from +8 (count
    # u16 at +6); seq n holds lines 10n onward. Line: category or transfer
    # handle, tag handle, memo string ID, i64 cents.
    splits = []
    for (ref, seq), (_, body) in sorted(index.get(0x0B3, {}).items()):
        body = body.ljust(778, b"\0")
        for line in range(min(struct.unpack_from("<H", body, 6)[0], 10)):
            category, tag, memo, cents = struct.unpack_from("<IIIq", body, 8 + 77 * line)
            splits.append(f"{ref}\t{seq * 10 + line}\t{category}\t{tag}\t{memo}\t{cents}\t\t\t\n")
    (directory / "qdb-register-splits.tsv").write_text("".join(splits), encoding="utf-8")

    # Securities from 0x0f2 (name at +4, symbol at +0x91); their quotes are the
    # .QPH series keyed by security ref.
    securities = []
    for key, (_, body) in sorted(_current(index.get(0x0F2, {})).items()):
        body = body.ljust(390, b"\0")
        name = _cstring(body[4:SECURITY_SYMBOL]).strip()
        if key and name:
            securities.append(f"{key}\t{name}\t{_cstring(body[SECURITY_SYMBOL:]).strip()}\n")
    (directory / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n" + "".join(securities), encoding="utf-8"
    )
    codes = security_type_codes(pages)
    types = ["qdb_security_ref\tsecurity_type_index\tsecurity_type_code\n"]
    for key, (_, body) in sorted(_current(index.get(0x0F2, {})).items()):
        raw = body.ljust(390, b"\0")[0xB3]
        if key:
            types.append(f"{key}\t{raw}\t{codes.get(raw, '')}\n")
    (directory / "qdb-security-types.tsv").write_text("".join(types), encoding="utf-8")
    refs = [int(line.split("\t", 1)[0]) for line in securities]
    (directory / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n"
        + "".join(handle_price_rows(read_qph_stream(decrypted_qdf), refs)),
        encoding="utf-8",
    )

    schedules, schedule_splits, amounts, adjustments, skipped = scheduled_rows(index, strings)
    for name, header, lines in (
        ("qdb-scheduled-transactions.tsv", SCHEDULE_COLUMNS, schedules),
        (
            "qdb-scheduled-transaction-splits.tsv",
            "qid\tline\tcategory\ttransfer\tamount_cents",
            schedule_splits,
        ),
        ("qdb-scheduled-transaction-amounts.tsv", SCHEDULE_AMOUNT_COLUMNS, amounts),
        ("qdb-scheduled-transaction-adjustments.tsv", SCHEDULE_ADJUSTMENT_COLUMNS, adjustments),
        ("qdb-scheduled-transaction-skipped.tsv", SCHEDULE_SKIPPED_COLUMNS, skipped),
    ):
        (directory / name).write_bytes("".join(f"{line}\r\n" for line in [header, *lines]).encode())
    missing = dict(NOT_PRODUCED)
    if export_attachments:
        _write_attachment_streams(decrypted_qdf, directory)
        missing.pop("attachment files")
    return missing
