"""Running-best chart: a task's best T-count after each merge, as a small inline SVG."""

import html


def running_best_svg(task_board, width=640, height=220, axis="t_count"):
    """Best value of `axis` over the merge sequence, baselines first.

    Each merged valid entry is a point at its own value; the line is the best
    value so far. Significant records are drawn highlighted. The chart is a
    view of the same receipts as the tables; it ranks nothing.
    """
    bases = [e for e in task_board["baselines"] if e["receipt"].get("passed")]
    subs = [e for e in task_board["submissions"] if e["receipt"].get("passed")]
    if not bases and not subs:
        return ""
    label = {"t_count": "T-count", "t_depth": "T-depth"}[axis]
    pts = [(0, min(e["receipt"]["resources"][axis] for e in bases), "baselines", False)] if bases else []
    for i, e in enumerate(subs, start=1):
        pts.append((i, e["receipt"]["resources"][axis], e["id"], e.get("level") == "significant_record"))
    run, best = [], None
    for x, v, _, _ in pts:
        best = v if best is None else min(best, v)
        run.append((x, best))
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    lo, hi = min(ys), max(ys)
    if lo == hi:
        lo, hi = lo * 0.9, hi * 1.1 + 1
    pad_l, pad_r, pad_t, pad_b = 64, 12, 12, 28
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    xmax = max(xs) or 1

    def sx(x):
        return pad_l + w * x / xmax

    def sy(y):
        return pad_t + h * (hi - y) / (hi - lo)

    path = []
    for k, (x, y) in enumerate(run):
        if k:
            path.append(f"L{sx(x):.1f},{sy(run[k - 1][1]):.1f}")
        path.append(f"{'M' if not k else 'L'}{sx(x):.1f},{sy(y):.1f}")
    out = [f'<svg class=chart viewBox="0 0 {width} {height}" role=img '
           f'aria-label="Best {label} after each merge">',
           f'<line class=ax x1={pad_l} y1={pad_t + h} x2={pad_l + w} y2={pad_t + h} />',
           f'<line class=ax x1={pad_l} y1={pad_t} x2={pad_l} y2={pad_t + h} />',
           f'<text x=4 y={pad_t + 10}>{hi:,.0f}</text><text x=4 y={pad_t + h}>{lo:,.0f}</text>',
           f'<text x={pad_l} y={height - 6}>baselines</text>',
           f'<text x={pad_l + w - 90} y={height - 6}>merge {xmax}</text>',
           f'<path class=run d="{" ".join(path)}" />']
    for x, y, sid, sig in pts:
        out.append(f'<circle class="pt{" sig" if sig else ""}" cx={sx(x):.1f} cy={sy(y):.1f} r=4>'
                   f"<title>{html.escape(sid)}: {label} {y:,}</title></circle>")
    out.append("</svg>")
    return "".join(out)
