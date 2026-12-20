# Submitting a circuit

A submission is one pull request that adds one directory, `submissions/<id>/`, holding exactly two files: `circuit.txt` and `submission.json`. CI verifies it with the trusted verifier from `main`. Once it merges, the board rebuilds and ranks it.

## 1. Pick a task

The tasks are listed in the [README](README.md#tasks) and on the board, and pinned in [`suite/tasks/`](suite/tasks/). Each task file gives:
- the Hamiltonian, as Pauli terms;
- the evolution time `t` and ε;
- whether the target is controlled (qubit 0 is then the control);
- the caps on ancillas, gates and dense ops.

Your circuit implements e^{−iHt}, or its controlled version, within ε = 10⁻³ in the phase-invariant clean-ancilla spectral norm.

## 2. Write `circuit.txt`

```text
synthesis-circuit 2
task <task id>
qubits <total qubits, ancillas included>
<run lines and two-qubit lines>
```

The format is strict, and each circuit has exactly one valid text. See [the README](README.md#a-submission) for the grammar and [`starter/`](starter/) for an end-to-end example. The easiest way is the `synth` CLI, which accepts either a JSON gate list (`--gates`) or an OpenQASM 2.0 Clifford+T file (`--qasm`), writes both files, verifies them, and reports whether your circuit advances the Pareto frontier of your local checkout, so pull main first (pass `--dry-run` to test without writing, or `--training-regime general|instance_specific` to record the compiler regime):

```sh
uv run --frozen python cli/synth.py tasks
uv run --frozen python cli/synth.py frontier <task id>
uv run --frozen python cli/synth.py new <task id> <id> --gates gates.json --author @you --method "what you did" --tag trotter-product
```

To convert an OpenQASM 2.0 file to a JSON gate list directly, run `python cli/synth.py import-qasm circuit.qasm --out gates.json`.

Or build a gate list and let the verifier write the file:

```python
import sys; sys.path.insert(0, "verify")
import verify
text = verify.dumps_circuit(task_id, n_qubits, gates)  # gates: [["H", 0], ["CNOT", 0, 1], ...]
```

Gates are H, S, Sdg, X, Y, Z, T, Tdg, CNOT and CZ. Qubits 0 to `target_qubits − 1` are the target; any qubit above that is an ancilla, which starts in |0⟩ and must end in |0⟩.

## 3. Write `submission.json`

```json
{
 "schema_version": "0.1.0",
 "challenge_id": "ft.block-synthesis",
 "challenge_version": "<suite version from suite/suite.json>",
 "track_id": "<the task's track>",
 "task_ids": [
  "<task id>@<suite version>"
 ],
 "submission_id": "<id, the directory name>",
 "authors": [
  "@your-github-handle"
 ],
 "method": {
  "name": "<what you did, in a few words>",
  "tags": [
   "<method tag>"
  ]
 },
 "artifact": {
  "kind": "synthesis-circuit",
  "path": "circuit.txt",
  "sha256": "<SHA-256 of circuit.txt>"
 },
 "provenance": {
  "source_repository": "<where your code lives>",
  "source_revision": "<its commit>"
 }
}
```

- `<id>` is 1 to 128 characters of lowercase `[a-z0-9-]`, starting with a letter or digit.
- `method.tags` must come from `method_tags` in `suite/suite.json`, the pinned list of method filters; `other` covers anything it lacks.
- `authors` must include the GitHub account that opens the pull request. A maintainer filing on someone's behalf adds themselves as a co-author.
- Only the baselines listed in `suite/suite.json` may set `"baseline": true`.
- The file must be written exactly as `json.dumps(doc, indent=1, ensure_ascii=False)` writes it, plus a final newline; `python verify/check_submissions_format.py --fix` rewrites it that way.
- If an AI model or tool helped, name it in `provenance.agent_model` and `provenance.agent_harness`, not in `authors`.
- Optionally declare `"training_regime": "general"` or `"instance_specific"` to distinguish general scalable compilers from task-specific numerical search; the board shows it as self-reported and includes it in `leaderboard.json`.
- The method, any self-reported numbers and the provenance are shown on the board as declared by you. Everything ranked is recomputed by the verifier.

## 4. Check it locally

```sh
uv sync --frozen --group dev
uv run --frozen python verify/verify.py submissions/<id>/
```

The receipt states whether the circuit passes, its resources (T-count, T-depth, ancillas and more) and its error.

Then commit `submissions/<id>/` on a branch and run every pull-request check locally as the GitHub login that will open the pull request (the duplicate check needs `gh` signed in; `preflight` diffs committed changes against the upstream base and refuses uncommitted files under `submissions/`):

```sh
git add submissions/<id>/
git commit -m "Submit <id>"
make preflight AUTHOR=<your-github-login>
```

If you cloned from a fork (`origin` points to your fork), add this repository as `upstream` once so `make preflight`, `cli/synth.py format`, and the pre-push hook automatically fetch and diff against `upstream/main` instead of a stale fork `main`:

```sh
git remote add upstream https://github.com/unitaryfoundation/synthesis-challenge.git
make preflight AUTHOR=<your-github-login>
```

Pass `BASE=<ref>` (or `--base <ref>` on `cli/synth.py preflight` / `format`) to override the detected base ref.

## 5. Open the pull request

The pull request checks refuse a PR that:
- adds more than one submission, or changes any file outside its own `submissions/<id>/` (plus optional `notes/<id>.md`);
- changes an existing submission (entries are immutable once merged, so a correction is a new id);
- repeats a circuit already on the board or in an earlier open PR;
- adds binary or oversized files, or doesn't list its opener among the authors.

## Write-ups and fieldnotes (optional)

- **Entry write-up (`notes/<id>.md`):** a short UTF-8 Markdown note (up to 32 KiB) explaining how `<id>` was synthesized, rendered on the entry's page. Add it alongside `submissions/<id>/` or in a follow-up PR opened by one of `<id>`'s authors.
- **Fieldnotes (`fieldnotes/YYYY-MM-DD-<slug>.md`):** dated Markdown notes (up to 32 KiB) on failed, abandoned, or exploratory synthesis attempts, rendered on the board's Fieldnotes page. Start with YAML frontmatter crediting your GitHub handle (`title`, `date`, `author: "@your-handle"`, `task`; one lowercase `key: value` per line, each key once), and note the method/settings tried, the error and cost reached, why it was abandoned, and what would make a retry worthwhile.
- Only the authors of an entry may later change or remove its `notes/<id>.md`, and only a fieldnote's author may change or remove that fieldnote (its `author:` line never changes).
- Both `notes/` and `fieldnotes/` are checked by `verify/check_prose.py`: cite only paths that exist in the repository (or pin an external repository), leave no placeholder comments or checklist scaffolding, and never cite gitignored outputs.

## How it is ranked

The rules are on the board's Rules page and in the [README](README.md#what-counts):
- **Record:** your entry is on its task's Pareto frontier of T-count, T-depth and ancillas.
- **Board-advancing:** it moved that frontier when it merged.
- **Significant record:** it cleared the 5% bar against a frontier point that uses no more ancillas than it does.

**T-depth** is counted on the raw circuit in submitted gate order (no commutation or simplification): each qubit carries a counter starting at 0, `T` and `Tdg` increment it by 1, single-qubit Cliffords leave it unchanged, and every `CNOT`/`CZ` sets both qubits' counters to their maximum. T-depth is the largest final counter.

Entries are judged in merge order, against the baselines and the significant records merged before them.

While the suite is a draft, results are labelled draft and can change.
