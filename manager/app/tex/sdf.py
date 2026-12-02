"""Letters drawn the way the game's font sheet holds them (app/layouts/fontsheet.py): a signed distance field in
alpha (128 on the outline, 128 / padding more per pixel inside, less outside) or, for a font with no padding, plain
coverage (the part of each pixel the letter covers).

Input: the letter's closed outlines as flat [x0, y0, x1, y1, ...] lists in its rect's pixels (x right, y down).
Inside is decided by the nonzero winding rule (TrueType's and CFF's), distance as the nearest outline piece from each
pixel's centre. Needs numpy, so it runs only in the texture worker.
"""
import numpy as np

CELLS = 1_000_000   # pixels x outline pieces per pass: each temporary array stays about 8 MB


def _segments(contours):
    segs = []
    for c in contours:
        pts = np.asarray(c, np.float64).reshape(-1, 2)
        if len(pts) < 2:
            continue
        segs.append(np.concatenate([pts, np.roll(pts, -1, 0)], 1))
    return np.concatenate(segs) if segs else np.zeros((0, 4))


def distance(w, h, contours):
    """(h, w) float: signed distance in pixels from each pixel centre to the outline, plus inside."""
    segs = _segments(contours)
    ys, xs = np.mgrid[0:h, 0:w]
    px = (xs.ravel() + 0.5)[:, None]
    py = (ys.ravel() + 0.5)[:, None]
    out = np.full(w * h, -1e9)
    if not len(segs):
        return out.reshape(h, w)
    x0, y0, x1, y1 = (segs[:, k][None, :] for k in range(4))
    dx, dy = x1 - x0, y1 - y0
    ll = dx * dx + dy * dy
    safe = np.where(ll > 0, ll, 1.0)
    chunk = max(16, CELLS // len(segs))
    for at in range(0, w * h, chunk):
        qx, qy = px[at:at + chunk], py[at:at + chunk]
        t = np.clip(((qx - x0) * dx + (qy - y0) * dy) / safe, 0.0, 1.0)
        ex, ey = x0 + t * dx - qx, y0 + t * dy - qy
        d = np.sqrt((ex * ex + ey * ey).min(1))
        up = (y0 <= qy) & (y1 > qy)
        down = (y1 <= qy) & (y0 > qy)
        cross = x0 + (qy - y0) * dx / np.where(dy != 0, dy, 1.0)
        right = cross > qx
        wind = (up & right).sum(1) - (down & right).sum(1)
        out[at:at + chunk] = np.where(wind != 0, d, -d)
    return out.reshape(h, w)


def draw(w, h, contours, pad):
    """(h, w) uint8 alpha of one letter."""
    d = distance(w, h, contours)
    if pad > 0:
        a = 128.0 + d * (128.0 / pad)
    else:
        a = (0.5 + d) * 255.0
    return np.clip(np.floor(a + 0.5), 0, 255).astype(np.uint8)
