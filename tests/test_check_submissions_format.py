# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/test_check_codes_format.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: code-JSON compact-row cases replaced by the exact submission.json form; slug checks dropped; circuit.txt line-ending, --fix and baseline-writer cases added
"""Tests for verify/check_submissions_format.py, ported from qldpc-challenge verify/test_check_codes_format.py."""

import glob
import json
import os
import subprocess

import pytest

import check_submissions_format as csf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DOC = {
    "schema_version": "0.1.0",
    "submission_id": "fixture",
    "authors": ["@test"],
    "method": {"name": "Trotter — gridsynth", "tags": ["trotter-product"]},
    "recipe": {"steps": 5, "rotation_precision": 3.6e-05},
}
CIRCUIT = b"synthesis-circuit 1\ntask t\nqubits 1\nH 0\n"


def test_canonical_text_passes_and_keeps_utf8():
    canon = csf.canonical(DOC)
    assert canon.endswith("}\n") and not canon.endswith("\n\n")
    assert "—" in canon
    assert json.loads(canon) == DOC
    assert csf.check_text(canon) is None


@pytest.mark.parametrize(
    "text, why",
    [
        (json.dumps(DOC, ensure_ascii=False), "written on one line"),
        (json.dumps(DOC, ensure_ascii=False) + "\n", "written on one line"),
        (json.dumps(DOC, indent=2, ensure_ascii=False) + "\n", "indent 2"),
        (json.dumps(DOC, indent=4, ensure_ascii=False) + "\n", "indent 4"),
        (json.dumps(DOC, indent=1, ensure_ascii=False), "no trailing newline"),
        (json.dumps(DOC, indent=1, ensure_ascii=False) + "\n\n", "whitespace differs"),
        (json.dumps(DOC, indent=1) + "\n", "non-ASCII characters escaped"),
        (csf.canonical(DOC).replace("\n", "\r\n"), "CRLF line endings"),
        (csf.canonical(DOC).replace('"steps": 5', '"steps":  5'), "whitespace differs"),
        (csf.canonical(DOC).replace("\n ", "\n\t"), "whitespace differs"),
        ("{not json", "not valid JSON"),
    ],
)
def test_non_canonical_text_is_named(text, why):
    assert why in csf.check_text(text)


@pytest.mark.parametrize(
    "data, why",
    [
        (CIRCUIT, None),
        (CIRCUIT[:-1], "no trailing newline"),
        (CIRCUIT.replace(b"\n", b"\r\n"), "CRLF or CR line endings"),
        (CIRCUIT.replace(b"\n", b"\r"), "CRLF or CR line endings"),
    ],
)
def test_circuit_line_endings(data, why):
    got = csf.check_circuit_bytes(data)
    assert got is None if why is None else why in got


def test_every_baseline_is_canonical():
    paths = sorted(glob.glob(os.path.join(ROOT, "submissions", "*", "submission.json")))
    assert paths
    for p in paths:
        assert csf.check_file(p) is None, p
        assert csf.check_file(os.path.join(os.path.dirname(p), "circuit.txt")) is None, p


def test_the_baseline_writer_emits_canonical_form(tmp_path):
    """baselines.write_submission writes the envelope exactly as canonical() does."""
    import inspect

    import baselines

    src = inspect.getsource(baselines.write_submission)
    assert "json.dumps(env, indent=1, ensure_ascii=False) + " in src


def test_fix_rewrites_in_place(tmp_path):
    p = tmp_path / "submissions" / "x" / "submission.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(DOC))
    assert csf.check_file(str(p)) == "written on one line"
    csf.fix_file(str(p))
    assert p.read_text(encoding="utf-8") == csf.canonical(DOC)
    assert csf.check_file(str(p)) is None


def test_cli_names_the_file_and_the_fix(tmp_path, capsys):
    (tmp_path / "submissions" / "x").mkdir(parents=True)
    rel = "submissions/x/submission.json"
    (tmp_path / rel).write_text(json.dumps(DOC, indent=2) + "\n")
    rc = csf.main(["--root", str(tmp_path), "--files", rel])
    out = capsys.readouterr().out
    assert rc == 1 and f"{rel}: indent 2" in out and f"--fix --files {rel}" in out
    assert csf.main(["--root", str(tmp_path), "--fix", "--files", rel]) == 0
    assert csf.main(["--root", str(tmp_path), "--files", rel]) == 0


def test_fix_never_rewrites_a_circuit(tmp_path, capsys):
    (tmp_path / "submissions" / "x").mkdir(parents=True)
    rel = "submissions/x/circuit.txt"
    (tmp_path / rel).write_bytes(CIRCUIT.replace(b"\n", b"\r\n"))
    assert csf.main(["--root", str(tmp_path), "--fix", "--files", rel]) == 1
    out = capsys.readouterr().out
    assert f"{rel}: CRLF or CR line endings" in out
    assert "--fix --files" not in out and "--fix does not rewrite a circuit" in out
    assert (tmp_path / rel).read_bytes() == CIRCUIT.replace(b"\n", b"\r\n")


def test_only_changed_submission_files_are_diffed(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (tmp_path / "submissions" / "old").mkdir(parents=True)
    (tmp_path / "submissions" / "old" / "submission.json").write_text(json.dumps(DOC))  # already on the board
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
    (tmp_path / "submissions" / "x").mkdir()
    (tmp_path / "submissions" / "x" / "submission.json").write_text(json.dumps(DOC))
    (tmp_path / "submissions" / "x" / "circuit.txt").write_bytes(CIRCUIT)
    (tmp_path / "submissions" / "x" / "notes.md").write_text("x\n")
    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "suite.json").write_text(json.dumps(DOC))
    git("checkout", "-q", "-b", "pr")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "add")
    assert csf.changed_submissions("main", str(tmp_path)) == [
        "submissions/x/circuit.txt",
        "submissions/x/submission.json",
    ]
    assert csf.main(["--root", str(tmp_path), "--base", "main"]) == 1
    csf.fix_file(str(tmp_path / "submissions" / "x" / "submission.json"))
    assert csf.main(["--root", str(tmp_path), "--base", "main"]) == 0


def test_a_failed_diff_fails_closed(tmp_path):
    assert csf.changed_submissions("nonexistent-base", str(tmp_path)) is None
    assert csf.main(["--root", str(tmp_path), "--base", "nonexistent-base"]) == 1
