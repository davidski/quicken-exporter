"""The query skill and schema doc must name the schema version the writer emits."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_docs_name_current_schema_version():
    writer = (ROOT / "src/qdf_tools/sqlite_export.py").read_text()
    version = re.search(r'\("schema_version", "(\d+)"\)', writer).group(1)
    skill = (ROOT / "skills/quicken-sqlite-query/SKILL.md").read_text()
    schema_doc = (ROOT / "docs/sqlite-schema.md").read_text()
    assert set(re.findall(r"schema_version`? (?:is not |)(\d+)", skill)) == {version}
    assert f"Current `schema_version`: **{version}**" in schema_doc


def test_skill_description_is_valid_yaml_scalar():
    # An unquoted ": " makes YAML read a nested mapping and installers reject the skill.
    skill = (ROOT / "skills/quicken-sqlite-query/SKILL.md").read_text()
    value = re.search(r"^description: (.*)$", skill, re.M).group(1)
    quoted = value.startswith('"') and value.endswith('"') and '"' not in value[1:-1]
    assert quoted or ": " not in value
