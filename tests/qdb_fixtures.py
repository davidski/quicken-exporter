"""Builders for synthetic native extract files shared by the QDB tests."""

import struct

CATALOG_RECORD_SIZE = 850


def write_catalog(directory, *records):
    """Write qdb-type-080.bin from (handle, type_code, name) records.

    type_code 0 is an income category, 1 an expense category, 3 a bank account, 6 an asset, 8 an investment account.
    """
    data = bytearray(struct.pack("<II", CATALOG_RECORD_SIZE, len(records)))
    for handle, type_code, name in records:
        record = bytearray(CATALOG_RECORD_SIZE)
        struct.pack_into("<I", record, 0, handle)
        record[4] = type_code
        encoded = name.encode() + b"\0"
        record[5 : 5 + len(encoded)] = encoded
        data += record
    (directory / "qdb-type-080.bin").write_bytes(bytes(data))
