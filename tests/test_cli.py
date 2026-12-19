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


def test_pre_commit_hook_syntax_and_executable():
    import os
    hook = ROOT / ".githooks" / "pre-commit"
    assert "verify/check_pre_commit.py" in hook.read_text()
    assert os.access(hook, os.X_OK)
    assert subprocess.run(["sh", "-n", str(hook)]).returncode == 0


def test_pre_commit_passes_and_fails_commits(tmp_path):
    import check_pre_commit

    def git(*a, check=True):
        return subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
            check=check, capture_output=True, text=True,
        )

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "init")
    good_circuit = verify.dumps_circuit(SMOKE, 4, [["H", 0], ["CNOT", 0, 1], ["T", 1]])
    good_env = json.dumps({"submission_id": "a", "authors": ["@alice"]}, indent=1, ensure_ascii=False) + "\n"

    # Non-submission file passes immediately.
    (tmp_path / "README.md").write_text("hi\n")
    git("add", "README.md")
    assert check_pre_commit.main(["--root", str(tmp_path)]) == 0
    git("commit", "-q", "-m", "docs")

    # Passing submission commit.
    sub = tmp_path / "submissions" / "entry-ok"
    sub.mkdir(parents=True)
    (sub / "circuit.txt").write_text(good_circuit)
    (sub / "submission.json").write_text(good_env)
    git("add", "submissions/entry-ok")
    assert check_pre_commit.main(["--root", str(tmp_path)]) == 0
    git("commit", "-q", "-m", "good sub")

    # Non-canonical submission.json fails with format pointer.
    sub2 = tmp_path / "submissions" / "entry-bad-json"
    sub2.mkdir(parents=True)
    (sub2 / "circuit.txt").write_text(good_circuit)
    (sub2 / "submission.json").write_text('{"submission_id":"x"}\n')
    git("add", "submissions/entry-bad-json")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "verify" / "check_pre_commit.py"), "--root", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1 and "python cli/synth.py format" in proc.stdout

    # Malformed circuit.txt fails.
    (sub2 / "submission.json").write_text(good_env)
    (sub2 / "circuit.txt").write_text("synthesis-circuit 2\ntask bad\nqubits 2\nBADGATE 0\n")
    git("add", "submissions/entry-bad-json")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "verify" / "check_pre_commit.py"), "--root", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1 and "circuit.txt" in proc.stdout

    # Staging two submission directories in one commit fails.
    (sub2 / "circuit.txt").write_text(good_circuit)
    sub3 = tmp_path / "submissions" / "entry-second"
    sub3.mkdir(parents=True)
    (sub3 / "circuit.txt").write_text(good_circuit)
    (sub3 / "submission.json").write_text(good_env)
    git("add", "submissions/entry-bad-json", "submissions/entry-second")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "verify" / "check_pre_commit.py"), "--root", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1 and "more than one submission directory" in proc.stdout


def test_tasks_and_frontier_commands(capsys):
    assert synth.main(["tasks", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["tasks"]) == len(verify.load_suite()["tasks"])
    smoke_row = next(r for r in data["tasks"] if r["task_id"] == SMOKE)
    assert smoke_row["entries"] >= 1 and smoke_row["best_t_count"] > 0

    assert synth.main(["frontier", SMOKE, "--json"]) == 0
    fr = json.loads(capsys.readouterr().out)
    assert fr["task_id"] == SMOKE and fr["frontier"] and "0" in fr["cells"]


def test_qasm_import_valid_and_invalid(tmp_path, capsys):
    import qasm_import

    qasm = """
    // Clifford+T Bell + phase example
    OPENQASM 2.0;
    include "qelib1.inc";
    qreg q[2];
    qreg anc[1];
    creg c[2];
    h q[0];
    cx q[0], q[1];
    t q[1];
    tdg anc[0];
    s q[0];
    sdg q[1];
    cz q[0], anc[0];
    barrier q, anc;
    x q;
    """
    n_q, gates = qasm_import.parse_qasm2(qasm)
    assert n_q == 3
    assert gates == [
        ["H", 0], ["CNOT", 0, 1], ["T", 1], ["Tdg", 2],
        ["S", 0], ["Sdg", 1], ["CZ", 0, 2], ["X", 0], ["X", 1],
    ]

    qpath = tmp_path / "circ.qasm"
    qpath.write_text(qasm)
    out_json = tmp_path / "gates.json"
    assert synth.main(["import-qasm", str(qpath), "--out", str(out_json)]) == 0
    assert json.loads(out_json.read_text()) == gates

    for bad in (
        "OPENQASM 2.0;\nqreg q[1];\nrz(0.5) q[0];\n",
        "OPENQASM 2.0;\nqreg q[2];\nmeasure q[0] -> c[0];\n",
        "OPENQASM 2.0;\nqreg q[3];\nccx q[0], q[1], q[2];\n",
        "OPENQASM 2.0;\nqreg q[2];\ncx q[0], q[0];\n",
    ):
        with pytest.raises(ValueError):
            qasm_import.parse_qasm2(bad)


def test_new_dry_run_json_training_regime_and_qasm(sandbox, tmp_path, gates, capsys):
    # --dry-run + --json + --training-regime verifies and compares without writing.
    rc = synth.main([
        "new", SMOKE, "dry-entry", "--gates", str(gates), "--author", "@alice",
        "--method", "trial", "--tag", "trotter-product",
        "--training-regime", "general", "--dry-run", "--json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passed"] is True and out["written"] is False and out["dry_run"] is True
    assert out["frontier"]["board_advancing"] is True
    assert not (sandbox / "submissions" / "dry-entry").exists()

    # Write via --qasm with --training-regime.
    gate_list = json.loads(gates.read_text())
    qasm_lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[4];"]
    op_map = {"H": "h", "S": "s", "Sdg": "sdg", "X": "x", "Y": "y", "Z": "z",
              "T": "t", "Tdg": "tdg", "CNOT": "cx", "CZ": "cz"}
    for g in gate_list:
        if len(g) == 2:
            qasm_lines.append(f"{op_map[g[0]]} q[{g[1]}];")
        else:
            qasm_lines.append(f"{op_map[g[0]]} q[{g[1]}], q[{g[2]}];")
    qasm_file = tmp_path / "smoke.qasm"
    qasm_file.write_text("\n".join(qasm_lines) + "\n")

    rc = synth.main([
        "new", SMOKE, "qasm-entry", "--qasm", str(qasm_file), "--author", "@alice",
        "--method", "from qasm", "--tag", "trotter-product",
        "--training-regime", "instance_specific",
    ])
    assert rc == 0
    text = capsys.readouterr().out
    assert "passed:" in text and "frontier:" in text
    env = json.loads((sandbox / "submissions" / "qasm-entry" / "submission.json").read_text())
    assert env["training_regime"] == "instance_specific"

    # Second identical entry sees co-record dominance feedback.
    rc = synth.main([
        "new", SMOKE, "qasm-tie", "--qasm", str(qasm_file), "--author", "@alice",
        "--method", "tie", "--tag", "trotter-product", "--dry-run", "--json",
    ])
    assert rc == 0
    tie_out = json.loads(capsys.readouterr().out)
    assert tie_out["frontier"]["status"] == "co_record"
    assert "qasm-entry" in tie_out["frontier"]["ties"]


def test_starter_example_trotter_runs_end_to_end(tmp_path):
    out_gates = tmp_path / "h2_gates.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "starter" / "example_trotter.py"),
         "--steps", "12", "--precision", "1e-5", "--out", str(out_gates)],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Passed:    yes" in proc.stdout and "Frontier:" in proc.stdout
    assert out_gates.is_file() and len(json.loads(out_gates.read_text())) > 0

