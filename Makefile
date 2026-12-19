# Shortcuts for contributors. Every target runs from the repository root.
#
#   make test                      the whole test suite
#   make verify ID=<id>            the verifier's receipt for submissions/<id>/
#   make format                    rewrite submission.json files in canonical form
#   make preflight AUTHOR=<login>  every pull-request check, run locally against origin/main
#   make hooks                     run the offline preflight before every git push
#   make site                      build the board into build/site

.PHONY: test verify format preflight hooks site

PY := uv run --frozen python

test:
	uv run --frozen pytest -q

verify:
	@test -n "$(ID)" || { echo "usage: make verify ID=<submission id>"; exit 2; }
	$(PY) cli/synth.py verify $(ID)

format:
	$(PY) cli/synth.py format

preflight:
	@test -n "$(AUTHOR)" || { echo "usage: make preflight AUTHOR=<your GitHub login>"; exit 2; }
	git fetch -q origin main
	$(PY) cli/synth.py preflight --author $(AUTHOR)

hooks:
	$(PY) cli/synth.py hooks

site:
	$(PY) site/build.py --out build/site
