"""Sweep submissions/ for stray files: every entry is a directory holding exactly circuit.txt and submission.json.

    python3 verify/check_submission_tree.py [--root .]

The pull-request scope check already enforces this for each new entry; this
sweep runs on main, so a direct push or a bad merge is caught as well.
Exit 0 if the tree is clean, 1 otherwise. Standard library only.
"""

import argparse
import hashlib
import pathlib
import re
import sys

ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
FILES = {"circuit.txt", "submission.json"}


def problems(root: pathlib.Path):
    sub = root / "submissions"
    out = []
    if not sub.is_dir():
        return ["submissions/ is missing"]
    seen_circuits = {}
    for p in sorted(sub.iterdir()):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            out.append(f"{rel}: a symlink")
        elif not p.is_dir():
            out.append(f"{rel}: a file directly under submissions/")
        elif not ID_RE.fullmatch(p.name):
            out.append(f"{rel}: not a valid submission id")
        else:
            children = sorted(p.iterdir())
            names = {q.name for q in children}
            if names != FILES:
                extra, missing = sorted(names - FILES), sorted(FILES - names)
                out.append(f"{rel}: " + "; ".join(x for x in (f"unexpected {extra}" if extra else "",
                                                              f"missing {missing}" if missing else "") if x))
            for q in children:
                qrel = q.relative_to(root).as_posix()
                if q.is_symlink():
                    out.append(f"{qrel}: a symlink")
                elif not q.is_file():
                    out.append(f"{qrel}: not a regular file")
            circuit = p / "circuit.txt"
            if circuit.is_file() and not circuit.is_symlink():
                fp = hashlib.sha256(circuit.read_bytes()).hexdigest()
                crel = circuit.relative_to(root).as_posix()
                if fp in seen_circuits:
                    out.append(f"{crel}: byte-identical duplicate of {seen_circuits[fp]} (same SHA-256)")
                else:
                    seen_circuits[fp] = crel
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    found = problems(pathlib.Path(args.root))
    for f in found:
        print(f"::error::{f}")
    print("submission tree ok" if not found else f"{len(found)} problem(s) in submissions/")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
