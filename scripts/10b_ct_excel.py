"""Class Test marks workbook from what 09b_read_ct.py read (one class test per workbook).

Usage:  .venv\\Scripts\\python.exe scripts\\10b_ct_excel.py
Needs:  reports\\ct_sheets.csv, reports\\ct_cells.csv and data\\processed\\<scan_id>\\read\\ (from 09b)
Writes: output\\SmartMark_CT_<date>_<time>.xlsx - a NEW file every run, nothing a teacher edited is overwritten.

Sheet 'Marks'  : one row per cover, sorted by roll: Roll No., Mark, Status, Cover, Notes.
                 Yellow = check it (the comment says why).
Sheet 'Review' : every yellow item with the photo of what was written.
Sheet 'Covers' : every photo with its status and reasons.
The app calls build() when "Class test" is selected (same name as 10_fill_excel.build).
"""
from __future__ import annotations

import re
import time
from importlib import import_module
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, PatternFill

from common import ROOT

term = import_module("10_fill_excel")
ct = import_module("09b_read_ct")
YELLOW, ORANGE, GREEN, BOLD = term.YELLOW, term.ORANGE, term.GREEN, term.BOLD
HEAD = PatternFill("solid", fgColor="DCE9F7")


def build(out: "Path | None" = None) -> Path:
    sheets = term.read_csv(ct.SHEETS_CSV)
    cells = {(c["scan_id"], c["cell"]): c for c in term.read_csv(ct.CELLS_CSV)}
    rows = sorted((s for s in sheets if s["status"] != "fail"),
                  key=lambda s: (not re.fullmatch(r"\d{7}", s["roll_no"]), s["roll_no"], s["scan_id"]))
    wb = Workbook()
    ws = wb.active
    ws.title = "Marks"
    for c, (title, width) in enumerate([("Roll No.", 12), ("Mark", 8), ("Status", 10), ("Cover", 10),
                                        ("Notes", 60)], start=1):
        cell = ws.cell(1, c, title)
        cell.font, cell.fill, cell.alignment = BOLD, HEAD, Alignment(horizontal="center")
        ws.column_dimensions["ABCDE"[c - 1]].width = width
    review, n_yellow = [], 0
    for r, s in enumerate(rows, start=2):
        sid, read_dir = s["scan_id"], ROOT / "data" / "processed" / s["scan_id"] / "read"
        roll_ok = re.fullmatch(r"\d{7}", s["roll_no"])
        ws.cell(r, 1, int(s["roll_no"]) if roll_ok else (s["roll_no"] or f"? ({sid})"))
        m = cells.get((sid, "mark"), {"value": "", "flag": "", "confidence": "", "note": ""})
        mc = ws.cell(r, 2, int(m["value"]) if m["value"] else None)
        mc.alignment = Alignment(horizontal="center")
        to_check = 0
        if m["flag"]:
            mc.fill = YELLOW
            mc.comment = Comment(f"Read: {m['value'] or 'blank'} (confidence {m['confidence']})\nWhy: {m['flag']}\n"
                                 f"Photo: {s['file']}", "SmartMark")
            n_yellow += 1
            to_check += 1
            review.append((s["roll_no"] or sid, sid, "mark", m["value"], m["confidence"], m["flag"],
                           read_dir / "mark.png"))
        elif m["note"]:
            mc.comment = Comment(f"{m['note']} - read as {m['value'] or 'empty'}", "SmartMark")
        if "roll" in s["reasons"]:
            ws.cell(r, 1).fill = YELLOW
            to_check += 1
            review.append((s["roll_no"] or sid, sid, "roll number", s["roll_no"] or "(none)", "", s["reasons"],
                           read_dir / "roll_row.png"))
        elif s["reasons"]:
            to_check += 1
        status = ws.cell(r, 3, "OK" if not to_check else f"CHECK {to_check}")
        status.fill = GREEN if status.value == "OK" else ORANGE
        ws.cell(r, 4, sid)
        ws.cell(r, 5, s["reasons"])
    ws.freeze_panes = "B2"

    rv = wb.create_sheet("Review")
    for i, h in enumerate(["Roll / cover", "Cover", "Item", "Read as", "Confidence", "Why it needs a look",
                           "Photo"], start=1):
        rv.cell(1, i, h).font = BOLD
    for i, (key, sid, item, val, conf, why, img) in enumerate(review, start=2):
        for j, v in enumerate([key, sid, item, val, conf, why], start=1):
            rv.cell(i, j, v).alignment = Alignment(vertical="center", wrap_text=True)
        rv.row_dimensions[i].height = 60
        if img.exists():
            im = XLImage(str(img))
            fit = min(72 / im.height, 340 / im.width)
            im.height, im.width = round(im.height * fit), round(im.width * fit)
            rv.add_image(im, f"G{i}")
    for letter, w in zip("ABCDEFG", (14, 8, 12, 9, 11, 42, 50)):
        rv.column_dimensions[letter].width = w

    cv = wb.create_sheet("Covers")
    for j, h in enumerate(["Cover", "Photo", "Status", "Roll read", "Mark read", "Reasons"], start=1):
        cv.cell(1, j, h).font = BOLD
    for i, s in enumerate(sheets, start=2):
        for j, k in enumerate(["scan_id", "file", "status", "roll_no", "mark", "reasons"], start=1):
            cv.cell(i, j, s[k])
    for letter, w in zip("ABCDEF", (10, 40, 9, 11, 10, 70)):
        cv.column_dimensions[letter].width = w

    term.OUT_DIR.mkdir(exist_ok=True)
    out = out or term.OUT_DIR / time.strftime("SmartMark_CT_%Y%m%d_%H%M%S.xlsx")
    wb.save(out)
    chk = load_workbook(out)["Marks"]  # self-check: reopen and count
    yellow = sum(1 for c in chk["B"][1:] if c.fill.fgColor.rgb in ("00FFF2A8", "FFFFF2A8"))
    assert chk.max_row - 1 == len(rows) and yellow == n_yellow, (chk.max_row - 1, len(rows), yellow, n_yellow)
    print(f"CT covers: {len(rows)} | marks to check: {n_yellow} | review rows: {len(review)}")
    return out


def main() -> None:
    print(f"Saved: {build().relative_to(ROOT)}")


if __name__ == "__main__":
    main()
