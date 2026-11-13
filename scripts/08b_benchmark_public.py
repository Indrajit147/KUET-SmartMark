"""Milestone 8: compare digit models on public handwriting they did not train on, through the real cell reader.

Usage:
    .venv\\Scripts\\python.exe scripts\\08b_benchmark_public.py                         models\\digit_cnn.onnx
    .venv\\Scripts\\python.exe scripts\\08b_benchmark_public.py path\\to\\old.onnx path\\to\\new.onnx

Each sample is painted in red on a cover-sized cell and goes through 09_read_sheets.read_crop:
  single     one EMNIST test digit
  apart      two EMNIST test digits, not touching (value 0-35)
  touching   UFPR touching pair from held-out writers (value 0-35)
  struck     EMNIST test digits with a real pen stroke from the unseen 'test' split; the right answer is empty
A value is "flagged" like on a real cover: confidence below 0.85 or a mark above 35.
The number that matters is "silent": wrong and not flagged - nobody would check it.
The covers remain the real test: this only shows handwriting and strokes from outside the demo covers.
"""
from __future__ import annotations

import argparse
import importlib
import sys
from collections import defaultdict

import cv2
import numpy as np

from common import ROOT

imp = importlib.import_module("07b_import_touching_strikes")
reader = importlib.import_module("09_read_sheets")

CELL = (126, 136)
N = 1500
MAX_VALUE = reader.MAX_MARK


def paint(mask: np.ndarray) -> np.ndarray:
    """White-on-black ink -> red pen on paper in a cover-sized cell, like a real crop."""
    h, w = mask.shape
    s = min(1.0, (CELL[1] - 16) / w, (CELL[0] - 16) / h)
    if s < 1.0:
        mask = cv2.resize(mask, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        h, w = mask.shape
    a = np.zeros(CELL, np.float32)
    y, x = (CELL[0] - h) // 2, (CELL[1] - w) // 2
    a[y:y + h, x:x + w] = mask / 255.0
    a = cv2.GaussianBlur(a, (3, 3), 0)[..., None]
    paper, ink = np.array((215, 225, 232), np.float32), np.array((45, 40, 185), np.float32)
    return (paper * (1 - a) + ink * a).astype(np.uint8)


def samples(rng: np.random.Generator):
    """Yield (test name, detail, painted cell, expected value)."""
    pub = np.load(imp.PUBLIC, allow_pickle=False)
    test = np.array(["test" in s for s in pub["source"]])
    x, y = pub["images"][test], pub["labels"][test].astype(int)

    for i in rng.choice(len(x), N, replace=False):
        m = imp.digit_canvas(x[i:i + 1], rng)
        yield "single", "", paint(((m > 90) * 255).astype(np.uint8)), str(y[i])

    by_digit = [np.nonzero(y == d)[0] for d in range(10)]
    for _ in range(N):
        v = int(rng.integers(10, MAX_VALUE + 1))  # a real mark
        a, b = (int(rng.choice(by_digit[d])) for d in (v // 10, v % 10))
        size = int(rng.integers(imp.INK_HEIGHT[0], imp.INK_HEIGHT[1] + 1))
        big = [cv2.resize(x[k], (size, size), interpolation=cv2.INTER_CUBIC) for k in (a, b)]
        m = np.hstack([big[0], np.zeros((size, 6), np.uint8), big[1]])
        yield "apart", "", paint(((m > 90) * 255).astype(np.uint8)), str(v)

    pairs = [p for p in imp.touching_files() if p[3] % imp.TEST_WRITER_MOD == 0 and p[1] * 10 + p[2] <= MAX_VALUE]
    for k in rng.choice(len(pairs), min(N, len(pairs)), replace=False):
        path, tens, units, _, _ = pairs[k]
        m = imp.pair_mask(path, int(rng.integers(imp.INK_HEIGHT[0], imp.INK_HEIGHT[1] + 1)))
        if m is not None:
            yield "touching", "", paint(m), str(tens * 10 + units)

    strokes = imp.load_strokes(("test",))
    for _ in range(N):
        stroke, kind = strokes[int(rng.integers(len(strokes)))]
        picks = x[rng.integers(len(x), size=2 if rng.random() < 0.4 else 1)]
        yield "struck", kind, paint(imp.strike_over(imp.digit_canvas(picks, rng), stroke, rng)), ""


def is_flagged(res: dict) -> bool:
    if res["conf"] < reader.CONF_THRESHOLD:
        return True
    return bool(res["value"]) and int(res["value"]) > MAX_VALUE


def run(model_path: str, data: list) -> dict:
    net = cv2.dnn.readNetFromONNX(model_path)
    tally = defaultdict(lambda: defaultdict(int))
    for name, detail, cell, want in data:
        res = reader.read_crop(net, cell, single=False)
        right, flagged = res["value"] == want, is_flagged(res)
        for key in ([name, f"struck/{detail}"] if detail else [name]):
            t = tally[key]
            t["n"] += 1
            t["right"] += right
            t["flagged"] += flagged
            t["silent"] += (not right) and not flagged
            t["silent_empty"] += (not right) and not flagged and res["value"] == ""
    return tally


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="*", default=[str(reader.MODEL)])
    args = ap.parse_args()
    data = list(samples(np.random.default_rng(0)))
    lines = [f"Samples: {len(data)} (same samples for every model)"]
    for path in args.models:
        tally = run(path, data)
        lines.append(f"\n{path}")
        lines.append(f"  {'test':24s} {'n':>5s} {'right':>7s} {'flagged':>8s} {'silent':>7s} {'silent-empty':>13s}")
        for k in sorted(tally, key=lambda k: (k.startswith('struck/'), k)):
            t = tally[k]
            lines.append(f"  {k:24s} {t['n']:5d} {t['right'] / t['n']:7.1%} {t['flagged'] / t['n']:8.1%} "
                         f"{t['silent'] / t['n']:7.1%} {t['silent_empty'] / t['n']:13.1%}")
    text = "\n".join(lines)
    (ROOT / "reports" / "m8_benchmark.txt").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    sys.exit(main())
