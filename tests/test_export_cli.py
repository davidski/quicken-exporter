import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_financial_sqlite.py"


def _run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
    )


def test_qif_source_is_rejected(tmp_path):
    source = tmp_path / "export.qif"
    source.write_text("!Type:Bank\n^\n")

    result = _run(str(source), str(tmp_path / "out.sqlite"))

    assert result.returncode == 2
    assert "QIF import has been removed" in result.stderr


def test_qif_format_flag_is_invalid_choice(tmp_path):
    source = tmp_path / "export.qif"
    source.write_text("!Type:Bank\n^\n")

    result = _run("--format", "qif", str(source), str(tmp_path / "out.sqlite"))

    assert result.returncode == 2
    assert "invalid choice" in result.stderr
