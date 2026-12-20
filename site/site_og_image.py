"""Generate the static 1200x630 OpenGraph / Twitter social preview card (og-image.png).

Uses only numpy and the Python standard library so `site/build.py` runs under
`uv sync --frozen --no-dev` without committing a binary image to git.
"""

import math
import struct
import zlib

import numpy as np

WIDTH = 1200
HEIGHT = 630

# Clean geometric stroke glyphs on a (0..1, 0..1) unit cell (y=0 top, y=1 bottom).
_GLYPHS = {
    "A": [((0.0, 1.0), (0.5, 0.0), (1.0, 1.0)), ((0.18, 0.66), (0.82, 0.66))],
    "B": [((0.0, 0.0), (0.0, 1.0), (0.72, 1.0), (0.95, 0.86), (0.95, 0.64), (0.72, 0.50), (0.0, 0.50)),
          ((0.0, 0.0), (0.66, 0.0), (0.88, 0.13), (0.88, 0.37), (0.66, 0.50))],
    "C": [((0.95, 0.18), (0.76, 0.0), (0.28, 0.0), (0.05, 0.22), (0.05, 0.78), (0.28, 1.0), (0.76, 1.0), (0.95, 0.82))],
    "D": [((0.0, 0.0), (0.0, 1.0), (0.58, 1.0), (0.92, 0.78), (0.92, 0.22), (0.58, 0.0), (0.0, 0.0))],
    "E": [((0.92, 0.0), (0.0, 0.0), (0.0, 1.0), (0.92, 1.0)), ((0.0, 0.50), (0.76, 0.50))],
    "F": [((0.92, 0.0), (0.0, 0.0), (0.0, 1.0)), ((0.0, 0.50), (0.74, 0.50))],
    "G": [((0.94, 0.18), (0.74, 0.0), (0.26, 0.0), (0.05, 0.22), (0.05, 0.78), (0.26, 1.0), (0.78, 1.0), (0.95, 0.80),
           (0.95, 0.52), (0.54, 0.52))],
    "H": [((0.0, 0.0), (0.0, 1.0)), ((1.0, 0.0), (1.0, 1.0)), ((0.0, 0.50), (1.0, 0.50))],
    "I": [((0.18, 0.0), (0.82, 0.0)), ((0.50, 0.0), (0.50, 1.0)), ((0.18, 1.0), (0.82, 1.0))],
    "J": [((0.20, 0.0), (0.92, 0.0)), ((0.72, 0.0), (0.72, 0.78), (0.52, 1.0), (0.22, 1.0), (0.04, 0.82))],
    "K": [((0.0, 0.0), (0.0, 1.0)), ((0.95, 0.0), (0.0, 0.56)), ((0.30, 0.39), (0.98, 1.0))],
    "L": [((0.0, 0.0), (0.0, 1.0), (0.92, 1.0))],
    "M": [((0.0, 1.0), (0.0, 0.0), (0.50, 0.58), (1.0, 0.0), (1.0, 1.0))],
    "N": [((0.0, 1.0), (0.0, 0.0), (1.0, 1.0), (1.0, 0.0))],
    "O": [((0.26, 0.0), (0.74, 0.0), (0.96, 0.22), (0.96, 0.78), (0.74, 1.0), (0.26, 1.0), (0.04, 0.78),
           (0.04, 0.22), (0.26, 0.0))],
    "P": [((0.0, 1.0), (0.0, 0.0), (0.68, 0.0), (0.94, 0.16), (0.94, 0.40), (0.68, 0.56), (0.0, 0.56))],
    "Q": [((0.26, 0.0), (0.74, 0.0), (0.96, 0.22), (0.96, 0.78), (0.74, 1.0), (0.26, 1.0), (0.04, 0.78),
           (0.04, 0.22), (0.26, 0.0)), ((0.64, 0.72), (1.02, 1.04))],
    "R": [((0.0, 1.0), (0.0, 0.0), (0.68, 0.0), (0.94, 0.16), (0.94, 0.40), (0.68, 0.54), (0.0, 0.54)),
          ((0.52, 0.54), (0.96, 1.0))],
    "S": [((0.92, 0.16), (0.74, 0.0), (0.24, 0.0), (0.06, 0.16), (0.06, 0.34), (0.24, 0.48), (0.76, 0.54),
           (0.95, 0.68), (0.95, 0.84), (0.74, 1.0), (0.22, 1.0), (0.04, 0.84))],
    "T": [((0.0, 0.0), (1.0, 0.0)), ((0.50, 0.0), (0.50, 1.0))],
    "U": [((0.04, 0.0), (0.04, 0.78), (0.26, 1.0), (0.74, 1.0), (0.96, 0.78), (0.96, 0.0))],
    "V": [((0.0, 0.0), (0.50, 1.0), (1.0, 0.0))],
    "W": [((0.0, 0.0), (0.22, 1.0), (0.50, 0.42), (0.78, 1.0), (1.0, 0.0))],
    "X": [((0.04, 0.0), (0.96, 1.0)), ((0.96, 0.0), (0.04, 1.0))],
    "Y": [((0.02, 0.0), (0.50, 0.50), (0.98, 0.0)), ((0.50, 0.50), (0.50, 1.0))],
    "Z": [((0.04, 0.0), (0.96, 0.0), (0.04, 1.0), (0.96, 1.0))],
    "0": [((0.26, 0.0), (0.74, 0.0), (0.94, 0.22), (0.94, 0.78), (0.74, 1.0), (0.26, 1.0), (0.06, 0.78),
           (0.06, 0.22), (0.26, 0.0)), ((0.22, 0.78), (0.78, 0.22))],
    "1": [((0.22, 0.18), (0.54, 0.0), (0.54, 1.0)), ((0.18, 1.0), (0.88, 1.0))],
    "2": [((0.08, 0.20), (0.28, 0.0), (0.74, 0.0), (0.94, 0.18), (0.94, 0.38), (0.06, 1.0), (0.96, 1.0))],
    "3": [((0.08, 0.14), (0.28, 0.0), (0.74, 0.0), (0.92, 0.16), (0.92, 0.36), (0.70, 0.48), (0.40, 0.48)),
          ((0.70, 0.48), (0.94, 0.62), (0.94, 0.84), (0.74, 1.0), (0.26, 1.0), (0.06, 0.86))],
    "-": [((0.12, 0.52), (0.88, 0.52))],
    "+": [((0.10, 0.52), (0.90, 0.52)), ((0.50, 0.16), (0.50, 0.88))],
    "=": [((0.10, 0.36), (0.90, 0.36)), ((0.10, 0.68), (0.90, 0.68))],
    ".": [((0.46, 0.94), (0.54, 0.94))],
    ":": [((0.48, 0.30), (0.52, 0.30)), ((0.48, 0.76), (0.52, 0.76))],
    "/": [((0.86, 0.0), (0.14, 1.0))],
    " ": [],
}


def _hex_rgb(code: str):
    code = code.lstrip("#")
    return np.array([int(code[0:2], 16), int(code[2:4], 16), int(code[4:6], 16)], dtype=np.float32)


def _blend(canvas, mask, color, alpha=1.0):
    a = np.clip(mask * alpha, 0.0, 1.0)[..., None]
    canvas[:] = canvas * (1.0 - a) + color[None, None, :] * a


def _draw_segment(canvas, x0, y0, x1, y1, radius, color, alpha=1.0):
    pad = int(math.ceil(radius + 2.0))
    xmin = max(0, int(math.floor(min(x0, x1))) - pad)
    xmax = min(canvas.shape[1], int(math.ceil(max(x0, x1))) + pad + 1)
    ymin = max(0, int(math.floor(min(y0, y1))) - pad)
    ymax = min(canvas.shape[0], int(math.ceil(max(y0, y1))) + pad + 1)
    if xmin >= xmax or ymin >= ymax:
        return
    xs = np.arange(xmin, xmax, dtype=np.float32)[None, :]
    ys = np.arange(ymin, ymax, dtype=np.float32)[:, None]
    dx, dy = x1 - x0, y1 - y0
    l2 = dx * dx + dy * dy
    if l2 < 1e-6:
        dist = np.hypot(xs - x0, ys - y0)
    else:
        t = np.clip(((xs - x0) * dx + (ys - y0) * dy) / l2, 0.0, 1.0)
        dist = np.hypot(xs - (x0 + t * dx), ys - (y0 + t * dy))
    cov = np.clip(radius + 0.75 - dist, 0.0, 1.5) / 1.5
    _blend(canvas[ymin:ymax, xmin:xmax], cov, color, alpha)


def _draw_circle(canvas, cx, cy, r, color, alpha=1.0):
    _draw_segment(canvas, cx, cy, cx, cy, r, color, alpha)


def _draw_rounded_rect(canvas, x, y, w, h, r, fill, fill_alpha=1.0, stroke=None, stroke_w=1.5, stroke_alpha=1.0):
    pad = int(math.ceil(stroke_w + 3.0))
    xmin = max(0, int(math.floor(x)) - pad)
    xmax = min(canvas.shape[1], int(math.ceil(x + w)) + pad + 1)
    ymin = max(0, int(math.floor(y)) - pad)
    ymax = min(canvas.shape[0], int(math.ceil(y + h)) + pad + 1)
    if xmin >= xmax or ymin >= ymax:
        return
    xs = np.arange(xmin, xmax, dtype=np.float32)[None, :] - (x + w * 0.5)
    ys = np.arange(ymin, ymax, dtype=np.float32)[:, None] - (y + h * 0.5)
    qx = np.abs(xs) - (w * 0.5 - r)
    qy = np.abs(ys) - (h * 0.5 - r)
    sdf = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0)) + np.minimum(np.maximum(qx, qy), 0.0) - r
    if fill is not None:
        cov = np.clip(0.75 - sdf, 0.0, 1.5) / 1.5
        _blend(canvas[ymin:ymax, xmin:xmax], cov, fill, fill_alpha)
    if stroke is not None:
        ring = np.clip(stroke_w * 0.5 + 0.75 - np.abs(sdf), 0.0, 1.5) / 1.5
        _blend(canvas[ymin:ymax, xmin:xmax], ring, stroke, stroke_alpha)


def _measure_text(text, char_w, tracking=0.34):
    total = 0.0
    for i, ch in enumerate(text.upper()):
        total += char_w * (0.55 if ch in ("I", ".", ":", " ") else 1.0)
        if i + 1 < len(text):
            total += char_w * tracking
    return total


def _draw_text(canvas, text, x, y, char_w, char_h, stroke_r, color, alpha=1.0, tracking=0.34):
    cur_x = float(x)
    for ch in text.upper():
        strokes = _GLYPHS.get(ch, [])
        advance = char_w * (0.55 if ch in ("I", ".", ":", " ") else 1.0)
        for poly in strokes:
            for (ax, ay), (bx, by) in zip(poly, poly[1:]):
                _draw_segment(
                    canvas,
                    cur_x + ax * advance,
                    y + ay * char_h,
                    cur_x + bx * advance,
                    y + by * char_h,
                    stroke_r,
                    color,
                    alpha,
                )
        cur_x += advance + char_w * tracking
    return cur_x


def _encode_png(rgb: np.ndarray) -> bytes:
    """Encode a uint8 (H, W, 3) RGB array as an uncompressed-filter PNG."""
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[row].tobytes() for row in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, level=9)) + chunk(b"IEND", b"")


def render_og_image_png() -> bytes:
    """Render the 1200x630 social preview card PNG bytes."""
    bg = _hex_rgb("#111111")
    purple = _hex_rgb("#36006c")
    purple_hi = _hex_rgb("#5b19a6")
    yellow = _hex_rgb("#ffff00")
    green = _hex_rgb("#059669")
    white = _hex_rgb("#ffffff")
    muted = _hex_rgb("#d4d4d8")
    subtle = _hex_rgb("#9ca3af")
    card = _hex_rgb("#18181f")

    canvas = np.empty((HEIGHT, WIDTH, 3), dtype=np.float32)
    canvas[:] = bg

    # Ambient deep-purple radial glows matching the board hero.
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    g1 = np.exp(-(((xx - 980.0) / 420.0) ** 2 + ((yy - 140.0) / 300.0) ** 2))
    g2 = np.exp(-(((xx - 160.0) / 360.0) ** 2 + ((yy - 560.0) / 260.0) ** 2))
    _blend(canvas, g1, purple_hi, 0.45)
    _blend(canvas, g2, purple, 0.55)

    # Subtle background grid lines on the right half.
    for gx in range(740, WIDTH, 48):
        _draw_segment(canvas, gx, 40, gx, HEIGHT - 40, 0.6, white, 0.04)
    for gy in range(60, HEIGHT - 40, 48):
        _draw_segment(canvas, 720, gy, WIDTH - 40, gy, 0.6, white, 0.04)

    # Top UF yellow accent bar.
    _draw_rounded_rect(canvas, 72, 56, 76, 8, 4, yellow, 1.0)

    # Hexagon cyclic mark (matching site_assets.MARK) in top-left header.
    mx, my = 104.0, 128.0
    _draw_rounded_rect(canvas, mx - 38, my - 38, 76, 76, 16, card, 0.95, stroke=white, stroke_w=1.6, stroke_alpha=0.22)
    hex_pts = [
        (mx, my - 22),
        (mx - 20, my - 11),
        (mx - 20, my + 11),
        (mx, my + 22),
        (mx + 20, my + 11),
        (mx + 20, my - 11),
    ]
    for a, b in zip(hex_pts, hex_pts[1:] + hex_pts[:1]):
        _draw_segment(canvas, a[0], a[1], b[0], b[1], 2.2, white, 0.88)
    for px, py in hex_pts[1:]:
        _draw_circle(canvas, px, py, 5.2, white, 1.0)
    _draw_circle(canvas, hex_pts[0][0], hex_pts[0][1], 6.0, yellow, 1.0)

    # Eyebrow next to mark.
    _draw_text(canvas, "UNITARY FOUNDATION", 162, 114, 15.0, 22.0, 2.0, yellow, 0.95, tracking=0.45)

    # Main two-line title.
    _draw_text(canvas, "SYNTHESIS", 72, 206, 46.0, 68.0, 5.0, white, 1.0, tracking=0.34)
    _draw_text(canvas, "CHALLENGE", 72, 294, 46.0, 68.0, 5.0, white, 1.0, tracking=0.34)

    # Subtitle.
    _draw_text(canvas, "VERIFIED CLIFFORD+T CIRCUITS FOR", 74, 398, 13.5, 21.0, 1.7, muted, 0.92, tracking=0.36)
    _draw_text(canvas, "HAMILTONIAN EVOLUTION", 74, 432, 13.5, 21.0, 1.7, muted, 0.92, tracking=0.36)

    # Bottom metric pills (width measured from text so labels never clip).
    pill_x = 72.0
    for label, dot_color in (
        ("EPSILON = 1E-3", green),
        ("T-COUNT / T-DEPTH / ANCILLAS", yellow),
    ):
        text_w = _measure_text(label, 9.5, tracking=0.32)
        pw = text_w + 66.0
        _draw_rounded_rect(canvas, pill_x, 502, pw, 48, 24, card, 0.92, stroke=white, stroke_w=1.4, stroke_alpha=0.18)
        _draw_circle(canvas, pill_x + 24, 526, 5.5, dot_color, 1.0)
        _draw_text(canvas, label, pill_x + 42, 519, 9.5, 14.5, 1.35, white, 0.92, tracking=0.32)
        pill_x += pw + 16.0

    # Footer URL.
    _draw_text(canvas, "UNITARYFOUNDATION.GITHUB.IO/SYNTHESIS-CHALLENGE", 74, 578, 8.8, 13.0, 1.1, subtle, 0.85,
               tracking=0.34)

    # Right panel: Pareto frontier card + Clifford+T schematic.
    rx, ry, rw, rh = 758, 92, 376, 456
    _draw_rounded_rect(canvas, rx, ry, rw, rh, 22, card, 0.90, stroke=white, stroke_w=1.5, stroke_alpha=0.16)
    _draw_text(canvas, "PARETO FRONTIER", rx + 28, ry + 28, 11.0, 16.0, 1.5, yellow, 0.95, tracking=0.38)

    # Axes inside right panel.
    ax0, ay0 = rx + 36, ry + 264
    ax1, ay1 = rx + rw - 32, ry + 84
    _draw_segment(canvas, ax0, ay0, ax1, ay0, 1.3, white, 0.35)
    _draw_segment(canvas, ax0, ay0, ax0, ay1, 1.3, white, 0.35)
    _draw_text(canvas, "T-COUNT", rx + rw - 116, ay0 + 14, 8.2, 12.0, 1.1, subtle, 0.9, tracking=0.32)
    _draw_text(canvas, "T-DEPTH", ax0 + 10, ay1 - 4, 8.2, 12.0, 1.1, subtle, 0.9, tracking=0.32)

    # Dominated points (dim, strictly above/right of the frontier).
    dominated = [(ax0 + 150, ay1 + 48), (ax0 + 215, ay1 + 78), (ax0 + 250, ay1 + 36), (ax0 + 278, ay1 + 108)]
    for dx, dy in dominated:
        _draw_circle(canvas, dx, dy, 4.5, subtle, 0.45)

    # Lower-left minimization Pareto frontier curve & glowing yellow record points.
    frontier_pts = [
        (ax0 + 48, ay1 + 34),
        (ax0 + 108, ay1 + 96),
        (ax0 + 186, ay1 + 136),
        (ax0 + 268, ay1 + 154),
    ]
    for a, b in zip(frontier_pts, frontier_pts[1:]):
        _draw_segment(canvas, a[0], a[1], a[0], b[1], 2.2, yellow, 0.78)
        _draw_segment(canvas, a[0], b[1], b[0], b[1], 2.2, yellow, 0.78)
    for fx, fy in frontier_pts:
        _draw_circle(canvas, fx, fy, 12.0, yellow, 0.22)
        _draw_circle(canvas, fx, fy, 5.8, yellow, 1.0)

    # Compact Clifford+T circuit schematic below the chart.
    cy_top = ry + 322
    wire_xs = (rx + 36, rx + rw - 36)
    for i in range(3):
        wy = cy_top + i * 38
        _draw_segment(canvas, wire_xs[0], wy, wire_xs[1], wy, 1.2, white, 0.32)
    # Gate boxes: H, T, T on wires + CNOTs.
    for gx, gy, lbl, col in (
        (rx + 68, cy_top, "H", white),
        (rx + 158, cy_top + 38, "T", yellow),
        (rx + 252, cy_top + 76, "T", yellow),
    ):
        _draw_rounded_rect(canvas, gx - 16, gy - 15, 32, 30, 6, bg, 1.0, stroke=col, stroke_w=1.6, stroke_alpha=0.9)
        _draw_text(canvas, lbl, gx - 5, gy - 7, 10.0, 14.0, 1.4, col, 1.0, tracking=0.2)
    # Two CNOT connectors.
    for cx, y_ctrl, y_tgt in ((rx + 118, cy_top, cy_top + 38), (rx + 206, cy_top + 38, cy_top + 76)):
        _draw_segment(canvas, cx, y_ctrl, cx, y_tgt, 1.6, white, 0.85)
        _draw_circle(canvas, cx, y_ctrl, 4.5, white, 1.0)
        _draw_circle(canvas, cx, y_tgt, 9.5, bg, 1.0)
        _draw_rounded_rect(canvas, cx - 9.5, y_tgt - 9.5, 19, 19, 9.5, None, 0.0, stroke=white, stroke_w=1.6,
                           stroke_alpha=0.9)
        _draw_segment(canvas, cx - 6, y_tgt, cx + 6, y_tgt, 1.3, white, 0.9)
        _draw_segment(canvas, cx, y_tgt - 6, cx, y_tgt + 6, 1.3, white, 0.9)

    rgb = np.clip(np.rint(canvas), 0, 255).astype(np.uint8)
    return _encode_png(rgb)
