# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/test_check_submission_scope.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: synthesis paths; tests for code entries, circuit tiers, repro/, .dem and citations dropped; immutability, one-directory and layout tests added
"""The submission scope check: one new submissions/<id>/ per PR, and never trusted code with it."""

import subprocess

import pytest

import check_submission_scope as S

ENV = '{"submission_id": "x"}\n'
CIRCUIT = "synthesis-circuit 1\ntask t\nqubits 1\nH 0\n"


def _entry(sid, circuit=CIRCUIT):
    return {f"submissions/{sid}/submission.json": ENV, f"submissions/{sid}/circuit.txt": circuit}


BASE = {**_entry("baseline-a"), "verify/verify.py": "x = 1\n", "README.md": "# r\n"}


def _repo(tmp_path, base_files, change):
    """Build a repo with `base_files`, then apply `change`; return (root, base).

    `change` maps a path to its content, or to None to delete it. The base is
    returned as a commit SHA rather than a branch name, because both commits
    land on the same branch and a branch ref would point at the tip.
    """
    root = tmp_path / "repo"
    root.mkdir()

    def run(*a):
        return subprocess.run(["git", *a], cwd=root, check=True, capture_output=True, text=True)

    run("init", "-q", "-b", "work")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    for rel, content in base_files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    run("add", "-A")
    run("commit", "-q", "-m", "base")
    base = run("rev-parse", "HEAD").stdout.strip()
    for rel, content in change.items():
        p = root / rel
        if content is None:
            p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
    run("add", "-A")
    run("commit", "-q", "-m", "change", "--allow-empty")
    return str(root), base


def _check(tmp_path, change, base_files=BASE):
    root, base = _repo(tmp_path, base_files, change)
    return S.main(["--root", root, "--base", base])


# -- classification of paths -------------------------------------------------


def test_trusted_code_is_critical_and_not_submission_data():
    for f in (
        "verify/verify.py",
        "verify/check_submission_scope.py",
        "schemas/submission.schema.json",
        "site/build.py",
        ".github/workflows/pr-checks.yml",
        ".githooks/pre-commit",
        "suite/tasks/MANIFEST.json",
        "conftest.py",
        "pyproject.toml",
        "uv.lock",
    ):
        assert S.is_critical(f) and not S.is_submission(f), f
    assert S.classify(["submissions/x/circuit.txt", ".githooks/pre-commit"]) == (1, [".githooks/pre-commit"])


def test_submission_data_is_not_critical():
    for f in ("submissions/x/circuit.txt", "submissions/x/submission.json", "submissions/README.md"):
        assert S.is_submission(f) and not S.is_critical(f), f
    assert not S.is_critical("README.md") and not S.is_critical("tests/test_verifier.py")


def test_the_surface_is_submissions_only():
    inside = ["submissions/x/circuit.txt", "submissions/x/submission.json"]
    assert S.outside_surface(inside) == []
    scratch = ["README.md", "tests/test_x.py", "baselines/baselines.py", "calibration/notes.txt"]
    assert S.outside_surface(inside + scratch) == scratch


def test_only_the_two_files_of_a_well_named_directory_are_placed_right():
    good = ["submissions/x-1/circuit.txt", "submissions/x-1/submission.json"]
    assert S.misplaced(good) == []
    bad = [
        "submissions/README.md",
        "submissions/x-1/notes.md",
        "submissions/x-1/sub/circuit.txt",
        "submissions/X-1/circuit.txt",
        "submissions/x_1/circuit.txt",
        "submissions/-x/circuit.txt",
        "submissions/" + "a" * 129 + "/circuit.txt",
    ]
    assert S.misplaced(bad) == bad


def test_the_id_rule_matches_the_verifiers():
    import re

    src = open(S.__file__.replace("check_submission_scope.py", "verify.py"), encoding="utf-8").read()
    m = re.search(r'SUBMISSION_ID_RE = re\.compile\((r"[^"]+")\)', src)
    assert m and m.group(1) == 'r"' + S.SUBMISSION_ID_RE.pattern + '"'


# -- whole-PR behaviour --------------------------------------------------------


def test_one_new_submission_passes(tmp_path, capsys):
    assert _check(tmp_path, _entry("alice-h2-1")) == 0
    assert "submissions/alice-h2-1/" in capsys.readouterr().out


def test_a_code_pr_without_submissions_is_not_a_submission(tmp_path):
    assert _check(tmp_path, {"verify/verify.py": "x = 2\n", "README.md": "# s\n"}) == 0


def test_a_submission_with_trusted_code_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "verify/verify.py": "x = 2\n"}) == 1
    out = capsys.readouterr().out
    assert "trusted code" in out and "verify/verify.py" in out


def test_a_submission_with_suite_data_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "suite/tasks/t.json": "{}"}) == 1
    assert "suite/tasks/t.json" in capsys.readouterr().out


def test_a_deleted_entry_counts_as_submission_data(tmp_path):
    """The shape a deletion-blind check would allow: a rule change plus its own counterexamples."""
    change = {p: None for p in _entry("baseline-a")}
    change["verify/verify.py"] = "x = 2\n"
    root, base = _repo(tmp_path, BASE, change)
    assert "submissions/baseline-a/circuit.txt" in S.changed_files(base, root)
    assert S.main(["--root", root, "--base", base]) == 1


def test_the_trust_boundary_message_wins_over_the_surface_message(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "verify/verify.py": "x = 2\n", "README.md": "# s\n"}) == 1
    out = capsys.readouterr().out
    assert "trusted code" in out and "outside the submission surface" not in out


def test_scratch_riding_on_a_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "README.md": "# s\n", "notes/alice.md": "n\n"}) == 1
    out = capsys.readouterr().out
    assert "outside the submission surface" in out
    listed = out.split("Outside the surface:")[1]
    assert "README.md" in listed and "notes/alice.md" in listed
    assert "submissions/alice-h2-1" not in listed


def test_modifying_an_existing_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/baseline-a/circuit.txt": CIRCUIT + "H 0\n"}) == 1
    out = capsys.readouterr().out
    assert "a correction is a new submission" in out and "submissions/baseline-a/circuit.txt" in out


def test_deleting_an_existing_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {p: None for p in _entry("baseline-a")}) == 1
    assert "modifies or deletes an existing submission" in capsys.readouterr().out


def test_renaming_a_submission_is_refused(tmp_path):
    change = {p: None for p in _entry("baseline-a")}
    change.update(_entry("baseline-b"))
    assert _check(tmp_path, change) == 1


def test_a_correction_as_a_new_submission_passes(tmp_path):
    assert _check(tmp_path, _entry("baseline-a-v2", CIRCUIT + "H 0\n")) == 0


def test_adding_a_file_to_an_existing_submission_is_refused(tmp_path, capsys):
    base = {"submissions/half/submission.json": ENV}
    assert _check(tmp_path, {"submissions/half/circuit.txt": CIRCUIT}, base_files=base) == 1
    assert "already exists" in capsys.readouterr().out


def test_two_new_submissions_are_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), **_entry("alice-h2-2")}) == 1
    out = capsys.readouterr().out
    assert "more than one submission" in out
    assert "submissions/alice-h2-1/" in out and "submissions/alice-h2-2/" in out


def test_a_submission_missing_a_file_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/alice-h2-1/circuit.txt": CIRCUIT}) == 1
    assert "must hold exactly" in capsys.readouterr().out


def test_an_extra_file_in_the_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "submissions/alice-h2-1/README.md": "r\n"}) == 1
    assert "submissions/alice-h2-1/README.md" in capsys.readouterr().out


def test_a_nested_path_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/alice-h2-1/alice-h2-1/circuit.txt": CIRCUIT}) == 1
    assert "Misplaced paths:" in capsys.readouterr().out


def test_an_uppercase_id_is_refused(tmp_path, capsys):
    assert _check(tmp_path, _entry("Alice-H2")) == 1
    assert "submissions/Alice-H2/circuit.txt" in capsys.readouterr().out


def test_a_file_directly_under_submissions_is_refused(tmp_path):
    assert _check(tmp_path, {"submissions/circuit.txt": CIRCUIT}) == 1


def test_a_symlinked_circuit_is_refused(tmp_path, capsys):
    root, base = _repo(tmp_path, BASE, {"submissions/alice-h2-1/submission.json": ENV})
    link = tmp_path / "repo" / "submissions" / "alice-h2-1" / "circuit.txt"
    link.symlink_to("../baseline-a/circuit.txt")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "link"], cwd=root, check=True
    )
    assert S.main(["--root", root, "--base", base]) == 1
    assert "regular" in capsys.readouterr().out


def test_an_unknown_base_fails_closed(tmp_path, capsys):
    root, _ = _repo(tmp_path, BASE, _entry("alice-h2-1"))
    assert S.main(["--root", root, "--base", "no-such-ref"]) == 1
    assert "failing closed" in capsys.readouterr().out


# -- classify mode ---------------------------------------------------------------


def test_classify_submission_only_is_tier_0():
    assert S.classify(["submissions/x/circuit.txt"]) == (0, [])


def test_classify_verify_change_is_tier_1():
    assert S.classify(["verify/verify.py"]) == (1, ["verify/verify.py"])


def test_classify_mode_exit_0(tmp_path):
    root, base = _repo(tmp_path, BASE, _entry("alice-h2-1"))
    assert S.main(["--root", root, "--base", base, "--classify"]) == 0


def test_classify_mode_tier_1_exit_0(tmp_path, capsys):
    root, base = _repo(tmp_path, BASE, {**_entry("alice-h2-1"), "verify/verify.py": "x = 2\n"})
    assert S.main(["--root", root, "--base", base, "--classify"]) == 0
    assert "tier: 1" in capsys.readouterr().out


@pytest.mark.parametrize("rel", ["submissions/\u00e9.txt", "submissions/\u00e9/circuit.txt", 'submissions/a"b/circuit.txt'])
def test_paths_git_would_quote_are_seen_and_refused(tmp_path, capsys, rel):
    assert _check(tmp_path, {rel: CIRCUIT}) == 1
    assert "no submission changed" not in capsys.readouterr().out


def test_matching_note_alongside_submission_passes(tmp_path):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "notes/alice-h2-1.md": "How I synthesized it.\n"}) == 0


def test_mismatched_note_alongside_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-h2-1"), "notes/other-entry.md": "Wrong id.\n"}) == 1
    out = capsys.readouterr().out
    assert "outside the submission surface" in out and "notes/other-entry.md" in out


def test_modifying_existing_note_in_submission_pr_is_refused(tmp_path, capsys):
    base = {**BASE, "notes/alice-h2-1.md": "old\n"}
    assert _check(tmp_path, {**_entry("alice-h2-1"), "notes/alice-h2-1.md": "new\n"}, base_files=base) == 1
    assert "modifies or deletes notes/alice-h2-1.md" in capsys.readouterr().out


def test_executable_note_alongside_submission_is_refused(tmp_path, capsys):
    root, base = _repo(tmp_path, BASE, _entry("alice-h2-1"))
    note = tmp_path / "repo" / "notes" / "alice-h2-1.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("hi\n")
    note.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "exec note"], cwd=root, check=True
    )
    assert S.main(["--root", root, "--base", base]) == 1
    assert "100644" in capsys.readouterr().out

