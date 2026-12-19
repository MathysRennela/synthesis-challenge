# Synthesis Challenge

Find cheaper fault-tolerant circuits for Hamiltonian evolution. A submission is a Clifford+T circuit for e^{−iHt}, or its controlled version, for a pinned Hamiltonian. A static verifier checks it to ε = 10⁻³, and each task ranks circuits on an exact Pareto frontier of T-count, T-depth and ancillas.

This README states the rules; the verifier in `verify/` is their binding implementation. Results are **draft** until the v0.1 suite is frozen.

## Tasks

Two tracks group the tasks. Tracks are never ranked or summed; each task has its own frontier.

| Track | Task | Target qubits | Ancilla cap | t | Role |
| --- | --- | ---: | ---: | ---: | --- |
| `molecular-evolution` | H₂ STO-3G, Jordan–Wigner | 4 | 2 | 1 | smoke test, not ranked |
| `molecular-evolution` | linear H₄ chain, STO-3G | 8 | 4 | 0.1 | scored |
| `molecular-evolution` | LiH (2e, 4o), controlled | 8 + 1 | 3 | 0.1 | scored |
| `lattice-evolution` | Fermi–Hubbard 2×2 plaquette | 8 | 4 | 0.25 | scored |
| `lattice-evolution` | Fermi–Hubbard 1×4 chain, controlled | 8 + 1 | 3 | 0.25 | scored |
| `lattice-evolution` | Heisenberg XXX chain with a uniform Z field | 10 | 0 | 0.2 | scored |

The task files are under [`suite/tasks/`](suite/tasks/), pinned by SHA-256 in `suite/tasks/MANIFEST.json`.

## What counts

- **Valid:** the circuit uses only {H, S, Sdg, X, Y, Z, T, Tdg, CNOT, CZ}, stays within the task's qubit, gate and dense-op caps, and its phase-invariant clean-ancilla isometry error plus a pinned numerical margin is at most 10⁻³.
- **Frontier:** no other entry on the task is at least as good on all of T-count, T-depth and ancillas and better on one.
- **Find:** it dominates a point of the Find-frontier (the baselines plus earlier finds) and cuts T-count or T-depth by at least 5% against it, or uses fewer ancillas. Finds are settled on `main` in merge order.

## A submission

One directory per entry, `submissions/<id>/`, with `<id>` in lowercase `[a-z0-9-]`:

- `circuit.txt`: the circuit, one gate per line.

  ```text
  synthesis-circuit 1
  task molecular-evolution.h2-4q-uncontrolled-t1-eps1e-3
  qubits 4
  H 0
  CNOT 0 1
  T 1
  ```

  The grammar is strict: ASCII with LF line endings, one space between fields, no blank lines or comments. Each circuit therefore has one valid spelling, and its SHA-256 is its fingerprint.
- `submission.json`: the common envelope, with your GitHub handle in `authors` (written with its `@`), the task, the method and the SHA-256 of `circuit.txt`. Only the ids listed under `baselines` in `suite/suite.json` are baselines, and only they may set `"baseline": true`.

The 14 baselines under `submissions/baseline-*` are examples of both files. They are second-order Trotter with gridsynth rotations, tuned against the verifier.

## Check a circuit locally

```sh
uv sync --frozen --group dev
uv run --frozen python verify/verify.py submissions/baseline-h2-4q-term-ordered/
uv run --frozen pytest -q
```

## Pull requests

A submission pull request adds exactly one new `submissions/<id>/` directory and touches nothing else; an entry is never edited or deleted after merge, and a correction is a new submission. Its author must be listed in `authors`. CI checks out the base branch as a trusted tree and runs every check from there against the pull request:

- scope: one new submission, and never submission data together with trusted code;
- authorship: GitHub handles only, the PR author listed, no model or tool named as an author (declare AI help in `provenance.agent_model`), and baselines only from maintainers;
- duplicates: no circuit byte-identical to one on `main` or in another open pull request;
- size and content: plain text only, under the per-file caps;
- format: `submission.json` in its canonical formatting;
- prose: the PR body and notes cite only paths a reader can open, and no line the PR adds, and no commit message, names an organisation repository that isn't listed as public (by `unitaryfoundation/<name>`, a `<name>#<number>` reference, or a few known private names checked by hash). A bare name outside those forms is the contributor's responsibility;
- validator integrity: every trusted file matches `verify/validator_manifest.json`.

It then verifies each added submission with the base branch's verifier and suite. Every path except `submissions/` needs a code owner's review. A change to a trusted path (`verify/`, `suite/`, `.github/`, `pyproject.toml`, `uv.lock`, `conftest.py`) also re-pins the manifest (`python3 verify/check_validator_integrity.py --update`) in the same pull request: the manifest check is a review signal that shows exactly which trusted files changed, and code-owner review of that diff is what accepts it. A planned check that goes missing from `main` fails every pull request rather than being skipped.

## Layout

| Path | Holds |
| --- | --- |
| `suite/` | `suite.json`, the committed Hamiltonians, the task files and their generators |
| `verify/` | the trusted verifier, the frontier and result levels |
| `baselines/` | the script that tunes and rebuilds the baselines |
| `submissions/` | every entry, baselines included |
| `calibration/` | the cap calibration script |
| `tests/` | verifier, hostile-input, frontier and baseline tests |

Licensed under the [Apache License 2.0](LICENSE).
