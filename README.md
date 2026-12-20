# Synthesis Challenge

Find cheaper fault-tolerant circuits for Hamiltonian evolution. A submission is a Clifford+T circuit for e^{−iHt}, or its controlled version, for a pinned Hamiltonian. A static verifier checks it to ε = 10⁻³, and each task ranks circuits on an exact Pareto frontier of T-count, T-depth and ancillas.

**[The board](https://unitaryfoundation.github.io/synthesis-challenge/)** · **[Submit a circuit](SUBMIT.md)** · **[Guide for AI agents](AGENTS.md)** · [Contributing](CONTRIBUTING.md) · [Tracks](TRACKS.md)

This README states the rules; the verifier in `verify/` is their binding implementation. Results are **draft** until the v0.1 suite is frozen.

## Tasks

Two tracks group the tasks. Tracks are never ranked or summed; each task has its own frontier.

| Track | Task | Target qubits | Ancilla cap | t | Role |
| --- | --- | ---: | ---: | ---: | --- |
| `molecular-evolution` | H₂ STO-3G, Jordan–Wigner | 4 | 2 | 1.5 | smoke test, not ranked |
| `molecular-evolution` | linear H₄ chain, STO-3G | 8 | 4 | 0.62 | scored |
| `molecular-evolution` | LiH (2e, 4o), controlled | 8 + 1 | 3 | 0.63 | scored |
| `lattice-evolution` | Fermi–Hubbard 2×2 (a 4-site ring) | 8 | 4 | 0.26 | scored |
| `lattice-evolution` | Fermi–Hubbard 1×4 chain, controlled | 8 + 1 | 3 | 0.28 | scored |
| `lattice-evolution` | Heisenberg chain with a disordered Z field | 10 | 0 | 0.11 | scored |

Each time is t = π / (λ_max − λ_min) of the task's Hamiltonian, rounded to two significant figures, so its eigenphases span half the unit circle. With ε = 10⁻³, ε/t is about 1.6 mHa on both molecular tasks, which is chemical accuracy. Every task except LiH needs several Trotter steps; the LiH (2e, 4o) Hamiltonian is close to diagonal, so its grouped baselines pass in one step.

The task files are under [`suite/tasks/`](suite/tasks/), pinned by SHA-256 in `suite/tasks/MANIFEST.json`.

## What counts

- **Valid:** the circuit uses only {H, S, Sdg, X, Y, Z, T, Tdg, CNOT, CZ}, stays within the task's qubit, gate and dense-op caps, and its phase-invariant clean-ancilla isometry error plus a pinned numerical margin is at most 10⁻³. A *dense op* is a maximal run of single-qubit gates on one qubit, with no two-qubit gate on that qubit in between, that contains at least one H: it is the only kind of step that costs the verifier a pass over the full state. The dense-op cap bounds verification time, not circuit quality; a Trotter circuit stays well inside it.
- **T-depth:** computed by the pinned counter rule on the raw circuit in submitted gate order (no commutation or simplification): each qubit starts at 0, `T` and `Tdg` increment that qubit's counter by 1, single-qubit Cliffords leave counters unchanged, and `CNOT`/`CZ` set both operands' counters to their maximum. T-depth is the largest final counter.
- **Record:** the entry is on the task's Pareto frontier: no other entry is at least as good on all of T-count, T-depth and ancillas and better on one. Entries that tie are co-records, and a record loses that status when a later entry beats it.
- **Board-advancing:** the entry was a record when it merged and did not merely tie an earlier entry, so it moved the Pareto frontier. The flag stays after the entry is beaten.
- **Significant record:** the entry was board-advancing when it merged, and against some point of its significance frontier that uses no more ancillas than it does, it cuts T-count by at least 5% while T-depth rises by at most 5%, or cuts T-depth by at least 5% while T-count rises by at most 5%. Its significance frontier is the baselines plus the significant records merged before it. Using fewer ancillas is never significant on its own; it shows as a record in a smaller ancilla cell. Significant records are settled on `main` in merge order, and only on scored tasks: the H₂ smoke task has valid entries and records but no significant records. A significant record keeps its level after it is beaten.
- **Verified badges:** chips computed strictly from the verifier's receipt (never from self-reported fields): `error-headroom` (the receipt's `numerical_upper_bound`, the error plus numerical margin that pass/fail compares with ε, is at most 0.98 ε), `zero-ancilla` (0 ancillas), and `clean-ancilla` (ancillas uncomputed with verified leakage at most 10⁻¹²).

## Scope

The board measures unitary, ancilla-light compilation of product-formula-sized circuits. Measurement, feed-forward, catalysis and mixed-unitary (probabilistic) synthesis are outside the gate set, and qubitization or LCU methods do not fit under the 12-qubit cap. Error is measured on the full qubit space, a deliberate worst case: a method that is exact only in the physical particle-number sector gets no credit for that. Receipts also report Toffoli-equivalents, T-count / 4 (the measurement-assisted Toffoli cost; a unitary Toffoli costs 7 T), and a logical space-time volume, total qubits × T-count / 4 (not qubits × depth); neither is ranked.

## A submission

One directory per entry, `submissions/<id>/`, with `<id>` in lowercase `[a-z0-9-]`:

- `circuit.txt`: the circuit, one line per run of single-qubit gates and one line per two-qubit gate.

  ```text
  synthesis-circuit 2
  task molecular-evolution.h2-4q-uncontrolled-t1.5-eps1e-3
  qubits 4
  0 HT
  CNOT 0 1
  1 Ts
  ```

  A run line is a qubit and its single-qubit gates in order, one letter each: `H S s X Y Z T t`, where `s` and `t` are S† and T†. A two-qubit line is `CNOT control target` or `CZ a b`. The grammar is strict (ASCII, LF line endings, one space between fields, no blank lines or comments), and each circuit has exactly one valid text. Each run is maximal and sits directly before the next two-qubit gate on its qubit, in that gate's operand order. Runs with no later two-qubit gate come last, by qubit, and CZ lists the smaller qubit first. Single-qubit gates on different qubits commute, so this placement changes neither the circuit nor any figure it is ranked on, and circuits that differ only in how those gates interleave share one text. The SHA-256 of the file is the circuit's fingerprint. `verify.dumps_circuit` writes the canonical text from a gate list.
- `submission.json`: the common envelope, with your GitHub handle in `authors` (written with its `@`), the task, the method and the SHA-256 of `circuit.txt`. Only the ids listed under `baselines` in `suite/suite.json` are baselines, and only they may set `"baseline": true`.

The 11 baselines under `submissions/baseline-*` are examples of both files. They are second-order Trotter with gridsynth rotations, tuned against the verifier.

## Check a circuit locally

```sh
uv sync --frozen --group dev
uv run --frozen python cli/synth.py tasks
uv run --frozen python cli/synth.py hooks
uv run --frozen python verify/verify.py submissions/baseline-h2-4q-commuting-groups/
uv run --frozen pytest -q
```

`cli/synth.py hooks` configures `.githooks/pre-commit` (a fast offline check on staged submission layout, canonical `submission.json` formatting, and `circuit.txt` grammar) and `.githooks/pre-push` (offline preflight). See [`starter/`](starter/) for an end-to-end synthesize → verify → compare → submit example.

## Pull requests

A submission pull request adds exactly one new `submissions/<id>/` directory (plus an optional matching `notes/<id>.md` write-up) and touches nothing else; an entry is never edited or deleted after merge, and a correction is a new submission. Its author must be listed in `authors`. Dated research notes on attempts, including abandoned approaches, go in `fieldnotes/` in their own pull request. CI checks out the base branch as a trusted tree and runs every check from there against the pull request:

- scope: one new submission (plus optional `notes/<id>.md`), and never submission data together with trusted code;
- authorship: GitHub handles only, the PR author listed, no model or tool named as an author (declare AI help in `provenance.agent_model`), follow-up `notes/<id>.md` PRs restricted to `<id>`'s authors, and baselines only from maintainers;
- duplicates: no circuit byte-identical to one on `main` or in another open pull request;
- size and content: plain text only, under the per-file caps (32 KiB for notes);
- format: `submission.json` in its canonical formatting;
- prose: the PR body and notes cite only paths a reader can open, and no line the PR adds, and no commit message, names an organisation repository that isn't listed as public (by `unitaryfoundation/<name>`, a `<name>#<number>` reference, or a few known private names checked by hash). A bare name outside those forms is the contributor's responsibility;
- validator integrity: every trusted file matches `verify/validator_manifest.json`.

It then verifies each added submission with the base branch's verifier and suite. Every path except `submissions/` needs a code owner's review. A change to a trusted path (`verify/`, `site/`, `suite/`, `schemas/`, `.github/`, `.githooks/`, `.python-version`, `pyproject.toml`, `uv.lock`, `conftest.py`) also re-pins the manifest (`python3 verify/check_validator_integrity.py --update`) in the same pull request: the manifest check is a review signal that shows exactly which trusted files changed, and code-owner review of that diff is what accepts it. A planned check that goes missing from `main` fails every pull request rather than being skipped.

## Layout

| Path | Holds |
| --- | --- |
| `suite/` | `suite.json`, the committed Hamiltonians, the task files and their generators |
| `verify/` | the trusted verifier, the frontier and result levels, and the pull-request checks |
| `site/` | the trusted board builder, deployed to GitHub Pages by `.github/workflows/site.yml` |
| `cli/` | contributor CLI (`synth.py`) and OpenQASM 2.0 Clifford+T importer (`qasm_import.py`) |
| `starter/` | minimal end-to-end starter script and quickstart guide |
| `baselines/` | the script that tunes and rebuilds the baselines |
| `submissions/` | every entry, baselines included |
| `calibration/` | the cap calibration script |
| `tests/` | verifier, hostile-input, frontier, check, baseline and site tests |

## Citing

Cite the challenge as [`CITATION.cff`](CITATION.cff) gives, and name the commit or date you read the board at, since the board changes with every merged pull request. Cite an entry by its `submissions/<id>/` path.

Licensed under the [Apache License 2.0](LICENSE).
