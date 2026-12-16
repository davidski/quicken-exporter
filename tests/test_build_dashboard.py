import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "build_dashboard.py"
spec = importlib.util.spec_from_file_location("build_dashboard", SCRIPT)
build_dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_dashboard)


def test_dashboard_inlines_the_vendored_sql_js_and_its_license():
    vendor = SCRIPT.parents[1] / "demos" / "vendor"
    page = build_dashboard.build()

    assert 'src="vendor/' not in page
    assert (vendor / "sql-wasm-inline.js").read_text(encoding="utf-8") in page
    assert (vendor / "sql.js-LICENSE.txt").read_text(encoding="utf-8") in page
