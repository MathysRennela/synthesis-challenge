"""Pauli-sum Hamiltonians as dense matrices: the one piece of suite building the verifier needs.

Big-endian convention: qubit 0 is the most significant bit of a basis index.
"""

import numpy as np

PAULI = {
    "I": np.array([[1, 0], [0, 1]], dtype=np.complex128),
    "X": np.array([[0, 1], [1, 0]], dtype=np.complex128),
    "Y": np.array([[0, -1j], [1j, 0]], dtype=np.complex128),
    "Z": np.array([[1, 0], [0, -1]], dtype=np.complex128),
}


def pauli_matrix(n_qubits, pauli_str):
    """Big-endian tensor product: qubit 0 is the most significant bit."""
    assert len(pauli_str) == n_qubits
    M = np.array([[1.0 + 0.0j]], dtype=np.complex128)
    for ch in pauli_str:
        M = np.kron(M, PAULI[ch])
    return M


def hamiltonian_matrix(n_qubits, terms):
    dim = 1 << n_qubits
    H = np.zeros((dim, dim), dtype=np.complex128)
    for pstr, coeff in terms:
        H += coeff * pauli_matrix(n_qubits, pstr)
    return H
