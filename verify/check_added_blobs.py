# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/check_added_blobs.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: .dem rule and codes/ growth caps replaced by a binary/archive refusal and per-name caps for circuit.txt and submission.json; skill-mirror symlink exception dropped
"""Refuse the blobs a pull request must not add: any binary or archive, and any file over a size cap.

A deleted file never leaves the Git history, so a blob a PR adds is carried by
every later clone. Every artifact this repository takes is plain text: a
circuit is a text file the verifier reads line by line, an envelope is JSON,
and a compressed or binary copy of either is never accepted.

    python3 verify/check_added_blobs.py --base origin/main
    python3 verify/check_added_blobs.py --base origin/main --max-bytes 1000000 --allow 'suite/data/*.json'

Checks every file the diff against ``--base`` adds or modifies (a modified
file that grew past the cap counts; a deletion never does):

  1. No path has a binary or archive extension (BINARY_EXTENSIONS: zip, gz,
     tar, npz, pickle, images, ...), wherever it is.
  2. No file contains a NUL byte or is not valid UTF-8.
  3. No file is larger than its cap, unless its path matches an ``--allow``
     glob: ``--circuit-max-bytes`` (default MAX_CIRCUIT_BYTES, the verifier's
     cap) for ``submissions/<id>/circuit.txt``, ``--envelope-max-bytes``
     (default MAX_ENVELOPE_BYTES, the verifier's cap) for
     ``submissions/<id>/submission.json``, and ``--max-bytes`` (default
     MAX_BLOB_BYTES) for every other file. An ``--allow`` glob never exempts
     checks 1 and 2.
  4. No added or modified entry is a symlink (mode 120000) or a gitlink
     (mode 160000, a submodule): the repository takes regular files only.
     A symlink is a tiny blob whose target the checks would otherwise follow
     into a file the PR never added.

Renames are not detected (``--no-renames``): a renamed file is an added file.

The default cap is set from the tree: the largest circuit is 0.59 MB and the
largest other file (uv.lock) 0.38 MB, so 2 MB leaves room for anything else a
PR legitimately adds.
Exit status is 0 when nothing is refused, 1 otherwise, and 2 when the diff
could not be computed (fail closed).
"""

import argparse
import fnmatch
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_BLOB_BYTES = 2_000_000
# Keep in sync with verify/verify.py::MAX_CIRCUIT_BYTES and MAX_ENVELOPE_BYTES.
# This script runs before any environment is installed, so it does not import verify.py.
MAX_CIRCUIT_BYTES = 8 * 1024 * 1024
MAX_ENVELOPE_BYTES = 256 * 1024
MAX_NOTE_BYTES = 32 * 1024
CIRCUIT_PATH = re.compile(r"submissions/[^/]+/circuit\.txt")
ENVELOPE_PATH = re.compile(r"submissions/[^/]+/submission\.json")
NOTE_PATH = re.compile(r"(notes|fieldnotes)/[^/]+\.md")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_submission_scope import REGULAR_MODE as SUBMISSION_FILE_MODE  # noqa: E402  one rule for both checks

REGULAR_MODES = (SUBMISSION_FILE_MODE, "100755")
# Compressed, archive, serialized and image formats. Matched case-insensitively on the path suffix.
BINARY_EXTENSIONS = (
    ".zip", ".gz", ".tgz", ".tar", ".bz2", ".tbz2", ".xz", ".txz", ".zst", ".lz4", ".lzma", ".7z", ".rar",
    ".npz", ".npy", ".pkl", ".pickle", ".joblib", ".h5", ".hdf5", ".parquet", ".feather", ".arrow",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".ico", ".pdf",
    ".whl", ".egg", ".so", ".dylib", ".dll", ".exe", ".pyc", ".o", ".a", ".bin",
)  # fmt: skip


def changed_paths(base, root):
    """Paths the tree adds, modifies, or changes the type of against ``base``.

    Two-dot, so a shallow fetch of the base works. A type change (T) is a
    regular file replaced by a symlink or a gitlink, or the reverse, so it is
    listed with the additions and modifications.
    """
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--no-renames", "--diff-filter=AMT", base, "HEAD"], cwd=root, text=True
        )
    except Exception as e:  # noqa: BLE001 - an uncomputable diff is a refusal, not a pass
        print(f"could not diff against {base}: {e}")
        return None
    return [p for p in out.split("\0") if p]


def non_regular_problems(paths, root):
    """Return (path, reason) pairs for added or modified entries that are not regular files.

    ``git ls-tree`` reports the mode and object of each path at HEAD: 100644
    and 100755 are regular files, 120000 is a symlink and 160000 a gitlink
    (submodule). Only regular files are accepted. Return None when git cannot
    report the entries, so the caller fails closed.
    """
    if not paths:
        return []
    try:
        out = subprocess.check_output(["git", "ls-tree", "-z", "HEAD", "--", *sorted(paths)], cwd=root, text=True)
    except Exception as e:  # noqa: BLE001 - an unreadable tree is a refusal, not a pass
        print(f"could not read entry modes from HEAD: {e}")
        return None
    entries = {}
    for record in out.split("\0"):
        if not record:
            continue
        meta, sep, rel = record.partition("\t")
        parts = meta.split()
        if sep and len(parts) >= 3:
            entries[rel] = (parts[0], parts[2])
    problems = []
    for rel in sorted(paths):
        mode, oid = entries.get(rel, ("", ""))
        if rel.startswith("submissions/") and mode in REGULAR_MODES and mode != SUBMISSION_FILE_MODE:
            # The scope check's rule: a submission file is a plain, non-executable file.
            problems.append((rel, f"an executable file in submissions/; submission files are mode {SUBMISSION_FILE_MODE}"))
            continue
        if mode in REGULAR_MODES:
            continue
        if mode == "120000":
            try:
                target = subprocess.check_output(["git", "cat-file", "blob", oid], cwd=root, text=True).strip()
            except Exception as e:  # noqa: BLE001 - an unreadable link is a refusal, not a pass
                print(f"could not read symlink {rel} from HEAD: {e}")
                return None
            problems.append((rel, f"a symlink to {target!r}; the repository takes regular files only"))
        elif mode == "160000":
            problems.append((rel, "a gitlink (submodule); the repository takes regular files only"))
        else:
            problems.append((rel, f"an entry of mode {mode or 'unknown'}; the repository takes regular files only"))
    return problems


def size_cap(rel, max_bytes, circuit_max_bytes, envelope_max_bytes):
    """Return the size cap for ``rel`` and a short name for it."""
    if CIRCUIT_PATH.fullmatch(rel):
        return circuit_max_bytes, "circuit.txt"
    if ENVELOPE_PATH.fullmatch(rel):
        return envelope_max_bytes, "submission.json"
    if NOTE_PATH.fullmatch(rel):
        return MAX_NOTE_BYTES, "note"
    return max_bytes, "file a PR adds"


def content_problem(full):
    """None when the file is UTF-8 text without NUL bytes, else a short reason."""
    with open(full, "rb") as f:
        data = f.read()
    if b"\0" in data:
        return "contains NUL bytes; the repository takes plain-text files only"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as e:
        return f"not valid UTF-8 (byte {e.start}); the repository takes plain-text files only"
    return None


def audit(
    paths,
    root,
    *,
    max_bytes=MAX_BLOB_BYTES,
    allow=(),
    circuit_max_bytes=MAX_CIRCUIT_BYTES,
    envelope_max_bytes=MAX_ENVELOPE_BYTES,
):
    """Return (path, reason) pairs for the paths this check refuses."""
    problems = []
    for rel in sorted(paths):
        if rel.lower().endswith(BINARY_EXTENSIONS):
            problems.append((rel, "a binary or archive format; the repository takes plain-text files only"))
            continue
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        size = os.path.getsize(full)
        allowed = any(fnmatch.fnmatch(rel, g) for g in allow)
        cap, what = size_cap(rel, max_bytes, circuit_max_bytes, envelope_max_bytes)
        if size > cap and not allowed:
            problems.append((rel, f"{size:,} bytes, over the {cap:,}-byte cap for a {what}"))
            continue
        why = content_problem(full)
        if why:
            problems.append((rel, why))
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="origin/main", help="the ref the PR is diffed against")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--max-bytes", type=int, default=MAX_BLOB_BYTES)
    ap.add_argument("--circuit-max-bytes", type=int, default=MAX_CIRCUIT_BYTES)
    ap.add_argument("--envelope-max-bytes", type=int, default=MAX_ENVELOPE_BYTES)
    ap.add_argument("--allow", action="append", default=[], help="a path glob exempt from the size caps (repeatable)")
    a = ap.parse_args(argv)
    paths = changed_paths(a.base, a.root)
    if paths is None:
        return 2
    mode_problems = non_regular_problems(paths, a.root)
    if mode_problems is None:
        return 2
    try:
        problems = audit(
            paths,
            a.root,
            max_bytes=a.max_bytes,
            allow=a.allow,
            circuit_max_bytes=a.circuit_max_bytes,
            envelope_max_bytes=a.envelope_max_bytes,
        )
    except Exception as e:  # noqa: BLE001 - an unreadable file is a refusal, not a pass
        print(f"could not read an added file: {e}")
        return 2
    problems = sorted(mode_problems + problems)
    if not problems:
        print(f"added blobs ok ({len(paths)} added or modified file(s) checked against {a.base})")
        return 0
    print("This PR adds files the repository does not take:")
    for rel, why in problems:
        print(f"  {rel}: {why}")
    print(
        "\nEvery committed artifact is plain text: commit the circuit as circuit.txt and the "
        "envelope as submission.json, never a compressed, archived or binary copy. A large file "
        "that belongs needs an --allow glob in .github/workflows/pr-checks.yml, with the reason "
        "in the PR. A symlink or a gitlink is not a file the repository takes: add the real file."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
