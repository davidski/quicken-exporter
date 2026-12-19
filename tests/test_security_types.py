"""Synthetic checks for security type decoding. No real account or security data."""

import struct

from qdf_tools.qdb_financial import (
    SECURITY_TYPE_LABELS,
    _decode_security_type,
    _security_record_columns,
)

RECORD_SIZE = 390


def _record(ref: int, type_index: int) -> bytes:
    record = bytearray(RECORD_SIZE)
    struct.pack_into("<I", record, 0, ref)
    record[0xB3] = type_index
    return bytes(record)


def _write_extract(directory, records, sidecar_rows):
    data = struct.pack("<II", RECORD_SIZE, len(records)) + b"".join(records)
    (directory / "qdb-type-0f2.bin").write_bytes(data)
    lines = ["qdb_security_ref\tsecurity_type_index\tsecurity_type_code"]
    lines += [f"{ref}\t{index}\t{code}" for ref, index, code in sidecar_rows]
    (directory / "qdb-security-types.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_labels_cover_codes_1_to_13_exactly():
    assert sorted(SECURITY_TYPE_LABELS) == list(range(1, 14))
    assert SECURITY_TYPE_LABELS[7] == "Stock"
    assert SECURITY_TYPE_LABELS[4] == "Emp. Stock Opt."


def test_decode_rules_without_fabricated_labels():
    assert _decode_security_type(7, 7, 7) == (7, "Stock")
    assert _decode_security_type(0, None, None) == (None, None)  # raw zero: no type
    assert _decode_security_type(5, None, None) == (None, None)  # no sidecar row
    assert _decode_security_type(5, 6, 5) == (None, None)  # stale sidecar row
    assert _decode_security_type(9, 9, 0) == (None, None)  # code zero: unset
    assert _decode_security_type(12, 12, 99) == (99, None)  # unknown code kept, unlabelled


def test_columns_from_record_and_sidecar(tmp_path):
    records = [
        _record(1, 7),  # resolved
        _record(2, 4),  # resolved, abbreviated label
        _record(3, 0),  # raw zero
        _record(4, 9),  # code zero in sidecar
        _record(5, 12),  # out-of-range code
        _record(6, 3),  # sidecar index mismatch
        _record(7, 2),  # no sidecar row (older or partial extract)
    ]
    rows = [(1, 7, 7), (2, 4, 4), (3, 0, ""), (4, 9, 0), (5, 12, 99), (6, 5, 3)]
    _write_extract(tmp_path, records, rows)
    decoded = {
        row["qdb_security_ref"]: (
            row["security_type_index"],
            row["security_type_code"],
            row["security_type"],
        )
        for row in _security_record_columns(tmp_path, {})
    }
    assert decoded == {
        1: (7, 7, "Stock"),
        2: (4, 4, "Emp. Stock Opt."),
        3: (0, None, None),
        4: (9, None, None),
        5: (12, 99, None),
        6: (3, None, None),
        7: (2, None, None),
    }


def test_bond_type_and_coupon_rate(tmp_path):
    def record(ref, type_index, bond_type, coupon):
        data = bytearray(_record(ref, type_index))
        struct.pack_into("<i", data, 0x10E, bond_type)
        struct.pack_into("<d", data, 0x13E, coupon)
        return bytes(data)

    records = [
        record(1, 1, 4, 3.25),  # Bond, Municipal, coupon set
        record(2, 2, 9, 0.0),  # US Savings Bond, Zero Coupon, coupon unset
        record(3, 3, 0, 0.0),  # Stock: bond type reads 0 but is not a bond
        record(4, 1, 42, 0.0),  # Bond, unknown code kept, no label
        record(5, 4, 0, 2.0),  # no sidecar row: type unknown, so no bond type
    ]
    _write_extract(tmp_path, records, [(1, 1, 2), (2, 2, 9), (3, 3, 7), (4, 1, 2)])
    decoded = {
        row["qdb_security_ref"]: (row["bond_type_code"], row["bond_type"], row["coupon_rate"])
        for row in _security_record_columns(tmp_path, {})
    }
    assert decoded == {
        1: (4, "Municipal", 3.25),
        2: (9, "Zero Coupon", None),
        3: (None, None, None),
        4: (42, None, None),
        5: (None, None, 2.0),
    }
