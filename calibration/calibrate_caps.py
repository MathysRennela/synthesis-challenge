"""Calibrate each task's caps against the 30 s verification budget.

The verifier's cost has three parts, measured separately per task at its
worst-case width (target qubits plus the full ancilla cap):

  - per monomial gate: CNOT, CZ and 1-qubit runs without H only update an
    index permutation and integer phases, at O(2^n) cost;
  - per dense op: a 1-qubit run containing H folds the pending permutation and
    phases into the dense state and applies a 2x2 matrix, a few full passes
    over the 2^n x 2^n_target array. Measured with a permutation and phases
    pending before every H, the worst case;
  - the error computation on its slowest path, the extended phase search that a
    circuit close to epsilon can force (clear passes and clear failures are
    settled faster, by the eigenphase upper bound or the certified lower bound).

A cap on gates alone must assume every other gate is a dense op. The script
reports that gate cap, and also the dense-op cap that fits the budget together
with the task's draft gate cap. The `dense_ops` count is exact and deterministic:
the number of maximal runs of 1-qubit gates on one qubit (no two-qubit gate on
that qubit in between) that contain an H.

The official caps are measured on the pinned GitHub Actions `ubuntu-24.04`
runner, never on a workstation or the cluster.

    python calibration/calibrate_caps.py [--budget 30] [--out caps.json]
"""

import argparse
import json
import pathlib
import platform
import time

import numpy as np

import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "verify"))
import verify  # noqa: E402

HERE = pathlib.Path(__file__).parent.resolve()


def _sim_seconds(n, n_tgt, circ):
    gates = [(g[0], tuple(g[1:])) for g in circ["gates"]]
    t0 = time.perf_counter()
    _, _, cost = verify.simulate_isometry(n, n_tgt, gates)
    return time.perf_counter() - t0, cost


def _error_seconds(task, U, n):
    """Slowest error computation: the extended phase search on a near-identity isometry."""
    dim_tgt = 1 << task["target_qubits"]
    V = np.zeros((1 << n, dim_tgt), dtype=np.complex128)
    idx = np.arange(dim_tgt) << (n - task["target_qubits"])
    V[idx, np.arange(dim_tgt)] = 1.0
    t0 = time.perf_counter()
    verify.phase_invariant_isometry_error(V, idx, U)  # no shortcuts: extended search
    return time.perf_counter() - t0


def monomial_stream(task, n, n_gates):
    gates, k = [], 0
    while len(gates) < n_gates:
        a, b = k % n, (k + 1) % n
        gates += [["CNOT", a, b], ["T", b], ["CZ", b, a]]
        k += 1
    return {"submission_id": "cal-monomial", "task_id": task["id"], "n_qubits": n, "gates": gates[:n_gates]}


def dense_stream(task, n, n_dense):
    gates = []
    for k in range(n_dense):
        a, b = k % n, (k + 1) % n
        gates += [["H", a], ["CNOT", a, b], ["T", b]]
    return {"submission_id": "cal-dense", "task_id": task["id"], "n_qubits": n, "gates": gates}


def max_dense_ops(n_gates, n_qubits):
    """The most dense ops a circuit of n_gates gates on n_qubits qubits can have.

    A dense op is a maximal run of 1-qubit gates containing an H, closed by a
    2-qubit gate on its qubit or by the end of the circuit. Each needs an H of
    its own; each 2-qubit gate closes at most two runs, and the end closes at
    most one per qubit. With k two-qubit gates the count is at most
    min(2k + n_qubits, n_gates - k), largest at k = (n_gates - n_qubits) / 3:
    (2 * n_gates + n_qubits) / 3. "H a; H b; CNOT a b", repeated, attains it.
    """
    return min(n_gates, (2 * n_gates + n_qubits) // 3)


def gate_cap_without_dense_cap(spare_seconds, per_dense, per_mono, n_qubits):
    """The largest gate cap that keeps the worst case within spare_seconds with no dense-op cap.

    Charges the worst mix: as many dense ops as max_dense_ops allows, the
    remaining gates as monomial gates.
    """
    lo, hi = 0, int(spare_seconds / per_mono) + 1
    while lo < hi:  # largest g with cost(g) <= spare
        g = (lo + hi + 1) // 2
        d = max_dense_ops(g, n_qubits)
        if d * per_dense + (g - d) * per_mono <= spare_seconds:
            lo = g
        else:
            hi = g - 1
    return lo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=30.0)
    ap.add_argument("--monomial-sample", type=int, default=30000)
    ap.add_argument("--dense-sample", type=int, default=300)
    ap.add_argument("--out", help="write the measurements as JSON")
    ap.add_argument("--pinned-runner", action="store_true",
                    help="mark the output JSON as measured on the pinned ubuntu-24.04 runner")
    args = ap.parse_args()

    suite = verify.load_suite()
    rows = []
    for tmeta in suite["tasks"]:
        task, _ = verify.load_task(tmeta["id"])
        U = verify.target_unitary(task)
        n = task["target_qubits"] + task["max_ancillas"]

        t_base = _error_seconds(task, U, n)
        t_mono, c_mono = _sim_seconds(n, task["target_qubits"], monomial_stream(task, n, args.monomial_sample))
        assert c_mono["dense_ops"] == 0
        t_dense, c_dense = _sim_seconds(n, task["target_qubits"], dense_stream(task, n, args.dense_sample))
        assert c_dense["dense_ops"] == args.dense_sample

        per_mono = t_mono / args.monomial_sample
        per_dense = max(t_dense - 2 * args.dense_sample * per_mono, 0.0) / args.dense_sample
        spare = args.budget - t_base
        gate_cap_alone = gate_cap_without_dense_cap(spare, per_dense, per_mono, n)
        dense_cap = int((spare - task["max_gates"] * per_mono) / per_dense)
        rows.append({
            "task": task["id"], "total_qubits": n,
            "error_computation_worst_s": round(t_base, 3),
            "per_monomial_gate_us": round(per_mono * 1e6, 2),
            "per_dense_op_ms": round(per_dense * 1e3, 3),
            "draft_gate_cap": task["max_gates"],
            "gate_cap_without_dense_cap": gate_cap_alone,
            "dense_op_cap_with_draft_gate_cap": dense_cap,
            "draft_dense_op_cap": task["max_dense_ops"],
            "draft_dense_op_cap_fits": task["max_dense_ops"] <= dense_cap,
        })
        print(f"{task['id']}: {n} qubits | error computation (worst) {t_base:.2f} s | "
              f"{per_mono * 1e6:.1f} us/monomial gate | {per_dense * 1e3:.2f} ms/dense op | "
              f"gate cap alone {gate_cap_alone} | dense-op cap with {task['max_gates']} gates: {dense_cap} "
              f"(draft {task['max_dense_ops']}: {'fits' if task['max_dense_ops'] <= dense_cap else 'DOES NOT FIT'})",
              flush=True)
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps({
            "budget_seconds": args.budget,
            "machine": platform.machine(), "processor": platform.processor(),
            "python": platform.python_version(), "pinned_runner": bool(args.pinned_runner),
            "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
