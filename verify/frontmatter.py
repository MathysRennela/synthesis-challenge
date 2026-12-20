"""The one frontmatter parser for fieldnotes, shared by the prose check and the site.

A fieldnote starts with a block between two `---` lines holding `key: value`
lines. The prose check binds the `author:` line to the PR author and the site
credits whoever that line names, so both must read the block the same way: if
they disagreed (say, the check took the first `author:` line and the site the
last `Author:` one), a contributor could pass the check under their own handle
and be shown on the board as someone else. This module is that single reading.

It is deliberately strict. Every non-blank line of the block must be
`key: value` with a lowercase key ([a-z][a-z0-9_-]*) written at the start of
the line, and no key may appear twice in any letter case. Anything else (a
repeated key, a key in another case such as `Author:`, an indented or keyless
line) is a problem: the check refuses the note and the site does not render it.

Standard library only: check_prose.py runs it before any environment is
installed.
"""

import re

# The block between an opening and a closing `---` line, then the body.
_BLOCK = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)(.*)\Z", re.S)
_LINE = re.compile(r"([a-z][a-z0-9_-]*):[ \t]*(.*?)[ \t]*")
_KEYISH = re.compile(r"[ \t]*([A-Za-z0-9_-]+)[ \t]*:")
# `@handle` or `handle`, quotes already removed. GitHub logins: 1-39 letters,
# digits or single inner hyphens; compared case-insensitively.
_AUTHOR = re.compile(r"@?([A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38})")


def _unquote(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse(text):
    """Split a fieldnote into (meta, body, problems).

    `meta` is None when the text has no frontmatter block, and then `body` is
    the whole text. `problems` lists why the block cannot be trusted (repeated
    or case-variant keys, malformed lines); when it is non-empty `meta` is None
    too, so no caller can act on a block that two readers might read apart.
    """
    m = _BLOCK.match(text)
    if not m:
        return None, text, []
    meta, problems, seen = {}, [], {}
    for raw in m.group(1).splitlines():
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        km = _KEYISH.match(line)
        if km:
            folded = km.group(1).lower()
            if folded in seen:
                problems.append(f"repeated frontmatter key {km.group(1)!r} (already given as {seen[folded]!r})")
                continue
            seen[folded] = km.group(1)
        lm = _LINE.fullmatch(line)
        if not lm:
            if km and km.group(1) != km.group(1).lower():
                problems.append(f"frontmatter key {km.group(1)!r} must be lowercase")
            else:
                problems.append(f"frontmatter line is not 'key: value': {line.strip()[:60]!r}")
            continue
        meta[lm.group(1)] = _unquote(lm.group(2))
    if problems:
        return None, m.group(2), problems
    return meta, m.group(2), []


def author_login(meta):
    """The GitHub login the `author:` value names, lowercased, or None if absent or malformed."""
    if not meta or "author" not in meta:
        return None
    am = _AUTHOR.fullmatch(meta["author"].strip())
    return am.group(1).lower() if am else None
