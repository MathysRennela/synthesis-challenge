# Provenance: copied from unitaryfoundation/qldpc-challenge
#   path: verify/check_codes_format.py
#   commit: 738f95693dc8998f7218c45760931ae613e00c85
#   adapted: codes/*.json compact-row form replaced by the exact submission.json form; slug check dropped; circuit.txt line-ending check added
"""Check that submission files under submissions/ use canonical formatting.

The canonical envelope form emitted by ``canonical()``, ``--fix``, and
baselines/baselines.py is ``json.dumps(doc, indent=1, ensure_ascii=False)``
followed by one newline, exactly. A one-line or re-indented envelope still
parses and verifies, but every later revision of it then diffs as one changed
line and cannot be reviewed.

A circuit.txt needs no reformatting check: the verifier's grammar admits one
spelling per circuit. This check only confirms it uses LF line endings and
ends with a newline, so the failure is named before the verifier runs.
``--fix`` never rewrites a circuit, since that would change the SHA-256 the
envelope records.

Only files CHANGED or ADDED by the PR are checked; entries already on the
board are left alone. ``--fix`` rewrites envelopes in place.

    python3 verify/check_submissions_format.py                          # changed vs origin/main
    python3 verify/check_submissions_format.py --files submissions/<id>/submission.json
    python3 verify/check_submissions_format.py --fix --files submissions/<id>/submission.json

Exit status is 0 when every file is canonical (or was rewritten), 1 otherwise,
including when the diff could not be computed (fail closed).
"""

import argparse
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ENVELOPE_FILE = "submission.json"
CIRCUIT_FILE = "circuit.txt"
_SUBMISSION_FILE = re.compile(r"submissions/[^/]+/(submission\.json|circuit\.txt)")


def canonical(doc):
    """Return the canonical envelope form: indent 1, UTF-8 kept as is, one trailing newline."""
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def changed_submissions(base, root):
    """submissions/<id>/{submission.json,circuit.txt} added, modified, or renamed since ``base``; None if git failed."""
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--diff-filter=AMR", f"{base}...HEAD", "--", "submissions"],
            cwd=root,
            text=True,
        )
    except Exception as e:
        print(f"could not diff vs {base}: {e}; failing closed")
        return None
    return [f for f in out.split("\0") if _SUBMISSION_FILE.fullmatch(f)]


def check_text(text):
    """None when ``text`` is the canonical envelope form, else a short reason."""
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as e:
        return f"not valid JSON ({e})"
    if text == canonical(doc):
        return None
    if "\r" in text:
        return "CRLF line endings"
    if text == canonical(doc)[:-1]:
        return "no trailing newline"
    body = text.rstrip("\n")
    if "\n" not in body.strip():
        return "written on one line"
    m = re.match(r"[\[{]\n( +)", body)
    if m and len(m.group(1)) != 1:
        return f"indent {len(m.group(1))}"
    if text == json.dumps(doc, indent=1) + "\n":
        return "non-ASCII characters escaped; write them as UTF-8"
    return "whitespace differs from canonical json.dumps(doc, indent=1, ensure_ascii=False)"


def check_circuit_bytes(data):
    """None when a circuit uses LF line endings and ends with a newline, else a short reason."""
    if b"\r" in data:
        return "CRLF or CR line endings; circuit.txt must use LF"
    if not data.endswith(b"\n"):
        return "no trailing newline; circuit.txt must end with a newline"
    return None


def check_file(path):
    if os.path.basename(path) == CIRCUIT_FILE:
        with open(path, "rb") as f:
            return check_circuit_bytes(f.read())
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return check_text(f.read())
    except UnicodeDecodeError as e:
        return f"not valid UTF-8 ({e})"


def fix_file(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(canonical(doc))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--files", nargs="*", help="files to check (relative to --root) instead of the diff")
    ap.add_argument("--fix", action="store_true", help="rewrite the envelopes in canonical form")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    files = args.files
    if files is None:
        files = changed_submissions(args.base, root)
        if files is None:
            return 1

    bad = []
    for rel in files:
        path = rel if os.path.isabs(rel) else os.path.join(root, rel)
        if not os.path.exists(path):
            continue
        is_circuit = os.path.basename(path) == CIRCUIT_FILE
        if args.fix and not is_circuit:
            try:
                fix_file(path)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                bad.append((rel, f"not valid JSON ({e})"))
                continue
            print(f"rewrote {rel}")
            continue
        why = check_file(path)
        if why:
            bad.append((rel, why))

    if not bad:
        print(f"submissions format ok ({len(files)} file(s) checked)")
        return 0
    print(
        "Submissions format check failed: a submission.json must be exactly "
        "json.dumps(doc, indent=1, ensure_ascii=False) plus one newline "
        "(verify/check_submissions_format.canonical), and a circuit.txt must use LF "
        "line endings and end with a newline.\n"
    )
    for rel, why in bad:
        print(f"  {rel}: {why}")
    fixable = [rel for rel, why in bad if os.path.basename(rel) != CIRCUIT_FILE and not why.startswith("not valid")]
    if fixable:
        print(
            "\nFix the formatting in place with\n\n  python3 verify/check_submissions_format.py --fix --files "
            + " ".join(fixable)
        )
    if any(os.path.basename(rel) == CIRCUIT_FILE for rel, _ in bad):
        print("\nA circuit.txt is fixed by regenerating it; --fix does not rewrite a circuit,")
        print("since its SHA-256 is recorded in submission.json.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
