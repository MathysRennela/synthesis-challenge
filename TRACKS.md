# Tracks

Two tracks group the v0.1 tasks. A track is a grouping, never a ranking: each task has its own Pareto frontier of T-count, T-depth and ancillas, shown in nested ancilla cells (`ancillas ≤ k`), and no score is summed across a track.

- **`molecular-evolution`:** Molecular Hamiltonians: many non-local terms with a wide spread of coefficients. These reward term ordering, grouping and the handling of many small terms.
- **`lattice-evolution`:** Lattice Hamiltonians: few, geometrically local terms. These reward commuting-layer parallelism and the structure of the lattice.

Every task asks for e^{−iHt}, or its controlled version with qubit 0 as the control, to ε = 10⁻³. Its time follows the spectral rule, t = π / (λ_max − λ_min), rounded to two significant figures.

| Task | Role | Target qubits | Ancilla cap | t | Description |
| --- | --- | ---: | ---: | ---: | --- |
| `molecular-evolution.h2-4q-uncontrolled-t1.5-eps1e-3` | smoke | 4 | 2 | 1.5 | H2 STO-3G (R = 0.7414 A, Jordan-Wigner, 15 Pauli terms). Non-competitive smoke test: n = 4 is small enough for unstructured unitary synthesis. |
| `molecular-evolution.h4-chain-8q-uncontrolled-t0.62-eps1e-3` | scored | 8 | 4 | 0.62 | Linear H4 chain (spacing 1.0 A), STO-3G, all 4 orbitals active, Jordan-Wigner, uncontrolled e^{-iHt}. |
| `molecular-evolution.lih-8q-controlled-t0.63-eps1e-3` | scored | 9 | 3 | 0.63 | LiH (1.595 A), STO-3G, Li 1s frozen, (2e, 4o) active space keeping the degenerate pi pair, Jordan-Wigner, controlled e^{-iHt} with qubit 0 as control (8 + 1 target qubits). |
| `lattice-evolution.hubbard-2x2-8q-uncontrolled-t0.26-eps1e-3` | scored | 8 | 4 | 0.26 | 2x2 open Fermi-Hubbard lattice (t_hop = 1, U = 2): its 4 bonds form a 4-site ring, one bond more than the 1x4 chain, so nothing genuinely two-dimensional is tested. On-site term U n_up n_down. Jordan-Wigner, uncontrolled e^{-iHt}. |
| `lattice-evolution.hubbard-1x4-8q-controlled-t0.28-eps1e-3` | scored | 9 | 3 | 0.28 | 1x4 open Fermi-Hubbard chain (t_hop = 1, U = 2), on-site term U n_up n_down, Jordan-Wigner, controlled e^{-iHt} with qubit 0 as control (8 + 1 target qubits), including the identity-term relative phase, which depends on that on-site convention. |
| `lattice-evolution.heisenberg-10q-uncontrolled-t0.11-eps1e-3` | scored | 10 | 0 | 0.11 | 10-site open Heisenberg chain with a disordered Z field, as in Childs et al. (PNAS 2018): Pauli couplings 1 (4x the spin-1/2 J of a J S.S convention) and h_j uniform in [-1, 1], committed as data. Uncontrolled e^{-iHt}. Spin-system control. |

The task files under [`suite/tasks/`](suite/tasks/) are binding, and `suite/tasks/MANIFEST.json` pins them by SHA-256. [`CONTRIBUTING.md`](CONTRIBUTING.md#adding-a-task) says how a task is added.
