"""Board data: every submission re-verified, merge times attached, levels replayed per task.

Nothing here trusts a figure a submission declares about itself. Each entry's
resources and verdict come from the trusted verifier, run on the committed
circuit; the envelope supplies only who submitted it, the declared method and
provenance, which the pages label as such.
"""

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
import frontier  # noqa: E402
import verify  # noqa: E402

LEVELS = ("invalid", "valid", "record", "significant_record")


def _git_added_order(root: pathlib.Path):
    """Submission ids in the order their directories first appeared on this branch.

    Used only when no merge times are given (a local build): it is the merge
    order of the branch's history, oldest first.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--reverse", "--diff-filter=A", "--name-only", "--format=",
             "--", "submissions/*/submission.json"],
            check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    order = []
    for line in out.splitlines():
        parts = line.strip().split("/")
        if len(parts) == 3 and parts[0] == "submissions" and parts[1] not in order:
            order.append(parts[1])
    return order


def load_board(root=ROOT, times=None):
    """Verify every submission under `root` and replay each task's levels.

    `times` maps a submission id to {"merged_at", "circuit_changed_at", "pr"}
    for merged non-baseline entries (see fetch_times.py). Without it, entries
    are ordered by git history and judged serially.
    """
    root = pathlib.Path(root)
    suite = verify.load_suite()
    baseline_ids = set(suite["baselines"])
    entries = {}
    for d in sorted((root / "submissions").glob("*/")):
        if not (d / verify.ENVELOPE_FILE).is_file():
            continue
        receipt = verify.verify_submission_dir(d)
        try:
            env = json.loads((d / verify.ENVELOPE_FILE).read_text())
        except (OSError, ValueError):
            env = {}
        sid = d.name
        env = env if isinstance(env, dict) else {}
        # A submission rejected before its task was loaded still belongs on that
        # task's page, as invalid: take the task it declares, if it is a known one.
        task_id = receipt.get("task_id")
        declared = env.get("task_ids")
        if task_id is None and isinstance(declared, list) and declared and isinstance(declared[0], str):
            task_id = declared[0].partition("@")[0]
        if task_id not in {t["id"] for t in suite["tasks"]}:
            task_id = None
        entries[sid] = {
            "id": sid,
            "receipt": receipt,
            "envelope": env,
            "baseline": sid in baseline_ids,
            "task_id": task_id,
            "times": (times or {}).get(sid),
        }

    if times:
        merged_ids = sorted((s for s in entries if not entries[s]["baseline"] and s in times),
                            key=lambda s: (times[s]["merged_at"], s))
        unmerged = [s for s in entries if not entries[s]["baseline"] and s not in times]
        if unmerged:
            raise ValueError(f"no merge times for {unmerged}: fetch_times.py must cover every entry")
    else:
        order = {s: i for i, s in enumerate(_git_added_order(root))}
        merged_ids = sorted((s for s in entries if not entries[s]["baseline"]),
                            key=lambda s: (order.get(s, len(order)), s))
    for i, sid in enumerate(merged_ids):
        entries[sid]["merge_index"] = i

    bar = suite["significance_bar"]
    tasks = {}
    for t in suite["tasks"]:
        tid = t["id"]
        task, _ = verify.load_task(tid)
        bases = [entries[s] for s in sorted(baseline_ids) if s in entries and entries[s]["task_id"] == tid]
        subs = [entries[s] for s in merged_ids if entries[s]["task_id"] == tid]

        def as_entry(e):
            r = dict(e["receipt"])
            r["submission_id"] = e["id"]
            if times and not e["baseline"]:
                r["merged_at"] = e["times"]["merged_at"]
                r["circuit_changed_at"] = e["times"]["circuit_changed_at"]
            return r

        levels, sig_frontier = frontier.replay([as_entry(e) for e in bases], [as_entry(e) for e in subs], bar)
        listed = [as_entry(e) for e in bases + subs if e["receipt"].get("passed")]
        on_frontier = {e["submission_id"] for e in frontier.pareto_frontier(listed)}
        for e in bases:
            e["level"] = "record" if e["id"] in on_frontier else ("valid" if e["receipt"].get("passed")
                                                                  else "invalid")
            e["board_advancing"] = False
            e["significance"] = None
        for e in subs:
            lv = levels[e["id"]]
            e["level"] = lv["level"]
            e["board_advancing"] = lv["board_advancing"]
            e["significance"] = lv
        cells = frontier.cell_frontiers(listed, task["max_ancillas"])
        tasks[tid] = {
            "id": tid,
            "task": task,
            "meta": t,
            "baselines": bases,
            "submissions": subs,
            "frontier": [e["submission_id"] for e in frontier.board_order(frontier.pareto_frontier(listed))],
            "cells": {k: [e["submission_id"] for e in v] for k, v in cells.items()},
            "significance_frontier": [e["submission_id"] for e in sig_frontier],
        }
    stray = [s for s, e in entries.items() if e["task_id"] not in tasks]
    for s in stray:
        entries[s]["level"] = "invalid"
        entries[s]["board_advancing"] = False
        entries[s]["significance"] = None
    return {"suite": suite, "tasks": tasks, "entries": entries, "merged_order": merged_ids,
            "timed": bool(times)}


def best(task_board, axis):
    """The lowest value of a ranked axis among the task's passed entries, or None."""
    vals = [e["receipt"]["resources"][axis] for e in task_board["baselines"] + task_board["submissions"]
            if e["receipt"].get("passed")]
    return min(vals) if vals else None
