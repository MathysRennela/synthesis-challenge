"""Post or update one diagnosis comment on a pull request whose pr-checks run failed.

Runs from .github/workflows/pr-diagnosis.yml on the default branch, under
workflow_run: it never checks out or executes the pull request's code. Its
only input from the pull request is the failed run's job log, read through
the GitHub API, which is treated as data: the comment quotes the check
summary and the error lines, with HTML, Markdown links and @mentions
neutralised. One comment per pull request, marked with MARKER, is edited in
place on every run; a later successful run marks it resolved.

Environment (from the workflow, never interpolated into a shell command):
GH_TOKEN, REPO, HEAD_SHA, RUN_ID, CONCLUSION, PULL_REQUESTS_JSON.
"""

import json
import os
import re
import subprocess
import sys

MARKER = "<!-- synthesis-pr-diagnosis -->"
MAX_LINES = 60
KEEP = re.compile(
    r"^(::error::|::warning::|"
    r"Repository checks:|"
    r"  [a-z ]+ +(ok|FAILED)\b|"
    r"FAILED\b|FAIL[: ]|TIMEOUT[: ]|ok    |"
    r"  - \S|"
    r"  (submissions/|PR body:|commit [0-9a-f]+ message:|notes/|fieldnotes/)|"
    r"Submission PR |Authorship mismatch:|Prose check failed:|"
    r"Submissions format check failed:|This PR adds files |"
    r"oversized submission file:|(submissions/|suite/|tree )exceeds budget:|"
    r"failing closed:|refused|error)"
)
_PROSE_ITEM = re.compile(r"^  (PR body:|notes/|fieldnotes/|commit [0-9a-f]+ message:|.+ \(added line\):)")


def gh(*args, input_text=None):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, input=input_text).stdout


def neutralise(line: str) -> str:
    """Make a log line inert in a GitHub comment: no HTML, links, images or mentions."""
    line = re.sub(r"^\S+Z ", "", line)          # the log's timestamp
    line = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    line = line.replace("@", "@​")          # a zero-width space stops a mention
    line = line.replace("](", "]​(").replace("`", "'")
    return line[:300]


def summary(log: str):
    out = []
    keep_detail = False
    for raw in log.splitlines():
        parts = raw.split("\t", 2)
        text = parts[-1] if len(parts) == 3 else raw
        text = re.sub(r"^\S+Z ", "", text)
        if keep_detail and text.startswith("    "):
            out.append(neutralise(text))
            keep_detail = False
            continue
        keep_detail = False
        if KEEP.match(text):
            out.append(neutralise(text))
            if _PROSE_ITEM.match(text):
                keep_detail = True
    return out[-MAX_LINES:]


def render(lines, head_sha, run_url, resolved=False):
    if resolved:
        return (f"{MARKER}\n**Pull-request checks: passing** at `{head_sha[:7]}`. The earlier failures are resolved.\n")
    body = "\n".join(lines) or "(no check summary found in the log; open the run for details)"
    return (f"{MARKER}\n**Pull-request checks failed** at `{head_sha[:7]}`. "
            f"[The run]({run_url}) has the full log.\n\n```text\n{body}\n```\n\n"
            "Run `make preflight AUTHOR=<your login>` locally to reproduce. SUBMIT.md lists what each check refuses.\n")


def existing_comment(repo, pr):
    comments = json.loads(gh("api", f"repos/{repo}/issues/{pr}/comments", "--paginate"))
    for c in comments:
        if MARKER in (c.get("body") or "") and c.get("user", {}).get("login") == "github-actions[bot]":
            return c["id"]
    return None


def main():
    repo, head = os.environ["REPO"], os.environ["HEAD_SHA"]
    run_id, conclusion = os.environ["RUN_ID"], os.environ["CONCLUSION"]
    prs = json.loads(os.environ.get("PULL_REQUESTS_JSON") or "[]")
    pr = prs[0]["number"] if prs else None
    if pr is None:  # a fork's run carries no pull request: find it by head SHA
        found = json.loads(gh("api", f"repos/{repo}/commits/{head}/pulls"))
        pr = found[0]["number"] if found else None
    if pr is None:
        print("no pull request for this run; nothing to do")
        return 0
    cid = existing_comment(repo, pr)
    if conclusion == "success":
        if cid:
            gh("api", "-X", "PATCH", f"repos/{repo}/issues/comments/{cid}", "-F", "body=@-",
               input_text=render([], head, "", resolved=True))
        return 0
    log = gh("run", "view", run_id, "--repo", repo, "--log-failed")
    body = render(summary(log), head, f"https://github.com/{repo}/actions/runs/{run_id}")
    if cid:
        gh("api", "-X", "PATCH", f"repos/{repo}/issues/comments/{cid}", "-F", "body=@-", input_text=body)
    else:
        gh("api", "-X", "POST", f"repos/{repo}/issues/{pr}/comments", "-F", "body=@-", input_text=body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
