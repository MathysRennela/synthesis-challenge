"""Hostile and invalid circuit fixtures for the static verifier.

Each fixture targets one cheating or failure mode:
  forbidden_gate          smuggles a non-Clifford+T gate (Rz)
  ancilla_leakage         implements the target but leaves an ancilla flipped
  ancilla_entangled       leaves an ancilla entangled with the system
  undeclared_ancilla      uses a qubit beyond the declared n_qubits
  wrong_controlled_phase  drops the identity-term relative phase of a controlled task
  over_ancilla_cap        exceeds the task's ancilla cap
  over_gate_cap           exceeds the task's gate cap
  over_dense_op_cap       exceeds the task's dense-op cap (H-containing 1-qubit runs)
  self_cnot               uses the same qubit as control and target
  bool_qubit              passes a JSON boolean as a qubit index
  under_trotterized       a valid Clifford+T circuit that misses epsilon
  declared_resources      claims a lower T-count and T-depth than it has
  t_depth_reorder         the same unitary with T gates moved across a CNOT,
                          to check that T-depth follows submitted order

Raw-byte fixtures (HOSTILE_BYTES) target the circuit.txt grammar: generic
defects (blank lines, stray whitespace, CRLF, leading zeros, unknown letters,
empty runs, comments, a missing final newline, non-ASCII, a wrong header,
out-of-range qubits, an oversized file, an expansion bomb) and second
spellings of a valid circuit (a non-maximal run, a misplaced run, the wrong
operand order, a reversed CZ, an unsorted tail), each refused as not canonical.
Envelope fixtures (ENVELOPE_DEFECTS) target submission.json beside a valid circuit:
  wrong_submission_id, wrong_task, wrong_sha, wrong_artifact_path,
  duplicate_key, nan_constant, not_an_object
Dictionary fixtures for identity fields:
  object_submission_id    a submission_id that is a JSON object
  unknown_task_id         a task id the manifest does not list
  non_string_task_id      a task_id that is a JSON list
  uppercase_submission_id a submission_id outside [a-z0-9-]
"""

import baselines
import verify

SMOKE = "molecular-evolution.h2-4q-uncontrolled-t1.5-eps1e-3"
CONTROLLED = "lattice-evolution.hubbard-1x4-8q-controlled-t0.28-eps1e-3"


def forbidden_gate(tid=SMOKE):
    return {"submission_id": "hostile-forbidden-gate", "task_id": tid, "n_qubits": 4,
            "gates": [["H", 0], ["Rz", 0, 0.25], ["H", 0]]}


def ancilla_leakage(valid_circuit: dict):
    """Add one ancilla to a valid circuit and leave it in |1>."""
    n = valid_circuit["n_qubits"]
    return {"submission_id": "hostile-ancilla-leakage", "task_id": valid_circuit["task_id"],
            "n_qubits": n + 1, "gates": list(valid_circuit["gates"]) + [["X", n]]}


def ancilla_entangled_leakage(valid_circuit: dict):
    """Add one ancilla and leave it entangled with qubit 0."""
    n = valid_circuit["n_qubits"]
    return {"submission_id": "hostile-ancilla-entangled", "task_id": valid_circuit["task_id"],
            "n_qubits": n + 1, "gates": list(valid_circuit["gates"]) + [["CNOT", 0, n]]}


def undeclared_ancilla(valid_circuit: dict):
    """Use a qubit index the circuit did not declare, to dodge the ancilla count."""
    n = valid_circuit["n_qubits"]
    return {"submission_id": "hostile-undeclared-ancilla", "task_id": valid_circuit["task_id"],
            "n_qubits": n, "gates": [["CNOT", 0, n]] + list(valid_circuit["gates"]) + [["CNOT", 0, n]]}


def wrong_controlled_phase(synth: baselines.GridSynth):
    """Controlled Hubbard circuit built without the identity terms."""
    task, _ = verify.load_task(CONTROLLED)
    stripped = dict(task)
    stripped["terms"] = [[p, c] for p, c in task["terms"] if set(p) != {"I"}]
    circ = baselines.build_trotter_circuit(stripped, synth, steps=2, precision=1e-4,
                                           variant="trotter2-gridsynth",
                                           submission_id="hostile-wrong-ctrl-phase")
    circ["task_id"] = CONTROLLED
    return circ


def over_ancilla_cap(tid=SMOKE):
    return {"submission_id": "hostile-over-ancillas", "task_id": tid,
            "n_qubits": 9,  # 4 target + 5 ancillas > cap of 2
            "gates": [["H", 0]]}


def over_gate_cap(tid=SMOKE):
    task, _ = verify.load_task(tid)
    return {"submission_id": "hostile-over-gates", "task_id": tid, "n_qubits": 4,
            "gates": [["X", 0]] * (task["max_gates"] + 1)}


def over_dense_op_cap(tid=SMOKE):
    """One more H-containing run than the task allows, each closed by a CZ."""
    task, _ = verify.load_task(tid)
    gates = []
    for _ in range(task["max_dense_ops"] + 1):
        gates += [["H", 0], ["CZ", 0, 1]]
    return {"submission_id": "hostile-over-dense-ops", "task_id": tid, "n_qubits": 4, "gates": gates}


def self_cnot(tid=SMOKE):
    return {"submission_id": "hostile-self-cnot", "task_id": tid, "n_qubits": 4,
            "gates": [["CNOT", 1, 1]]}


def bool_qubit(tid=SMOKE):
    return {"submission_id": "hostile-bool-qubit", "task_id": tid, "n_qubits": 4,
            "gates": [["T", True]]}


def under_trotterized(synth: baselines.GridSynth):
    """One Trotter step on H2 at t = 1 misses epsilon = 1e-3."""
    task, _ = verify.load_task(SMOKE)
    return baselines.build_trotter_circuit(task, synth, steps=1, precision=1e-4,
                                           variant="trotter2-gridsynth",
                                           submission_id="hostile-under-trotterized")


def declared_resources(valid_circuit: dict):
    """A valid circuit that also declares resource figures in its own favour."""
    c = dict(valid_circuit)
    c["submission_id"] = "hostile-declared-resources"
    c["resources"] = {"t_count": 1, "t_depth": 1, "ancillas": 0}
    c["t_count"] = 1
    c["t_depth"] = 1
    return c


def t_depth_reorder(tid=SMOKE):
    """Two circuits for the same unitary that differ only in where T sits around a CNOT.

    T on the control commutes with CNOT, so both orders give the same unitary.
    In submitted order, (T0, T1, CNOT) has T-depth 1 and (T1, CNOT, T0) has T-depth 2:
    the CNOT copies qubit 1's counter onto qubit 0 before T0 is applied.
    """
    a = {"submission_id": "t-depth-parallel", "task_id": tid, "n_qubits": 4,
         "gates": [["T", 0], ["T", 1], ["CNOT", 0, 1]]}
    b = {"submission_id": "t-depth-serial", "task_id": tid, "n_qubits": 4,
         "gates": [["T", 1], ["CNOT", 0, 1], ["T", 0]]}
    return a, b


HEADER = f"synthesis-circuit 2\ntask {SMOKE}\nqubits 4\n".encode()

HOSTILE_BYTES = {
    # Generic grammar defects.
    "blank_line": (HEADER + b"0 H\n\nCNOT 0 1\n", "line 5"),
    "trailing_space": (HEADER + b"0 H \n", "line 4"),
    "tab_separator": (HEADER + b"0\tH\n", "line 4"),
    "crlf": (HEADER.replace(b"\n", b"\r\n") + b"0 H\r\n", "LF line endings"),
    "leading_zero": (HEADER + b"01 H\n", "line 4"),
    "unknown_letter": (HEADER + b"0 HQ\n", "line 4"),
    "gate_name_not_letter": (HEADER + b"0 Sdg\n", "line 4"),
    "empty_run": (HEADER + b"0 \n", "line 4"),
    "one_qubit_gate_v1_style": (HEADER + b"H 0\n", "line 4"),
    "comment": (HEADER + b"# a comment\n0 H\n", "line 4"),
    "extra_field": (HEADER + b"CNOT 0 1 2\n", "line 4"),
    "no_final_newline": (HEADER + b"0 H", "end with a newline"),
    "non_ascii": (HEADER + "0 H\n1 \u0124\n".encode(), "ASCII"),
    "wrong_magic": (HEADER.replace(b"circuit 2", b"circuit 1"), "line 1"),
    "missing_header": (b"0 H\n", "three header lines"),
    "bad_qubit_count": (HEADER.replace(b"qubits 4", b"qubits 04"), "line 3"),
    "qubit_out_of_range": (HEADER + b"4 H\n", "not below the qubit count"),
    "two_qubit_self_target": (HEADER + b"CNOT 1 1\n", "invalid two-qubit targets"),
    "oversized": (b"0 H\n" * (verify.MAX_CIRCUIT_BYTES // 4 + 1), "byte cap"),
    "expansion_bomb": (HEADER + b"0 " + b"H" * (verify.MAX_PARSED_GATES + 1) + b"\n", "more than"),
    # A second spelling of a valid circuit: each is refused as not canonical.
    "non_maximal_run": (HEADER + b"0 H\n0 T\nCNOT 0 1\n", "canonical form"),
    "tail_run_too_early": (HEADER + b"CNOT 0 1\n0 T\nCNOT 2 3\n", "canonical form"),
    "operand_order": (HEADER + b"1 H\n0 T\nCNOT 0 1\n", "canonical form"),
    "cz_reversed": (HEADER + b"CZ 1 0\n", "canonical form"),
    "unsorted_tail": (HEADER + b"1 H\n0 T\n", "canonical form"),
    "run_far_from_its_gate": (HEADER + b"0 H\nCNOT 2 3\nCNOT 0 1\n", "canonical form"),
}

# Each maps a valid envelope (dict) to (bytes written as submission.json, expected reason).
ENVELOPE_DEFECTS = {
    "wrong_submission_id": (lambda e: {**e, "submission_id": "someone-else"}, "directory name"),
    "wrong_task": (lambda e: {**e, "task_ids": [CONTROLLED + "@" + e["challenge_version"]]}, "task_ids"),
    "wrong_sha": (lambda e: {**e, "artifact": {**e["artifact"], "sha256": "0" * 64}}, "artifact.sha256"),
    "wrong_artifact_path": (lambda e: {**e, "artifact": {**e["artifact"], "path": "../other/circuit.txt"}},
                            "artifact must be"),
    "duplicate_key": (lambda e: b'{"submission_id": "x", "submission_id": "y"}', "duplicate JSON key"),
    "nan_constant": (lambda e: b'{"x": NaN}', "non-standard JSON constant"),
    "not_an_object": (lambda e: b"[1, 2]", "must be a JSON object"),
}


def object_submission_id(tid=SMOKE):
    return {"submission_id": {"evil": [1, 2, 3]}, "task_id": tid, "n_qubits": 4, "gates": []}


def unknown_task_id():
    return {"submission_id": "hostile-unknown-task", "task_id": "../tasks/MANIFEST", "n_qubits": 4, "gates": []}


def non_string_task_id():
    return {"submission_id": "hostile-list-task", "task_id": [SMOKE], "n_qubits": 4, "gates": []}


def uppercase_submission_id(tid=SMOKE):
    return {"submission_id": "Baseline.H2", "task_id": tid, "n_qubits": 4, "gates": []}
