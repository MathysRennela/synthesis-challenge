"""Minimal end-to-end starter script for the Synthesis Challenge.

Demonstrates the full local loop:
  1. Load a pinned task from `suite/tasks/` via `verify.load_task`.
  2. Synthesize a second-order Trotter Clifford+T circuit using `pygridsynth`.
  3. Verify the circuit locally with `verify.verify_circuit` (exact error + resources).
  4. Compare `(T-count, T-depth, ancillas)` against the task's current Pareto frontier.
  5. Optionally save `gates.json` and print the `cli/synth.py new` command.

Run from the repository root:
    uv sync --frozen --group dev
    uv run --frozen python starter/example_trotter.py
    uv run --frozen python starter/example_trotter.py --steps 12 --precision 1e-5 --out /tmp/h2_gates.json
"""

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
sys.path.insert(0, str(ROOT / "cli"))

import verify  # noqa: E402
import synth  # noqa: E402

DEFAULT_TASK = "molecular-evolution.h2-4q-uncontrolled-t1.5-eps1e-3"


def _synth_rz(angle: float, precision: float):
    """Synthesize Rz(angle) = exp(-i * angle/2 * Z) into Clifford+T gates."""
    try:
        import mpmath
        from pygridsynth.gridsynth import gridsynth_gates
    except ImportError as exc:
        raise SystemExit(
            "pygridsynth is required for this starter script. Install dev dependencies with:\n"
            "  uv sync --frozen --group dev"
        ) from exc
    if abs(angle) < 1e-15:
        return []
    mpmath.mp.dps = 50
    token_map = {"H": "H", "S": "S", "X": "X", "T": "T", "W": None}
    # pygridsynth returns gate strings in matrix order (right-to-left); reverse to circuit order.
    raw = gridsynth_gates(mpmath.mpf(str(angle)), mpmath.mpf(str(precision)))
    out = []
    for ch in reversed(raw):
        if ch == "W":
            continue
        if ch in token_map:
            out.append(token_map[ch])
    return out


def build_trotter2(task: dict, *, steps: int, precision: float):
    """Build a second-order Trotter circuit for an uncontrolled or controlled task.

    For controlled tasks, qubit 0 is the control and system qubit `i` maps to
    circuit qubit `i + 1`. The identity term `I...I` is a global phase when
    uncontrolled, but on a controlled task it adds a relative phase `e^{-i c t}`
    to the |1> branch of the control, implemented by `Rz(-c * t)` on qubit 0.
    Each controlled Pauli rotation `ctrl-exp(-i angle/2 P)` splits into two
    half-angle rotations `Rz(+angle/2)` and `Rz(-angle/2)` on the CNOT-ladder
    pivot, bracketed by `CNOT(0, pivot)`.
    """
    controlled = bool(task.get("controlled"))
    offset = 1 if controlled else 0
    id_coeff = sum(float(coeff) for pauli, coeff in task["terms"] if set(pauli) == {"I"})
    terms = [(pauli, float(coeff)) for pauli, coeff in task["terms"] if set(pauli) != {"I"}]
    dt = float(task["t"]) / steps
    # Cache identical rotation angles to keep synthesis fast.
    rz_cache = {}

    def synth_rz_cached(angle):
        key = round(angle, 14)
        if key not in rz_cache:
            rz_cache[key] = _synth_rz(angle, precision)
        return rz_cache[key]

    def pauli_block(pauli, coeff, half_dt):
        support = [(q + offset, ch) for q, ch in enumerate(pauli) if ch != "I"]
        if not support:
            return []
        angle = 2.0 * coeff * half_dt
        gates = []
        for q, ch in support:
            if ch == "X":
                gates.append(["H", q])
            elif ch == "Y":
                gates.extend([["Sdg", q], ["H", q]])
        for (q0, _), (q1, _) in zip(support, support[1:]):
            gates.append(["CNOT", q0, q1])
        target = support[-1][0]
        if not controlled:
            for name in synth_rz_cached(angle):
                gates.append([name, target])
        else:
            for name in synth_rz_cached(0.5 * angle):
                gates.append([name, target])
            gates.append(["CNOT", 0, target])
            for name in synth_rz_cached(-0.5 * angle):
                gates.append([name, target])
            gates.append(["CNOT", 0, target])
        for (q0, _), (q1, _) in reversed(list(zip(support, support[1:]))):
            gates.append(["CNOT", q0, q1])
        for q, ch in support:
            if ch == "X":
                gates.append(["H", q])
            elif ch == "Y":
                gates.extend([["H", q], ["S", q]])
        return gates

    prefix = []
    if controlled and abs(id_coeff) > 1e-15:
        for name in synth_rz_cached(-id_coeff * float(task["t"])):
            prefix.append([name, 0])

    one_step = []
    for pauli, coeff in terms:
        one_step.extend(pauli_block(pauli, coeff, 0.5 * dt))
    for pauli, coeff in reversed(terms):
        one_step.extend(pauli_block(pauli, coeff, 0.5 * dt))
    return prefix + one_step * steps


def main(argv=None):
    ap = argparse.ArgumentParser(description="Starter synthesis -> verify -> frontier-compare loop.")
    ap.add_argument("--task", default=DEFAULT_TASK, help="Task id from suite/suite.json")
    ap.add_argument("--steps", type=int, default=12, help="Number of second-order Trotter steps")
    ap.add_argument("--precision", type=float, default=1e-5, help="Per-rotation gridsynth precision")
    ap.add_argument("--out", help="Optional path to write gates.json")
    args = ap.parse_args(argv)

    task, manifest_sha = verify.load_task(args.task)
    gates = build_trotter2(task, steps=args.steps, precision=args.precision)
    circuit = {"task_id": task["id"], "n_qubits": task["target_qubits"], "gates": gates}
    receipt = verify.verify_circuit(circuit, task=task, manifest_sha256=manifest_sha)

    if not receipt["passed"]:
        print(f"FAILED: {receipt['reason']}")
        return 1

    res = receipt["resources"]
    err = receipt["error"]
    print(f"Task:      {task['id']}")
    print(f"Passed:    yes (error {err['achieved_error']:.3e} <= {err['epsilon_target']:.1e})")
    print(f"Resources: T-count={res['t_count']:,}, T-depth={res['t_depth']:,}, "
          f"ancillas={res['ancillas']}, CNOTs={res['cnot_count']:,}")

    cmp = synth.compare_to_frontier(task["id"], receipt, root=ROOT)
    print(f"Frontier:  {cmp['summary']}")

    if args.out:
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(gates) + "\n", encoding="utf-8")
        print(f"Wrote {len(gates)} gates to {out_path}")
        print(f"Next step: uv run --frozen python cli/synth.py new {task['id']} <your-id> "
              f"--gates {out_path} --author @<github-login> --method \"<description>\" "
              "--tag trotter-product --dry-run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
