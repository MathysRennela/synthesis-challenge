"""Result levels for the Synthesis Challenge.

Every comparison is exact integer arithmetic on (t_count, t_depth, ancillas).

- A **valid entry** passed the verifier.
- A **frontier entry** is a valid entry that no other listed entry (baseline or
  valid submission) strictly dominates. Exact ties are co-leaders.
- A **find** Pareto-dominates (<= on all three objectives) at least one point of
  the current Find-frontier and either cuts T-count or T-depth by at least the
  find bar against that point, or strictly reduces ancillas.

The Find-frontier is the Pareto frontier of the pinned baselines plus the
accepted finds so far. Intermediate frontier entries never join it, so a chain
of sub-bar edits cannot ratchet the bar. Find status depends on the order of
judgment, so `replay` judges merged submissions one at a time in merge order.
A find label computed at PR time is provisional.

Board structure: within a task, the boards are nested cells
`ancillas <= k`, one for each k from 0 to the task's ancilla cap. Each cell
shows the Pareto frontier of its entries, sorted by T-count. Since ancillas are
a frontier axis, a cell's frontier is always a subset of the task's frontier.
Cells are a view only: finds are judged once per task, and a find records every
axis on which it clears the bar (`advances_by`).
"""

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
    """The find bar as an exact Fraction. A float is refused: 0.05 is not exactly 1/20."""
    if isinstance(bar, float):
        raise TypeError("the find bar must be exact: pass a string such as \"0.05\" or a Fraction, not a float")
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


def _cleared_axes(new, old, bar: Fraction):
    """Axes on which `new` clears the find bar against `old`, assuming new weakly dominates old."""
    t_new, d_new, a_new = new
    t_old, d_old, a_old = old
    axes = []
    if _cuts_by_bar(t_new, t_old, bar):
        axes.append(("t_count", f"T-count {t_new} <= {1 - bar} x {t_old}"))
    if _cuts_by_bar(d_new, d_old, bar):
        axes.append(("t_depth", f"T-depth {d_new} <= {1 - bar} x {d_old}"))
    if a_new < a_old:
        axes.append(("ancillas", f"ancillas {a_new} < {a_old}"))
    return axes


def find_verdict(candidate: dict, find_frontier, bar: Fraction):
    """Judge a candidate against the Find-frontier.

    Returns {"is_find", "witness", "reason", "advances_by", "witnesses"}.
    `advances_by` lists, in OBJECTIVES order, every axis on which the candidate
    clears the bar against some Find-frontier point it weakly dominates;
    `witnesses` maps each of those axes to the first such point, so every listed
    axis has its own supporting point. `witness` is the point that clears the
    most axes (the first one on a tie), and `reason` gives its first cleared axis.
    """
    bar = exact_bar(bar)
    if not candidate.get("passed"):
        return {"is_find": False, "witness": None, "reason": "not a valid entry", "advances_by": []}
    new = vector(candidate)
    witness, reason, best, witnesses = None, None, 0, {}
    for point in find_frontier:
        old = vector(point)
        if not weakly_dominates(new, old):
            continue
        axes = _cleared_axes(new, old, bar)
        pid = point.get("submission_id", "unknown")
        if len(axes) > best:
            witness, reason, best = pid, axes[0][1], len(axes)
        for a, _ in axes:
            witnesses.setdefault(a, pid)
    if witness is None:
        return {"is_find": False, "witness": None, "advances_by": [], "witnesses": {},
                "reason": "does not clear the find bar against any Find-frontier point"}
    return {"is_find": True, "witness": witness, "reason": reason,
            "advances_by": [a for a in OBJECTIVES if a in witnesses],
            "witnesses": {a: witnesses[a] for a in OBJECTIVES if a in witnesses}}


def find_witness(candidate: dict, find_frontier, bar: Fraction):
    """Return (is_find, witness_id, reason) for a passed candidate."""
    v = find_verdict(candidate, find_frontier, bar)
    return v["is_find"], v["witness"], v["reason"]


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


def replay(baselines, merged, bar):
    """Judge merged submissions for one task in merge order.

    `baselines` are the pinned baseline receipts. `merged` are submission
    receipts in merge order. Submission ids must be unique across both, since
    levels are keyed by them; a duplicate raises ValueError. Returns
    (levels, find_frontier), where `levels`
    maps submission_id to {"level", "find_witness", "find_reason", "advances_by"} and
    "level" is one of "invalid", "valid", "frontier" or "find". A find keeps
    its level even if later entries beat it; "frontier" is computed on the
    final state of the board. Only a scored task has finds: an entry whose
    receipt gives another task_role (the smoke task) is judged for validity
    and the frontier, never as a find.
    """
    ids = [e.get("submission_id") for e in list(baselines) + list(merged)]
    if any(not isinstance(i, str) for i in ids):
        raise ValueError("every baseline and merged entry needs a string submission_id")
    dups = sorted({i for i in ids if ids.count(i) > 1})
    if dups:
        raise ValueError(f"duplicate submission_id in replay: {dups}")
    bar = exact_bar(bar)
    accepted = [b for b in baselines if b.get("passed")]
    levels = {}
    for entry in merged:
        sid = entry["submission_id"]
        if not entry.get("passed"):
            levels[sid] = {"level": "invalid", "find_witness": None, "find_reason": None, "advances_by": []}
            continue
        if entry.get("task_role", "scored") != "scored":
            levels[sid] = {"level": "valid", "find_witness": None, "advances_by": [], "witnesses": {},
                           "find_reason": f"no finds on a {entry['task_role']} task"}
            continue
        v = find_verdict(entry, pareto_frontier(accepted), bar)
        if v["is_find"]:
            accepted.append(entry)
        levels[sid] = {"level": "find" if v["is_find"] else "valid", "find_witness": v["witness"],
                       "find_reason": v["reason"], "advances_by": v["advances_by"], "witnesses": v["witnesses"]}

    listed = [b for b in baselines if b.get("passed")] + [e for e in merged if e.get("passed")]
    on_frontier = {id(e) for e in pareto_frontier(listed)}
    for entry in merged:
        lv = levels[entry["submission_id"]]
        if lv["level"] == "valid" and id(entry) in on_frontier:
            lv["level"] = "frontier"
    return levels, pareto_frontier(accepted)
