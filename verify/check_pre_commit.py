"""Fast, offline pre-commit check for staged submission files.

Runs in well under a second under plain python3 (stdlib only, no numpy/scipy,
no network) on every commit when `.githooks/` is installed via
`python cli/synth.py hooks`.

For staged files under `submissions/`, checks:
  1. Only one `submissions/<id>/` directory is touched and paths are well-placed
     (`submissions/<id>/{circuit.txt,submission.json}`).
  2. Staged `submission.json` is valid UTF-8 and in canonical JSON format, with
     a pointer to `python cli/synth.py format`.
  3. Staged `circuit.txt` satisfies the strict canonical `synthesis-circuit 2`
     grammar.

  4. No staged change deletes or edits a file that already exists on the base
     branch (`origin/main` by default): entries are never edited.

Commits that stage nothing under `submissions/` pass immediately, and so do
merge commits (a merge of main brings in other entries by design).
"""

import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import check_submission_scope as scope  # noqa: E402
import check_submissions_format as fmt  # noqa: E402

# Kept in sync with verify/verify.py so this hook stays stdlib-only and fast.
CIRCUIT_MAGIC = "synthesis-circuit 2"
MAX_CIRCUIT_BYTES = 8 * 1024 * 1024
MAX_PARSED_GATES = 1_000_000
TASK_ID_RE = re.compile(r"[a-z0-9][a-z0-9.-]{0,199}")
_INDEX = r"(0|[1-9][0-9]{0,2})"
QUBITS_RE = re.compile(r"qubits " + _INDEX)
RUN_RE = re.compile(_INDEX + r" ([HSsXYZTt]+)")
GATE_2Q_RE = re.compile(r"(CNOT|CZ) " + _INDEX + " " + _INDEX)
GATE_LETTER = {"H": "H", "S": "S", "Sdg": "s", "X": "X", "Y": "Y", "Z": "Z", "T": "T", "Tdg": "t"}
LETTER_GATE = {v: k for k, v in GATE_LETTER.items()}


def _git(root, *args, binary=False):
    return subprocess.run(
        ["git", "-C", root, *args],
        check=True,
        capture_output=True,
        text=not binary,
    ).stdout


def staged_submission_files(root):
    """Return (all_staged_subs, present_staged_subs) under submissions/, or None on git error."""
    try:
        all_out = _git(root, "diff", "--cached", "-z", "--name-only", "--no-renames", "--", "submissions/")
        live_out = _git(
            root, "diff", "--cached", "-z", "--name-only", "--no-renames", "--diff-filter=ACMRTUX", "--", "submissions/"
        )
    except Exception as e:
        print(f"pre-commit: could not inspect git index: {e}; failing closed")
        return None
    all_subs = [p for p in all_out.split("\0") if p]
    live_subs = [p for p in live_out.split("\0") if p]
    return all_subs, live_subs


def in_merge(root):
    """True while a merge is being concluded: its commit legitimately brings in other entries."""
    try:
        _git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD")
        return True
    except Exception:
        return False


def on_base(root, base, rel):
    """True if `rel` exists on `base`; False if not, or if `base` is unknown (no remote fetched yet)."""
    try:
        _git(root, "cat-file", "-e", f"{base}:{rel}")
        return True
    except Exception:
        return False


def staged_blob(root, rel):
    """Return staged bytes for `rel`, or None on git error."""
    try:
        return _git(root, "show", f":{rel}", binary=True)
    except Exception as e:
        print(f"pre-commit: could not read staged {rel}: {e}")
        return None


def _dumps_canonical(task_id, n_qubits, gates):
    pending = {}
    out = []
    for g in gates:
        if len(g) == 2:
            pending.setdefault(g[1], []).append(g[0])
            continue
        name, a, b = g
        if name == "CZ" and a > b:
            a, b = b, a
        for q in (a, b):
            if pending.get(q):
                out.append(f"{q} {''.join(pending.pop(q))}")
        out.append(f"{name} {a} {b}")
    for q in sorted(pending):
        if pending[q]:
            out.append(f"{q} {''.join(pending[q])}")
    body = "".join(line + "\n" for line in out)
    return f"{CIRCUIT_MAGIC}\ntask {task_id}\nqubits {n_qubits}\n{body}"


def check_circuit_bytes(raw: bytes):
    """Return None if `raw` is a canonical synthesis-circuit 2 file, else a reason string."""
    if len(raw) > MAX_CIRCUIT_BYTES:
        return f"circuit.txt is {len(raw)} bytes, over the {MAX_CIRCUIT_BYTES}-byte cap"
    if not raw.isascii():
        return "circuit.txt must be ASCII"
    if b"\r" in raw:
        return "circuit.txt must use LF line endings"
    if not raw.endswith(b"\n"):
        return "circuit.txt must end with a newline"
    text = raw.decode("ascii")
    lines = text[:-1].split("\n")
    if len(lines) < 3:
        return "circuit.txt needs the three header lines"
    if lines[0] != CIRCUIT_MAGIC:
        return f"line 1: expected {CIRCUIT_MAGIC!r}"
    task_id = lines[1][5:] if lines[1].startswith("task ") else ""
    if not lines[1].startswith("task ") or not TASK_ID_RE.fullmatch(task_id):
        return "line 2: expected 'task <task id>'"
    m = QUBITS_RE.fullmatch(lines[2])
    if not m:
        return "line 3: expected 'qubits <count>'"
    n_qubits = int(m.group(1))
    gates = []
    for i, line in enumerate(lines[3:], start=4):
        g = RUN_RE.fullmatch(line)
        if g:
            q = int(g.group(1))
            if q >= n_qubits:
                return f"line {i}: qubit {q} is not below the qubit count {n_qubits}"
            letters = g.group(2)
            if len(gates) + len(letters) > MAX_PARSED_GATES:
                return f"line {i}: more than {MAX_PARSED_GATES} gates"
            gates.extend((c, q) for c in letters)
            continue
        g = GATE_2Q_RE.fullmatch(line)
        if g:
            a, b = int(g.group(2)), int(g.group(3))
            if a >= n_qubits or b >= n_qubits or a == b:
                return f"line {i}: invalid two-qubit targets ({a}, {b})"
            if len(gates) + 1 > MAX_PARSED_GATES:
                return f"line {i}: more than {MAX_PARSED_GATES} gates"
            gates.append((g.group(1), a, b))
            continue
        return f"line {i}: neither a run of pinned single-qubit gates nor a two-qubit gate: {line[:40]!r}"
    canonical = _dumps_canonical(task_id, n_qubits, gates)
    if canonical != text:
        want = canonical.split("\n")
        i = next(k for k, (x, y) in enumerate(zip(lines + [""], want)) if x != y) + 1
        return f"line {i}: not in canonical form; expected {want[i - 1][:40]!r}"
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fast pre-commit check for staged submission files.")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--base", default="origin/main", help="branch whose existing entries may not be edited")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    if in_merge(root):
        print("pre-commit: merge in progress; skipping the submission check")
        return 0

    staged = staged_submission_files(root)
    if staged is None:
        return 1
    all_subs, live_subs = staged
    if not all_subs:
        return 0

    problems = []
    bad = scope.misplaced(all_subs)
    if bad:
        for p in bad:
            problems.append(f"{p}: must be submissions/<id>/submission.json or submissions/<id>/circuit.txt "
                            "with lowercase [a-z0-9-] id")

    ids = sorted({scope.submission_id(p) for p in all_subs if scope.submission_id(p)})
    if len(ids) > 1:
        problems.append("commit touches more than one submission directory: "
                        + ", ".join(f"submissions/{i}/" for i in ids)
                        + " (submit one per PR)")

    for rel in all_subs:
        if on_base(root, args.base, rel):
            problems.append(f"{rel}: already exists on {args.base}; entries are never edited or deleted, "
                            "add a new submissions/<id>/ instead")

    for rel in live_subs:
        name = os.path.basename(rel)
        if name not in (scope.ENVELOPE_FILE, scope.CIRCUIT_FILE):
            continue
        raw = staged_blob(root, rel)
        if raw is None:
            problems.append(f"{rel}: could not read staged contents")
            continue
        if name == scope.ENVELOPE_FILE:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as e:
                problems.append(f"{rel}: not valid UTF-8 ({e})")
                continue
            why = fmt.check_text(text)
            if why:
                problems.append(f"{rel}: {why} — run `python cli/synth.py format` and re-stage")
        elif name == scope.CIRCUIT_FILE:
            why = check_circuit_bytes(raw)
            if why:
                problems.append(f"{rel}: {why}")

    if problems:
        print("pre-commit check failed for staged submission files:")
        for msg in problems:
            print(f"  - {msg}")
        print("Fix and re-stage, or skip once with `git commit --no-verify`.")
        return 1
    print(f"pre-commit ok ({len(live_subs)} staged submission file(s) in submissions/{ids[0]}/)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
