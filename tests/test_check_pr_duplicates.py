# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/test_check_pr_duplicates.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: SHA-256 fingerprints of circuit.txt instead of code identities; base-branch, same-path and real-fetch tests added
"""The duplicate check: one circuit, one submission, across the board and the open PRs.

GitHub is faked here except in the last test, which fetches PR heads from a
local "origin" that serves refs/pull/<n>/head the way GitHub does.
"""

import os
import subprocess

import check_pr_duplicates as D
import pytest

A = b"synthesis-circuit 1\ntask t\nqubits 1\nH 0\n"
B = b"synthesis-circuit 1\ntask t\nqubits 1\nT 0\n"
C = b"synthesis-circuit 1\ntask t\nqubits 1\nS 0\n"
FP = {k: D.fingerprint(v) for k, v in {"A": A, "B": B, "C": C}.items()}


def test_the_fingerprint_is_the_sha256_of_the_bytes():
    import hashlib

    assert FP["A"] == hashlib.sha256(A).hexdigest()
    assert FP["A"] != FP["B"]
    # the grammar forbids other spellings, so any byte change is another circuit here
    assert D.fingerprint(A.replace(b"\n", b"\r\n")) != FP["A"]


def test_only_submission_circuits_count():
    assert D.is_circuit("submissions/alice-h2-1/circuit.txt")
    for p in (
        "submissions/alice-h2-1/submission.json",
        "submissions/circuit.txt",
        "submissions/a/b/circuit.txt",
        "submissions/Alice/circuit.txt",
        "verify/circuit.txt",
    ):
        assert not D.is_circuit(p), p


def test_collisions_pair_identical_circuits_including_the_same_path():
    mine = {"submissions/x/circuit.txt": FP["A"]}
    found = D.collisions(
        mine,
        [
            (10, "submissions/y/circuit.txt", FP["A"]),
            (11, "submissions/x/circuit.txt", FP["A"]),
            (12, "submissions/z/circuit.txt", FP["B"]),
        ],
    )
    assert [(c["number"], c["other_path"]) for c in found] == [
        (10, "submissions/y/circuit.txt"),
        (11, "submissions/x/circuit.txt"),
    ]


def test_base_collisions_skip_the_prs_own_path():
    mine = {"submissions/x/circuit.txt": FP["A"]}
    assert D.base_collisions(mine, {FP["A"]: ["submissions/x/circuit.txt"]}) == []
    assert D.base_collisions(mine, {FP["A"]: ["submissions/b/circuit.txt"]}) == [
        ("submissions/x/circuit.txt", "submissions/b/circuit.txt")
    ]


def test_the_later_filing_is_refused_and_the_earlier_warned():
    found = [{"path": "submissions/x/circuit.txt", "number": 10, "other_path": "submissions/y/circuit.txt"}]
    code, lines = D.verdict(found, 20, {10: {"author": "a"}})
    assert code == 1 and lines[0].startswith("::error::") and "#10" in lines[0]
    found[0]["number"] = 30
    code, lines = D.verdict(found, 20, {30: {"author": "a"}})
    assert code == 0 and lines[0].startswith("::warning::") and "#30" in lines[0]
    assert D.verdict([], 20, {}) == (0, [])


def test_a_circuit_on_the_board_is_always_refused():
    code, lines = D.verdict([], 20, {}, [("submissions/x/circuit.txt", "submissions/b/circuit.txt")])
    assert code == 1 and lines[0].startswith("::error::") and "already on the board" in lines[0]


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True
    ).stdout


def _write(root, rel, data):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


@pytest.fixture
def repo(tmp_path):
    """Build a repo whose main holds baseline B and whose pr branch adds circuit A."""
    root = str(tmp_path / "repo")
    os.makedirs(root)
    _write(root, "submissions/baseline-b/circuit.txt", B)
    _write(root, "submissions/baseline-b/submission.json", b"{}\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "pr")
    _write(root, "submissions/alice-1/circuit.txt", A)
    _write(root, "submissions/alice-1/submission.json", b"{}\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "pr")
    return root


def _fake_github(monkeypatch, prs, circuits):
    """Stand in for gh and the pull-ref fetch.

    `prs` maps PR number to {author, title}; `circuits` maps PR number to
    {circuit path: bytes}. Returns the numbers fetched and dropped.
    """
    calls = {"fetched": [], "dropped": []}
    monkeypatch.setattr(D, "open_prs", lambda repo, exclude: {n: p for n, p in prs.items() if n != exclude})
    monkeypatch.setattr(D, "pr_circuits", lambda repo, n: sorted(circuits.get(n, {})))
    monkeypatch.setattr(D, "fetch_heads", lambda root, ns, repo=None: calls["fetched"].extend(ns))
    monkeypatch.setattr(D, "drop_heads", lambda root, ns: calls["dropped"].extend(ns))
    monkeypatch.setattr(D, "pr_circuit", lambda root, n, path: circuits[n][path])
    return calls


_ARGS = ["--base", "main", "--repo", "o/r", "--pr-number", "20"]


def test_main_refuses_the_later_pr(repo, monkeypatch, capsys):
    calls = _fake_github(
        monkeypatch,
        {10: {"author": "a", "title": "t"}, 30: {"author": "b", "title": "t"}},
        {10: {"submissions/bob-1/circuit.txt": A}, 30: {"submissions/carol-1/circuit.txt": C}},
    )
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "::error::submissions/alice-1/circuit.txt" in out and "#10" in out, out
    assert calls["fetched"] == [10, 30] and calls["dropped"] == [10, 30]


def test_main_warns_when_this_pr_is_the_earlier_filing(repo, monkeypatch, capsys):
    _fake_github(monkeypatch, {30: {"author": "b", "title": "t"}}, {30: {"submissions/bob-1/circuit.txt": A}})
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 0 and "::warning::submissions/alice-1/circuit.txt" in out and "#30" in out, out


def test_main_passes_when_no_open_pr_carries_the_circuit(repo, monkeypatch, capsys):
    _fake_github(
        monkeypatch,
        {30: {"author": "b", "title": "t"}, 31: {"author": "c", "title": "t"}},
        {30: {"submissions/carol-1/circuit.txt": C}},
    )
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 0 and "no circuit of this PR matches" in out, out


def test_main_refuses_a_copy_of_a_circuit_on_the_base_branch(repo, monkeypatch, capsys):
    _write(repo, "submissions/alice-1/circuit.txt", B)
    _git(repo, "commit", "-q", "-am", "copy the baseline")
    _fake_github(monkeypatch, {}, {})
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "submissions/baseline-b/circuit.txt" in out and "already on the board" in out, out


def test_main_compares_with_the_base_tip_not_the_merge_base(repo, monkeypatch, capsys):
    """A copy merged to main after this PR branched is still caught."""
    _git(repo, "checkout", "-q", "main")
    _write(repo, "submissions/bob-1/circuit.txt", A)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "bob lands first")
    _git(repo, "checkout", "-q", "pr")
    _fake_github(monkeypatch, {}, {})
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "submissions/bob-1/circuit.txt" in out, out


def test_main_fails_closed_when_github_is_unreachable(repo, monkeypatch, capsys):
    def boom(repo, exclude):
        raise subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 503")

    monkeypatch.setattr(D, "open_prs", boom)
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "did not run" in out and "HTTP 503" in out, out

    _write(repo, "submissions/alice-1/circuit.txt", B)
    _git(repo, "commit", "-q", "-am", "copy the baseline")
    assert D.main(["--root", repo, *_ARGS]) == 1


def test_main_fails_closed_when_the_open_pr_heads_cannot_be_fetched(repo, monkeypatch, capsys):
    _fake_github(monkeypatch, {10: {"author": "a", "title": "t"}}, {10: {"submissions/a-1/circuit.txt": B}})

    def fail(root, ns, repo=None):
        raise subprocess.CalledProcessError(1, ["git"], stderr="fetch refused")

    monkeypatch.setattr(D, "fetch_heads", fail)
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "failing closed" in out and "fetch refused" in out, out


def test_main_fails_closed_when_an_open_prs_circuit_cannot_be_read(repo, monkeypatch, capsys):
    _fake_github(monkeypatch, {10: {"author": "a", "title": "t"}}, {10: {"submissions/a-1/circuit.txt": B}})

    def unreadable(root, n, path):
        raise OSError("gone")

    monkeypatch.setattr(D, "pr_circuit", unreadable)
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "failing closed" in out, out


def test_main_fails_closed_when_a_prs_files_cannot_be_listed(repo, monkeypatch, capsys):
    _fake_github(monkeypatch, {10: {"author": "a", "title": "t"}}, {})

    def fail(repo, n):
        raise subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 404")

    monkeypatch.setattr(D, "pr_circuits", fail)
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "could not list the files of #10" in out, out


def test_main_has_nothing_to_compare_without_a_changed_circuit(repo, monkeypatch, capsys):
    monkeypatch.setattr(D, "open_prs", lambda repo, exclude: pytest.fail("gh must not be called"))
    rc = D.main(["--root", repo, "--base", "HEAD", "--repo", "o/r", "--pr-number", "20"])
    assert rc == 0 and "nothing to compare" in capsys.readouterr().out


def test_main_fails_closed_on_an_unknown_base(repo, capsys):
    assert D.main(["--root", repo, "--base", "no-such-ref", "--repo", "o/r", "--pr-number", "20"]) == 1
    assert "failing closed" in capsys.readouterr().out


def test_main_needs_a_repository(repo, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert D.main(["--root", repo, "--base", "main", "--pr-number", "20"]) == 2


def test_local_preflight_pr_number_zero_refuses_any_open_pr_duplicate(repo, monkeypatch, capsys):
    _fake_github(monkeypatch, {1: {"author": "a", "title": "t"}}, {1: {"submissions/bob-1/circuit.txt": A}})
    rc = D.main(["--root", repo, "--base", "main", "--repo", "o/r", "--pr-number", "0"])
    out = capsys.readouterr().out
    assert rc == 1 and "::error::submissions/alice-1/circuit.txt" in out and "#1" in out, out


def test_fetch_remote_handles_forks_and_upstream(repo):
    _git(repo, "remote", "add", "origin", "https://github.com/someone/synthesis-challenge.git")
    assert D.fetch_remote(repo, "unitaryfoundation/synthesis-challenge") == (
        "https://github.com/unitaryfoundation/synthesis-challenge.git"
    )
    _git(repo, "remote", "add", "upstream", "git@github.com:unitaryfoundation/synthesis-challenge.git")
    assert D.fetch_remote(repo, "unitaryfoundation/synthesis-challenge") == "upstream"


def test_fetch_and_read_real_pull_refs(repo, tmp_path, monkeypatch, capsys):
    """The git plumbing end to end: an origin serving refs/pull/<n>/head, gh faked."""
    origin = str(tmp_path / "origin")
    _git(str(tmp_path), "clone", "-q", "--bare", repo, origin)
    other = str(tmp_path / "other")
    _git(str(tmp_path), "clone", "-q", origin, other)
    _git(other, "checkout", "-q", "-b", "bob", "origin/main")
    _write(other, "submissions/bob-1/circuit.txt", A)
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "bob")
    _git(other, "push", "-q", "origin", "HEAD:refs/pull/10/head")
    _git(repo, "remote", "add", "origin", origin)

    monkeypatch.setattr(D, "open_prs", lambda repo, exclude: {10: {"author": "bob", "title": "t"}})
    monkeypatch.setattr(D, "pr_circuits", lambda repo, n: ["submissions/bob-1/circuit.txt"])
    rc = D.main(["--root", repo, *_ARGS])
    out = capsys.readouterr().out
    assert rc == 1 and "#10 by bob" in out, out
    refs = _git(repo, "for-each-ref", "refs/pr-dup/").decode()
    assert refs == "", "fetched heads are removed again"
