"""synth: inspect tasks/frontiers, import OpenQASM, prepare, verify and preflight a submission.

    python cli/synth.py tasks [--json]
    python cli/synth.py frontier <task-id> [--json]
    python cli/synth.py import-qasm <file.qasm> [--out gates.json]
    python cli/synth.py new <task-id> <id> (--gates gates.json | --qasm circuit.qasm)
        --author @you --method "what you did" [--tag T ...]
        [--training-regime general|instance_specific] [--dry-run] [--json]
    python cli/synth.py verify <id> [--json]
    python cli/synth.py format
    python cli/synth.py preflight --author <github-login>
    python cli/synth.py hooks

`new` writes submissions/<id>/circuit.txt from a JSON gate list or OpenQASM 2.0
Clifford+T file using the verifier's own writer, writes the envelope in
canonical form, verifies the result, and compares it against the task's local
Pareto frontier. `preflight` runs exactly the checks CI runs on a pull request
and then the verifier on every added submission. `hooks` points git at
`.githooks/`, installing both `.githooks/pre-commit` (fast staged submission
check) and `.githooks/pre-push` (offline preflight).
"""

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "verify"))
sys.path.insert(0, str(HERE))
import frontier  # noqa: E402
import qasm_import  # noqa: E402
import verify  # noqa: E402

REPO = "unitaryfoundation/synthesis-challenge"


def _remote_matches_repo(url: str, repo: str) -> bool:
    """True when a git remote URL points at GitHub repository `owner/name`."""
    low = url.strip().lower()
    if low.endswith(".git"):
        low = low[:-4]
    target = repo.lower()
    return low.endswith(f"github.com/{target}") or low.endswith(f"github.com:{target}")


def default_upstream_remote(root=ROOT, repo=REPO) -> str:
    """Detect the git remote pointing to `repo`, falling back to `origin`.

    Prefers `origin` when it points to `repo`, then `upstream`, then any other
    remote matching `repo` in sorted order, and falls back to `origin`.
    """
    proc = subprocess.run(
        ["git", "-C", str(root), "remote", "-v"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        return "origin"
    remotes = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(fetch)":
            remotes[parts[0]] = parts[1]
    if not remotes:
        return "origin"
    if _remote_matches_repo(remotes.get("origin", ""), repo):
        return "origin"
    for name in ("upstream", *sorted(remotes)):
        if name in remotes and _remote_matches_repo(remotes[name], repo):
            return name
    return "origin"


def default_base_ref(root=ROOT, repo=REPO, branch: str = "main") -> str:
    """Default git base ref (`<upstream-remote>/main`) for format and preflight."""
    return f"{default_upstream_remote(root, repo)}/{branch}"


LOCAL_NOTE = ("local checkout only: entries are checked structurally (caps, envelope) but their error "
              "is not re-simulated; the board built from origin/main is authoritative")


def _tracked_submission_ids(root):
    """Ids with files committed in HEAD, or None outside a git checkout (then every directory counts)."""
    proc = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "submissions/"],
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return None
    return {p.split("/")[1] for p in proc.stdout.split("\0") if p.count("/") == 2}


def _scan_task_entries(root=ROOT, task_id=None):
    """Exact (t_count, t_depth, ancillas) of the committed entries under `root`, by task.

    An entry counts only if it would get past every check short of the error
    simulation: a valid id, a real directory, the envelope cross-checks and the
    verifier's structural validation (ancilla, qubit, gate and dense-op caps).
    Untracked directories are skipped. The error bound is not re-simulated, so
    `tasks`, `frontier` and the dominance feedback stay fast; entries merged on
    main passed the full verifier in CI.
    """
    suite = verify.load_suite()
    baseline_ids = set(suite["baselines"])
    tasks_by_id = {}
    for meta in suite["tasks"]:
        tid = meta["id"]
        if task_id is not None and tid != task_id:
            continue
        t, _ = verify.load_task(tid)
        tasks_by_id[tid] = t
    by_task = {tid: [] for tid in tasks_by_id}
    subs_dir = pathlib.Path(root) / "submissions"
    if not subs_dir.is_dir():
        return by_task
    tracked = _tracked_submission_ids(root)
    for d in sorted(subs_dir.iterdir()):
        sid = d.name
        if not verify.SUBMISSION_ID_RE.fullmatch(sid) or d.is_symlink() or not d.is_dir():
            continue
        if tracked is not None and sid not in tracked:
            continue
        raw_env = verify._read_regular(d / verify.ENVELOPE_FILE, verify.MAX_ENVELOPE_BYTES, verify.ENVELOPE_FILE)
        raw = verify._read_regular(d / verify.CIRCUIT_FILE, verify.MAX_CIRCUIT_BYTES, verify.CIRCUIT_FILE)
        if isinstance(raw_env, str) or isinstance(raw, str):
            continue
        artifact = verify.sha256_bytes(raw)
        try:
            env = verify.parse_strict_json(raw_env)
            circuit = verify.parse_circuit_text(raw)
            if circuit["task_id"] not in by_task:
                continue
            if verify.check_envelope(env, sid, circuit, artifact, suite):
                continue
            n_qubits, n_anc, parsed = verify.validate_circuit_structure(circuit, tasks_by_id[circuit["task_id"]],
                                                                         suite)
        except (ValueError, RecursionError):
            continue
        by_task[circuit["task_id"]].append({
            "submission_id": sid,
            "task_id": circuit["task_id"],
            "baseline": sid in baseline_ids,
            "passed": True,
            "artifact_sha256": artifact,
            "resources": verify.count_resources(n_qubits, n_anc, parsed),
        })
    return by_task


def compare_to_frontier(task_id: str, receipt: dict, *, root=ROOT, exclude_id=None):
    """Compare a passing receipt against existing local entries on `task_id`."""
    if not receipt.get("passed"):
        return {
            "status": "invalid",
            "board_advancing": False,
            "dominated_by": [],
            "ties": [],
            "beats": [],
            "summary": "not valid",
        }
    existing = [e for e in _scan_task_entries(root, task_id=task_id).get(task_id, [])
                if e["submission_id"] != exclude_id]
    duplicates = sorted(e["submission_id"] for e in existing
                        if receipt.get("artifact_sha256") and e.get("artifact_sha256") == receipt["artifact_sha256"])
    if duplicates:
        return {
            "status": "duplicate",
            "board_advancing": False,
            "dominated_by": [],
            "ties": duplicates,
            "beats": [],
            "summary": f"duplicate: byte-identical to {', '.join(duplicates)} (the duplicate check refuses it)",
            "note": LOCAL_NOTE,
        }
    if not existing:
        return {
            "status": "board_advancing",
            "board_advancing": True,
            "dominated_by": [],
            "ties": [],
            "beats": [],
            "summary": "board-advancing (no other entries on local board)",
            "note": LOCAL_NOTE,
        }
    cand_vec = frontier.vector(receipt)
    dominated_by = sorted(e["submission_id"] for e in existing if frontier.dominates(e, receipt))
    ties = sorted(e["submission_id"] for e in existing if frontier.vector(e) == cand_vec)
    beats = sorted(e["submission_id"] for e in existing if frontier.dominates(receipt, e))
    advancing = frontier.board_advancing(receipt, existing)
    if advancing:
        status = "board_advancing"
        detail = f"beats {', '.join(beats)}" if beats else "new Pareto tradeoff"
        summary = f"board-advancing ({detail})"
    elif ties and not dominated_by:
        status = "co_record"
        summary = f"co-record (ties {', '.join(ties)}; does not advance frontier)"
    else:
        status = "dominated"
        summary = f"dominated by {', '.join(dominated_by)} (does not advance frontier)"
    return {
        "status": status,
        "board_advancing": advancing,
        "dominated_by": dominated_by,
        "ties": ties,
        "beats": beats,
        "summary": summary,
        "note": LOCAL_NOTE,
    }


def _read_input(path):
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(f"cannot read {path}: {e}")


def _load_gates_from_args(args):
    if args.qasm:
        raw = _read_input(args.qasm)
        try:
            qasm_qubits, gates = qasm_import.parse_qasm2(raw)
        except ValueError as e:
            sys.exit(f"OpenQASM import error in {args.qasm}: {e}")
        return gates, qasm_qubits
    try:
        return json.loads(_read_input(args.gates)), 0
    except ValueError as e:
        sys.exit(f"{args.gates} is not valid JSON: {e}")


def cmd_tasks(args):
    suite = verify.load_suite()
    entries_by_task = _scan_task_entries(ROOT)
    rows = []
    for meta in suite["tasks"]:
        tid = meta["id"]
        task, _ = verify.load_task(tid)
        ents = entries_by_task.get(tid, [])
        fr = frontier.board_order(frontier.pareto_frontier(ents))
        rows.append({
            "task_id": tid,
            "track": meta["track"],
            "role": task["role"],
            "target_qubits": task["target_qubits"],
            "max_ancillas": task["max_ancillas"],
            "t": task["t"],
            "controlled": bool(task.get("controlled")),
            "entries": len(ents),
            "best_t_count": min((e["resources"]["t_count"] for e in ents), default=None),
            "best_t_depth": min((e["resources"]["t_depth"] for e in ents), default=None),
            "frontier_size": len(fr),
        })
    if args.json:
        print(json.dumps({"suite_version": suite["version"], "note": LOCAL_NOTE, "tasks": rows}, indent=1))
        return 0
    print(f"{'Task':<56} {'Role':<10} {'Q':>3} {'Anc':>3} {'t':>5} {'Best T':>9} {'Best D':>8} {'Entries':>7}")
    print("-" * 108)
    for r in rows:
        bt = f"{r['best_t_count']:,}" if r["best_t_count"] is not None else "-"
        bd = f"{r['best_t_depth']:,}" if r["best_t_depth"] is not None else "-"
        print(f"{r['task_id']:<56} {r['role']:<10} {r['target_qubits']:>3} {r['max_ancillas']:>3} "
              f"{r['t']:>5} {bt:>9} {bd:>8} {r['entries']:>7}")
    print(f"\n({LOCAL_NOTE})")
    return 0


def cmd_frontier(args):
    task, _ = verify.load_task(args.task_id)
    ents = _scan_task_entries(ROOT, task_id=task["id"]).get(task["id"], [])
    fr = frontier.board_order(frontier.pareto_frontier(ents))
    cells = frontier.cell_frontiers(ents, task["max_ancillas"])
    if args.json:
        payload = {
            "task_id": task["id"],
            "role": task["role"],
            "target_qubits": task["target_qubits"],
            "max_ancillas": task["max_ancillas"],
            "note": LOCAL_NOTE,
            "frontier": [
                {
                    "submission_id": e["submission_id"],
                    "baseline": e["baseline"],
                    "t_count": e["resources"]["t_count"],
                    "t_depth": e["resources"]["t_depth"],
                    "ancillas": e["resources"]["ancillas"],
                }
                for e in fr
            ],
            "cells": {
                str(k): [
                    {
                        "submission_id": e["submission_id"],
                        "baseline": e["baseline"],
                        "t_count": e["resources"]["t_count"],
                        "t_depth": e["resources"]["t_depth"],
                        "ancillas": e["resources"]["ancillas"],
                    }
                    for e in cell_ents
                ]
                for k, cell_ents in cells.items()
            },
        }
        print(json.dumps(payload, indent=1))
        return 0
    print(f"Task: {task['id']} ({task['role']}, {task['target_qubits']}q, max_ancillas={task['max_ancillas']})")
    print(f"({LOCAL_NOTE})")
    print("\nOverall Pareto frontier (T-count, T-depth, ancillas):")
    if not fr:
        print("  (no entries)")
    else:
        for e in fr:
            r = e["resources"]
            tag = " [baseline]" if e["baseline"] else ""
            print(f"  {e['submission_id']:<42} T={r['t_count']:>8,}  D={r['t_depth']:>7,}  anc={r['ancillas']}{tag}")
    print("\nNested ancilla cells:")
    for k, cell_ents in cells.items():
        print(f"  ancillas <= {k}:")
        if not cell_ents:
            print("    (empty)")
            continue
        for e in cell_ents:
            r = e["resources"]
            print(f"    {e['submission_id']:<40} T={r['t_count']:>8,}  D={r['t_depth']:>7,}  anc={r['ancillas']}")
    return 0


def cmd_import_qasm(args):
    raw = _read_input(args.qasm)
    try:
        n_qubits, gates = qasm_import.parse_qasm2(raw)
    except ValueError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    rendered = json.dumps(gates) + "\n"
    if args.out:
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(f"wrote {len(gates)} gates on {n_qubits} qubits to {out_path}")
    else:
        sys.stdout.write(rendered)
    return 0


def cmd_new(args):
    import check_authorship

    suite = verify.load_suite()
    task, _ = verify.load_task(args.task_id)
    if not verify.SUBMISSION_ID_RE.fullmatch(args.id):
        sys.exit(f"id {args.id!r} must be 1-128 characters of lowercase [a-z0-9-]")
    if args.id in suite["baselines"]:
        sys.exit(f"{args.id} is a baseline id")
    d = ROOT / "submissions" / args.id
    if d.exists() or d.is_symlink():
        sys.exit(f"{d} already exists: entries are never edited, pick a new id")
    gates, qasm_qubits = _load_gates_from_args(args)
    n_qubits = 1 + max(q for g in gates for q in g[1:]) if gates else task["target_qubits"]
    n_qubits = max(n_qubits, qasm_qubits, task["target_qubits"])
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
    if args.training_regime:
        env["training_regime"] = args.training_regime
    if args.agent_model:
        env["provenance"]["agent_model"] = args.agent_model
    if args.agent_harness:
        env["provenance"]["agent_harness"] = args.agent_harness
    problem = check_authorship.attribution_violation(env)
    if problem:
        if args.json:
            print(json.dumps({"passed": False, "written": False, "dry_run": bool(args.dry_run), "reason": problem},
                             indent=1))
        else:
            print(f"FAILED: {problem}")
        return 1
    env_text = json.dumps(env, indent=1, ensure_ascii=False) + "\n"
    with tempfile.TemporaryDirectory(prefix="synth-stage-") as stage:
        staged = pathlib.Path(stage) / args.id
        staged.mkdir()
        (staged / verify.CIRCUIT_FILE).write_text(text, encoding="ascii")
        (staged / verify.ENVELOPE_FILE).write_text(env_text, encoding="utf-8")
        r = verify.verify_submission_dir(staged)
    if not r["passed"]:
        if args.json:
            print(json.dumps({"passed": False, "written": False, "dry_run": bool(args.dry_run), "receipt": r},
                             indent=1))
        else:
            print(f"FAILED: {r['reason']}")
        return 1
    cmp = compare_to_frontier(r["task_id"], r, root=ROOT)
    written = False
    if not args.dry_run:
        d.mkdir(parents=True)
        (d / verify.CIRCUIT_FILE).write_text(text, encoding="ascii")
        (d / verify.ENVELOPE_FILE).write_text(env_text, encoding="utf-8")
        written = True
    return _print_receipt(r, cmp=cmp, as_json=args.json, written=written, dry_run=bool(args.dry_run))


def _print_receipt(r, *, cmp=None, as_json=False, written=None, dry_run=False):
    if as_json:
        payload = {"passed": bool(r["passed"]), "receipt": r}
        if cmp is not None:
            payload["frontier"] = cmp
        if written is not None:
            payload["written"] = written
            payload["dry_run"] = dry_run
        print(json.dumps(payload, indent=1))
        return 0 if r["passed"] else 1
    if r["passed"]:
        res = r["resources"]
        prefix = "passed (dry-run)" if dry_run else "passed"
        print(f"{prefix}: T-count {res['t_count']}, T-depth {res['t_depth']}, ancillas {res['ancillas']}, "
              f"error {r['error']['achieved_error']:.3e} on {r['task_id']}")
        if cmp is not None:
            print(f"frontier: {cmp['summary']}")
            if cmp.get("note"):
                print(f"          ({cmp['note']})")
        return 0
    print(f"FAILED: {r['reason']}")
    return 1


def report(d, *, as_json=False):
    r = verify.verify_submission_dir(d)
    cmp = compare_to_frontier(r["task_id"], r, root=ROOT, exclude_id=pathlib.Path(d).name) if r.get("passed") else None
    return _print_receipt(r, cmp=cmp, as_json=as_json)


def cmd_verify(args):
    return report(ROOT / "submissions" / args.id, as_json=args.json)


def cmd_format(args):
    base = args.base or default_base_ref(ROOT)
    return subprocess.run([sys.executable, str(ROOT / "verify" / "check_submissions_format.py"), "--root", str(ROOT),
                           "--base", base, "--fix"]).returncode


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
    base = args.base or default_base_ref(ROOT)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as body:
        body.write(args.body or "Local preflight.\n")
    try:
        code = 0
        if not args.offline:
            code = run_pr_checks.main(["--root", str(ROOT), "--base", base, "--author", args.author.lstrip("@"),
                                       "--pr-number", "0", "--repo", REPO, "--body-file", body.name])
        else:
            for name, script, extra in run_pr_checks.plan(argparse.Namespace(
                    root=str(ROOT), base=base, author=args.author.lstrip("@") or "unknown", pr_number=0,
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
                                "--base", base, "--out-dir", out]).returncode
    return code


def cmd_hooks(args):
    subprocess.run(["git", "-C", str(ROOT), "config", "core.hooksPath", ".githooks"], check=True)
    print("git now uses .githooks/:")
    print("  - pre-commit: fast offline check on staged submission files (layout, canonical JSON, circuit grammar)")
    print("  - pre-push:   offline preflight and verifier on added submissions")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="synth", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("tasks", help="list all tasks and current best local resources")
    p.add_argument("--json", action="store_true", help="output machine-readable JSON")
    p.set_defaults(fn=cmd_tasks)

    p = sub.add_parser("frontier", help="show a task's current local Pareto frontier and ancilla cells")
    p.add_argument("task_id")
    p.add_argument("--json", action="store_true", help="output machine-readable JSON")
    p.set_defaults(fn=cmd_frontier)

    p = sub.add_parser("import-qasm", help="convert an OpenQASM 2.0 Clifford+T file to a JSON gate list")
    p.add_argument("qasm", help="path to an OpenQASM 2.0 file")
    p.add_argument("--out", help="output JSON path (prints to stdout if omitted)")
    p.set_defaults(fn=cmd_import_qasm)

    p = sub.add_parser("new", help="write and verify a new submission from a JSON gate list or OpenQASM 2.0 file")
    p.add_argument("task_id")
    p.add_argument("id")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--gates", help="JSON file: a list of gates such as [\"H\", 0] or [\"CNOT\", 0, 1]")
    src.add_argument("--qasm", help="OpenQASM 2.0 file using the Clifford+T gate set")
    p.add_argument("--author", action="append", required=True, help="GitHub handle; repeat for co-authors")
    p.add_argument("--method", required=True, help="what you did, in a few words")
    p.add_argument("--tag", action="append", default=[], help="a tag from method_tags in suite/suite.json")
    p.add_argument("--training-regime", choices=("general", "instance_specific"),
                   help="self-reported compiler regime: general or instance_specific")
    p.add_argument("--source-repository", default="unpublished")
    p.add_argument("--source-revision", default="unpublished")
    p.add_argument("--agent-model", help="the AI model that helped, if any")
    p.add_argument("--agent-harness", help="the AI tool that helped, if any")
    p.add_argument("--dry-run", action="store_true", help="verify and compare against the frontier without writing")
    p.add_argument("--json", action="store_true", help="output machine-readable JSON")
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("verify", help="verify submissions/<id>/")
    p.add_argument("id")
    p.add_argument("--json", action="store_true", help="output machine-readable JSON")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("format", help="rewrite changed submission.json files in canonical form")
    p.add_argument("--base", default=None,
                   help="git base ref to diff against (default: detected upstream remote's main, or origin/main)")
    p.set_defaults(fn=cmd_format)

    p = sub.add_parser("preflight", help="run the pull-request checks and the verifier locally")
    p.add_argument("--author", default="", help="GitHub login that will open the pull request")
    p.add_argument("--base", default=None,
                   help="git base ref to diff against (default: detected upstream remote's main, or origin/main)")
    p.add_argument("--body", help="the pull-request description, for the prose check")
    p.add_argument("--offline", action="store_true", help="skip the checks that need GitHub or the PR")
    p.set_defaults(fn=cmd_preflight)

    p = sub.add_parser("hooks", help="install the git hooks (.githooks/pre-commit and pre-push)")
    p.set_defaults(fn=cmd_hooks)

    args = ap.parse_args(argv)
    if args.cmd == "preflight" and not args.offline and not args.author:
        ap.error("preflight needs --author <github login>, or --offline")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
