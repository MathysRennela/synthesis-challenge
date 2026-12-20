# Starter Kit

A minimal end-to-end workflow for building, verifying, comparing, and submitting a circuit to the Synthesis Challenge.

## 1. Install dependencies and inspect the board

```sh
uv sync --frozen --group dev
uv run --frozen python cli/synth.py tasks
uv run --frozen python cli/synth.py frontier molecular-evolution.h2-4q-uncontrolled-t1.5-eps1e-3
```

Both commands read your local checkout, so `git pull` main first. They count committed entries that pass the verifier's structural checks, without re-simulating each one's error; the published board is authoritative.

## 2. Run the starter synthesis loop

[`example_trotter.py`](example_trotter.py) loads a task from [`../suite/tasks/`](../suite/tasks/), synthesizes a second-order Trotter Clifford+T circuit with `pygridsynth`, verifies it locally with `verify/verify.py`, and compares its `(T-count, T-depth, ancillas)` against the task's current Pareto frontier:

```sh
uv run --frozen python starter/example_trotter.py --steps 12 --precision 1e-5 --out gates.json
```

Replace the Trotter builder in `example_trotter.py` with your own compiler (e.g., commuting-group ordering, higher-order product formulas, ZX/T-count optimization, ancilla-assisted phase gadgets, or numerical synthesis).

## 3. Importing circuits from OpenQASM 2.0

If your compiler outputs OpenQASM 2.0 over the Clifford+T gate set (`h, s, sdg, x, y, z, t, tdg, cx, cz`), pass it directly to `synth new --qasm` or convert it first:

```sh
uv run --frozen python cli/synth.py import-qasm circuit.qasm --out gates.json
```

Qubit order: `q[i]` is qubit `i`, and tasks are big-endian (qubit 0 is the most significant bit, and character `k` of a Pauli string acts on qubit `k`). Qiskit labels Pauli strings little-endian, so a circuit built in Qiskit from a task's terms comes out qubit-reversed and fails the error check unless you reverse the indices first.

## 4. Dry-run, write, and preflight a submission

```sh
# Check validity and Pareto dominance without writing to submissions/
uv run --frozen python cli/synth.py new <task-id> <your-id> \
  --gates gates.json --author @<github-login> \
  --method "<short description>" --tag trotter-product \
  --training-regime general --dry-run

# Write submissions/<your-id>/ when ready (drop --dry-run)
uv run --frozen python cli/synth.py new <task-id> <your-id> \
  --gates gates.json --author @<github-login> \
  --method "<short description>" --tag trotter-product \
  --training-regime general

# Install pre-commit and pre-push hooks, commit, and run full preflight
uv run --frozen python cli/synth.py hooks
git checkout -b submit-<your-id>
git add submissions/<your-id>/
git commit -m "Submit <your-id>"
make preflight AUTHOR=<github-login>
```

For the full rules, see [`../SUBMIT.md`](../SUBMIT.md) and [`../README.md`](../README.md).
