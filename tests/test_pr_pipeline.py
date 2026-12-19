"""Tests for the trusted-checkout pipeline: validator integrity, the check runner, and verify_changed."""

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

import check_validator_integrity as cvi
import run_pr_checks
import verify
import verify_changed

ROOT = pathlib.Path(__file__).resolve().parent.parent


# --- validator integrity ---

def test_this_tree_matches_its_pin():
    assert cvi.check(str(ROOT)) == 0


def _copy_trusted(tmp_path):
    for rel in cvi.trusted_files(str(ROOT)) + ("verify/validator_manifest.json",):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dst)
    return tmp_path


def test_a_changed_trusted_file_fails_until_re_pinned(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "verify.py").write_text((root / "verify" / "verify.py").read_text() + "\n# edited\n")
    assert cvi.check(str(root)) == 1
    assert "verify/verify.py: changed" in capsys.readouterr().out
    assert cvi.update(str(root)) == 0
    assert cvi.check(str(root)) == 0


def test_a_new_unpinned_check_is_caught(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "check_new.py").write_text("print('hi')\n")
    assert cvi.check(str(root)) == 1
    assert "verify/check_new.py: not pinned" in capsys.readouterr().out


def test_workflows_and_suite_pins_are_trusted():
    files = cvi.trusted_files(str(ROOT))
    for rel in (".github/workflows/pr-checks.yml", ".github/CODEOWNERS", "suite/suite.json",
                "suite/tasks/MANIFEST.json", "uv.lock", "verify/verify.py", "verify/run_pr_checks.py"):
        assert rel in files


# --- check runner ---

def test_maintainers_are_the_codeowners():
    assert run_pr_checks.maintainers(ROOT / ".github" / "CODEOWNERS") == ["mathysrennela", "vprusso", "farlab"]


def test_every_planned_check_exists_and_is_trusted():
    args = type("A", (), {"root": "x", "base": "origin/main", "author": "a", "repo": "o/r", "pr_number": 1,
                          "body_file": "b"})()
    trusted = cvi.trusted_files(str(ROOT))
    for _, script, _ in run_pr_checks.plan(args):
        assert (ROOT / "verify" / script).is_file() and f"verify/{script}" in trusted


def test_runner_skips_missing_checks_and_reports_every_failure(tmp_path, monkeypatch, capsys):
    (tmp_path / "check_submission_scope.py").write_text("import sys; sys.exit(1)\n")
    (tmp_path / "check_size_budget.py").write_text("import sys; sys.exit(0)\n")
    (tmp_path / "check_prose.py").write_text("import sys; sys.exit(3)\n")
    monkeypatch.setattr(run_pr_checks, "HERE", tmp_path)
    monkeypatch.setattr(run_pr_checks, "maintainers", lambda path: ["someone"])
    code = run_pr_checks.main(["--root", "r", "--author", "a", "--pr-number", "1", "--repo", "o/r",
                               "--body-file", "b"])
    out = capsys.readouterr().out
    assert code == 1
    assert "submission scope" in out and "FAILED (exit 1)" in out and "FAILED (exit 3)" in out
    assert "skipped (not on the base branch yet)" in out
    assert "size budget" in out and "  ok" in out


# --- verify_changed ---

def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def pr_tree(tmp_path):
    root = tmp_path / "submitted"
    (root / "submissions").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.org")
    _git(root, "config", "user.name", "t")
    (root / "README.md").write_text("x\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    _git(root, "switch", "-qc", "pr")
    return root


def _add(root, sub_id, src="baseline-h2-4q-term-ordered", mutate=None):
    d = root / "submissions" / sub_id
    shutil.copytree(ROOT / "submissions" / src, d)
    env = json.loads((d / "submission.json").read_text())
    env["submission_id"] = sub_id
    if mutate:
        mutate(d, env)
    (d / "submission.json").write_text(json.dumps(env, indent=1) + "\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", sub_id)


@pytest.mark.skipif(not (ROOT / "submissions" / "baseline-h2-4q-term-ordered").is_dir(), reason="needs baselines")
def test_verify_changed_verifies_added_submissions(pr_tree, tmp_path, capsys):
    _add(pr_tree, "good-entry")
    assert verify_changed.main(["--root", str(pr_tree), "--base", "main", "--out-dir", str(tmp_path / "r")]) == 0
    assert "ok    good-entry" in capsys.readouterr().out
    assert json.loads((tmp_path / "r" / "good-entry.receipt.json").read_text())["passed"]


@pytest.mark.skipif(not (ROOT / "submissions" / "baseline-h2-4q-term-ordered").is_dir(), reason="needs baselines")
def test_verify_changed_fails_a_bad_submission(pr_tree, capsys):
    def corrupt(d, env):
        (d / "circuit.txt").write_text((d / "circuit.txt").read_text() + "Rz 0\n")
    _add(pr_tree, "bad-entry", mutate=corrupt)
    assert verify_changed.main(["--root", str(pr_tree), "--base", "main"]) == 1
    assert "FAIL  bad-entry" in capsys.readouterr().out


def test_verify_changed_with_nothing_added_passes(pr_tree, capsys):
    assert verify_changed.main(["--root", str(pr_tree), "--base", "main"]) == 0
    assert "nothing to verify" in capsys.readouterr().out


def test_verify_changed_fails_closed_on_a_bad_base(pr_tree, capsys):
    assert verify_changed.main(["--root", str(pr_tree), "--base", "no-such-ref"]) == 1
    assert "failing closed" in capsys.readouterr().out
