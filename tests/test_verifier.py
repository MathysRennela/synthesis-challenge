"""Tests for the Synthesis Challenge static verifier, result levels, suite and baselines."""

import json
import math
import os
import pathlib
from fractions import Fraction

import numpy as np
import pytest

import baselines
import build_suite
import frontier
import hostile
import verify
from hamiltonian import hamiltonian_matrix

ROOT = pathlib.Path(__file__).resolve().parent.parent
SUITE_DIR = ROOT / "suite"
SUITE = json.loads((SUITE_DIR / "suite.json").read_text())
SMOKE = hostile.SMOKE
BASELINE_DIRS = sorted(d for d in (ROOT / "submissions").glob("*/")
                       if (d / "submission.json").is_file()
                       and json.loads((d / "submission.json").read_text()).get("baseline") is True)
needs_baselines = pytest.mark.skipif(not BASELINE_DIRS, reason="no baseline submissions committed")


@pytest.fixture(scope="module")
def synth():
    return baselines.GridSynth()


@pytest.fixture(scope="module")
def valid_h2_circuit(synth):
    task, _ = verify.load_task(SMOKE)
    return baselines.build_trotter_circuit(task, synth, steps=12, precision=1e-5,
                                           variant="trotter2-gridsynth", submission_id="test-valid-h2")


@pytest.fixture(scope="session")
def baseline_receipts():
    """Verify every committed baseline submission once."""
    return {d.name: verify.verify_submission_dir(d) for d in BASELINE_DIRS}


def write_submission(root, sub_id, circuit, envelope_bytes=None):
    """A submissions/<id>/ directory for `circuit`, with a valid envelope unless one is given."""
    d = root / sub_id
    d.mkdir()
    text = verify.dumps_circuit(circuit["task_id"], circuit["n_qubits"], circuit["gates"])
    (d / "circuit.txt").write_text(text)
    env = valid_envelope(sub_id, circuit, text)
    (d / "submission.json").write_bytes(envelope_bytes if envelope_bytes is not None
                                        else (json.dumps(env, indent=1) + "\n").encode())
    return d


def valid_envelope(sub_id, circuit, text):
    return {"schema_version": "0.1.0", "challenge_id": "ft.block-synthesis", "challenge_version": SUITE["version"],
            "track_id": "molecular-evolution", "task_ids": [f"{circuit['task_id']}@{SUITE['version']}"],
            "submission_id": sub_id, "authors": ["@someone"],
            "method": {"name": "second-order Trotter", "tags": ["trotter-product"]},
            "artifact": {"kind": "synthesis-circuit", "path": "circuit.txt",
                         "sha256": verify.sha256_bytes(text.encode("ascii"))},
            "provenance": {"source_repository": "https://example.org/x", "source_revision": "0" * 40}}


def entry(sid, t, d, a, passed=True):
    return {"submission_id": sid, "passed": passed,
            "resources": {"t_count": t, "t_depth": d, "ancillas": a}}


# --- suite ---

def test_suite_matches_adr_0009():
    assert SUITE["epsilon"] == 1e-3
    assert set(SUITE["tracks"]) == {"molecular-evolution", "lattice-evolution"}
    by_track = {}
    for t in SUITE["tasks"]:
        by_track.setdefault(t["track"], []).append(t)
    assert len(by_track["molecular-evolution"]) == 3 and len(by_track["lattice-evolution"]) == 3
    scored = [t for t in SUITE["tasks"] if t["role"] == "scored"]
    assert len(scored) == 5
    assert sum(t["controlled"] for t in scored) == 2
    assert SUITE["max_total_qubits"] == 12
    assert set(SUITE["gate_set"]) == {"H", "S", "Sdg", "X", "Y", "Z", "CNOT", "CZ", "T", "Tdg"}


def test_manifest_integrity_reference_check_and_identity_floor():
    manifest = json.loads((SUITE_DIR / "tasks" / "MANIFEST.json").read_text())
    assert set(manifest["tasks"]) == {t["id"] for t in SUITE["tasks"]}
    floor = SUITE["identity_floor_factor"] * SUITE["epsilon"]
    for tid, meta in manifest["tasks"].items():
        task, _ = verify.load_task(tid)
        assert task["id"] == tid
        assert meta["expm_vs_eigh_below"] == 1e-12
        assert task["identity_circuit_error"] >= floor
        assert task["target_qubits"] + task["max_ancillas"] <= SUITE["max_total_qubits"]
        assert 0 < task["max_dense_ops"] <= task["max_gates"]


def test_build_suite_reproduces_the_committed_suite(tmp_path, monkeypatch, capsys):
    import shutil
    suite_dir = tmp_path / "suite"
    shutil.copytree(SUITE_DIR / "hamiltonians", suite_dir / "hamiltonians")
    shutil.copy(SUITE_DIR / "suite.json", suite_dir / "suite.json")
    monkeypatch.setattr(build_suite, "SUITE", suite_dir)
    build_suite.main()
    capsys.readouterr()
    for rel in ["suite.json"] + [f"tasks/{p.name}" for p in (SUITE_DIR / "tasks").glob("*.json")]:
        assert (suite_dir / rel).read_bytes() == (SUITE_DIR / rel).read_bytes(), rel
    assert sorted(p.name for p in (suite_dir / "tasks").iterdir()) == sorted(p.name for p in (SUITE_DIR / "tasks").iterdir())


def test_manifest_is_pinned_in_suite_json():
    assert SUITE["tasks_manifest_sha256"] == verify.sha256_file(SUITE_DIR / "tasks" / "MANIFEST.json")
    assert "suite/tasks/MANIFEST.json" in verify.VERIFIER_FILES


def test_task_and_manifest_edited_together_are_caught(tmp_path, monkeypatch):
    import shutil
    suite_dir = tmp_path / "suite"
    shutil.copytree(SUITE_DIR / "tasks", suite_dir / "tasks")
    shutil.copy(SUITE_DIR / "suite.json", suite_dir / "suite.json")
    monkeypatch.setattr(verify, "SUITE_DIR", suite_dir)
    monkeypatch.setattr(verify, "TASKS_DIR", suite_dir / "tasks")
    verify.load_task(SMOKE)  # the copy is intact
    tpath = suite_dir / "tasks" / f"{SMOKE}.json"
    task = json.loads(tpath.read_text())
    task["epsilon"] = 0.1
    tpath.write_text(json.dumps(task))
    mpath = suite_dir / "tasks" / "MANIFEST.json"
    manifest = json.loads(mpath.read_text())
    manifest["tasks"][SMOKE]["sha256"] = verify.sha256_file(tpath)
    mpath.write_text(json.dumps(manifest, indent=1) + "\n")
    with pytest.raises(RuntimeError, match="tasks_manifest_sha256"):
        verify.load_task(SMOKE)


def test_symlinked_parent_directory_is_refused(tmp_path, valid_h2_circuit):
    real_parent = tmp_path / "real"
    real_parent.mkdir()
    write_submission(real_parent, "entry", valid_h2_circuit)
    (tmp_path / "submissions").symlink_to(real_parent)
    res = verify.verify_submission_dir(tmp_path / "submissions" / "entry")
    assert not res["passed"] and "real directory" in res["reason"]


def test_unreadable_circuit_gets_a_rejection_receipt(tmp_path, valid_h2_circuit):
    if os.geteuid() == 0:
        pytest.skip("root can read a mode-000 file")
    d = write_submission(tmp_path, "unreadable", valid_h2_circuit)
    (d / "circuit.txt").chmod(0)
    try:
        res = verify.verify_submission_dir(d)
    finally:
        (d / "circuit.txt").chmod(0o644)
    assert not res["passed"] and "cannot be read" in res["reason"]


@pytest.mark.parametrize("authors", [[], ["someone"], ["@bad_name"], ["@-x"], ["@" + "a" * 40], [7], "@someone"])
def test_authors_must_be_github_handles(tmp_path, valid_h2_circuit, authors):
    c = valid_h2_circuit
    text = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])
    env = {**valid_envelope("handles", c, text), "authors": authors}
    res = verify.verify_submission_dir(write_submission(tmp_path, "handles", c,
                                                       envelope_bytes=(json.dumps(env, indent=1) + "\n").encode()))
    assert not res["passed"] and "authors" in res["reason"]  # the schema or the handle check refuses it


def test_baseline_status_comes_from_the_suite(tmp_path, valid_h2_circuit):
    c = valid_h2_circuit
    text = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])
    claimed = {**valid_envelope("not-a-baseline", c, text), "baseline": True}
    res = verify.verify_submission_dir(write_submission(tmp_path, "not-a-baseline", c,
                                                       envelope_bytes=(json.dumps(claimed) + "\n").encode()))
    assert not res["passed"] and "listed under baselines" in res["reason"]
    listed = SUITE["baselines"][0]
    unflagged = valid_envelope(listed, c, text)
    res = verify.verify_submission_dir(write_submission(tmp_path, listed, c,
                                                       envelope_bytes=(json.dumps(unflagged) + "\n").encode()))
    assert not res["passed"] and "listed under baselines" in res["reason"]
    assert verify.verify_submission_dir(write_submission(tmp_path, "plain-entry", c))["baseline"] is False


@pytest.mark.parametrize("gates", [[["T", 0.0]], [["T", True]], [["Rz", 0]], [["CNOT", 1, 1]], [["H", 9]], [["H"]]])
def test_dumps_circuit_refuses_malformed_gates(gates):
    with pytest.raises(ValueError):
        verify.dumps_circuit(SMOKE, 4, gates)


def test_symlinked_submission_directory_is_refused(tmp_path, valid_h2_circuit):
    real = write_submission(tmp_path, "real-entry", valid_h2_circuit)
    (tmp_path / "alias-entry").symlink_to(real)
    assert verify.verify_submission_dir(real)["passed"]
    res = verify.verify_submission_dir(tmp_path / "alias-entry")
    assert not res["passed"] and "real directory" in res["reason"]


def test_identity_error_matches_direct_minimisation():
    task, _ = verify.load_task("molecular-evolution.lih-8q-controlled-t0.63-eps1e-3")
    U = verify.target_unitary(task)
    V = np.eye(U.shape[0], dtype=np.complex128)
    direct = verify.phase_invariant_isometry_error(V, np.arange(U.shape[0]), U)["achieved_error"]
    assert direct == pytest.approx(task["identity_circuit_error"], abs=1e-8)
    # Short-time approximation: about (lambda_max - lambda_min) t / 2.
    assert build_suite.identity_error([0.0, 0.02]) == pytest.approx(0.01, rel=1e-4)


def test_molecular_tasks_read_committed_data_only():
    for t in SUITE["tasks"]:
        if t["model"] not in build_suite.MOLECULAR_MODELS:
            continue
        task, _ = verify.load_task(t["id"])
        src = task["hamiltonian_source"]
        data_path = SUITE_DIR / src["file"]
        assert verify.sha256_file(data_path) == src["sha256"]
        data = json.loads(data_path.read_text())
        assert [list(x) for x in data["terms"]] == task["terms"]
        assert abs(data["sector_ground_energy"] - data["casci_energy"]) < 1e-8
        for key in ("geometry", "basis", "active_orbitals", "qubit_ordering",
                    "truncation_threshold", "identity_term"):
            assert key in data
    lih = json.loads((SUITE_DIR / "hamiltonians" / "lih_sto3g_fc_2e4o_jw.json").read_text())
    assert lih["frozen_core_orbitals"] == [0]
    assert sorted(lih["active_orbital_irreps"][2:]) == ["E1x", "E1y"]


def test_verifier_does_not_import_generation_dependencies():
    src = "".join((ROOT / f).read_text() for f in ("verify/verify.py", "verify/hamiltonian.py",
                                                    "verify/frontier.py", "suite/generate/build_suite.py"))
    assert "pyscf" not in src.replace("PySCF", "") and "import openfermion" not in src


# --- verifier ---

def test_reported_error_is_the_direct_norm_and_agrees_with_the_gram_search():
    rng = np.random.default_rng(3)
    dim = 16
    Q, _ = np.linalg.qr(rng.normal(size=(dim, dim)) + 1j * rng.normal(size=(dim, dim)))
    H = rng.normal(size=(dim, dim)) + 1j * rng.normal(size=(dim, dim))
    H = 0.5 * (H + H.conj().T)
    from scipy.linalg import expm
    V = Q @ expm(-1j * 2e-4 * H) * np.exp(0.3j)  # close to Q up to a global phase
    info = verify.phase_invariant_isometry_error(V, np.arange(dim), Q)
    phase = np.exp(1j * info["optimal_global_phase"])
    assert info["achieved_error"] == pytest.approx(float(np.linalg.norm(V - phase * Q, ord=2)), abs=1e-15)
    assert abs(info["achieved_error"] - info["gram_error"]) < 1e-12
    assert info["lower_bound"] <= info["achieved_error"] + 1e-12


def test_valid_h2_passes_and_awards_numerically_checked(valid_h2_circuit):
    res = verify.verify_circuit(valid_h2_circuit)
    assert res["passed"], res["reason"]
    assert res["evidence"] == ["structurally_valid", "correctness_checked", "numerically_checked"]
    assert "not a proven rounding bound" in res["verification"]["statement"]
    assert res["error"]["numerical_upper_bound"] <= res["error"]["epsilon_target"] == 1e-3
    assert res["error"]["ancilla_leakage"] == 0.0
    assert res["task_sha256"] == verify.task_sha256(SMOKE)
    assert res["evaluator_sha256"] == verify.verifier_hashes()


def test_global_phase_invariance(valid_h2_circuit):
    flipped = dict(valid_h2_circuit)
    flipped["gates"] = list(valid_h2_circuit["gates"]) + [["X", 0], ["Z", 0], ["X", 0], ["Z", 0]]
    r1, r2 = verify.verify_circuit(valid_h2_circuit), verify.verify_circuit(flipped)
    assert r1["passed"] and r2["passed"]
    assert abs(r1["error"]["achieved_error"] - r2["error"]["achieved_error"]) < 1e-7


def test_clean_ancilla_uncomputation_passes(valid_h2_circuit):
    n = valid_h2_circuit["n_qubits"]
    clean = dict(valid_h2_circuit, n_qubits=n + 1,
                 gates=list(valid_h2_circuit["gates"]) + [["CNOT", 0, n], ["CNOT", 0, n]])
    res = verify.verify_circuit(clean)
    assert res["passed"] and res["resources"]["ancillas"] == 1
    assert res["error"]["ancilla_leakage"] < 1e-13


def test_margin_is_pinned_and_a_circuit_inside_the_margin_fails(valid_h2_circuit):
    task, msha = verify.load_task(SMOKE)
    base = verify.verify_circuit(valid_h2_circuit)
    margin = base["error"]["numerical_margin"]
    m = SUITE["numerical_margin"]
    assert margin == max(m["floor"], m["drift_factor"] * base["error"]["unitarity_drift"]
                         + m["per_gate"] * base["resources"]["total_gates"])
    # Move epsilon so the circuit meets it on eps_op alone but not with the margin.
    tight = dict(task, epsilon=base["error"]["achieved_error"] + 0.5 * margin)
    res = verify.verify_circuit(valid_h2_circuit, task=tight, manifest_sha256=msha)
    assert res["error"]["achieved_error"] <= tight["epsilon"]
    assert not res["passed"] and "margin" in res["reason"]


def test_t_depth_pinned_counter_definition():
    gates = [("T", (0,)), ("H", (0,)), ("T", (0,)), ("T", (1,)), ("CNOT", (0, 1)), ("Tdg", (1,))]
    res = verify.count_resources(2, 0, gates)
    assert (res["t_count"], res["t_depth"], res["cnot_count"]) == (4, 3, 1)
    # Gates on disjoint qubits do not add up; a CZ joins counters like a CNOT.
    assert verify.count_resources(3, 0, [("T", (0,)), ("T", (1,)), ("T", (2,))])["t_depth"] == 1
    assert verify.count_resources(2, 0, [("T", (0,)), ("CZ", (0, 1)), ("T", (1,))])["t_depth"] == 2
    # Clifford gates never advance the T counter.
    assert verify.count_resources(1, 0, [("H", (0,)), ("S", (0,)), ("X", (0,))])["t_depth"] == 0


def test_t_depth_follows_submitted_order():
    a, b = hostile.t_depth_reorder()
    ra, rb = verify.verify_circuit(a), verify.verify_circuit(b)
    _, ga = verify.validate_circuit_structure(a, verify.load_task(SMOKE)[0], SUITE)[1:]
    _, gb = verify.validate_circuit_structure(b, verify.load_task(SMOKE)[0], SUITE)[1:]
    Va, _, _ = verify.simulate_isometry(4, 4, ga)
    Vb, _, _ = verify.simulate_isometry(4, 4, gb)
    assert np.linalg.norm(Va - Vb, ord=2) < 1e-14  # same unitary
    assert ra["resources"]["t_depth"] == 1 and rb["resources"]["t_depth"] == 2


def test_declared_resources_are_ignored(valid_h2_circuit):
    honest = verify.verify_circuit(valid_h2_circuit)
    liar = verify.verify_circuit(hostile.declared_resources(valid_h2_circuit))
    assert liar["resources"] == honest["resources"]
    assert liar["resources"]["t_count"] > 1


def test_fusion_matches_unfused_unitary():
    gates = [("T", (0,)), ("H", (0,)), ("T", (0,)), ("T", (1,)), ("CNOT", (0, 1)), ("Tdg", (1,))]
    V_fused, _, _ = verify.simulate_isometry(2, 2, gates)
    I2 = np.eye(2, dtype=np.complex128)
    CNOT01 = np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1], [0, 0, 1, 0]], dtype=np.complex128)
    U = np.eye(4, dtype=np.complex128)
    for name, qs in gates:
        M = CNOT01 if len(qs) == 2 else (np.kron(verify.G1Q[name], I2) if qs[0] == 0
                                          else np.kron(I2, verify.G1Q[name]))
        U = M @ U
    assert np.linalg.norm(V_fused - U, ord=2) < 1e-14


@pytest.mark.parametrize("maker,substr", [
    (hostile.forbidden_gate, "forbidden gate"),
    (hostile.over_ancilla_cap, "exceeds max_ancillas"),
    (hostile.over_gate_cap, "gate cap"),
    (hostile.over_dense_op_cap, "dense-op cap"),
    (hostile.self_cnot, "invalid 2q targets"),
    (hostile.bool_qubit, "invalid qubit"),
])
def test_hostile_structural_rejections(maker, substr):
    res = verify.verify_circuit(maker())
    assert not res["passed"] and res["evidence"] == []
    assert substr in res["reason"]


RECEIPT_KEYS = {"schema_version", "challenge_id", "suite_version", "track_id", "task_id", "task_role", "submission_id",
                "artifact_sha256", "manifest_sha256", "task_sha256", "evaluator_sha256",
                "verification", "passed", "evidence", "reason", "verify_seconds"}


@pytest.mark.parametrize("name", sorted(hostile.HOSTILE_BYTES))
def test_hostile_bytes_get_a_rejection_receipt(name):
    raw, substr = hostile.HOSTILE_BYTES[name]
    res = verify.verify_circuit_bytes(raw)
    assert RECEIPT_KEYS <= res.keys()
    assert not res["passed"] and res["evidence"] == [] and res["task_id"] is None
    assert substr in res["reason"]
    if name != "oversized":
        assert res["artifact_sha256"] == verify.sha256_bytes(raw)


def test_equivalent_interleavings_have_one_text():
    a = [["H", 0], ["T", 1], ["CNOT", 0, 1], ["S", 2], ["H", 0]]
    b = [["T", 1], ["S", 2], ["H", 0], ["CNOT", 0, 1], ["H", 0]]
    assert verify.dumps_circuit(SMOKE, 4, a) == verify.dumps_circuit(SMOKE, 4, b)
    assert verify.dumps_circuit(SMOKE, 4, [["CZ", 1, 0]]) == verify.dumps_circuit(SMOKE, 4, [["CZ", 0, 1]])
    text = verify.dumps_circuit(SMOKE, 4, a)
    assert text.splitlines()[3:] == ["0 H", "1 T", "CNOT 0 1", "0 H", "2 S"]


def test_canonical_reordering_keeps_resources_and_the_unitary(valid_h2_circuit):
    import random
    c = valid_h2_circuit
    rng = random.Random(3)
    # Shuffle single-qubit gates across qubits without changing each qubit's own
    # sequence or the order of the two-qubit gates.
    gates, out, pend = c["gates"], [], []
    for g in gates:
        if len(g) == 2:
            pend.append(g)
        else:
            per_q = {}
            for x in pend:
                per_q.setdefault(x[1], []).append(x)
            pend = []
            order = [q for q, xs in per_q.items() for _ in xs]
            rng.shuffle(order)
            idx = {q: 0 for q in per_q}
            for q in order:
                out.append(per_q[q][idx[q]]); idx[q] += 1
            out.append(g)
    out.extend(pend)
    shuffled = {**c, "gates": out}
    r1, r2 = verify.verify_circuit(c), verify.verify_circuit(shuffled)
    assert r1["resources"] == r2["resources"] and r1["dense_ops"] == r2["dense_ops"]
    assert abs(r1["error"]["achieved_error"] - r2["error"]["achieved_error"]) < 1e-12
    t1 = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])
    assert t1 == verify.dumps_circuit(c["task_id"], c["n_qubits"], out)
    assert verify.verify_circuit_bytes(t1.encode())["resources"] == r1["resources"]


def test_oversized_file_is_not_read(tmp_path, monkeypatch):
    path = tmp_path / "circuit.txt"
    with open(path, "wb") as f:
        f.truncate(verify.MAX_CIRCUIT_BYTES + 1)
    real = pathlib.Path.read_bytes
    monkeypatch.setattr(pathlib.Path, "read_bytes",
                        lambda self: pytest.fail("read an oversized file") if self == path else real(self))
    res = verify.verify_circuit_file(path)
    assert not res["passed"] and "byte cap" in res["reason"]


@pytest.mark.parametrize("maker,substr", [
    (hostile.object_submission_id, "submission_id must be"),
    (hostile.unknown_task_id, "unknown task id"),
    (hostile.non_string_task_id, "missing task_id"),
    (hostile.uppercase_submission_id, "submission_id must be"),
])
def test_hostile_identity_fields_get_a_rejection_receipt(maker, substr):
    res = verify.verify_circuit(maker())
    assert RECEIPT_KEYS <= res.keys()
    assert not res["passed"] and substr in res["reason"]
    assert res["submission_id"] is None or isinstance(res["submission_id"], str)


def test_structural_rejections_carry_the_full_envelope():
    res = verify.verify_circuit(hostile.forbidden_gate())
    assert RECEIPT_KEYS <= res.keys() and res["task_id"] == hostile.SMOKE
    assert res["task_role"] == "smoke"


@needs_baselines
def test_receipts_carry_the_task_role(valid_h2_circuit, baseline_receipts):
    assert verify.verify_circuit(valid_h2_circuit)["task_role"] == "smoke"
    roles = {t["id"]: t["role"] for t in SUITE["tasks"]}
    for r in baseline_receipts.values():
        assert r["task_role"] == roles[r["task_id"]]


def test_only_regular_files_are_read(tmp_path, valid_h2_circuit):
    c = valid_h2_circuit
    real = tmp_path / "circuit.txt"
    real.write_text(verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"]))
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    fifo = tmp_path / "fifo.txt"
    os.mkfifo(fifo)
    assert verify.verify_circuit_file(real)["passed"]
    for p in (link, fifo):
        res = verify.verify_circuit_file(p)
        assert not res["passed"] and "regular file" in res["reason"]
    # The same holds inside a submission directory.
    d = write_submission(tmp_path, "linked-circuit", c)
    (d / "circuit.txt").unlink()
    (d / "circuit.txt").symlink_to(real)
    assert "regular file" in verify.verify_submission_dir(d)["reason"]


def test_artifact_digest_is_of_the_raw_bytes(valid_h2_circuit):
    c = valid_h2_circuit
    raw = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"]).encode("ascii")
    res = verify.verify_circuit_bytes(raw)
    assert res["passed"]
    assert res["artifact_sha256"] == verify.sha256_bytes(raw)


def test_circuit_text_round_trips_with_one_spelling(valid_h2_circuit):
    c = valid_h2_circuit
    text = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])
    parsed = verify.parse_circuit_text(text.encode("ascii"))
    assert parsed == {"task_id": c["task_id"], "n_qubits": c["n_qubits"], "gates": [list(g) for g in c["gates"]]}
    assert verify.dumps_circuit(parsed["task_id"], parsed["n_qubits"], parsed["gates"]) == text
    for d in BASELINE_DIRS:
        raw = (d / "circuit.txt").read_bytes()
        p = verify.parse_circuit_text(raw)
        assert verify.dumps_circuit(p["task_id"], p["n_qubits"], p["gates"]).encode("ascii") == raw, d.name


def test_valid_submission_directory_passes(tmp_path, valid_h2_circuit):
    res = verify.verify_submission_dir(write_submission(tmp_path, "good-h2", valid_h2_circuit))
    assert res["passed"] and res["submission_id"] == "good-h2" and res["baseline"] is False


@pytest.mark.parametrize("name", sorted(hostile.ENVELOPE_DEFECTS))
def test_envelope_defects_are_rejected(tmp_path, valid_h2_circuit, name):
    mutate, substr = hostile.ENVELOPE_DEFECTS[name]
    c = valid_h2_circuit
    text = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])
    out = mutate(valid_envelope("defect", c, text))
    raw = out if isinstance(out, bytes) else (json.dumps(out, indent=1) + "\n").encode()
    res = verify.verify_submission_dir(write_submission(tmp_path, "defect", c, envelope_bytes=raw))
    assert RECEIPT_KEYS <= res.keys()
    assert not res["passed"] and substr in res["reason"]


@pytest.mark.parametrize("bad_name", ["Upper-Case", "with.dot", "-leading-dash"])
def test_submission_directory_names_are_restricted(tmp_path, valid_h2_circuit, bad_name):
    res = verify.verify_submission_dir(write_submission(tmp_path, bad_name, valid_h2_circuit))
    assert not res["passed"] and "directory name" in res["reason"]


def test_compatible_suite_version_handling(tmp_path, valid_h2_circuit, monkeypatch):
    bumped = {**SUITE, "version": "0.1.0", "compatible_versions": [SUITE["version"]]}
    monkeypatch.setattr(verify, "load_suite", lambda: bumped)
    c = valid_h2_circuit
    text = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])

    # Historical submission recorded under a compatible prior suite version.
    old_env = valid_envelope("old-entry", c, text)
    old_dir = write_submission(tmp_path, "old-entry", c,
                               envelope_bytes=(json.dumps(old_env, indent=1) + "\n").encode())
    assert verify.verify_submission_dir(old_dir)["passed"]
    strict = verify.verify_submission_dir(old_dir, require_current_version=True)
    assert not strict["passed"] and "challenge_version" in strict["reason"]

    # Mismatched challenge_version vs task_ids suffix is always rejected.
    mismatch_env = {**old_env, "submission_id": "mismatch-entry", "challenge_version": "0.1.0"}
    mismatch_dir = write_submission(tmp_path, "mismatch-entry", c,
                                    envelope_bytes=(json.dumps(mismatch_env, indent=1) + "\n").encode())
    mismatch = verify.verify_submission_dir(mismatch_dir)
    assert not mismatch["passed"] and "task_ids" in mismatch["reason"]

    # Unlisted suite version is always rejected.
    unknown_env = {**old_env, "submission_id": "unknown-entry", "challenge_version": "0.0.1",
                   "task_ids": [f"{c['task_id']}@0.0.1"]}
    unknown_dir = write_submission(tmp_path, "unknown-entry", c,
                                   envelope_bytes=(json.dumps(unknown_env, indent=1) + "\n").encode())
    unknown = verify.verify_submission_dir(unknown_dir)
    assert not unknown["passed"] and "challenge_version" in unknown["reason"]


def test_hostile_undeclared_ancilla_is_rejected(valid_h2_circuit):
    res = verify.verify_circuit(hostile.undeclared_ancilla(valid_h2_circuit))
    assert not res["passed"] and "invalid 2q targets" in res["reason"]


def test_hostile_ancilla_leakage_is_caught(valid_h2_circuit):
    for maker in (hostile.ancilla_leakage, hostile.ancilla_entangled_leakage):
        res = verify.verify_circuit(maker(valid_h2_circuit))
        assert not res["passed"] and "numerically_checked" not in res["evidence"]
        assert res["error"]["ancilla_leakage"] == pytest.approx(1.0, abs=1e-6)


def test_hostile_wrong_controlled_phase_is_caught(synth):
    res = verify.verify_circuit(hostile.wrong_controlled_phase(synth))
    assert not res["passed"]
    task, _ = verify.load_task(hostile.CONTROLLED)
    c0 = sum(c for p, c in task["terms"] if set(p) == {"I"})
    # The missing relative phase c0 t alone costs 2 sin(|c0 t| / 4) after the best global phase.
    assert res["error"]["achieved_error"] > 2 * math.sin(abs(c0 * task["t"]) / 4) - 1e-3


def test_hostile_under_trotterized_fails_tolerance(synth):
    res = verify.verify_circuit(hostile.under_trotterized(synth))
    assert not res["passed"] and res["evidence"] == ["structurally_valid"]


# --- result levels ---

BAR = Fraction(SUITE["significance_bar"])


def test_significance_needs_the_bar_and_a_bounded_regression():
    ff = [entry("base", 1000, 800, 0)]
    assert frontier.significance_witness(entry("x", 950, 800, 0), ff, BAR)[0]       # exactly 5%
    assert not frontier.significance_witness(entry("x", 951, 800, 0), ff, BAR)[0]   # 4.9%
    assert frontier.significance_witness(entry("x", 1000, 760, 0), ff, BAR)[0]      # T-depth 5%
    # The other axis may rise by up to the bar: a 50% T-count cut is not refused for one more T-depth.
    assert frontier.significance_witness(entry("x", 500, 801, 0), ff, BAR)[0]
    assert frontier.significance_witness(entry("x", 900, 840, 0), ff, BAR)[0]       # T-depth +5%
    assert not frontier.significance_witness(entry("x", 900, 841, 0), ff, BAR)[0]   # T-depth +5.1%
    assert not frontier.significance_witness(entry("x", 940, 700, 0, passed=False), ff, BAR)[0]


def test_significance_compares_only_against_points_that_fit_the_ancilla_budget():
    ff = [entry("base", 1000, 800, 0)]
    # Spending ancillas is allowed: the zero-ancilla baseline fits a 1-ancilla budget.
    ok, wit, _ = frontier.significance_witness(entry("x", 600, 480, 1), ff, BAR)
    assert ok and wit == "base"
    # A point that needs more ancillas is not a fair witness.
    ff2 = [entry("fan", 1000, 400, 3)]
    assert not frontier.significance_witness(entry("x", 500, 200, 2), ff2, BAR)[0]
    # Cutting ancillas alone is never significant.
    assert not frontier.significance_witness(entry("x", 1000, 400, 2), ff2, BAR)[0]
    assert not frontier.significance_witness(entry("x", 1000, 400, 3), ff2, BAR)[0]


def test_ancilla_entries_can_be_significant_on_an_ancilla_free_board():
    # Every baseline uses no ancilla: an entry spending one can still be a significant record.
    levels, _ = frontier.replay([entry("b", 15896, 7748, 0)], [entry("x", 9500, 4600, 1)], BAR)
    assert levels["x"]["level"] == "significant_record" and levels["x"]["significance_witness"] == "b"


def test_a_significant_record_must_be_board_advancing():
    base = [entry("b", 1000, 1000, 0)]
    merged = [dict(entry("a", 900, 900, 0), merged_at="2026-12-19T10:00:00Z", circuit_changed_at="2026-12-19T09:00:00Z"),
              dict(entry("c", 940, 940, 0), merged_at="2026-12-19T11:00:00Z", circuit_changed_at="2026-12-19T09:30:00Z")]
    levels, _ = frontier.replay(base, merged, BAR)
    # c clears the bar against the frontier it was written against, but a beats it on every axis.
    assert levels["a"]["level"] == "significant_record"
    assert levels["c"]["level"] == "valid" and not levels["c"]["board_advancing"]
    assert "did not advance" in levels["c"]["reason"]


def test_concurrent_prs_are_judged_against_the_same_frontier():
    base = [entry("b", 1000, 1000, 0)]

    def pr(sid, t, d, changed, merged):
        return dict(entry(sid, t, d, 0), circuit_changed_at=changed, merged_at=merged)

    # Both circuits were final before either merged, and neither beats the other.
    for first, second in (("p1", "p2"), ("p2", "p1")):
        vec = {"p1": (940, 1000), "p2": (1000, 940)}
        changed = {"p1": "2026-12-19T09:00:00Z", "p2": "2026-12-19T09:10:00Z"}
        order = [pr(first, *vec[first], changed[first], "2026-12-19T10:00:00Z"),
                 pr(second, *vec[second], changed[second], "2026-12-19T11:00:00Z")]
        levels, _ = frontier.replay(base, order, BAR)
        assert levels["p1"]["level"] == levels["p2"]["level"] == "significant_record", (first, second)
    # Without times, the second to merge would have met the first: merge order would decide.
    levels, _ = frontier.replay(base, [entry("p1", 940, 1000, 0), entry("p2", 1000, 940, 0)], BAR)
    assert levels["p2"]["level"] == "record"
    # A circuit changed after p1 merged is judged against p1.
    p1 = pr("p1", 940, 1000, "2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z")
    levels, _ = frontier.replay(base, [p1, pr("p3", 960, 900, "2026-12-19T10:30:00Z", "2026-12-19T12:00:00Z")], BAR)
    assert levels["p3"]["level"] == "significant_record" and levels["p3"]["significance_witness"] == "p1"
    levels, _ = frontier.replay(base, [p1, pr("p4", 1000, 960, "2026-12-19T10:30:00Z", "2026-12-19T12:00:00Z")], BAR)
    assert levels["p4"]["level"] == "record"  # 4% better than b on T-depth, and p1 now sets the bar


def test_replay_refuses_inconsistent_times():
    base = [entry("b", 1000, 1000, 0)]
    a = dict(entry("a", 900, 900, 0), merged_at="2026-12-19T10:00:00Z", circuit_changed_at="2026-12-19T09:00:00Z")
    with pytest.raises(ValueError):
        frontier.replay(base, [a, entry("c", 800, 800, 0)], BAR)          # times on some entries only
    with pytest.raises(ValueError):
        frontier.replay(base, [dict(a, circuit_changed_at="2026-12-19T11:00:00Z")], BAR)  # changed after merge
    with pytest.raises(ValueError):
        frontier.replay(base, [dict(a, merged_at="2026-12-19 10:00")], BAR)               # not ISO 8601 UTC


def test_bar_on_tiny_t_counts_uses_exact_arithmetic():
    ff = [entry("base", 20, 20, 0)]
    assert frontier.significance_witness(entry("x", 19, 20, 0), ff, BAR)[0]   # 19 <= 0.95 * 20
    ff = [entry("base", 21, 21, 0)]
    assert not frontier.significance_witness(entry("x", 20, 21, 0), ff, BAR)[0]  # 20 > 19.95


def test_pareto_frontier_keeps_ties_and_trade_offs():
    a, b = entry("A", 100, 80, 0), entry("B", 120, 50, 0)
    c, d = entry("C", 120, 90, 0), entry("D", 120, 30, 2)
    tie = entry("tie", 100, 80, 0)
    assert {x["submission_id"] for x in frontier.pareto_frontier([a, b, c, d, tie])} == {"A", "B", "D", "tie"}


def test_replay_judges_in_merge_order_against_the_significance_frontier():
    base = [entry("base", 1000, 1000, 0)]
    # Two PRs validated against the same snapshot both beat the baseline by 6%.
    p1, p2 = entry("pr1", 940, 1000, 0), entry("pr2", 939, 1000, 0)
    levels, ff = frontier.replay(base, [p1, p2], BAR)
    assert levels["pr1"]["level"] == "significant_record" and levels["pr1"]["significance_witness"] == "base"
    # pr2 meets pr1 on main and is not 5% better than it: record, not a significant record.
    assert levels["pr2"]["level"] == "record"
    assert [x["submission_id"] for x in ff] == ["pr1"]
    # Merged the other way round, the outcome flips.
    levels, _ = frontier.replay(base, [p2, p1], BAR)
    assert levels["pr2"]["level"] == "significant_record" and levels["pr1"]["level"] == "valid"


def test_sub_bar_chain_cannot_ratchet_the_significance_frontier():
    base = [entry("base", 1000, 1000, 0)]
    chain = [entry(f"s{i}", 1000 - 30 * i, 1000, 0) for i in range(1, 4)]  # 3% steps
    levels, ff = frontier.replay(base, chain, BAR)
    assert [levels[f"s{i}"]["level"] for i in (1, 2)] == ["valid", "significant_record"]
    assert levels["s2"]["significance_witness"] == "base"  # judged against the baseline, 6% cumulative
    assert levels["s3"]["level"] == "record"     # only 3% better than the accepted significant record s2
    assert [x["submission_id"] for x in ff] == ["s2"]


def test_find_keeps_its_level_when_later_beaten():
    base = [entry("base", 1000, 1000, 0)]
    levels, _ = frontier.replay(base, [entry("a", 900, 1000, 0), entry("b", 800, 1000, 0),
                                       entry("bad", 1, 1, 0, passed=False)], BAR)
    assert levels["a"]["level"] == "significant_record" and levels["b"]["level"] == "significant_record"
    assert levels["bad"]["level"] == "invalid"


def test_advances_by_names_every_cleared_axis():
    ff = [entry("base", 1000, 1000, 2)]
    v = frontier.significance_verdict(entry("x", 1000, 900, 2), ff, BAR)
    assert v["is_significant"] and v["advances_by"] == ["t_depth"]
    v = frontier.significance_verdict(entry("x", 900, 900, 2), ff, BAR)
    assert v["advances_by"] == ["t_count", "t_depth"]
    assert v["reason"].startswith("T-count")
    # Axes cleared against different significance frontier points are all named.
    ff = [entry("p", 1000, 500, 0), entry("q", 600, 1000, 0)]
    v = frontier.significance_verdict(entry("x", 560, 470, 0), ff, BAR)
    assert v["witness"] == "p" and v["advances_by"] == ["t_count", "t_depth"]
    assert frontier.significance_verdict(entry("x", 990, 500, 0), ff, BAR)["advances_by"] == []
    levels, _ = frontier.replay([entry("base", 1000, 1000, 0)], [entry("d", 1000, 900, 0)], BAR)
    assert levels["d"]["advances_by"] == ["t_depth"]


def test_ancilla_cells_nest_and_stay_inside_the_task_frontier():
    rng = np.random.default_rng(7)
    for trial in range(200):
        es = [entry(f"e{i}", int(rng.integers(90, 110)), int(rng.integers(90, 110)), int(rng.integers(0, 4)))
              for i in range(12)]
        es.append(entry("bad", 1, 1, 0, passed=False))
        cells = frontier.cell_frontiers(es, 3)
        full = {e["submission_id"] for e in frontier.pareto_frontier(es)}
        assert sorted(cells) == [0, 1, 2, 3]
        assert {e["submission_id"] for e in cells[3]} == full
        for k, front in cells.items():
            ids = {e["submission_id"] for e in front}
            assert ids <= full and "bad" not in ids
            assert all(frontier.vector(e)[2] <= k for e in front)
            assert [frontier.vector(e) for e in front] == sorted(frontier.vector(e) for e in front)
        # An ancilla-free leader stays a leader in every larger cell.
        for e in cells[0]:
            assert all(e in cells[k] for k in range(4))


def test_significance_follows_the_ancilla_cells():
    base = [entry("b0", 1000, 1000, 0), entry("b3", 1000, 500, 3)]
    # With no ancilla, only b0 fits: 6% better than it is a significant record.
    levels, _ = frontier.replay(base, [entry("x", 940, 1000, 0)], BAR)
    assert levels["x"]["level"] == "significant_record" and levels["x"]["significance_witness"] == "b0"
    levels, _ = frontier.replay(base, [entry("y", 990, 960, 0)], BAR)
    assert levels["y"]["level"] == "record"  # leads the ancillas<=0 cell by 4%: not a significant record
    # With 3 ancillas, b0 fits too: a big T-count cut counts against it even with b3's lower T-depth.
    levels, _ = frontier.replay(base, [entry("z", 800, 600, 3)], BAR)
    assert levels["z"]["level"] == "significant_record" and levels["z"]["significance_witness"] == "b0"


@needs_baselines
def test_baseline_cells_cover_each_ancilla_budget(baseline_receipts):
    for t in SUITE["tasks"]:
        entries = [r for r in baseline_receipts.values() if r["task_id"] == t["id"]]
        cells = frontier.cell_frontiers(entries, t["max_ancillas"])
        assert sorted(cells) == list(range(t["max_ancillas"] + 1))
        top = {e["submission_id"] for e in cells[t["max_ancillas"]]}
        assert top == {e["submission_id"] for e in frontier.pareto_frontier(entries)}


def test_the_significance_bar_must_be_exact():
    base = [entry("base", 100, 100, 0)]
    levels, _ = frontier.replay(base, [entry("x", 95, 100, 0)], "0.05")
    assert levels["x"]["level"] == "significant_record"  # exactly 5%
    with pytest.raises(TypeError):
        frontier.replay(base, [entry("x", 95, 100, 0)], 0.05)
    with pytest.raises(TypeError):
        frontier.significance_verdict(entry("x", 95, 100, 0), base, 0.05)


@pytest.mark.parametrize("bad", [9.9, True, "3", -1])
def test_resources_must_be_exact_integers(bad):
    with pytest.raises(ValueError):
        frontier.vector(entry("x", bad, 1, 0))


def test_grouped_variant_merges_adjacent_halves_of_a_group(synth, monkeypatch):
    task, _ = verify.load_task(SMOKE)
    calls = []
    real = baselines.pauli_gadget
    monkeypatch.setattr(baselines, "pauli_gadget",
                        lambda p, ang, *a, **k: calls.append(p) or real(p, ang, *a, **k))
    steps = 3
    baselines.build_trotter_circuit(task, synth, steps=steps, precision=1e-3, variant="trotter2-gridsynth-grouped")
    non_id = [(p, c) for p, c in task["terms"] if set(p) != {"I"}]
    sizes = [len(g) for g in baselines.commuting_groups(non_id)]
    assert len(sizes) > 1
    # Forward and back each step, minus the last group's pair inside each step
    # and the first group's pair across each step boundary.
    assert len(calls) == 2 * steps * sum(sizes) - steps * sizes[-1] - (steps - 1) * sizes[0]


def test_fast_path_room_covers_the_largest_margin():
    # verify_circuit accepts the fast phase search only below 0.999 * epsilon. That
    # never decides a near-threshold verdict while the largest margin any legal
    # circuit can get stays below the 0.001 * epsilon of room.
    m = SUITE["numerical_margin"]
    for t in SUITE["tasks"]:
        task, _ = verify.load_task(t["id"])
        worst = max(m["floor"], m["drift_factor"] * SUITE["numerical_unitarity_tol"] + m["per_gate"] * task["max_gates"])
        assert worst < 0.001 * task["epsilon"], t["id"]


def test_lower_bound_counts_eigenvalues_outside_the_unit_circle():
    n = 4
    V = 1.1 * np.eye(n, dtype=np.complex128)
    res = verify.phase_invariant_isometry_error(V, np.arange(n), np.eye(n, dtype=np.complex128))
    assert res["lower_bound"] >= 0.1 - 1e-12
    assert res["lower_bound"] <= res["achieved_error"] + 1e-12


def test_every_reported_axis_has_a_supporting_witness():
    ff = [entry("P", 1000, 500, 0), entry("Q", 500, 1000, 0)]
    v = frontier.significance_verdict(entry("x", 500, 500, 0), ff, BAR)
    assert v["advances_by"] == ["t_count", "t_depth"]
    assert v["witnesses"] == {"t_count": "P", "t_depth": "Q"}
    # The headline witness is the point clearing the most axes.
    ff = [entry("P", 1000, 500, 0), entry("R", 1000, 1000, 0)]
    v = frontier.significance_verdict(entry("x", 500, 500, 0), ff, BAR)
    assert v["witness"] == "R" and v["advances_by"] == ["t_count", "t_depth"]


def test_suite_labels_match_the_data():
    h2 = next(t for t in SUITE["tasks"] if t["id"] == SMOKE)
    assert "R = 0.7414 A" in h2["description"] and h2["scenario"]
    assert all(t.get("scenario") for t in SUITE["tasks"] if t["track"] == "molecular-evolution")
    heis = next(t for t in SUITE["tasks"] if "heisenberg" in t["id"])
    assert "transverse" not in heis["description"] and "Z field" in heis["description"]


def test_the_smoke_task_has_no_finds():
    base = [{**entry("b", 6128, 4420, 0), "task_role": "smoke"}]
    better = {**entry("x", 5515, 3978, 0), "task_role": "smoke"}
    levels, ff = frontier.replay(base, [better], BAR)
    assert levels["x"]["level"] == "record" and "no significant records on a smoke task" in levels["x"]["reason"]
    assert [e["submission_id"] for e in ff] == ["b"]
    scored = {**entry("y", 5515, 3978, 0), "task_role": "scored"}
    assert frontier.replay([entry("b", 6128, 4420, 0)], [scored], BAR)[0]["y"]["level"] == "significant_record"


def test_replay_rejects_duplicate_or_missing_submission_ids():
    base = [entry("base", 1000, 1000, 0)]
    with pytest.raises(ValueError, match="duplicate"):
        frontier.replay(base, [entry("dup", 900, 1000, 0), entry("dup", 1200, 1000, 0)], BAR)
    with pytest.raises(ValueError, match="duplicate"):
        frontier.replay(base, [entry("base", 900, 1000, 0)], BAR)
    with pytest.raises(ValueError, match="string submission_id"):
        frontier.replay(base, [{"passed": True, "resources": {"t_count": 1, "t_depth": 1, "ancillas": 0}}], BAR)


def test_reported_units_never_enter_the_frontier():
    assert frontier.OBJECTIVES == ("t_count", "t_depth", "ancillas")


def test_spacetime_volume_counts_ancillas():
    res = verify.count_resources(3, 1, [("T", (0,)), ("T", (1,)), ("Tdg", (2,)), ("CNOT", (0, 2))])
    assert (res["t_count"], res["toffoli_equivalents"], res["logical_spacetime_volume"]) == (3, 0.75, 2.25)


# --- baselines ---

def test_gridsynth_sequences_are_accurate_and_exact_angles_are_exact(synth):
    for theta in (0.3, -1.2, 2.9):
        seq = synth.synthesize_rz(theta, 1e-4)
        U = np.eye(2, dtype=np.complex128)
        for g in seq:
            U = verify.G1Q[g] @ U
        Rz = np.diag([np.exp(-0.5j * theta), np.exp(0.5j * theta)])
        ph = np.trace(U.conj().T @ Rz)
        assert np.linalg.norm(U * ph / abs(ph) - Rz, ord=2) <= 1e-4
    assert synth.synthesize_rz(math.pi / 4, 1e-4) == ("T",)
    assert synth.synthesize_rz(1e-7, 1e-4) == ()


def test_commuting_groups_are_mutually_commuting():
    task, _ = verify.load_task("molecular-evolution.h4-chain-8q-uncontrolled-t0.62-eps1e-3")
    terms = [(p, c) for p, c in task["terms"] if set(p) != {"I"}]
    groups = baselines.commuting_groups(terms)
    assert sum(len(g) for g in groups) == len(terms)
    for g in groups:
        assert all(baselines._commute(a[0], b[0]) for a in g for b in g)


@needs_baselines
def test_baseline_submissions_verify_and_fit_their_caps(baseline_receipts):
    assert {r["task_id"] for r in baseline_receipts.values()} == {t["id"] for t in SUITE["tasks"]}
    want_hashes = verify.verifier_hashes()
    want_manifest = verify.sha256_file(SUITE_DIR / "tasks" / "MANIFEST.json")
    for d in BASELINE_DIRS:
        r = baseline_receipts[d.name]
        env = json.loads((d / "submission.json").read_text())
        assert r["passed"] and r["baseline"], (d.name, r.get("reason"))
        assert r["manifest_sha256"] == want_manifest and r["evaluator_sha256"] == want_hashes
        assert r["task_sha256"] == verify.task_sha256(r["task_id"])
        assert r["artifact_sha256"] == env["artifact"]["sha256"]
        task, _ = verify.load_task(r["task_id"])
        assert r["dense_ops"] <= task["max_dense_ops"], d.name
        assert d.name == baselines.baseline_id(task["id"], env["recipe"]["variant"])
        assert env["recipe"]["max_error_over_epsilon"] == baselines.MAX_ERROR_OVER_EPSILON
        assert r["error"]["achieved_error"] <= baselines.MAX_ERROR_OVER_EPSILON * task["epsilon"], d.name


# --- simulation against the previous dense implementation ---

def _dense_reference(n_qubits, n_tgt, gates):
    """The original per-gate dense simulation, kept as a reference."""
    n_anc = n_qubits - n_tgt
    dim_tgt, dim_tot = 1 << n_tgt, 1 << n_qubits
    V = np.zeros((dim_tot, dim_tgt), dtype=np.complex128)
    V[np.arange(dim_tgt) << n_anc, np.arange(dim_tgt)] = 1.0
    st = V.reshape((2,) * n_qubits + (dim_tgt,))

    def sl(**fix):
        x = [slice(None)] * (n_qubits + 1)
        for q, v in fix.items():
            x[int(q[1:])] = v
        return tuple(x)

    for name, qs in gates:
        if len(qs) == 1:
            q, U = qs[0], verify.G1Q[name]
            a, b = st[sl(**{f"q{q}": 0})].copy(), st[sl(**{f"q{q}": 1})].copy()
            st[sl(**{f"q{q}": 0})] = U[0, 0] * a + U[0, 1] * b
            st[sl(**{f"q{q}": 1})] = U[1, 0] * a + U[1, 1] * b
        elif name == "CNOT":
            c, t = qs
            i0, i1 = sl(**{f"q{c}": 1, f"q{t}": 0}), sl(**{f"q{c}": 1, f"q{t}": 1})
            tmp = st[i0].copy(); st[i0] = st[i1]; st[i1] = tmp
        else:
            a, b = qs
            st[sl(**{f"q{a}": 1, f"q{b}": 1})] *= -1.0
    return st.reshape(dim_tot, dim_tgt)


@pytest.mark.parametrize("seed", range(12))
def test_monomial_tracking_matches_dense_reference(seed):
    rng = np.random.default_rng(seed)
    n_qubits = int(rng.integers(2, 7))
    n_tgt = int(rng.integers(1, n_qubits + 1))
    names1 = sorted(verify.ALLOWED_1Q)
    gates = []
    for _ in range(int(rng.integers(1, 300))):
        if n_qubits > 1 and rng.random() < 0.4:
            a, b = (int(x) for x in rng.choice(n_qubits, 2, replace=False))
            gates.append(("CNOT" if rng.random() < 0.6 else "CZ", (a, b)))
        else:
            # Bias towards monomial gates so that long H-free runs and pending
            # permutations across H gates are both exercised.
            name = "H" if rng.random() < 0.15 else names1[int(rng.integers(len(names1)))]
            gates.append((name, (int(rng.integers(n_qubits)),)))
    V_new, _, cost = verify.simulate_isometry(n_qubits, n_tgt, gates)
    V_ref = _dense_reference(n_qubits, n_tgt, gates)
    assert np.linalg.norm(V_new - V_ref, ord=2) < 1e-12
    # The cap is checked with the cheap count; it must agree with the simulator.
    assert verify.count_dense_ops(n_qubits, gates) == cost["dense_ops"]
    assert cost["dense_ops"] <= sum(1 for g in gates if g[0] == "H")


def test_monomial_only_circuit_needs_no_dense_op():
    gates = [("T", (0,)), ("CNOT", (0, 1)), ("S", (1,)), ("CZ", (1, 2)), ("Y", (2,)), ("X", (0,))]
    V, _, cost = verify.simulate_isometry(3, 3, gates)
    assert cost["dense_ops"] == 0
    assert np.linalg.norm(V - _dense_reference(3, 3, gates), ord=2) < 1e-15


# --- phase search and numerical bounds ---

def test_lower_bound_never_exceeds_the_upper_bound(synth, valid_h2_circuit):
    circuits = [valid_h2_circuit, hostile.under_trotterized(synth), hostile.wrong_controlled_phase(synth),
                hostile.ancilla_leakage(valid_h2_circuit), hostile.ancilla_entangled_leakage(valid_h2_circuit)]
    for c in circuits:
        res = verify.verify_circuit(c)
        assert res["error"]["numerical_lower_bound"] <= res["error"]["achieved_error"] + 1e-12


def test_clear_failures_are_settled_by_the_lower_bound(synth, valid_h2_circuit):
    for c in (hostile.wrong_controlled_phase(synth), hostile.ancilla_leakage(valid_h2_circuit)):
        res = verify.verify_circuit(c)
        assert not res["passed"] and res["error"]["phase_search"] == "lower-bound"
        assert res["error"]["numerical_lower_bound"] > res["error"]["epsilon_target"]


def test_fast_phase_search_matches_the_extended_search(valid_h2_circuit):
    task, _ = verify.load_task(SMOKE)
    _, n_anc, gates = verify.validate_circuit_structure(valid_h2_circuit, task, SUITE)
    V, idx, _ = verify.simulate_isometry(valid_h2_circuit["n_qubits"], task["target_qubits"], gates)
    U = verify.target_unitary(task)
    fast = verify.phase_invariant_isometry_error(V, idx, U, accept_below=1.0)
    full = verify.phase_invariant_isometry_error(V, idx, U)
    assert fast["phase_search"] == "eigenphase" and full["phase_search"] == "extended"
    assert fast["achieved_error"] <= full["achieved_error"] + 1e-12
    assert fast["lower_bound"] <= fast["achieved_error"]
    # For a near-unitary circuit the two-sided bound is tight.
    assert fast["achieved_error"] - fast["lower_bound"] < 1e-3 * fast["achieved_error"]


def test_dense_op_count_follows_the_adr_rule():
    count = verify.count_dense_ops
    assert count(2, [("H", (0,)), ("T", (0,)), ("H", (0,))]) == 1          # one run, two H
    assert count(2, [("H", (0,)), ("CNOT", (0, 1)), ("H", (0,))]) == 2     # split by a 2q gate
    assert count(2, [("H", (0,)), ("CNOT", (1, 0)), ("T", (0,))]) == 1     # the second run has no H
    assert count(2, [("T", (0,)), ("S", (1,)), ("CZ", (0, 1))]) == 0       # monomial only
    assert count(3, [("H", (0,)), ("CNOT", (1, 2)), ("T", (0,))]) == 1     # 2q gate elsewhere does not split


def test_heisenberg_has_no_ancillas():
    task, _ = verify.load_task("lattice-evolution.heisenberg-10q-uncontrolled-t0.11-eps1e-3")
    assert task["max_ancillas"] == 0


@needs_baselines
def test_baselines_rebuild_byte_for_byte_from_their_recipes():
    baselines.rebuild()


def test_gate_only_cap_uses_the_worst_dense_share():
    import sys
    sys.path.insert(0, str(ROOT / "calibration"))
    import calibrate_caps
    # "H a; H b; CNOT a b" repeated attains the bound: 2 dense ops per 3 gates.
    gates = [["H", 0], ["H", 1], ["CNOT", 0, 1]] * 100
    assert verify.count_dense_ops(2, [(g[0], tuple(g[1:])) for g in gates]) == 200
    assert calibrate_caps.max_dense_ops(300, 2) >= 200
    # A lone H per qubit is all dense ops: the end closes one run per qubit.
    lone = [["H", q] for q in range(12)]
    assert verify.count_dense_ops(12, [(g[0], tuple(g[1:])) for g in lone]) == 12
    assert calibrate_caps.max_dense_ops(12, 12) == 12
    # The bound holds on random circuits.
    import random
    rng = random.Random(5)
    for _ in range(300):
        n = rng.randint(2, 6)
        circ = []
        for _ in range(rng.randint(1, 40)):
            if rng.random() < 0.4:
                a, b = rng.sample(range(n), 2)
                circ.append(("CNOT", (a, b)))
            else:
                circ.append((rng.choice(["H", "T", "S"]), (rng.randrange(n),)))
        assert verify.count_dense_ops(n, circ) <= calibrate_caps.max_dense_ops(len(circ), n)
    # The cap keeps the worst mix within budget and is stricter than the old half-and-half mix.
    spare, per_dense, per_mono, n = 30.0, 1e-3, 1e-6, 12
    cap = calibrate_caps.gate_cap_without_dense_cap(spare, per_dense, per_mono, n)
    d = calibrate_caps.max_dense_ops(cap, n)
    assert d * per_dense + (cap - d) * per_mono <= spare
    d1 = calibrate_caps.max_dense_ops(cap + 1, n)
    assert d1 * per_dense + (cap + 1 - d1) * per_mono > spare
    assert cap < int(spare / (0.5 * per_dense + 0.5 * per_mono))


def test_board_advancing_is_an_event_that_survives_being_beaten():
    base = [entry("base", 1000, 1000, 0)]
    a = entry("a", 980, 1000, 0)          # 2% better: a record, board-advancing, not significant
    tie = entry("tie", 980, 1000, 0)      # joins the frontier as a co-record without moving it
    b = entry("b", 900, 1000, 0)          # beats both
    levels, _ = frontier.replay(base, [a, tie, b], BAR)
    assert levels["a"]["board_advancing"] and levels["a"]["level"] == "valid"   # beaten, flag kept
    assert not levels["tie"]["board_advancing"]
    assert levels["b"]["board_advancing"] and levels["b"]["level"] == "significant_record"


def test_co_records_share_the_record_level():
    base = [entry("base", 1000, 1000, 0)]
    levels, _ = frontier.replay(base, [entry("a", 980, 1000, 0), entry("tie", 980, 1000, 0)], BAR)
    assert levels["a"]["level"] == levels["tie"]["level"] == "record"


def test_every_significant_record_is_board_advancing():
    import random
    rng = random.Random(14)
    for trial in range(300):
        base = [entry(f"b{i}", rng.randint(80, 120), rng.randint(80, 120), rng.randint(0, 2)) for i in range(2)]
        merged = [entry(f"m{i}", rng.randint(70, 120), rng.randint(70, 120), rng.randint(0, 2)) for i in range(8)]
        levels, _ = frontier.replay(base, merged, BAR)
        for sid, lv in levels.items():
            if lv["level"] == "significant_record":
                assert lv["board_advancing"], (trial, sid)


# --- spectral times, sectors and the stronger baselines ---

def test_every_task_time_follows_the_spectral_rule():
    import build_suite
    for t in SUITE["tasks"]:
        task, _ = verify.load_task(t["id"])
        H = hamiltonian_matrix(task["system_qubits"], [(p, c) for p, c in task["terms"]])
        ev = np.linalg.eigvalsh(H)
        assert task["t"] == build_suite.spectral_rule_time(ev) == float(f"{np.pi / (ev[-1] - ev[0]):.2g}")
        assert 2.9 < task["spectral_spread_t"] < 3.4  # the eigenphases span about half the circle


def test_ground_state_energies_are_in_the_physical_sector():
    want = {"hubbard_2x2_jw": -2.8284271247, "hubbard_1x4_jw": -2.8759428, "h2_sto3g_jw": -1.1372701747}
    for t in SUITE["tasks"]:
        task, _ = verify.load_task(t["id"])
        if task["model"] in want:
            assert task["ground_state_energy"] == pytest.approx(want[task["model"]], abs=1e-6)
            assert task["ground_state_sector"] == ("2 electrons, Sz = 0" if task["model"] == "h2_sto3g_jw"
                                                   else "4 electrons, Sz = 0")


def test_conserved_single_qubit_terms_are_found_only_where_they_commute():
    found = {t["id"]: bool(baselines.conserved_single_qubit_terms(verify.load_task(t["id"])[0]))
             for t in SUITE["tasks"]}
    hubbard = {i for i in found if "hubbard" in i}
    assert hubbard and all(found[i] for i in hubbard)          # the number operator commutes
    assert not any(found[i] for i in found if "heisenberg" in i)  # a disordered field does not


def test_heisenberg_field_does_not_commute_with_the_exchange():
    task, _ = verify.load_task(next(t["id"] for t in SUITE["tasks"] if "heisenberg" in t["id"]))
    n = task["system_qubits"]
    field = [(p, c) for p, c in task["terms"] if sum(ch != "I" for ch in p) == 1]
    rest = [(p, c) for p, c in task["terms"] if sum(ch != "I" for ch in p) == 2]
    F, R = hamiltonian_matrix(n, field), hamiltonian_matrix(n, rest)
    assert np.linalg.norm(F @ R - R @ F, ord=2) > 1.0


def test_multirate_threshold_belongs_to_the_multirate_variant_only(synth):
    task, _ = verify.load_task(SMOKE)
    with pytest.raises(ValueError):
        baselines.build_trotter_circuit(task, synth, steps=2, precision=1e-3, variant="trotter2-gridsynth-grouped",
                                        small_term_threshold=0.1)
    with pytest.raises(ValueError):
        baselines.build_trotter_circuit(task, synth, steps=2, precision=1e-3, variant="trotter2-gridsynth-multirate")


def test_parity_and_fanout_variants_apply_to_the_right_tasks():
    for t in SUITE["tasks"]:
        task, _ = verify.load_task(t["id"])
        assert baselines.applies_to("trotter2-gridsynth-fanout", task) == (task["controlled"] and task["max_ancillas"] > 0)
        assert baselines.applies_to("trotter2-gridsynth-parity", task) == (not task["controlled"] and task["max_ancillas"] > 1)


def test_parity_chunks_are_qubitwise_commuting_and_bounded():
    terms = [("ZZII", 1.0), ("IZZI", 1.0), ("ZIIZ", 1.0), ("XXII", 1.0), ("IIZZ", 1.0)]
    chunks = baselines.parity_chunks(terms, 2)
    assert all(len(c) <= 2 for c in chunks) and sum(len(c) for c in chunks) == len(terms)
    for c in chunks:
        for a in c:
            for b in c:
                assert baselines._qubitwise_commute(a[0], b[0])


def test_parity_variant_is_exact_on_the_smoke_task(synth):
    task, msha = verify.load_task(SMOKE)
    circ = baselines.build_trotter_circuit(task, synth, steps=12, precision=1e-5, variant="trotter2-gridsynth-parity")
    res = verify.verify_circuit(circ, task=task, manifest_sha256=msha)
    assert res["passed"] and res["resources"]["ancillas"] == task["max_ancillas"]


def test_conserved_terms_must_commute_with_each_other():
    # Z0 + X0 commutes with the rest (Z1 Z2 acts elsewhere), but Z0 and X0 do not commute
    # with each other, so applying them one after the other would not be exact.
    task = {"system_qubits": 3, "terms": [["ZII", 0.5], ["XII", 0.5], ["IZZ", 0.3]]}
    assert baselines.conserved_single_qubit_terms(task) == []
    ok = {"system_qubits": 2, "terms": [["ZI", 0.5], ["IZ", 0.5], ["ZZ", 1.0]]}
    assert [p for p, _ in baselines.conserved_single_qubit_terms(ok)] == ["ZI", "IZ"]


@pytest.mark.parametrize("method", [None, "trotter", {"tags": []}, {"name": " "}, {"name": "m", "tags": "trotter-product"},
                                    {"name": "m", "tags": ["not-a-tag"]}, {"name": "m", "tags": [5]}])
def test_method_must_name_itself_and_use_the_pinned_tags(tmp_path, valid_h2_circuit, method):
    text = verify.dumps_circuit(valid_h2_circuit["task_id"], valid_h2_circuit["n_qubits"], valid_h2_circuit["gates"])
    env = valid_envelope("tagged-entry", valid_h2_circuit, text)
    if method is None:
        env.pop("method")
    else:
        env["method"] = method
    d = write_submission(tmp_path, "tagged-entry", valid_h2_circuit, (json.dumps(env, indent=1) + "\n").encode())
    res = verify.verify_submission_dir(d)
    assert not res["passed"] and "method" in res["reason"]


def test_every_baseline_tag_is_in_the_vocabulary():
    for d in BASELINE_DIRS:
        tags = json.loads((d / "submission.json").read_text())["method"]["tags"]
        assert set(tags) <= set(SUITE["method_tags"]), d.name
