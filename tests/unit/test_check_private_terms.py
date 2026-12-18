from pathlib import Path

import pytest

from scripts.check_private_terms import find_violations, load_terms


@pytest.fixture
def terms_file(tmp_path: Path) -> Path:
    path = tmp_path / ".private-terms"
    path.write_text("# comment\n\nAcme Builders\nsecret-host.example\n", encoding="utf-8")
    return path


def test_load_terms_skips_comments_and_blanks_and_lowercases(terms_file: Path):
    assert load_terms(terms_file) == ["acme builders", "secret-host.example"]


def test_load_terms_returns_empty_when_file_missing(tmp_path: Path):
    assert load_terms(tmp_path / "missing") == []


@pytest.mark.parametrize("content", ["ACME BUILDERS invoice", "url=https://secret-host.example/x"])
def test_find_violations_flags_terms_case_insensitively(tmp_path: Path, content: str):
    file = tmp_path / "doc.md"
    file.write_text(content, encoding="utf-8")

    violations = find_violations([file], ["acme builders", "secret-host.example"])

    assert len(violations) == 1
    assert violations[0][0] == file


def test_find_violations_does_not_echo_the_term(tmp_path: Path):
    file = tmp_path / "doc.md"
    file.write_text("acme", encoding="utf-8")

    [(_, reported)] = find_violations([file], ["acme"])

    assert "acme" not in reported


def test_find_violations_passes_clean_files(tmp_path: Path):
    file = tmp_path / "doc.md"
    file.write_text("an international home builder", encoding="utf-8")

    assert find_violations([file], ["acme"]) == []
