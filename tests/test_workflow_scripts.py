"""The diagnosis commenter, the tree sweep and the drift check."""

import pathlib

import check_submission_tree as T
import check_upstream_drift as D
import pr_diagnosis_comment as P


def test_diagnosis_quotes_only_the_summary_and_neutralises_it():
    log = ("checks\tstep\t2026-12-19T10:00:00.1Z ::error::@someone said <script>x</script> [a](http://e)\n"
           "checks\tstep\t2026-12-19T10:00:00.2Z noise that is not a check line\n"
           "checks\tstep\t2026-12-19T10:00:00.3Z   duplicates           FAILED (exit 1)\n")
    lines = P.summary(log)
    assert len(lines) == 2
    assert "@​someone" in lines[0] and "<script>" not in lines[0] and "](" not in lines[0]
    body = P.render(lines, "a" * 40, "https://example.org/run")
    assert P.MARKER in body and "duplicates" in body
    assert "resolved" in P.render([], "b" * 40, "", resolved=True)


def test_tree_sweep_finds_strays(tmp_path):
    s = tmp_path / "submissions"
    (s / "good").mkdir(parents=True)
    (s / "good" / "circuit.txt").write_text("x")
    (s / "good" / "submission.json").write_text("{}")
    assert T.problems(tmp_path) == []
    (s / "bad").mkdir()
    (s / "bad" / "circuit.txt").write_text("x")
    (s / "bad" / "notes.md").write_text("x")
    (s / "loose.txt").write_text("x")
    found = T.problems(tmp_path)
    assert any("bad" in f and "unexpected" in f and "missing" in f for f in found)
    assert any("loose.txt" in f for f in found)


def test_drift_check_finds_headers_and_reports_changes(tmp_path, monkeypatch):
    f = tmp_path / "verify" / "copied.py"
    f.parent.mkdir()
    f.write_text("# Provenance: copied from unitaryfoundation/qldpc-challenge\n#   path: verify/x.py\n"
                 "#   commit: " + "1" * 40 + "\n#   adapted: nothing\n")
    assert [c[0] for c in D.copied_files(tmp_path)] == ["verify/copied.py"]
    monkeypatch.setattr(D, "fetch", lambda repo, ref, path: b"old" if ref != "HEAD" else b"new")
    assert D.main(["--root", str(tmp_path)]) == 1
    monkeypatch.setattr(D, "fetch", lambda repo, ref, path: b"same")
    assert D.main(["--root", str(tmp_path)]) == 0


def test_every_copied_file_in_this_tree_has_a_parsable_header():
    root = pathlib.Path(__file__).resolve().parent.parent
    found = {c[0] for c in D.copied_files(root)}
    for p in root.rglob("*.py"):
        if ".venv" in p.parts:
            continue
        if p.read_text(errors="replace").startswith("# Provenance: copied from"):
            assert p.relative_to(root).as_posix() in found, p
