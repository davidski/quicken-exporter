import sqlite3
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "reproduce_qdb_report.py"


def _run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def test_report_or_list_is_required(tmp_path):
    result = _run(str(tmp_path / "db.sqlite"), str(tmp_path / "out.tsv"))
    assert result.returncode == 2
    assert "--report" in result.stderr


def test_list_prints_report_names_and_types(tmp_path):
    database = tmp_path / "db.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE reports (name TEXT, report_type_name TEXT)")
        connection.executemany(
            "INSERT INTO reports VALUES (?, ?)", [("Zoo costs", "Transaction"), ("Alpha", None)]
        )
    result = _run(str(database), "--list")
    assert result.returncode == 0
    assert result.stdout == "Alpha\t\nZoo costs\tTransaction\n"
