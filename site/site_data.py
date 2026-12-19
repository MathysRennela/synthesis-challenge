"""Board data: every submission re-verified and each task's levels replayed in merge order.

Nothing here trusts a figure a submission declares about itself. Each entry's
resources and verdict come from the trusted verifier, run on the committed
circuit; the envelope supplies only who submitted it, the declared method and
provenance, which the pages label as such.
"""

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
import frontier  # noqa: E402
import verify  # noqa: E402

LEVELS = ("invalid", "valid", "record", "significant_record")


def _to_utc_z(iso_str: str) -> str:
    dt = datetime.fromisoformat(iso_str.strip())
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_submission_history(root: pathlib.Path):
    """Return (order, times) from main's first-parent git history.

    `order` is submission ids in the order their directories first appeared on
    this branch, oldest first. `times` maps each submission id to
    {"merged_at": ..., "circuit_changed_at": ...} as ISO 8601 UTC Z strings,
    where `merged_at` is the first-parent commit time on this branch (clamped
    non-decreasing against clock skew) and `circuit_changed_at` is the latest
    commit touching `submissions/<id>/circuit.txt` reachable from that merge
    commit (clamped to <= `merged_at`).

    Outside a git checkout (a test tree) both are empty and ids sort by name;
    a git failure inside a checkout fails the build.
    """
    if not (root / ".git").exists():
        return [], {}
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--first-parent", "--diff-merges=first-parent", "--no-renames",
         "--reverse", "--diff-filter=A", "--name-only", "--format=COMMIT %H %cI", "--", "submissions/*/submission.json"],
        check=True, capture_output=True, text=True).stdout
    order = []
    commit_of = {}
    merged_raw = {}
    cur_sha, cur_time = None, None
    for line in out.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("COMMIT "):
            _, cur_sha, cur_time = s.split(" ", 2)
            continue
        parts = s.split("/")
        if len(parts) == 3 and parts[0] == "submissions" and parts[1] not in commit_of:
            sid = parts[1]
            order.append(sid)
            commit_of[sid] = cur_sha
            merged_raw[sid] = _to_utc_z(cur_time)

    times = {}
    prev_merged = None
    for sid in order:
        m_at = merged_raw[sid]
        if prev_merged is not None and m_at < prev_merged:
            m_at = prev_merged
        prev_merged = m_at
        sha = commit_of[sid]
        c_out = subprocess.run(
            ["git", "-C", str(root), "log", "-1", "--format=%cI", sha, "--", f"submissions/{sid}/circuit.txt"],
            check=True, capture_output=True, text=True).stdout.strip()
        c_at = _to_utc_z(c_out) if c_out else m_at
        if c_at > m_at:
            c_at = m_at
        times[sid] = {"merged_at": m_at, "circuit_changed_at": c_at}
    return order, times


def _git_added_order(root: pathlib.Path):
    order, _ = _git_submission_history(root)
    return order


def _receipt_cache_key(d: pathlib.Path, sid: str, vhashes: dict):
    """Content-addressed cache key for one submission directory, or None if not regular files."""
    circ = d / verify.CIRCUIT_FILE
    env = d / verify.ENVELOPE_FILE
    if d.is_symlink() or circ.is_symlink() or env.is_symlink() or not circ.is_file() or not env.is_file():
        return None
    payload = {
        "v": 1,
        "sid": sid,
        "circuit_sha256": verify.sha256_file(circ),
        "envelope_sha256": verify.sha256_file(env),
        "evaluator_sha256": vhashes,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _read_cached_receipt(cache_path: pathlib.Path):
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and "passed" in data else None
    except (OSError, ValueError):
        return None


def _write_cached_receipt(cache_path: pathlib.Path, receipt: dict):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(cache_path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(receipt, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp_name, cache_path)
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _verify_dir_worker(path_str: str):
    d = pathlib.Path(path_str)
    return d.name, verify.verify_submission_dir(d)


def _resolve_jobs(jobs) -> int:
    if jobs is None:
        return 1
    if jobs == 0:
        return max(1, os.cpu_count() or 1)
    return max(1, int(jobs))


def load_board(root=ROOT, *, cache_dir=None, jobs=None):
    """Verify every submission under `root` and replay each task's levels, in merge order.

    `cache_dir` (or `$SYNTH_BOARD_CACHE`) enables content-addressed receipt
    memoization keyed on each entry's files and the trusted verifier closure.
    `jobs` controls multiprocessing (`1` = sequential, `0` = auto CPU count).
    """
    root = pathlib.Path(root)
    if cache_dir is None:
        env_cache = os.environ.get("SYNTH_BOARD_CACHE")
        cache_dir = pathlib.Path(env_cache) if env_cache else None
    else:
        cache_dir = pathlib.Path(cache_dir)

    suite = verify.load_suite()
    vhashes = verify.verifier_hashes()
    baseline_ids = set(suite["baselines"])

    candidates = []
    for d in sorted((root / "submissions").glob("*/")):
        if not (d / verify.ENVELOPE_FILE).is_file():
            continue
        sid = d.name
        if not verify.SUBMISSION_ID_RE.fullmatch(sid):
            continue  # never mergeable, and its name would break links
        candidates.append((sid, d))

    receipts = {}
    cache_paths = {}
    to_verify = []
    for sid, d in candidates:
        if cache_dir is not None:
            key = _receipt_cache_key(d, sid, vhashes)
            if key is not None:
                cp = cache_dir / f"{key}.json"
                cache_paths[sid] = cp
                hit = _read_cached_receipt(cp)
                if hit is not None:
                    receipts[sid] = hit
                    continue
        to_verify.append((sid, d))

    workers = _resolve_jobs(jobs)
    if workers > 1 and len(to_verify) > 1:
        with ProcessPoolExecutor(max_workers=min(workers, len(to_verify))) as pool:
            for sid, receipt in pool.map(_verify_dir_worker, [str(d) for _, d in to_verify]):
                receipts[sid] = receipt
                if sid in cache_paths:
                    _write_cached_receipt(cache_paths[sid], receipt)
    else:
        for sid, d in to_verify:
            receipt = verify.verify_submission_dir(d)
            receipts[sid] = receipt
            if sid in cache_paths:
                _write_cached_receipt(cache_paths[sid], receipt)

    entries = {}
    for sid, d in candidates:
        receipt = receipts[sid]
        raw = verify._read_regular(d / verify.ENVELOPE_FILE, verify.MAX_ENVELOPE_BYTES, verify.ENVELOPE_FILE)
        try:
            env = {} if isinstance(raw, str) else verify.parse_strict_json(raw)
        except (ValueError, RecursionError):
            env = {}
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
        }

    missing = sorted(s for s in baseline_ids if s not in entries or not entries[s]["receipt"].get("passed"))
    if missing:
        raise ValueError(f"baselines missing or failing verification: {missing}; the board would have no "
                         "significance frontier")
    git_order, git_times = _git_submission_history(root)
    order = {s: i for i, s in enumerate(git_order)}
    merged_ids = sorted((s for s in entries if not entries[s]["baseline"]),
                        key=lambda s: (order.get(s, len(order)), s))
    for i, sid in enumerate(merged_ids):
        entries[sid]["merge_index"] = i
        if sid in git_times:
            entries[sid]["merged_at"] = git_times[sid]["merged_at"]
            entries[sid]["circuit_changed_at"] = git_times[sid]["circuit_changed_at"]

    bar = suite["significance_bar"]
    tasks = {}
    for t in suite["tasks"]:
        tid = t["id"]
        task, _ = verify.load_task(tid)
        bases = [entries[s] for s in sorted(baseline_ids) if s in entries and entries[s]["task_id"] == tid]
        subs = [entries[s] for s in merged_ids if entries[s]["task_id"] == tid]
        use_times = bool(subs) and all("merged_at" in e and "circuit_changed_at" in e for e in subs)

        def as_entry(e, include_times=False):
            r = dict(e["receipt"])
            r["submission_id"] = e["id"]
            if include_times:
                r["merged_at"] = e["merged_at"]
                r["circuit_changed_at"] = e["circuit_changed_at"]
            return r

        levels, sig_frontier = frontier.replay(
            [as_entry(e) for e in bases],
            [as_entry(e, include_times=use_times) for e in subs],
            bar,
        )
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
    return {"suite": suite, "tasks": tasks, "entries": entries, "merged_order": merged_ids}


def best(task_board, axis):
    """The lowest value of a ranked axis among the task's passed entries, or None."""
    vals = [e["receipt"]["resources"][axis] for e in task_board["baselines"] + task_board["submissions"]
            if e["receipt"].get("passed")]
    return min(vals) if vals else None
