# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/test_check_authorship.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: fixtures are submissions/<id>/ directories; code-specific binding cases dropped; pytest cases instead of a main() harness
"""Tests for check_authorship.py.

Builds a throwaway git repo whose base commit holds one existing entry by
@alice, then adds submission directories on a branch and checks which ones bind
to the PR author. The check does no circuit verification, so the fixtures are
synthetic envelopes without a circuit.
"""

import copy
import json
import os
import subprocess

import pytest

import check_authorship

ENVELOPE = {
    "schema_version": "0.1.0",
    "challenge_id": "ft.block-synthesis",
    "challenge_version": "0.1.0-draft",
    "track_id": "molecular-evolution",
    "task_ids": ["molecular-evolution.h2-4q-uncontrolled-t1-eps1e-3@0.1.0-draft"],
    "submission_id": "bob-h2",
    "authors": ["@bob"],
    "method": {"name": "synthetic test entry"},
    "artifact": {"kind": "synthesis-circuit", "path": "circuit.txt", "sha256": "0" * 64},
    "provenance": {"source_repository": "https://example.org/bob/repo", "source_revision": "0" * 40},
}
MAINTAINERS = "mathysrennela,vprusso,farlab"


def git(td, *args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=td, check=True,
                   capture_output=True)


def write_file(td, rel, content):
    path = os.path.join(td, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)


def write_submission(td, sub_id, doc):
    write_file(td, f"submissions/{sub_id}/submission.json", json.dumps(doc, indent=1))
    write_file(td, f"submissions/{sub_id}/circuit.txt", "synthesis-circuit 1\n")


def envelope(**changes):
    doc = copy.deepcopy(ENVELOPE)
    for key, value in changes.items():
        if key.startswith("prov_"):
            doc["provenance"][key[5:]] = value
        else:
            doc[key] = value
    return doc


@pytest.fixture
def repo(tmp_path):
    """A repo on branch 'change' off 'main', where main holds @alice's entry."""
    td = str(tmp_path)
    git(td, "init", "-q", "-b", "main")
    write_submission(td, "alice-h2", envelope(submission_id="alice-h2", authors=["@alice"]))
    git(td, "add", "-A")
    git(td, "commit", "-q", "-m", "base")
    git(td, "checkout", "-q", "-b", "change")
    return td


def run(td, author="bob", *extra):
    git(td, "add", "-A")
    git(td, "commit", "-q", "--allow-empty", "-m", "change")
    return check_authorship.main(["--author", author, "--root", td, "--base", "main", *extra])


CASES = [
    # (name, envelope changes, author, extra args, expect_ok)
    ("PR author listed binds", {}, "bob", (), True),
    ("PR author among co-authors binds", {"authors": ["@carol", "@bob"]}, "bob", (), True),
    ("handle match is case-insensitive", {"authors": ["@Bob"]}, "BOB", (), True),
    ("--author given with @ binds", {}, "@bob", (), True),
    ("PR author not listed rejected", {"authors": ["@alice"]}, "bob", (), False),
    ("handle without @ rejected, not a baseline", {"authors": ["bob"]}, "bob", (), False),
    ("handle with a space rejected", {"authors": ["@bob smith"]}, "bob", (), False),
    ("handle with invalid characters rejected", {"authors": ["@bob_smith"]}, "bob", (), False),
    ("handle with trailing hyphen rejected", {"authors": ["@bob-"]}, "bob", (), False),
    ("handle with surrounding space rejected", {"authors": [" @bob"]}, "bob", (), False),
    ("one malformed co-author rejects the entry", {"authors": ["@bob", "carol"]}, "bob", (), False),
    ("empty authors rejected", {"authors": []}, "bob", (), False),
    ("authors not an array rejected", {"authors": "@bob"}, "bob", (), False),
    ("non-string author rejected", {"authors": ["@bob", 7]}, "bob", (), False),
    ("model name as author rejected", {"authors": ["@bob", "Claude Opus 5.5"]}, "bob", (), False),
    ("tool name as author rejected", {"authors": ["@bob", "Claude Code"]}, "bob", (), False),
    ("model-named handle as author rejected", {"authors": ["@bob", "@GPT-6"]}, "bob", (), False),
    ("canonical agent_model accepted",
     {"prov_agent_model": "Claude Opus 5.5", "prov_agent_harness": "Claude Code"}, "bob", (), True),
    ("ensemble agent_model accepted", {"prov_agent_model": "Claude Opus 5.5, GPT-6"}, "bob", (), True),
    ("non-canonical agent_model rejected", {"prov_agent_model": "Mimo-V2.6-Flash"}, "bob", (), False),
    ("unversioned agent_model rejected", {"prov_agent_model": "Claude"}, "bob", (), False),
    ("harness suffix in agent_model rejected", {"prov_agent_model": "Claude Opus 5.5 (Claude Code)"}, "bob", (), False),
    ("non-string agent_model rejected", {"prov_agent_model": ["Claude Opus 5.5"]}, "bob", (), False),
    ("empty agent_harness rejected", {"prov_agent_harness": ""}, "bob", (), False),
    ("qldpc-style provenance.model rejected", {"prov_model": "Claude Opus 5.5"}, "bob", (), False),
    ("baseline flag by a non-maintainer rejected", {"baseline": True}, "bob", ("--maintainers", MAINTAINERS), False),
    ("baseline flag with no allow-list rejected", {"baseline": True}, "bob", (), False),
    ("baseline flag by a maintainer binds",
     {"baseline": True, "authors": ["@vprusso"]}, "vprusso", ("--maintainers", MAINTAINERS), True),
    ("maintainer allow-list is case-insensitive",
     {"baseline": True, "authors": ["@FarLab"]}, "farlab", ("--maintainers", "MathysRennela,@FarLab"), True),
    ("a maintainer's baseline must still list them",
     {"baseline": True, "authors": ["@alice"]}, "vprusso", ("--maintainers", MAINTAINERS), False),
    ("baseline false is an ordinary submission", {"baseline": False}, "bob", (), True),
    ("non-boolean baseline rejected", {"baseline": "true"}, "bob", ("--maintainers", "bob"), False),
]


@pytest.mark.parametrize("name,changes,author,extra,expect_ok", CASES, ids=[c[0] for c in CASES])
def test_added_submission(repo, name, changes, author, extra, expect_ok):
    write_submission(repo, "bob-h2", envelope(**changes))
    assert (run(repo, author, *extra) == 0) == expect_ok


def test_existing_entries_are_left_alone(repo):
    # Rewriting @alice's existing entry is not this check's business.
    write_submission(repo, "alice-h2", envelope(submission_id="alice-h2", authors=["@mallory", "bob"]))
    assert run(repo, "bob") == 0


def test_only_added_directories_are_checked(repo, capsys):
    write_submission(repo, "alice-h2", envelope(submission_id="alice-h2", authors=["bad handle"]))
    write_submission(repo, "bob-h2", envelope())
    assert run(repo, "bob") == 0
    out = capsys.readouterr().out
    assert "ok    submissions/bob-h2" in out and "skip  submissions/alice-h2" in out


def test_each_added_directory_is_checked(repo):
    write_submission(repo, "bob-h2", envelope())
    write_submission(repo, "carol-h2", envelope(submission_id="carol-h2", authors=["@carol"]))
    assert run(repo, "bob") == 1


def test_moved_entry_counts_as_added(repo):
    git(repo, "mv", "submissions/alice-h2", "submissions/alice-h2-v2")
    assert run(repo, "bob") == 1
    assert check_authorship.main(["--author", "alice", "--root", repo, "--base", "main"]) == 0


def test_added_directory_without_envelope_rejected(repo):
    write_file(repo, "submissions/bob-h2/circuit.txt", "synthesis-circuit 1\n")
    assert run(repo, "bob") == 1


def test_malformed_envelope_rejected(repo):
    write_file(repo, "submissions/bob-h2/submission.json", '{"authors": ["@bob"],')
    assert run(repo, "bob") == 1


def test_duplicate_keys_rejected(repo):
    write_file(repo, "submissions/bob-h2/submission.json", '{"authors": ["@alice"], "authors": ["@bob"]}')
    assert run(repo, "bob") == 1


def test_non_object_envelope_rejected(repo):
    write_file(repo, "submissions/bob-h2/submission.json", '["@bob"]')
    assert run(repo, "bob") == 1


def test_symlinked_envelope_rejected(repo):
    write_file(repo, "elsewhere.json", json.dumps(envelope()))
    os.makedirs(os.path.join(repo, "submissions", "bob-h2"))
    os.symlink("../../elsewhere.json", os.path.join(repo, "submissions", "bob-h2", "submission.json"))
    assert run(repo, "bob") == 1


def test_no_added_submissions_passes(repo):
    write_file(repo, "README.md", "docs only\n")
    assert run(repo, "bob") == 0


def test_bad_base_fails_closed(repo):
    write_submission(repo, "bob-h2", envelope())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    assert check_authorship.main(["--author", "bob", "--root", repo, "--base", "no-such-ref"]) == 1


def test_base_without_submissions_dir(tmp_path):
    td = str(tmp_path)
    git(td, "init", "-q", "-b", "main")
    write_file(td, "README.md", "start\n")
    git(td, "add", "-A")
    git(td, "commit", "-q", "-m", "base")
    git(td, "checkout", "-q", "-b", "change")
    write_submission(td, "bob-h2", envelope())
    assert run(td, "bob") == 0
    assert check_authorship.main(["--author", "carol", "--root", td, "--base", "main"]) == 1


def test_missing_or_malformed_author_is_a_usage_error(repo):
    assert check_authorship.main(["--root", repo, "--base", "main"]) == 2
    assert check_authorship.main(["--author", "bob smith", "--root", repo, "--base", "main"]) == 2
    assert check_authorship.main(["--author", "bob", "--maintainers", "a b", "--root", repo]) == 2


def test_explicit_paths_skip_the_diff(tmp_path):
    write_submission(str(tmp_path), "bob-h2", envelope())
    sub = tmp_path / "submissions" / "bob-h2"
    assert check_authorship.main(["--author", "bob", str(sub)]) == 0
    assert check_authorship.main(["--author", "bob", str(sub / "submission.json")]) == 0
    assert check_authorship.main(["--author", "carol", str(sub)]) == 1


def test_committed_baselines_bind_to_a_maintainer():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    subs = os.path.join(root, "submissions")
    dirs = sorted(os.path.join(subs, d) for d in os.listdir(subs) if os.path.isdir(os.path.join(subs, d)))
    assert dirs
    assert check_authorship.main(["--author", "mathysrennela", "--maintainers", MAINTAINERS, *dirs]) == 0
    assert check_authorship.main(["--author", "mathysrennela", *dirs]) == 1


def test_followup_note_by_entry_author_binds(repo):
    write_file(repo, "notes/alice-h2.md", "Write-up for alice-h2.\n")
    assert run(repo, "alice") == 0


def test_followup_note_by_non_author_is_rejected(repo, capsys):
    write_file(repo, "notes/alice-h2.md", "Not my entry.\n")
    assert run(repo, "bob") == 1
    assert "alice-h2" in capsys.readouterr().out


def test_followup_note_for_missing_submission_is_rejected(repo, capsys):
    write_file(repo, "notes/no-such-entry.md", "Orphan note.\n")
    assert run(repo, "alice") == 1
    assert "no matching submission" in capsys.readouterr().out



def _base_with_note(repo, text="Alice's write-up.\n"):
    """Put notes/alice-h2.md on main, then return to the change branch."""
    git(repo, "checkout", "-q", "main")
    write_file(repo, "notes/alice-h2.md", text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "note on main")
    git(repo, "checkout", "-q", "-B", "change", "main")


def test_note_deletion_by_non_author_is_refused(repo, capsys):
    _base_with_note(repo)
    os.remove(os.path.join(repo, "notes/alice-h2.md"))
    assert run(repo, "bob") == 1
    out = capsys.readouterr().out
    assert "notes/alice-h2.md" in out and "not @bob" in out


def test_note_deletion_by_its_author_binds(repo):
    _base_with_note(repo)
    os.remove(os.path.join(repo, "notes/alice-h2.md"))
    assert run(repo, "alice") == 0


def test_note_modification_by_non_author_is_refused(repo, capsys):
    _base_with_note(repo)
    write_file(repo, "notes/alice-h2.md", "Rewritten by someone else.\n")
    assert run(repo, "bob") == 1
    assert "not @bob" in capsys.readouterr().out


def test_note_type_change_by_non_author_is_refused(repo, capsys):
    _base_with_note(repo)
    path = os.path.join(repo, "notes/alice-h2.md")
    os.remove(path)
    os.symlink("../submissions/alice-h2/submission.json", path)
    assert run(repo, "bob") == 1
    assert "not @bob" in capsys.readouterr().out


def test_note_rename_away_from_another_entry_is_refused(repo, capsys):
    _base_with_note(repo)
    write_submission(repo, "bob-h2", envelope(submission_id="bob-h2", authors=["@bob"]))
    git(repo, "mv", "notes/alice-h2.md", "notes/bob-h2.md")
    assert run(repo, "bob") == 1
    out = capsys.readouterr().out
    assert "notes/alice-h2.md" in out and "not @bob" in out


@pytest.mark.parametrize("rel", ["notes/README.md", "notes/a/b.md", "notes/X.md", "notes/alice-h2.txt"])
def test_other_paths_under_notes_are_refused(repo, capsys, rel):
    write_file(repo, rel, "x\n")
    assert run(repo, "alice") == 1
    out = capsys.readouterr().out
    assert rel in out and "notes/ holds only notes/<id>.md" in out
