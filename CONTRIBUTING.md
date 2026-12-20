# Contributing

Most contributions are submissions: see [`SUBMIT.md`](SUBMIT.md). This file covers changes to the challenge itself: the verifier, the board, the suite, the checks and the baselines.

## Trusted paths

`verify/`, `site/`, `suite/`, `schemas/`, `.github/`, `.githooks/`, `.python-version`, `pyproject.toml`, `uv.lock` and `conftest.py` decide what the board accepts and how it ranks entries.

- **Review.** A change to any of them gets a review request from the code owners (`.github/CODEOWNERS`). Reviews do not block the merge; the required `checks` and `tests` jobs do.
- **Re-pin.** The same pull request must re-pin the manifest:

  ```sh
  uv run --frozen python verify/check_validator_integrity.py --update
  ```

  The manifest diff shows exactly which trusted files changed, so a reviewer sees them at a glance, and the `checks` job fails if a trusted file drifts from its pin.
- **No mixing.** A pull request may change trusted paths or add a submission, never both.

Run the tests before opening a pull request:

```sh
uv sync --frozen --group dev
make test
```

## Adding a task

A frozen task is never edited. Replacing one means retiring its id and adding a new task. To add one:

1. **Define it in `suite/suite.json`.** Give it its track, model, qubits, whether it is controlled, its caps and its time `t`.
   - `t` must follow the spectral rule: `t = π / (λ_max − λ_min)`, rounded to two significant figures. The task id carries it (`…-t<t>-eps1e-3`).
   - A molecular Hamiltonian is generated once with `suite/generate/make_hamiltonians.py` and committed as data under `suite/hamiltonians/`.
   - A lattice model is built in `suite/generate/build_suite.py`.
2. **Rebuild the task files:** `uv run --frozen python suite/generate/build_suite.py`. The builder checks:
   - the spectral rule;
   - the `expm` against `eigh` cross-check;
   - the non-triviality floor;
   - the 12-qubit limit.

   It refuses a task that fails any of them.
3. **Calibrate the caps** with `calibration/calibrate_caps.py` on the pinned `ubuntu-24.04` runner (via the `calibrate-caps` workflow, `.github/workflows/calibrate-caps.yml`), never on a workstation. The caps must let a worst-case legal circuit verify within 30 s.
4. **Seed the baselines** before the task opens: `uv run --frozen python baselines/baselines.py --task <id> --source-revision <commit>`. Then list the new baseline ids under `baselines` in `suite/suite.json`.
5. **Bump the suite's minor version** (recording the prior version in `compatible_versions` in `suite/suite.json` so previously merged immutable entries stay valid), re-pin the manifest and run the tests.

## Regenerating the baselines

`baselines/baselines.py` tunes each variant against the verifier, with a verified error of at most 0.98 ε. It skips a variant that another variant of the same task matches or beats. `--rebuild` checks that every committed baseline still rebuilds byte for byte from its recipe; the tests run it.

Merge a pull request that changes the baselines with a merge commit, not a squash, so the commit named in each baseline's `provenance.source_revision` stays reachable from `main`.

## The board

`site/build.py` builds the board into a directory (`make site`). It re-verifies every submission and replays each task's levels in merge order, read from `main`'s first-parent history. `.github/workflows/site.yml` builds it on every push to `main` and deploys it to GitHub Pages. The built site is never committed.

## Copied files

Files copied from unitaryfoundation/qldpc-challenge start with a provenance header naming the source path, the commit and what was adapted. Keep the header accurate when you change such a file.
