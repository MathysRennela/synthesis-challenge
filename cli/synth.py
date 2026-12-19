"""synth: prepare, check and preflight a Synthesis Challenge submission.

    python cli/synth.py new <task-id> <id> --gates gates.json --author @you --method "what you did" [--tag T ...]
    python cli/synth.py verify <id>
    python cli/synth.py format
    python cli/synth.py preflight --author <github-login>
    python cli/synth.py hooks

`new` writes submissions/<id>/circuit.txt from a JSON gate list (a list of
["H", 0] / ["CNOT", 0, 1] items) with the verifier's own writer, writes the
envelope in canonical form, and verifies the result. `preflight` runs exactly
the checks CI runs on a pull request, from verify/run_pr_checks.py's list, and
then the verifier on every added submission. `hooks` points git at .githooks/,
whose pre-push hook runs the offline part of the preflight.
"""

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
import verify  # noqa: E402

REPO = "unitaryfoundation/synthesis-challenge"


def cmd_new(args):
    import check_authorship

    suite = verify.load_suite()
    task, _ = verify.load_task(args.task_id)
    if not verify.SUBMISSION_ID_RE.fullmatch(args.id):
        sys.exit(f"id {args.id!r} must be 1-128 characters of lowercase [a-z0-9-]")
    if args.id in suite["baselines"]:
        sys.exit(f"{args.id} is a baseline id")
    d = ROOT / "submissions" / args.id
    if d.exists():
        sys.exit(f"{d} already exists: entries are never edited, pick a new id")
    gates = json.loads(pathlib.Path(args.gates).read_text())
    n_qubits = 1 + max(q for g in gates for q in g[1:]) if gates else task["target_qubits"]
    n_qubits = max(n_qubits, task["target_qubits"])
    text = verify.dumps_circuit(task["id"], n_qubits, gates)
    authors = [a if a.startswith("@") else "@" + a for a in args.author]
    env = {
        "schema_version": "0.1.0",
        "challenge_id": verify.CHALLENGE_ID,
        "challenge_version": suite["version"],
        "track_id": task["track"],
        "task_ids": [f"{task['id']}@{suite['version']}"],
        "submission_id": args.id,
        "authors": authors,
        "method": {"name": args.method, "tags": args.tag},
        "artifact": {"kind": "synthesis-circuit", "path": verify.CIRCUIT_FILE,
                     "sha256": verify.sha256_bytes(text.encode("ascii"))},
        "provenance": {"source_repository": args.source_repository, "source_revision": args.source_revision},
    }
    if args.agent_model:
        env["provenance"]["agent_model"] = args.agent_model
    if args.agent_harness:
        env["provenance"]["agent_harness"] = args.agent_harness
    problem = check_authorship.attribution_violation(env)
    if problem:
        print(f"FAILED: {problem}")
        return 1
    env_text = json.dumps(env, indent=1, ensure_ascii=False) + "\n"
    with tempfile.TemporaryDirectory(prefix="synth-stage-") as stage:
        staged = pathlib.Path(stage) / args.id
        staged.mkdir()
        (staged / verify.CIRCUIT_FILE).write_text(text)
        (staged / verify.ENVELOPE_FILE).write_text(env_text)
        r = verify.verify_submission_dir(staged)
    if not r["passed"]:
        print(f"FAILED: {r['reason']}")
        return 1
    d.mkdir(parents=True)
    (d / verify.CIRCUIT_FILE).write_text(text)
    (d / verify.ENVELOPE_FILE).write_text(env_text)
    return _print_receipt(r)


def _print_receipt(r):
    if r["passed"]:
        res = r["resources"]
        print(f"passed: T-count {res['t_count']}, T-depth {res['t_depth']}, ancillas {res['ancillas']}, "
              f"error {r['error']['achieved_error']:.3e} on {r['task_id']}")
        return 0
    print(f"FAILED: {r['reason']}")
    return 1


def report(d):
    return _print_receipt(verify.verify_submission_dir(d))


def cmd_verify(args):
    return report(ROOT / "submissions" / args.id)


def cmd_format(args):
    return subprocess.run([sys.executable, str(ROOT / "verify" / "check_submissions_format.py"), "--root", str(ROOT),
                           "--base", args.base, "--fix"]).returncode


def _uncommitted_submissions(root):
    proc = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--", "submissions/"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        return []
    return [line for line in proc.stdout.splitlines() if line.strip()]


def cmd_preflight(args):
    import run_pr_checks
    dirty = _uncommitted_submissions(ROOT)
    if dirty:
        print("FAILED: submissions/ has uncommitted or untracked changes:")
        for line in dirty:
            print(f"  {line}")
        print("preflight diffs committed changes against --base; commit your submission on a branch first.")
        return 1
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as body:
        body.write(args.body or "Local preflight.\n")
    try:
        code = 0
        if not args.offline:
            code = run_pr_checks.main(["--root", str(ROOT), "--base", args.base, "--author", args.author.lstrip("@"),
                                       "--pr-number", "0", "--repo", REPO, "--body-file", body.name])
        else:
            for name, script, extra in run_pr_checks.plan(argparse.Namespace(
                    root=str(ROOT), base=args.base, author=args.author.lstrip("@") or "unknown", pr_number=0,
                    repo=REPO, body_file=body.name)):
                if name in ("duplicates", "authorship", "prose"):  # these need GitHub or the PR itself
                    continue
                rc = subprocess.run([sys.executable, str(ROOT / "verify" / script), *extra], capture_output=True,
                                    text=True)
                print(f"  {name:<20} {'ok' if rc.returncode == 0 else 'FAILED'}")
                if rc.returncode:
                    print(rc.stdout[-2000:] + rc.stderr[-2000:])
                    code = 1
    finally:
        pathlib.Path(body.name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="synth-receipts-") as out:
        code |= subprocess.run([sys.executable, str(ROOT / "verify" / "verify_changed.py"), "--root", str(ROOT),
                                "--base", args.base, "--out-dir", out]).returncode
    return code


def cmd_hooks(args):
    subprocess.run(["git", "-C", str(ROOT), "config", "core.hooksPath", ".githooks"], check=True)
    print("git now runs .githooks/pre-push: the offline preflight before every push")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="synth", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="write and verify a new submission from a JSON gate list")
    p.add_argument("task_id")
    p.add_argument("id")
    p.add_argument("--gates", required=True, help="JSON file: a list of gates such as [\"H\", 0] or [\"CNOT\", 0, 1]")
    p.add_argument("--author", action="append", required=True, help="GitHub handle; repeat for co-authors")
    p.add_argument("--method", required=True, help="what you did, in a few words")
    p.add_argument("--tag", action="append", default=[], help="a tag from method_tags in suite/suite.json")
    p.add_argument("--source-repository", default="unpublished")
    p.add_argument("--source-revision", default="unpublished")
    p.add_argument("--agent-model", help="the AI model that helped, if any")
    p.add_argument("--agent-harness", help="the AI tool that helped, if any")
    p.set_defaults(fn=cmd_new)
    p = sub.add_parser("verify", help="verify submissions/<id>/")
    p.add_argument("id")
    p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("format", help="rewrite changed submission.json files in canonical form")
    p.add_argument("--base", default="origin/main")
    p.set_defaults(fn=cmd_format)
    p = sub.add_parser("preflight", help="run the pull-request checks and the verifier locally")
    p.add_argument("--author", default="", help="GitHub login that will open the pull request")
    p.add_argument("--base", default="origin/main")
    p.add_argument("--body", help="the pull-request description, for the prose check")
    p.add_argument("--offline", action="store_true", help="skip the checks that need GitHub or the PR")
    p.set_defaults(fn=cmd_preflight)
    p = sub.add_parser("hooks", help="install the git hooks")
    p.set_defaults(fn=cmd_hooks)
    args = ap.parse_args(argv)
    if args.cmd == "preflight" and not args.offline and not args.author:
        ap.error("preflight needs --author <github login>, or --offline")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
