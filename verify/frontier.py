"""Result levels for the Synthesis Challenge.

Every comparison is exact integer arithmetic on (t_count, t_depth, ancillas).

- A **valid entry** passed the verifier.
- A **record** is a valid entry on its task's Pareto frontier: no other listed
  entry (baseline or valid submission) strictly dominates it. Exact ties are
  co-records. A record loses that status when a later entry beats it.
- An entry is **board-advancing** if it was a record when it merged and did not
  merely tie an earlier entry, so it moved the Pareto frontier. This is an
  event, not a level: the flag stays after the entry is beaten.
- A **significant record** is board-advancing at merge and clears the bar
  against a point of its significance frontier that fits its ancilla budget
  (that point uses no more ancillas than it does): it cuts T-count by at least
  the bar while T-depth rises by at most the bar, or cuts T-depth by at least
  the bar while T-count rises by at most the bar. Ancilla reductions alone are
  never significant; they show as records in a smaller ancilla cell.

The significance frontier is the Pareto frontier of the pinned baselines plus the
accepted significant records. Intermediate records never join it, so a chain of
sub-bar edits cannot ratchet the bar. An entry is judged against the significant
records that merged before its circuit last changed in its PR, so of two PRs
open together, the one merged first does not raise the bar for the other; the
other must still be board-advancing when it merges. Without those times, `replay`
falls back to judging each entry against every earlier significant record. A
significant record label computed at PR time is provisional.

Board structure: within a task, the boards are nested cells
`ancillas <= k`, one for each k from 0 to the task's ancilla cap. Each cell
shows the Pareto frontier of its entries, sorted by T-count. Since ancillas are
a frontier axis, a cell's frontier is always a subset of the task's frontier.
A significant record records every axis on which it clears the bar
(`advances_by`).
"""

import re
from fractions import Fraction

OBJECTIVES = ("t_count", "t_depth", "ancillas")


def vector(entry: dict):
    """(t_count, t_depth, ancillas) as exact integers. Anything else is refused, never coerced."""
    r = entry["resources"]
    v = tuple(r[k] for k in OBJECTIVES)
    if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in v):
        raise ValueError(f"resources must be non-negative integers, got {v!r}")
    return v


def exact_bar(bar):
    """The significance bar as an exact Fraction. A float is refused: 0.05 is not exactly 1/20."""
    if isinstance(bar, float):
        raise TypeError("the significance bar must be exact: pass a string such as \"0.05\" or a Fraction, not a float")
    return Fraction(bar)


def weakly_dominates(a, b) -> bool:
    """a <= b on every objective (vectors)."""
    return all(x <= y for x, y in zip(a, b))


def dominates(a: dict, b: dict) -> bool:
    """Strict Pareto dominance between entries: <= everywhere, < somewhere."""
    va, vb = vector(a), vector(b)
    return weakly_dominates(va, vb) and va != vb


def pareto_frontier(entries):
    """Passed entries that no other passed entry strictly dominates (ties are kept)."""
    valid = [e for e in entries if e.get("passed")]
    return [e for e in valid if not any(dominates(o, e) for o in valid if o is not e)]


def _cuts_by_bar(new: int, old: int, bar: Fraction) -> bool:
    # new <= (1 - bar) * old, and a strict improvement, in exact arithmetic.
    return new < old and Fraction(new) <= (1 - bar) * old


def _within_bar(new: int, old: int, bar: Fraction) -> bool:
    # new <= (1 + bar) * old: the axis not being improved may rise by at most the bar.
    return Fraction(new) <= (1 + bar) * old


def fits_budget(new, old) -> bool:
    """`old` is a fair witness for `new`: it uses no more ancillas."""
    return old[2] <= new[2]


def _cleared_axes(new, old, bar: Fraction):
    """Axes on which `new` clears the significance bar against `old` (a point that fits its budget)."""
    t_new, d_new, _ = new
    t_old, d_old, _ = old
    axes = []
    if _cuts_by_bar(t_new, t_old, bar) and _within_bar(d_new, d_old, bar):
        axes.append(("t_count", f"T-count {t_new} <= {1 - bar} x {t_old} with T-depth {d_new} <= {1 + bar} x {d_old}"))
    if _cuts_by_bar(d_new, d_old, bar) and _within_bar(t_new, t_old, bar):
        axes.append(("t_depth", f"T-depth {d_new} <= {1 - bar} x {d_old} with T-count {t_new} <= {1 + bar} x {t_old}"))
    return axes


def significance_verdict(candidate: dict, significance_frontier, bar: Fraction):
    """Whether a candidate clears the bar against the significance frontier.

    This is the bar only: `replay` also requires a significant record to be
    board-advancing when it merges.

    Returns {"is_significant", "witness", "reason", "advances_by", "witnesses"}.
    `advances_by` lists, in OBJECTIVES order, every axis on which the candidate
    clears the bar against some significance frontier point that fits its budget;
    `witnesses` maps each of those axes to the first such point, so every listed
    axis has its own supporting point. `witness` is the point that clears the
    most axes (the first one on a tie), and `reason` gives its first cleared axis.
    """
    bar = exact_bar(bar)
    if not candidate.get("passed"):
        return {"is_significant": False, "witness": None, "reason": "not a valid entry", "advances_by": []}
    new = vector(candidate)
    witness, reason, best, witnesses = None, None, 0, {}
    for point in significance_frontier:
        old = vector(point)
        if not fits_budget(new, old):
            continue
        axes = _cleared_axes(new, old, bar)
        pid = point.get("submission_id", "unknown")
        if len(axes) > best:
            witness, reason, best = pid, axes[0][1], len(axes)
        for a, _ in axes:
            witnesses.setdefault(a, pid)
    if witness is None:
        return {"is_significant": False, "witness": None, "advances_by": [], "witnesses": {},
                "reason": "does not clear the significance bar against any significance frontier point "
                          "that fits its ancilla budget"}
    return {"is_significant": True, "witness": witness, "reason": reason,
            "advances_by": [a for a in OBJECTIVES if a in witnesses],
            "witnesses": {a: witnesses[a] for a in OBJECTIVES if a in witnesses}}


def significance_witness(candidate: dict, significance_frontier, bar: Fraction):
    """Return (is_significant, witness_id, reason) for a passed candidate."""
    v = significance_verdict(candidate, significance_frontier, bar)
    return v["is_significant"], v["witness"], v["reason"]


def board_order(entries):
    """Default board sort: T-count, then T-depth, ancillas and submission id. It never ranks."""
    return sorted(entries, key=lambda e: (*vector(e), e.get("submission_id", "")))


def cell_frontiers(entries, max_ancillas: int):
    """Nested ancilla cells of one task: {k: frontier of passed entries with ancillas <= k}.

    An entry competes in every cell whose budget it meets. Each frontier is in
    board order.
    """
    valid = [e for e in entries if e.get("passed")]
    return {k: board_order(pareto_frontier([e for e in valid if vector(e)[2] <= k]))
            for k in range(max_ancillas + 1)}


def board_advancing(entry, listed):
    """True if `entry` moves the Pareto frontier of `listed`: nothing there weakly dominates it.

    An exact tie with a listed entry is weakly dominated, so a co-record joins
    the frontier without advancing it.
    """
    v = vector(entry)
    return not any(weakly_dominates(vector(e), v) for e in listed)


TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def _check_times(merged):
    """Either every merged entry carries `merged_at` and `circuit_changed_at`, or none does.

    Times are ISO 8601 UTC with a Z suffix, so they compare as strings. Merge
    times must not decrease along `merged`, and a circuit cannot change after
    its own merge.
    """
    keys = ("merged_at", "circuit_changed_at")
    has = [all(k in e for k in keys) for e in merged]
    if not any(has):
        return False
    if not all(has):
        raise ValueError("either every merged entry has merged_at and circuit_changed_at, or none does")
    for e in merged:
        for k in keys:
            if not (isinstance(e[k], str) and TIMESTAMP_RE.fullmatch(e[k])):
                raise ValueError(f"{e['submission_id']}: {k} must be an ISO 8601 UTC time like 2026-12-19T14:05:00Z")
        if e["circuit_changed_at"] > e["merged_at"]:
            raise ValueError(f"{e['submission_id']}: its circuit changed after it merged")
    if any(a["merged_at"] > b["merged_at"] for a, b in zip(merged, merged[1:])):
        raise ValueError("merged entries must be in merge order")
    return True


def replay(baselines, merged, bar):
    """Judge merged submissions for one task in merge order.

    `baselines` are the pinned baseline receipts. `merged` are submission
    receipts in merge order. If they carry `merged_at` and `circuit_changed_at`,
    each entry's significance frontier is the baselines plus the significant
    records that merged before its circuit last changed; otherwise, every
    earlier significant record. Board-advancing is always judged against every
    entry listed before it. Submission ids must be unique across both, since
    levels are keyed by them; a duplicate raises ValueError. Returns
    (levels, significance_frontier), where `levels` maps submission_id to
    {"level", "board_advancing", "significance_witness", "reason", "advances_by"}
    and "level" is one of "invalid", "valid", "record" or "significant_record".
    A significant record keeps its level, and a board-advancing entry its flag,
    even if later entries beat it; "record" is computed on the final state of
    the board. Only a scored task has significant records: an entry whose
    receipt gives another task_role (the smoke task) is judged for validity
    and the frontier, never as a significant record.
    """
    ids = [e.get("submission_id") for e in list(baselines) + list(merged)]
    if any(not isinstance(i, str) for i in ids):
        raise ValueError("every baseline and merged entry needs a string submission_id")
    dups = sorted({i for i in ids if ids.count(i) > 1})
    if dups:
        raise ValueError(f"duplicate submission_id in replay: {dups}")
    bar = exact_bar(bar)
    timed = _check_times(merged)
    base_ok = [b for b in baselines if b.get("passed")]
    accepted = []  # significant records, in merge order
    listed_so_far = list(base_ok)
    levels = {}
    for entry in merged:
        sid = entry["submission_id"]
        if not entry.get("passed"):
            levels[sid] = {"level": "invalid", "board_advancing": False, "significance_witness": None,
                           "reason": None, "advances_by": []}
            continue
        advancing = board_advancing(entry, listed_so_far)
        listed_so_far.append(entry)
        if entry.get("task_role", "scored") != "scored":
            levels[sid] = {"level": "valid", "board_advancing": advancing, "significance_witness": None,
                           "advances_by": [], "witnesses": {},
                           "reason": f"no significant records on a {entry['task_role']} task"}
            continue
        seen = [a for a in accepted if not timed or a["merged_at"] < entry["circuit_changed_at"]]
        v = significance_verdict(entry, pareto_frontier(base_ok + seen), bar)
        significant = v["is_significant"] and advancing
        if significant:
            accepted.append(entry)
        reason = v["reason"] if advancing or not v["is_significant"] else \
            "clears the bar but did not advance the Pareto frontier when it merged"
        levels[sid] = {"level": "significant_record" if significant else "valid",
                       "board_advancing": advancing, "significance_witness": v["witness"] if significant else None,
                       "reason": reason, "advances_by": v["advances_by"] if significant else [],
                       "witnesses": v["witnesses"] if significant else {}}

    listed = base_ok + [e for e in merged if e.get("passed")]
    on_frontier = {id(e) for e in pareto_frontier(listed)}
    for entry in merged:
        lv = levels[entry["submission_id"]]
        if lv["level"] == "valid" and id(entry) in on_frontier:
            lv["level"] = "record"
    return levels, pareto_frontier(base_ok + accepted)
