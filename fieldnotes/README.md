# Fieldnotes (`fieldnotes/`)

Dated exploratory notes on failed, abandoned, or negative synthesis attempts. Fieldnotes are rendered on the board's Fieldnotes page so contributors can share what did not work and save others from repeating dead ends.

## Format and rules

- **Filename:** `fieldnotes/YYYY-MM-DD-<slug>.md` (lowercase ASCII slug). Submit fieldnotes in their own pull request, separate from any submission under `submissions/<id>/`.
- **Size and encoding:** regular UTF-8 file, up to 32 KiB.
- **YAML frontmatter (`verify/frontmatter.py`):**
  - Start the file with a block delimited by `---` lines.
  - Every non-blank line must be `key: value` with a lowercase key (`[a-z][a-z0-9_-]*`) at column 0, and no key may appear more than once in any letter case.
  - Required attribution: `author: "@<your-github-login>"` matching the GitHub account that opens the pull request.
  - Recommended fields: `title`, `date` (`YYYY-MM-DD`), `author`, and `task` (the target task id from `suite/suite.json`).
- **Ownership:** only the author credited in a fieldnote's `author:` line may later modify or delete it, and the `author:` line may not change.
- **Rendered Markdown subset:** headings (`#`–`####`), paragraphs, bullet lists, **bold**, inline code, fenced code blocks, and `https://` links (rendered by `site/site_render.py`).
- **Prose check (`verify/check_prose.py`):**
  - Cite only paths that exist in this repository, or explicitly name and pin an external source.
  - Never cite gitignored working output or absolute local filesystem paths.
  - Leave no HTML comments, unticked checklist boxes, or placeholder tokens.

Start from [`TEMPLATE.md`](TEMPLATE.md) when writing a new fieldnote. See [`../SUBMIT.md`](../SUBMIT.md) for full details.
