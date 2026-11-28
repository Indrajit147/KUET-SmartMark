"""Read Class Test covers - photo -> roll number + mark (two boxes: tens, units).

Usage:
    .venv\\Scripts\\python.exe scripts\\09b_read_ct.py                   every photo in data\\raw_ct\\
    .venv\\Scripts\\python.exe scripts\\09b_read_ct.py D:\\scans\\ct1     a folder (or list of photos)
Options: --threshold 0.85  digits read with lower confidence are flagged for the teacher

Same rules as the term-final reader (09): nothing doubtful is guessed.
  - a digit below the confidence threshold, or a mark above CT_MAX_MARK            -> flag
  - a crossed-out digit (class x) is read as empty; a clean digit beside it counts
  - both mark boxes empty, more than one digit in a box, or only the tens box filled -> flag
  - roll boxes empty / unclear, or the same roll twice in a batch                     -> sheet flagged
  - a Term-final cover scanned here is refused with a hint to switch
Writes reports\\ct_sheets.csv, reports\\ct_cells.csv, reports\\ct_evaluation.txt, data\\preview\\ct\\<scan_id>.jpg
and data\\processed_ct\\<scan_id>\\read\\ (roll_row.png, mark.png) for the review screen and the Excel review sheet.
The app uses this module instead of 09 when "Class test" is selected; the functions have the same names.
"""
from __future__ import annotations

import argparse
import csv
import shutil
import time
from collections import Counter
from importlib import import_module
from pathlib import Path

import cv2
import numpy as np

from common import ANNOTATION_DIR, PREVIEW_DIR, REPORT_DIR, ROOT
from sm_align import (CT_TEMPLATE_DIR, INK_DARK, INK_REF_CONTRAST, TEMPLATE_DIR, align_sheet, load_template,
                      page_contrast)

term = import_module("09_read_sheets")
read_crop, collect, CONF_THRESHOLD = term.read_crop, term.collect, term.CONF_THRESHOLD
UNREAD_INK, FAINT, TINY = term.UNREAD_INK, term.FAINT, term.TINY

CT_MAX_MARK = 20
# its own crop folder: camera covers are c001, c002 ... in both forms, so a shared folder mixed them up
CROPS = ROOT / "data" / "processed_ct"
RAW_CT = ROOT / "data" / "raw_ct"
LABELS_XLSX = ANNOTATION_DIR / "SmartMark_CT_labels.xlsx"  # real labels: kept out of git
SHEETS_CSV, CELLS_CSV, PREVIEW_SUB = "ct_sheets.csv", "ct_cells.csv", "ct"
MARK_CELLS = ["mark"]  # the one value per cover the teacher checks; mark_1 / mark_2 are its two boxes
_TERM = None  # term-final template, loaded only to explain a refused photo


def read_mark(net, crop, dark: float, threshold: float) -> tuple[dict, list[dict]]:
    """Tens and units box -> the mark cell {'value', 'conf', 'note', 'flag'} and the two box reads."""
    boxes = [read_crop(net, crop(f"mark_{k}"), single=False, dark=dark) for k in (1, 2)]
    digits = [b["value"] for b in boxes]
    flags = [f"box {k + 1}: {b['note']}" for k, b in enumerate(boxes) if b["note"] in (UNREAD_INK, FAINT, TINY)]
    conf = min(b["conf"] for b in boxes)
    if conf < threshold:
        flags.append(f"low confidence {conf:.2f}")
    if any(len(d) > 1 for d in digits):
        flags.append("more than one digit in a box")
    value = "".join(digits)
    if not value:
        flags.append("mark boxes empty")
    elif digits[0] and not digits[1]:
        flags.append("only the tens box is filled")
    value = str(int(value)) if value else ""
    if value and int(value) > CT_MAX_MARK:
        flags.append(f"mark above {CT_MAX_MARK}")
    note = "; ".join(f"box {k + 1}: {b['note']}" for k, b in enumerate(boxes) if b["note"])
    return {"value": value, "conf": conf, "note": note, "flag": "; ".join(flags)}, boxes


def read_sheet(net, t, img: np.ndarray, threshold: float) -> dict:
    global _TERM
    a = align_sheet(img, t)
    if not a["ok"]:
        _TERM = _TERM or load_template(TEMPLATE_DIR)
        why = "this is a Term-final cover - switch SmartMark to Term final" if align_sheet(img, _TERM)["ok"] \
            else a["reason"]
        return {"status": "fail", "reasons": [why], "section": "", "roll": "", "cells": {}}
    if a["page_px"] < term.MIN_PAGE_PX:
        return {"status": "fail", "section": "", "roll": "", "cells": {},
                "reasons": [f"photo resolution too low (page {a['page_px']:.0f} px tall, needs {term.MIN_PAGE_PX}+): "
                            "move the camera closer so the cover fills the picture, phone held upright"]}
    warp, named = a["warp"], a["named"]
    dark = INK_DARK * min(1.0, page_contrast(warp, named) / INK_REF_CONTRAST)
    if a["page_px"] < term.FULL_PAGE_PX:
        threshold = max(threshold, term.LOWRES_THRESHOLD)

    def crop(name):
        x0, y0, x1, y1 = named[name]
        return warp[y0:y1, x0:x1]
    reasons = [r for r in a["reasons"] if not any(p in r for p in term.PAGE_NOTES)]
    mark, boxes = read_mark(net, crop, dark, threshold)
    cells = {"mark": mark, **{f"mark_{k + 1}": {**b, "flag": ""} for k, b in enumerate(boxes)}}
    roll_reads = [read_crop(net, crop(f"roll_{k + 1}"), single=True, dark=dark) for k in range(7)]
    roll = "".join(r["value"] for r in roll_reads)
    roll_conf = min(r["conf"] for r in roll_reads)
    if not roll:
        reasons.append("roll boxes empty - read the roll number on the cover")
    elif len(roll) != 7 or any(not r["value"] for r in roll_reads):
        reasons.append(f"roll number incomplete ({roll!r})")
    elif roll_conf < threshold:
        reasons.append(f"roll number unsure (confidence {roll_conf:.2f})")
    for k, r in enumerate(roll_reads):
        cells[f"roll_{k + 1}"] = {**r, "flag": ""}
    flagged = ["mark"] if mark["flag"] else []
    return {"status": "review" if reasons or flagged else "ok", "reasons": reasons, "section": "", "roll": roll,
            "roll_conf": roll_conf, "cells": cells, "flagged": flagged, "warp": warp, "named": named}


def preview(sid, res, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tile = 120
    canvas = np.full((tile * 2 + 60, tile * 7, 3), 255, np.uint8)
    cv2.putText(canvas, f"{sid}  roll {res['roll'] or '?'}  mark {res['cells']['mark']['value'] or '?'}  "
                        f"{res['status']}", (6, 36), 0, 0.9, (0, 0, 0), 2)
    warp, named = res["warp"], res["named"]
    for r, c, name in [(0, k, f"roll_{k + 1}") for k in range(7)] + [(1, 5, "mark_1"), (1, 6, "mark_2")]:
        x0, y0, x1, y1 = named[name]
        cell = res["cells"][name]
        flagged = name.startswith("mark") and res["cells"]["mark"]["flag"]
        colour = (0, 140, 255) if flagged else ((0, 160, 0) if cell["value"] else (200, 200, 200))
        y, x = 60 + r * tile + 3, c * tile + 3
        canvas[y:y + tile - 6, x:x + tile - 6] = cv2.resize(warp[y0:y1, x0:x1], (tile - 6, tile - 6),
                                                           interpolation=cv2.INTER_AREA)
        cv2.rectangle(canvas, (x - 2, y - 2), (x + tile - 5, y + tile - 5), colour, 3)
        if cell["value"]:
            cv2.putText(canvas, cell["value"], (x + 4, y + 28), 0, 1.0, (255, 0, 0), 2)
    cv2.putText(canvas, "Mark", (3 * tile + 40, 60 + tile + 70), 0, 1.2, (90, 90, 90), 2)
    cv2.imwrite(str(path), canvas, [cv2.IMWRITE_JPEG_QUALITY, 80])


def save_crops(sid: str, res: dict) -> None:
    """Crops the review screen and the Excel review sheet show: the roll-box row and both mark boxes."""
    out = CROPS / sid / "read"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    warp, n = res["warp"], res["named"]
    for name, (a, b) in {"roll_row": ("roll_1", "roll_7"), "mark": ("mark_1", "mark_2")}.items():
        x0, y0, x1, y1 = n[a][0], n[a][1], n[b][2], n[b][3]
        cv2.imwrite(str(out / f"{name}.png"), warp[y0:y1, x0:x1])


def load_labels() -> dict:
    """Verified labels from annotations\\SmartMark_CT_labels.xlsx: {scan: {'roll_no', 'mark_1', 'mark_2'}}."""
    if not LABELS_XLSX.exists():
        return {}
    from openpyxl import load_workbook
    ws = load_workbook(LABELS_XLSX, read_only=True, data_only=True).active
    rows = ws.iter_rows(values_only=True)
    head = [str(h).strip().lower() if h is not None else "" for h in next(rows)]
    out = {}
    for row in rows:
        r = {h: ("" if v is None else str(v).strip()) for h, v in zip(head, row)}
        if r.get("scan") and r.get("label_status", "").lower() == "verified":
            out[r["scan"]] = r
    return out


def label_mark(lab: dict) -> str:
    digits = "".join(d for d in (lab["mark_1"], lab["mark_2"]) if d.isdigit())
    return str(int(digits)) if digits else ""


def evaluate(results: dict, threshold: float) -> list[str]:
    labels = load_labels()
    ids = [s for s in results if s in labels and results[s]["status"] != "fail"]
    if not ids:
        return []
    lines = [f"== labeled CT covers: {len(ids)} (training covers included - optimistic)"]
    for th in sorted({0.5, 0.7, 0.8, 0.9, 0.95, threshold}):
        acc = acc_wrong = flagged = 0
        for s in ids:
            m = results[s]["cells"]["mark"]
            rule = any(f and not f.startswith("low confidence") for f in m["flag"].split("; "))
            if m["conf"] < th or rule:
                flagged += 1
            else:
                acc += 1
                acc_wrong += m["value"] != label_mark(labels[s])
        lines.append(f"  threshold {th:.2f}: marks flagged {flagged}/{len(ids)} | accepted {acc}, of which WRONG "
                     f"{acc_wrong}")
    rolls = [(results[s]["roll"], labels[s]["roll_no"], bool(results[s]["reasons"])) for s in ids]
    lines.append(f"  roll numbers: {sum(r == t for r, t, _ in rolls)}/{len(rolls)} exactly right; "
                 f"wrong and NOT flagged: {sum(r != t and not f for r, t, f in rolls)}")
    return lines


def load_model():
    if not term.MODEL.exists():
        raise SystemExit("models\\digit_cnn.onnx missing - run scripts\\08_train_digits.py first")
    return cv2.dnn.readNetFromONNX(str(term.MODEL)), load_template(CT_TEMPLATE_DIR)


def read_one(net, t, path: Path, sid: str, threshold: float = CONF_THRESHOLD) -> dict:
    img = cv2.imread(str(path))
    res = read_sheet(net, t, img, threshold) if img is not None else \
        {"status": "fail", "reasons": ["cannot open image"], "section": "", "roll": "", "cells": {}}
    res["file"] = str(path)
    if res["status"] != "fail":
        preview(sid, res, PREVIEW_DIR / PREVIEW_SUB / f"{sid}.jpg")
        save_crops(sid, res)
    return res


def write_reports(results: dict, threshold: float = CONF_THRESHOLD) -> list[str]:
    """Batch checks + reports for everything read so far. Safe to call again after each new photo."""
    dup_note = "cover in this batch"
    dup = Counter(r["roll"] for r in results.values() if r["roll"])
    for r in results.values():
        r["reasons"] = [x for x in r["reasons"] if not x.endswith(dup_note)]
        if r["roll"] and dup[r["roll"]] > 1:
            r["reasons"].append(f"roll {r['roll']} has more than one {dup_note}")
        if r["status"] != "fail":
            r["status"] = "review" if r["reasons"] or r.get("flagged") else "ok"
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    with (REPORT_DIR / SHEETS_CSV).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scan_id", "file", "status", "section", "roll_no", "flagged_cells", "reasons", *MARK_CELLS])
        for sid, r in results.items():
            w.writerow([sid, r["file"], r["status"], r["section"], r["roll"], " ".join(r.get("flagged", [])),
                        "; ".join(r["reasons"]), *[r["cells"].get(c, {}).get("value", "") for c in MARK_CELLS]])
    with (REPORT_DIR / CELLS_CSV).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scan_id", "cell", "value", "confidence", "flag", "note"])
        for sid, r in results.items():
            for c, v in r["cells"].items():
                w.writerow([sid, c, v["value"], f"{v['conf']:.3f}", v["flag"], v["note"]])
    st = Counter(r["status"] for r in results.values())
    summary = [f"CT covers: {len(results)} | ok {st['ok']} | review {st['review']} | fail {st['fail']} "
               f"(threshold {threshold})"]
    summary += evaluate(results, threshold)
    (REPORT_DIR / "ct_evaluation.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    return summary


def run(files: list[Path], ids: dict, threshold: float = CONF_THRESHOLD, progress=None) -> list[str]:
    net, t = load_model()
    (PREVIEW_DIR / PREVIEW_SUB).mkdir(parents=True, exist_ok=True)
    results = {}
    for n, path in enumerate(files, start=1):
        t0 = time.time()
        sid = ids[path]
        res = results[sid] = read_one(net, t, path, sid, threshold)
        mark = res["cells"].get("mark", {}).get("value", "")
        line = (f"{sid}: {res['status']:6s} roll {res['roll'] or '?':7s} mark {mark or '?':2s}  "
                f"{'; '.join(res['reasons'] + [res['cells']['mark']['flag']] if res.get('flagged') else res['reasons'])}"
                f"  ({time.time() - t0:.1f}s)")
        (progress or (lambda i, k, txt: print(txt, flush=True)))(n, len(files), line)
    return write_reports(results, threshold)


def selftest() -> None:
    """Mark-box rules on drawn digits: '1''5' -> 15 ok; '2''5' -> 25 flagged above the CT maximum; empty -> flagged."""
    net, _ = load_model()
    paper, pen = (215, 225, 232), (60, 50, 180)

    def box(d):
        c = np.full((186, 166, 3), paper, np.uint8)
        if d == "1":
            cv2.line(c, (83, 50), (83, 140), pen, 6, cv2.LINE_AA)
        elif d:
            cv2.putText(c, d, (45, 140), cv2.FONT_HERSHEY_SIMPLEX, 3.2, pen, 7, cv2.LINE_AA)
        return c
    for digits, value, flag in ((("1", "5"), "15", ""), (("2", "5"), "25", "mark above"), (("", ""), "", "empty")):
        boxes = {f"mark_{k + 1}": box(d) for k, d in enumerate(digits)}
        m, _ = read_mark(net, lambda n: boxes[n], INK_DARK, CONF_THRESHOLD)
        assert m["value"] == value and (flag in m["flag"] if flag else "mark above" not in m["flag"]), (digits, m)
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="*", help="photos or folders (default: data\\raw_ct)")
    ap.add_argument("--threshold", type=float, default=CONF_THRESHOLD)
    ap.add_argument("--selftest", action="store_true", help="check the mark-box rules, then exit")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    files, ids = collect(args.inputs or [RAW_CT])
    print("\n" + "\n".join(run(files, ids, args.threshold)))
    print("Results: reports\\ct_sheets.csv, reports\\ct_cells.csv | previews: data\\preview\\ct\\")


if __name__ == "__main__":
    main()
