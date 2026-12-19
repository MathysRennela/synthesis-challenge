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

Raw-byte fixtures (HOSTILE_BYTES) target the circuit.txt grammar:
  blank_line, trailing_space, tab_separator, crlf, leading_zero,
  lowercase_gate, unknown_gate, comment, extra_field, no_final_newline,
  non_ascii, wrong_magic, missing_header, bad_qubit_count, oversized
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

SMOKE = "molecular-evolution.h2-4q-uncontrolled-t1-eps1e-3"
CONTROLLED = "lattice-evolution.hubbard-1x4-8q-controlled-t0.25-eps1e-3"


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


HEADER = f"synthesis-circuit 1\ntask {SMOKE}\nqubits 4\n".encode()

HOSTILE_BYTES = {
    "blank_line": (HEADER + b"H 0\n\nH 0\n", "line 5"),
    "trailing_space": (HEADER + b"H 0 \n", "line 4"),
    "tab_separator": (HEADER + b"H\t0\n", "line 4"),
    "crlf": (HEADER.replace(b"\n", b"\r\n") + b"H 0\r\n", "LF line endings"),
    "leading_zero": (HEADER + b"H 01\n", "line 4"),
    "lowercase_gate": (HEADER + b"h 0\n", "line 4"),
    "unknown_gate": (HEADER + b"Rz 0\n", "line 4"),
    "comment": (HEADER + b"# a comment\nH 0\n", "line 4"),
    "extra_field": (HEADER + b"H 0 1\n", "line 4"),
    "no_final_newline": (HEADER + b"H 0", "end with a newline"),
    "non_ascii": (HEADER + "H 0\nH \u2080\n".encode(), "ASCII"),
    "wrong_magic": (HEADER.replace(b"circuit 1", b"circuit 2"), "line 1"),
    "missing_header": (b"H 0\n", "three header lines"),
    "bad_qubit_count": (HEADER.replace(b"qubits 4", b"qubits 04"), "line 3"),
    "oversized": (b"H 0\n" * (verify.MAX_CIRCUIT_BYTES // 4 + 1), "byte cap"),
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
