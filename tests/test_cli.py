"""The synth CLI: it writes a submission the verifier and the format check accept, and refuses bad ids."""

import json
import pathlib
import subprocess
import sys

import pytest

import baselines
import verify
from test_verifier import SMOKE

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "cli"))
import synth  # noqa: E402


@pytest.fixture
def gates(tmp_path):
    task, _ = verify.load_task(SMOKE)
    c = baselines.build_trotter_circuit(task, baselines.GridSynth(), steps=12, precision=1e-5,
                                        variant="trotter2-gridsynth", submission_id="x")
    p = tmp_path / "gates.json"
    p.write_text(json.dumps(c["gates"]))
    return p


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    (tmp_path / "submissions").mkdir()
    monkeypatch.setattr(synth, "ROOT", tmp_path)
    return tmp_path


def test_new_writes_a_valid_canonical_submission(sandbox, gates, capsys):
    rc = synth.main(["new", SMOKE, "cli-entry", "--gates", str(gates), "--author", "someone", "--method", "trial",
                     "--tag", "trotter-product", "--agent-model", "Claude Opus 5.5", "--agent-harness", "a tool"])
    assert rc == 0 and "passed" in capsys.readouterr().out
    d = sandbox / "submissions" / "cli-entry"
    env = json.loads((d / "submission.json").read_text())
    assert (d / "submission.json").read_text() == json.dumps(env, indent=1, ensure_ascii=False) + "\n"
    assert env["authors"] == ["@someone"] and env["provenance"]["agent_model"] == "Claude Opus 5.5"
    assert verify.verify_submission_dir(d)["passed"]


def test_new_rejects_bad_attribution_or_failing_circuit_without_writing(sandbox, tmp_path, gates, capsys):
    rc = synth.main(["new", SMOKE, "bad-model", "--gates", str(gates), "--author", "someone", "--method", "trial",
                     "--tag", "trotter-product", "--agent-model", "a model"])
    assert rc == 1 and "version" in capsys.readouterr().out
    assert not (sandbox / "submissions" / "bad-model").exists()

    empty = tmp_path / "empty.json"
    empty.write_text("[]")
    rc = synth.main(["new", SMOKE, "bad-circuit", "--gates", str(empty), "--author", "someone", "--method", "trial",
                     "--tag", "trotter-product"])
    assert rc == 1 and "FAILED:" in capsys.readouterr().out
    assert not (sandbox / "submissions" / "bad-circuit").exists()


def test_new_refuses_baseline_ids_existing_entries_and_bad_ids(sandbox, gates):
    base = verify.load_suite()["baselines"][0]
    for sid in (base, "Bad_Id"):
        with pytest.raises(SystemExit):
            synth.main(["new", SMOKE, sid, "--gates", str(gates), "--author", "a", "--method", "m"])
    (sandbox / "submissions" / "taken").mkdir()
    with pytest.raises(SystemExit):
        synth.main(["new", SMOKE, "taken", "--gates", str(gates), "--author", "a", "--method", "m"])


def test_preflight_refuses_uncommitted_submissions(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q", "-b", "main"], check=True)
    (tmp_path / "submissions" / "uncommitted").mkdir(parents=True)
    (tmp_path / "submissions" / "uncommitted" / "circuit.txt").write_text("x\n")
    monkeypatch.setattr(synth, "ROOT", tmp_path)
    rc = synth.main(["preflight", "--offline"])
    out = capsys.readouterr().out
    assert rc == 1 and "uncommitted or untracked" in out


def test_preflight_runs_the_checks_ci_runs():
    import run_pr_checks
    names = [n for n, _, _ in run_pr_checks.plan(type("A", (), {"root": ".", "base": "origin/main", "author": "a",
                                                                "pr_number": 0, "repo": "r", "body_file": "b"})())]
    assert {"submission scope", "submission format", "validator integrity"} <= set(names)


def test_pre_push_hook_runs_the_offline_preflight():
    hook = (ROOT / ".githooks" / "pre-push").read_text()
    assert "cli/synth.py preflight --offline" in hook
    assert subprocess.run(["sh", "-n", str(ROOT / ".githooks" / "pre-push")]).returncode == 0
