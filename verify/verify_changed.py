"""Verify the submissions a pull request adds, with this checkout's verifier.

CI runs this from the trusted checkout of the base branch, with --root pointing
at the submitted tree, so the verifier, the suite and the caps that judge a
submission are the base branch's, never the pull request's.

    python verify/verify_changed.py --root ../submitted --base origin/main [--out-dir DIR]

Exit 0 if every added submission passes, or the pull request adds none; 1 if
any fails or git cannot list the change (fails closed). Receipts go to
--out-dir as <id>.receipt.json.
"""

import argparse
import json
import pathlib
import subprocess
import sys

import verify


def added_submission_ids(root, base):
    """Ids of the submission directories the change adds. Raises ValueError for a stray file in submissions/."""
    out = subprocess.run(["git", "-C", str(root), "diff", "-z", "--name-only", "--no-renames", "--diff-filter=A",
                          f"{base}...HEAD", "--", "submissions/"],
                         capture_output=True, text=True, check=True).stdout
    paths = [p for p in out.split("\0") if p]
    stray = [p for p in paths if p.count("/") < 2]
    if stray:
        raise ValueError(f"a file directly in submissions/ belongs to no submission: {stray[0]!r}")
    return sorted({p.split("/")[1] for p in paths})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, help="the submitted tree")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--out-dir", help="write each receipt here")
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    try:
        ids = added_submission_ids(root, args.base)
    except (subprocess.CalledProcessError, OSError, ValueError) as e:
        print(f"FAIL: cannot list the submissions this change adds; failing closed ({e})")
        return 1
    if not ids:
        print("no submission added: nothing to verify")
        return 0
    failed = 0
    for sid in ids:
        res = verify.verify_submission_dir(root / "submissions" / sid)
        if args.out_dir:
            out = pathlib.Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{sid}.receipt.json").write_text(json.dumps(res, indent=1) + "\n")
        if res["passed"]:
            r = res["resources"]
            print(f"ok    {sid}: T-count {r['t_count']}, T-depth {r['t_depth']}, ancillas {r['ancillas']}, "
                  f"error {res['error']['achieved_error']:.3e} on {res['task_id']}")
        else:
            failed += 1
            print(f"FAIL  {sid}: {res['reason']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
