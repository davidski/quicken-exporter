#!/usr/bin/env python3
"""Build a single-file dashboard by inlining the vendored sql.js into demos/dashboard.html."""

from __future__ import annotations

import sys
from pathlib import Path

DEMOS = Path(__file__).resolve().parent.parent / "demos"
TAG = '<script src="vendor/sql-wasm-inline.js"></script>'


def build() -> str:
    page = (DEMOS / "dashboard.html").read_text(encoding="utf-8")
    if page.count(TAG) != 1:
        raise SystemExit(f"expected exactly one {TAG} in dashboard.html")
    script = (DEMOS / "vendor" / "sql-wasm-inline.js").read_text(encoding="utf-8")
    license_text = (DEMOS / "vendor" / "sql.js-LICENSE.txt").read_text(encoding="utf-8")
    if "</script" in script.lower() or "*/" in license_text:
        raise SystemExit("vendored sql.js cannot be inlined safely")
    return page.replace(TAG, f"<script>/*\nsql.js\n{license_text}*/\n{script}</script>")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: build_dashboard.py OUTPUT.html")
    Path(sys.argv[1]).write_text(build(), encoding="utf-8", newline="\n")
