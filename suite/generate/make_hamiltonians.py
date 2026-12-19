"""Generate the molecular Hamiltonians of the Synthesis Challenge as Pauli-term data.

Run once, with the pinned PySCF and OpenFermion versions of the `generate`
extra in pyproject.toml (uv run --extra generate suite/generate/make_hamiltonians.py);
the output under suite/hamiltonians/ is committed. The
verifier never imports PySCF or OpenFermion: it reads only the committed data.

For every molecule this pins the geometry, basis, frozen core, the exact active
orbital indices, the Jordan-Wigner qubit ordering, the coefficient truncation
threshold and the identity-term handling. The target of the task is the
truncated Hamiltonian written here, not the untruncated one.

Cross-checks, all required to pass before anything is written:
  - the qubit Hamiltonian's lowest eigenvalue in the active electron-number
    sector equals PySCF's CASCI energy (|delta| < 1e-8 Ha);
  - for LiH, the two pi orbitals in the active space are degenerate (< 1e-8 Ha),
    so cylindrical symmetry is preserved.

    python make_hamiltonians.py
"""

import json
import pathlib
from importlib.metadata import version

import numpy as np
import openfermion as of
from pyscf import ao2mo, gto, mcscf, scf

from build_suite import dumps_canonical

HERE = pathlib.Path(__file__).parent.resolve()
OUT = HERE.parent / "hamiltonians"

# Terms with |coefficient| below this are dropped. It removes numerical noise
# only; dropping physically small terms is left to submitters.
TRUNCATION = 1e-10

# Qubit ordering: OpenFermion's interleaved spin orbitals under Jordan-Wigner,
# qubit 2p = active spatial orbital p spin up, qubit 2p+1 = spin down.
# Pauli strings are big-endian: character i acts on qubit i, and qubit 0 is the
# most significant bit, matching build_suite.pauli_matrix and
# openfermion.get_sparse_operator.
QUBIT_ORDERING = "openfermion-interleaved-jw (qubit 2p = orbital p up, 2p+1 = orbital p down)"

MOLECULES = {
    "h4_chain_sto3g_jw": {
        "description": "Linear H4 chain, equal spacing, STO-3G, all orbitals active, Jordan-Wigner.",
        "atom": [("H", (0.0, 0.0, 0.0)), ("H", (0.0, 0.0, 1.0)),
                 ("H", (0.0, 0.0, 2.0)), ("H", (0.0, 0.0, 3.0))],
        "unit": "Angstrom",
        "basis": "sto-3g",
        "charge": 0,
        "spin": 0,
        "frozen_core": [],
        "active": [0, 1, 2, 3],
        "active_electrons": 4,
        "pi_pair": None,
    },
    "lih_sto3g_fc_2e4o_jw": {
        "description": ("LiH at 1.595 A, STO-3G, Li 1s frozen, (2e, 4o) active space "
                        "{2sigma, 3sigma, 1pi_x, 1pi_y} (4sigma* dropped), Jordan-Wigner."),
        "atom": [("Li", (0.0, 0.0, 0.0)), ("H", (0.0, 0.0, 1.595))],
        "unit": "Angstrom",
        "basis": "sto-3g",
        "charge": 0,
        "spin": 0,
        "frozen_core": [0],
        "active": [1, 2, 3, 4],
        "active_electrons": 2,
        "pi_pair": [3, 4],
    },
}


def build(name, spec):
    mol = gto.M(atom=spec["atom"], unit=spec["unit"], basis=spec["basis"],
                charge=spec["charge"], spin=spec["spin"], symmetry=True, verbose=0)
    mf = scf.RHF(mol)
    mf.conv_tol = 1e-12
    mf.kernel()
    if not mf.converged:
        raise RuntimeError(f"{name}: RHF did not converge")

    labels = list(mol.irrep_name[i] for i in range(len(mol.irrep_name)))
    orb_irreps = list(scf.hf_symm.get_orbsym(mol, mf.mo_coeff))
    irrep_of = {mol.irrep_id[i]: labels[i] for i in range(len(labels))}
    mo_irreps = [irrep_of[i] for i in orb_irreps]

    core, active = spec["frozen_core"], spec["active"]
    if spec["pi_pair"]:
        a, b = spec["pi_pair"]
        gap = abs(mf.mo_energy[a] - mf.mo_energy[b])
        if gap > 1e-8 or mo_irreps[a] == mo_irreps[b] or not all(
                lbl in ("E1x", "E1y") for lbl in (mo_irreps[a], mo_irreps[b])):
            raise RuntimeError(f"{name}: orbitals {a},{b} are not the degenerate pi pair "
                               f"({mo_irreps[a]}, {mo_irreps[b]}, gap {gap:.2e})")

    C = mf.mo_coeff
    nmo = C.shape[1]
    hcore = C.T @ mf.get_hcore() @ C
    eri = ao2mo.restore(1, ao2mo.kernel(mol, C), nmo)  # chemist (pq|rs)

    e_core = mol.energy_nuc()
    for c in core:
        e_core += 2.0 * hcore[c, c]
    for c in core:
        for d in core:
            e_core += 2.0 * eri[c, c, d, d] - eri[c, d, d, c]
    h1 = hcore.copy()
    for c in core:
        h1 += 2.0 * eri[:, :, c, c] - eri[:, c, c, :]
    h1 = h1[np.ix_(active, active)]
    g = eri[np.ix_(active, active, active, active)]
    # OpenFermion convention: two_body[p,q,r,s] = <pq|rs> = (ps|qr).
    two_body = np.asarray(g.transpose(0, 2, 3, 1), order="C")
    one_so, two_so = of.chem.molecular_data.spinorb_from_spatial(h1, two_body)
    op = of.InteractionOperator(e_core, one_so, 0.5 * two_so)
    qubit_op = of.jordan_wigner(op)
    n_qubits = 2 * len(active)

    terms = {}
    for term, coeff in qubit_op.terms.items():
        if abs(coeff.imag) > 1e-12:
            raise RuntimeError(f"{name}: complex coefficient on {term}")
        chars = ["I"] * n_qubits
        for q, p in term:
            chars[q] = p
        terms["".join(chars)] = terms.get("".join(chars), 0.0) + float(coeff.real)
    kept = sorted((p, c) for p, c in terms.items() if abs(c) >= TRUNCATION)
    dropped = sum(1 for c in terms.values() if abs(c) < TRUNCATION)

    # Cross-check the truncated qubit Hamiltonian against CASCI.
    cas = mcscf.CASCI(mf, len(active), spec["active_electrons"])
    mo = cas.sort_mo([i + 1 for i in active], base=1)
    e_casci = float(cas.kernel(mo)[0])
    H = sum(c * of.get_sparse_operator(of.QubitOperator(
        " ".join(f"{ch}{i}" for i, ch in enumerate(p) if ch != "I")), n_qubits=n_qubits)
        for p, c in kept)
    H = H.toarray()
    number = of.get_sparse_operator(of.number_operator(n_qubits), n_qubits=n_qubits).toarray().real.diagonal()
    sector = np.where(np.isclose(number, spec["active_electrons"]))[0]
    e_sector = float(np.linalg.eigvalsh(H[np.ix_(sector, sector)])[0])
    if abs(e_sector - e_casci) > 1e-8:
        raise RuntimeError(f"{name}: sector ground energy {e_sector} != CASCI {e_casci}")
    evals = np.linalg.eigvalsh(H)

    return {
        "model": name,
        "description": spec["description"],
        "generator": {
            "script": "make_hamiltonians.py",
            "pyscf": version("pyscf"),
            "openfermion": version("openfermion"),
            "numpy": version("numpy"),
        },
        "geometry": {"unit": spec["unit"], "atoms": [[a, list(xyz)] for a, xyz in spec["atom"]]},
        "basis": spec["basis"],
        "charge": spec["charge"],
        "spin": spec["spin"],
        "reference": "RHF",
        "frozen_core_orbitals": core,
        "active_orbitals": active,
        "active_orbital_irreps": [mo_irreps[i] for i in active],
        "active_orbital_energies": [float(mf.mo_energy[i]) for i in active],
        "active_electrons": spec["active_electrons"],
        "qubit_ordering": QUBIT_ORDERING,
        "truncation_threshold": TRUNCATION,
        "terms_dropped_by_truncation": dropped,
        "identity_term": ("kept: nuclear repulsion and frozen-core energy are included in the "
                          "all-I coefficient, which sets the controlled tasks' relative phase"),
        "num_qubits": n_qubits,
        "casci_energy": e_casci,
        "sector_ground_energy": e_sector,
        "full_spectrum_min": float(evals[0]),
        "full_spectrum_max": float(evals[-1]),
        "terms": [[p, c] for p, c in kept],
    }


def main():
    OUT.mkdir(exist_ok=True)
    for name, spec in MOLECULES.items():
        data = build(name, spec)
        (OUT / f"{name}.json").write_text(dumps_canonical(data))
        print(f"{name}: {data['num_qubits']} qubits, {len(data['terms'])} terms "
              f"(dropped {data['terms_dropped_by_truncation']}), CASCI {data['casci_energy']:.8f}, "
              f"spectrum [{data['full_spectrum_min']:.4f}, {data['full_spectrum_max']:.4f}], "
              f"active irreps {data['active_orbital_irreps']}")


if __name__ == "__main__":
    main()
