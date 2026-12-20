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

    # A byte-identical second entry is flagged as a duplicate, not a co-record.
    rc = synth.main([
        "new", SMOKE, "qasm-tie", "--qasm", str(qasm_file), "--author", "@alice",
        "--method", "tie", "--tag", "trotter-product", "--dry-run", "--json",
    ])
    assert rc == 0
    tie_out = json.loads(capsys.readouterr().out)
    assert tie_out["frontier"]["status"] == "duplicate"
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



def _git_in(root):
    def git(*a):
        return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org", *a],
                              check=True, capture_output=True, text=True)
    return git


def test_frontier_counts_only_committed_entries_that_pass_structural_checks(tmp_path, gates, monkeypatch):
    import shutil
    monkeypatch.setattr(synth, "ROOT", tmp_path)
    (tmp_path / "submissions").mkdir()
    git = _git_in(tmp_path)
    git("init", "-q", "-b", "main")
    assert synth.main(["new", SMOKE, "real-entry", "--gates", str(gates), "--author", "a", "--method", "m"]) == 0
    git("add", "-A")
    git("commit", "-q", "-m", "real")
    # A gate-free circuit with a bogus envelope, committed, and a valid-looking copy left untracked.
    bogus = tmp_path / "submissions" / "bogus"
    bogus.mkdir()
    (bogus / "circuit.txt").write_text(verify.dumps_circuit(SMOKE, 4, []))
    (bogus / "submission.json").write_text("{}\n")
    git("add", "-A")
    git("commit", "-q", "-m", "bogus")
    shutil.copytree(tmp_path / "submissions" / "real-entry", tmp_path / "submissions" / "untracked-copy")
    ids = [e["submission_id"] for e in synth._scan_task_entries(tmp_path, SMOKE)[SMOKE]]
    assert ids == ["real-entry"]


def test_new_flags_duplicates_and_dry_run_refuses_existing_ids(sandbox, gates, capsys):
    assert synth.main(["new", SMOKE, "first", "--gates", str(gates), "--author", "a", "--method", "m"]) == 0
    capsys.readouterr()
    rc = synth.main(["new", SMOKE, "second", "--gates", str(gates), "--author", "a", "--method", "m",
                     "--dry-run", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["frontier"]["status"] == "duplicate" and out["frontier"]["ties"] == ["first"]
    assert "authoritative" in out["frontier"]["note"]
    with pytest.raises(SystemExit):
        synth.main(["new", SMOKE, "first", "--gates", str(gates), "--author", "a", "--method", "m", "--dry-run"])


def test_new_reports_unreadable_input_without_a_traceback(sandbox, tmp_path):
    with pytest.raises(SystemExit) as e:
        synth.main(["new", SMOKE, "x", "--qasm", str(tmp_path / "missing.qasm"), "--author", "a", "--method", "m"])
    assert "cannot read" in str(e.value)


def test_pre_commit_refuses_edits_and_deletions_of_base_entries_but_not_merges(tmp_path):
    import check_pre_commit
    git = _git_in(tmp_path)
    git("init", "-q", "-b", "main")
    sub = tmp_path / "submissions" / "on-main"
    sub.mkdir(parents=True)
    circuit = verify.dumps_circuit(SMOKE, 4, [["H", 0], ["CNOT", 0, 1], ["T", 1]])
    env = json.dumps({"submission_id": "on-main"}, indent=1) + "\n"
    (sub / "circuit.txt").write_text(circuit)
    (sub / "submission.json").write_text(env)
    git("add", "-A")
    git("commit", "-q", "-m", "entry")
    args = ["--root", str(tmp_path), "--base", "main"]

    git("rm", "-q", "submissions/on-main/circuit.txt")
    assert check_pre_commit.main(args) == 1
    git("reset", "-q", "--hard")

    (sub / "circuit.txt").write_text(verify.dumps_circuit(SMOKE, 4, [["T", 1]]))
    git("add", "-A")
    assert check_pre_commit.main(args) == 1
    git("reset", "-q", "--hard")

    # A merge that brings in other entries is not this hook's business.
    git("checkout", "-q", "-b", "mine")
    mine = tmp_path / "submissions" / "mine"
    mine.mkdir()
    (mine / "circuit.txt").write_text(circuit)
    (mine / "submission.json").write_text(env)
    git("add", "-A")
    git("commit", "-q", "-m", "mine")
    git("checkout", "-q", "main")
    other = tmp_path / "submissions" / "other"
    other.mkdir()
    (other / "circuit.txt").write_text(circuit)
    (other / "submission.json").write_text(env)
    git("add", "-A")
    git("commit", "-q", "-m", "other")
    git("checkout", "-q", "mine")
    git("merge", "-q", "--no-commit", "--no-ff", "main")
    assert check_pre_commit.main(["--root", str(tmp_path), "--base", "origin/main"]) == 0


def test_pre_commit_grammar_agrees_with_the_verifier_on_baselines_and_mutations():
    import check_pre_commit
    for sid in verify.load_suite()["baselines"]:
        raw = (ROOT / "submissions" / sid / "circuit.txt").read_bytes()
        assert check_pre_commit.check_circuit_bytes(raw) is None, sid
        lines = raw.split(b"\n")
        mutations = [raw + b"\n", raw.rstrip(b"\n"), raw.replace(b"\n", b"\r\n", 1),
                     b"\n".join(lines[:2] + [b"qubits 01"] + lines[3:]),
                     b"\n".join(lines[:3] + [b"0 HH", b"0 H"] + lines[3:])]
        for m in mutations:
            try:
                verify.parse_circuit_text(m)
                ok = True
            except ValueError:
                ok = False
            assert (check_pre_commit.check_circuit_bytes(m) is None) == ok, (sid, m[:60])


def test_default_upstream_remote_and_base_ref_layouts(tmp_path):
    # Direct clone: origin points to the challenge repo (HTTPS or SSH).
    direct = tmp_path / "direct"
    direct.mkdir()
    git_d = _git_in(direct)
    git_d("init", "-q", "-b", "main")
    git_d("remote", "add", "origin", "https://github.com/unitaryfoundation/synthesis-challenge.git")
    assert synth.default_upstream_remote(direct) == "origin"
    assert synth.default_base_ref(direct) == "origin/main"

    # Fork clone: origin points to contributor fork, upstream points to challenge repo.
    fork = tmp_path / "fork"
    fork.mkdir()
    git_f = _git_in(fork)
    git_f("init", "-q", "-b", "main")
    git_f("remote", "add", "origin", "git@github.com:alice/synthesis-challenge.git")
    assert synth.default_upstream_remote(fork) == "origin"  # fallback when no upstream remote exists
    git_f("remote", "add", "upstream", "git@github.com:unitaryfoundation/synthesis-challenge.git")
    assert synth.default_upstream_remote(fork) == "upstream"
    assert synth.default_base_ref(fork) == "upstream/main"

    # Custom remote name pointing to the challenge repo.
    custom = tmp_path / "custom"
    custom.mkdir()
    git_c = _git_in(custom)
    git_c("init", "-q", "-b", "main")
    git_c("remote", "add", "origin", "https://github.com/alice/synthesis-challenge")
    git_c("remote", "add", "uf", "https://github.com/unitaryfoundation/synthesis-challenge")
    assert synth.default_upstream_remote(custom) == "uf"
    assert synth.default_base_ref(custom) == "uf/main"


def test_format_and_preflight_use_detected_base_and_honor_override(tmp_path, monkeypatch):
    git = _git_in(tmp_path)
    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", "https://github.com/alice/synthesis-challenge.git")
    git("remote", "add", "upstream", "https://github.com/unitaryfoundation/synthesis-challenge.git")
    monkeypatch.setattr(synth, "ROOT", tmp_path)

    seen_cmds = []

    class _FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, *a, **kw):
        if cmd[:2] == ["git", "-C"]:
            return orig_run(cmd, *a, **kw)
        seen_cmds.append(cmd)
        return _FakeProc()

    orig_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert synth.main(["format"]) == 0
    assert "--base" in seen_cmds[-1] and seen_cmds[-1][seen_cmds[-1].index("--base") + 1] == "upstream/main"

    assert synth.main(["format", "--base", "custom/main"]) == 0
    assert seen_cmds[-1][seen_cmds[-1].index("--base") + 1] == "custom/main"

    seen_cmds.clear()
    assert synth.main(["preflight", "--offline"]) == 0
    assert seen_cmds and all(cmd[cmd.index("--base") + 1] == "upstream/main" for cmd in seen_cmds if "--base" in cmd)

    seen_cmds.clear()
    assert synth.main(["preflight", "--offline", "--base", "origin/main"]) == 0
    assert seen_cmds and all(cmd[cmd.index("--base") + 1] == "origin/main" for cmd in seen_cmds if "--base" in cmd)


def test_starter_example_trotter_supports_controlled_tasks(tmp_path):
    out_gates = tmp_path / "hubbard_ctrl_gates.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "starter" / "example_trotter.py"),
         "--task", "lattice-evolution.hubbard-1x4-8q-controlled-t0.28-eps1e-3",
         "--steps", "8", "--precision", "1e-6", "--out", str(out_gates)],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Passed:    yes" in proc.stdout and "Frontier:" in proc.stdout
    gates = json.loads(out_gates.read_text())
    assert len(gates) > 0 and any(0 in g[1:] for g in gates)

