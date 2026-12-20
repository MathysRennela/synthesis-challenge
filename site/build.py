"""Build the Synthesis Challenge board into a directory: pages, receipts and exports.

    python site/build.py --out build/site

The site is never committed: site.yml rebuilds it from main and deploys it to
GitHub Pages as an Actions artifact. Entries are judged in merge order, read
from main's git history.
"""

import argparse
import json
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import site_assets  # noqa: E402
import site_exports  # noqa: E402
import site_og_image  # noqa: E402
import site_pages  # noqa: E402
import site_refs  # noqa: E402
from site_data import ROOT, load_board  # noqa: E402


def write(out: pathlib.Path, rel: str, text: str, pages: list):
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    if rel.endswith(".html") and rel != "404.html":
        pages.append(rel)


def build(out, root=ROOT, *, cache_dir=None, jobs=None):
    out = pathlib.Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    board = load_board(root, cache_dir=cache_dir, jobs=jobs)
    status = board["suite"].get("status")
    pages = []
    write(out, "style.css", site_assets.CSS + site_assets.SYNTH_CSS, pages)
    write(out, "favicon.svg", site_assets.FAVICON, pages)
    (out / "og-image.png").write_bytes(site_og_image.render_og_image_png())
    write(out, "index.html", site_pages.home_page(board), pages)
    write(out, "rules.html", site_pages.rules_page(board), pages)
    write(out, "significant-records.html", site_pages.significant_records_page(board), pages)
    write(out, "fieldnotes.html", site_pages.fieldnotes_page(board), pages)
    write(out, "references.html", site_refs.references_page(status), pages)
    write(out, "404.html", site_pages.not_found_page(status), pages)
    for tid in board["tasks"]:
        write(out, f"tasks/{tid}.html", site_pages.task_page(board, tid), pages)
    for sid, e in board["entries"].items():
        write(out, f"entries/{sid}.html", site_pages.entry_page(board, sid), pages)
        write(out, f"receipts/{sid}.json", json.dumps(e["receipt"], indent=1, sort_keys=True) + "\n", pages)
    write(out, "leaderboard.json", site_exports.leaderboard_json(board), pages)
    write(out, "leaderboard.csv", site_exports.leaderboard_csv(board), pages)
    write(out, "stats.json", site_exports.stats_json(board), pages)
    write(out, "feed.xml", site_exports.feed_xml(board), pages)
    write(out, "robots.txt", site_exports.robots_txt(), pages)
    write(out, "llms.txt", site_exports.llms_txt(board), pages)
    write(out, "sitemap.xml", site_exports.sitemap_xml(pages), [])
    # GitHub Pages must serve files as they are, including names with dots.
    (out / ".nojekyll").write_text("")
    return board


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache-dir", help="content-addressed receipt memo directory")
    ap.add_argument("--jobs", type=int, default=0, help="parallel verifier workers (0 = auto CPU count)")
    args = ap.parse_args()
    board = build(args.out, cache_dir=args.cache_dir, jobs=args.jobs)
    print(f"built {len(board['entries'])} entries over {len(board['tasks'])} tasks into {args.out}")


if __name__ == "__main__":
    main()
