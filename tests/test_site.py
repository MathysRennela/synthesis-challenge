"""The board build: pages, escaping, levels and exports, on a small synthetic repository."""

import csv
import io
import json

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


def no_baselines():
    """The suite without its baseline list, for synthetic trees that hold no baselines."""
    real = verify.load_suite()
    return pytest.MonkeyPatch.context(), dict(real, baselines=[])


@pytest.fixture(scope="module")
def built(tmp_path_factory, smoke_circuit):
    ctx, suite = no_baselines()
    with ctx as mp:  # patched for this build only, never for the other tests
        mp.setattr(verify, "load_suite", lambda: suite)
        return _built(tmp_path_factory, smoke_circuit)


def _built(tmp_path_factory, smoke_circuit):
    root = tmp_path_factory.mktemp("repo")
    add(root, "alpha-entry", smoke_circuit)
    add(root, "evil-entry", smoke_circuit, authors=("<script>alert(1)</script>", "=cmd|' /C calc'!A0"))
    add(root, "broken-entry", smoke_circuit, tamper=True)
    out = tmp_path_factory.mktemp("site")
    board = build.build(out, root=root)
    return out, board


def test_every_page_and_export_is_written(built):
    out, board = built
    for rel in ("index.html", "rules.html", "significant-records.html", "fieldnotes.html", "references.html", "404.html",
                "style.css", "favicon.svg", "og-image.png", "leaderboard.json", "leaderboard.csv", "stats.json",
                "feed.xml", "sitemap.xml", "robots.txt", "llms.txt", ".nojekyll"):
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
    assert "index.html" in sitemap and "fieldnotes.html" in sitemap and "404.html" not in sitemap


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


def test_a_build_outside_git_falls_back_to_id_order(tmp_path, smoke_circuit, monkeypatch):
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    add(root, "beta-entry", smoke_circuit)
    add(root, "alpha-entry", smoke_circuit)
    board = build.build(tmp_path / "site", root=root)
    assert board["merged_order"] == ["alpha-entry", "beta-entry"]


def test_the_build_fails_without_its_baselines(tmp_path, smoke_circuit):
    root = tmp_path / "repo"
    add(root, "alpha-entry", smoke_circuit)
    with pytest.raises(ValueError, match="baselines missing"):
        build.build(tmp_path / "site", root=root)


def test_merge_order_follows_main_not_branch_commit_dates(tmp_path, smoke_circuit, monkeypatch):
    import subprocess
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    root.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.org", "HOME": str(tmp_path), "PATH": __import__("os").environ["PATH"]}
    def git(*a, date=None):
        e = dict(env, **({"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date} if date else {}))
        subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, env=e)
    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "start", date="2026-01-01T00:00:00")
    git("checkout", "-q", "-b", "pr2")
    add(root, "late-entry", smoke_circuit)
    git("add", "-A")
    git("commit", "-q", "-m", "backdated", date="2026-01-02T00:00:00")  # a date the contributor chose
    git("checkout", "-q", "main")
    add(root, "first-entry", smoke_circuit)
    git("add", "-A")
    git("commit", "-q", "-m", "first", date="2026-02-01T00:00:00")
    git("merge", "-q", "--no-ff", "pr2", "-m", "merge pr2", date="2026-03-01T00:00:00")
    board = site_data.load_board(root)
    assert board["merged_order"] == ["first-entry", "late-entry"]


def test_a_malformed_but_accepted_envelope_does_not_break_the_build(tmp_path, smoke_circuit, monkeypatch):
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    add(root, "odd-tags", smoke_circuit)
    p = root / "submissions" / "odd-tags" / "submission.json"
    env = json.loads(p.read_text()); env["method"] = {"name": "m", "tags": 5}
    p.write_text(json.dumps(env) + "\n")
    (root / "submissions" / "deep").mkdir()
    (root / "submissions" / "deep" / "submission.json").write_text("[" * 100000 + "]" * 100000)
    (root / "submissions" / "deep" / "circuit.txt").write_text("x\n")
    board = build.build(tmp_path / "site", root=root)
    assert board["entries"]["odd-tags"]["level"] == "invalid"  # the verifier refuses non-list tags
    assert board["entries"]["deep"]["level"] == "invalid"


def test_rules_show_the_bar_as_a_percentage(built):
    out, board = built
    rules = (out / "rules.html").read_text()
    assert "at least 5%" in rules and "at least 0.05" not in rules
    assert "<h2>T-depth</h2>" in rules and "submitted gate order" in rules
    assert "<h2>Verified badges</h2>" in rules and "error-headroom" in rules and "verified-current" not in rules
    assert "<p>.</p>" not in rules and ".." not in rules.split("Evolution times")[-1][:400]


def test_missing_values_render_as_a_dash():
    import site_pages
    assert site_pages.num(None) == "-" and site_pages.num(1234) == "1,234"
    assert site_pages.percent("0.05") == "5%" and site_pages.percent("0.125") == "12.5%"


def test_submit_template_is_canonical_json():
    import json
    import pathlib
    import re
    text = (pathlib.Path(__file__).resolve().parent.parent / "SUBMIT.md").read_text()
    block = re.search(r"```json\n(.*?)\n```", text, re.S).group(1)
    assert block == json.dumps(json.loads(block), indent=1, ensure_ascii=False)


def test_verified_badges_awarded_and_withheld():
    base_receipt = {
        "passed": True,
        "error": {"epsilon_target": 1e-3, "achieved_error": 5e-4, "numerical_upper_bound": 5.1e-4,
                  "ancilla_leakage": 0.0},
        "resources": {"ancillas": 0},
    }
    assert site_data.compute_badges(base_receipt) == ["error-headroom", "zero-ancilla"]
    # Passing re-verification is what `passed` says; there is no badge for it.
    assert "verified-current" not in site_data.BADGE_INFO
    # Invalid receipt earns zero badges.
    assert site_data.compute_badges({**base_receipt, "passed": False}) == []
    # error-headroom reads the bound pass/fail uses (error plus margin), not the bare error:
    # an achieved error under 0.98 eps whose bound is over it earns nothing.
    tight = {**base_receipt, "error": {"epsilon_target": 1e-3, "achieved_error": 0.97e-3,
                                       "numerical_upper_bound": 0.99e-3, "ancilla_leakage": 0.0}}
    assert "error-headroom" not in site_data.compute_badges(tight)
    edge = {**base_receipt, "error": {"epsilon_target": 1e-3, "achieved_error": 0.9e-3,
                                      "numerical_upper_bound": 0.98e-3, "ancilla_leakage": 0.0}}
    assert "error-headroom" in site_data.compute_badges(edge)
    no_bound = {**base_receipt, "error": {"epsilon_target": 1e-3, "achieved_error": 1e-4}}
    assert "error-headroom" not in site_data.compute_badges(no_bound)
    # Positive ancillas earn clean-ancilla only when leakage <= 1e-12.
    clean = {**base_receipt, "resources": {"ancillas": 2},
             "error": {**base_receipt["error"], "ancilla_leakage": 1e-13}}
    assert "clean-ancilla" in site_data.compute_badges(clean)
    assert "zero-ancilla" not in site_data.compute_badges(clean)
    leaky = {**clean, "error": {**base_receipt["error"], "ancilla_leakage": 1e-8}}
    assert "clean-ancilla" not in site_data.compute_badges(leaky)


def test_badges_from_a_real_receipt_use_its_upper_bound(smoke_circuit):
    text = verify.dumps_circuit(smoke_circuit["task_id"], smoke_circuit["n_qubits"], smoke_circuit["gates"])
    r = verify.verify_circuit_bytes(text.encode(), submission_id="x")
    assert r["passed"]
    err = r["error"]
    assert ("error-headroom" in site_data.compute_badges(r)) == (
        err["numerical_upper_bound"] <= site_data.HEADROOM_RATIO * err["epsilon_target"])


def test_tag_filter_badges_regime_notes_and_fieldnotes(tmp_path, smoke_circuit, monkeypatch):
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    add(root, "alpha-entry", smoke_circuit)
    # Declare training_regime on alpha-entry
    p = root / "submissions" / "alpha-entry" / "submission.json"
    env = json.loads(p.read_text())
    env["training_regime"] = "general"
    p.write_text(json.dumps(env, indent=1) + "\n")
    # Entry write-up with hostile HTML + orphan note for missing submission
    (root / "notes").mkdir()
    (root / "notes" / "alpha-entry.md").write_text("# Method\n\nUsed **Trotter** <script>alert(2)</script>\n")
    (root / "notes" / "ghost-entry.md").write_text("Orphan note for missing entry.\n")
    # Fieldnote with frontmatter + hostile HTML
    (root / "fieldnotes").mkdir()
    (root / "fieldnotes" / "2026-04-01-qdrift.md").write_text(
        "---\n"
        'title: "qDRIFT attempt <img src=x onerror=alert(3)>"\n'
        'date: "2026-04-01"\n'
        'author: "@alice"\n'
        f'task: "{SMOKE}"\n'
        "---\n\n"
        "Abandoned due to **high T-count** <script>alert(4)</script>.\n"
    )
    out = tmp_path / "site"
    build.build(out, root=root)

    # Task page: tag filter bar, data-tags, badge chips, untouched frontier
    task_html = (out / "tasks" / f"{SMOKE}.html").read_text()
    assert "class=tagfilter" in task_html and "data-tag='trotter-product'" in task_html
    assert "data-tags='trotter-product'" in task_html
    assert "class='badge'" in task_html

    # Entry page: badges, self-reported training_regime, escaped write-up
    entry_html = (out / "entries" / "alpha-entry.html").read_text()
    assert "<h2>Verified badges</h2>" in entry_html
    assert "general (self-reported)" in entry_html
    assert "<h2>Write-up</h2>" in entry_html and "<b>Trotter</b>" in entry_html
    assert "<script>alert(2)</script>" not in entry_html

    # Fieldnotes page: rendered & escaped; orphan note does not create a page or crash
    fn_html = (out / "fieldnotes.html").read_text()
    assert "qDRIFT attempt" in fn_html and "<b>high T-count</b>" in fn_html
    assert "<img src=x" not in fn_html and "<script>alert(4)</script>" not in fn_html
    assert not (out / "entries" / "ghost-entry.html").exists()

    # leaderboard.json exports badges, method_tags, and training_regime
    lb = json.loads((out / "leaderboard.json").read_text())
    row = next(r for r in lb["entries"] if r["submission_id"] == "alpha-entry")
    assert "verified-current" not in row["badges"] and "zero-ancilla" in row["badges"]
    assert row["method_tags"] == ["trotter-product"]
    assert row["training_regime"] == "general"


def test_hostile_tags_are_escaped_in_the_filter_and_pills(tmp_path, smoke_circuit, monkeypatch):
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    add(root, "alpha-entry", smoke_circuit)
    add(root, "hostile-tags", smoke_circuit)
    hostile = ["x' onmouseover='alert(1)", '"><script>alert(5)</script>', "a>b<c", "q\"uote"]
    p = root / "submissions" / "hostile-tags" / "submission.json"
    env = json.loads(p.read_text())
    env["method"]["tags"] = ["trotter-product", *hostile]
    p.write_text(json.dumps(env, indent=1) + "\n")
    out = tmp_path / "site"
    board = build.build(out, root=root)
    assert board["entries"]["hostile-tags"]["level"] == "invalid"  # not in the vocabulary
    html_text = (out / "tasks" / f"{SMOKE}.html").read_text()
    row = next(r for r in html_text.split("<tr") if "hostile-tags.html" in r)
    # The data-tags attribute stays one single-quoted attribute: every quote is an entity.
    attr = row.split("data-tags='", 1)[1].split("'", 1)[0]
    assert attr == ("trotter-product x&#x27; onmouseover=&#x27;alert(1) &quot;&gt;&lt;script&gt;alert(5)&lt;/script&gt; "
                    "a&gt;b&lt;c q&quot;uote")
    assert "onmouseover='" not in html_text and "<script>alert(5)" not in html_text and "a>b<c" not in html_text
    # Each pill holds its tag as text.
    assert "<span class=tagpill>&quot;&gt;&lt;script&gt;alert(5)&lt;/script&gt;</span>" in row
    assert "<span class=tagpill>x&#x27; onmouseover=&#x27;alert(1)</span>" in row
    # Only vocabulary tags become filter buttons.
    bar = html_text.split("class=tagfilter", 1)[1].split("</div>", 1)[0]
    assert "data-tag='trotter-product'" in bar and "onmouseover" not in bar and "script" not in bar


def test_fieldnote_with_repeated_or_case_variant_keys_is_not_rendered(tmp_path, smoke_circuit, monkeypatch):
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    add(root, "alpha-entry", smoke_circuit)
    fdir = root / "fieldnotes"
    fdir.mkdir()
    (fdir / "2026-04-01-spoof.md").write_text('---\ntitle: "Spoofed"\nauthor: "@attacker"\nAuthor: "@victim"\n---\n\nx\n')
    (fdir / "2026-04-02-dup.md").write_text('---\ntitle: "Doubled"\nauthor: "@a"\nauthor: "@victim"\n---\n\nx\n')
    (fdir / "2026-04-03-case.md").write_text('---\ntitle: "Cased"\nAuthor: "@victim"\n---\n\nx\n')
    (fdir / "2026-04-04-ok.md").write_text('---\ntitle: "Fine"\nauthor: "Alice"\n---\n\nok\n')
    board = site_data.load_board(root)
    assert [fn["slug"] for fn in board["fieldnotes"]] == ["2026-04-04-ok"]
    assert board["fieldnotes"][0]["meta"]["author"] == "@alice"
    out = tmp_path / "site"
    build.build(out, root=root)
    fn_html = (out / "fieldnotes.html").read_text()
    assert "victim" not in fn_html and "Spoofed" not in fn_html and "Fine" in fn_html


@pytest.mark.parametrize("md, html_out", [
    ("[**](https://e.com/a**)", '<p><a href="https://e.com/a**" rel="nofollow ugc">**</a></p>'),
    ("**a `b** c`", "<p>**a <code>b** c</code></p>"),
    ("**x** `**y**` [**z**](https://e.com/?a=1&b=2)",
     '<p><b>x</b> <code>**y**</code> <a href="https://e.com/?a=1&amp;b=2" rel="nofollow ugc"><b>z</b></a></p>'),
    ('[t](https://e.com/"onmouseover=x)', '<p><a href="https://e.com/&quot;onmouseover=x" rel="nofollow ugc">t</a></p>'),
    ("[t](javascript:alert(1))", "<p>[t](javascript:alert(1))</p>"),
])
def test_inline_markdown_is_well_nested(md, html_out):
    import re
    import site_render
    got = site_render.md_to_html(md)
    assert got == html_out
    stack = []
    for close, tag in re.findall(r"<(/?)([a-z]+)[^>]*>", got):
        if close:
            assert stack and stack.pop() == tag, got
        else:
            stack.append(tag)
    assert not stack


def test_board_receipt_cache_reuses_and_invalidates(tmp_path, smoke_circuit, monkeypatch):
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    cache = tmp_path / "memo"
    add(root, "alpha-entry", smoke_circuit)
    calls = []
    real_verify = verify.verify_submission_dir
    monkeypatch.setattr(verify, "verify_submission_dir", lambda d: calls.append(d.name) or real_verify(d))

    b1 = site_data.load_board(root, cache_dir=cache, jobs=1)
    assert calls == ["alpha-entry"] and b1["entries"]["alpha-entry"]["receipt"]["passed"]

    calls.clear()
    b2 = site_data.load_board(root, cache_dir=cache, jobs=1)
    assert calls == [] and b2["entries"]["alpha-entry"]["receipt"]["passed"]
    # A hit is the fresh receipt, key order included (the pages render in that order).
    fresh, hit = b1["entries"]["alpha-entry"]["receipt"], b2["entries"]["alpha-entry"]["receipt"]
    assert hit == fresh and list(hit) == list(fresh)
    assert list(hit["resources"]) == list(fresh["resources"])

    # A different numpy, scipy or Python invalidates the memo.
    real_env = site_data._memo_environment
    monkeypatch.setattr(site_data, "_memo_environment", lambda r: {**real_env(r), "numpy": "0.0.0"})
    site_data.load_board(root, cache_dir=cache, jobs=1)
    assert calls == ["alpha-entry"]
    monkeypatch.setattr(site_data, "_memo_environment", real_env)

    # A memo file whose receipt does not match the current inputs is never served.
    calls.clear()
    for f in cache.glob("*.json"):
        data = json.loads(f.read_text())
        data["evaluator_sha256"] = {"verify/verify.py": "0" * 64}
        f.write_text(json.dumps(data))
    site_data.load_board(root, cache_dir=cache, jobs=1)
    assert calls == ["alpha-entry"]
    calls.clear()

    # Changing verifier hashes invalidates the cache.
    orig_hashes = verify.verifier_hashes()
    monkeypatch.setattr(verify, "verifier_hashes", lambda: {**orig_hashes, "verify/verify.py": "0" * 64})
    b3 = site_data.load_board(root, cache_dir=cache, jobs=1)
    assert calls == ["alpha-entry"] and b3["entries"]["alpha-entry"]["receipt"]["passed"]


def test_target_unitary_is_cached_and_read_only():
    task, _ = verify.load_task(SMOKE)
    u1 = verify.target_unitary(task)
    u2 = verify.target_unitary(task)
    assert u1 is u2 and not u1.flags.writeable


def test_branch_commit_dates_never_reach_the_board(tmp_path, smoke_circuit, monkeypatch):
    """Only main's first-parent merge times are read; a PR branch's own (backdatable) dates are not."""
    import subprocess
    monkeypatch.setattr(verify, "load_suite", lambda s=no_baselines()[1]: s)
    root = tmp_path / "repo"
    root.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.org", "HOME": str(tmp_path), "PATH": __import__("os").environ["PATH"]}

    def git(*a, date=None):
        e = dict(env, **({"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date} if date else {}))
        subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, env=e)

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "start", date="2026-01-01T00:00:00Z")
    git("checkout", "-q", "-b", "pr-a")
    add(root, "pr-a", smoke_circuit)
    git("add", "-A")
    git("commit", "-q", "-m", "pr-a circuit", date="2026-01-02T09:00:00Z")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "pr-a", "-m", "merge a", date="2026-01-02T10:00:00Z")
    git("checkout", "-q", "-b", "pr-b")
    add(root, "pr-b", smoke_circuit)
    git("add", "-A")
    git("commit", "-q", "-m", "pr-b circuit, backdated", date="2026-01-01T12:00:00Z")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "pr-b", "-m", "merge b", date="2026-01-04T10:00:00Z")

    board = site_data.load_board(root)
    assert board["merged_order"] == ["pr-a", "pr-b"]
    ea, eb = board["entries"]["pr-a"], board["entries"]["pr-b"]
    assert ea["merged_at"] == "2026-01-02T10:00:00Z" and eb["merged_at"] == "2026-01-04T10:00:00Z"
    assert "circuit_changed_at" not in ea and "circuit_changed_at" not in eb


def test_social_share_card_and_analytics_disabled(built):
    import struct
    import site_render

    out, _ = built
    png = (out / "og-image.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert png[12:16] == b"IHDR"
    w, h = struct.unpack(">II", png[16:24])
    assert (w, h) == (1200, 630)

    index = (out / "index.html").read_text()
    img_url = f"{site_render.SITE_URL}/og-image.png"
    assert f'<meta property=og:image content="{img_url}">' in index
    assert '<meta property=og:image:width content="1200">' in index
    assert '<meta property=og:image:height content="630">' in index
    assert "<meta name=twitter:card content=summary_large_image>" in index
    assert f'<meta name=twitter:image content="{img_url}">' in index
    assert site_render.PLAUSIBLE_SCRIPT_SRC is None
    assert "plausible" not in index.lower()

