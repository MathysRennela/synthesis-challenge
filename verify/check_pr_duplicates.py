# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/check_pr_duplicates.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: the identity is the SHA-256 of circuit.txt, compared with the base branch as well as open PRs; code identities, WL signatures and the (n, k) filter dropped
"""Refuse a submission whose circuit is already on the board or in another open PR.

The circuit grammar is strict (ASCII, LF line endings, one space between
fields, no blank lines or comments), so each circuit has exactly one valid
spelling and the SHA-256 of circuit.txt's bytes is its fingerprint. Two
submissions with the same fingerprint are one circuit filed twice.

This runs on a submission PR and compares the fingerprint of every
submissions/<id>/circuit.txt the PR adds or changes with:

- every circuit on the base branch. A match is always refused: the circuit
  is already on the board.
- every circuit another open PR adds or changes. The later PR, the higher
  number, is the one refused, so exactly one of the pair can merge and the
  other waits until the first has landed or been withdrawn; the earlier PR
  gets a warning naming the later one.

Two PRs checked in the same window both see each other as open, and the one
merged first then sits on the base branch, so the second is refused on its
next run either way.

Needs `gh` (the GitHub CLI, on every hosted runner) with a token that can
read the repository's pull requests, and a checkout whose `origin` serves
refs/pull/<n>/head (the base repository holds every PR's head commits, forks
included). Everything it does on GitHub is read-only. A listing that fails is
refused: the check fails closed, and is rerun once GitHub answers, rather than
pass a PR whose comparison against the open PRs did not run. Post-merge
duplicate circuits on main are swept by verify/check_submission_tree.py in
hygiene.yml.

Stdlib only: it runs with plain python3 before any environment is installed.

Usage:
  python3 verify/check_pr_duplicates.py --root PATH --base origin/main --repo OWNER/NAME --pr-number N

Exit codes: 0 no duplicate (warnings may be printed), 1 a duplicate this PR
must not merge with, or git failed on this PR's own diff; 2 no repository
given.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

CIRCUIT_FILE = "circuit.txt"
# Copied from verify.SUBMISSION_ID_RE rather than imported: verify.py needs
# numpy and scipy, and this check must run before they are installed.
_CIRCUIT_PATH = re.compile(r"submissions/[a-z0-9][a-z0-9-]{0,127}/" + re.escape(CIRCUIT_FILE))

# Where the other PRs' heads are fetched to; removed again before exit.
_REF_PREFIX = "refs/pr-dup/"


def _run(cmd, cwd=None, data=None):
    """Return the stdout of `cmd` as bytes, raising CalledProcessError with its stderr on failure."""
    try:
        return subprocess.run(cmd, cwd=cwd, input=data, check=True, capture_output=True).stdout
    except subprocess.CalledProcessError as e:
        e.stderr = (e.stderr or b"").decode("utf-8", "replace")
        raise


def _run_text(cmd, cwd=None):
    return _run(cmd, cwd=cwd).decode("utf-8")


def fingerprint(data):
    """Return the SHA-256 of a circuit's bytes."""
    return hashlib.sha256(data).hexdigest()


def is_circuit(path):
    """Return whether a changed path is a submission's circuit."""
    return _CIRCUIT_PATH.fullmatch(path) is not None


def changed_circuits(root, base):
    """Return the submissions/<id>/circuit.txt paths the PR adds or modifies relative to `base`.

    Three-dot, so only the PR's own side of the diff counts; a deletion carries
    no circuit to compare.
    """
    out = _run_text(
        ["git", "diff", "-z", "--name-only", "--no-renames", "--diff-filter=AM", f"{base}...HEAD", "--", "submissions"],
        cwd=root,
    )
    return [f for f in out.split("\0") if is_circuit(f)]


def _read_blobs(root, specs):
    """Return the bytes of each `<rev>:<path>` in `specs`, in one `git cat-file --batch`."""
    if not specs:
        return []
    out = _run(["git", "cat-file", "--batch"], cwd=root, data=("\n".join(specs) + "\n").encode())
    blobs, pos = [], 0
    for spec in specs:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].decode()
        if header.endswith(" missing") or header.endswith(" ambiguous"):
            raise ValueError(f"{spec}: {header}")
        size = int(header.split(" ")[2])
        blobs.append(out[nl + 1 : nl + 1 + size])
        pos = nl + 1 + size + 1  # the blob is followed by a newline
    return blobs


def base_circuits(root, base):
    """Return {fingerprint: [path, ...]} for every submission circuit on `base`."""
    out = _run_text(["git", "ls-tree", "-z", "-r", "--name-only", base, "--", "submissions/"], cwd=root)
    paths = [f for f in out.split("\0") if is_circuit(f)]
    found = {}
    for path, data in zip(paths, _read_blobs(root, [f"{base}:{p}" for p in paths])):
        found.setdefault(fingerprint(data), []).append(path)
    return found


def open_prs(repo, exclude):
    """Return the other open PRs of `repo` as {number: {"author", "title"}}."""
    out = _run_text(
        [
            "gh",
            "api",
            "--paginate",
            f"repos/{repo}/pulls?state=open&per_page=100",
            "--jq",
            ".[] | {number: .number, author: .user.login, title: .title}",
        ]
    )
    prs = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        pr = json.loads(line)
        if pr["number"] != exclude:
            prs[pr["number"]] = {"author": pr["author"], "title": pr["title"]}
    return prs


def pr_circuits(repo, number):
    """Return the submissions/<id>/circuit.txt paths PR `number` adds or modifies."""
    out = _run_text(
        [
            "gh",
            "api",
            "--paginate",
            f"repos/{repo}/pulls/{number}/files?per_page=100",
            "--jq",
            '.[] | select(.status != "removed") | .filename',
        ]
    )
    return [f for f in out.splitlines() if is_circuit(f)]


def _remote_matches_repo(url, repo):
    """True when a git remote URL points at GitHub repository `owner/name`."""
    low = url.strip().lower()
    if low.endswith(".git"):
        low = low[:-4]
    target = repo.lower()
    return (
        low.endswith(f"github.com/{target}")
        or low.endswith(f"github.com:{target}")
    )


def fetch_remote(root, repo=None):
    """Remote or URL serving refs/pull/<n>/head for `repo`.

    Prefers `origin` when it points to `repo` (or to a local test path), then
    any other remote (such as `upstream`) pointing to `repo`, and finally
    GitHub's HTTPS URL for `repo` when `origin` is a contributor's fork.
    """
    if not repo:
        return "origin"
    try:
        out = _run_text(["git", "remote", "-v"], cwd=root)
    except subprocess.CalledProcessError:
        return "origin"
    remotes = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(fetch)":
            remotes[parts[0]] = parts[1]
    if not remotes:
        return "origin"
    origin_url = remotes.get("origin", "")
    if _remote_matches_repo(origin_url, repo):
        return "origin"
    for name in ("upstream", *sorted(remotes)):
        if name in remotes and _remote_matches_repo(remotes[name], repo):
            return name
    # Local bare repos used in tests do not carry a github.com URL.
    if origin_url and "github.com" not in origin_url.lower():
        return "origin"
    return f"https://github.com/{repo}.git"


def fetch_heads(root, numbers, repo=None):
    """Fetch refs/pull/<n>/head of each PR into the checkout at `root`."""
    if numbers:
        specs = [f"+refs/pull/{n}/head:{_REF_PREFIX}{n}" for n in numbers]
        remote = fetch_remote(root, repo)
        # depth 1: only the head commit and its trees are needed to read a file
        _run(["git", "fetch", "--quiet", "--no-tags", "--depth=1", remote, *specs], cwd=root)


def drop_heads(root, numbers):
    """Remove the refs fetch_heads created; never fails."""
    for n in numbers:
        subprocess.run(["git", "update-ref", "-d", f"{_REF_PREFIX}{n}"], cwd=root, capture_output=True, check=False)


def pr_circuit(root, number, path):
    """Return the bytes of `path` in PR `number`'s fetched head."""
    return _read_blobs(root, [f"{_REF_PREFIX}{number}:{path}"])[0]


def base_collisions(mine, on_base):
    """Return (path, base_path) for each of this PR's circuits already on the base branch.

    `mine` maps a path to its fingerprint; `on_base` maps a fingerprint to
    the base paths holding it. A base file at the PR's own path is the
    version the PR replaces, not a duplicate.
    """
    return [
        (path, other)
        for path, fp in sorted(mine.items())
        for other in on_base.get(fp, [])
        if other != path
    ]


def collisions(mine, others):
    """Compare the PR's circuits with the other PRs' circuits.

    `mine` maps a path to its fingerprint; `others` is a list of (number,
    path, fingerprint). Returns one dict per pair with the same fingerprint.
    Unlike entries on a mutable board, two PRs adding the same path are not
    one entry edited twice: submissions are immutable, so the same bytes
    under any path are compared.
    """
    found = []
    for path, fp in sorted(mine.items()):
        for number, other_path, ofp in others:
            if fp == ofp:
                found.append({"path": path, "number": number, "other_path": other_path})
    return found


def verdict(found, pr_number, prs, on_base=()):
    """Return (exit code, lines to print) for the collisions found.

    A circuit already on the base branch, or identical to one in a
    lower-numbered open PR (or any open PR during local preflight, where
    `pr_number <= 0`), refuses this one (exit 1); an identical circuit
    in a higher-numbered PR is a warning. The lines carry GitHub's ::error::
    and ::warning:: prefixes so they surface as annotations on the run.
    """
    lines, code = [], 0
    for path, other in on_base:
        code = 1
        lines.append(
            f"::error::{path} is byte-identical to {other}, already on the board (same SHA-256); "
            f"a circuit is submitted once"
        )
    for c in sorted(found, key=lambda c: (c["number"], c["path"])):
        who = prs.get(c["number"], {}).get("author", "?")
        what = f"{c['path']} is byte-identical to open PR #{c['number']} by {who} as {c['other_path']} (same SHA-256)"
        if pr_number <= 0 or c["number"] < pr_number:
            code = 1
            if pr_number <= 0:
                lines.append(
                    f"::error::{what}: a circuit is submitted once; wait until #{c['number']} has merged "
                    f"or been withdrawn before opening a pull request"
                )
            else:
                lines.append(
                    f"::error::{what}: a circuit is submitted once; this PR is the later filing, "
                    f"so it waits until #{c['number']} has merged or been withdrawn, then re-run this check"
                )
        else:
            lines.append(
                f"::warning::{what}; this PR is the earlier filing and may merge, "
                f"#{c['number']} is held by this check"
            )
    return code, lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=os.path.dirname(_HERE), help="the submitted checkout (default: this repository)")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument(
        "--repo", default=os.environ.get("GITHUB_REPOSITORY"), help="OWNER/NAME (default: $GITHUB_REPOSITORY)"
    )
    ap.add_argument("--pr-number", type=int, required=True)
    args = ap.parse_args(argv)
    if not args.repo:
        print("--repo or GITHUB_REPOSITORY is required")
        return 2

    try:
        changed = changed_circuits(args.root, args.base)
    except subprocess.CalledProcessError as e:
        print(f"could not diff vs {args.base}: {e.stderr.strip()}; failing closed")
        return 1
    if not changed:
        print("no submission circuit added or changed; nothing to compare")
        return 0
    mine = {}
    for path in changed:
        try:
            with open(os.path.join(args.root, path), "rb") as f:
                mine[path] = fingerprint(f.read())
        except OSError as e:
            print(f"could not read {path} ({e}); failing closed")
            return 1

    try:
        on_base = base_collisions(mine, base_circuits(args.root, args.base))
    except (subprocess.CalledProcessError, ValueError) as e:
        print(f"could not read the circuits on {args.base} ({getattr(e, 'stderr', '') or e}); failing closed")
        return 1

    try:
        prs = open_prs(args.repo, args.pr_number)
    except (subprocess.CalledProcessError, OSError, ValueError) as e:
        detail = getattr(e, "stderr", None) or str(e)
        print(
            f"::error::could not list the open pull requests of {args.repo} "
            f"({str(detail).strip()}); the comparison against open PRs did not run. Failing closed: "
            "rerun this check once GitHub answers"
        )
        return 1
    files = {}
    for number in sorted(prs or {}):
        try:
            paths = pr_circuits(args.repo, number)
        except subprocess.CalledProcessError as e:
            print(f"::error::could not list the files of #{number} ({e.stderr.strip()}); failing closed")
            return 1
        if paths:
            files[number] = paths
    others = []
    if prs is not None:
        print(f"{len(prs)} other open PR(s), {len(files)} of them adding or changing circuits")
    if files:
        try:
            fetch_heads(args.root, sorted(files), repo=args.repo)
        except subprocess.CalledProcessError as e:
            print(f"::error::could not fetch the heads of the open PRs ({e.stderr.strip()}); failing closed, "
                  "rerun this check once GitHub answers")
            return 1
        try:
            for number in sorted(files):
                for path in files[number]:
                    try:
                        others.append((number, path, fingerprint(pr_circuit(args.root, number, path))))
                    except Exception as e:
                        print(f"::error::could not read {path} in #{number} ({type(e).__name__}: {e}); "
                              "failing closed")
                        return 1
        finally:
            drop_heads(args.root, sorted(files))

    code, lines = verdict(collisions(mine, others), args.pr_number, prs or {}, on_base)
    for line in lines:
        print(line)
    if not lines:
        print(
            f"no circuit of this PR matches a circuit on {args.base} or in the "
            f"{len(files)} open PR(s) that add or change circuits"
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
