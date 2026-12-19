"""The board build: pages, escaping, levels and exports, on a small synthetic repository."""

import csv
import io
import json
import shutil

import pytest

import baselines
import build
import site_data
import verify
from test_verifier import SMOKE, valid_envelope


@pytest.fixture(scope="module")
def smoke_circuit():
    task, _ = verify.load_task(SMOKE)
    return baselines.build_trotter_circuit(task, baselines.GridSynth(), steps=12, precision=1e-5,
                                           variant="trotter2-gridsynth", submission_id="x")


def add(root, sid, circuit, authors=("@someone",), tamper=False):
    d = root / "submissions" / sid
    d.mkdir(parents=True)
    text = verify.dumps_circuit(circuit["task_id"], circuit["n_qubits"], circuit["gates"])
    (d / "circuit.txt").write_text(text if not tamper else text.replace("CNOT 0 1", "CNOT 1 0", 1))
    env = valid_envelope(sid, circuit, text)
    env["authors"] = list(authors)
    (d / "submission.json").write_text(json.dumps(env, indent=1) + "\n")


@pytest.fixture(scope="module")
def built(tmp_path_factory, smoke_circuit):
    root = tmp_path_factory.mktemp("repo")
    add(root, "alpha-entry", smoke_circuit)
    add(root, "evil-entry", smoke_circuit, authors=("<script>alert(1)</script>", "=cmd|' /C calc'!A0"))
    add(root, "broken-entry", smoke_circuit, tamper=True)
    times = {s: {"pr": i + 1, "merged_at": f"2026-12-2{i}T10:00:00Z", "circuit_changed_at": f"2026-12-2{i}T09:00:00Z"}
             for i, s in enumerate(["alpha-entry", "evil-entry", "broken-entry"])}
    out = tmp_path_factory.mktemp("site")
    board = build.build(out, root=root, times=times)
    return out, board


def test_every_page_and_export_is_written(built):
    out, board = built
    for rel in ("index.html", "rules.html", "significant-records.html", "references.html", "404.html",
                "style.css", "favicon.svg", "leaderboard.json", "leaderboard.csv", "stats.json", "feed.xml",
                "sitemap.xml", "robots.txt", "llms.txt", ".nojekyll"):
        assert (out / rel).is_file(), rel
    for tid in board["tasks"]:
        assert (out / "tasks" / f"{tid}.html").is_file()
    for sid in ("alpha-entry", "evil-entry", "broken-entry"):
        assert (out / "entries" / f"{sid}.html").is_file() and (out / "receipts" / f"{sid}.json").is_file()


def test_levels_come_from_the_verifier(built):
    _, board = built
    e = board["entries"]
    assert e["alpha-entry"]["receipt"]["passed"] and e["alpha-entry"]["level"] in ("valid", "record")
    assert not e["broken-entry"]["receipt"]["passed"] and e["broken-entry"]["level"] == "invalid"
    assert e["evil-entry"]["level"] == "invalid" and "author" in e["evil-entry"]["receipt"]["reason"]
    # An entry rejected before its task loaded is still listed on its declared task.
    smoke = board["tasks"][SMOKE]
    assert {x["id"] for x in smoke["submissions"]} == {"alpha-entry", "evil-entry", "broken-entry"}
    # The smoke task never has significant records.
    assert all(x["level"] != "significant_record" for x in e.values())


def test_submitted_strings_are_escaped_everywhere(built):
    out, _ = built
    for p in out.rglob("*.html"):
        assert "<script>alert(1)" not in p.read_text(), p
    rows = list(csv.DictReader(io.StringIO((out / "leaderboard.csv").read_text())))
    evil = next(r for r in rows if r["submission_id"] == "evil-entry")
    assert not evil["authors"].startswith(("=", "+", "-", "@"))


def test_exports_are_consistent_with_the_board(built):
    out, board = built
    data = json.loads((out / "leaderboard.json").read_text())
    assert data["draft"] is (board["suite"].get("status") != "frozen")
    assert {r["submission_id"] for r in data["entries"]} == {"alpha-entry", "evil-entry", "broken-entry"}
    stats = json.loads((out / "stats.json").read_text())
    assert stats["submissions"] == 3 and stats["valid_submissions"] == 1  # the malformed author is refused
    sitemap = (out / "sitemap.xml").read_text()
    assert "index.html" in sitemap and "404.html" not in sitemap


def test_every_page_carries_the_draft_banner_until_freeze(built):
    out, board = built
    if board["suite"].get("status") == "frozen":
        pytest.skip("the suite is frozen")
    for p in out.rglob("*.html"):
        assert "class=draftbar" in p.read_text(), p


def test_pages_stay_small(built):
    out, _ = built
    for p in out.rglob("*.html"):
        assert p.stat().st_size < 200_000, p


def test_a_merged_entry_without_times_is_refused(tmp_path, smoke_circuit):
    root = tmp_path / "repo"
    add(root, "alpha-entry", smoke_circuit)
    with pytest.raises(ValueError):
        site_data.load_board(root, times={"other": {"merged_at": "2026-12-20T10:00:00Z",
                                                    "circuit_changed_at": "2026-12-20T09:00:00Z"}})


def test_a_local_build_without_times_still_builds(tmp_path, smoke_circuit):
    root = tmp_path / "repo"
    add(root, "alpha-entry", smoke_circuit)
    board = build.build(tmp_path / "site", root=root)
    assert not board["timed"] and board["merged_order"] == ["alpha-entry"]
    shutil.rmtree(tmp_path / "site")
