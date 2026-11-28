"""Alignment, cell geometry and ink helpers for SmartMark (Milestone 2).

Pipeline for one photo:
  1. SIFT features of the photo are matched to the printed parts of the template
     (handwriting areas are masked out), and a homography is fitted (MAGSAC).
  2. The photo is warped onto the 300-dpi template canvas (2480 x 3508).
  3. Each grid / roll-box line is searched for near its template position and
     snapped to where it really is, so cell boxes follow the printed lines.
  4. Cells are cropped; pen ink of any colour is isolated by darkness; blank = almost no ink.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from common import ROOT

TEMPLATE_DIR = ROOT / "templates" / "smartmark_cover_v1"
CT_TEMPLATE_DIR = ROOT / "templates" / "smartmark_ct_v1"  # Class Test cover: roll boxes + 2 mark boxes, no grid
MATCH_SCALE = 0.4          # template is matched at 40% size (992 x 1403)
PHOTO_MATCH_SIDE = 1600    # photo long side used for matching
LINE_SEARCH = 40           # px (300 dpi) searched either side of each template line
CELL_INSET = 6             # px trimmed inside the snapped lines
MIN_INLIERS = 60
MAX_LINE_OFFSET_OK = 25     # px: printed lines further than this from the template = review
BOX_SEARCH = 20             # px: each box's own four borders are looked for this far from its table lines
BOX_MIN_MOVE = 5            # px: smaller differences are noise - keep the table line (a tighter cut drops ink
                            # written against the border: 10 read as 1)
MIN_PIECE = 60              # red px: smaller ink pieces are specks


def line_masks(gray: np.ndarray, length: int = 120) -> tuple[np.ndarray, np.ndarray]:
    """Binary masks of long horizontal and vertical dark strokes (printed lines)."""
    b = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 41, 15)
    h = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1)))
    v = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, length)))
    return h, v


# Ink of ANY pen colour inside a box is read; 04 and 06 use the same masks, so training digits look like read ones.
# Darkness is measured in each pixel's weakest colour channel, where coloured pens are darkest. A cell's ink must
# also be at least INK_REL as dark as its darkest ink: that drops print showing through from the back of the page.
# Tuned on the 48 demo covers (as photographed, in grey, and shrunk / dull / blurred / JPEG-70 at 1500 px).
INK_DARK = 18              # darker than the paper by this much (page with contrast >= INK_REF_CONTRAST)
INK_REF_CONTRAST = 120     # see page_contrast(); duller or blurrier photos get a proportionally lower cut-off
INK_REL = 0.5              # fraction of the cell's darkest ink needed to count as writing
INK_EDGE_BAND = 14         # px from the crop edge where printed borders can be
SUSPECT_MIN_INK = 150      # ink score at or above this = something is written in the cell


def page_contrast(warp: np.ndarray, named: dict) -> float:
    """Paper brightness minus the darkest 1% (printed grid) around the marks table: falls when the photo is
    dull or out of focus, which weakens pen strokes the same way."""
    qb = np.array([b for n, b in named.items() if n.startswith("q")] or  # Class Test: the roll and mark boxes
                  [b for n, b in named.items() if n.startswith(("roll", "mark"))])
    x0, y0 = max(int(qb[:, 0].min()) - 20, 0), max(int(qb[:, 1].min()) - 20, 0)
    g = cv2.cvtColor(warp[y0:int(qb[:, 3].max()) + 20, x0:int(qb[:, 2].max()) + 20], cv2.COLOR_BGR2GRAY)
    return float(np.median(g) - np.percentile(g, 1))


def ink_mask(bgr: np.ndarray, dark: float, rel: float = INK_REL) -> np.ndarray:
    """255 where the pixel is pen ink of any colour (printed cell borders excluded)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    k = 31 if min(gray.shape[:2]) > 31 else max((min(gray.shape[:2]) // 2) * 2 - 1, 3)
    low = bgr.min(axis=2)
    d = cv2.medianBlur(low, k).astype(np.float32) - low
    b = INK_EDGE_BAND
    m = (d > max(dark, rel * np.percentile(d[b:-b, b:-b], 99))).astype(np.uint8) * 255
    h, v = line_masks(gray, length=max(15, int(0.4 * min(gray.shape))))
    lines = cv2.dilate(cv2.bitwise_or(h, v), np.ones((5, 5), np.uint8)) > 0
    lines[b:-b, b:-b] = False  # printed borders only: never touch strokes inside the cell
    m[lines] = 0
    return cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def ink_strokes(bgr: np.ndarray, strict: np.ndarray, dark: float) -> np.ndarray:
    """Whole pen strokes for reading digits: fainter pixels kept only where they connect to confident ink. No INK_REL here:
    the soft edges of strokes and faint strike-out lines are what the digit model was trained to see."""
    # shortcut: print showing through that touches a stroke is read with it; retrain on ink_mask crops if it matters
    loose = cv2.bitwise_or(ink_mask(bgr, dark / 2, rel=0), strict)
    _, lab = cv2.connectedComponents(loose)
    keep = np.unique(lab[strict > 0])
    return np.isin(lab, keep[keep > 0]).astype(np.uint8) * 255


def to_mnist(m: np.ndarray, blur: bool = True) -> np.ndarray:
    """Crop to the ink, fit in 20x20 keeping aspect, centre by mass in 28x28, light blur like MNIST
    (skip the blur for images that are already anti-aliased, e.g. public datasets)."""
    ys, xs = np.nonzero(m)
    c = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    s = 20 / max(c.shape)
    c = cv2.resize(c, (max(1, round(c.shape[1] * s)), max(1, round(c.shape[0] * s))), interpolation=cv2.INTER_AREA)
    out = np.zeros((28, 28), np.uint8)
    y0, x0 = (28 - c.shape[0]) // 2, (28 - c.shape[1]) // 2
    out[y0:y0 + c.shape[0], x0:x0 + c.shape[1]] = c
    M = cv2.moments(out)
    if M["m00"]:
        dx, dy = 14 - M["m10"] / M["m00"], 14 - M["m01"] / M["m00"]
        out = cv2.warpAffine(out, np.float32([[1, 0, dx], [0, 1, dy]]), (28, 28))
    return cv2.GaussianBlur(out, (3, 3), 0) if blur else out


@dataclass
class Template:
    gray: np.ndarray
    regions: dict
    keypoints: list
    descriptors: np.ndarray
    letters: dict = field(default_factory=dict)


_SIFT = None


def _sift():
    global _SIFT
    if _SIFT is None:
        _SIFT = cv2.SIFT_create(nfeatures=6000)
    return _SIFT


def load_template(folder: Path = TEMPLATE_DIR) -> Template:
    gray = cv2.imread(str(folder / "template.png"), cv2.IMREAD_GRAYSCALE)
    mask = cv2.imread(str(folder / "kp_mask.png"), cv2.IMREAD_GRAYSCALE)
    if gray is None or mask is None:
        raise SystemExit(f"Template files missing in {folder} - run scripts\\build_template.py first")
    regions = json.loads((folder / "regions.json").read_text(encoding="utf-8"))
    small = cv2.resize(gray, None, fx=MATCH_SCALE, fy=MATCH_SCALE, interpolation=cv2.INTER_AREA)
    small_mask = cv2.resize(mask, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
    kp, desc = _sift().detectAndCompute(small, small_mask)
    letters = {}
    for name in ("A", "B"):
        p = folder / f"letter_{name}.png"
        if p.exists():
            letters[name] = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
    return Template(gray, regions, kp, desc, letters)


def find_homography(photo_bgr: np.ndarray, t: Template) -> tuple[np.ndarray | None, int, int]:
    """Homography photo(full res) -> template canvas, inlier count, good-match count."""
    ps = PHOTO_MATCH_SIDE / max(photo_bgr.shape[:2])
    small = cv2.resize(cv2.cvtColor(photo_bgr, cv2.COLOR_BGR2GRAY), None, fx=ps, fy=ps, interpolation=cv2.INTER_AREA)
    kp, desc = _sift().detectAndCompute(small, None)
    if desc is None or len(kp) < 10:
        return None, 0, 0
    cv2.setRNGSeed(0)  # FLANN's random trees: the same photo is straightened, and read, the same way every time
    flann = cv2.FlannBasedMatcher({"algorithm": 1, "trees": 5}, {"checks": 64})
    pairs = flann.knnMatch(desc, t.descriptors, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < 10:
        return None, 0, len(good)
    src = np.float32([kp[m.queryIdx].pt for m in good])
    dst = np.float32([t.keypoints[m.trainIdx].pt for m in good])
    hs, inliers = cv2.findHomography(src, dst, cv2.USAC_MAGSAC, 4.0)
    if hs is None:
        return None, 0, len(good)
    full = np.diag([1 / MATCH_SCALE, 1 / MATCH_SCALE, 1]) @ hs @ np.diag([ps, ps, 1])
    return full, int(inliers.sum()), len(good)


def _snap(mask: np.ndarray, positions: list[int], axis: str, span: tuple[int, int], min_frac: float):
    """Find each line near its template position. axis 'y' = horizontal lines.
    Two lines in one search window (a box edge beside the page frame): take the one nearest the expected
    position, not the strongest one. A page that is not flat (lying bent on a stack) stretches the table, so
    the offset grows along it: fit that trend from the lines found, then look again where it predicts."""
    need = min_frac * (span[1] - span[0])

    def runs_near(c: int, r: int) -> list[int]:
        """Offsets from the template of every run of the profile around c (+-r) that is line enough."""
        lo = max(c - r, 0)
        if axis == "y":
            prof = (mask[lo:c + r + 1, span[0]:span[1]] > 0).sum(1)
        else:
            prof = (mask[span[0]:span[1], lo:c + r + 1] > 0).sum(0)
        runs, start, last = [], None, -99
        for i, ok in enumerate(list(prof >= need) + [False]):
            if ok and start is None:
                start = i
            elif not ok and start is not None:
                if start - last <= 6 and runs:  # a short dip inside one tilted line: still the same line
                    start = runs.pop()[0]
                runs.append((start, lo + start + int(np.argmax(prof[start:i]))))
                start, last = None, i
        return [r[1] for r in runs]

    def pick(expected: list[float], r: int) -> list[int | None]:
        out = []
        for p, e in zip(positions, expected):
            runs = runs_near(int(round(p + e)), r)
            out.append(min(runs, key=lambda x: abs(x - (p + e))) - p if runs else None)
        return out

    # first guess: the nearest run to the template, then re-pick around the median shift
    first = pick([0] * len(positions), LINE_SEARCH)
    med0 = float(np.median([o for o in first if o is not None])) if any(o is not None for o in first) else 0.0
    offs = pick([med0] * len(positions), LINE_SEARCH)
    for _ in range(2):  # offset trend along the table, then search again around it
        known = [(p, o) for p, o in zip(positions, offs) if o is not None]
        if len(known) < 3:
            break
        slope, icpt = np.polyfit([k[0] for k in known], [k[1] for k in known], 1)
        trend = [float(np.clip(icpt + slope * p, -2 * LINE_SEARCH, 2 * LINE_SEARCH)) for p in positions]
        offs = pick(trend, LINE_SEARCH // 2)
    found = [p + o if o is not None else None for p, o in zip(positions, offs)]
    offsets = [o for o in offs if o is not None]
    med = int(np.median(offsets)) if offsets else 0
    snapped = [f if f is not None else p + med for f, p in zip(found, positions)]
    return snapped, sum(f is not None for f in found), offsets


def refine_lines(warp_gray: np.ndarray, t: Template, masks=None) -> tuple[dict, dict]:
    L = t.regions["lines"]
    h, v = masks or line_masks(warp_gray)
    groups = []  # (key, mask, axis, span across the lines, min fraction of the span that must be line)
    for box, frac_y, frac_x, inset in (("grid", 0.2, 0.2, 20), ("roll", 0.3, 0.4, 10), ("mark", 0.3, 0.4, 10)):
        if f"{box}_x" not in L:
            continue  # the term-final cover has no mark boxes, the Class Test cover no grid
        x0, x1, y0, y1 = L[f"{box}_x"][0], L[f"{box}_x"][-1], L[f"{box}_y"][0], L[f"{box}_y"][-1]
        groups += [(f"{box}_y", h, "y", (x0 + 20, x1 - 20), frac_y), (f"{box}_x", v, "x", (y0 + inset, y1 - inset), frac_x)]
    out, stats_found, all_offsets = {}, 0, []
    for key, mask, axis, span, frac in groups:
        snapped, n, offs = _snap(mask, L[key], axis, span, frac)
        out[key] = snapped
        stats_found += n
        all_offsets += offs
    total = sum(len(L[g[0]]) for g in groups)
    stats = {"lines_found": stats_found, "lines_total": total,
             "max_line_offset_px": int(max((abs(o) for o in all_offsets), default=99))}
    return out, stats


def boxes_from_lines(lines: dict) -> dict:
    rx, ry = lines["roll_x"], lines["roll_y"]
    i = CELL_INSET
    cells = {}
    if "grid_x" in lines:
        gx, gy = lines["grid_x"], lines["grid_y"]
        cells = {f"q{q + 1}_{c}": [gx[ci + 1] + i, gy[q + 1] + i, gx[ci + 2] - i, gy[q + 2] - i]
                 for q in range(8) for ci, c in enumerate("abcd")}
    if "mark_x" in lines:  # Class Test: one digit per box, tens then units
        mx, my = lines["mark_x"], lines["mark_y"]
        cells = {f"mark_{k + 1}": [mx[k] + i, my[0] + i, mx[k + 1] - i, my[1] - i] for k in range(len(mx) - 1)}
    roll = [[rx[k] + i, ry[0] + i, rx[k + 1] - i, ry[1] - i] for k in range(7)]
    return {"cells": cells, "roll_boxes": roll}


def _border(mask: np.ndarray, expected: int, lo: int, hi: int, axis: str) -> int:
    """The printed border nearest `expected`, seen only along this box's own side, so a line that is tilted or
    bent across the table is still found where it passes this box. axis 'y' = a top / bottom border."""
    a = max(expected - BOX_SEARCH, 0)
    seg = mask[a:expected + BOX_SEARCH + 1, lo:hi] if axis == "y" else mask[lo:hi, a:expected + BOX_SEARCH + 1].T
    prof = (seg > 0).sum(1)
    ok = prof >= 0.5 * (hi - lo)
    rows = np.nonzero(ok)[0]
    if not len(rows):
        return expected  # border not visible here: keep the table line
    s = e = int(rows[np.argmin(np.abs(rows + a - expected))])
    while s > 0 and ok[s - 1]:
        s -= 1
    while e + 1 < len(ok) and ok[e + 1]:
        e += 1
    return a + (s + e) // 2  # the middle of that line


def fit_box(h: np.ndarray, v: np.ndarray, box: list[int]) -> list[int]:
    """Move one box's four sides onto its own printed borders (the box keeps CELL_INSET inside them). The table
    lines are one straight position each; near a corner of a stretched or bent page they can be ~10 px off."""
    i = CELL_INSET
    x0, y0, x1, y1 = box
    fit = [_border(v, x0 - i, y0, y1, "x") + i, _border(h, y0 - i, x0, x1, "y") + i,
           _border(v, x1 + i, y0, y1, "x") - i, _border(h, y1 + i, x0, x1, "y") - i]
    fit = [f if abs(f - b) >= BOX_MIN_MOVE else b for f, b in zip(fit, box)]
    ok = fit[2] - fit[0] > 0.7 * (x1 - x0) and fit[3] - fit[1] > 0.7 * (y1 - y0)
    return fit if ok else box


def classify_letter(warp_gray: np.ndarray, t: Template) -> tuple[str | None, dict]:
    """Which printed section letter (A/B) is on the sheet, by template matching."""
    if "letter_box" not in t.regions:
        return None, {}
    x0, y0, x1, y1 = t.regions["letter_box"]
    pad = 40
    region = warp_gray[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]
    scores = {}
    for name, ref in t.letters.items():
        if region.shape[0] >= ref.shape[0] and region.shape[1] >= ref.shape[1]:
            scores[name] = float(cv2.matchTemplate(region, ref, cv2.TM_CCOEFF_NORMED).max())
    if not scores:
        return None, scores
    best = max(scores, key=scores.get)
    others = [s for k, s in scores.items() if k != best]
    margin = scores[best] - (max(others) if others else 0)
    return (best if scores[best] > 0.5 and margin > 0.1 else None), scores


def ink_stats(mask: np.ndarray) -> tuple[int, int]:
    """(ink pixels, ink score) for a cell mask.

    Ink score = ink pixels in the biggest piece of writing, after joining broken
    faint strokes (7x7 closing). Pieces that only poke in from a cell edge (the tail
    of a digit written in the neighbouring cell) are ignored: they touch the border
    and reach less than 30% into the cell.
    Tuned on 1,860 labeled crops: written >= 186, blank <= 69 -> threshold 120.
    """
    h, w = mask.shape[:2]
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(joined)
    best = 0
    for i in range(1, n):
        x, y, bw, bh, _ = st[i]
        from_top_bottom = (y <= 1 or y + bh >= h - 1) and bh < 0.3 * h
        from_side = (x <= 1 or x + bw >= w - 1) and bw < 0.3 * w
        if from_top_bottom or from_side:
            continue
        best = max(best, int((mask[lab == i] > 0).sum()))
    return int((mask > 0).sum()), best


def align_sheet(img: np.ndarray, t: Template) -> dict:
    """Photo -> page flattened onto the template, every crop box, section letter and quality reasons.
    Returns {"ok": False, "reason": ...} when the cover is not recognised."""
    Hm, inliers, good = find_homography(img, t)
    if Hm is None or inliers < t.regions.get("min_inliers", MIN_INLIERS):  # CT cover: sparse print, lower
        return {"ok": False, "inliers": inliers, "reason": "cover not recognised - retake photo"}
    W, H = t.regions["canvas"]
    warp = cv2.warpPerspective(img, Hm, (W, H), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    wgray = cv2.cvtColor(warp, cv2.COLOR_BGR2GRAY)
    h, v = line_masks(wgray)
    lines, lstats = refine_lines(wgray, t, (h, v))
    boxes = boxes_from_lines(lines)
    boxes = {"cells": {n: fit_box(h, v, b) for n, b in boxes["cells"].items()},
             "roll_boxes": [fit_box(h, v, b) for b in boxes["roll_boxes"]]}
    letter, letter_scores = classify_letter(wgray, t)
    reasons = []
    if lstats["lines_found"] < 0.75 * lstats["lines_total"]:
        reasons.append(f"only {lstats['lines_found']}/{lstats['lines_total']} printed lines found")
    if lstats["max_line_offset_px"] > MAX_LINE_OFFSET_OK:
        reasons.append(f"lines up to {lstats['max_line_offset_px']} px off template")
    if letter is None and t.letters:  # the Class Test cover has no section letter
        reasons.append("section letter unclear")
    named = {f"roll_{k + 1}": b for k, b in enumerate(boxes["roll_boxes"])}
    named.update(boxes["cells"])
    if "letter_box" in t.regions:
        named["letter"] = t.regions["letter_box"]
    corners = cv2.perspectiveTransform(np.float32([[[0, 0]], [[0, H]], [[W, 0]], [[W, H]]]), np.linalg.inv(Hm))
    c = corners.reshape(-1, 2)
    page_px = float((np.linalg.norm(c[1] - c[0]) + np.linalg.norm(c[3] - c[2])) / 2)  # page height in the photo
    return {"ok": True, "warp": warp, "inliers": inliers, "matches": good, "lines": lines, "lstats": lstats,
            "page_px": page_px,
            "letter": letter, "letter_scores": letter_scores, "reasons": reasons, "named": named}


# ---- splitting a cell into single digits (used by 06 for training data and 09 for reading) ----
def pieces(mask: np.ndarray) -> list[np.ndarray]:
    """Ink pieces left-to-right, each as a full-size mask. Edge intrusions dropped.
    Only a 3x3 join: ink_strokes already repairs faint strokes, and a bigger join fuses close digits ("10")."""
    h, w = mask.shape
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(joined)
    out = []
    for i in range(1, n):
        x, y, bw, bh, _ = st[i]
        if ((y <= 1 or y + bh >= h - 1) and bh < 0.3 * h) or ((x <= 1 or x + bw >= w - 1) and bw < 0.3 * w):
            continue  # tail of a digit from the neighbouring cell
        m = np.where(lab == i, mask, 0).astype(np.uint8)
        if (m > 0).sum() >= MIN_PIECE:
            out.append(m)
    out.sort(key=lambda m: np.nonzero(m)[1].mean())
    # merge pieces that sit mostly on top of each other (e.g. the two strokes of a 4, a detached 5 bar)
    merged: list[np.ndarray] = []
    for m in out:
        if merged:
            ax = np.nonzero(merged[-1])[1]
            bx = np.nonzero(m)[1]
            overlap = min(ax.max(), bx.max()) - max(ax.min(), bx.min())
            if overlap > 0.5 * min(np.ptp(ax) + 1, np.ptp(bx) + 1):
                merged[-1] = cv2.bitwise_or(merged[-1], m)
                continue
        merged.append(m)
    return merged


def split_touching(m: np.ndarray) -> list[np.ndarray]:
    """Cut one piece holding two touching digits at the thinnest column near its middle."""
    xs = np.nonzero(m)[1]
    x0, x1 = xs.min(), xs.max()
    lo, hi = x0 + (x1 - x0) // 4, x1 - (x1 - x0) // 4
    cut = lo + int(np.argmin((m[:, lo:hi + 1] > 0).sum(0)))
    a, b = m.copy(), m.copy()
    a[:, cut:] = 0
    b[:, :cut] = 0
    return [a, b]


def ink_height(m: np.ndarray) -> int:
    ys = np.nonzero(m)[0]
    return int(ys.max() - ys.min() + 1)


def has_loop(m: np.ndarray) -> bool:
    """True if the ink encloses a hole of real size (a '0'), found as an inner contour."""
    closed = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cs, hier = cv2.findContours(closed, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hier is None:
        return False
    ys, xs = np.nonzero(m)
    box = (np.ptp(ys) + 1) * (np.ptp(xs) + 1)
    return any(h[3] >= 0 and cv2.contourArea(c) > 0.08 * box for c, h in zip(cs, hier[0]))


def join_fragments(ps: list[np.ndarray], keep: int = 1) -> list[np.ndarray]:
    """Join pieces shorter than half the tallest piece onto their nearest neighbour (broken faint strokes),
    never going below `keep` pieces."""
    ps = list(ps)
    while len(ps) > max(keep, 1):
        tallest = max(ink_height(m) for m in ps)
        i = min(range(len(ps)), key=lambda k: ink_height(ps[k]))
        if ink_height(ps[i]) >= 0.5 * tallest:
            break
        cx = [np.nonzero(m)[1].mean() for m in ps]
        j = min((k for k in range(len(ps)) if k != i), key=lambda k: abs(cx[k] - cx[i]))
        ps[j] = cv2.bitwise_or(ps[j], ps[i])
        del ps[i]
    return ps


def selftest() -> None:
    """Line snapping on drawn masks: a bent page (offsets growing along the table, past LINE_SEARCH) and a
    box edge beside the page frame (the box edge must win)."""
    tpl = [1546, 1723, 1873, 2024, 2173, 2325]          # template column lines of the marks table
    real = [1528, 1694, 1835, 1977, 2117, 2262]         # where they were on photo c006 (-18 ... -63 px)
    v = np.zeros((900, 2600), np.uint8)
    for x in real:
        v[:, x - 2:x + 3] = 255
    got, n, _ = _snap(v, tpl, "x", (100, 800), 0.2)
    assert n == len(tpl) and all(abs(g - r) <= 2 for g, r in zip(got, real)), ("bent page", got, real)
    v = np.zeros((900, 2600), np.uint8)                 # CT roll row: box edges at the template, frame 22 px right
    for x in [1437, 1561, 1683, 1805, 1928, 2049, 2170, 2300, 2322]:
        v[:, x - 2:x + 3] = 255
    got, _, _ = _snap(v, [1437, 1561, 1683, 1805, 1928, 2049, 2170, 2302], "x", (100, 800), 0.4)
    assert abs(got[-1] - 2300) <= 2, ("frame beside the last box", got)
    # one box near the corner of a stretched page: its bottom border runs 12 px lower than the table line said,
    # its right border 3 px off (noise: kept, a tighter cut drops ink written against the border)
    h, v = np.zeros((400, 400), np.uint8), np.zeros((400, 400), np.uint8)
    for y in (100, 252):
        h[y - 1:y + 2, 50:350] = 255
    for x in (100, 243):
        v[50:350, x - 1:x + 2] = 255
    i = CELL_INSET
    assert fit_box(h, v, [100 + i, 100 + i, 240 - i, 240 - i]) == [100 + i, 100 + i, 240 - i, 252 - i], "box fit"
    print("selftest ok")


if __name__ == "__main__":
    selftest()
