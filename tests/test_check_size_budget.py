# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/test_check_size_budget.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: codes/, circuits/ and docs/ budgets and .dem cases replaced by submissions/, suite/ and whole-tree budgets; caps checked against verify.py
"""Tests for verify/check_size_budget.py, ported from qldpc-challenge verify/test_check_size_budget.py."""

import os

import check_size_budget
import verify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_clean_small_tree(tmp_path):
    (tmp_path / "submissions" / "x").mkdir(parents=True)
    (tmp_path / "submissions" / "x" / "circuit.txt").write_text("x\n")
    (tmp_path / "submissions" / "x" / "submission.json").write_text("{}\n")
    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "suite.json").write_text("{}\n")
    assert check_size_budget.audit(str(tmp_path), quiet=True) == 0


def test_oversized_circuit(tmp_path, capsys):
    (tmp_path / "submissions" / "x").mkdir(parents=True)
    big = tmp_path / "submissions" / "x" / "circuit.txt"
    big.write_bytes(b"x" * (check_size_budget.MAX_CIRCUIT_FILE_BYTES + 1))
    assert check_size_budget.audit(str(tmp_path)) == 1
    assert "oversized submission file: submissions/x/circuit.txt" in capsys.readouterr().out


def test_oversized_envelope_and_other_file(tmp_path, capsys):
    (tmp_path / "submissions" / "x").mkdir(parents=True)
    (tmp_path / "submissions" / "x" / "submission.json").write_bytes(
        b"x" * (check_size_budget.MAX_ENVELOPE_FILE_BYTES + 1)
    )
    (tmp_path / "submissions" / "x" / "notes.md").write_bytes(b"x" * (check_size_budget.MAX_OTHER_FILE_BYTES + 1))
    assert check_size_budget.audit(str(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "submissions/x/submission.json" in out and "submissions/x/notes.md" in out


def test_a_circuit_between_the_other_cap_and_the_circuit_cap_passes(tmp_path):
    (tmp_path / "submissions" / "x").mkdir(parents=True)
    (tmp_path / "submissions" / "x" / "circuit.txt").write_bytes(b"x" * (check_size_budget.MAX_OTHER_FILE_BYTES + 1))
    assert check_size_budget.audit(str(tmp_path), quiet=True) == 0


def test_submissions_budget_exceeded(tmp_path, monkeypatch):
    (tmp_path / "submissions").mkdir()
    # Force a tiny budget.
    monkeypatch.setattr(check_size_budget, "SUBMISSIONS_BUDGET_BYTES", 1)
    (tmp_path / "submissions" / "a.txt").write_text("xx")
    assert check_size_budget.audit(str(tmp_path), quiet=True) == 1


def test_suite_budget_exceeded(tmp_path, monkeypatch):
    (tmp_path / "suite").mkdir()
    monkeypatch.setattr(check_size_budget, "SUITE_BUDGET_BYTES", 1)
    (tmp_path / "suite" / "a.json").write_text("xx")
    assert check_size_budget.audit(str(tmp_path), quiet=True) == 1


def test_tree_budget_skips_hidden_and_build_directories(tmp_path, monkeypatch):
    monkeypatch.setattr(check_size_budget, "TREE_BUDGET_BYTES", 10)
    for d in (".git", ".venv", "__pycache__", "build"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "blob").write_bytes(b"x" * 100)
    (tmp_path / "README.md").write_text("ok\n")
    assert check_size_budget.audit(str(tmp_path), quiet=True) == 0
    (tmp_path / "big.txt").write_bytes(b"x" * 100)
    assert check_size_budget.audit(str(tmp_path), quiet=True) == 1


def test_caps_match_the_verifier():
    assert check_size_budget.MAX_CIRCUIT_FILE_BYTES == verify.MAX_CIRCUIT_BYTES
    assert check_size_budget.MAX_ENVELOPE_FILE_BYTES == verify.MAX_ENVELOPE_BYTES


def test_the_repository_is_within_budget():
    assert check_size_budget.audit(ROOT, quiet=True) == 0
