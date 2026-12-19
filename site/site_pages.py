"""The board's pages: home, one page per task, one per entry, rules and the significant-records log.

Every string that comes from a submission (authors, method, tags, provenance)
is escaped here, and every URL from one goes through safe_url. Figures shown as
ranked are the verifier's; anything the envelope declares is labelled
self-reported.
"""

import html
import json
from fractions import Fraction

from site_charts import running_best_svg
from site_data import BADGE_INFO, best
from site_render import REPO, SITE_URL, authors_compact, authors_html, draft_banner, head, md_to_html, page_footer, \
    page_hero, safe_url

LEVEL_TEXT = {"invalid": "invalid", "valid": "valid", "record": "record", "significant_record": "significant record"}


def esc(s):
    return html.escape(str(s), quote=True)


def num(v):
    if v is None:
        return "-"
    return f"{v:,}" if isinstance(v, int) else esc(v)


def percent(bar):
    """The significance bar, an exact decimal string such as "0.05", as "5%"."""
    return f"{float(Fraction(bar)) * 100:g}%"


def level_chip(e):
    if e["baseline"]:
        if e["level"] == "invalid":
            return "<span class='lvl baseline'>baseline</span> <span class='lvl invalid'>invalid</span>"
        return "<span class='lvl baseline'>baseline</span>" + (
            " <span class='lvl record'>record</span>" if e["level"] == "record" else "")
    return f"<span class='lvl {esc(e['level'])}'>{esc(LEVEL_TEXT[e['level']])}</span>" + (
        " <span class=adv title='moved the Pareto frontier when it merged'>&#9650; board-advancing</span>"
        if e.get("board_advancing") else "")


def badge_chips(e):
    out = []
    for slug in e.get("badges") or []:
        label, title = BADGE_INFO.get(slug, (slug, slug))
        out.append(f"<span class='badge' title='{esc(title)}'>{esc(label)}</span>")
    return " ".join(out)


def _entry_tags(e):
    env = e.get("envelope") or {}
    method = env.get("method") if isinstance(env.get("method"), dict) else {}
    tags = method.get("tags") if isinstance(method.get("tags"), list) else []
    return [str(t) for t in tags if isinstance(t, str) and t.strip()]


def task_href(tid, rel=""):
    return f"{rel}tasks/{esc(tid)}.html"


def entry_href(sid, rel=""):
    return f"{rel}entries/{esc(sid)}.html"


def _shell(title, path, lead, status, rel, description=None):
    return [head(f"{title} | Synthesis Challenge" if title != "Synthesis Challenge" else title, rel=rel,
                 path=path, description=description), draft_banner(status), page_hero(esc(title), lead, rel)]


def _close(rel=""):
    return "</main>" + page_footer(rel) + "</body></html>"


def entry_row(e, rel="", *, show_tags=False):
    r = e["receipt"]
    res = r.get("resources") or {}
    env = e["envelope"]
    authors = env.get("authors") if isinstance(env.get("authors"), list) else []
    tags = _entry_tags(e)
    ratio = ""
    if r.get("error") and r["error"].get("achieved_error") is not None:
        ratio = f"{r['error']['achieved_error'] / r['error']['epsilon_target']:.3f}"
    badges = badge_chips(e)
    lvl_cell = level_chip(e) + (f" {badges}" if badges else "")
    tag_attr = f" data-tags='{esc(' '.join(tags))}'" if show_tags else ""
    tag_cell = (f"<td>{''.join(f'<span class=tagpill>{esc(t)}</span>' for t in tags) or '-'}</td>"
                if show_tags else "")
    return (f"<tr{tag_attr}>"
            f"<td><a href='{entry_href(e['id'], rel)}'>{esc(e['id'])}</a></td>"
            f"<td>{lvl_cell}</td>"
            f"<td class=num>{num(res.get('t_count', '-'))}</td>"
            f"<td class=num>{num(res.get('t_depth', '-'))}</td>"
            f"<td class=num>{num(res.get('ancillas', '-'))}</td>"
            f"<td class=num>{num(res.get('cnot_count', '-'))}</td>"
            f"<td class=num>{ratio}</td>"
            f"{tag_cell}"
            f"<td>{authors_compact([str(a) for a in authors])}</td>"
            "</tr>")


TABLE_HEAD = ("<table class=board><thead><tr><th>Entry</th><th>Level</th><th class=num>T-count</th>"
              "<th class=num>T-depth</th><th class=num>Ancillas</th><th class=num>CNOTs</th>"
              "<th class=num>&epsilon;<sub>op</sub>/&epsilon;</th><th>Authors</th></tr></thead><tbody>")

TAGGED_TABLE_HEAD = ("<table class=board data-filterable><thead><tr><th>Entry</th><th>Level</th><th class=num>T-count</th>"
                     "<th class=num>T-depth</th><th class=num>Ancillas</th><th class=num>CNOTs</th>"
                     "<th class=num>&epsilon;<sub>op</sub>/&epsilon;</th><th>Method tags</th><th>Authors</th></tr></thead><tbody>")

TAG_FILTER_SCRIPT = (
    "<script>(function(){var bar=document.querySelector('.tagfilter'),"
    "tbl=document.querySelector('table[data-filterable]');if(!bar||!tbl)return;"
    "bar.addEventListener('click',function(ev){var b=ev.target.closest('button[data-tag]');"
    "if(!b)return;var tag=b.getAttribute('data-tag');"
    "bar.querySelectorAll('button').forEach(function(x){x.classList.toggle('active',x===b);});"
    "tbl.querySelectorAll('tbody tr').forEach(function(tr){"
    "var ts=(tr.getAttribute('data-tags')||'').split(' ').filter(Boolean);"
    "tr.hidden=!!tag&&ts.indexOf(tag)===-1;});});})();</script>"
)


def home_page(board):
    suite = board["suite"]
    status = suite.get("status")
    P = _shell("Synthesis Challenge", "", "Cheaper fault-tolerant circuits for Hamiltonian evolution. Every entry is "
               "a Clifford+T circuit, checked by a static verifier to &epsilon; = 10<sup>&minus;3</sup> and ranked on "
               "its task's Pareto frontier of T-count, T-depth and ancillas.", status, "")
    P.append("<main class=wrap>")
    for track, desc in suite["tracks"].items():
        P.append(f"<h2>{esc(track)}</h2><p>{esc(desc)}</p><div class=taskgrid>")
        for tid, tb in board["tasks"].items():
            if tb["meta"]["track"] != track:
                continue
            task = tb["task"]
            n_sig = sum(1 for e in tb["submissions"] if e["level"] == "significant_record")
            role = "smoke test, not ranked" if task["role"] != "scored" else "scored"
            P.append("<div class=taskcard>"
                     f"<h3><a href='{task_href(tid)}'>{esc(tid.split('.', 1)[1])}</a></h3>"
                     f"<p>{esc(task['description'])}</p>"
                     "<dl class=facts>"
                     f"<dt>Role</dt><dd>{role}</dd>"
                     f"<dt>t</dt><dd>{esc(task['t'])}</dd>"
                     f"<dt>Best T-count</dt><dd>{num(best(tb, 't_count'))}</dd>"
                     f"<dt>Best T-depth</dt><dd>{num(best(tb, 't_depth'))}</dd>"
                     f"<dt>Entries</dt><dd>{len(tb['submissions'])} submitted, {len(tb['baselines'])} baselines</dd>"
                     f"<dt>Significant records</dt><dd>{n_sig}</dd>"
                     "</dl></div>")
        P.append("</div>")
    recent = [board["entries"][s] for s in reversed(board["merged_order"])][:8]
    P.append("<h2>Recently added</h2>")
    if recent:
        P.append(TABLE_HEAD + "".join(entry_row(e) for e in recent) + "</tbody></table>")
    else:
        P.append(f"<p>No submissions yet. The baselines are on each task's page; see "
                 f"<a href='{REPO}/SUBMIT.md'>how to submit</a>.</p>")
    P.append(_close())
    return "\n".join(P)


def task_page(board, tid):
    tb = board["tasks"][tid]
    task = tb["task"]
    suite = board["suite"]
    status = suite.get("status")
    rel = "../"
    all_entries = tb["baselines"] + list(reversed(tb["submissions"]))
    ents = {e["id"]: e for e in all_entries}
    P = _shell(tid.split(".", 1)[1], f"tasks/{tid}.html", esc(task["description"]), status, rel)
    P.append("<main class=wrap>")
    P.append("<h2>Task</h2><dl class=facts>"
             f"<dt>Task id</dt><dd><code>{esc(tid)}</code></dd>"
             f"<dt>Track</dt><dd>{esc(task['track'])}</dd>"
             f"<dt>Operation</dt><dd>{'controlled ' if task['controlled'] else ''}e<sup>&minus;iHt</sup>, "
             f"t = {esc(task['t'])}, &epsilon; = {esc(task['epsilon'])}</dd>"
             f"<dt>Target qubits</dt><dd>{task['target_qubits']}</dd>"
             f"<dt>Caps</dt><dd>{task['max_ancillas']} ancillas, {task['max_gates']:,} gates, "
             f"{task['max_dense_ops']:,} dense ops</dd>"
             f"<dt>Ground state</dt><dd>{esc(task['ground_state_energy'])} ({esc(task.get('ground_state_sector', 'lowest over the full space'))})</dd>"
             f"<dt>Scenario</dt><dd>{esc(task.get('scenario') or 'none stated')}</dd>"
             f"<dt>Task file</dt><dd><a href='{REPO}/suite/tasks/{esc(tid)}.json'>suite/tasks/{esc(tid)}.json</a>"
             "</dd></dl>")
    if task["role"] != "scored":
        P.append("<p><b>Smoke test:</b> entries here are verified and listed, but this task has no significant "
                 "records.</p>")
    P.append("<h2>Pareto frontier</h2><p>No listed entry is at least as good on all of T-count, T-depth and "
             "ancillas and better on one. Ties are co-records.</p>")
    P.append(TABLE_HEAD + "".join(entry_row(ents[s], rel) for s in tb["frontier"]) + "</tbody></table>")
    P.append("<h2>By ancilla budget</h2><div class=cells>")
    for k, ids in sorted(tb["cells"].items()):
        P.append(f"<details{' open' if k == 0 else ''}><summary>ancillas &le; {k}: {len(ids)} on the "
                 f"frontier</summary>{TABLE_HEAD}{''.join(entry_row(ents[s], rel) for s in ids)}</tbody></table>"
                 "</details>")
    P.append("</div>")
    P.append("<h2>Best T-count after each merge</h2>" + (running_best_svg(tb) if any(e["receipt"].get("passed") for e in tb["submissions"]) else
             "<p>No merged submissions yet: the baselines set the bar.</p>"))
    vocab = suite.get("method_tags") or {}
    present_tags = sorted({t for e in all_entries for t in _entry_tags(e) if t in vocab})
    P.append("<h2>All entries</h2>")
    if present_tags:
        btns = ["<button type=button class=active data-tag=''>All</button>"]
        for t in present_tags:
            btns.append(f"<button type=button data-tag='{esc(t)}' title='{esc(vocab[t])}'>{esc(t)}</button>")
        P.append("<div class=tagfilter aria-label='Filter entries by method tag'>"
                 "<span>Filter by tag:</span>" + "".join(btns) + "</div>")
    P.append(TAGGED_TABLE_HEAD + "".join(entry_row(e, rel, show_tags=True) for e in all_entries) + "</tbody></table>")
    if present_tags:
        P.append(TAG_FILTER_SCRIPT)
    P.append(_close(rel))
    return "\n".join(P)


def entry_page(board, sid):
    e = board["entries"][sid]
    r = e["receipt"]
    env = e["envelope"]
    status = board["suite"].get("status")
    rel = "../"
    P = _shell(sid, f"entries/{sid}.html", f"Entry for <a href='{task_href(e['task_id'], rel)}'>"
               f"{esc(e['task_id'])}</a>" if e["task_id"] in board["tasks"] else "Entry", status, rel)
    P.append("<main class=wrap>")
    badges = badge_chips(e)
    P.append(f"<p>{level_chip(e)}{' ' + badges if badges else ''}</p>")
    if not r.get("passed"):
        P.append(f"<p><b>Not valid:</b> {esc(r.get('reason'))}</p>")
    res = r.get("resources") or {}
    P.append("<h2>Verified resources</h2><dl class=facts>"
             + "".join(f"<dt>{esc(k)}</dt><dd>{num(v)}</dd>" for k, v in res.items()) + "</dl>")
    if r.get("error"):
        P.append("<h2>Verified error</h2><dl class=facts>"
                 + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in r["error"].items()) + "</dl>")
    if e.get("badges"):
        P.append("<h2>Verified badges</h2><dl class=facts>"
                 + "".join(f"<dt>{esc(BADGE_INFO[b][0])}</dt><dd>{esc(BADGE_INFO[b][1])}</dd>"
                           for b in e["badges"] if b in BADGE_INFO) + "</dl>")
    sig = e.get("significance")
    if sig and not e["baseline"]:
        P.append("<h2>Significance</h2><dl class=facts>"
                 f"<dt>Board-advancing</dt><dd>{'yes' if e['board_advancing'] else 'no'}</dd>"
                 f"<dt>Witness</dt><dd>{esc(sig.get('significance_witness') or '-')}</dd>"
                 f"<dt>Advances by</dt><dd>{esc(', '.join(sig.get('advances_by') or []) or '-')}</dd>"
                 f"<dt>Reason</dt><dd>{esc(sig.get('reason') or '-')}</dd></dl>")
    authors = env.get("authors") if isinstance(env.get("authors"), list) else []
    method = env.get("method") if isinstance(env.get("method"), dict) else {}
    tags = method.get("tags") if isinstance(method.get("tags"), list) else []
    prov = env.get("provenance") if isinstance(env.get("provenance"), dict) else {}
    P.append("<h2>Declared by the submitter</h2><dl class=facts>"
             f"<dt>Authors</dt><dd>{authors_html([str(a) for a in authors])}</dd>"
             f"<dt>Method</dt><dd>{esc(method.get('name', '-'))}</dd>"
             f"<dt>Tags</dt><dd>{esc(', '.join(str(t) for t in tags))}</dd>")
    if isinstance(env.get("training_regime"), str) and env["training_regime"]:
        P.append(f"<dt>Regime</dt><dd class=selfrep>{esc(env['training_regime'])} (self-reported)</dd>")
    src = prov.get("source_repository")
    if isinstance(src, str):
        try:
            P.append(f"<dt>Source</dt><dd><a href='{safe_url(src, allow_relative=False)}' rel=nofollow>"
                     f"{esc(src)}</a> at <code>{esc(prov.get('source_revision', '?'))}</code></dd>")
        except ValueError:
            P.append(f"<dt>Source</dt><dd>{esc(src)} (not a web link)</dd>")
    for key, label in (("agent_model", "AI model"), ("agent_harness", "AI tool")):
        if isinstance(prov.get(key), str) and prov[key]:
            P.append(f"<dt>{label}</dt><dd>{esc(prov[key])}</dd>")
    if isinstance(env.get("recipe"), dict):
        P.append(f"<dt>Recipe</dt><dd><code>{esc(json.dumps(env['recipe'], sort_keys=True))}</code></dd>")
    if isinstance(env.get("self_reported"), dict):
        P.append("<dt>Self-reported</dt><dd class=selfrep>"
                 f"{esc(json.dumps(env['self_reported'], sort_keys=True))}</dd>")
    if e.get("merge_index") is not None:
        P.append(f"<dt>Merge order</dt><dd>{e['merge_index'] + 1} of {len(board['merged_order'])}</dd>")
    P.append("</dl>")
    if e.get("note_md"):
        P.append(f"<h2>Write-up</h2><div class=note>{md_to_html(e['note_md'])}</div>")
    P.append(f"<p><a href='{REPO}/submissions/{esc(sid)}/circuit.txt'>circuit.txt</a> &middot; "
             f"<a href='{REPO}/submissions/{esc(sid)}/submission.json'>submission.json</a> &middot; "
             f"<a href='{rel}receipts/{esc(sid)}.json'>verifier receipt</a></p>")
    P.append(_close(rel))
    return "\n".join(P)


def rules_page(board):
    suite = board["suite"]
    P = _shell("Rules", "rules.html", "How entries are verified and ranked. The verifier in <code>verify/</code> "
               "is the binding implementation.", suite.get("status"), "")
    bar = esc(percent(suite["significance_bar"]))
    P.append("<main class=wrap>")
    P.append("<h2>Valid</h2><p>The circuit uses only {H, S, Sdg, X, Y, Z, T, Tdg, CNOT, CZ}, stays within its "
             "task's qubit, gate and dense-op caps, returns every ancilla to |0&#10217;, and its phase-invariant "
             f"isometry error plus the pinned numerical margin is at most &epsilon; = {esc(suite['epsilon'])}. "
             f"Error is measured on {esc(suite.get('error_space', 'the full qubit space'))}.</p>")
    P.append("<h2>Record</h2><p>On the task's Pareto frontier of (T-count, T-depth, ancillas). Ties are "
             "co-records, and a record loses that status when a later entry beats it. Each ancilla budget "
             "(ancillas &le; k) has its own frontier view.</p>")
    P.append("<h2>T-depth</h2><p>Computed by the pinned counter rule on the raw circuit in submitted gate order "
             "(no commutation or simplification): each qubit starts at 0, <code>T</code> and <code>Tdg</code> "
             "increment that qubit's counter by 1, single-qubit Cliffords leave counters unchanged, and every "
             "<code>CNOT</code> or <code>CZ</code> sets both operands' counters to their maximum. T-depth is the "
             "largest final counter.</p>")
    P.append("<h2>Board-advancing</h2><p>A record when it merged that did not merely tie an earlier entry, so "
             "it moved the frontier. The flag stays after the entry is beaten.</p>")
    P.append(f"<h2>Significant record</h2><p>Board-advancing at merge, and against a point of its significance "
             f"frontier that uses no more ancillas than it does, it cuts T-count by at least {bar} while T-depth "
             f"rises by at most {bar}, or cuts T-depth by at least {bar} while T-count rises by at most {bar}. "
             "The significance frontier is the baselines plus the significant records merged before the entry, "
             "judged in merge order. Using fewer ancillas alone is not significant. "
             f"The bar is {esc(suite.get('significance_bar_status', ''))}.</p>")
    P.append("<h2>Verified badges</h2><p>Badges are awarded strictly from verifier receipts, never self-reported "
             "fields:</p><dl class=facts>"
             + "".join(f"<dt><code>{esc(slug)}</code> ({esc(label)})</dt><dd>{esc(desc)}</dd>"
                       for slug, (label, desc) in BADGE_INFO.items()) + "</dl>")
    rule = suite.get("evolution_time_rule")
    if rule:
        P.append("<h2>Evolution times</h2><p>" + esc(rule.rstrip(".")) + ".</p>")
    P.append("<h2>Scope</h2><p>Unitary, ancilla-light compilation: measurement, feed-forward, catalysis and "
             "mixed-unitary synthesis are outside the gate set, and qubitization does not fit the 12-qubit "
             "cap.</p>")
    P.append(_close())
    return "\n".join(P)


def significant_records_page(board):
    P = _shell("Significant records", "significant-records.html", "Entries that cleared the significance bar, "
               "in merge order. A significant record keeps its level after it is beaten.",
               board["suite"].get("status"), "")
    P.append("<main class=wrap>")
    sig = [board["entries"][s] for s in board["merged_order"]
           if board["entries"][s]["level"] == "significant_record"]
    if not sig:
        P.append("<p>None yet.</p>")
    else:
        P.append("<table class=board><thead><tr><th>Entry</th><th>Task</th><th>Advances by</th><th>Witness</th>"
                 "<th>Merge order</th></tr></thead><tbody>")
        for e in sig:
            s = e["significance"]
            P.append(f"<tr><td><a href='{entry_href(e['id'])}'>{esc(e['id'])}</a></td>"
                     f"<td><a href='{task_href(e['task_id'])}'>{esc(e['task_id'].split('.', 1)[1])}</a></td>"
                     f"<td>{esc(', '.join(s['advances_by']))}</td><td>{esc(s['significance_witness'])}</td>"
                     f"<td class=num>{e['merge_index'] + 1}</td></tr>")
        P.append("</tbody></table>")
    P.append(_close())
    return "\n".join(P)


def fieldnotes_page(board):
    P = _shell("Fieldnotes", "fieldnotes.html", "Dated research notes on synthesis attempts, including approaches "
               "that did not advance the frontier.", board["suite"].get("status"), "")
    P.append("<main class=wrap>")
    notes = board.get("fieldnotes") or []
    if not notes:
        P.append("<p>No fieldnotes yet. See <a href='" + REPO + "/SUBMIT.md'>SUBMIT.md</a> for how to add one.</p>")
    else:
        for fn in notes:
            meta = fn["meta"]
            title = meta.get("title") or fn["slug"]
            bits = []
            if meta.get("date"):
                bits.append(esc(meta["date"]))
            if meta.get("author"):
                bits.append(authors_html([meta["author"]]))
            if meta.get("task"):
                bits.append(f"<code>{esc(meta['task'])}</code>")
            P.append("<article class=fieldnote>"
                     f"<h3>{esc(title)}</h3>"
                     + (f"<p class=fnmeta>{' &middot; '.join(bits)}</p>" if bits else "")
                     + md_to_html(fn["body"])
                     + "</article>")
    P.append(_close())
    return "\n".join(P)


def not_found_page(status):
    # Served at any depth, so every link is absolute.
    rel = SITE_URL + "/"
    P = _shell("Not found", None, "That page is not on the board.", status, rel)
    P.append(f"<main class=wrap><p><a href='{rel}index.html'>Back to the board</a></p>")
    P.append(_close(rel))
    return "\n".join(P)
