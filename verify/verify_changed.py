"""Verify the submissions a pull request adds (or all submissions), with this checkout's verifier.

CI runs this from the trusted checkout of the base branch, with --root pointing
at the submitted tree, so the verifier, the suite and the caps that judge a
submission are the base branch's, never the pull request's.

    python verify/verify_changed.py --root ../submitted --base origin/main [--out-dir DIR]
    python verify/verify_changed.py --root . --all [--out-dir DIR]

Exit codes:
  0    every selected submission passes, or none was added
  1    a submission failed verification, or git cannot list the change (fails closed)
  124  verification was interrupted by a time limit (infrastructure failure, not an invalid entry)

Receipts go to --out-dir as <id>.receipt.json.
"""

import argparse
import json
import pathlib
import signal
import subprocess
import sys

import verify

TIMEOUT_EXIT_CODE = 124


class _VerifyTimeout(BaseException):
    """Raised on SIGTERM/SIGALRM so a CI time limit is reported distinct from invalid entries."""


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


def all_submission_ids(root):
    """Ids of every submission directory under root/submissions/."""
    sub = pathlib.Path(root) / "submissions"
    if not sub.is_dir():
        return []
    ids = []
    for p in sorted(sub.iterdir()):
        if not p.is_dir():
            raise ValueError(f"a file directly in submissions/ belongs to no submission: {p.name!r}")
        ids.append(p.name)
    return ids


def _install_timeout_handlers(timeout_seconds):
    def _on_signal(signum, _frame):
        # Ignore further signals first: `timeout` signals the child and then its
        # process group, and `uv run` forwards, so a second SIGTERM is normal and
        # must not interrupt the except/finally blocks that report the timeout.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, signal.SIG_IGN)
        raise _VerifyTimeout(f"interrupted by signal {signum}")

    prev_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _on_signal)
    prev_alrm = None
    if timeout_seconds is not None and hasattr(signal, "SIGALRM"):
        prev_alrm = signal.getsignal(signal.SIGALRM)
        signal.signal(signal.SIGALRM, _on_signal)
        signal.setitimer(signal.ITIMER_REAL, float(timeout_seconds))
    return prev_term, prev_alrm


def _restore_timeout_handlers(prev_term, prev_alrm, timeout_seconds):
    if timeout_seconds is not None and hasattr(signal, "SIGALRM"):
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        if prev_alrm is not None:
            signal.signal(signal.SIGALRM, prev_alrm)
    signal.signal(signal.SIGTERM, prev_term)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, help="the submitted tree")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--all", action="store_true", help="verify every submission under --root/submissions/")
    ap.add_argument("--out-dir", help="write each receipt here")
    ap.add_argument("--timeout-seconds", type=float, default=None,
                    help="optional wall-clock timeout; exits 124 as an infrastructure timeout")
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    try:
        ids = all_submission_ids(root) if args.all else added_submission_ids(root, args.base)
    except (subprocess.CalledProcessError, OSError, ValueError) as e:
        print(f"FAIL: cannot list the submissions to verify; failing closed ({e})")
        return 1
    if not ids:
        print("no submission added: nothing to verify")
        return 0
    failed = 0
    current = None
    prev_term, prev_alrm = _install_timeout_handlers(args.timeout_seconds)
    try:
        for sid in ids:
            current = sid
            sub_dir = root / "submissions" / sid
            if args.all:
                res = verify.verify_submission_dir(sub_dir)
            else:
                res = verify.verify_submission_dir(sub_dir, require_current_version=True)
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
    except _VerifyTimeout as e:
        print(f"TIMEOUT  {current or 'verifier'}: interrupted by time limit ({e}); "
              "infrastructure failure, not an invalid entry", flush=True)
        return TIMEOUT_EXIT_CODE
    finally:
        _restore_timeout_handlers(prev_term, prev_alrm, args.timeout_seconds)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
