# Shortcuts for contributors. Every target runs from the repository root.
#
#   make test                      the whole test suite
#   make verify ID=<id>            the verifier's receipt for submissions/<id>/
#   make format                    rewrite submission.json files in canonical form
#   make preflight AUTHOR=<login>  every pull-request check, run locally against origin/main
#   make site                      build the board into build/site

.PHONY: test verify format preflight site

PY := uv run --frozen python

test:
	uv run --frozen pytest -q

verify:
	@test -n "$(ID)" || { echo "usage: make verify ID=<submission id>"; exit 2; }
	$(PY) verify/verify.py submissions/$(ID)/

format:
	$(PY) verify/check_submissions_format.py --root . --base origin/main --fix

preflight:
	@test -n "$(AUTHOR)" || { echo "usage: make preflight AUTHOR=<your GitHub login>"; exit 2; }
	git fetch -q origin main
	@printf '%s\n' "Local preflight." > .preflight-body.md
	$(PY) verify/run_pr_checks.py --root . --base origin/main --author $(AUTHOR) --pr-number 0 \
		--repo unitaryfoundation/synthesis-challenge --body-file .preflight-body.md; \
		status=$$?; rm -f .preflight-body.md; test $$status -eq 0
	$(PY) verify/verify_changed.py --root . --base origin/main --out-dir build/receipts

site:
	$(PY) site/build.py --out build/site
