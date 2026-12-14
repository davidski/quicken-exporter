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


def test_missing_tax_schedule_is_an_error(tmp_path):
    result = _run(
        "--tax-schedule", str(tmp_path / "TAX.SCD"), str(tmp_path), str(tmp_path / "o.sqlite")
    )

    assert result.returncode == 2
    assert "--tax-schedule" in result.stderr
    assert "No such file" in result.stderr


def test_tax_schedule_without_labels_is_an_error(tmp_path):
    schedule = tmp_path / "TAX.SCD"
    schedule.write_bytes(b"End\r\n")

    result = _run("--tax-schedule", str(schedule), str(tmp_path), str(tmp_path / "o.sqlite"))

    assert result.returncode == 2
    assert "no '<ref> <code> <label>' lines" in result.stderr
