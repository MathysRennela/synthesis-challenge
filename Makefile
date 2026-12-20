# Shortcuts for contributors. Every target runs from the repository root.
#
#   make test                                the whole test suite
#   make verify ID=<id>                      the verifier's receipt for submissions/<id>/
#   make format [BASE=<ref>]                 rewrite submission.json files in canonical form
#   make preflight AUTHOR=<login> [BASE=...] every pull-request check, run locally against the upstream base
#   make hooks                               install the pre-commit and pre-push git hooks
#   make site                                build the board into build/site

.PHONY: test verify format preflight hooks site

PY := uv run --frozen python

test:
	uv run --frozen pytest -q

verify:
	@test -n "$(ID)" || { echo "usage: make verify ID=<submission id>"; exit 2; }
	$(PY) cli/synth.py verify $(ID)

format:
	$(PY) cli/synth.py format $(if $(BASE),--base $(BASE),)

preflight:
	@test -n "$(AUTHOR)" || { echo "usage: make preflight AUTHOR=<your GitHub login>"; exit 2; }
	@base="$(BASE)"; \
	if [ -z "$$base" ]; then \
		remote=$$($(PY) -c "import sys; sys.path.insert(0, 'cli'); import synth; print(synth.default_upstream_remote())"); \
		git fetch -q "$$remote" main; \
		base="$$remote/main"; \
	else \
		case "$$base" in */*) r="$${base%%/*}"; b="$${base#*/}"; git remote get-url "$$r" >/dev/null 2>&1 && git fetch -q "$$r" "$$b" || true ;; esac; \
	fi; \
	$(PY) cli/synth.py preflight --author $(AUTHOR) --base "$$base"

hooks:
	$(PY) cli/synth.py hooks

site:
	$(PY) site/build.py --out build/site
