"""Trusted static verifier (Tier 1) for the Synthesis Challenge.

A submission is DATA, never executable code: a directory submissions/<id>/
holding submission.json (the common envelope) and circuit.txt (the circuit,
one gate per line). The verifier:
  0. Reads both files strictly. circuit.txt must follow the grammar exactly
     (ASCII, LF, a three-line header, one gate per line, no blank lines,
     comments or stray spaces), so its SHA-256 is its fingerprint.
     submission.json is standard JSON only (no duplicate keys, NaN or Infinity,
     bounded nesting) and must name this directory, this task and this
     circuit's hash. Only regular files under the size caps are read. Every
     rejection, including an unknown task id, yields a receipt.
  1. Checks task manifest integrity (SHA-256). A manifest mismatch is a fault in
     trusted files, not in the submission, and raises.
  2. Parses and validates the submitted circuit strictly against the pinned
     unitary Clifford+T gate set, qubit bounds, and the task's gate-count cap.
     Any resource figures a submission declares are ignored.
  3. Computes exact integer FT resources (T-count, T-depth by the pinned counter
     definition: each qubit carries a counter, T/Tdg increments it,
     a two-qubit gate sets both counters to their maximum, gates are taken in
     submitted order; T-depth is the largest final counter),
     ancillas, Clifford/CNOT counts, total depth) on the raw circuit, plus the
     unranked Toffoli-equivalents (T-count / 4, the measurement-assisted
     Toffoli cost; a unitary Toffoli costs 7 T) and block-level logical
     space-time volume (total qubits x T-count / 4, not qubits x depth).
  4. Evolves the 2^{n_target} clean-ancilla input columns |x>|0^{n_anc}> in
     IEEE-754 complex128. Monomial gates (everything but H) are tracked exactly
     as a permutation with phases in powers of e^{i pi/4}; only 1-qubit runs
     containing H touch the dense state.
  5. Evaluates the exact phase-invariant isometry spectral norm eps_op (which
     automatically penalizes ancilla uncomputation leakage), cross-checks
     empirical unitarity drift ||V^dag V - I||_2, and awards
     `numerically_checked` iff eps_op + m <= epsilon.

The margin m = max(floor, drift_factor * drift + per_gate * gates), pinned in
suite.json, is an empirical allowance for complex128 rounding, not a proven
bound on it. The reference unitary expm(-iHt) is cross-checked against an
eigendecomposition when the suite is built (agreement < 1e-12, recorded in
MANIFEST.json) but is not inside m. The check is therefore numerical,
not a machine-checked proof.
"""

import argparse
import hashlib
import json
import math
import pathlib
import os
import platform
import re
import stat
import time
from importlib.metadata import version

import numpy as np
from scipy.linalg import expm
from scipy.optimize import minimize_scalar

import envelope_schema
from hamiltonian import hamiltonian_matrix

HERE = pathlib.Path(__file__).parent.resolve()
ROOT = HERE.parent
SUITE_DIR = ROOT / "suite"
TASKS_DIR = SUITE_DIR / "tasks"
CHALLENGE_ID = "ft.block-synthesis"
CIRCUIT_FILE = "circuit.txt"
ENVELOPE_FILE = "submission.json"
CIRCUIT_MAGIC = "synthesis-circuit 2"
ALLOWED_1Q = {"H", "S", "Sdg", "X", "Y", "Z", "T", "Tdg"}
ALLOWED_2Q = {"CNOT", "CZ"}
ALLOWED_GATES = ALLOWED_1Q | ALLOWED_2Q
T_GATES = {"T", "Tdg"}

# A circuit at the 400k gate cap takes about 4.5 MB in circuit.txt.
MAX_CIRCUIT_BYTES = 8 * 1024 * 1024
MAX_ENVELOPE_BYTES = 256 * 1024
# Submission ids are lowercase [a-z0-9-], so an id is also a safe directory name.
SUBMISSION_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
TASK_ID_RE = re.compile(r"[a-z0-9][a-z0-9.-]{0,199}")
# A GitHub handle with its "@": 1-39 letters, digits or single hyphens, no leading or trailing hyphen.
AUTHOR_RE = re.compile(r"@[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
_INDEX = r"(0|[1-9][0-9]{0,2})"
# One letter per single-qubit gate; a lowercase letter is the inverse of its capital.
GATE_LETTER = {"H": "H", "S": "S", "Sdg": "s", "X": "X", "Y": "Y", "Z": "Z", "T": "T", "Tdg": "t"}
LETTER_GATE = {v: k for k, v in GATE_LETTER.items()}
RUN_RE = re.compile(_INDEX + r" ([HSsXYZTt]+)")
GATE_2Q_RE = re.compile(r"(CNOT|CZ) " + _INDEX + " " + _INDEX)
# Gates a parse may expand to before any task cap is known: above every task's
# gate cap, and small enough that a hostile file cannot make the parser build
# millions of gate objects.
MAX_PARSED_GATES = 1_000_000
QUBITS_RE = re.compile(r"qubits " + _INDEX)

INV_S2 = 1.0 / math.sqrt(2.0)
G1Q = {
    "H": np.array([[INV_S2, INV_S2], [INV_S2, -INV_S2]], dtype=np.complex128),
    "S": np.array([[1.0, 0.0], [0.0, 1j]], dtype=np.complex128),
    "Sdg": np.array([[1.0, 0.0], [0.0, -1j]], dtype=np.complex128),
    "X": np.array([[0.0, 1.0], [1.0, 0.0]], dtype=np.complex128),
    "Y": np.array([[0.0, -1j], [1j, 0.0]], dtype=np.complex128),
    "Z": np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.complex128),
    "T": np.array([[1.0, 0.0], [0.0, np.exp(1j * math.pi / 4.0)]], dtype=np.complex128),
    "Tdg": np.array([[1.0, 0.0], [0.0, np.exp(-1j * math.pi / 4.0)]], dtype=np.complex128),
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    return sha256_bytes(pathlib.Path(path).read_bytes())


VERIFIER_FILES = (
    "verify/verify.py",
    "verify/hamiltonian.py",
    "verify/frontier.py",
    "verify/envelope_schema.py",
    "schemas/submission.schema.json",
    "schemas/PINS.json",
    "suite/suite.json",
    "suite/tasks/MANIFEST.json",
)


def verifier_hashes():
    """SHA-256 of every file whose content can change a verdict, keyed by repository path."""
    return {f: sha256_file(ROOT / f) for f in VERIFIER_FILES}


def load_suite():
    return json.loads((SUITE_DIR / "suite.json").read_text())


def load_task(tid: str):
    """Load a task after checking the pin chain suite.json -> MANIFEST.json -> task file.

    suite.json records MANIFEST.json's SHA-256 and MANIFEST.json records each
    task file's, so a task file cannot change, even together with its
    MANIFEST entry, without also changing suite.json, which every receipt
    hashes. A broken link is a fault in trusted files and raises.
    """
    manifest_path = TASKS_DIR / "MANIFEST.json"
    manifest_digest = sha256_file(manifest_path)
    if manifest_digest != load_suite().get("tasks_manifest_sha256"):
        raise RuntimeError("MANIFEST.json: digest does not match tasks_manifest_sha256 in suite.json")
    manifest = json.loads(manifest_path.read_text())
    if tid not in manifest["tasks"]:
        raise ValueError(f"unknown task id: {tid}")
    tpath = TASKS_DIR / f"{tid}.json"
    if sha256_file(tpath) != manifest["tasks"][tid]["sha256"]:
        raise RuntimeError(f"{tid}.json: digest does not match MANIFEST.json")
    return json.loads(tpath.read_text()), manifest_digest


def _reject_duplicate_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"duplicate JSON key {k!r}")
        obj[k] = v
    return obj


def _reject_constant(name):
    raise ValueError(f"non-standard JSON constant {name}")


def _finite_float(text):
    x = float(text)
    if not math.isfinite(x):
        raise ValueError(f"non-finite JSON number {text}")
    return x


def parse_strict_json(raw: bytes, what: str = ENVELOPE_FILE, max_bytes: int = MAX_ENVELOPE_BYTES):
    """Parse bytes as strict JSON with an object at the top. Raises ValueError with a reason."""
    if len(raw) > max_bytes:
        raise ValueError(f"{what} is {len(raw)} bytes, over the {max_bytes}-byte cap")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{what} is not valid UTF-8") from None
    try:
        obj = json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                         parse_constant=_reject_constant, parse_float=_finite_float)
    except RecursionError:
        raise ValueError(f"{what} is nested too deeply") from None
    except ValueError as e:
        raise ValueError(f"{what} is not valid JSON: {e}") from None
    if not isinstance(obj, dict):
        raise ValueError(f"{what} must be a JSON object")
    return obj


def parse_circuit_text(raw: bytes):
    """Parse circuit.txt, accepting only its one canonical spelling.

    The body has two kinds of line. A run line "<q> <letters>" is a maximal run
    of single-qubit gates on qubit q, one letter per gate in order (H S s X Y Z
    T t, lowercase for the inverse). A gate line "CNOT c t" or "CZ a b" is a
    two-qubit gate; CZ, being symmetric, lists the smaller qubit first. Each
    run sits directly before the next two-qubit gate on its qubit, in that
    gate's operand order; runs with no later two-qubit gate come last, in
    ascending qubit order. Two-qubit gates keep their submitted order.

    Single-qubit gates on different qubits commute, and T-depth, the dense-op
    count and every other resource figure depend only on each qubit's own gate
    sequence and the order of the two-qubit gates. So the canonical placement
    loses nothing, and circuits that differ only in how those gates interleave
    have the same text. A file is accepted only if writing back what was
    parsed reproduces it byte for byte, so no second spelling can exist.

    Returns {"task_id", "n_qubits", "gates"} with gates as [name, q] or
    [name, q0, q1]. Raises ValueError naming the first offending line. The
    gate cap and the dense-op cap are checked later, against the task.
    """
    if len(raw) > MAX_CIRCUIT_BYTES:
        raise ValueError(f"{CIRCUIT_FILE} is {len(raw)} bytes, over the {MAX_CIRCUIT_BYTES}-byte cap")
    if not raw.isascii():
        raise ValueError(f"{CIRCUIT_FILE} must be ASCII")
    if b"\r" in raw:
        raise ValueError(f"{CIRCUIT_FILE} must use LF line endings")
    if not raw.endswith(b"\n"):
        raise ValueError(f"{CIRCUIT_FILE} must end with a newline")
    text = raw.decode("ascii")
    lines = text[:-1].split("\n")
    if len(lines) < 3:
        raise ValueError(f"{CIRCUIT_FILE} needs the three header lines")
    if lines[0] != CIRCUIT_MAGIC:
        raise ValueError(f"line 1: expected {CIRCUIT_MAGIC!r}")
    if not lines[1].startswith("task ") or not TASK_ID_RE.fullmatch(lines[1][5:]):
        raise ValueError("line 2: expected 'task <task id>'")
    m = QUBITS_RE.fullmatch(lines[2])
    if not m:
        raise ValueError("line 3: expected 'qubits <count>'")
    n_qubits = int(m.group(1))
    gates = []
    for i, line in enumerate(lines[3:], start=4):
        g = RUN_RE.fullmatch(line)
        if g:
            q = int(g.group(1))
            if q >= n_qubits:
                raise ValueError(f"line {i}: qubit {q} is not below the qubit count {n_qubits}")
            if len(gates) + len(g.group(2)) > MAX_PARSED_GATES:
                raise ValueError(f"line {i}: more than {MAX_PARSED_GATES} gates")
            gates.extend([LETTER_GATE[c], q] for c in g.group(2))
            continue
        g = GATE_2Q_RE.fullmatch(line)
        if g:
            a, b = int(g.group(2)), int(g.group(3))
            if a >= n_qubits or b >= n_qubits or a == b:
                raise ValueError(f"line {i}: invalid two-qubit targets ({a}, {b})")
            if len(gates) + 1 > MAX_PARSED_GATES:
                raise ValueError(f"line {i}: more than {MAX_PARSED_GATES} gates")
            gates.append([g.group(1), a, b])
            continue
        raise ValueError(f"line {i}: neither a run of pinned single-qubit gates nor a two-qubit gate: {line[:40]!r}")
    canonical = dumps_circuit(lines[1][5:], n_qubits, gates)
    if canonical != text:
        want = canonical.split("\n")
        i = next(k for k, (x, y) in enumerate(zip(lines + [""], want)) if x != y) + 1
        raise ValueError(f"line {i}: not in canonical form (each run is maximal and sits directly before the next "
                         "two-qubit gate on its qubit, in operand order, with the rest last by qubit; CZ lists the "
                         f"smaller qubit first); expected {want[i - 1][:40]!r}")
    return {"task_id": lines[1][5:], "n_qubits": n_qubits, "gates": gates}


def _is_index(x):
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def dumps_circuit(task_id: str, n_qubits: int, gates) -> str:
    """The canonical circuit.txt for a gate list. Raises ValueError on a malformed gate.

    The text may order single-qubit gates differently from `gates` (see
    parse_circuit_text); the unitary and every resource figure are the same.
    """
    if not (isinstance(task_id, str) and TASK_ID_RE.fullmatch(task_id)) or not _is_index(n_qubits):
        raise ValueError("dumps_circuit: malformed task id or qubit count")
    pending = {}
    out = []
    for g in gates:
        name, qs = g[0], list(g[1:])
        arity = 1 if name in ALLOWED_1Q else 2 if name in ALLOWED_2Q else 0
        if len(qs) != arity or not all(_is_index(q) and q < n_qubits for q in qs) or len(set(qs)) != len(qs):
            raise ValueError(f"dumps_circuit: malformed gate {g!r}")
        if arity == 1:
            pending.setdefault(qs[0], []).append(GATE_LETTER[name])
            continue
        a, b = qs
        if name == "CZ" and a > b:
            a, b = b, a
        for q in (a, b):
            if pending.get(q):
                out.append(f"{q} {''.join(pending.pop(q))}")
        out.append(f"{name} {a} {b}")
    for q in sorted(pending):
        if pending[q]:
            out.append(f"{q} {''.join(pending[q])}")
    body = "".join(line + "\n" for line in out)
    return f"{CIRCUIT_MAGIC}\ntask {task_id}\nqubits {n_qubits}\n{body}"


def task_sha256(tid: str) -> str:
    return sha256_file(TASKS_DIR / f"{tid}.json")


def validate_circuit_structure(circuit: dict, task: dict, suite: dict):
    """Strict structural validation. Returns (n_total_qubits, n_ancillas, gates) or raises ValueError."""
    if not isinstance(circuit, dict):
        raise ValueError("circuit artifact must be a JSON object")
    for req in ("task_id", "n_qubits", "gates"):
        if req not in circuit:
            raise ValueError(f"missing required field: {req}")
    if circuit["task_id"] != task["id"]:
        raise ValueError(f"task_id mismatch: got {circuit['task_id']!r}, want {task['id']!r}")
    n_qubits = circuit["n_qubits"]
    if not isinstance(n_qubits, int) or isinstance(n_qubits, bool):
        raise ValueError("n_qubits must be an integer")
    n_tgt = task["target_qubits"]
    max_anc = task["max_ancillas"]
    if n_qubits < n_tgt:
        raise ValueError(f"n_qubits={n_qubits} < target_qubits={n_tgt}")
    n_anc = n_qubits - n_tgt
    if n_anc > max_anc:
        raise ValueError(f"ancillas={n_anc} exceeds max_ancillas={max_anc}")
    if n_qubits > suite["max_total_qubits"]:
        raise ValueError(f"n_qubits={n_qubits} exceeds suite cap {suite['max_total_qubits']}")

    gates = circuit["gates"]
    if not isinstance(gates, list):
        raise ValueError("gates must be a list")
    if len(gates) > task["max_gates"]:
        raise ValueError(f"gate count {len(gates)} exceeds the task's gate cap {task['max_gates']}")

    parsed = []
    for idx, g in enumerate(gates):
        if not isinstance(g, (list, tuple)) or len(g) not in (2, 3):
            raise ValueError(f"gate[{idx}]: expected [name, q] or [name, q0, q1]")
        name = g[0]
        if not isinstance(name, str) or name not in ALLOWED_GATES:
            raise ValueError(f"gate[{idx}]: forbidden gate {name!r} (allowed: {sorted(ALLOWED_GATES)})")
        if name in ALLOWED_1Q:
            if len(g) != 2:
                raise ValueError(f"gate[{idx}]: 1q gate {name} takes 1 qubit")
            q = g[1]
            if not isinstance(q, int) or isinstance(q, bool) or not (0 <= q < n_qubits):
                raise ValueError(f"gate[{idx}]: invalid qubit {q!r}")
            parsed.append((name, (q,)))
        else:
            if len(g) != 3:
                raise ValueError(f"gate[{idx}]: 2q gate {name} takes 2 qubits")
            q0, q1 = g[1], g[2]
            if (not isinstance(q0, int) or isinstance(q0, bool) or
                not isinstance(q1, int) or isinstance(q1, bool) or
                not (0 <= q0 < n_qubits) or not (0 <= q1 < n_qubits) or q0 == q1):
                raise ValueError(f"gate[{idx}]: invalid 2q targets ({q0!r}, {q1!r})")
            parsed.append((name, (q0, q1)))
    dense_ops = count_dense_ops(n_qubits, parsed)
    if dense_ops > task["max_dense_ops"]:
        raise ValueError(f"dense-op count {dense_ops} exceeds the task's dense-op cap {task['max_dense_ops']}")
    return n_qubits, n_anc, parsed


def count_dense_ops(n_qubits: int, gates) -> int:
    """Number of dense ops: maximal runs of 1-qubit gates on one qubit,
    with no two-qubit gate on that qubit in between, that contain at least one H."""
    has_h = [False] * n_qubits
    count = 0
    for name, qs in gates:
        if len(qs) == 1:
            if name == "H":
                has_h[qs[0]] = True
        else:
            for q in qs:
                count += has_h[q]
                has_h[q] = False
    return count + sum(has_h)


def count_resources(n_qubits: int, n_ancillas: int, gates):
    """Exact integer resource counts, pinned-definition T-depth and total depth."""
    t_count = 0
    clifford_1q = 0
    cnot_count = 0
    cz_count = 0
    # Per-qubit DAG layers for total depth and T-depth
    depth_q = [0] * n_qubits
    t_depth_q = [0] * n_qubits

    for name, qs in gates:
        if len(qs) == 1:
            q = qs[0]
            depth_q[q] += 1
            if name in T_GATES:
                t_count += 1
                t_depth_q[q] += 1
            else:
                clifford_1q += 1
        else:
            q0, q1 = qs
            d = max(depth_q[q0], depth_q[q1]) + 1
            depth_q[q0] = depth_q[q1] = d
            td = max(t_depth_q[q0], t_depth_q[q1])
            t_depth_q[q0] = t_depth_q[q1] = td
            if name == "CNOT":
                cnot_count += 1
            else:
                cz_count += 1

    return {
        "t_count": t_count,
        "t_depth": max(t_depth_q, default=0),
        "ancillas": n_ancillas,
        "logical_qubits": n_qubits,
        "clifford_count": clifford_1q + cnot_count + cz_count,
        "cnot_count": cnot_count,
        "cz_count": cz_count,
        "total_gates": len(gates),
        "circuit_depth": max(depth_q, default=0),
        # Reported in resource-estimation units, never ranked. Four T gates
        # count as one Toffoli: the measurement-assisted cost, although this
        # gate set is unitary only (a unitary Toffoli costs 7 T). The
        # "space-time volume" is total qubits x T-count / 4, not qubits x depth. Both values are multiples of 0.25 well below 2**53,
        # so the float is exact.
        "toffoli_equivalents": t_count / 4,
        "logical_spacetime_volume": n_qubits * t_count / 4,
    }


# Monomial gates map each basis state to one basis state times a power of
# w = e^{i pi/4}. They are tracked exactly, as an index permutation and integer
# phases mod 8, and never touch the dense state. Each entry: (flip, h0, h1) for
# one qubit: flip the bit or not; phase exponent when the bit was 0 / 1.
MONOMIAL_1Q = {
    "X": (1, 0, 0), "Y": (1, 2, 6), "Z": (0, 0, 4),
    "S": (0, 0, 2), "Sdg": (0, 0, 6), "T": (0, 0, 1), "Tdg": (0, 0, 7),
}
OMEGA = np.exp(1j * np.pi / 4.0 * np.arange(8))


def fuse_1q_runs(n_qubits: int, gates):
    """Group consecutive 1-qubit gates on each qubit into runs, in a valid order.

    Returns ops: ("RUN", q, [names in time order]) or (name, q0, q1) for 2-qubit gates.
    """
    pending = [[] for _ in range(n_qubits)]
    ops = []

    def flush(q):
        if pending[q]:
            ops.append(("RUN", q, pending[q]))
            pending[q] = []

    for name, qs in gates:
        if len(qs) == 1:
            pending[qs[0]].append(name)
        else:
            q0, q1 = qs
            flush(q0)
            flush(q1)
            ops.append((name, q0, q1))
    for q in range(n_qubits):
        flush(q)
    return ops


def simulate_isometry(n_qubits: int, n_tgt: int, gates):
    """Evolve the 2^{n_tgt} basis columns |x> tensor |0^{n_anc}> (big-endian: target qubits 0..n_tgt-1).

    The logical state is L = M S, where S is the dense (2^n x 2^n_tgt) array and
    M is a pending monomial operator M|r> = w^{k[r]} |perm[r]>, kept exactly in
    integers. CNOT, CZ and 1-qubit runs without H only update (perm, k). A run
    containing H first folds M into S with one gather pass, then applies its
    fused 2x2 matrix with one batched matmul. The number of such dense ops is
    the cost that matters at 12 qubits; it is returned with the fused-op count.
    """
    n_anc = n_qubits - n_tgt
    dim_tgt = 1 << n_tgt
    dim_tot = 1 << n_qubits
    S = np.zeros((dim_tot, dim_tgt), dtype=np.complex128)
    idx = np.arange(dim_tgt) << n_anc
    S[idx, np.arange(dim_tgt)] = 1.0
    buf = np.empty_like(S)
    scratch = np.empty(S.size // 2, dtype=np.complex128)

    rows = np.arange(dim_tot, dtype=np.int64)
    perm = rows.copy()
    k = np.zeros(dim_tot, dtype=np.int64)
    perm_dirty = phase_dirty = False
    shift = [n_qubits - 1 - q for q in range(n_qubits)]
    row = np.dtype((np.void, dim_tgt * 16))  # one row of S as a single item, for fast row gathers

    def flush():
        """Fold the pending monomial into S: S'[perm[r]] = w^{k[r]} S[r]."""
        nonlocal S, buf, perm, k, perm_dirty, phase_dirty
        if perm_dirty:
            inv = np.empty_like(perm)
            inv[perm] = rows
            np.take(S.view(row).reshape(-1), inv, out=buf.view(row).reshape(-1))
            S, buf = buf, S
            kk = k[inv] & 7
        else:
            kk = k & 7
        if phase_dirty and kk.any():
            S *= OMEGA[kk][:, None]
        perm = rows.copy()
        k = np.zeros(dim_tot, dtype=np.int64)
        perm_dirty = phase_dirty = False

    ops = fuse_1q_runs(n_qubits, gates)
    dense_ops = 0
    for op in ops:
        kind = op[0]
        if kind == "RUN":
            _, q, names = op
            s = shift[q]
            if "H" not in names:
                for name in names:
                    flip, h0, h1 = MONOMIAL_1Q[name]
                    if h0 or h1:
                        k += h0 + (h1 - h0) * ((perm >> s) & 1)
                        phase_dirty = True
                    if flip:
                        perm ^= 1 << s
                        perm_dirty = True
                continue
            flush()
            U = np.eye(2, dtype=np.complex128)
            for name in names:
                U = G1Q[name] @ U
            # Explicit two-term combination into preallocated arrays: numpy's batched
            # matmul has shapes here that are 10-100x slower than this.
            view = S.reshape(1 << q, 2, (dim_tot >> (q + 1)) * dim_tgt)
            out = buf.reshape(view.shape)
            a, b = view[:, 0, :], view[:, 1, :]
            o0, o1 = out[:, 0, :], out[:, 1, :]
            t = scratch.reshape(a.shape)
            np.multiply(a, U[0, 0], out=o0)
            np.multiply(b, U[0, 1], out=t)
            o0 += t
            np.multiply(a, U[1, 0], out=o1)
            np.multiply(b, U[1, 1], out=t)
            o1 += t
            S, buf = buf, S
            dense_ops += 1
        elif kind == "CNOT":
            _, c, t = op
            perm ^= ((perm >> shift[c]) & 1) << shift[t]
            perm_dirty = True
        else:  # CZ
            _, a, b = op
            k += 4 * ((perm >> shift[a]) & (perm >> shift[b]) & 1)
            phase_dirty = True
    flush()
    return S, idx, {"fused_ops": len(ops), "dense_ops": dense_ops}


_TARGET_UNITARY_CACHE = {}


def target_unitary(task: dict) -> np.ndarray:
    """Build exact target unitary U_target (with qubit 0 as control when controlled=True).

    Cached in-process by exact Hamiltonian parameters (system_qubits, controlled,
    t, terms) as a read-only array so batch verification computes expm(-iHt) once
    per task.
    """
    key = (
        int(task["system_qubits"]),
        bool(task["controlled"]),
        float(task["t"]),
        tuple((p, float(c)) for p, c in task["terms"]),
    )
    cached = _TARGET_UNITARY_CACHE.get(key)
    if cached is not None:
        return cached
    H = hamiltonian_matrix(task["system_qubits"], task["terms"])
    U = expm(-1j * H * task["t"])
    if task["controlled"]:
        dim_sys = 1 << task["system_qubits"]
        U_ctrl = np.eye(2 * dim_sys, dtype=np.complex128)
        U_ctrl[dim_sys:, dim_sys:] = U
        U = U_ctrl
    U.setflags(write=False)
    _TARGET_UNITARY_CACHE[key] = U
    return U


# Allowance for floating-point error in the eigenvalues behind the lower bound;
# a circuit is rejected on the lower bound alone only when it clears epsilon by this.
LOWER_BOUND_SLACK = 1e-9


def phase_invariant_isometry_error(V_mat: np.ndarray, idx: np.ndarray, U_tgt: np.ndarray,
                                   accept_below=None, reject_above=None):
    """Exact phase-invariant spectral norm min_phi ||V - e^{i phi} (U_tgt tensor |0^anc>)||_2.

    Uses the exact Hermitian identity on the 2^{n_tgt} x 2^{n_tgt} overlap matrix
    M = U_tgt^dag U_sub:
        (V - e^{i phi} W)^dag (V - e^{i phi} W) = V^dag V + I - e^{-i phi} M - e^{i phi} M^dag.
    Also returns empirical unitarity drift ||V^dag V - I||_2 and max ancilla leakage.
    """
    dim_tgt = U_tgt.shape[0]
    I_tgt = np.eye(dim_tgt, dtype=np.complex128)
    gram = V_mat.conj().T @ V_mat
    unitarity_drift = float(np.linalg.norm(gram - I_tgt, ord=2))

    U_sub = V_mat[idx, :]
    if V_mat.shape[0] == dim_tgt:
        ancilla_leakage = 0.0
    else:
        mask = np.ones(V_mat.shape[0], dtype=bool)
        mask[idx] = False
        V_leak = V_mat[mask, :]
        # Exact operator norm ||V_leak||_2 via smaller Gram matrix (dim_tgt x dim_tgt)
        leak_gram = V_leak.conj().T @ V_leak
        leak_gram = 0.5 * (leak_gram + leak_gram.conj().T)
        ancilla_leakage = float(math.sqrt(max(0.0, float(np.linalg.eigvalsh(leak_gram)[-1]))))

    M = U_tgt.conj().T @ U_sub
    base_term = gram + I_tgt  # = 2I up to floating-point unitarity drift

    def err_at(phi: float) -> float:
        phase = complex(math.cos(phi), -math.sin(phi))
        A = base_term - phase * M - phase.conjugate() * M.conj().T
        # Symmetrize numerically before eigvalsh
        A = 0.5 * (A + A.conj().T)
        lam_max = float(np.linalg.eigvalsh(A)[-1])
        return math.sqrt(max(0.0, lam_max))

    # Any phase gives an upper bound on the phase-invariant error, and the
    # bound below holds from beneath, so the search only decides how tight
    # the verdict's margin is, never whether it is sound.
    #
    # Lower bound, valid for every phase phi: W^dag (V - e^{i phi} W) = M - e^{i phi} I,
    # whose norm is at least its spectral radius max_j |mu_j - e^{i phi}|. That is at
    # least max_j |1 - |mu_j|| and at least half the diameter of {mu_j} (triangle
    # inequality). The leaked component of V is untouched by the phase, so the
    # leakage is a lower bound too.
    mu_all = np.linalg.eigvals(M)
    diam = float(np.max(np.abs(mu_all[:, None] - mu_all[None, :]))) if mu_all.size > 1 else 0.0
    lower = max(ancilla_leakage, float(np.max(np.abs(1.0 - np.abs(mu_all)))), 0.5 * diam)

    # Upper bound: for a near-unitary M the optimal phase is the midpoint of the
    # shortest arc holding M's eigenphases; refine it with a short bounded search,
    # unless the lower bound already settles a failure.
    settled_fail = reject_above is not None and lower - LOWER_BOUND_SLACK > reject_above
    phase_search = "eigenphase"
    best_phi, best_err = 0.0, err_at(0.0)
    mu = mu_all[np.abs(mu_all) > 0.5]
    arc = (-math.pi, math.pi)
    if mu.size:
        ph = np.sort(np.mod(np.angle(mu), 2.0 * math.pi))
        gaps = np.diff(np.concatenate([ph, [ph[0] + 2.0 * math.pi]]))
        j = int(np.argmax(gaps))
        start = float(ph[(j + 1) % ph.size])
        width = 2.0 * math.pi - float(gaps[j])
        phi_c = math.remainder(start + 0.5 * width, 2.0 * math.pi)
        arc = (phi_c - 0.5 * width - 1e-3, phi_c + 0.5 * width + 1e-3)
        cands = [(phi_c, err_at(phi_c))]
        if not settled_fail:
            opt = minimize_scalar(err_at, bounds=(phi_c - 1e-4, phi_c + 1e-4), method="bounded",
                                  options={"xatol": 1e-12, "maxiter": 12})
            cands.append((float(opt.x), float(opt.fun)))
        for phi, val in cands:
            if val < best_err:
                best_phi, best_err = phi, val

    # Search further only when the verdict is not already settled from both sides:
    # the upper bound has not cleared `accept_below` and the lower bound has not
    # exceeded `reject_above`. The search is confined to the eigenphase arc, where
    # the optimum lies for a near-normal M, plus a coarse sweep of the full circle.
    undecided = (accept_below is None or best_err > accept_below) and not settled_fail
    if undecided:
        phase_search = "extended"
        grid = list(np.linspace(arc[0], arc[1], 9)) + list(np.linspace(-math.pi, math.pi, 8, endpoint=False))
        g_phi = min(grid, key=err_at)
        step = max((arc[1] - arc[0]) / 8.0, 1e-3)
        opt = minimize_scalar(err_at, bounds=(g_phi - step, g_phi + step), method="bounded",
                              options={"xatol": 1e-11, "maxiter": 30})
        for phi, val in ((g_phi, err_at(g_phi)), (float(opt.x), float(opt.fun))):
            if val < best_err:
                best_phi, best_err = phi, val
    elif settled_fail:
        phase_search = "lower-bound"
    opt_phi = best_phi
    # The search above uses the Gram form, whose entries are about 2 and cancel
    # down to about eps^2, so it loses digits near the threshold. The reported
    # error is the spectral norm of V - e^{i phi} W itself, at the chosen phase.
    W = np.zeros_like(V_mat)
    W[idx, :] = U_tgt
    direct = float(np.linalg.norm(V_mat - complex(math.cos(opt_phi), math.sin(opt_phi)) * W, ord=2))
    return {
        "achieved_error": direct,
        "gram_error": best_err,
        "optimal_global_phase": opt_phi,
        "unitarity_drift": unitarity_drift,
        "ancilla_leakage": ancilla_leakage,
        "phase_search": phase_search,
        "lower_bound": lower,
    }


def _rejection(reason, t0, *, task=None, submission_id=None, manifest_sha256=None, artifact_sha256=None):
    """Receipt for a submission rejected before simulation."""
    suite = load_suite()
    return {
        "schema_version": "0.1.0",
        "challenge_id": CHALLENGE_ID,
        "suite_version": suite["version"],
        "track_id": task["track"] if task else None,
        "task_id": task["id"] if task else None,
        "task_role": task.get("role") if task else None,
        "submission_id": submission_id,
        "artifact_sha256": artifact_sha256,
        "manifest_sha256": manifest_sha256,
        "task_sha256": task_sha256(task["id"]) if task and (TASKS_DIR / f"{task['id']}.json").exists() else None,
        "evaluator_sha256": verifier_hashes(),
        "verification": {"tier": "static", "method": "exact Clifford+T dense clean-ancilla isometry spectral norm"},
        "passed": False,
        "evidence": [],
        "reason": reason,
        "verify_seconds": round(time.perf_counter() - t0, 4),
    }


def _read_regular(path, cap, what):
    """Bytes of a regular file under `cap`, or a rejection reason (str)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return f"{what} is missing"
    if not stat.S_ISREG(st.st_mode):
        return f"{what} must be a regular file, not a symlink, FIFO or device"
    if st.st_size > cap:
        return f"{what} is {st.st_size} bytes, over the {cap}-byte cap"
    try:
        return pathlib.Path(path).read_bytes()
    except OSError as e:
        return f"{what} cannot be read ({e.strerror or e})"


def verify_circuit_bytes(raw: bytes, *, submission_id=None):
    """Verify circuit.txt bytes. Every defect yields a rejection receipt."""
    t0 = time.perf_counter()
    if len(raw) > MAX_CIRCUIT_BYTES:
        return _rejection(f"{CIRCUIT_FILE} is {len(raw)} bytes, over the {MAX_CIRCUIT_BYTES}-byte cap", t0)
    artifact = sha256_bytes(raw)
    try:
        circuit = parse_circuit_text(raw)
    except ValueError as e:
        return _rejection(str(e), t0, artifact_sha256=artifact)
    return verify_circuit(circuit, submission_id=submission_id, artifact_sha256=artifact)


def verify_circuit_file(path, *, submission_id=None):
    """Verify a circuit.txt file on its own (local use; CI verifies whole submissions)."""
    raw = _read_regular(path, MAX_CIRCUIT_BYTES, CIRCUIT_FILE)
    if isinstance(raw, str):
        return _rejection(raw, time.perf_counter())
    return verify_circuit_bytes(raw, submission_id=submission_id)


def accepted_suite_versions(suite: dict, *, require_current: bool = False):
    """Suite versions accepted in submission envelopes, current version first.

    A frozen task is never edited when the suite bumps its version (for example
    from 0.1.0-draft to 0.1.0 at freeze, or from 0.1.0 to 0.2.0 when new tasks
    are added). Prior versions listed under `compatible_versions` in suite.json
    remain valid for committed entries on the board and compatibility sweeps;
    newly submitted PRs pass `require_current=True` so they name `suite["version"]`.
    """
    current = suite["version"]
    if require_current:
        return (current,)
    extra = [v for v in suite.get("compatible_versions", ()) if isinstance(v, str) and v != current]
    return (current, *extra)


def check_envelope(env: dict, sub_id: str, circuit: dict, artifact_sha256: str, suite: dict, *,
                   require_current_version: bool = False):
    """Cross-check the fields of submission.json the verdict relies on. Returns a reason or None.

    The whole envelope is first validated against the vendored common schema
    (schemas/submission.schema.json, pinned in schemas/PINS.json); these checks
    add what the schema cannot express.
    """
    problems = envelope_schema.errors(env, envelope_schema.load())
    if problems:
        return "submission.json does not match the envelope schema: " + "; ".join(problems[:5])
    if env.get("submission_id") != sub_id:
        return f"submission_id {env.get('submission_id')!r} must equal the directory name {sub_id!r}"
    if env.get("challenge_id") != CHALLENGE_ID:
        return f"challenge_id must be {CHALLENGE_ID!r}"
    authors = env.get("authors")
    if (not isinstance(authors, list) or not authors
            or not all(isinstance(a, str) and AUTHOR_RE.fullmatch(a) for a in authors)):
        return "authors must be a non-empty list of GitHub handles written with their @, such as \"@octocat\""
    if (env.get("baseline") is True) != (sub_id in suite.get("baselines", [])):
        return "baseline must be true exactly for the submission ids listed under baselines in suite.json"
    allowed_versions = accepted_suite_versions(suite, require_current=require_current_version)
    env_version = env.get("challenge_version")
    if env_version not in allowed_versions:
        if len(allowed_versions) == 1:
            return f"challenge_version must be {allowed_versions[0]!r}"
        return f"challenge_version must be one of {list(allowed_versions)!r}"
    want_task = f"{circuit['task_id']}@{env_version}"
    if env.get("task_ids") != [want_task]:
        return f"task_ids must be [{want_task!r}], the task this circuit names at suite version {env_version!r}"
    method = env.get("method")
    vocab = suite.get("method_tags", {})
    if not isinstance(method, dict) or not isinstance(method.get("name"), str) or not method["name"].strip():
        return "method must be an object with a non-empty name"
    tags = method.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(x, str) and x in vocab for x in tags):
        return f"method.tags must be a list of tags from method_tags in suite.json: {sorted(vocab)}"
    art = env.get("artifact")
    if not isinstance(art, dict) or art.get("path") != CIRCUIT_FILE or art.get("kind") != "synthesis-circuit":
        return f"artifact must be {{'kind': 'synthesis-circuit', 'path': {CIRCUIT_FILE!r}, ...}}"
    if art.get("sha256") != artifact_sha256:
        return f"artifact.sha256 does not match {CIRCUIT_FILE}"
    return None


def verify_submission_dir(path, *, require_current_version: bool = False):
    """Verify submissions/<id>/: the envelope, the circuit, and that they agree."""
    t0 = time.perf_counter()
    path = pathlib.Path(path)
    try:
        # The directory and the one holding it (submissions/) must both be real:
        # a symlink at either level would let one id verify as another.
        for p in (path, path.absolute().parent):
            if not stat.S_ISDIR(os.lstat(p).st_mode):
                return _rejection("the submission must be a real directory, not a symlink or a file, "
                                  "inside a real directory", t0)
    except FileNotFoundError:
        return _rejection("the submission directory is missing", t0)
    sub_id = path.absolute().name
    if not SUBMISSION_ID_RE.fullmatch(sub_id):
        return _rejection("the submission directory name must be 1-128 characters of [a-z0-9-], "
                          "starting with a letter or digit", t0)
    raw_env = _read_regular(path / ENVELOPE_FILE, MAX_ENVELOPE_BYTES, ENVELOPE_FILE)
    if isinstance(raw_env, str):
        return _rejection(raw_env, t0, submission_id=sub_id)
    raw = _read_regular(path / CIRCUIT_FILE, MAX_CIRCUIT_BYTES, CIRCUIT_FILE)
    if isinstance(raw, str):
        return _rejection(raw, t0, submission_id=sub_id)
    artifact = sha256_bytes(raw)
    try:
        env = parse_strict_json(raw_env)
        circuit = parse_circuit_text(raw)
    except ValueError as e:
        return _rejection(str(e), t0, submission_id=sub_id, artifact_sha256=artifact)
    reason = check_envelope(env, sub_id, circuit, artifact, load_suite(),
                            require_current_version=require_current_version)
    if reason:
        return _rejection(reason, t0, submission_id=sub_id, artifact_sha256=artifact)
    res = verify_circuit(circuit, submission_id=sub_id, artifact_sha256=artifact)
    # Baseline status comes from the trusted suite, never from the envelope.
    res["baseline"] = sub_id in load_suite().get("baselines", [])
    return res


def verify_circuit(circuit: dict, *, submission_id=None, task=None, U_tgt=None, manifest_sha256=None,
                   artifact_sha256=None):
    """Run full Tier 1 static verification on a parsed circuit. Returns a result envelope.

    `circuit` is {"task_id", "n_qubits", "gates"} as parse_circuit_text returns
    it. submission_id defaults to the dictionary's own "submission_id" key, or
    "unnamed". artifact_sha256 is the SHA-256 of circuit.txt when the circuit
    came from a file.
    """
    t0 = time.perf_counter()
    suite = load_suite()
    if not isinstance(circuit, dict):
        return _rejection("the circuit must be a mapping of task_id, n_qubits and gates", t0,
                          artifact_sha256=artifact_sha256)
    reject = lambda reason, **kw: _rejection(reason, t0, artifact_sha256=artifact_sha256, **kw)  # noqa: E731

    if submission_id is None:
        submission_id = circuit.get("submission_id", "unnamed")
    if not isinstance(submission_id, str) or not SUBMISSION_ID_RE.fullmatch(submission_id):
        return reject("submission_id must be 1-128 characters of [a-z0-9-], starting with a letter or digit")
    if task is None:
        tid = circuit.get("task_id")
        if not isinstance(tid, str) or not tid:
            return reject("missing task_id", submission_id=submission_id)
        try:
            task, manifest_sha256 = load_task(tid)
        except ValueError as e:
            return reject(str(e), submission_id=submission_id)

    task_digest = task_sha256(task["id"]) if (TASKS_DIR / f"{task['id']}.json").exists() else None
    try:
        n_qubits, n_anc, gates = validate_circuit_structure(circuit, task, suite)
    except ValueError as e:
        return reject(str(e), task=task, submission_id=submission_id, manifest_sha256=manifest_sha256)

    resources = count_resources(n_qubits, n_anc, gates)
    V_mat, idx, sim_cost = simulate_isometry(n_qubits, task["target_qubits"], gates)
    if U_tgt is None:
        U_tgt = target_unitary(task)
    # The fast phase search is accepted only with room for the numerical margin;
    # otherwise the exhaustive search runs, so a near-threshold verdict never
    # depends on the shortcut. That holds while the largest possible margin stays
    # below (1 - 0.999) * epsilon; test_fast_path_room_covers_the_largest_margin
    # pins it for every task, so moving the margin constants or the caps past it
    # fails the tests.
    err_info = phase_invariant_isometry_error(V_mat, idx, U_tgt, accept_below=0.999 * task["epsilon"],
                                              reject_above=task["epsilon"])

    m = suite["numerical_margin"]
    margin = max(m["floor"], m["drift_factor"] * err_info["unitarity_drift"] + m["per_gate"] * resources["total_gates"])
    numerical_upper = err_info["achieved_error"] + margin
    unitary_ok = err_info["unitarity_drift"] <= suite["numerical_unitarity_tol"]
    tol_ok = numerical_upper <= task["epsilon"]
    passed = unitary_ok and tol_ok

    evidence = ["structurally_valid"]
    reason = None
    if not unitary_ok:
        reason = f"unitarity drift {err_info['unitarity_drift']:.3e} exceeds {suite['numerical_unitarity_tol']:.1e}"
    elif not tol_ok:
        reason = f"error {err_info['achieved_error']:.6e} + margin {margin:.2e} = {numerical_upper:.6e} > epsilon {task['epsilon']:.6e}"
    else:
        evidence += ["correctness_checked", "numerically_checked"]

    return {
        "schema_version": "0.1.0",
        "challenge_id": CHALLENGE_ID,
        "suite_version": suite["version"],
        "track_id": task["track"],
        "task_id": task["id"],
        "task_role": task.get("role"),
        "submission_id": submission_id,
        "artifact_sha256": artifact_sha256,
        "manifest_sha256": manifest_sha256,
        "task_sha256": task_digest,
        "evaluator_sha256": verifier_hashes(),
        "verification": {
            "tier": "static",
            "method": "exact Clifford+T dense clean-ancilla isometry spectral norm",
            "statement": (
                "circuit over the pinned Clifford+T gate set implements the pinned target unitary "
                "within epsilon in the phase-invariant clean-ancilla isometry norm, computed in "
                "complex128 with an empirical numerical margin (not a proven rounding bound)"
                if passed else None
            ),
        },
        "environment": {
            "python": platform.python_version(),
            "machine": platform.machine(),
            "numpy": version("numpy"),
            "scipy": version("scipy"),
        },
        "passed": passed,
        "reason": reason,
        "evidence": evidence,
        "resources": resources,
        "error": {
            "epsilon_target": task["epsilon"],
            "achieved_error": err_info["achieved_error"],
            "numerical_margin": margin,
            "numerical_upper_bound": numerical_upper,
            "unitarity_drift": err_info["unitarity_drift"],
            "ancilla_leakage": err_info["ancilla_leakage"],
            "optimal_global_phase": err_info["optimal_global_phase"],
            "phase_search": err_info["phase_search"],
            "numerical_lower_bound": err_info["lower_bound"],
        },
        "fused_ops": sim_cost["fused_ops"],
        "dense_ops": sim_cost["dense_ops"],
        "verify_seconds": round(time.perf_counter() - t0, 4),
    }


def main():
    ap = argparse.ArgumentParser(description="Verify a submission directory, or a circuit.txt on its own.")
    ap.add_argument("path", help="submissions/<id>/ directory, or a circuit.txt file")
    ap.add_argument("--out", help="Optional path to write verification receipt JSON")
    args = ap.parse_args()

    p = pathlib.Path(args.path)
    res = verify_submission_dir(p) if p.is_dir() else verify_circuit_file(p)
    text = json.dumps(res, indent=1) + "\n"
    if args.out:
        pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.out).write_text(text)
    else:
        print(text)
    raise SystemExit(0 if res["passed"] else 1)


if __name__ == "__main__":
    main()
