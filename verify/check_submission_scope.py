# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/check_submission_scope.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: submission surface is submissions/<id>/ (one new directory, two files, never edited or removed); qLDPC paths and research/ size guard dropped
"""Guard the trust boundary for public submission PRs.

Submissions are untrusted data. The verifier, schemas, site builder,
workflows, hooks and the frozen task data under suite/ are trusted code. A PR
that changes both could otherwise submit a circuit and weaken the code that
checks it in the same diff, so a PR may change one or the other, never both.

A submission PR touches only submissions/<id>/. It adds exactly one new
submission directory, holding exactly submission.json and circuit.txt, and it
never modifies or deletes an existing submission: entries are immutable once
merged, and a correction is a new submission with a new id. <id> is 1-128
characters of lowercase [a-z0-9-], starting with a letter or digit, so it is
also a safe directory name.

A PR that changes no submission is an ordinary code PR, reviewed as code, and
passes this check.

Stdlib only: it runs with plain python3 before any environment is installed.

Usage:
  python3 verify/check_submission_scope.py [--root PATH] [--base origin/main]
  python3 verify/check_submission_scope.py --classify [--root PATH] [--base origin/main]

Exit codes: 0 in scope (and always 0 with --classify), 1 refused or git failed.
"""

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SUBMISSIONS_DIR = "submissions/"
NOTES_DIR = "notes/"
CIRCUIT_FILE = "circuit.txt"
ENVELOPE_FILE = "submission.json"
SUBMISSION_FILES = frozenset({CIRCUIT_FILE, ENVELOPE_FILE})
# Copied from verify.SUBMISSION_ID_RE rather than imported: verify.py needs
# numpy and scipy, and this check must run before they are installed.
SUBMISSION_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
NOTE_FILE_RE = re.compile(r"notes/([a-z0-9][a-z0-9-]{0,127})\.md")
REGULAR_MODE = "100644"

CRITICAL_PREFIXES = (
    ".github/",
    ".githooks/",
    "schemas/",
    "site/",
    "suite/",  # frozen task data the verifier scores against
    "verify/",
)
CRITICAL_FILES = {
    ".python-version",  # pins the Python version CI runs
    "conftest.py",  # pytest imports it before collecting any test
    "pyproject.toml",  # pins the verifier's dependencies
    "uv.lock",
}


def _diff_names(diff_filter, base, root):
    """Return the paths of `base...HEAD` that match `diff_filter`, or None on git error.

    --no-renames, so moving a submission shows as the deletion of the old
    directory plus the addition of a new one, and the deletion is refused.
    """
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--no-renames", f"--diff-filter={diff_filter}", f"{base}...HEAD"],
            cwd=root,
            text=True,
            stderr=subprocess.PIPE,
        )
    except Exception as e:
        print(f"could not diff vs {base}: {e}; failing closed")
        return None
    return [f for f in out.split("\0") if f]


def changed_files(base, root):
    """Every path the PR touches, deletions included.

    `D` is in the filter because removing an entry is a change to the board
    that a PR touching the verifier must not be able to make: tighten a rule
    in verify/ and delete the entries the new rule would reject, in one diff.
    """
    return _diff_names("ACDMRTUX", base, root)


def added_files(base, root):
    """Return the paths the PR adds."""
    return _diff_names("A", base, root)


def _tree_entries(ref, path, root):
    """Return {name: mode} for the entries directly under `path` at `ref`, or None on git error."""
    try:
        out = subprocess.check_output(
            ["git", "ls-tree", "-z", ref, "--", path.rstrip("/") + "/"],
            cwd=root,
            text=True,
            stderr=subprocess.PIPE,
        )
    except Exception as e:
        print(f"could not list {path} at {ref}: {e}; failing closed")
        return None
    entries = {}
    for line in out.split("\0"):
        meta, _, name = line.partition("\t")
        if name:
            entries[os.path.basename(name)] = meta.split(" ")[0]
    return entries


def _entry_mode(ref, path, root):
    """Return the git mode of `path` at `ref`, "" if absent, or None on git error."""
    try:
        out = subprocess.check_output(
            ["git", "ls-tree", "-z", ref, "--", path],
            cwd=root,
            text=True,
            stderr=subprocess.PIPE,
        )
    except Exception as e:
        print(f"could not inspect {path} at {ref}: {e}; failing closed")
        return None
    for line in out.split("\0"):
        meta, _, name = line.partition("\t")
        if name == path:
            return meta.split(" ")[0]
    return ""


def is_submission(path):
    """Return whether path is untrusted submission data."""
    return path.startswith(SUBMISSIONS_DIR)


def note_id(path):
    """Return <id> if path is notes/<id>.md, else None."""
    m = NOTE_FILE_RE.fullmatch(path)
    return m.group(1) if m else None


def submission_id(path):
    """Return the <id> of submissions/<id>/..., or None for a path directly under submissions/."""
    parts = path.split("/")
    return parts[1] if len(parts) >= 3 else None


def is_critical(path):
    return path in CRITICAL_FILES or any(path.startswith(p) for p in CRITICAL_PREFIXES)


def classify(files):
    """Classify a changed-file set into a tier.

    Returns (tier, reasons) where tier is 1 (challenge operation) when any
    changed path is trusted code, and 0 (submission / non-critical) otherwise.
    `reasons` lists the trusted paths that forced tier 1.
    """
    reasons = [f for f in files if is_critical(f)]
    return (1 if reasons else 0), reasons


def outside_surface(files):
    """Return the changed paths a submission PR may not carry.

    A submission PR carries submissions/<id>/{circuit.txt,submission.json} and,
    optionally, a matching notes/<id>.md. Any other path (including a note for
    a different id) is outside the submission surface.
    """
    sub_ids = {submission_id(f) for f in files if is_submission(f)}
    sub_ids.discard(None)
    allowed_note = f"{NOTES_DIR}{next(iter(sub_ids))}.md" if len(sub_ids) == 1 else None
    return [f for f in files if not is_submission(f) and f != allowed_note]


def misplaced(files):
    """Return the submission paths not of the form submissions/<id>/{submission.json,circuit.txt}."""
    bad = []
    for f in files:
        parts = f.split("/")
        if (
            len(parts) != 3
            or parts[0] != SUBMISSIONS_DIR.rstrip("/")
            or not SUBMISSION_ID_RE.fullmatch(parts[1])
            or parts[2] not in SUBMISSION_FILES
        ):
            bad.append(f)
    return bad


def _print_list(title, paths):
    print(f"\n{title}")
    for f in paths:
        print(f"  {f}")


def main(argv):
    root = ROOT
    if "--root" in argv:
        i = argv.index("--root")
        root = os.path.abspath(argv[i + 1])
        argv = argv[:i] + argv[i + 2 :]
    base = "origin/main"
    if "--base" in argv:
        i = argv.index("--base")
        base = argv[i + 1]
        argv = argv[:i] + argv[i + 2 :]

    classify_mode = "--classify" in argv
    if classify_mode:
        argv = [a for a in argv if a != "--classify"]

    files = changed_files(base, root)
    if files is None:
        return 1
    if classify_mode:
        tier, reasons = classify(files)
        print("tier: %d" % tier)
        if tier == 0:
            print("classification: Tier 0 - submission / non-critical change.")
        else:
            print("classification: Tier 1 - challenge operation.")
        if reasons:
            print("reasons (trusted-code paths):")
            for f in reasons:
                print("  %s" % f)
        else:
            print("reasons: none (no trusted-code paths changed)")
        # Informational only: never fail the classify mode itself.
        return 0

    submissions = [f for f in files if is_submission(f)]
    if not submissions:
        print("submission scope ok (no submission changed)")
        return 0

    critical = [f for f in files if is_critical(f)]
    if critical:
        print("Submission PR changes both untrusted submission data and trusted code.")
        print("Split the PR: the trusted-code change is reviewed and merged on its own first.")
        _print_list("Submission changes:", submissions)
        _print_list("Trusted-code changes:", critical)
        return 1

    outside = outside_surface(files)
    if outside:
        print("Submission PR carries paths outside the submission surface.")
        print("A submission PR adds one submissions/<id>/ directory (plus optional notes/<id>.md) and nothing else.")
        print("Any other change goes in its own PR.")
        _print_list("Outside the surface:", outside)
        return 1

    added = added_files(base, root)
    if added is None:
        return 1
    added_set = set(added)
    touched = [f for f in submissions if f not in added_set]
    if touched:
        print("Submission PR modifies or deletes an existing submission.")
        print("Merged submissions are immutable: a correction is a new submission with a new id.")
        _print_list("Modified or deleted:", touched)
        return 1

    bad = misplaced(submissions)
    if bad:
        print("Submission paths must be submissions/<id>/submission.json and submissions/<id>/circuit.txt,")
        print("with <id> 1-128 characters of lowercase [a-z0-9-], starting with a letter or digit.")
        _print_list("Misplaced paths:", bad)
        return 1

    ids = sorted({submission_id(f) for f in submissions})
    if len(ids) > 1:
        print("Submission PR adds more than one submission; submit one per PR.")
        _print_list("New submissions:", [SUBMISSIONS_DIR + i + "/" for i in ids])
        return 1

    sub = SUBMISSIONS_DIR + ids[0]
    on_base = _tree_entries(base, sub, root)
    if on_base is None:
        return 1
    if on_base:
        print(f"Submission PR adds files to {sub}/, which already exists on {base}.")
        print("Merged submissions are immutable: a correction is a new submission with a new id.")
        _print_list("Already on the base branch:", [f"{sub}/{n}" for n in sorted(on_base)])
        return 1

    held = _tree_entries("HEAD", sub, root)
    if held is None:
        return 1
    if set(held) != SUBMISSION_FILES:
        print(f"{sub}/ must hold exactly {ENVELOPE_FILE} and {CIRCUIT_FILE}.")
        _print_list("It holds:", [f"{sub}/{n}" for n in sorted(held)] or ["(nothing)"])
        return 1
    # A symlink or submodule could point the verifier outside the directory.
    irregular = sorted(n for n, mode in held.items() if mode != REGULAR_MODE)
    if irregular:
        print(f"The files of {sub}/ must be regular, non-executable files (mode {REGULAR_MODE}).")
        _print_list("Not regular files:", [f"{sub}/{n} (mode {held[n]})" for n in irregular])
        return 1

    note_path = f"{NOTES_DIR}{ids[0]}.md"
    if note_path in files:
        if note_path not in added_set:
            print(f"Submission PR modifies or deletes {note_path} instead of adding a new note.")
            return 1
        nmode = _entry_mode("HEAD", note_path, root)
        if nmode is None:
            return 1
        if nmode != REGULAR_MODE:
            print(f"{note_path} must be a regular, non-executable file (mode {REGULAR_MODE}), got {nmode}.")
            return 1

    print(f"submission scope ok ({sub}/)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
