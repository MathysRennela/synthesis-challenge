"""Board data: every submission re-verified and each task's levels replayed in merge order.

Nothing here trusts a figure a submission declares about itself. Each entry's
resources and verdict come from the trusted verifier, run on the committed
circuit; the envelope supplies only who submitted it, the declared method and
provenance, which the pages label as such.
"""

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
import frontier  # noqa: E402
import verify  # noqa: E402

LEVELS = ("invalid", "valid", "record", "significant_record")
MAX_NOTE_BYTES = 32 * 1024
HEADROOM_RATIO = 0.98
CLEAN_ANCILLA_TOL = 1e-12

# Verified badges: every badge is computed solely from the trusted verifier's
# receipt and suite pins, never from a self-reported envelope field.
BADGE_INFO = {
    "verified-current": ("verified", "Verified passing by the current pinned verifier and suite"),
    "error-headroom": ("<=0.98 eps", "Verified error is at most 0.98 of epsilon"),
    "zero-ancilla": ("0 ancillas", "Verified ancilla-free circuit"),
    "clean-ancilla": ("clean ancillas", "Ancillas uncomputed with verified leakage <= 1e-12"),
}
_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


def compute_badges(receipt: dict, suite: dict, vhashes: dict):
    """Return sorted list of verified badge slugs proved by `receipt`."""
    if not receipt.get("passed"):
        return []
    badges = []
    if (
        receipt.get("evaluator_sha256") == vhashes
        and receipt.get("manifest_sha256") == suite.get("tasks_manifest_sha256")
    ):
        badges.append("verified-current")
    err = receipt.get("error") or {}
    eps = err.get("epsilon_target")
    ach = err.get("achieved_error")
    if isinstance(eps, (int, float)) and isinstance(ach, (int, float)) and eps > 0 and ach <= HEADROOM_RATIO * eps:
        badges.append("error-headroom")
    res = receipt.get("resources") or {}
    anc = res.get("ancillas")
    if anc == 0:
        badges.append("zero-ancilla")
    elif isinstance(anc, int) and anc > 0:
        leak = err.get("ancilla_leakage")
        if isinstance(leak, (int, float)) and leak <= CLEAN_ANCILLA_TOL:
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
    """Load fieldnotes/*.md (regular files only), newest filename/date first."""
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
        meta, body = {}, text
        m = _FRONTMATTER_RE.match(text)
        if m:
            for line in m.group(1).splitlines():
                k, sep, v = line.partition(":")
                if sep and k.strip():
                    meta[k.strip().lower()] = v.strip().strip("\"'")
            body = m.group(2)
        items.append({"slug": p.stem, "path": f"fieldnotes/{p.name}", "meta": meta, "body": body})
    items.sort(key=lambda x: (x["meta"].get("date", ""), x["slug"]), reverse=True)
    return items


def _git_added_order(root: pathlib.Path):
    """Submission ids in the order their directories first appeared on this branch, oldest first.

    On main this is merge order: each submission arrives in its own merged PR.
    Only main's first-parent history counts, so a PR branch's own commit dates,
    which a contributor controls, never order anything; renames are not
    followed, so a moved directory counts from when it appeared under its name.
    Outside a git checkout (a test tree) the order is empty and ids sort by name;
    a git failure inside a checkout fails the build.
    """
    if not (root / ".git").exists():
        return []
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--first-parent", "--diff-merges=first-parent", "--no-renames",
         "--reverse", "--diff-filter=A", "--name-only", "--format=", "--", "submissions/*/submission.json"],
        check=True, capture_output=True, text=True).stdout
    order = []
    for line in out.splitlines():
        parts = line.strip().split("/")
        if len(parts) == 3 and parts[0] == "submissions" and parts[1] not in order:
            order.append(parts[1])
    return order


def load_board(root=ROOT):
    """Verify every submission under `root` and replay each task's levels, in merge order."""
    root = pathlib.Path(root)
    suite = verify.load_suite()
    vhashes = verify.verifier_hashes()
    baseline_ids = set(suite["baselines"])
    notes_dir = root / "notes"
    entries = {}
    for d in sorted((root / "submissions").glob("*/")):
        if not (d / verify.ENVELOPE_FILE).is_file():
            continue
        sid = d.name
        if not verify.SUBMISSION_ID_RE.fullmatch(sid):
            continue  # never mergeable, and its name would break links
        receipt = verify.verify_submission_dir(d)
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
            "badges": compute_badges(receipt, suite, vhashes),
            "note_md": note_md,
        }

    missing = sorted(s for s in baseline_ids if s not in entries or not entries[s]["receipt"].get("passed"))
    if missing:
        raise ValueError(f"baselines missing or failing verification: {missing}; the board would have no "
                         "significance frontier")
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
