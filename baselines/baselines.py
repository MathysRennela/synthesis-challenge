"""Pinned Clifford+T baselines for the Synthesis Challenge.

Second-order (symmetric) Trotter with Ross-Selinger rotation synthesis
(gridsynth, via pygridsynth), in three variants:

  trotter2-gridsynth          term-ordered: terms in task-file order
  trotter2-gridsynth-grouped  commuting-group: terms partitioned greedily into
                              mutually commuting groups, groups in a fixed order,
                              and each group scheduled as qubit-disjoint layers
                              with balanced CNOT trees (lower T-depth)
  trotter2-gridsynth-fanout   controlled tasks only: the grouped variant with the
                              control fanned out onto clean ancillas so that
                              controlled gadgets in one layer run in parallel,
                              then uncomputed back to |0>

Each variant is tuned against the pinned verifier. For every Trotter step count
it finds the global per-rotation precision that gives the cheapest circuit with
eps_op + margin <= eps: a bisection on a fixed grid and a log-space refinement
find the loosest passing point, and a scan of looser precisions beyond it
keeps any cheaper point that also passes. Passing is not monotone in the
precision, because gridsynth's output is discrete, so a looser precision can
pass where a tighter one just failed. A point counts as passing only with
headroom: its verified error must be at most MAX_ERROR_OVER_EPSILON (0.98) of
eps, so floating-point differences across platforms cannot flip it. The tuner
keeps the passing (steps, precision) with the lowest T-count, then T-depth. Setting precision from an analytic
bound instead (eps / N per rotation) would leave most of the error budget
unused, and re-tuning the baseline's own precision would then be a significant record.

Each tuned baseline is written as an ordinary submission,
submissions/baseline-<task>-<variant>/, with circuit.txt and a submission.json
that sets "baseline": true and records the recipe (variant, Trotter steps,
rotation precision, pygridsynth version), the achieved eps_op / eps and the
fraction of Hamiltonian terms whose rotations all synthesize to the identity.
The circuit is committed like any submission; --rebuild checks
that the recipe still reproduces it byte for byte.

    python baselines/baselines.py [--task TASK_ID] [--variant NAME]   # tune and write
    python baselines/baselines.py --rebuild [SUBMISSION_ID ...]       # rebuild and compare
"""

import argparse
import json
import math
import pathlib
import time
from importlib.metadata import version

import sys

import mpmath
import numpy as np

HERE = pathlib.Path(__file__).parent.resolve()
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "verify"))
import verify  # noqa: E402
from hamiltonian import hamiltonian_matrix  # noqa: E402

SUBMISSIONS = ROOT / "submissions"
BASELINE_AUTHOR = "@mathysrennela"
VARIANT_SLUG = {"trotter2-gridsynth": "term-ordered", "trotter2-gridsynth-grouped": "commuting-groups",
                "trotter2-gridsynth-multirate": "multirate", "trotter2-gridsynth-fanout": "ancilla-fanout",
                "trotter2-gridsynth-parity": "parity-ancillas"}
VARIANT_TAGS = {
    "trotter2-gridsynth": ["trotter-product"],
    "trotter2-gridsynth-grouped": ["commuting-groups"],
    "trotter2-gridsynth-multirate": ["commuting-groups", "multirate"],
    "trotter2-gridsynth-fanout": ["commuting-groups", "control-fanout"],
    "trotter2-gridsynth-parity": ["commuting-groups", "parity-ancillas"],
}

INV_1Q = {"H": "H", "X": "X", "Y": "Y", "Z": "Z", "S": "Sdg", "Sdg": "S", "T": "Tdg", "Tdg": "T"}

# Global per-rotation precision grid, loosest first: 4 points per decade. The
# bisection on this grid is followed by REFINE_STEPS of log-space bisection
# between the loosest passing grid point and its failing neighbour, so the
# tuned precision is within about 0.2% of the loosest passing value. One grid
# step is worth about 5% of T-count, the size of the significance bar, so the grid
# alone would leave re-tuning headroom.
PRECISION_GRID = tuple(10.0 ** (-k / 4.0) for k in range(8, 37))  # 1e-2 .. 1e-9
REFINE_STEPS = 7
# Looser precisions tried beyond the refined one, as multiples of it. A point
# that passes and is cheaper replaces it.
LOOSER_SCAN = (1.1, 1.2, 1.3, 1.45, 1.6, 1.8, 2.0, 2.4, 3.0)
MAX_STEPS = 24
# A tuned baseline must pass with room to spare: its verified error is at most
# this fraction of epsilon, so the last digits of a platform's floating point
# cannot move it across the threshold. Recorded in every recipe.
MAX_ERROR_OVER_EPSILON = 0.98
VARIANTS = ("trotter2-gridsynth", "trotter2-gridsynth-grouped", "trotter2-gridsynth-multirate",
            "trotter2-gridsynth-fanout", "trotter2-gridsynth-parity")
# Multirate variant: terms with |c| <= theta * max|c| are applied once, at the
# centre of the symmetric sequence, instead of at every step. theta is tuned
# over this grid.
SMALL_TERM_GRID = (0.01, 0.03, 0.1)
# Tolerance for treating the single-qubit part of H as conserved.
COMMUTATOR_TOL = 1e-9


def applies_to(variant: str, task: dict) -> bool:
    """Whether a variant is built for a task: fan-out needs a control, parity ancillas an uncontrolled task."""
    if variant == "trotter2-gridsynth-fanout":
        return task["controlled"] and task["max_ancillas"] > 0
    if variant == "trotter2-gridsynth-parity":
        return not task["controlled"] and task["max_ancillas"] > 1
    return True


def simplify_1q(seq):
    """Exact local Clifford+T peephole cancellation on a single qubit."""
    out = []
    for g in seq:
        out.append(g)
        while len(out) >= 2:
            a, b = out[-2], out[-1]
            if INV_1Q.get(a) == b:
                out.pop(); out.pop()
            elif a == b and a in ("T", "Tdg"):
                out.pop(); out[-1] = "S" if a == "T" else "Sdg"
            elif a == b and a in ("S", "Sdg"):
                out.pop(); out[-1] = "Z"
            elif (a, b) in (("S", "Z"), ("Z", "S")):
                out.pop(); out[-1] = "Sdg"
            elif (a, b) in (("Sdg", "Z"), ("Z", "Sdg")):
                out.pop(); out[-1] = "S"
            else:
                break
    return tuple(out)


class GridSynth:
    """Rz(theta) = diag(e^{-i theta/2}, e^{i theta/2}) -> Clifford+T, up to global phase.

    Wraps pygridsynth (Ross-Selinger). Returns gate names in time order. Angles
    that are exact multiples of pi/4 use the exact table.
    """

    EXACT = {0: (), 1: ("T",), 2: ("S",), 3: ("S", "T"), 4: ("Z",), 5: ("Z", "T"), 6: ("Sdg",), 7: ("Tdg",)}

    def __init__(self):
        self._cache = {}
        self.calls = 0

    def synthesize_rz(self, theta: float, precision: float):
        th = (theta + math.pi) % (2.0 * math.pi) - math.pi
        key = (round(th, 13), precision)
        if key in self._cache:
            return self._cache[key]
        k = round(th / (math.pi / 4.0))
        if abs(th - k * math.pi / 4.0) < 1e-13:
            seq = self.EXACT[k % 8]
        else:
            from pygridsynth.gridsynth import gridsynth_gates
            self.calls += 1
            word = gridsynth_gates(theta=mpmath.mpf(th), epsilon=mpmath.mpf(precision))
            # The word is an operator product, leftmost gate applied last; W is a
            # global phase and is dropped.
            seq = simplify_1q(tuple(c for c in reversed(word) if c != "W"))
        self._cache[key] = seq
        return seq


# --- Pauli-gadget compilation ---

def _basis_in(pauli: str, q: int):
    if pauli == "X":
        return [["H", q]]
    if pauli == "Y":
        return [["Sdg", q], ["H", q]]
    return []


def _basis_out(pauli: str, q: int):
    if pauli == "X":
        return [["H", q]]
    if pauli == "Y":
        return [["H", q], ["S", q]]
    return []


def pauli_gadget(pstr: str, angle: float, synth, precision: float, *, offset: int = 0,
                 controlled: bool = False, ctrl_qubit: int = 0, balanced_tree: bool = False,
                 stats=None):
    """Compile exp(-i angle/2 P), or its controlled version on `ctrl_qubit`.

    `offset` shifts system qubit i to circuit qubit i + offset. `stats`, if
    given, counts rotations and identity rotations, and records in
    stats["terms_with_gates"] each Pauli string with a non-empty rotation.
    """
    support = [(i + offset, ch) for i, ch in enumerate(pstr) if ch != "I"]

    def rz(theta, q):
        seq = synth.synthesize_rz(theta, precision)
        if stats is not None:
            stats["rotations"] += 1
            stats["identity_rotations"] += int(len(seq) == 0)
            if seq:
                stats["terms_with_gates"].add(pstr)
        return [[g, q] for g in seq]

    if not support:
        return rz(angle, ctrl_qubit) if controlled and abs(angle) > 1e-15 else []

    gates = []
    for q, ch in support:
        gates.extend(_basis_in(ch, q))
    qs = [q for q, _ in support]
    cnots = []
    if balanced_tree and len(qs) >= 3:
        active = list(qs)
        while len(active) > 1:
            nxt = []
            for i in range(0, len(active) - 1, 2):
                cnots.append(["CNOT", active[i], active[i + 1]])
                nxt.append(active[i + 1])
            if len(active) % 2 == 1:
                nxt.append(active[-1])
            active = nxt
        pivot = active[0]
    else:
        for i in range(len(qs) - 1):
            cnots.append(["CNOT", qs[i], qs[i + 1]])
        pivot = qs[-1]
    gates.extend(cnots)
    if not controlled:
        gates.extend(rz(angle, pivot))
    else:
        gates.extend(rz(0.5 * angle, pivot))
        gates.append(["CNOT", ctrl_qubit, pivot])
        gates.extend(rz(-0.5 * angle, pivot))
        gates.append(["CNOT", ctrl_qubit, pivot])
    gates.extend(reversed(cnots))
    for q, ch in support:
        gates.extend(_basis_out(ch, q))
    return gates


def peephole_circuit(n_qubits: int, gates):
    """Cancel adjacent identical 2q gates and simplify 1q Clifford+T runs."""
    changed = True
    cur = list(gates)
    while changed:
        changed = False
        out = []
        buf = [[] for _ in range(n_qubits)]
        last = [None] * n_qubits  # index in `out` of the last gate on each qubit

        def flush(q):
            nonlocal changed
            if buf[q]:
                raw = tuple(buf[q])
                simp = simplify_1q(raw)
                if len(simp) < len(raw):
                    changed = True
                for g in simp:
                    out.append([g, q])
                    last[q] = len(out) - 1
                buf[q].clear()

        for g in cur:
            if len(g) == 2:
                buf[g[1]].append(g[0])
                continue
            q0, q1 = g[1], g[2]
            flush(q0); flush(q1)
            i0 = last[q0]
            if i0 is not None and i0 == last[q1] and out[i0] == g:
                # Nothing touched q0 or q1 since the same gate: CNOT and CZ are self-inverse.
                out[i0] = None
                changed = True
                last[q0] = last[q1] = None  # unknown; stay conservative until the next pass
            else:
                out.append(g)
                last[q0] = last[q1] = len(out) - 1
        for q in range(n_qubits):
            flush(q)
        cur = [x for x in out if x is not None]
    return cur


def _commute(p1: str, p2: str) -> bool:
    return sum(1 for a, b in zip(p1, p2) if a != "I" and b != "I" and a != b) % 2 == 0


def _disjoint(p1: str, p2: str) -> bool:
    return all(a == "I" or b == "I" for a, b in zip(p1, p2))


def commuting_groups(terms):
    """Greedy partition, in task-file order, into mutually commuting groups."""
    groups = []
    for term in terms:
        for g in groups:
            if all(_commute(term[0], o[0]) for o in g):
                g.append(term)
                break
        else:
            groups.append([term])
    return groups


def disjoint_layers(terms):
    """Partition terms into layers of mutually qubit-disjoint terms."""
    remaining, layers = list(terms), []
    while remaining:
        layer, nxt = [], []
        for term in remaining:
            (layer if all(_disjoint(term[0], o[0]) for o in layer) else nxt).append(term)
        layers.append(layer)
        remaining = nxt
    return layers


def conserved_single_qubit_terms(task: dict):
    """The task's single-qubit terms, if their sum commutes with the rest of H; else [].

    Such a sum is a conserved quantity (for Hubbard, the number operator), so
    e^{-iHt} = e^{-iSt} e^{-i(H-S)t} exactly and S is applied once, not every step.
    The terms are applied one after another, which equals e^{-iSt} only if they
    also commute with each other, so they must act on distinct qubits or carry
    the same Pauli letter on a shared one.
    """
    terms = [(p, float(c)) for p, c in task["terms"] if set(p) != {"I"}]
    singles = [(p, c) for p, c in terms if sum(ch != "I" for ch in p) == 1]
    rest = [(p, c) for p, c in terms if sum(ch != "I" for ch in p) != 1]
    if not singles or not rest:
        return []
    if not all(_commute(a, b) for i, (a, _) in enumerate(singles) for b, _ in singles[i + 1:]):
        return []
    n = task["system_qubits"]
    S, R = hamiltonian_matrix(n, singles), hamiltonian_matrix(n, rest)
    return singles if np.linalg.norm(S @ R - R @ S, ord=2) < COMMUTATOR_TOL else []


def _qubitwise_commute(p1: str, p2: str) -> bool:
    return all(a == "I" or b == "I" or a == b for a, b in zip(p1, p2))


def parity_chunks(terms, k: int):
    """Greedy partition of commuting terms into qubit-wise-commuting chunks of at most k terms."""
    chunks = []
    for term in terms:
        for ch in chunks:
            if len(ch) < k and all(_qubitwise_commute(term[0], o[0]) for o in ch):
                ch.append(term)
                break
        else:
            chunks.append([term])
    return chunks


def parity_chunk_gadget(chunk, mult, synth, precision, ancillas, *, offset=0, stats=None):
    """Rotate qubit-wise-commuting terms in parallel: each term's parity goes to its own ancilla.

    Each ancilla starts and ends in |0>. With one basis change per qubit shared
    by the whole chunk, exp(-i c mult/2 P_j) for every j costs one rotation
    depth instead of one per term.
    """
    if len(chunk) == 1:
        p, c = chunk[0]
        return pauli_gadget(p, c * mult, synth, precision, offset=offset, balanced_tree=True, stats=stats)
    letters = {}
    for p, _ in chunk:
        for i, ch in enumerate(p):
            if ch != "I":
                letters[i + offset] = ch
    gates = []
    for q, ch in sorted(letters.items()):
        gates.extend(_basis_in(ch, q))
    cnots = []
    for (p, _), a in zip(chunk, ancillas):
        cnots.extend(["CNOT", i + offset, a] for i, ch in enumerate(p) if ch != "I")
    gates.extend(cnots)
    for (p, c), a in zip(chunk, ancillas):
        seq = synth.synthesize_rz(c * mult, precision)
        if stats is not None:
            stats["rotations"] += 1
            stats["identity_rotations"] += int(len(seq) == 0)
            if seq:
                stats["terms_with_gates"].add(p)
        gates.extend([g, a] for g in seq)
    gates.extend(reversed(cnots))
    for q, ch in sorted(letters.items()):
        gates.extend(_basis_out(ch, q))
    return gates


def build_trotter_circuit(task: dict, synth, *, steps: int, precision: float, variant: str,
                          small_term_threshold=None, submission_id: str = "baseline", stats=None):
    """Second-order Trotter circuit for one baseline variant.

    Every variant applies conserved single-qubit terms once (see
    conserved_single_qubit_terms). The multirate variant applies the terms with
    |c| <= small_term_threshold * max|c| once, at the centre of the symmetric
    sequence; the parity variant rotates qubit-wise-commuting terms of a group
    in parallel through parity ancillas.
    """
    if (variant == "trotter2-gridsynth-multirate") != (small_term_threshold is not None):
        raise ValueError("small_term_threshold is set for the multirate variant and only for it")
    terms = [(p, float(c)) for p, c in task["terms"]]
    id_coeff = sum(c for p, c in terms if set(p) == {"I"})
    conserved = conserved_single_qubit_terms(task)
    conserved_set = {p for p, _ in conserved}
    non_id = [(p, c) for p, c in terms if set(p) != {"I"} and p not in conserved_set]
    small = []
    if small_term_threshold is not None:
        cut = small_term_threshold * max(abs(c) for _, c in non_id)
        small = [(p, c) for p, c in non_id if abs(c) <= cut]
        non_id = [(p, c) for p, c in non_id if abs(c) > cut]
    controlled = task["controlled"]
    offset = 1 if controlled else 0
    n_tgt = task["target_qubits"]
    fanout = min(3, task["max_ancillas"]) if variant == "trotter2-gridsynth-fanout" else 0
    parity = task["max_ancillas"] if variant == "trotter2-gridsynth-parity" else 0
    if parity and controlled:
        raise ValueError("the parity variant is for uncontrolled tasks")
    n_qubits = n_tgt + fanout + parity
    grouped = variant != "trotter2-gridsynth"
    gates = []
    kw = dict(offset=offset, controlled=controlled, balanced_tree=grouped, stats=stats)

    # Identity term: on a controlled task it is a relative phase on the control,
    # ctrl-e^{-i c t} = Rz(-c t) up to global phase. Uncontrolled, it is global.
    if controlled and abs(id_coeff) > 0:
        gates.extend(pauli_gadget("I" * task["system_qubits"], -id_coeff * task["t"], synth,
                                  precision, **kw))

    # Conserved single-qubit terms, once and exactly: e^{-i c t P} is angle 2 c t.
    for p, c in conserved:
        gates.extend(pauli_gadget(p, 2.0 * c * float(task["t"]), synth, precision, ctrl_qubit=0, **kw))

    ctrl_pool = [0] + list(range(n_tgt, n_tgt + fanout))
    gates.extend(["CNOT", 0, a] for a in range(n_tgt, n_tgt + fanout))
    parity_ancillas = list(range(n_tgt, n_tgt + parity))

    dt = float(task["t"]) / steps
    if grouped:
        groups = commuting_groups(non_id)
        if parity:
            layers = [parity_chunks(g, parity) for g in groups]
        else:
            layers = [disjoint_layers(g) for g in groups]
        # Each step sweeps the groups forward then back. The last group's two
        # halves meet inside a step and the first group's meet across steps;
        # every term of a group commutes with the rest of it, so two adjacent
        # halves are exactly that group at twice the angle, as in the
        # term-ordered branch below.
        sweep = list(range(len(groups))) + list(reversed(range(len(groups))))
        order = [gi for _ in range(steps) for gi in sweep]
        if small:
            # The centre of the symmetric sequence: small terms go there once,
            # forward then back, so the whole sequence stays symmetric.
            mid = len(order) // 2
            order = order[:mid] + ["small"] + order[mid:]
        seq = []
        for gi in order:
            if seq and seq[-1][0] == gi and gi != "small":
                seq[-1][1] += dt
            else:
                seq.append([gi, dt])
        for gi, mult in seq:
            if gi == "small":
                half = float(task["t"])
                for p, c in small + list(reversed(small)):
                    gates.extend(pauli_gadget(p, c * half, synth, precision, ctrl_qubit=0, **kw))
                continue
            for layer in layers[gi]:
                if parity:
                    gates.extend(parity_chunk_gadget(layer, mult, synth, precision, parity_ancillas,
                                                     offset=offset, stats=stats))
                    continue
                for k, (p, c) in enumerate(layer):
                    gates.extend(pauli_gadget(p, c * mult, synth, precision,
                                              ctrl_qubit=ctrl_pool[k % len(ctrl_pool)], **kw))
    else:
        seq = []
        for _ in range(steps):
            seq.extend((p, c * dt) for p, c in non_id)
            seq.extend((p, c * dt) for p, c in reversed(non_id))
        merged = []
        for p, ang in seq:  # merge the adjacent halves at step boundaries
            if merged and merged[-1][0] == p:
                merged[-1] = (p, merged[-1][1] + ang)
            else:
                merged.append((p, ang))
        for p, ang in merged:
            gates.extend(pauli_gadget(p, ang, synth, precision, ctrl_qubit=0, **kw))

    gates.extend(["CNOT", 0, a] for a in reversed(range(n_tgt, n_tgt + fanout)))
    gates = peephole_circuit(n_qubits, gates)
    return {"submission_id": submission_id, "task_id": task["id"], "n_qubits": n_qubits, "gates": gates}


def _attempt_at(task, U_tgt, msha, synth, variant, steps, precision, small_term_threshold=None):
    stats = {"rotations": 0, "identity_rotations": 0, "terms_with_gates": set()}
    circ = build_trotter_circuit(task, synth, steps=steps, precision=precision, variant=variant,
                                 small_term_threshold=small_term_threshold, submission_id=variant, stats=stats)
    if len(circ["gates"]) > task["max_gates"]:
        return circ, None, stats
    return circ, verify.verify_circuit(circ, task=task, U_tgt=U_tgt, manifest_sha256=msha), stats


def _tunes(res, task):
    """A tuning attempt counts only if it passes with the headroom MAX_ERROR_OVER_EPSILON."""
    return (res is not None and res["passed"]
            and res["error"]["achieved_error"] <= MAX_ERROR_OVER_EPSILON * task["epsilon"])


def _identity_fraction(task, stats):
    """Fraction of non-identity Hamiltonian terms whose every rotation is the identity."""
    non_id = {p for p, _ in task["terms"] if set(p) != {"I"}}
    return len(non_id - stats["terms_with_gates"]) / len(non_id) if non_id else 0.0


def tune(task, U_tgt, msha, synth, variant, log=print, small_term_threshold=None):
    """Cheapest passing (steps, precision) for one variant, by T-count then T-depth."""
    best = None
    worse_in_a_row = 0
    for steps in range(1, MAX_STEPS + 1):
        lo, hi, found = 0, len(PRECISION_GRID) - 1, None
        # Bisection for the loosest passing grid point, then a refinement towards
        # its failing neighbour. Passing is not monotone in precision, so the scan
        # after them still looks further out.
        while lo <= hi:
            mid = (lo + hi) // 2
            circ, res, stats = _attempt_at(task, U_tgt, msha, synth, variant, steps, PRECISION_GRID[mid], small_term_threshold)
            if _tunes(res, task):
                found = (mid, circ, res, stats)
                hi = mid - 1
            else:
                lo = mid + 1
        if found is None:
            log(f"    steps={steps:2d}: no passing precision on the grid")
            continue
        mid, circ, res, stats = found
        precision = PRECISION_GRID[mid]
        if mid > 0:
            lo_ok, hi_bad = math.log10(PRECISION_GRID[mid]), math.log10(PRECISION_GRID[mid - 1])
            for _ in range(REFINE_STEPS):
                trial = 0.5 * (lo_ok + hi_bad)
                c2, r2, s2 = _attempt_at(task, U_tgt, msha, synth, variant, steps, 10.0 ** trial, small_term_threshold)
                if _tunes(r2, task):
                    lo_ok, circ, res, stats, precision = trial, c2, r2, s2, 10.0 ** trial
                else:
                    hi_bad = trial
        cost = lambda r: (r["resources"]["t_count"], r["resources"]["t_depth"])  # noqa: E731
        base_precision = precision
        for factor in LOOSER_SCAN:
            c2, r2, s2 = _attempt_at(task, U_tgt, msha, synth, variant, steps, base_precision * factor, small_term_threshold)
            if _tunes(r2, task) and cost(r2) < cost(res):
                circ, res, stats, precision = c2, r2, s2, base_precision * factor
        t = res["resources"]["t_count"]
        log(f"    steps={steps:2d}: precision={precision:.3e} T={t} "
            f"eps_op/eps={res['error']['achieved_error'] / task['epsilon']:.3f}")
        if best is None or cost(res) < cost(best[1]):
            best = (circ, res, steps, precision, stats)
            worse_in_a_row = 0
        else:
            worse_in_a_row += 1
            if worse_in_a_row >= 2:
                break
    return best


def task_slug(task_id: str) -> str:
    """molecular-evolution.lih-8q-controlled-t0.63-eps1e-3 -> lih-8q."""
    name = task_id.split(".", 1)[1]
    for marker in ("-uncontrolled-", "-controlled-"):
        if marker in name:
            return name.split(marker)[0]
    raise ValueError(f"cannot shorten task id {task_id!r}")


def baseline_id(task_id: str, variant: str) -> str:
    return f"baseline-{task_slug(task_id)}-{VARIANT_SLUG[variant]}"


def envelope(task, suite, sid, variant, circuit_text, params, *, source_repository, source_revision):
    return {
        "schema_version": "0.1.0",
        "challenge_id": verify.CHALLENGE_ID,
        "challenge_version": suite["version"],
        "track_id": task["track"],
        "task_ids": [f"{task['id']}@{suite['version']}"],
        "submission_id": sid,
        "authors": [BASELINE_AUTHOR],
        "baseline": True,
        "method": {"name": "second-order Trotter + gridsynth (Ross-Selinger)", "tags": list(VARIANT_TAGS[variant])},
        "recipe": {"script": "baselines/baselines.py", "variant": variant, "steps": params["steps"],
                   "rotation_precision": params["rotation_precision"],
                   **({"small_term_threshold": params["small_term_threshold"]}
                      if params.get("small_term_threshold") is not None else {}),
                   "conserved_terms_once": params["conserved_terms_once"],
                   "pygridsynth": params["pygridsynth"], "max_error_over_epsilon": MAX_ERROR_OVER_EPSILON},
        # Machine-dependent figures such as tuning time stay out, so a retune
        # reproduces the envelope byte for byte.
        "self_reported": {k: params[k] for k in ("rotations", "identity_rotations", "identity_term_fraction",
                                                 "achieved_over_epsilon") if k in params},
        "artifact": {"kind": "synthesis-circuit", "path": verify.CIRCUIT_FILE,
                     "sha256": verify.sha256_bytes(circuit_text.encode("ascii"))},
        "provenance": {"source_repository": source_repository, "source_revision": source_revision},
    }


def write_submission(task, suite, variant, circ, params, *, source_repository, source_revision):
    sid = baseline_id(task["id"], variant)
    text = verify.dumps_circuit(task["id"], circ["n_qubits"], circ["gates"])
    out = SUBMISSIONS / sid
    out.mkdir(parents=True, exist_ok=True)
    (out / verify.CIRCUIT_FILE).write_text(text)
    env = envelope(task, suite, sid, variant, text, params,
                   source_repository=source_repository, source_revision=source_revision)
    (out / verify.ENVELOPE_FILE).write_text(json.dumps(env, indent=1, ensure_ascii=False) + "\n")
    return out


def run(task_ids=None, variants=None, source_revision="unrecorded"):
    suite = verify.load_suite()
    synth = GridSynth()
    for tmeta in suite["tasks"]:
        tid = tmeta["id"]
        if task_ids and tid not in task_ids:
            continue
        task, msha = verify.load_task(tid)
        U_tgt = verify.target_unitary(task)
        kinds = [v for v in VARIANTS if applies_to(v, task)]
        if variants:
            kinds = [k for k in kinds if k in variants]
        print(f"\n=== {tid} ===", flush=True)
        tuned = []
        for kind in kinds:
            t0 = time.perf_counter()
            print(f"  {kind}", flush=True)
            best, theta = None, None
            for th in (SMALL_TERM_GRID if kind == "trotter2-gridsynth-multirate" else (None,)):
                if th is not None:
                    print(f"   small_term_threshold={th}", flush=True)
                b = tune(task, U_tgt, msha, synth, kind, log=lambda m: print(m, flush=True),
                         small_term_threshold=th)
                if b is not None and (best is None or (b[1]["resources"]["t_count"], b[1]["resources"]["t_depth"])
                                      < (best[1]["resources"]["t_count"], best[1]["resources"]["t_depth"])):
                    best, theta = b, th
            if best is None:
                print(f"  {kind}: no passing configuration within {MAX_STEPS} steps and the gate cap")
                continue
            circ, res, steps, precision, stats = best
            params = {"steps": steps, "rotation_precision": precision, "pygridsynth": version("pygridsynth"),
                      "small_term_threshold": theta, "conserved_terms_once": bool(conserved_single_qubit_terms(task)),
                      "achieved_over_epsilon": res["error"]["achieved_error"] / task["epsilon"],
                      "rotations": stats["rotations"], "identity_rotations": stats["identity_rotations"],
                      "identity_term_fraction": _identity_fraction(task, stats),
                      "tuning_seconds": round(time.perf_counter() - t0, 1)}
            tuned.append((kind, circ, res, params))
        # A variant that another variant of the task matches or beats on every
        # ranked axis adds nothing to the board, so it is not published.
        vec = {k: tuple(r["resources"][a] for a in ("t_count", "t_depth", "ancillas")) for k, _, r, _ in tuned}
        for i, (kind, circ, res, params) in enumerate(tuned):
            beaten_by = [o for j, (o, *_rest) in enumerate(tuned) if j != i and
                         all(x <= y for x, y in zip(vec[o], vec[kind])) and (vec[o] != vec[kind] or j < i)]
            if beaten_by:
                print(f"  {kind}: not published, matched or beaten by {beaten_by[0]} {vec[beaten_by[0]]}", flush=True)
                continue
            out = write_submission(task, suite, kind, circ, params,
                                   source_repository="https://github.com/unitaryfoundation/synthesis-challenge",
                                   source_revision=source_revision)
            r = res["resources"]
            print(f"  -> {out.name}: steps={params['steps']} precision={params['rotation_precision']:.2e} "
                  f"T={r['t_count']} T-depth={r['t_depth']} anc={r['ancillas']} gates={r['total_gates']} "
                  f"eps_op/eps={params['achieved_over_epsilon']:.3f}", flush=True)


def baseline_dirs():
    for d in sorted(SUBMISSIONS.glob("*/")):
        env_path = d / verify.ENVELOPE_FILE
        if env_path.is_file() and json.loads(env_path.read_text()).get("baseline") is True:
            yield d


def rebuild(ids=None, write=False):
    """Rebuild each baseline circuit from its recorded recipe and compare it byte for byte.

    With write=True, rewrite circuit.txt and the envelope's artifact.sha256
    instead of comparing: for a change of the circuit format, where the
    circuit is the same and only its text changes.
    """
    synth = GridSynth()
    bad = []
    for d in baseline_dirs():
        if ids and d.name not in ids:
            continue
        env = json.loads((d / verify.ENVELOPE_FILE).read_text())
        rec = env["recipe"]
        suite = verify.load_suite()
        accepted_versions = verify.accepted_suite_versions(suite)
        task_id, _, task_version = env["task_ids"][0].partition("@")
        # A rebuild only means something in the environment and a compatible suite version.
        if rec.get("pygridsynth") != version("pygridsynth"):
            raise SystemExit(f"{d.name}: recorded pygridsynth {rec.get('pygridsynth')!r} does not match "
                             f"{version('pygridsynth')!r}; a rebuild here would not test the recipe")
        env_version = env.get("challenge_version")
        if env_version not in accepted_versions or task_version != env_version:
            raise SystemExit(f"{d.name}: recorded version {env_version!r} / task version {task_version!r} "
                             f"does not match accepted suite versions {list(accepted_versions)!r}; "
                             "a rebuild here would not test the recipe")
        task, _ = verify.load_task(task_id)
        if rec.get("conserved_terms_once") is not None and \
                rec["conserved_terms_once"] != bool(conserved_single_qubit_terms(task)):
            raise SystemExit(f"{d.name}: recipe says conserved_terms_once={rec['conserved_terms_once']}, "
                             "but the task disagrees")
        circ = build_trotter_circuit(task, synth, steps=rec["steps"], precision=rec["rotation_precision"],
                                     variant=rec["variant"], small_term_threshold=rec.get("small_term_threshold"))
        text = verify.dumps_circuit(task["id"], circ["n_qubits"], circ["gates"])
        if write:
            (d / verify.CIRCUIT_FILE).write_text(text)
            env["artifact"]["sha256"] = verify.sha256_bytes(text.encode("ascii"))
            (d / verify.ENVELOPE_FILE).write_text(json.dumps(env, indent=1, ensure_ascii=False) + "\n")
            print(f"{d.name}: rewritten", flush=True)
            continue
        same = text.encode("ascii") == (d / verify.CIRCUIT_FILE).read_bytes()
        print(f"{d.name}: {'reproduced' if same else 'DIFFERS'}", flush=True)
        if not same:
            bad.append(d.name)
    if bad:
        raise SystemExit(f"{len(bad)} baseline(s) no longer reproduce from their recipe: {', '.join(bad)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", action="append", help="task id (repeatable); default all")
    ap.add_argument("--variant", action="append", choices=VARIANTS)
    ap.add_argument("--source-revision", default="unrecorded",
                    help="commit of this repository the tuning ran at, recorded in each submission.json")
    ap.add_argument("--rebuild", nargs="*", metavar="SUBMISSION_ID",
                    help="rebuild baselines from their recipes and compare; default all")
    ap.add_argument("--write", action="store_true",
                    help="with --rebuild: rewrite circuit.txt and its hash instead of comparing (format changes)")
    args = ap.parse_args()
    if args.rebuild is not None:
        rebuild(args.rebuild, write=args.write)
    else:
        run(args.task, args.variant, args.source_revision)


if __name__ == "__main__":
    main()
