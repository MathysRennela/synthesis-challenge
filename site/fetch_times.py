"""Merge and circuit-change times of every merged submission, from the GitHub API.

    GITHUB_TOKEN=... python site/fetch_times.py --repo owner/name --out build/times.json

For each non-baseline submission on main:

  - `pr` and `merged_at`: the merged pull request that added
    submissions/<id>/submission.json, found from the commit that added it;
  - `circuit_changed_at`: when GitHub first ran a workflow on the earliest PR
    commit from which circuit.txt stayed as merged. Workflow-run times are
    recorded by GitHub, so a contributor cannot backdate them the way a commit
    date can be.

If a time cannot be established, `circuit_changed_at` falls back to
`merged_at`: the entry is then judged against every significant record merged
before it, the strictest choice. The token needs read access only.
"""

import argparse
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
import verify  # noqa: E402

API = "https://api.github.com"


def api(path, token, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "synthesis-challenge-board",
                                               **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout


def added_by(sid):
    """The commit on this branch that first added the submission's envelope."""
    out = git("log", "--diff-filter=A", "--format=%H", "--", f"submissions/{sid}/{verify.ENVELOPE_FILE}")
    shas = out.split()
    return shas[-1] if shas else None


def blob_at(repo, token, ref, path):
    try:
        return api(f"/repos/{repo}/contents/{urllib.parse.quote(path)}", token, {"ref": ref}).get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def first_run_time(repo, token, sha):
    runs = api(f"/repos/{repo}/actions/runs", token, {"head_sha": sha, "per_page": 100}).get("workflow_runs", [])
    times = sorted(r["created_at"] for r in runs if r.get("created_at"))
    return times[0] if times else None


def times_for(sid, repo, token):
    sha = added_by(sid)
    if not sha:
        return None
    pulls = [p for p in api(f"/repos/{repo}/commits/{sha}/pulls", token) if p.get("merged_at")]
    if not pulls:
        return None
    pr = pulls[0]
    merged_at = pr["merged_at"]
    path = f"submissions/{sid}/{verify.CIRCUIT_FILE}"
    final = git("rev-parse", f"{sha}:{path}").strip()
    commits = api(f"/repos/{repo}/pulls/{pr['number']}/commits", token, {"per_page": 250})
    # Walk back from the PR head while the circuit is unchanged.
    earliest = None
    for c in reversed(commits):
        if blob_at(repo, token, c["sha"], path) != final:
            break
        earliest = c["sha"]
    changed = first_run_time(repo, token, earliest) if earliest else None
    if not changed or changed > merged_at:
        changed = merged_at
    return {"pr": pr["number"], "merged_at": merged_at, "circuit_changed_at": changed}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    token = os.environ.get("GITHUB_TOKEN")
    baselines = set(verify.load_suite()["baselines"])
    out = {}
    for d in sorted((ROOT / "submissions").glob("*/")):
        sid = d.name
        if sid in baselines or not (d / verify.ENVELOPE_FILE).is_file():
            continue
        t = times_for(sid, args.repo, token)
        if t is None:
            raise SystemExit(f"{sid}: no merged pull request found for it; a board entry must come from one")
        out[sid] = t
        print(f"{sid}: PR #{t['pr']} merged {t['merged_at']}, circuit last changed {t['circuit_changed_at']}")
    path = pathlib.Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
