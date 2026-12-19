from qdf_tools.text import decode_cp1252


def test_undefined_bytes_keep_their_code_point():
    assert decode_cp1252(b"\x81\x8d\x8f\x90\x9d") == "\x81\x8d\x8f\x90\x9d"


def test_defined_bytes_decode_as_windows_1252():
    assert decode_cp1252(b"Caf\xe9 \x80 \x93x\x94") == "Café € “x”"
