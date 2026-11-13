"""Milestone 8: extra public training data - touching digit pairs and real pen strike-outs.

Sources (see docs\\DEVELOPMENT.md step 9b for the download):
  data\\external\\ufpr_touching\\   UFPR Touching Pairs: 79,466 pairs built from NIST SD19 digits, with true cut points
  data\\external\\strikethrough\\   Heil et al. Single-Writer Strikethrough: 756 real struck words + clean copies

The model reads one digit at a time, so both are turned into what the reader really sees:
  - touching pair -> cut with sm_align.split_touching -> two labelled digits, each with a bit of its neighbour left on.
    Pairs the splitter cuts far from the true point are dropped: those halves are not readable digits.
  - struck word minus its clean copy = a real pen stroke -> drawn over EMNIST digits -> class x.
Writers are split by id (touching) and strokes by the dataset's own split, so scripts\\08b can test on unseen ones.

Writes data\\digits\\public_extra.npz (images uint8 N x 28 x 28, labels uint8, kind str) and
data\\preview\\m8_extra.jpg.  Self-test:  scripts\\07b_import_touching_strikes.py --selftest
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import cv2
import numpy as np

from common import PREVIEW_DIR, ROOT
from sm_align import split_touching, to_mnist

EXTERNAL = ROOT / "data" / "external"
TOUCHING = EXTERNAL / "ufpr_touching" / "BaseSinteticaClassificada"
STRIKES = EXTERNAL / "strikethrough"
PUBLIC = ROOT / "data" / "digits" / "public.npz"
OUT = ROOT / "data" / "digits" / "public_extra.npz"

X = 10  # class index of scribble / crossed-out
MAX_CUT_ERROR = 0.12  # of the pair's width: a cut further than this from the true point is a bad cut
TEST_WRITER_MOD = 7  # every 7th touching-pair writer is kept for testing
N_STRUCK = 16000
# Real digit size on a cover: 57 px high (44-73), strokes about 6 px; pairs are scaled to match.
INK_HEIGHT = (44, 73)


# ---------------------------------------------------------------- touching pairs
def read_true_cut(txt: Path) -> float | None:
    """Mean x of the true cut segment. The file ends with a line like '36 - 7<tab>33 - 14'."""
    try:
        lines = [ln for ln in txt.read_text(errors="replace").splitlines() if " - " in ln and "X1" not in ln]
        a, b = lines[-1].split("\t")
        return (float(a.split("-")[0]) + float(b.split("-")[0])) / 2
    except (IndexError, ValueError):
        return None


def touching_files(root: Path = TOUCHING):
    """Yield (image path, tens digit, units digit, writer id, true-cut txt path)."""
    for img in sorted(root.glob("[0-9][0-9]/*/img*.tif")):
        cls = img.parent.parent.name
        stem = img.stem[3:]  # img0001_13_12 -> 0001_13_12
        yield img, int(cls[0]), int(cls[1]), int(stem.split("_")[0]), img.parent.parent / f"{stem}.txt"


def pair_mask(path: Path, height: int) -> np.ndarray | None:
    """White ink on black at cover size, or None for an unreadable file."""
    im = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if im is None or im.min() == im.max():
        return None
    s = height / im.shape[0]
    m = cv2.resize(255 - im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return ((m > 127) * 255).astype(np.uint8)


def cut_halves(m: np.ndarray, true_x: float, scale: float) -> tuple[list[np.ndarray], float]:
    """(halves, error of the splitter's cut as a fraction of pair width)."""
    a, b = split_touching(m)
    if not a.any() or not b.any():
        return [], 1.0
    cut = np.nonzero(a)[1].max() + 1
    return [a, b], abs(cut - true_x * scale) / m.shape[1]


def load_touching(rng: np.random.Generator):
    xs, ys, kept, seen, errors = [], [], 0, 0, []
    for img, tens, units, writer, txt in touching_files():
        if writer % TEST_WRITER_MOD == 0:
            continue  # held out for scripts\\08b
        true_x = read_true_cut(txt)
        h = int(rng.integers(INK_HEIGHT[0], INK_HEIGHT[1] + 1))
        m = pair_mask(img, h)
        if m is None or true_x is None:
            continue
        seen += 1
        scale = h / cv2.imread(str(img), cv2.IMREAD_GRAYSCALE).shape[0]
        halves, err = cut_halves(m, true_x, scale)
        errors.append(err)
        if err > MAX_CUT_ERROR:
            continue
        kept += 1
        for half, label in zip(halves, (tens, units)):
            xs.append(to_mnist(half))
            ys.append(label)
    errors = np.array(errors)
    print(f"  touching pairs: {seen} read (training writers), {kept} cut within {MAX_CUT_ERROR:.0%} of the true point "
          f"({kept / max(seen, 1):.1%}); median cut error {np.median(errors):.1%}")
    return np.stack(xs), np.array(ys, np.uint8)


# ---------------------------------------------------------------- real pen strokes
def load_strokes(splits: tuple[str, ...]) -> list[tuple[np.ndarray, str]]:
    """Struck word minus its clean copy, cropped to the stroke: [(white-on-black mask, stroke type)]."""
    out = []
    for split in splits:
        folder = STRIKES / split
        with next((folder / "struck").glob("*.csv")).open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            a = cv2.imread(str(folder / "struck" / r["image_id"]), cv2.IMREAD_GRAYSCALE)
            b = cv2.imread(str(folder / "struck_gt" / r["image_id"]), cv2.IMREAD_GRAYSCALE)
            if a is None or b is None or a.shape != b.shape:
                continue
            d = cv2.subtract(b, a)
            d = ((d > 60) * 255).astype(np.uint8)
            # the photos are not perfectly registered: drop the thin ghost of the word, keep the stroke
            d = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            n, lab, st, _ = cv2.connectedComponentsWithStats(d)
            keep = [i for i in range(1, n) if st[i, cv2.CC_STAT_AREA] >= 120]
            if not keep:
                continue
            m = np.isin(lab, keep).astype(np.uint8) * 255
            ys, xs = np.nonzero(m)
            out.append((m[ys.min():ys.max() + 1, xs.min():xs.max() + 1], r["strike_type"]))
    return out


def digit_canvas(digits: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """One or two 28x28 digits at cover size, white on black."""
    size = int(rng.integers(INK_HEIGHT[0], INK_HEIGHT[1] + 1))
    big = [cv2.resize(d, (size, size), interpolation=cv2.INTER_CUBIC) for d in digits]
    if len(big) == 1:
        return big[0]
    overlap = int(rng.integers(0, size // 4))
    c = np.zeros((size, 2 * size - overlap), np.uint8)
    c[:, :size] = big[0]
    c[:, size - overlap:] = np.maximum(c[:, size - overlap:], big[1])
    return c


def strike_over(digit: np.ndarray, stroke: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Draw a real stroke across a digit canvas: it spans the writing and may run past it."""
    h, w = digit.shape
    sw = max(8, int(w * rng.uniform(0.9, 1.4)))
    sh = max(3, int(stroke.shape[0] * sw / stroke.shape[1]))
    sh = min(sh, int(h * 1.3))  # a long flat word stroke must not become taller than the mark
    s = cv2.resize(stroke, (sw, sh), interpolation=cv2.INTER_AREA)
    H, W = max(h, sh) + 8, max(w, sw) + 8
    c = np.zeros((H, W), np.uint8)
    dy, dx = (H - h) // 2, (W - w) // 2
    c[dy:dy + h, dx:dx + w] = digit
    y = int(np.clip(dy + h * rng.uniform(1 / 6, 5 / 6) - sh / 2, 0, H - sh))  # the stroke crosses the writing
    x = (W - sw) // 2
    c[y:y + sh, x:x + sw] = np.maximum(c[y:y + sh, x:x + sw], s)
    return ((c > 90) * 255).astype(np.uint8)


def make_struck(strokes, digits: np.ndarray, n: int, rng: np.random.Generator) -> np.ndarray:
    out = np.empty((n, 28, 28), np.uint8)
    for i in range(n):
        stroke = strokes[int(rng.integers(len(strokes)))][0]
        pair = rng.random() < 0.4
        picks = digits[rng.integers(len(digits), size=2 if pair else 1)]
        m = strike_over(digit_canvas(picks, rng), stroke, rng)
        if pair and rng.random() < 0.5:  # the reader also tries the two halves of a wide piece
            halves = [p for p in split_touching(m) if p.any()]
            m = halves[int(rng.integers(len(halves)))]
        out[i] = to_mnist(m)
    return out


# ---------------------------------------------------------------- main
def _selftest() -> None:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "c.txt"
        p.write_text("/home/x/1.tif\n/home/x/2.tif\nX1 - Y1\t X2 - Y2\n36 - 7\t33 - 14\n\n")
        assert read_true_cut(p) == 34.5
        p.write_text("nothing here")
        assert read_true_cut(p) is None
    m = np.zeros((60, 80), np.uint8)
    m[5:55, 5:35] = 255
    m[5:55, 45:75] = 255
    m[28:32, 35:45] = 255  # a thin bridge
    halves, err = cut_halves(m, 40.0, 1.0)
    assert len(halves) == 2 and err <= MAX_CUT_ERROR, err
    rng = np.random.default_rng(0)
    digit = np.zeros((56, 56), np.uint8)
    digit[10:46, 20:36] = 255
    line = np.full((6, 200), 255, np.uint8)
    struck = strike_over(digit, line, rng)
    assert (struck > 0).sum() > (digit > 0).sum(), "the stroke must add ink"
    assert make_struck([(line, "SINGLE_LINE")], np.zeros((3, 28, 28), np.uint8) + 200, 4, rng).shape == (4, 28, 28)
    print("selftest ok")


def main() -> None:
    if "--selftest" in sys.argv:
        _selftest()
        return
    for need in (TOUCHING, STRIKES / "train", STRIKES / "validation", PUBLIC):
        if not need.exists():
            raise SystemExit(f"Missing {need} - see docs\\DEVELOPMENT.md step 9b")
    rng = np.random.default_rng(0)
    tx, ty = load_touching(rng)
    pub = np.load(PUBLIC, allow_pickle=False)
    digits = pub["images"][np.array(["test" not in s for s in pub["source"]])]
    strokes = load_strokes(("train", "validation"))  # the 'test' split stays unseen for scripts\\08b
    print(f"  real pen strokes: {len(strokes)} from the train + validation splits")
    sx = make_struck(strokes, digits, N_STRUCK, rng)
    images = np.concatenate([tx, sx])
    labels = np.concatenate([ty, np.full(len(sx), X, np.uint8)])
    kind = np.array(["touching"] * len(tx) + ["struck"] * len(sx))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT, images=images, labels=labels, kind=kind)
    show = np.concatenate([tx[rng.integers(len(tx), size=150)], sx[:150]])
    grid = np.vstack([np.hstack(list(show[i:i + 30])) for i in range(0, 300, 30)])
    cv2.imwrite(str(PREVIEW_DIR / "m8_extra.jpg"), cv2.resize(grid, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST))
    print(f"Extra data: {len(tx)} touching halves + {len(sx)} struck -> {OUT.relative_to(ROOT)} | "
          f"per class: {np.bincount(labels, minlength=11).tolist()}")
    print("Check data\\preview\\m8_extra.jpg: top half = digits with a bit of a neighbour, bottom half = crossed out.")


if __name__ == "__main__":
    main()
