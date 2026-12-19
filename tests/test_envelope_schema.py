"""The vendored envelope schema: pinned, fully understood by the validator, and enforced by the verifier."""

import copy
import json

import pytest

import envelope_schema as E
import verify
from test_verifier import valid_envelope, write_submission


def test_the_vendored_schema_matches_its_pin_and_uses_only_known_keywords():
    schema = E.load()
    assert schema["title"] == "Common Challenge Submission Envelope"


def test_a_drifted_schema_is_refused(tmp_path, monkeypatch):
    (tmp_path / "PINS.json").write_text(json.dumps({"submission.schema.json": "0" * 64}))
    (tmp_path / "submission.schema.json").write_text((E.SCHEMAS / "submission.schema.json").read_text())
    monkeypatch.setattr(E, "SCHEMAS", tmp_path)
    with pytest.raises(E.SchemaError, match="does not match its pin"):
        E.load()


def test_an_unsupported_keyword_is_refused():
    with pytest.raises(E.SchemaError, match="unsupported"):
        E._check_keywords({"type": "object", "properties": {"a": {"oneOf": []}}})


@pytest.mark.parametrize("mutate, needle", [
    (lambda e: e.pop("provenance"), "$.provenance is required"),
    (lambda e: e.update(task_ids=["no-version"]), "$.task_ids[0] does not match"),
    (lambda e: e.update(authors=[]), "$.authors needs at least 1"),
    (lambda e: e["artifact"].update(sha256="xyz"), "$.artifact.sha256 does not match"),
    (lambda e: e["provenance"].update(agent_model=5), "$.provenance.agent_model must be of type string"),
    (lambda e: e.update(schema_version=1), "$.schema_version must be of type string"),
])
def test_schema_errors_are_specific(mutate, needle):
    env = {"schema_version": "0.1.0", "challenge_id": "ft.block-synthesis", "challenge_version": "0.1.0-draft",
           "track_id": "t", "task_ids": ["x@0.1.0-draft"], "submission_id": "s", "authors": ["@a"],
           "artifact": {"kind": "synthesis-circuit", "path": "circuit.txt", "sha256": "a" * 64},
           "provenance": {"source_repository": "r", "source_revision": "v"}}
    assert E.errors(env, E.load()) == []
    bad = copy.deepcopy(env)
    mutate(bad)
    assert any(needle in m for m in E.errors(bad, E.load()))


def test_the_verifier_refuses_an_envelope_that_breaks_the_schema(tmp_path):
    import baselines
    task, _ = verify.load_task(verify.load_suite()["smoke_task"])
    c = baselines.build_trotter_circuit(task, baselines.GridSynth(), steps=12, precision=1e-5,
                                        variant="trotter2-gridsynth", submission_id="x")
    text = verify.dumps_circuit(c["task_id"], c["n_qubits"], c["gates"])
    env = valid_envelope("schema-entry", c, text)
    env["provenance"]["agent_model"] = 5
    d = write_submission(tmp_path, "schema-entry", c, (json.dumps(env, indent=1) + "\n").encode())
    res = verify.verify_submission_dir(d)
    assert not res["passed"] and "envelope schema" in res["reason"]
