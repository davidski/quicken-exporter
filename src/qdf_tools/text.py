"""Quicken text decoding."""

# Windows-1252 as Quicken reads it: the five bytes the code page leaves
# undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D) keep their own code point.
_CP1252 = {i: bytes([i]).decode("cp1252", "ignore") or chr(i) for i in range(0x80, 0xA0)}


def decode_cp1252(data: bytes) -> str:
    """Decode Quicken text without losing or rejecting any byte."""
    return data.decode("latin-1").translate(_CP1252)
