"""Board data: every submission re-verified and each task's levels replayed in merge order.

Nothing here trusts a figure a submission declares about itself. Each entry's
resources and verdict come from the trusted verifier, run on the committed
circuit; the envelope supplies only who submitted it, the declared method and
provenance, which the pages label as such.
"""

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import os
import pathlib
import platform
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
import frontier  # noqa: E402
import frontmatter  # noqa: E402  the fieldnote parser the prose check binds authors with
import verify  # noqa: E402

LEVELS = ("invalid", "valid", "record", "significant_record")
MAX_NOTE_BYTES = 32 * 1024
HEADROOM_RATIO = 0.98
CLEAN_ANCILLA_TOL = 1e-12

# Verified badges: every badge is computed solely from the trusted verifier's
# receipt, never from a self-reported envelope field. The board re-verifies
# every entry when it is built, so "passes the current verifier" is what
# `passed` already says and is not a badge.
BADGE_INFO = {
    "error-headroom": ("<=0.98 eps", "Verified error upper bound is at most 0.98 of epsilon"),
    "zero-ancilla": ("0 ancillas", "Verified ancilla-free circuit"),
    "clean-ancilla": ("clean ancillas", "Ancillas uncomputed with verified leakage <= 1e-12"),
}


def _real(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def compute_badges(receipt: dict):
    """Return the verified badge slugs `receipt` proves, in BADGE_INFO order.

    error-headroom uses `numerical_upper_bound`, the figure pass/fail compares
    with epsilon (achieved error plus the numerical margin), so it means
    exactly "verified error <= 0.98 epsilon".
    """
    if not receipt.get("passed"):
        return []
    badges = []
    err = receipt.get("error") or {}
    eps = err.get("epsilon_target")
    upper = err.get("numerical_upper_bound")
    if _real(eps) and _real(upper) and eps > 0 and upper <= HEADROOM_RATIO * eps:
        badges.append("error-headroom")
    res = receipt.get("resources") or {}
    anc = res.get("ancillas")
    if anc == 0 and not isinstance(anc, bool):
        badges.append("zero-ancilla")
    elif isinstance(anc, int) and anc > 0:
        leak = err.get("ancilla_leakage")
        if _real(leak) and leak <= CLEAN_ANCILLA_TOL:
            badges.append("clean-ancilla")
    return badges


def _read_note_text(path: pathlib.Path):
    """Read a regular UTF-8 note under MAX_NOTE_BYTES, or None if absent/invalid."""
    raw = verify._read_regular(path, MAX_NOTE_BYTES, path.name)
    if isinstance(raw, str):
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _load_fieldnotes(root: pathlib.Path):
    """Load fieldnotes/*.md (regular files only), newest date/filename first.

    Frontmatter is read by verify/frontmatter.py, the parser the prose check
    binds the author line with. A note whose block that parser refuses (a
    repeated or case-variant key) is not rendered, so the board never credits
    an author the check did not see. A note without frontmatter shows no metadata.
    """
    fdir = root / "fieldnotes"
    if not fdir.is_dir() or fdir.is_symlink():
        return []
    items = []
    for p in sorted(fdir.glob("*.md"), reverse=True):
        if p.name in ("README.md", "TEMPLATE.md"):
            continue
        text = _read_note_text(p)
        if text is None:
            continue
        meta, body, problems = frontmatter.parse(text)
        if problems:
            continue
        meta = dict(meta or {})
        # Credit only a well-formed handle, written as the check reads it.
        login = frontmatter.author_login(meta)
        meta.pop("author", None)
        if login:
            meta["author"] = "@" + login
        items.append({"slug": p.stem, "path": f"fieldnotes/{p.name}", "meta": meta, "body": body})
    items.sort(key=lambda x: (x["meta"].get("date", ""), x["slug"]), reverse=True)
    return items


def _to_utc_z(iso_str: str) -> str:
    dt = datetime.fromisoformat(iso_str.strip())
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_submission_history(root: pathlib.Path):
    """Return (order, times) from main's first-parent git history.

    `order` is submission ids in the order their directories first appeared on
    this branch, oldest first. On main this is merge order: each submission
    arrives in its own merged PR. `times` maps each submission id to
    {"merged_at": ...}, the first-parent commit time on this branch as an
    ISO 8601 UTC Z string, clamped non-decreasing against clock skew.

    Only main's first-parent history counts, so a PR branch's own commit dates,
    which a contributor controls, never order or time anything. For that reason
    no `circuit_changed_at` is derived from git: the replay stays untimed until
    a source the contributor cannot write exists. Renames are not followed, so a
    moved directory counts from when it appeared under its name.

    Outside a git checkout (a test tree) both are empty and ids sort by name;
    a git failure inside a checkout fails the build.
    """
    if not (root / ".git").exists():
        return [], {}
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--first-parent", "--diff-merges=first-parent", "--no-renames",
         "--reverse", "--diff-filter=A", "--name-only", "--format=COMMIT %cI", "--", "submissions/*/submission.json"],
        check=True, capture_output=True, text=True).stdout
    order = []
    times = {}
    cur_time = None
    prev_merged = None
    for line in out.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("COMMIT "):
            cur_time = _to_utc_z(s.split(" ", 1)[1])
            if prev_merged is not None and cur_time < prev_merged:
                cur_time = prev_merged
            prev_merged = cur_time
            continue
        parts = s.split("/")
        if len(parts) == 3 and parts[0] == "submissions" and parts[1] not in times:
            sid = parts[1]
            order.append(sid)
            times[sid] = {"merged_at": cur_time}
    return order, times


def _git_added_order(root: pathlib.Path):
    order, _ = _git_submission_history(root)
    return order


def _memo_environment(root: pathlib.Path) -> dict:
    """What, beyond the verifier files, can change a receipt: the lockfile and the runtime that ran it."""
    lock = root / "uv.lock"
    if not lock.is_file():
        lock = ROOT / "uv.lock"
    return {
        "uv_lock_sha256": verify.sha256_file(lock) if lock.is_file() else None,
        "python": platform.python_version(),
        "machine": platform.machine(),
        "numpy": version("numpy"),
        "scipy": version("scipy"),
    }


def _receipt_cache_key(d: pathlib.Path, sid: str, vhashes: dict, menv: dict):
    """Content-addressed cache key for one submission directory, or None if not regular files.

    Returns (key, circuit_sha256).
    """
    circ = d / verify.CIRCUIT_FILE
    env = d / verify.ENVELOPE_FILE
    if d.is_symlink() or circ.is_symlink() or env.is_symlink() or not circ.is_file() or not env.is_file():
        return None
    circuit_sha = verify.sha256_file(circ)
    payload = {
        "v": 2,
        "sid": sid,
        "circuit_sha256": circuit_sha,
        "envelope_sha256": verify.sha256_file(env),
        "evaluator_sha256": vhashes,
        "environment": menv,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest(), circuit_sha


def _read_cached_receipt(cache_path: pathlib.Path, *, circuit_sha: str, vhashes: dict, menv: dict):
    """A memoized receipt, or None unless it was computed for these exact inputs.

    The key already covers them; the receipt's own hashes and environment are
    checked as well, so a stale or misplaced memo file is never served.
    """
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or "passed" not in data:
        return None
    if data.get("evaluator_sha256") != vhashes:
        return None
    if data.get("artifact_sha256") not in (None, circuit_sha):
        return None
    renv = data.get("environment")
    if renv is not None and any(renv.get(k) != menv[k] for k in ("python", "machine", "numpy", "scipy")):
        return None
    return data


def _write_cached_receipt(cache_path: pathlib.Path, receipt: dict):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(cache_path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(receipt, fh, indent=1)  # key order is what the pages render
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
    memoization keyed on each entry's files, the trusted verifier closure,
    uv.lock and the Python, numpy and scipy versions.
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
    menv = _memo_environment(root) if cache_dir is not None else None
    baseline_ids = set(suite["baselines"])
    notes_dir = root / "notes"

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
            keyed = _receipt_cache_key(d, sid, vhashes, menv)
            if keyed is not None:
                key, circuit_sha = keyed
                cp = cache_dir / f"{key}.json"
                cache_paths[sid] = cp
                hit = _read_cached_receipt(cp, circuit_sha=circuit_sha, vhashes=vhashes, menv=menv)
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
        note_md = None
        if notes_dir.is_dir() and not notes_dir.is_symlink():
            note_md = _read_note_text(notes_dir / f"{sid}.md")
        entries[sid] = {
            "id": sid,
            "receipt": receipt,
            "envelope": env,
            "baseline": sid in baseline_ids,
            "task_id": task_id,
            "badges": compute_badges(receipt),
            "note_md": note_md,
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
            return r

        # Untimed replay: merge order alone decides what each entry is measured
        # against, since no contributor-proof circuit_changed_at exists yet.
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
    return {
        "suite": suite,
        "tasks": tasks,
        "entries": entries,
        "merged_order": merged_ids,
        "fieldnotes": _load_fieldnotes(root),
    }


def best(task_board, axis):
    """The lowest value of a ranked axis among the task's passed entries, or None."""
    vals = [e["receipt"]["resources"][axis] for e in task_board["baselines"] + task_board["submissions"]
            if e["receipt"].get("passed")]
    return min(vals) if vals else None
