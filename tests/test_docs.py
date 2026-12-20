from dataclasses import fields
import json
from pathlib import Path
import re
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import crashanvil_cli
from src.core.models import ActionRecord, RunConfig, RunReport


ROOT = Path(__file__).resolve().parents[1]
DOCS = (ROOT / "README.md", ROOT / "skill" / "crashanvil" / "SKILL.md")


def _documentation() -> str:
    return "\n".join(path.read_text(encoding="utf-8") if path.is_file() else "" for path in DOCS)


def test_readme_and_skill_exist():
    missing = [str(path.relative_to(ROOT)) for path in DOCS if not path.is_file()]
    assert not missing, f"Documentation files missing: {missing}"


def test_skill_frontmatter_uses_crashanvil_name():
    skill = DOCS[1].read_text(encoding="utf-8")
    assert skill.startswith("---\nname: crashanvil\n")


def test_readme_documents_source_and_frozen_database_locations():
    readme = DOCS[0].read_text(encoding="utf-8")
    assert "source mode, the desktop history database is `crashanvil.sqlite3` in the project directory" in readme
    assert "frozen Windows app, the database, reports, and WebView2 profile are stored under `%LOCALAPPDATA%\\CrashAnvil`" in readme


def test_project_documentation_does_not_expose_local_user_paths():
    personal_path = re.compile(r"(?i)[A-Z]:\\(?:Users|CrashAnvil|FuzzForge)\\[^\\\s]+")
    markdown_files = [ROOT / "README.md", * (ROOT / "docs").rglob("*.md")]

    findings = [
        f"{path.relative_to(ROOT)}:{line_number}"
        for path in markdown_files
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if personal_path.search(line)
    ]

    assert not findings, f"Local user paths must be generalized before publication: {findings}"


def test_readme_documents_every_cli_flag():
    parser_flags = {
        option
        for action in crashanvil_cli.build_parser()._actions
        for option in action.option_strings
        if option != "-h"
    }
    readme = DOCS[0].read_text(encoding="utf-8") if DOCS[0].is_file() else ""

    missing = sorted(flag for flag in parser_flags if flag not in readme)
    assert not missing, f"CLI flags missing from README: {missing}"


def test_skill_documents_every_report_field_and_nested_model_field():
    skill = DOCS[1].read_text(encoding="utf-8") if DOCS[1].is_file() else ""
    report_fields = {item.name for item in fields(RunReport)}
    config_fields = {item.name for item in fields(RunConfig)}
    action_fields = {item.name for item in fields(ActionRecord)}
    docs_fields = set().union(report_fields, config_fields, action_fields)

    missing = sorted(name for name in docs_fields if name not in skill)
    assert not missing, f"Report/config/action fields missing from skill: {missing}"


def test_documented_weights_example_is_valid_json_object():
    match = re.search(r"--weights\s+'([^']+)'", _documentation())

    assert match, "README and skill must show a quoted --weights JSON example"
    weights = json.loads(match.group(1))
    assert isinstance(weights, dict)
    assert weights and all(type(weight) is int and weight >= 0 for weight in weights.values())


def test_skill_includes_valid_example_report_json():
    skill = DOCS[1].read_text(encoding="utf-8") if DOCS[1].is_file() else ""
    examples = re.findall(r"```json\s*(.*?)```", skill, flags=re.DOTALL)

    assert examples, "Skill must include a JSON report example"
    example = json.loads(examples[0])
    assert set(example) == {item.name for item in fields(RunReport)}


@pytest.mark.parametrize(
    "claim",
    [
        "guarantees deterministic target-app outcomes",
        "guarantees identical application outcomes",
        "the target application will behave identically",
        "reproduces the same application state",
    ],
)
def test_docs_do_not_make_unsafe_determinism_claims(claim):
    for line in _documentation().lower().splitlines():
        claim_position = line.find(claim)
        if claim_position >= 0:
            before_claim = line[:claim_position]
            assert not any(
                negation in before_claim
                for negation in ("not", "doesn't", "does not", "never")
            ), f"Unsafe positive determinism claim: {line.strip()}"
