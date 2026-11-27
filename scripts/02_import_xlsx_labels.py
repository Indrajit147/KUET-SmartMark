"""Copy labels from annotations/SmartMark_labels.xlsx into annotations/sheet_labels.csv.

The Excel sheet is the place you type labels; sheet_labels.csv is what the validator (and later milestones)
read. The workbook has ONE ROW PER STUDENT: the Section A photo (scan_A, Q1-Q4) and the Section B photo
(scan_B, Q5-Q8) of the same roll number. Each photo becomes its own row in sheet_labels.csv. Photos are
matched by file name (a2121 or a2121.jpg). Start a new workbook by copying SmartMark_label_template.xlsx.

Usage:  .venv\\Scripts\\python.exe scripts\\02_import_xlsx_labels.py [path\\to\\labels.xlsx]
"""
from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path

from common import (LABEL_FIELDS, LABELS_CSV, LABELS_XLSX, MARKS, ROOT, SECTION_QUESTIONS, XLSX_FIELDS,
                    assign_scan_ids, list_raw_images, normalize_mark, normalize_roll, read_xlsx_first_sheet,
                    windows_basename)


def main() -> None:
    xlsx = Path(sys.argv[1]) if len(sys.argv) > 1 else LABELS_XLSX
    if not xlsx.exists():
        raise SystemExit(f"Label workbook not found: {xlsx}\n"
                         f"Start one by copying {LABELS_XLSX.with_name('SmartMark_label_template.xlsx').name}")
    files = list_raw_images()
    if not files:
        raise SystemExit("No scans in data\\raw\\ - nothing to match labels to.")
    ids = assign_scan_ids(files)
    by_stem = {p.stem.lower(): p for p in files}

    try:
        table = read_xlsx_first_sheet(xlsx)
    except PermissionError:
        raise SystemExit("Cannot open the workbook - close it in Excel (or save it) and run again.")
    header = [h.strip().lower() for h in table[0]]
    missing_cols = [c for c in XLSX_FIELDS if c.lower() not in header]
    if missing_cols:
        raise SystemExit(f"Workbook header is missing columns: {', '.join(missing_cols)}")
    col = {name: header.index(name.lower()) for name in XLSX_FIELDS}

    imported: dict[Path, dict] = {}
    warnings = []
    for excel_row, values in enumerate(table[1:], start=2):
        get = lambda name: (values[col[name]] if col[name] < len(values) else "").strip()
        if not any(get(name) for name in XLSX_FIELDS):
            continue  # blank row
        for sec in "AB":
            ref = get(f"scan_{sec}")
            if not ref:
                continue
            path = by_stem.get(Path(windows_basename(ref)).stem.lower())
            if path is None:
                warnings.append(f"Excel row {excel_row}: no image matches scan_{sec}={ref!r}")
                continue
            if path in imported:
                warnings.append(f"Excel row {excel_row}: {path.name} already labeled in Excel row "
                                f"{imported[path]['_row']} - keeping the first one")
                continue
            record = {
                "scan_id": ids[path],
                "relative_path": path.relative_to(ROOT).as_posix(),
                "section": sec,
                "roll_no": normalize_roll(get("roll_no")),
                "label_status": get("label_status").lower() or "unlabeled",
                "image_quality": get(f"quality_{sec}").lower(),
                "notes": get("notes"),
                "_row": excel_row,
            }
            for m in MARKS:  # writing in the other section's questions is ignored
                record[m] = normalize_mark(get(m)) if int(m[1]) in SECTION_QUESTIONS[sec] else ""
            imported[path] = record

    if LABELS_CSV.exists():
        backup = LABELS_CSV.with_name("sheet_labels.backup.csv")
        shutil.copy2(LABELS_CSV, backup)
    with LABELS_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LABEL_FIELDS, extrasaction="ignore")
        w.writeheader()
        for path in files:
            if path in imported:
                w.writerow(imported[path])
            else:
                blank = {k: "" for k in LABEL_FIELDS}
                blank.update({"scan_id": ids[path], "relative_path": path.relative_to(ROOT).as_posix(),
                              "label_status": "unlabeled"})
                w.writerow(blank)

    unlabeled = [p.name for p in files if p not in imported]
    print(f"Workbook: {xlsx.name}")
    print(f"Images in data\\raw: {len(files)} | Photos labeled: {len(imported)} | Images with no Excel row: {len(unlabeled)}")
    if unlabeled:
        print("  No label yet: " + ", ".join(unlabeled[:20]) + (" ..." if len(unlabeled) > 20 else ""))
    for msg in warnings:
        print(" ! " + msg)
    print(f"Written: {LABELS_CSV.relative_to(ROOT)}  (Excel is the source - edit Excel, then re-run this)")
    print("Next: run scripts\\03_validate_labels.py")


if __name__ == "__main__":
    main()
