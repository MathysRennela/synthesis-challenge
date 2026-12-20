# Entry write-ups (`notes/`)

Optional short Markdown write-ups explaining how a committed submission was synthesized. Each file is named after its submission directory (`notes/<id>.md` for `submissions/<id>/`) and is rendered on that entry's page on the board.

## Format and rules

- **Filename:** `notes/<id>.md`, where `<id>` matches an existing `submissions/<id>/` directory in the same pull request or already on `main`.
- **Size and encoding:** regular UTF-8 file, up to 32 KiB.
- **Rendered Markdown subset:** headings (`#`–`####`), paragraphs, bullet lists, **bold**, inline code, fenced code blocks, and `https://` links (rendered by `site/site_render.py`).
- **Ownership:** include `notes/<id>.md` alongside `submissions/<id>/` in the submission PR, or add/edit/remove it in a follow-up PR opened by one of `<id>`'s listed `authors`.
- **Prose check (`verify/check_prose.py`):**
  - Cite only paths that exist in this repository, or explicitly name and pin an external source (for example, `github.com/org/repo @ <commit>`).
  - Never cite gitignored working output or absolute local filesystem paths.
  - Leave no HTML comments, unticked checklist boxes, or placeholder tokens before opening a pull request.

Start from [`TEMPLATE.md`](TEMPLATE.md) when writing a new entry note. See [`../SUBMIT.md`](../SUBMIT.md) for full submission rules.
