"""Solovay-Kitaev Rz synthesis, kept to reproduce earlier reference points.

The earlier Solovay-Kitaev baselines are kept as reported reference points only; the pinned baselines use gridsynth (baselines.py). The reference
numbers, measured at epsilon = 1e-2 on the earlier draft suite, are in
baselines/reference/sk-eps1e-2-summary.json.
"""

import math

import numpy as np
from scipy.spatial import cKDTree

# --- Exact SU(2) MITM + Solovay-Kitaev synthesizer (Dawson-Nielsen) ---
I2 = np.eye(2, dtype=np.complex128)
H_SU2 = (1j / math.sqrt(2.0)) * np.array([[1, 1], [1, -1]], dtype=np.complex128)
T_SU2 = np.array([[np.exp(-1j * math.pi / 8.0), 0], [0, np.exp(1j * math.pi / 8.0)]], dtype=np.complex128)
TDG_SU2 = T_SU2.conj().T
S_SU2 = T_SU2 @ T_SU2
SDG_SU2 = S_SU2.conj().T
SU2_GATES = {"H": H_SU2, "T": T_SU2, "Tdg": TDG_SU2, "S": S_SU2, "Sdg": SDG_SU2}
INV_1Q = {"H": "H", "X": "X", "Y": "Y", "Z": "Z", "S": "Sdg", "Sdg": "S", "T": "Tdg", "Tdg": "T"}


def _su2_quat(U):
    return np.array([U[0, 0].real, U[0, 0].imag, U[1, 0].real, U[1, 0].imag], dtype=np.float64)


def _su2_dist(U, V):
    return min(float(np.linalg.norm(U - V, ord=2)), float(np.linalg.norm(U + V, ord=2)))


def _quat_key(U):
    q = _su2_quat(U)
    for x in q:
        if abs(x) > 1e-6:
            if x < 0:
                q = -q
            break
    return tuple(np.round(q, 5))


def simplify_1q(seq):
    """Exact local Clifford+T peephole cancellation on a single qubit."""
    out = []
    for g in seq:
        out.append(g)
        while len(out) >= 2:
            a, b = out[-2], out[-1]
            if INV_1Q.get(a) == b:
                out.pop(); out.pop()
            elif a == "T" and b == "T":
                out.pop(); out[-1] = "S"
            elif a == "Tdg" and b == "Tdg":
                out.pop(); out[-1] = "Sdg"
            elif a == "S" and b == "S":
                out.pop(); out[-1] = "Z"
            elif a == "Sdg" and b == "Sdg":
                out.pop(); out[-1] = "Z"
            elif (a, b) in (("S", "Z"), ("Z", "S")):
                out.pop(); out[-1] = "Sdg"
            elif (a, b) in (("Sdg", "Z"), ("Z", "Sdg")):
                out.pop(); out[-1] = "S"
            else:
                break
    return tuple(out)


class SolovayKitaev:
    """Deterministic SU(2) -> Clifford+T synthesizer using Meet-in-the-Middle + Solovay-Kitaev."""

    def __init__(self, max_t=9):
        cliff = {_quat_key(I2): (I2, ())}
        queue = [(I2, ())]
        while queue:
            U, seq = queue.pop(0)
            for g in ("H", "S"):
                U2 = SU2_GATES[g] @ U
                k = _quat_key(U2)
                if k not in cliff:
                    cliff[k] = (U2, seq + (g,))
                    queue.append((U2, seq + (g,)))

        seen = set(cliff.keys())
        elems = list(cliff.values())
        cur = []
        for U, seq in cliff.values():
            U2 = T_SU2 @ U
            k = _quat_key(U2)
            if k not in seen:
                seen.add(k)
                cur.append((U2, seq + ("T",)))
                elems.append((U2, seq + ("T",)))

        TH = T_SU2 @ H_SU2
        TSH = T_SU2 @ H_SU2 @ S_SU2
        for _ in range(2, max_t + 1):
            nxt = []
            for U, seq in cur:
                for mat, gs in ((TH, ("H", "T")), (TSH, ("S", "H", "T"))):
                    U2 = mat @ U
                    k = _quat_key(U2)
                    if k not in seen:
                        seen.add(k)
                        nxt.append((U2, seq + gs))
                        elems.append((U2, seq + gs))
            cur = nxt

        extra = []
        for U, seq in list(elems):
            for mat, gs in ((H_SU2, ("H",)), (S_SU2 @ H_SU2, ("H", "S"))):
                U2 = mat @ U
                k = _quat_key(U2)
                if k not in seen:
                    seen.add(k)
                    extra.append((U2, seq + gs))
        elems.extend(extra)

        self.elems = elems
        self.mats = np.array([U for U, _ in elems], dtype=np.complex128)
        self.mats_dag = np.conj(np.transpose(self.mats, (0, 2, 1)))
        pts = np.vstack([
            np.array([_su2_quat(U) for U, _ in elems]),
            np.array([-_su2_quat(U) for U, _ in elems]),
        ])
        self.tree = cKDTree(pts)
        self._cache = {}

    def _mitm(self, U_tgt):
        targets = self.mats_dag @ U_tgt
        quats = np.column_stack([
            targets[:, 0, 0].real, targets[:, 0, 0].imag,
            targets[:, 1, 0].real, targets[:, 1, 0].imag,
        ])
        dists, idxs = self.tree.query(quats, workers=1)
        best_i = int(np.argmin(dists))
        best_j = int(idxs[best_i]) % len(self.elems)
        U1, s1 = self.elems[best_i]
        U2, s2 = self.elems[best_j]
        return U1 @ U2, simplify_1q(s2 + s1)

    @staticmethod
    def _gc_decompose(U):
        if U[0, 0].real < 0:
            U = -U
        c = float(np.clip(U[0, 0].real, -1.0, 1.0))
        if math.acos(c) < 1e-12:
            return I2, I2
        sp = ((1.0 - c) / 2.0) ** 0.25
        cp = math.sqrt(max(0.0, 1.0 - sp * sp))
        X = np.array([[0, 1], [1, 0]], dtype=np.complex128)
        Y = np.array([[0, -1j], [1j, 0]], dtype=np.complex128)
        V0 = cp * I2 - 1j * sp * X
        W0 = cp * I2 - 1j * sp * Y
        comm0 = V0 @ W0 @ V0.conj().T @ W0.conj().T
        w1, v1 = np.linalg.eig(U)
        w2, v2 = np.linalg.eig(comm0)
        S = v1[:, np.argsort(w1.imag)] @ v2[:, np.argsort(w2.imag)].conj().T
        return S @ V0 @ S.conj().T, S @ W0 @ S.conj().T

    def _approx(self, U, depth):
        if depth == 0:
            return self._mitm(U)
        U_prev, seq_prev = self._approx(U, depth - 1)
        delta = U @ U_prev.conj().T
        if _su2_dist(delta, I2) < 1e-11:
            return U_prev, seq_prev
        V, W = self._gc_decompose(delta)
        V_hat, sv = self._approx(V, depth - 1)
        W_hat, sw = self._approx(W, depth - 1)
        inv_sv = tuple(INV_1Q[g] for g in reversed(sv))
        inv_sw = tuple(INV_1Q[g] for g in reversed(sw))
        seq = simplify_1q(seq_prev + inv_sw + inv_sv + sw + sv)
        U_out = V_hat @ W_hat @ V_hat.conj().T @ W_hat.conj().T @ U_prev
        return U_out, seq

    def synthesize_rz(self, theta: float, target_err: float, max_depth: int = 2) -> tuple[str, ...]:
        """Return Clifford+T sequence approximating Rz(theta) = diag(e^{-i theta/2}, e^{i theta/2})."""
        th = (theta + math.pi) % (2.0 * math.pi) - math.pi
        key = (round(th, 12), round(target_err, 12), max_depth)
        if key in self._cache:
            return self._cache[key]

        k_pi4 = round(th / (math.pi / 4.0))
        if abs(th - k_pi4 * (math.pi / 4.0)) <= min(target_err, 1e-12):
            exact_table = {
                0: (), 1: ("T",), 2: ("S",), 3: ("S", "T"),
                4: ("Z",), 5: ("Z", "T"), 6: ("Sdg",), 7: ("Tdg",),
            }
            seq = exact_table[k_pi4 % 8]
            self._cache[key] = seq
            return seq

        Rz = np.array([[np.exp(-0.5j * th), 0.0], [0.0, np.exp(0.5j * th)]], dtype=np.complex128)
        best_seq = ()
        for depth in range(max_depth + 1):
            U_hat, seq = self._approx(Rz, depth)
            best_seq = seq
            if _su2_dist(Rz, U_hat) <= target_err:
                break
        self._cache[key] = best_seq
        return best_seq
