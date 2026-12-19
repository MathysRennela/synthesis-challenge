# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/check_size_budget.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: circuits/ and docs/ budgets replaced by submissions/, suite/ and whole-tree budgets; per-file caps follow verify.py; .dem rule dropped
"""Size budget audit for the working tree.

Ratchets the cost of the repository so a PR cannot silently grow it.
Thresholds are deliberately generous today and should be tightened as the
board fills.

    python3 verify/check_size_budget.py              # report + verdict
    python3 verify/check_size_budget.py --root PATH  # another tree
    python3 verify/check_size_budget.py --quiet      # counts only

Checks:
  1. No submissions/<id>/circuit.txt exceeds MAX_CIRCUIT_FILE_BYTES, no
     submissions/<id>/submission.json exceeds MAX_ENVELOPE_FILE_BYTES, and no
     other file under submissions/ exceeds MAX_OTHER_FILE_BYTES.
  2. Total size of submissions/ does not exceed SUBMISSIONS_BUDGET_BYTES.
  3. Total size of suite/ does not exceed SUITE_BUDGET_BYTES.
  4. Total size of the tree (hidden directories and build output excluded)
     does not exceed TREE_BUDGET_BYTES.

The 14 baselines take about 4.0 MB, the largest circuit 0.59 MB, and the
whole tree about 4.6 MB.

Exit status is 0 on a clean tree, 1 otherwise.
"""

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Keep in sync with verify/verify.py::MAX_CIRCUIT_BYTES and MAX_ENVELOPE_BYTES.
# This script runs before any environment is installed, so it does not import verify.py.
MAX_CIRCUIT_FILE_BYTES = 8 * 1024 * 1024
MAX_ENVELOPE_FILE_BYTES = 256 * 1024
# The verifier reads only the two files above; anything else under submissions/ stays small.
MAX_OTHER_FILE_BYTES = 2_000_000
# Generous today (about 25 times the baselines); tighten as the board fills.
SUBMISSIONS_BUDGET_BYTES = 100_000_000
SUITE_BUDGET_BYTES = 10_000_000
TREE_BUDGET_BYTES = 150_000_000

# Directories that are never committed (see .gitignore); hidden directories are skipped too.
SKIP_DIRS = {"__pycache__", "_site", "build", "receipts"}


def _walk(path):
    """Yield every file under ``path``, skipping hidden and build directories."""
    for dirpath, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        for fn in files:
            yield os.path.join(dirpath, fn)


def dir_size(path):
    total = 0
    if not os.path.isdir(path):
        return 0
    for full in _walk(path):
        try:
            total += os.path.getsize(full)
        except OSError:
            pass
    return total


def file_cap(fn):
    """Return the per-file cap for a file named ``fn`` under submissions/."""
    if fn == "circuit.txt":
        return MAX_CIRCUIT_FILE_BYTES
    if fn == "submission.json":
        return MAX_ENVELOPE_FILE_BYTES
    return MAX_OTHER_FILE_BYTES


def audit(root, quiet=False):
    problems = []
    submissions_dir = os.path.join(root, "submissions")
    suite_dir = os.path.join(root, "suite")

    # 1. per-file caps
    if os.path.isdir(submissions_dir):
        for full in _walk(submissions_dir):
            try:
                sz = os.path.getsize(full)
            except OSError:
                continue
            cap = file_cap(os.path.basename(full))
            if sz > cap:
                rel = os.path.relpath(full, root)
                problems.append(f"oversized submission file: {rel} ({sz} > {cap})")

    # 2. submissions budget
    ssz = dir_size(submissions_dir)
    if ssz > SUBMISSIONS_BUDGET_BYTES:
        problems.append(f"submissions/ exceeds budget: {ssz} > {SUBMISSIONS_BUDGET_BYTES} bytes")

    # 3. suite budget
    usz = dir_size(suite_dir)
    if usz > SUITE_BUDGET_BYTES:
        problems.append(f"suite/ exceeds budget: {usz} > {SUITE_BUDGET_BYTES} bytes")

    # 4. tree budget
    tsz = dir_size(root)
    if tsz > TREE_BUDGET_BYTES:
        problems.append(f"tree exceeds budget: {tsz} > {TREE_BUDGET_BYTES} bytes")

    if quiet:
        print(f"size problems: {len(problems)}")
    else:
        for p in problems:
            print(p)
        if not problems:
            print(f"ok: submissions={ssz} bytes, suite={usz} bytes, tree={tsz} bytes")
    return 0 if not problems else 1


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    return audit(args.root, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
