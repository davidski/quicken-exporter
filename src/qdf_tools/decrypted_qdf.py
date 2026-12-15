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

import struct
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import olefile

from .qdb_financial import _register_date
from .qph import handle_price_rows, read_qph_stream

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
    0x0A3: (278, 0x0A3),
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
# 0x080 catalog family -> Quicken's native account type code.
NATIVE_ACCOUNT_TYPES = {3: 0, 4: 3, 5: 1, 6: 2, 7: 4, 8: 5}
# Windows-1252 as Quicken reads it: the five unassigned bytes keep their code point.
CP1252 = {i: bytes([i]).decode("cp1252", "ignore") or chr(i) for i in range(0x80, 0xA0)}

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

NOT_PRODUCED = {
    "qdb-scheduled-transactions.tsv": "scheduled_transactions (and loan payment links) "
    "have no rows",
    "attachment files": "transaction_attachments holds metadata only; exported_path stays NULL",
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
    return data.split(b"\0", 1)[0].decode("latin-1").translate(CP1252)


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


def write_extraction(decrypted_qdf: str | Path, directory: str | Path) -> dict[str, str]:
    """Write an extraction directory from ``decrypted_qdf``; return ``NOT_PRODUCED``."""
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
        "inv_txn_type_name\tis_cash\ttransaction_date\n" + "".join(investment_rows(index)),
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
        "is_single_mutual_fund\tcredit_limit_cents\n"
    ]
    for _, (_, body) in sorted(_current(index.get(0x0A3, {})).items()):
        body = body.ljust(278, b"\0")
        handle = struct.unpack_from("<H", body, 4)[0]
        native = NATIVE_ACCOUNT_TYPES.get(families.get(handle))
        if native is None:
            continue
        subtype = body[0x66]
        ira = struct.unpack_from("<H", body, 0xB8)[0] if (native, subtype) == (5, 2) else ""
        limit = struct.unpack_from("<q", body, 0x36)[0] if native == 3 else ""
        flags = (
            body[0x45] & 0x40,  # closed
            body[0x40] & 0x80,  # separate
            body[0x40] & 0x40,  # hidden in the account bar
            body[0x3E] & 0x10,  # hidden in the account list
        )
        status.append(
            f"{handle}\t{native}\t{subtype}\t"
            + "\t".join(str(int(bool(flag))) for flag in flags)
            + f"\t{ira}\t{int(bool(body[0x42] & 0x40))}\t{int(bool(body[0x42] & 0x10))}\t{limit}\n"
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
    return NOT_PRODUCED
