"""Machine-readable exports: leaderboard JSON and CSV, stats, feed, sitemap, robots and llms.txt."""

import csv
import io
import json
from xml.sax.saxutils import escape

from site_render import REPO_ROOT, SITE_NAME, SITE_URL

AXES = ("t_count", "t_depth", "ancillas", "cnot_count", "clifford_count", "total_gates")


def leaderboard_rows(board):
    rows = []
    frontier_of = {tid: set(tb["frontier"]) for tid, tb in board["tasks"].items()}
    for e in board["entries"].values():
        tid = e["task_id"]
        r = e["receipt"]
        res = r.get("resources") or {}
        err = r.get("error") or {}
        env = e["envelope"]
        method = env.get("method") if isinstance(env.get("method"), dict) else {}
        tags = method.get("tags") if isinstance(method.get("tags"), list) else []
        regime = env.get("training_regime")
        rows.append({
            "task_id": tid,
            "submission_id": e["id"],
            "baseline": e["baseline"],
            "level": e["level"],
            "board_advancing": bool(e.get("board_advancing")),
            "on_frontier": e["id"] in frontier_of.get(tid, set()),
            "badges": list(e.get("badges") or []),
            "method_tags": [str(t) for t in tags],
            "training_regime": regime if isinstance(regime, str) else None,
            **{a: res.get(a) for a in AXES},
            "achieved_error": err.get("achieved_error"),
            "numerical_upper_bound": err.get("numerical_upper_bound"),
            "authors": [str(a) for a in env.get("authors", [])] if isinstance(env.get("authors"), list) else [],
            "merge_index": e.get("merge_index"),
        })
    return rows


def leaderboard_json(board):
    return json.dumps({"challenge": SITE_NAME, "suite_version": board["suite"]["version"],
                       "status": board["suite"].get("status"), "draft": board["suite"].get("status") != "frozen",
                       "significance_bar": board["suite"]["significance_bar"], "entries": leaderboard_rows(board)},
                      indent=1, sort_keys=True) + "\n"


def leaderboard_csv(board):
    rows = leaderboard_rows(board)
    buf = io.StringIO()
    cols = list(rows[0]) if rows else ["task_id", "submission_id"]
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    for r in rows:
        r = dict(r)
        r["authors"] = " ".join(r.get("authors", []))
        r["badges"] = " ".join(r.get("badges", []))
        r["method_tags"] = " ".join(r.get("method_tags", []))
        # A leading =, +, - or @ would be read as a formula by a spreadsheet.
        for k, v in r.items():
            if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
                r[k] = "'" + v
        w.writerow(r)
    return buf.getvalue()


def stats_json(board):
    subs = [e for e in board["entries"].values() if not e["baseline"]]
    return json.dumps({
        "tasks": len(board["tasks"]),
        "baselines": sum(1 for e in board["entries"].values() if e["baseline"]),
        "submissions": len(subs),
        "valid_submissions": sum(1 for e in subs if e["level"] != "invalid"),
        "significant_records": sum(1 for e in subs if e["level"] == "significant_record"),
        "draft": board["suite"].get("status") != "frozen",
    }, indent=1, sort_keys=True) + "\n"


def feed_xml(board):
    items = []
    for sid in reversed(board["merged_order"][-50:]):
        e = board["entries"][sid]
        items.append(f"<item><title>{escape(sid)} ({escape(e['level'].replace('_', ' '))})</title>"
                     f"<link>{SITE_URL}/entries/{escape(sid)}.html</link><guid>{SITE_URL}/entries/{escape(sid)}.html</guid>"
                     + "</item>")
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
            f"<title>{SITE_NAME}</title><link>{SITE_URL}/</link><description>New entries</description>"
            + "".join(items) + "</channel></rss>\n")


def sitemap_xml(paths):
    urls = "".join(f"<url><loc>{SITE_URL}/{escape(p)}</loc></url>" for p in sorted(paths))
    return ('<?xml version="1.0" encoding="utf-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')


def robots_txt():
    return f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n"


def llms_txt(board):
    lines = [f"# {SITE_NAME}", "",
             "> Clifford+T circuits for Hamiltonian evolution, verified to epsilon = 1e-3 and ranked per task on "
             "a Pareto frontier of T-count, T-depth and ancillas.", "",
             f"- Leaderboard data: {SITE_URL}/leaderboard.json and {SITE_URL}/leaderboard.csv",
             f"- Rules: {SITE_URL}/rules.html",
             f"- Source and submissions: {REPO_ROOT}", "", "## Tasks", ""]
    lines += [f"- {tid}: {SITE_URL}/tasks/{tid}.html" for tid in board["tasks"]]
    return "\n".join(lines) + "\n"
