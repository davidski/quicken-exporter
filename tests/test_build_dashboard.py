import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "build_dashboard.py"
spec = importlib.util.spec_from_file_location("build_dashboard", SCRIPT)
build_dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_dashboard)


def test_dashboard_is_self_contained():
    page = build_dashboard.build()
    assert 'src="vendor/' not in page
    assert "initSqlJs" in page
    assert "sql.js authors" in page
