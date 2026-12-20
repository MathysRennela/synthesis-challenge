"""OpenQASM 2.0 importer for the pinned Clifford+T gate set.

Parses the Clifford+T subset of OpenQASM 2.0 into the Synthesis Challenge gate
list format (`[["H", 0], ["CNOT", 0, 1], ...]`) so circuits exported from
Qiskit, Cirq, PyZX, TKET, or custom compilers can be handed straight to
`cli/synth.py new --qasm` or `cli/synth.py import-qasm`.

Supported gates (case-insensitive):
  1-qubit: h, s, sdg, x, y, z, t, tdg
  2-qubit: cx (or cnot), cz

Any other gate (e.g. rz, rx, ry, u3, ccx, measure, reset) raises ValueError
naming the line and gate.

Qubit order: `q[i]` becomes qubit i, with several qregs numbered on in
declaration order. Tasks are big-endian: qubit 0 is the most significant bit,
and character k of a Pauli string acts on qubit k (verify/hamiltonian.py).
Qiskit labels Pauli strings the other way round (little-endian), so a circuit
built in Qiskit from a task's terms comes out qubit-reversed and fails the
error check; reverse the qubit indices, or the Pauli strings, before building.
A qreg wider than the task's target qubits counts the extra qubits as ancillas.
"""

import re

GATES_1Q = {
    "h": "H",
    "s": "S",
    "sdg": "Sdg",
    "x": "X",
    "y": "Y",
    "z": "Z",
    "t": "T",
    "tdg": "Tdg",
}
GATES_2Q = {
    "cx": "CNOT",
    "cnot": "CNOT",
    "cz": "CZ",
}
ALLOWED_NAMES = "H, S, Sdg, X, Y, Z, T, Tdg, CNOT, CZ"

_QREG_RE = re.compile(r"^qreg\s+([A-Za-z][A-Za-z0-9_]*)\s*\[\s*(\d+)\s*\]$")
_CREG_RE = re.compile(r"^creg\s+([A-Za-z][A-Za-z0-9_]*)\s*\[\s*(\d+)\s*\]$")
_INCLUDE_RE = re.compile(r'^include\s+"[^"]+"$')
_HEADER_RE = re.compile(r"^OPENQASM\s+2\.0$")
_ARG_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)(?:\s*\[\s*(\d+)\s*\])?$")
_GATE_CALL_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)(\s*\([^)]*\))?\s+(.+)$")


def _strip_comments(text: str):
    """Yield (line_no, statement) pairs from OpenQASM 2.0 text."""
    buf = []
    stmt_line = None
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        while ";" in line:
            head, line = line.split(";", 1)
            head = head.strip()
            if stmt_line is None:
                stmt_line = line_no
            if head:
                buf.append(head)
            stmt = " ".join(buf).strip()
            if stmt:
                yield stmt_line, stmt
            buf.clear()
            stmt_line = None
            line = line.strip()
        if line:
            if stmt_line is None:
                stmt_line = line_no
            buf.append(line)
    if buf:
        raise ValueError(f"line {stmt_line}: unterminated OpenQASM statement (missing ';'): {' '.join(buf)[:40]!r}")


def _resolve_arg(token: str, qregs: dict, line_no: int):
    """Resolve `q[i]` to [flat_index] or whole register `q` to [flat_indices...]."""
    m = _ARG_RE.fullmatch(token.strip())
    if not m:
        raise ValueError(f"line {line_no}: malformed qubit argument {token!r}")
    name, idx_s = m.group(1), m.group(2)
    if name not in qregs:
        raise ValueError(f"line {line_no}: unknown quantum register {name!r}")
    offset, size = qregs[name]
    if idx_s is None:
        return [offset + i for i in range(size)]
    idx = int(idx_s)
    if idx >= size:
        raise ValueError(f"line {line_no}: qubit index {name}[{idx}] out of range (size {size})")
    return [offset + idx]


def parse_qasm2(text: str):
    """Parse OpenQASM 2.0 Clifford+T circuit text.

    Returns (n_qubits, gates) where `gates` is a list of `["H", q]` and
    `["CNOT"|"CZ", a, b]` entries.
    """
    qregs = {}
    n_qubits = 0
    gates = []
    saw_header = False

    for line_no, stmt in _strip_comments(text):
        if _HEADER_RE.fullmatch(stmt):
            saw_header = True
            continue
        if stmt.startswith("OPENQASM"):
            raise ValueError(f"line {line_no}: only OpenQASM 2.0 is supported, got {stmt!r}")
        if _INCLUDE_RE.fullmatch(stmt) or _CREG_RE.fullmatch(stmt):
            continue
        if stmt.startswith("barrier ") or stmt == "barrier":
            continue
        m = _QREG_RE.fullmatch(stmt)
        if m:
            name, size = m.group(1), int(m.group(2))
            if name in qregs:
                raise ValueError(f"line {line_no}: duplicate qreg {name!r}")
            if size <= 0:
                raise ValueError(f"line {line_no}: qreg {name!r} must have positive size")
            qregs[name] = (n_qubits, size)
            n_qubits += size
            continue
        if stmt.startswith(("gate ", "opaque ", "if ", "if(", "measure ", "reset ")):
            head = stmt.split()[0]
            raise ValueError(
                f"line {line_no}: unsupported OpenQASM construct {head!r}; "
                f"only flat unitary gates over {{{ALLOWED_NAMES}}} are allowed"
            )
        gm = _GATE_CALL_RE.fullmatch(stmt)
        if not gm:
            raise ValueError(f"line {line_no}: cannot parse OpenQASM statement {stmt[:50]!r}")
        op, params, args_s = gm.group(1).lower(), gm.group(2), gm.group(3)
        if params:
            raise ValueError(
                f"line {line_no}: parameterized gate {op!r} is not in the Clifford+T gate set "
                f"({{{ALLOWED_NAMES}}}); synthesize continuous rotations to Clifford+T first"
            )
        raw_args = [a.strip() for a in args_s.split(",") if a.strip()]
        if op in GATES_1Q:
            if len(raw_args) != 1:
                raise ValueError(f"line {line_no}: 1-qubit gate {op!r} expects 1 argument, got {len(raw_args)}")
            canon = GATES_1Q[op]
            for q in _resolve_arg(raw_args[0], qregs, line_no):
                gates.append([canon, q])
        elif op in GATES_2Q:
            if len(raw_args) != 2:
                raise ValueError(f"line {line_no}: 2-qubit gate {op!r} expects 2 arguments, got {len(raw_args)}")
            canon = GATES_2Q[op]
            qs0 = _resolve_arg(raw_args[0], qregs, line_no)
            qs1 = _resolve_arg(raw_args[1], qregs, line_no)
            if len(qs0) == 1 and len(qs1) == 1:
                pairs = [(qs0[0], qs1[0])]
            elif len(qs0) == len(qs1):
                pairs = list(zip(qs0, qs1))
            elif len(qs0) == 1:
                pairs = [(qs0[0], q) for q in qs1]
            elif len(qs1) == 1:
                pairs = [(q, qs1[0]) for q in qs0]
            else:
                raise ValueError(f"line {line_no}: mismatched register sizes ({len(qs0)} vs {len(qs1)})")
            for a, b in pairs:
                if a == b:
                    raise ValueError(f"line {line_no}: two-qubit gate {op!r} targets the same qubit {a}")
                gates.append([canon, a, b])
        else:
            raise ValueError(
                f"line {line_no}: unsupported gate {op!r}; allowed Clifford+T gates are {{{ALLOWED_NAMES}}}"
            )

    if not saw_header and not qregs:
        raise ValueError("input does not look like OpenQASM 2.0 (missing 'OPENQASM 2.0;' and 'qreg')")
    if n_qubits == 0:
        raise ValueError("OpenQASM circuit declares no qreg")
    return n_qubits, gates
