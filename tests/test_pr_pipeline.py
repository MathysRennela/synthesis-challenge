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
    import check_submission_scope as scope
    files = cvi.trusted_files(str(ROOT))
    for rel in (".github/workflows/pr-checks.yml", ".github/CODEOWNERS", "suite/suite.json",
                "suite/tasks/MANIFEST.json", "uv.lock", ".python-version", "verify/verify.py",
                "verify/run_pr_checks.py", "schemas/submission.schema.json", "schemas/PINS.json"):
        assert rel in files
    assert scope.is_critical(".python-version")
    for rel in ("verify/envelope_schema.py", "schemas/submission.schema.json", "schemas/PINS.json"):
        assert rel in verify.VERIFIER_FILES


# --- check runner ---

def test_maintainers_are_the_codeowners():
    assert run_pr_checks.maintainers(ROOT / ".github" / "CODEOWNERS") == ["mathysrennela", "vprusso", "farlab"]


def test_every_planned_check_exists_and_is_trusted():
    args = type("A", (), {"root": "x", "base": "origin/main", "author": "a", "repo": "o/r", "pr_number": 1,
                          "body_file": "b"})()
    trusted = cvi.trusted_files(str(ROOT))
    for _, script, _ in run_pr_checks.plan(args):
        assert (ROOT / "verify" / script).is_file() and f"verify/{script}" in trusted


def test_runner_fails_a_missing_check_and_reports_every_failure(tmp_path, monkeypatch, capsys):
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
    assert "is missing from the trusted checkout" in out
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


# Any committed H2 baseline will do as a template; the set of baselines changes with the suite.
H2_BASELINE = next((d.name for d in sorted((ROOT / "submissions").glob("baseline-h2-*")) if d.is_dir()), None)


def _add(root, sub_id, src=H2_BASELINE, mutate=None):
    d = root / "submissions" / sub_id
    shutil.copytree(ROOT / "submissions" / src, d)
    env = json.loads((d / "submission.json").read_text())
    env["submission_id"] = sub_id
    env.pop("baseline", None)  # a copy under a new id is an ordinary submission
    if mutate:
        mutate(d, env)
    (d / "submission.json").write_text(json.dumps(env, indent=1) + "\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", sub_id)


@pytest.mark.skipif(H2_BASELINE is None, reason="needs baselines")
def test_verify_changed_verifies_added_submissions(pr_tree, tmp_path, capsys):
    _add(pr_tree, "good-entry")
    assert verify_changed.main(["--root", str(pr_tree), "--base", "main", "--out-dir", str(tmp_path / "r")]) == 0
    assert "ok    good-entry" in capsys.readouterr().out
    assert json.loads((tmp_path / "r" / "good-entry.receipt.json").read_text())["passed"]


@pytest.mark.skipif(H2_BASELINE is None, reason="needs baselines")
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


@pytest.mark.parametrize("rel", [".github/workflows/evil.yaml", ".github/actions/a/action.yml",
                                 "verify/sub/mod.py", "verify/extra.json", ".github/workflows/.hidden.yml"])
def test_any_new_file_under_github_or_verify_must_be_pinned(tmp_path, capsys, rel):
    root = _copy_trusted(tmp_path)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text("x\n")
    assert cvi.check(str(root)) == 1
    assert f"{rel}: not pinned" in capsys.readouterr().out


def test_removing_a_trusted_file_fails_even_when_unpinned(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "check_prose.py").unlink()
    assert cvi.check(str(root)) == 1
    manifest = root / "verify" / "validator_manifest.json"
    m = json.loads(manifest.read_text())
    del m["files"]["verify/check_prose.py"]
    manifest.write_text(json.dumps(m))
    capsys.readouterr()
    assert cvi.check(str(root)) == 1
    assert "verify/check_prose.py: missing from tree" in capsys.readouterr().out


def test_caches_and_the_manifest_itself_are_not_pinned(tmp_path):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "__pycache__").mkdir()
    (root / "verify" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    files = cvi.trusted_files(str(root))
    assert "verify/validator_manifest.json" not in files and not any("__pycache__" in f for f in files)
    assert cvi.check(str(root)) == 0


def test_codeowners_has_a_catch_all_and_leaves_only_submissions_unowned():
    lines = [l.split() for l in (ROOT / ".github" / "CODEOWNERS").read_text().splitlines()
             if l.strip() and not l.startswith("#")]
    assert lines[0] == ["*", "@mathysrennela", "@vprusso", "@farlab"]
    assert lines[1:] == [["/submissions/"]]


@pytest.mark.parametrize("rel", ["submissions/\u00e9.txt", "submissions/\u00e9/circuit.txt", 'submissions/a"b/circuit.txt'])
def test_verify_changed_does_not_miss_quoted_paths(pr_tree, capsys, rel):
    p = pr_tree / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("synthesis-circuit 1\n")
    _git(pr_tree, "add", "-A")
    _git(pr_tree, "commit", "-qm", "odd path")
    assert verify_changed.main(["--root", str(pr_tree), "--base", "main"]) == 1
    assert "nothing to verify" not in capsys.readouterr().out


def test_a_grown_trusted_set_is_reported(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "check_new.py").write_text("print('hi')\n")
    cvi.update(str(root))
    capsys.readouterr()
    assert cvi.check(str(root)) == 0
    assert "verify/check_new.py: added to the trusted files by this change" in capsys.readouterr().out


# --- the workflow's trust boundary ---

WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_trust_boundary(path):
    import re
    text = path.read_text()
    assert "pull_request_target" not in text
    assert re.search(r"^permissions:\n  contents: read\n", text, re.M), "default permissions must be read-only"
    for uses in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses), f"action not pinned by commit: {uses}"
    assert text.count("persist-credentials: false") == text.count("actions/checkout@")
    # A cache a pull request could seed must never reach a trusted step: uv's cache stays off.
    assert "enable-cache: true" not in text
    assert text.count("enable-cache: false") == text.count("astral-sh/setup-uv@")
    # Untrusted event text reaches scripts only through the environment.
    for field in ("github.event.pull_request.body", "github.event.pull_request.title", "github.head_ref"):
        for line in text.splitlines():
            if field in line:
                assert re.match(r"\s+[A-Z_]+: \$\{\{ " + re.escape(field) + r" \}\}$", line), line


def test_the_checks_job_runs_only_trusted_code():
    text = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    job = text.split("\n  checks:\n", 1)[1]
    assert "path: submitted" in job and 'git worktree add --detach ../trusted' in job
    for line in job.splitlines():
        if line.strip().startswith(("run:", "python3 ", "uv run")):
            assert "../submitted/" not in line.split("--root")[0], line
    assert "working-directory: submitted" in job.split("capture the PR body")[0]
    assert job.count("working-directory: trusted") >= 2
    assert "for attempt in 1 2" in job and "124" in job
    tests_job = text.split("\n  tests:\n", 1)[1].split("\n  checks:\n", 1)[0]
    assert "data_only=true" in tests_job and "verify/verify_changed.py --root . --all" in tests_job
    # A submission PR that also carries its notes/<id>.md write-up is still data only.
    assert "grep -qvE '^(submissions|notes)/'" in tests_job


@pytest.mark.skipif(H2_BASELINE is None, reason="needs baselines")
def test_verify_changed_all_verifies_every_submission(pr_tree, capsys):
    _add(pr_tree, "entry-one")
    _add(pr_tree, "entry-two")
    assert verify_changed.main(["--root", str(pr_tree), "--all"]) == 0
    out = capsys.readouterr().out
    assert "ok    entry-one" in out and "ok    entry-two" in out


@pytest.mark.skipif(H2_BASELINE is None, reason="needs baselines")
def test_verify_changed_timeout_exits_124_without_writing_invalid_receipt(pr_tree, tmp_path, monkeypatch, capsys):
    import time
    _add(pr_tree, "slow-entry")
    monkeypatch.setattr(verify, "verify_submission_dir", lambda p, **_kw: time.sleep(5))
    out_dir = tmp_path / "receipts"
    rc = verify_changed.main(["--root", str(pr_tree), "--base", "main", "--out-dir", str(out_dir),
                              "--timeout-seconds", "0.05"])
    out = capsys.readouterr().out
    assert rc == verify_changed.TIMEOUT_EXIT_CODE
    assert "TIMEOUT  slow-entry" in out and "not an invalid entry" in out
    assert not (out_dir / "slow-entry.receipt.json").exists()


@pytest.mark.skipif(H2_BASELINE is None, reason="needs baselines")
def test_verify_changed_second_sigterm_still_exits_124(pr_tree, tmp_path, monkeypatch, capsys):
    """`timeout` signals the child and its process group, and uv forwards: two SIGTERMs are normal."""
    import os
    import signal

    _add(pr_tree, "slow-entry")

    def two_signals(_p, **_kw):
        os.kill(os.getpid(), signal.SIGTERM)

    real_print = print

    def print_then_signal(*a, **kw):
        # A second SIGTERM arriving while the timeout is being reported.
        os.kill(os.getpid(), signal.SIGTERM)
        real_print(*a, **kw)

    monkeypatch.setattr(verify, "verify_submission_dir", two_signals)
    monkeypatch.setattr(verify_changed, "print", print_then_signal, raising=False)
    prev = signal.getsignal(signal.SIGTERM)
    rc = verify_changed.main(["--root", str(pr_tree), "--base", "main", "--out-dir", str(tmp_path / "r")])
    assert rc == verify_changed.TIMEOUT_EXIT_CODE
    assert "TIMEOUT  slow-entry" in capsys.readouterr().out
    assert signal.getsignal(signal.SIGTERM) == prev


@pytest.mark.skipif(H2_BASELINE is None, reason="needs baselines")
def test_verify_changed_requires_current_version_on_pr_but_allows_compatible_on_all(pr_tree, monkeypatch, capsys):
    base_suite = verify.load_suite()
    bumped = {**base_suite, "version": "0.1.0", "compatible_versions": [base_suite["version"]]}
    monkeypatch.setattr(verify, "load_suite", lambda: bumped)
    _add(pr_tree, "legacy-entry")

    # A new PR submission targeting the prior compatible version is refused.
    assert verify_changed.main(["--root", str(pr_tree), "--base", "main"]) == 1
    out = capsys.readouterr().out
    assert "FAIL  legacy-entry" in out and "challenge_version" in out

    # The --all compatibility sweep accepts committed entries under compatible_versions.
    assert verify_changed.main(["--root", str(pr_tree), "--all"]) == 0
    assert "ok    legacy-entry" in capsys.readouterr().out


def test_calibrate_caps_workflow_runs_on_pinned_runner():
    wf = (ROOT / ".github" / "workflows" / "calibrate-caps.yml").read_text()
    assert "workflow_dispatch:" in wf
    assert "runs-on: ubuntu-24.04" in wf
    assert "enable-cache: false" in wf
    assert "calibration/calibrate_caps.py" in wf
    assert "--pinned-runner" in wf
