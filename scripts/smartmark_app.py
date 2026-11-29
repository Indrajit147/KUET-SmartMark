r"""SmartMark - teacher app (Milestone 7). "Term final" / "Class test" switch at the top left: 09 + 10 or 09b + 10b.

    .venv\Scripts\python.exe scripts\smartmark_app.py      (or SmartMark.exe after build_exe.bat)

1  Scan photos     choose the folder of cover photos, press Scan (about 1 s per photo); live progress and counts.
2  Check flagged   each doubtful item: the photo of what was written, what was read, how sure, and why.
                   Type the right value + Save (Enter); empty = blank cell. Checked items stay in the list and can
                   be changed again. Up/Down = previous/next; click any item to jump.
3  All covers      every cover with its status; click one to see every box as it is now and change any value.
4  Export Excel    writes a new workbook in output\; "Update ..." rewrites this batch's last workbook after edits.
Every Save goes into the reports at once and into reports\review_answers.json, so closing the app loses nothing.
Every correction is logged in reports\teacher_corrections.csv for retraining the model later.
"""
from __future__ import annotations

import csv
import json
import os
import queue
import re
import sys
import threading
import time
from importlib import import_module
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
import cv2
import numpy as np

from PIL import Image, ImageOps, ImageTk

from common import REPORT_DIR, ROOT
from sm_camera import AutoShutter, Camera, FolderWatch, PhoneUpload, find_cover, page_px, read_image

CORRECTIONS = REPORT_DIR / "teacher_corrections.csv"
MODE_FILE = REPORT_DIR / "app_mode.txt"
THEME_FILE = REPORT_DIR / "app_theme.txt"  # "Light" or "Dark", set by the sun/moon switch
ZOOM_FILE = REPORT_DIR / "app_zoom.txt"    # webcam zoom (100-400), set by the Live camera slider
FOCUS_FILE = REPORT_DIR / "app_focus.txt"  # webcam focus: "auto" or 0-255, set by the Live camera slider
MIN_PAGE_PX = import_module("09_read_sheets").MIN_PAGE_PX  # both readers refuse a smaller page
# the two cover forms: reader module, Excel module, highest mark, answers file, default photo folder
FORMS = {"Term final": ("09_read_sheets", "10_fill_excel", 35, "review_answers.json", "raw"),
         "Class test": ("09b_read_ct", "10b_ct_excel", 20, "review_answers_ct.json", "raw_ct")}


def set_mode(name: str) -> None:
    """Switch every reader / Excel / answers reference below to one cover form (they share function names)."""
    global reader, excel, MAX_MARK, ANSWERS, MODE, RAW
    r, e, MAX_MARK, a, raw = FORMS[name]
    reader, excel, ANSWERS, MODE, RAW = import_module(r), import_module(e), REPORT_DIR / a, name, ROOT / "data" / raw


set_mode("Term final")
WATCH = "Phone photos (watch a folder)"   # phone's own camera, synced to a laptop folder
PHONE = "Phone browser (no app needed)"   # phone opens a SmartMark page and sends each full-resolution photo


# ------------------------------------------------------------------ review logic (no GUI - tested on its own)
def _read(name):
    with (REPORT_DIR / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write(name, rows, fields):
    with (REPORT_DIR / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def reason_kind(reason: str) -> str:
    """'roll' / 'section': the teacher checks it; 'sheet': a note about the photo only (older scans)."""
    return "roll" if "roll" in reason else ("section" if "section letter" in reason else "sheet")


def crop_of(sid: str, cell: str) -> str:
    """The picture the teacher checks a value against."""
    read_dir = reader.CROPS / sid / "read"
    return str({"roll": read_dir / "roll_row.png", "section": read_dir / "letter.png"}.get(cell, read_dir / f"{cell}.png"))


def kind_of(cell: str) -> str:
    return cell if cell in ("roll", "section") else "cell"


def load_saved() -> dict:
    """The teacher's answers for this batch: 'scan|cell|value first read' -> answer."""
    return json.loads(ANSWERS.read_text(encoding="utf-8")) if ANSWERS.exists() else {}


def saved_items() -> list[dict]:
    """Every answer the teacher saved, as items (the reports may already hold them)."""
    items = []
    for key, answer in load_saved().items():
        sid, cell, read = key.split("|", 2)
        if cell == "sheet":
            continue  # the whole-page check was removed; older answer files may still hold one
        items.append({"kind": kind_of(cell), "scan_id": sid, "cell": cell, "read": read, "conf": "",
                      "why": "checked by the teacher", "images": [crop_of(sid, cell)], "answer": answer})
    return items


def load_items() -> list[dict]:
    """Everything the teacher must look at (flagged cells, unsure roll numbers / section letters),
    plus everything already checked, so a saved answer can still be changed."""
    sheets = _read(reader.SHEETS_CSV)
    items = []
    for s in sheets:
        if s["status"] == "fail":
            continue  # cannot be fixed on screen - listed as 'retake' in the summary
        for kind in ("roll", "section"):
            why = [r for r in s["reasons"].split("; ") if r and reason_kind(r) == kind]
            if not why:
                continue
            read = {"roll": s["roll_no"], "section": s["section"]}[kind]
            items.append({"kind": kind, "scan_id": s["scan_id"], "cell": kind, "read": read, "conf": "",
                          "why": "; ".join(why), "images": [crop_of(s["scan_id"], kind)], "answer": None})
    for c in _read(reader.CELLS_CSV):
        if c["flag"] and c["cell"] in reader.MARK_CELLS:
            items.append({"kind": "cell", "scan_id": c["scan_id"], "cell": c["cell"], "read": c["value"],
                          "conf": c["confidence"], "why": c["flag"],
                          "images": [crop_of(c["scan_id"], c["cell"])], "answer": None})
    saved = load_saved()
    for it in items:
        it["answer"] = saved.pop(f"{it['scan_id']}|{it['cell']}|{it['read']}", None)
    live = {s["scan_id"] for s in sheets if s["status"] != "fail"}
    items += [it for it in saved_items() if f"{it['scan_id']}|{it['cell']}|{it['read']}" in saved
              and it["scan_id"] in live]  # already applied, so no longer flagged in the reports
    order = {c: k for k, c in enumerate(["roll", "section"] + list(reader.MARK_CELLS))}
    return sorted(items, key=lambda it: (it["scan_id"], order.get(it["cell"], 99)))


def save_answer(it: dict, value: str) -> None:
    """The teacher's Save: remember the answer, write it into the reports now, log a correction."""
    saved = load_saved()
    key = next((k for k in saved if k.startswith(f"{it['scan_id']}|{it['cell']}|")),  # one answer per value
               f"{it['scan_id']}|{it['cell']}|{it['read']}")
    before = saved.get(key, key.split("|", 2)[2])
    saved[key] = it["answer"] = value
    ANSWERS.write_text(json.dumps(saved, indent=1), encoding="utf-8")
    apply_answers([it])
    if value != before:  # logged for retraining the model later
        new = not CORRECTIONS.exists()
        with CORRECTIONS.open("a", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["time", "scan_id", "item", "read", "corrected", "crop"])
            if new:
                w.writeheader()
            w.writerow({"time": time.strftime("%Y-%m-%d %H:%M"), "scan_id": it["scan_id"], "item": it["cell"],
                        "read": before, "corrected": value, "crop": it["images"][0]})


def validate(kind: str, text: str) -> tuple[str | None, str]:
    """Teacher input -> (clean value, '') or (None, error message)."""
    t = text.strip()
    if kind == "cell":
        if t == "":
            return "", ""
        if t.isdigit() and int(t) <= MAX_MARK:
            return str(int(t)), ""
        return None, f"Type a mark from 0 to {MAX_MARK}, or leave it empty for a blank cell."
    if kind == "roll":
        return (t, "") if re.fullmatch(r"\d{7}", t) else (None, "A roll number has exactly 7 digits.")
    return (t.upper(), "") if t.upper() in ("A", "B") else (None, "Type A or B.")  # section


def apply_answers(items: list[dict]) -> int:
    """Write the teacher's answers into the reports (checked items stop being flagged). Returns how many.
    Safe to repeat: the live camera rewrites the reports after every cover, then applies the answers again."""
    sheets, cells = _read(reader.SHEETS_CSV), _read(reader.CELLS_CSV)
    if not sheets or not cells:
        return 0  # e.g. every camera cover undone
    by_sheet = {s["scan_id"]: s for s in sheets}
    by_cell = {(c["scan_id"], c["cell"]): c for c in cells}
    done = 0
    for it in items:
        s = by_sheet.get(it["scan_id"])
        if it["answer"] is None or s is None or (it["kind"] == "cell" and (it["scan_id"], it["cell"]) not in by_cell):
            continue  # e.g. a cover taken out with Undo
        done += 1
        if it["kind"] == "cell":
            c = by_cell[(it["scan_id"], it["cell"])]
            c.update(value=it["answer"], confidence="1.000", flag="", note="checked by teacher")
            s[it["cell"]] = it["answer"]
        else:
            if it["kind"] == "roll":
                s["roll_no"] = it["answer"]
            elif it["kind"] == "section":
                s["section"] = it["answer"]
            s["reasons"] = "; ".join(r for r in s["reasons"].split("; ") if r and reason_kind(r) != it["kind"])
    for s in sheets:
        s["flagged_cells"] = " ".join(c["cell"] for c in cells if c["scan_id"] == s["scan_id"] and c["flag"])
        if s["status"] != "fail":
            s["status"] = "review" if s["flagged_cells"] or any(
                reason_kind(r) != "sheet" for r in s["reasons"].split("; ") if r) else "ok"
    _write(reader.SHEETS_CSV, sheets, list(sheets[0]))
    _write(reader.CELLS_CSV, cells, list(cells[0]))
    return done


# ------------------------------------------------------------------ window
OK, REVIEW, FAIL = "#2e9d5b", "#d98e04", "#d64545"
CHIP = {"ok": OK, "review": REVIEW, "fail": FAIL}
# SmartMark brand, from the printed covers: (light mode, dark mode)
BRAND = {"navy": ("#1E2A47", "#0B1220"), "steel": ("#2F5F98", "#3B7BD4"), "bg": ("#F4F6FA", "#121A2B"),
         "card": ("#FFFFFF", "#1A2438"), "side": ("#1E2A47", "#0B1220"), "side_text": ("#8FA0BF", "#6B7A99"),
         "muted": ("#6B7A99", "#7C8BA6"), "line": ("#DCE3EE", "#22304A"), "navy_text": ("#1E2A47", "#D7DEEA")}


def apply_brand_theme() -> None:
    """Brand colours for every CustomTkinter widget; call before the first widget is made."""
    ctk.set_default_color_theme("blue")
    t = ctk.ThemeManager.theme
    pair = lambda k: list(BRAND[k])  # noqa: E731 - CustomTkinter keeps theme colours as [light, dark] lists
    for w in ("CTk", "CTkToplevel"):
        t[w]["fg_color"] = pair("bg")
    t["CTkFrame"].update(fg_color=pair("card"), top_fg_color=pair("bg"))
    t["CTkButton"].update(fg_color=pair("steel"), hover_color=["#264F80", "#2F68B8"], border_color=pair("steel"))
    t["CTkSegmentedButton"]["selected_color"] = pair("steel")
    t["CTkProgressBar"].update(progress_color=pair("steel"), fg_color=pair("line"))
    t["CTkSwitch"]["progress_color"] = pair("steel")
    t["CTkEntry"].update(border_color=["#C9D3E6", "#2A3A5E"], fg_color=["#FFFFFF", "#121A2B"])
    t["CTkTextbox"]["fg_color"] = pair("card")
    t["CTkScrollableFrame"]["label_fg_color"] = pair("card")


def saved_appearance() -> str:
    return "Dark" if THEME_FILE.exists() and THEME_FILE.read_text(encoding="utf-8").strip() == "Dark" else "Light"


def conf_colour(conf: str) -> str:
    try:
        c = float(conf)
    except ValueError:
        return REVIEW
    return OK if c >= 0.8 else (REVIEW if c >= 0.5 else FAIL)


def qr_image(text: str, size: int = 280) -> Image.Image:
    """QR code of the phone address: the phone's camera opens it, nothing to type."""
    m = cv2.QRCodeEncoder.create().encode(text)  # 1 px per module, black on white
    m = cv2.copyMakeBorder(m, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)  # the quiet zone scanners need
    return Image.fromarray(cv2.resize(m, (size, size), interpolation=cv2.INTER_NEAREST)).convert("RGB")


def ctk_image(path: str, box: tuple[int, int], upscale: float = 4.0):
    """A CTkImage scaled to fit `box` (small crops are enlarged up to `upscale` x)."""
    im = Image.open(path)
    k = min(box[0] / im.width, box[1] / im.height, upscale)
    return ctk.CTkImage(light_image=im, dark_image=im, size=(max(1, int(im.width * k)), max(1, int(im.height * k))))


class CoverEditor(ctk.CTkToplevel):
    """One cover as it is now: every box with its current value (orange = still to check, green = checked by
    the teacher). Click a box to change that value; Save writes it into the results at once."""
    def __init__(self, app, sid: str, field: str | None = None):
        super().__init__(app)
        self.app, self.sid, self.field = app, sid, ""
        self.title(f"Cover {sid} - click a box to change it")
        self.geometry("1120x740")
        self.after(300, lambda: self.state("zoomed"))  # 740 px is taller than many laptop screens
        self.grid_columnconfigure(0, weight=1)  # the boxes take the spare width; the edit panel keeps its own
        self.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=20, pady=(16, 8))
        self.head = ctk.CTkLabel(top, text="", font=app.f_title, anchor="w")
        self.head.pack(side="left")
        # the photo itself, to check what was read against the real cover
        self.full_btn = ctk.CTkButton(top, text="Open photo full size", width=150, fg_color="transparent",
                                      border_width=1, text_color=BRAND["navy_text"], command=self.open_photo)
        self.photo_switch = ctk.CTkSwitch(top, text="Show the photo", command=self.toggle_photo)
        self.photo_switch.pack(side="right")
        self.boxes = ctk.CTkScrollableFrame(self, corner_radius=14)
        self.boxes.grid(row=1, column=0, sticky="nsew", padx=(20, 10), pady=(0, 20))
        self.photo = ctk.CTkLabel(self, text="", corner_radius=14, fg_color=BRAND["card"])
        panel = ctk.CTkFrame(self, corner_radius=14)
        panel.grid(row=1, column=1, sticky="new", padx=(10, 20))
        self.field_lbl = ctk.CTkLabel(panel, text="", font=app.f_head, anchor="w")
        self.field_lbl.pack(fill="x", padx=18, pady=(16, 6))
        self.crop = ctk.CTkLabel(panel, text="")
        self.crop.pack(padx=18, pady=6)
        self.ask = ctk.CTkLabel(panel, text="", anchor="w", wraplength=400, justify="left", width=420)
        self.ask.pack(fill="x", padx=18)
        self.entry = ctk.CTkEntry(panel, height=52, font=app.f_big, justify="center")
        self.entry.pack(fill="x", padx=18, pady=6)
        self.msg = ctk.CTkLabel(panel, text="", wraplength=400, anchor="w", justify="left")
        self.msg.pack(fill="x", padx=18)
        ctk.CTkButton(panel, text="Save  (Enter)", height=44, font=app.f_head,
                      command=self.save).pack(fill="x", padx=18, pady=(6, 10))
        self.book_btn = ctk.CTkButton(panel, text="Update Excel workbook", fg_color="transparent", border_width=1,
                                      text_color=BRAND["navy_text"], command=lambda: app.update_book(self))
        self.book_btn.pack(fill="x", padx=18, pady=(0, 16))
        self.bind("<Return>", lambda e: self.save())
        self.render()
        self.pick(field if field in self.values else
                  next((f for f, (_, flagged, _) in self.values.items() if flagged), "roll"))
        self.after(100, self.lift)

    def photo_path(self) -> Path:
        return Path(next(r for r in _read(reader.SHEETS_CSV) if r["scan_id"] == self.sid)["file"])

    def toggle_photo(self):
        """Switch the left side between the boxes and the photo that was scanned."""
        if not self.photo_switch.get():
            self.photo.grid_remove()
            self.full_btn.pack_forget()
            self.boxes.grid()
            return
        self.update_idletasks()
        z = ctk.ScalingTracker.get_widget_scaling(self)  # CTkImage sizes are before Windows display scaling
        w, h = max(self.boxes.winfo_width(), 300) / z, max(self.boxes.winfo_height(), 300) / z
        path = self.photo_path()
        if path.exists():
            im = ImageOps.exif_transpose(Image.open(path))  # phone photos: upright, as SmartMark read them
            k = min(w / im.width, h / im.height)
            self.photo.configure(text="", image=ctk.CTkImage(light_image=im, dark_image=im,
                                                             size=(int(im.width * k), int(im.height * k))))
            self.full_btn.pack(side="right", padx=12)
        else:
            self.photo.configure(image=None, text=f"Photo not found:\n{path}\n(moved or deleted after the scan)")
        self.boxes.grid_remove()
        self.photo.grid(row=1, column=0, sticky="nsew", padx=(20, 10), pady=(0, 20))

    def open_photo(self):
        self.app.open_path(self.photo_path())  # Windows' photo viewer: zoom in on any digit

    def render(self):
        """(Re)draw every box from the results as they are now."""
        for w in self.boxes.winfo_children():
            w.destroy()
        s = next(r for r in _read(reader.SHEETS_CSV) if r["scan_id"] == self.sid)
        cells = {c["cell"]: c for c in _read(reader.CELLS_CSV) if c["scan_id"] == self.sid}
        reasons = [reason_kind(r) for r in s["reasons"].split("; ") if r]
        checked = lambda c: cells.get(c, {}).get("note") == "checked by teacher"  # noqa: E731
        saved = {k.split("|")[1] for k in load_saved() if k.startswith(f"{self.sid}|")}
        # field -> (value now, still flagged, checked by the teacher)
        self.values = {"roll": (s["roll_no"], "roll" in reasons, "roll" in saved)}
        if MODE != "Class test":
            self.values["section"] = (s["section"], "section" in reasons, "section" in saved)
        for c in reader.MARK_CELLS:
            if c in cells:
                self.values[c] = (cells[c]["value"], bool(cells[c]["flag"]), checked(c))
        status = {"ok": "OK", "review": "to check", "fail": "retake"}[s["status"]]
        self.head.configure(text=f"Cover {self.sid}   ·   {self.app.what(s)}   ·   {status}")
        self.book_btn.configure(state="normal" if self.app.batch_book() else "disabled")
        self.tiles = {}

        def tile(field, r, c, box, text, span=1):
            value, flagged, done = self.values[field]
            path = crop_of(self.sid, field)
            img = ctk_image(path, box, 1.0) if Path(path).exists() else None
            b = ctk.CTkButton(self.boxes, text=text, image=img, compound="top", fg_color=BRAND["card"], width=110,
                              text_color=BRAND["navy_text"], hover_color=("#EEF2F8", "#1F2B42"), font=self.app.f_head,
                              border_width=3, border_color=REVIEW if flagged else (OK if done else BRAND["line"]),
                              command=lambda: self.pick(field))
            b.grid(row=r, column=c, columnspan=span, padx=4, pady=4, sticky="nsew")
            self.tiles[field] = b

        tile("roll", 0, 1, (330, 50), f"Roll  {self.values['roll'][0] or '?'}", span=3)
        if "section" in self.values:
            tile("section", 0, 4, (90, 50), f"Sec  {self.values['section'][0] or '?'}")
        elif "mark" in self.values:
            tile("mark", 1, 1, (200, 90), f"Mark  {self.values['mark'][0] or 'blank'}", span=2)
        for q in range(1, 9):
            row = [f"q{q}_{c}" for c in "abcd" if f"q{q}_{c}" in self.values]
            if row:
                ctk.CTkLabel(self.boxes, text=f"Q{q}", font=self.app.f_head,
                             text_color=BRAND["muted"]).grid(row=q, column=0, padx=(6, 10))
            for k, f in enumerate(row):
                tile(f, q, k + 1, (96, 60), self.values[f][0] or "-")

    def pick(self, field: str):
        self.field = field
        value, flagged, done = self.values[field]
        name = {"roll": "Roll number", "section": "Section letter", "mark": "Mark"}.get(
            field, f"Mark {field.upper().replace('_', '')}")
        self.field_lbl.configure(text=f"{name}   ({'still to check' if flagged else 'checked' if done else 'read'})")
        path = crop_of(self.sid, field)
        self.crop.configure(image=ctk_image(path, (440, 220)) if Path(path).exists() else None,
                            text="" if Path(path).exists() else "(no picture of this box)")
        self.ask.configure(text={"cell": "Mark - leave it empty for a blank or crossed-out box",
                                 "roll": "Roll number (7 digits)", "section": "Section (A or B)"}[kind_of(field)])
        self.msg.configure(text="")
        for f, b in self.tiles.items():
            b.configure(fg_color=("#E8EFF9", "#22304A") if f == field else BRAND["card"])
        self.entry.delete(0, "end")
        self.entry.insert(0, value)
        self.entry.select_range(0, "end")
        self.entry.focus_set()

    def save(self):
        kind = kind_of(self.field)
        value, err = validate(kind, self.entry.get())
        if value is None:
            self.msg.configure(text=err, text_color=FAIL)
            return
        it = next((i for i in self.app.items if (i["scan_id"], i["cell"]) == (self.sid, self.field)),
                  {"kind": kind, "scan_id": self.sid, "cell": self.field, "read": self.values[self.field][0],
                   "conf": "", "why": "changed on the cover", "images": [crop_of(self.sid, self.field)]})
        try:
            save_answer(it, value)
        except PermissionError:
            self.msg.configure(text="The results file is open in another program (Excel?). Close it and Save again.",
                               text_color=FAIL)
            return
        self.app.reload_items()
        field = self.field
        self.render()
        self.pick(field)
        self.msg.configure(text="Saved ✓" + ("  -  press 'Update Excel workbook' to put it in the workbook too."
                                             if self.app.batch_book() else ""), text_color=OK)


class SmartMarkApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("SmartMark - answer-script reader")
        self.geometry("1280x800")
        self.minsize(1100, 700)
        # fill the screen above the taskbar (800 px is taller than many laptop screens); after CustomTkinter's
        # own start-up title-bar recolour, which re-shows the window in its earlier state
        self.after(400, lambda: self.state("zoomed"))
        self.q: queue.Queue = queue.Queue()
        self.items: list[dict] = []
        self.i = 0
        self.book: Path | None = None
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.f_big = ctk.CTkFont(size=28, weight="bold")
        self.f_title = ctk.CTkFont(size=22, weight="bold")
        self.f_head = ctk.CTkFont(size=15, weight="bold")

        side = ctk.CTkFrame(self, width=230, corner_radius=0, fg_color=BRAND["side"])
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_rowconfigure(8, weight=1)
        logo = ctk.CTkFrame(side, fg_color="transparent")
        logo.grid(row=0, column=0, padx=20, pady=(28, 0), sticky="w")
        ctk.CTkLabel(logo, text="SM", width=34, height=34, corner_radius=8, fg_color=BRAND["steel"], text_color="white",
                     font=ctk.CTkFont(size=14, weight="bold")).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(logo, text="Smart", text_color="white", font=ctk.CTkFont(size=24, weight="bold")).pack(side="left")
        ctk.CTkLabel(logo, text="Mark", text_color="#6FA3E0", font=ctk.CTkFont(size=24, weight="bold")).pack(side="left")
        ctk.CTkLabel(side, text="Assessment & Evaluation", text_color=BRAND["side_text"],
                     font=ctk.CTkFont(size=12)).grid(row=1, column=0, padx=22, pady=(2, 18), sticky="w")
        self.mode = ctk.CTkSegmentedButton(side, values=list(FORMS), command=self.switch_mode, text_color="white",
                                           fg_color=("#2A3A5E", "#1A2438"), unselected_color=("#2A3A5E", "#1A2438"),
                                           unselected_hover_color=("#34466E", "#22304A"))
        self.mode.grid(row=2, column=0, padx=14, pady=(0, 18), sticky="ew")
        self.nav = {}
        for r, (key, label) in enumerate([("scan", "Scan"), ("review", "Check flagged"), ("covers", "All covers"),
                                          ("export", "Export Excel"), ("camera", "Live camera")], start=3):
            b = ctk.CTkButton(side, text=label, anchor="w", height=40, corner_radius=8, fg_color="transparent",
                              text_color=("#C9D3E6", "#9FB0CC"), hover_color=("#2A3A5E", "#1A2438"),
                              font=ctk.CTkFont(size=14), command=lambda k=key: self.show(k))
            b.grid(row=r, column=0, padx=14, pady=3, sticky="ew")
            self.nav[key] = b
        # amber count of items still to check, on the Check flagged item (hidden at 0)
        self.badge = ctk.CTkLabel(self.nav["review"], text="", width=26, height=20, corner_radius=9,
                                  fg_color=REVIEW, text_color="white", font=ctk.CTkFont(size=12, weight="bold"))
        sun = ctk.CTkFrame(side, fg_color="transparent")
        sun.grid(row=10, column=0, padx=24, pady=(4, 24), sticky="w")
        ctk.CTkLabel(sun, text="☀", text_color="#C9D3E6", font=ctk.CTkFont(size=16)).pack(side="left")
        self.dark_switch = ctk.CTkSwitch(sun, text="", width=46, fg_color=("#4A5A7E", "#2A3A5E"),
                                         command=lambda: self.set_dark(self.dark_switch.get() == 1))
        self.dark_switch.pack(side="left", padx=6)
        ctk.CTkLabel(sun, text="☾", text_color="#C9D3E6", font=ctk.CTkFont(size=16)).pack(side="left")
        ctk.set_appearance_mode(saved_appearance())
        if saved_appearance() == "Dark":
            self.dark_switch.select()

        self.pages = {k: ctk.CTkFrame(self, fg_color="transparent") for k in self.nav}
        for p in self.pages.values():
            p.grid(row=0, column=1, sticky="nsew", padx=28, pady=24)
        self._build_scan()
        self._build_camera()
        self._build_review()
        self._build_covers()
        self._build_export()
        self.bind("<Return>", lambda e: self.save() if self.current == "review" else
                  self.cam_capture() if self.current == "camera" else None)
        self.bind("<Up>", lambda e: self.move(-1) if self.current == "review" else None)
        self.bind("<Down>", lambda e: self.move(1) if self.current == "review" else None)
        # Space, or a selfie-stick Bluetooth remote paired with this laptop: it is a keyboard that sends Volume Up
        # (some send Volume Down or Enter). A press while a picture is being read is ignored (cam_capture).
        for key in ("space", "XF86AudioRaiseVolume", "XF86AudioLowerVolume"):
            self.bind(f"<KeyPress-{key}>", lambda e: self.cam_capture() if self.current == "camera" else None)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.current = ""
        self.show("scan")
        last = MODE_FILE.read_text(encoding="utf-8").strip() if MODE_FILE.exists() else ""
        self.mode.set(last if last in FORMS else MODE)
        self.after(200, lambda: self.switch_mode(self.mode.get()))

    def switch_mode(self, name: str):
        """Term final <-> Class test: stop the camera batch, then show that form's last scan."""
        if self.cam:
            self.cam_toggle()
        if name != MODE:
            self.cam_session, self.cam_results, self.cam_order, self.cam_model = "", {}, [], None
            self.book = None  # the other form's workbook
            self.cam_render_list()
            self.cam_last.configure(text="No cover taken yet.")
            self.cam_chip.configure(text="", fg_color="transparent")
        set_mode(name)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        MODE_FILE.write_text(name, encoding="utf-8")
        cur = Path(self.folder.get())
        if not cur.exists() or cur.parent == ROOT / "data":  # leave a folder the teacher chose alone
            self.folder.set(str(RAW if RAW.exists() else Path.home() / "Pictures"))
        self.scan_title.configure(text=f"Scan {name.lower()} covers")
        self.items, self.i = [], 0
        for n in (self.n_total, self.n_ok, self.n_check, self.n_fail):
            n.configure(text="-")
        self.log.delete("1.0", "end")
        self.next_btn.pack_forget()
        self.bar.set(0)
        self.scan_msg.set("Ready.")
        self.result.pack_forget()
        self.load_last()
        self.refresh_list()
        self.show(self.current or "scan")

    def set_dark(self, on: bool) -> None:
        """Sun/moon switch: change the look now and remember it for the next start."""
        mode = "Dark" if on else "Light"
        ctk.set_appearance_mode(mode)
        if self.dark_switch.get() != int(on):
            self.dark_switch.select() if on else self.dark_switch.deselect()
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        THEME_FILE.write_text(mode, encoding="utf-8")

    # ---------------------------------------------------------------- navigation
    def show(self, key: str):
        self.pages[key].tkraise()
        self.current = key
        for k, b in self.nav.items():
            b.configure(fg_color=BRAND["steel"] if k == key else "transparent",
                        text_color="white" if k == key else ("#C9D3E6", "#9FB0CC"))
        if key == "review":
            self.render_item()
        elif key == "covers":
            self.render_covers()
        elif key == "export":
            self.render_export()

    @staticmethod
    def what(s: dict) -> str:
        """One cover in a line: section + roll (term final) or roll + mark (class test); s = report row or result."""
        roll = s.get("roll_no", s.get("roll")) or "?"
        if MODE == "Class test":
            mark = s["mark"] if "mark" in s else s.get("cells", {}).get("mark", {}).get("value", "")
            return f"Roll {roll:7s}  Mark {mark or '?'}"
        return f"Section {s['section'] or '?'}  Roll {roll}"

    def stat_card(self, parent, col, title, colour):
        card = ctk.CTkFrame(parent, corner_radius=12, fg_color=BRAND["card"])
        card.grid(row=0, column=col, padx=(0 if col == 0 else 12, 0), sticky="ew")
        parent.grid_columnconfigure(col, weight=1)
        edge = BRAND["steel"] if colour == BRAND["navy_text"] else colour  # coloured left edge = what the number means
        ctk.CTkFrame(card, width=5, height=1, corner_radius=2, fg_color=edge).pack(side="left", fill="y", padx=(6, 0), pady=10)
        num = ctk.CTkLabel(card, text="-", font=ctk.CTkFont(size=34, weight="bold"), text_color=colour)
        num.pack(anchor="w", padx=16, pady=(14, 0))
        ctk.CTkLabel(card, text=title, text_color=BRAND["muted"]).pack(anchor="w", padx=16, pady=(0, 14))
        return num

    # ---------------------------------------------------------------- 1. scan
    def _build_scan(self):
        p = self.pages["scan"]
        self.scan_title = ctk.CTkLabel(p, text="Scan cover photos", font=self.f_title)
        self.scan_title.pack(anchor="w")
        ctk.CTkLabel(p, text="Choose the folder with the photos of the answer-script covers, then press Scan.",
                     text_color=BRAND["muted"]).pack(anchor="w", pady=(2, 16))
        card = ctk.CTkFrame(p, corner_radius=14)
        card.pack(fill="x")
        card.grid_columnconfigure(0, weight=1)
        raw = ROOT / "data" / "raw"
        self.folder = ctk.StringVar(value=str(raw if raw.exists() else Path.home() / "Pictures"))
        ctk.CTkEntry(card, textvariable=self.folder, height=38).grid(row=0, column=0, padx=(18, 8), pady=18, sticky="ew")
        ctk.CTkButton(card, text="Browse...", width=110, height=38, fg_color="transparent", border_width=1, border_color=BRAND["steel"],
                      hover_color=("#E8EFF9", "#22304A"), text_color=BRAND["navy_text"],
                      command=self.browse).grid(row=0, column=1, padx=4)
        self.scan_btn = ctk.CTkButton(card, text="Scan", width=150, height=38, font=self.f_head, command=self.scan)
        self.scan_btn.grid(row=0, column=2, padx=(4, 18))
        self.bar = ctk.CTkProgressBar(p, height=12)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(18, 4))
        self.scan_msg = ctk.StringVar(value="Ready.")
        ctk.CTkLabel(p, textvariable=self.scan_msg, text_color=BRAND["muted"]).pack(anchor="w")
        cards = ctk.CTkFrame(p, fg_color="transparent")
        cards.pack(fill="x", pady=16)
        self.n_total = self.stat_card(cards, 0, "covers scanned", BRAND["navy_text"])
        self.n_ok = self.stat_card(cards, 1, "read cleanly", OK)
        self.n_check = self.stat_card(cards, 2, "items to check", REVIEW)
        self.n_fail = self.stat_card(cards, 3, "photos to retake", FAIL)
        self.log = ctk.CTkTextbox(p, corner_radius=14, font=ctk.CTkFont(family="Consolas", size=12))
        self.log.pack(fill="both", expand=True)
        for tag, colour in CHIP.items():
            self.log.tag_config(tag, foreground=colour)
        self.next_btn = ctk.CTkButton(p, text="Check flagged items  >", height=40, font=self.f_head,
                                      command=lambda: self.show("review"))

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.folder.get())
        if d:
            self.folder.set(d)

    def scan(self):
        files, ids = reader.collect([self.folder.get()])
        if not files:
            messagebox.showwarning("SmartMark", "No photos (JPG / PNG / ...) in that folder.")
            return
        ANSWERS.unlink(missing_ok=True)  # a new batch starts with no answers
        self.book = None
        self.scan_btn.configure(state="disabled", text="Scanning...")
        self.log.delete("1.0", "end")
        self.next_btn.pack_forget()
        self.bar.set(0)
        threading.Thread(target=self._scan_worker, args=(files, ids), daemon=True).start()
        self.after(150, self._poll)

    def _scan_worker(self, files, ids):
        try:
            reader.run(files, ids, progress=lambda i, n, line: self.q.put(("step", i, n, line)))
            self.q.put(("done",))
        except BaseException as exc:  # shown to the teacher instead of a silent crash
            self.q.put(("error", f"{type(exc).__name__}: {exc}"))

    def _poll(self):
        while not self.q.empty():
            msg = self.q.get()
            if msg[0] == "step":
                _, i, n, line = msg
                self.bar.set(i / n)
                self.scan_msg.set(f"Reading photo {i} of {n} ...")
                status = line.split()[1] if len(line.split()) > 1 else ""
                self.log.insert("end", line.split("(")[0].rstrip() + "\n", status if status in CHIP else "")
                self.log.see("end")
                continue
            self.scan_btn.configure(state="normal", text="Scan")
            if msg[0] == "error":
                self.scan_msg.set("Scan stopped.")
                messagebox.showerror("SmartMark", f"Scan stopped:\n{msg[1]}")
                return
            self.load_last(after_scan=True)
            return
        self.after(150, self._poll)

    def load_last(self, after_scan: bool = False):
        """Fill the dashboard and review list from the last scan's reports."""
        try:
            sheets = _read(reader.SHEETS_CSV)
            self.items = load_items()
        except FileNotFoundError:
            return
        self.n_total.configure(text=str(len(sheets)))
        self.n_ok.configure(text=str(sum(s["status"] == "ok" for s in sheets)))
        self.n_check.configure(text=str(sum(i["answer"] is None for i in self.items)))
        self.n_fail.configure(text=str(sum(s["status"] == "fail" for s in sheets)))
        self.bar.set(1)
        left = sum(i["answer"] is None for i in self.items)
        self.scan_msg.set(("Scan finished. " if after_scan else "Last scan loaded. ")
                          + (f"{left} item(s) need a look." if left else "Nothing to check - go to Export."))
        if not self.log.get("1.0", "end").strip():
            for s in sheets:
                line = f"{s['scan_id']}: {s['status']:6s} {self.what(s)}  {s['reasons']}"
                self.log.insert("end", line + "\n", s["status"])
        self.next_btn.pack(anchor="e", pady=(12, 0))
        self.i = next((k for k, it in enumerate(self.items) if it["answer"] is None), 0)
        self.refresh_list()

    # ---------------------------------------------------------------- 2. live camera
    def _build_camera(self):
        p = self.pages["camera"]
        p.grid_columnconfigure(0, weight=3)
        p.grid_columnconfigure(1, weight=2)
        p.grid_rowconfigure(2, weight=1)
        self.cam = None
        self.cam_model = None              # (net, template) - loaded on first use
        self.cam_lock = threading.Lock()   # one heavy OpenCV job at a time (detector or reader)
        self.cam_outline = None
        self.cam_busy = False
        self.cam_results: dict = {}
        self.cam_order: list[str] = []
        self.cam_session = ""
        self.cam_q: queue.Queue = queue.Queue()
        self.shutter = AutoShutter()
        ctk.CTkLabel(p, text="Live camera", font=self.f_title).grid(row=0, column=0, columnspan=2, sticky="w")
        ctk.CTkLabel(p, text="Easiest: \"Phone browser\" - open the address SmartMark shows in the phone's browser and tap "
                             "Take photo; the phone's own camera takes a full-quality photo and SmartMark reads it at once "
                             "(the result shows on the phone). Or watch a folder the phone photos sync to, or use a live "
                             "camera. The live workbook is updated after every cover.",
                     text_color=BRAND["muted"], wraplength=980, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 14))
        view = ctk.CTkFrame(p, corner_radius=14)
        view.grid(row=2, column=0, sticky="nsew", padx=(0, 16))
        # plain Tk label: one picture painted over for every frame (CTkLabel + new CTkImage per frame breaks on Windows)
        self.cam_view = tk.Label(view, text="Not started.\nChoose the photo folder or camera on the right and press Start.",
                                 bg="#1b1f24", fg="#e6e6e6", font=("Segoe UI", 14, "bold"), bd=0, wraplength=560)
        self.cam_view.pack(expand=True, fill="both", padx=12, pady=(12, 0))
        self.cam_photo = None
        self.cam_hint = ctk.CTkLabel(view, text="", font=self.f_head)
        self.cam_hint.pack(pady=10)

        side = ctk.CTkFrame(p, fg_color="transparent")
        side.grid(row=2, column=1, sticky="nsew")
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(2, weight=1)
        ctl = ctk.CTkFrame(side, corner_radius=14)
        ctl.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(ctl, text="Camera", font=self.f_head).pack(anchor="w", padx=16, pady=(14, 2))
        self.cam_src = ctk.CTkOptionMenu(ctl, values=[PHONE, WATCH, "Phone camera (IP Webcam app)", "Webcam 0", "Webcam 1",
                                                      "Webcam 2"], command=self.cam_source_changed)
        self.cam_src.pack(fill="x", padx=16)
        self.cam_url = ctk.CTkEntry(ctl)
        self.cam_url.pack(fill="x", padx=16, pady=6)
        self.cam_source_changed(PHONE)
        row = ctk.CTkFrame(ctl, fg_color="transparent")
        row.pack(fill="x", padx=16)
        self.cam_btn = ctk.CTkButton(row, text="Start", command=self.cam_toggle)
        self.cam_btn.pack(side="left", expand=True, fill="x")
        ctk.CTkButton(row, text="New batch", width=100, fg_color="transparent", border_width=1,
                      text_color=BRAND["navy_text"], command=self.cam_new_batch).pack(side="left", padx=(6, 0))
        self.cam_auto = ctk.CTkSwitch(ctl, text="Auto-capture when the cover is still")
        self.cam_auto.select()
        self.cam_auto.pack(anchor="w", padx=16, pady=8)
        zr = ctk.CTkFrame(ctl, fg_color="transparent")
        zr.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(zr, text="Webcam zoom").pack(side="left")
        self.cam_zoom = ctk.CTkSlider(zr, from_=100, to=400, command=self.cam_zoom_changed)
        self.cam_zoom.set(float(ZOOM_FILE.read_text(encoding="utf-8")) if ZOOM_FILE.exists() else 100)
        self.cam_zoom.pack(side="left", fill="x", expand=True, padx=(10, 0))
        fr = ctk.CTkFrame(ctl, fg_color="transparent")
        fr.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(fr, text="Webcam focus").pack(side="left")
        self.cam_af = ctk.CTkSwitch(fr, text="Auto", width=60, command=self.cam_focus_changed)
        self.cam_af.pack(side="left", padx=(10, 0))
        self.cam_focus = ctk.CTkSlider(fr, from_=0, to=255, command=lambda v: self.cam_focus_changed(manual=True))
        saved = FOCUS_FILE.read_text(encoding="utf-8").strip() if FOCUS_FILE.exists() else "auto"
        self.cam_focus.set(0 if saved == "auto" else float(saved))
        if saved == "auto":
            self.cam_af.select()
        self.cam_focus.pack(side="left", fill="x", expand=True, padx=(10, 0))
        self.cam_snap = ctk.CTkButton(ctl, text="Take picture now  (Space / remote)", height=42, font=self.f_head,
                                      command=self.cam_capture, state="disabled")
        self.cam_snap.pack(fill="x", padx=16, pady=(0, 16))

        last = ctk.CTkFrame(side, corner_radius=14)
        last.grid(row=1, column=0, sticky="ew", pady=12)
        top = ctk.CTkFrame(last, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 4))
        self.cam_chip = ctk.CTkLabel(top, text="", width=80, corner_radius=8, text_color="white")
        self.cam_chip.pack(side="left")
        self.cam_count = ctk.CTkLabel(top, text="0 covers in this batch", text_color=BRAND["muted"])
        self.cam_count.pack(side="right")
        self.cam_last = ctk.CTkLabel(last, text="No cover taken yet.", anchor="w", justify="left", wraplength=300)
        self.cam_last.pack(fill="x", padx=16, pady=(0, 14))
        self.cam_list = ctk.CTkScrollableFrame(side, corner_radius=14, label_text="This batch")
        self.cam_list.grid(row=2, column=0, sticky="nsew")
        btns = ctk.CTkFrame(side, fg_color="transparent")
        btns.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        btns.grid_columnconfigure((0, 1, 2), weight=1, uniform="cam")
        ctk.CTkButton(btns, text="Undo last", fg_color=("#8A96AD", "#46526B"), command=self.cam_undo).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(btns, text="Check flagged", command=lambda: self.show("review")).grid(row=0, column=1, sticky="ew", padx=6)
        ctk.CTkButton(btns, text="Open workbook", fg_color=OK, hover_color="#26834c",
                      command=lambda: self.open_path(self.live_book())).grid(row=0, column=2, sticky="ew")

    def cam_source_changed(self, v):
        self.cam_url.configure(state="normal")
        self.cam_url.delete(0, "end")
        self.cam_url.configure(state="normal" if v == WATCH or v.startswith("Phone camera") else "disabled",
                               placeholder_text="Folder the phone photos sync to" if v == WATCH
                               else "The phone page address appears after Start" if v == PHONE
                               else "Phone address, e.g. http://192.168.0.105:8080")
        if v == WATCH:
            folder = filedialog.askdirectory(title="Folder the phone photos sync to")
            if folder:
                self.cam_url.insert(0, folder)

    def cam_zoom_changed(self, v):
        if isinstance(self.cam, Camera):
            self.cam.zoom(v)
        ZOOM_FILE.write_text(str(round(v)), encoding="utf-8")

    def cam_focus_changed(self, manual: bool = False):
        """Moving the focus slider switches the webcam's autofocus off; the Auto switch gives it back."""
        if manual:
            self.cam_af.deselect()
        v = None if self.cam_af.get() else round(self.cam_focus.get())
        if isinstance(self.cam, Camera):
            self.cam.focus(v)
        FOCUS_FILE.write_text("auto" if v is None else str(v), encoding="utf-8")

    def live_book(self) -> Path:
        return ROOT / "output" / f"SmartMark_{'CT_' if MODE == 'Class test' else ''}live_{self.cam_session}.xlsx"

    def cam_new_batch(self):
        if self.cam_busy:
            self.cam_last.configure(text="Still reading the last picture - try again in a moment.")
            return
        self.cam_results, self.cam_order = {}, []
        self.cam_session = time.strftime("%Y%m%d_%H%M%S")
        ANSWERS.unlink(missing_ok=True)
        self.book = None
        self.cam_render_list()
        self.cam_chip.configure(text="", fg_color="transparent")
        self.cam_last.configure(text="New batch started - no cover taken yet.")

    def cam_toggle(self):
        if self.cam:
            self.cam.close()
            self.cam = None
            self.cam_btn.configure(text="Start")
            self.cam_snap.configure(state="disabled")
            self.cam_view.configure(image="", text="Stopped.")
            self.cam_photo = None
            self.cam_hint.configure(text="")
            return
        src = self.cam_src.get()
        if src in (WATCH, PHONE):
            if not self.cam_session:
                self.cam_new_batch()
            try:
                self.cam = (PhoneUpload(ROOT / "data" / "inbox" / self.cam_session) if src == PHONE
                            else FolderWatch(self.cam_url.get().strip() or filedialog.askdirectory()))
            except (RuntimeError, OSError) as exc:
                messagebox.showerror("SmartMark", str(exc) if src == PHONE
                                     else f"{exc}\nChoose the folder your phone photos sync to.")
                return
            self.cam_btn.configure(text="Stop")
            if src == PHONE:
                self.cam_url.configure(state="normal")
                self.cam_url.delete(0, "end")
                self.cam_url.insert(0, self.cam.url)
                self.cam_url.configure(state="readonly")
            self.cam_photo = ImageTk.PhotoImage(qr_image(self.cam.url)) if src == PHONE else None
            self.cam_view.configure(image=self.cam_photo or "", compound="top", text=(
                f"Scan this code with the phone's camera, or open this address in its browser:\n{self.cam.url}\n\n"
                "then tap Take photo for each cover.\n\n"
                "Phone and laptop must be on the same Wi-Fi (or the laptop on the phone's hotspot).\n"
                "If the page does not open: allow Python in the Windows Firewall message."
                if src == PHONE else "Waiting for a new photo..."))
            threading.Thread(target=self._watch, args=(self.cam,), daemon=True).start()
            self.after(60, self._cam_tick)
            return
        source = self.cam_url.get().strip() if src.startswith("Phone") else int(src.split()[-1])
        if source == "":
            messagebox.showinfo("SmartMark", "Type the phone address shown in the IP Webcam app "
                                             "(for example http://192.168.0.105:8080).")
            return
        if source != "" and isinstance(source, str) and not source.startswith("http"):
            source = "http://" + source
        try:
            self.cam = Camera(source)
        except RuntimeError as exc:
            messagebox.showerror("SmartMark", str(exc))
            return
        if not self.cam_session:
            self.cam_new_batch()
        self.cam_btn.configure(text="Stop camera")
        self.cam_snap.configure(state="normal")
        self.cam.zoom(self.cam_zoom.get())
        self.cam_focus_changed()
        self.shutter = AutoShutter()
        threading.Thread(target=self._cam_detect, args=(self.cam,), daemon=True).start()
        self.after(60, self._cam_tick)

    def _model(self):
        if self.cam_model is None:
            self.cam_model = reader.load_model()
        return self.cam_model

    def _watch(self, cam):
        """Background: read each new photo that appears in the folder, one at a time."""
        while cam.running and cam is self.cam:
            p = None if self.cam_busy else cam.new_photo()
            if p is None:
                time.sleep(1.0)
                continue
            self.cam_busy = True
            self._cam_read(cam, p)

    def _cam_detect(self, cam):
        """Background: look for the cover twice a second; ask for a picture when it is held still."""
        while cam.running and cam is self.cam:
            f = cam.frame()
            if f is None or self.cam_busy or not self.cam_lock.acquire(blocking=False):
                time.sleep(0.2)
                continue
            try:
                k = min(1.0, 960 / max(f.shape[:2]))
                small = cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else f
                out = find_cover(small, self._model()[1])
            finally:
                self.cam_lock.release()
            px = None if out is None else page_px(out / k)
            self.cam_outline = None if out is None else (out / k, f.shape[:2], px)
            big = px is not None and px >= MIN_PAGE_PX  # a too-small cover would only be refused: not taken
            if self.shutter.update(out, float(np.hypot(*small.shape[:2])), ready=big) and self.cam_auto.get():
                self.cam_q.put(("auto",))
            time.sleep(0.4)

    def _cam_tick(self):
        """Foreground: show the newest frame with the cover outline, and handle finished pictures."""
        cam = self.cam
        while not self.cam_q.empty():
            msg = self.cam_q.get()
            if msg[0] == "auto":
                self.cam_capture()
            elif msg[0] == "done":
                self.cam_finished(*msg[1:])
            elif msg[0] == "error":
                self.cam_busy = False
                self.cam_snap.configure(state="normal" if isinstance(self.cam, Camera) else "disabled", text="Take picture now  (Space / remote)")
                self.cam_chip.configure(text="ERROR", fg_color=FAIL)
                self.cam_last.configure(text=msg[1])
                if isinstance(self.cam, PhoneUpload):
                    self.cam.status = f"ERROR - {msg[1]}"
        if cam is None:
            return
        if cam.error:
            messagebox.showerror("SmartMark", cam.error)
            self.cam_toggle()
            return
        f = cam.frame()
        if f is not None and self.current == "camera":
            ol = self.cam_outline
            small = ol is not None and ol[2] < MIN_PAGE_PX
            if ol is not None and ol[1] == f.shape[:2]:
                cv2.polylines(f, [ol[0].astype(np.int32)], True, (40, 140, 245) if small else (90, 200, 60),
                              max(3, f.shape[0] // 180))
            watching = isinstance(cam, FolderWatch)
            self.cam_hint.configure(
                text=("Reading the cover..." if self.cam_busy else
                      cam.note or (f"Last photo shown - phone page: {cam.url}" if isinstance(cam, PhoneUpload) else
                                   f"Last photo shown - waiting for the next one in {cam.folder.name}") if watching else
                      f"Cover too small ({ol[2]:.0f} of {MIN_PAGE_PX} px) - zoom in or lower the camera, cover centred"
                      if small else
                      "Cover found - hold it still" if ol is not None else "Hold a cover under the camera"),
                text_color=(REVIEW if self.cam_busy or watching and cam.note or small else OK if ol is not None
                            else BRAND["muted"]))
            k = min(760 / f.shape[1], 560 / f.shape[0])
            im = Image.fromarray(cv2.cvtColor(cv2.resize(f, (int(f.shape[1] * k), int(f.shape[0] * k)),
                                                          interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB))
            if self.cam_photo is None or (self.cam_photo.width(), self.cam_photo.height()) != im.size:
                self.cam_photo = ImageTk.PhotoImage(im)
                self.cam_view.configure(image=self.cam_photo, text="")
            else:
                self.cam_photo.paste(im)  # same picture object, new pixels
        self.after(60, self._cam_tick)

    def cam_capture(self):
        if not isinstance(self.cam, Camera) or self.cam_busy:
            return
        self.cam_busy = True
        self.cam_snap.configure(state="disabled", text="Reading...")
        threading.Thread(target=self._cam_read, args=(self.cam,), daemon=True).start()

    def _cam_read(self, cam, src: Path | None = None):
        """Background: take the picture (or load the new photo src), save it, read it, update reports and the
        live workbook."""
        try:
            img = cam.still() if src is None else read_image(src)
            if src is not None:
                cam.show(img)
            folder = ROOT / "data" / "captures" / self.cam_session
            folder.mkdir(parents=True, exist_ok=True)
            sid = f"c{len(self.cam_order) + 1:03d}"
            while sid in self.cam_results:  # after an undo, never reuse a number
                sid = f"c{int(sid[1:]) + 1:03d}"
            path = folder / f"{sid}.jpg"
            cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 95])
            with self.cam_lock:
                net, t = self._model()
                res = reader.read_one(net, t, path, sid)
            self.cam_results[sid] = res
            self.cam_order.append(sid)
            reader.write_reports(self.cam_results)
            apply_answers(saved_items())  # the rewrite starts from what was read: put the teacher's answers back
            note = "" if src is None else f"Photo: {src.name}"
            try:
                excel.build(self.live_book())
            except PermissionError:
                note += "\nClose the live workbook in Excel so it can be updated."
            self.cam_q.put(("done", sid, note))
        except Exception as exc:  # shown in the window instead of a silent crash
            self.cam_q.put(("error", f"Picture not taken: {exc}" if src is None else f"{src.name} not read: {exc}"))

    def cam_finished(self, sid, note):
        self.cam_busy = False
        self.cam_snap.configure(state="normal" if isinstance(self.cam, Camera) else "disabled", text="Take picture now  (Space / remote)")
        r = self.cam_results[sid]
        self.cam_chip.configure(text={"ok": "OK", "review": "CHECK", "fail": "RETAKE"}[r["status"]],
                                fg_color=CHIP[r["status"]])
        flagged = len(r.get("flagged", []))
        text = (f"{sid}:  {self.what(r)}"
                + (f"   -  {flagged} mark(s) to check" if flagged else "")
                + (f"\n{'; '.join(r['reasons'])}" if r["reasons"] else "")
                + ("\nRetake this cover." if r["status"] == "fail" else "")
                + ("\nThe phone sent a small photo. In IP Webcam: Video preferences > Photo resolution > choose the "
                   "largest, then restart the server." if self.cam and self.cam.phone
                   and any("resolution too low" in x for x in r["reasons"]) else "")
                + (f"\n{note}" if note else ""))
        self.cam_last.configure(text=text)
        if isinstance(self.cam, PhoneUpload):  # the teacher sees the result on the phone
            self.cam.status = f"{self.cam_chip.cget('text')}  -  {text}\n\nNext cover: tap Take photo."
        self.cam_render_list()
        self.items = load_items()
        self.refresh_list()

    def cam_undo(self):
        if self.cam_busy:
            self.cam_last.configure(text="Still reading the last picture - press Undo again in a moment.")
            return
        if not self.cam_order:
            return
        sid = self.cam_order.pop()
        self.cam_results.pop(sid, None)
        reader.write_reports(self.cam_results)
        apply_answers(saved_items())
        try:
            excel.build(self.live_book())
        except PermissionError:
            pass
        self.cam_last.configure(text=f"{sid} removed from the batch.")
        self.cam_chip.configure(text="", fg_color="transparent")
        self.cam_render_list()
        self.items = load_items()
        self.refresh_list()

    def cam_render_list(self):
        for w in self.cam_list.winfo_children():
            w.destroy()
        for sid in reversed(self.cam_order):
            r = self.cam_results[sid]
            row = ctk.CTkFrame(self.cam_list, fg_color="transparent")
            row.pack(fill="x", pady=1)
            ctk.CTkLabel(row, text={"ok": "OK", "review": "CHECK", "fail": "RETAKE"}[r["status"]], width=64,
                         corner_radius=6, fg_color=CHIP[r["status"]], text_color="white").pack(side="left", padx=(0, 8))
            ctk.CTkLabel(row, text=f"{sid}   {self.what(r)}", anchor="w").pack(side="left")
        n = len(self.cam_order)
        self.cam_count.configure(text=f"{n} cover{'s' if n != 1 else ''} in this batch")

    def on_close(self):
        if self.cam:
            self.cam.close()
        self.destroy()

    # ---------------------------------------------------------------- 3. review
    def _build_review(self):
        p = self.pages["review"]
        p.grid_columnconfigure(0, weight=3)
        p.grid_columnconfigure(1, weight=2)
        p.grid_rowconfigure(2, weight=1)
        head = ctk.CTkFrame(p, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        ctk.CTkLabel(head, text="Check flagged items", font=self.f_title).pack(side="left")
        self.done_lbl = ctk.CTkLabel(head, text="", text_color=BRAND["muted"])
        self.done_lbl.pack(side="right")
        bar = ctk.CTkFrame(p, fg_color="transparent")
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 16))
        self.done_bar = ctk.CTkProgressBar(bar, height=10, progress_color=OK)
        self.done_bar.pack(fill="x")
        self.done_bar.set(0)
        # shown once every item is checked; the items stay in the list and can still be changed
        self.all_done = ctk.CTkFrame(bar, corner_radius=10, fg_color=("#E3F4EA", "#143323"))
        ctk.CTkLabel(self.all_done, text="✓  All flagged items are checked.", font=self.f_head,
                     text_color=(OK, "#5FD08E")).pack(side="left", padx=16, pady=10)
        ctk.CTkButton(self.all_done, text="Go to Export Excel  →", fg_color=OK, hover_color="#26834c",
                      command=lambda: self.show("export")).pack(side="right", padx=12, pady=8)
        ctk.CTkLabel(self.all_done, text="You can still click any item to change it.",
                     text_color=BRAND["muted"]).pack(side="right", padx=8)

        left = ctk.CTkFrame(p, corner_radius=14)
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 16))
        self.crop_box = ctk.CTkFrame(left, fg_color="transparent")
        self.crop_box.pack(fill="both", expand=True, padx=18, pady=18)
        self.page_btn = ctk.CTkButton(left, text="Show the whole cover", fg_color="transparent", border_width=1,
                                      text_color=BRAND["navy_text"], command=self.open_page)
        self.page_btn.pack(anchor="w", padx=18, pady=(0, 18))

        right = ctk.CTkFrame(p, fg_color="transparent")
        right.grid(row=2, column=1, sticky="nsew")
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)
        info = ctk.CTkFrame(right, corner_radius=14)
        info.grid(row=0, column=0, sticky="ew")
        self.where = ctk.CTkLabel(info, text="", font=self.f_head, anchor="w")
        self.where.pack(fill="x", padx=18, pady=(16, 2))
        row = ctk.CTkFrame(info, fg_color="transparent")
        row.pack(fill="x", padx=18)
        ctk.CTkLabel(row, text="Read as", text_color=BRAND["muted"]).pack(side="left")
        self.read_lbl = ctk.CTkLabel(row, text="", font=self.f_big)
        self.read_lbl.pack(side="left", padx=12)
        self.conf_chip = ctk.CTkLabel(row, text="", corner_radius=10, text_color="white", width=110)
        self.conf_chip.pack(side="left")
        self.why = ctk.CTkLabel(info, text="", wraplength=420, justify="left", anchor="w", corner_radius=6,
                                fg_color=("#FDF3E1", "#3A2E12"), text_color=("#8A5A00", "#E0A21B"))
        self.why.pack(fill="x", padx=18, pady=(6, 8), ipady=4)
        self.ask = ctk.CTkLabel(info, text="", anchor="w")
        self.ask.pack(fill="x", padx=18)
        self.entry = ctk.CTkEntry(info, height=52, font=self.f_big, justify="center")
        self.entry.pack(fill="x", padx=18, pady=6)
        self.err = ctk.CTkLabel(info, text="", text_color=FAIL, wraplength=430, anchor="w", justify="left")
        self.err.pack(fill="x", padx=18)
        self.save_btn = ctk.CTkButton(info, text="Save  (Enter)", height=44, font=self.f_head, command=self.save)
        self.save_btn.pack(fill="x", padx=18, pady=(6, 16))
        ctk.CTkLabel(right, text="All items  (click one to check or change it)", anchor="w",
                     font=self.f_head).grid(row=1, column=0, sticky="nw", pady=(14, 0))
        self.list = ctk.CTkScrollableFrame(right, corner_radius=14)
        self.list.grid(row=1, column=0, sticky="nsew", pady=(44, 0))
        self.list_btns: list = []

    def refresh_list(self):
        for b in self.list_btns:
            b.destroy()
        self.list_btns = []
        for k, it in enumerate(self.items):
            done = it["answer"] is not None
            label = {"cell": it["cell"].upper().replace("_", ""), "roll": "Roll no.", "section": "Section"}[it["kind"]]
            shown = it["answer"] if done else "?"
            b = ctk.CTkButton(self.list, anchor="w", height=30, corner_radius=6,
                              text=f"{'✓' if done else '•'}  {it['scan_id']}   {label:9s}  {it['read'] or '-'} -> {shown or 'blank'}",
                              fg_color=(("#E8EFF9", "#22304A") if k == self.i else "transparent"),
                              text_color=(OK if done else BRAND["navy_text"]), hover_color=("#EEF2F8", "#1F2B42"),
                              command=lambda k=k: self.jump(k))
            b.pack(fill="x", pady=1)
            self.list_btns.append(b)
        done = sum(i["answer"] is not None for i in self.items)
        self.done_bar.set(done / len(self.items) if self.items else 1)
        self.done_lbl.configure(text=f"{done} of {len(self.items)} checked" if self.items else "")
        self.n_check.configure(text=str(len(self.items) - done))
        left = len(self.items) - done
        if left:
            self.badge.configure(text=str(left))
            self.badge.place(relx=1.0, rely=0.5, x=-10, anchor="e")
        else:
            self.badge.place_forget()
        if self.items and not left:
            self.all_done.pack(fill="x", pady=(10, 0))
        else:
            self.all_done.pack_forget()

    def render_item(self):
        for w in self.crop_box.winfo_children():
            w.destroy()
        self.err.configure(text="")
        if not self.items:
            ctk.CTkLabel(self.crop_box, text="Nothing to check.\nEvery value was read confidently - go to Export.",
                         font=self.f_head).pack(expand=True)
            for w in (self.where, self.read_lbl, self.why, self.ask):
                w.configure(text="")
            self.conf_chip.configure(text="", fg_color="transparent")
            self.entry.delete(0, "end")
            return
        it = self.items[self.i]
        label = {"cell": "Mark" if it["cell"] == "mark" else f"Mark {it['cell'].upper().replace('_', '')}",
                 "roll": "Roll number",
                 "section": "Section letter"}[it["kind"]]
        self.where.configure(text=f"Cover {it['scan_id']}  ·  {label}      ({self.i + 1} / {len(self.items)})")
        self.read_lbl.configure(text=it["read"] or "(blank)")
        if it["conf"]:
            self.conf_chip.configure(text=f"sure {float(it['conf']):.0%}", fg_color=conf_colour(it["conf"]))
        else:
            self.conf_chip.configure(text="", fg_color="transparent")
        self.why.configure(text=f"Why: {it['why']}"
                                + (f"\nSaved as: {it['answer'] or 'blank'}  ✓  (change it and Save again)"
                                   if it["answer"] is not None else ""))
        self.ask.configure(text={"cell": "Correct mark - leave it empty for a blank or crossed-out cell",
                                 "roll": "Correct roll number (7 digits)", "section": "Section (A or B)"}[it["kind"]])
        for p in it["images"]:
            if Path(p).exists():
                ctk.CTkLabel(self.crop_box, text="", image=ctk_image(p, (620, 240))).pack(anchor="center", pady=6)
        self.entry.delete(0, "end")
        self.entry.insert(0, it["answer"] if it["answer"] is not None else it["read"])
        self.entry.select_range(0, "end")
        self.entry.focus_set()

    def _store(self, text: str):
        if not self.items:
            return
        it = self.items[self.i]
        value, err = validate(it["kind"], text)
        if value is None:
            self.err.configure(text=err)
            self.entry.focus_set()
            return
        try:
            save_answer(it, value)
        except PermissionError:
            self.err.configure(text="The results file is open in another program (Excel?). Close it and Save again.")
            return
        nxt = next((k for k in list(range(self.i + 1, len(self.items))) + list(range(self.i))
                    if self.items[k]["answer"] is None), None)
        if nxt is not None:
            self.i = nxt
        self.refresh_list()
        self.render_item()

    def save(self):
        self._store(self.entry.get())

    def move(self, step):
        if self.items:
            self.i = (self.i + step) % len(self.items)
            self.refresh_list()
            self.render_item()
        return "break"

    def jump(self, k):
        self.i = k
        self.refresh_list()
        self.render_item()

    def open_page(self):
        if self.items:
            it = self.items[self.i]
            CoverEditor(self, it["scan_id"], it["cell"])

    def reload_items(self):
        """Re-read the items after an edit elsewhere, keeping the same one selected."""
        cur = (self.items[self.i]["scan_id"], self.items[self.i]["cell"]) if self.items else None
        self.items = load_items()
        self.i = next((k for k, it in enumerate(self.items) if (it["scan_id"], it["cell"]) == cur), 0)
        self.refresh_list()
        if self.current == "review":
            self.render_item()
        elif self.current == "covers":
            self.render_covers()

    def batch_book(self) -> Path | None:
        """This batch's workbook: the last one exported, else the live camera workbook."""
        for b in (self.book, self.live_book() if self.cam_session else None):
            if b and b.exists():
                return b
        return None

    def update_book(self, parent=None):
        """Write the latest values into this batch's workbook (replaces that file)."""
        book = self.batch_book()
        if not book:
            messagebox.showinfo("SmartMark", "No workbook for this batch yet - use Export Excel.", parent=parent or self)
            return
        if not messagebox.askyesno("SmartMark", f"Update {book.name} with the latest values?\n\nThe file is "
                                   "replaced: anything you typed into it in Excel is lost.", parent=parent or self):
            return
        try:
            excel.build(book)
        except PermissionError:
            messagebox.showwarning("SmartMark", f"{book.name} is open in Excel. Close it, then press Update again.",
                                   parent=parent or self)
            return
        self.book = book
        left = sum(i["answer"] is None for i in self.items)
        self.result_lbl.configure(text=f"Updated:  {book}\n"
                                       f"{'Every value checked.' if not left else f'{left} item(s) left yellow to check.'}")
        self.result.pack(fill="x", pady=16)
        messagebox.showinfo("SmartMark", f"{book.name} is up to date.", parent=parent or self)

    # ---------------------------------------------------------------- 3. covers
    def _build_covers(self):
        p = self.pages["covers"]
        head = ctk.CTkFrame(p, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(head, text="All covers", font=self.f_title).pack(side="left")
        self.filter = ctk.CTkSegmentedButton(head, values=["All", "To check", "OK", "Retake"],
                                             command=lambda v: self.render_covers())
        self.filter.set("All")
        self.filter.pack(side="right")
        ctk.CTkLabel(p, text="Click a cover to see every box as it is now and change any value "
                             "(orange = still to check, green = checked by you).",
                     text_color=BRAND["muted"]).pack(anchor="w", pady=(2, 12))
        self.cover_list = ctk.CTkScrollableFrame(p, corner_radius=14)
        self.cover_list.pack(fill="both", expand=True)

    def render_covers(self):
        for w in self.cover_list.winfo_children():
            w.destroy()
        try:
            sheets = _read(reader.SHEETS_CSV)
        except FileNotFoundError:
            ctk.CTkLabel(self.cover_list, text="Nothing scanned yet.").pack(pady=20)
            return
        want = {"All": None, "To check": "review", "OK": "ok", "Retake": "fail"}[self.filter.get()]
        for s in sheets:
            if want and s["status"] != want:
                continue
            row = ctk.CTkFrame(self.cover_list, corner_radius=10)
            row.pack(fill="x", pady=3, padx=4)
            labels = [ctk.CTkLabel(row, text={"ok": "OK", "review": "CHECK", "fail": "RETAKE"}[s["status"]], width=74,
                                   corner_radius=8, fg_color=CHIP[s["status"]], text_color="white")]
            labels[0].pack(side="left", padx=10, pady=8)
            labels.append(ctk.CTkLabel(row, text=s["scan_id"], font=self.f_head, width=70, anchor="w"))
            labels[-1].pack(side="left")
            labels.append(ctk.CTkLabel(row, text=self.what(s), width=230, anchor="w"))
            labels[-1].pack(side="left")
            flagged = len(s["flagged_cells"].split())
            note = "; ".join(filter(None, [f"{flagged} mark(s) to check" if flagged else "", s["reasons"]]))
            labels.append(ctk.CTkLabel(row, text=note, anchor="w", text_color=BRAND["muted"]))
            labels[-1].pack(side="left", fill="x", expand=True)
            if s["status"] == "fail":
                continue  # nothing was read: retake the photo
            ctk.CTkButton(row, text="Open", width=70,
                          command=lambda sid=s["scan_id"]: CoverEditor(self, sid)).pack(side="right", padx=10)
            for w in [row] + labels:
                w.bind("<Button-1>", lambda e, sid=s["scan_id"]: CoverEditor(self, sid))
                w.configure(cursor="hand2")

    # ---------------------------------------------------------------- 4. export
    def _build_export(self):
        p = self.pages["export"]
        ctk.CTkLabel(p, text="Export to Excel", font=self.f_title).pack(anchor="w")
        self.export_about = ctk.CTkLabel(p, text="", text_color=BRAND["muted"], wraplength=900, justify="left")
        self.export_about.pack(anchor="w", pady=(2, 16))
        card = ctk.CTkFrame(p, corner_radius=14)
        card.pack(fill="x")
        self.export_info = ctk.CTkLabel(card, text="", font=self.f_head, anchor="w", justify="left")
        self.export_info.pack(fill="x", padx=18, pady=(18, 6))
        eb = ctk.CTkFrame(card, fg_color="transparent")
        eb.pack(fill="x", padx=18, pady=(6, 18))
        ctk.CTkButton(eb, text="Export Excel workbook", height=46, font=self.f_head,
                      command=self.export).pack(side="left")
        # after changing values: rewrite this batch's workbook instead of making a new one
        self.update_btn = ctk.CTkButton(eb, text="Update the last workbook", height=46, font=self.f_head,
                                        fg_color="transparent", border_width=1, text_color=BRAND["navy_text"],
                                        command=self.update_book)
        self.update_btn.pack(side="left", padx=10)
        self.result = ctk.CTkFrame(p, corner_radius=14)
        self.result_lbl = ctk.CTkLabel(self.result, text="", anchor="w", justify="left", wraplength=900)
        self.result_lbl.pack(fill="x", padx=18, pady=(18, 8))
        rb = ctk.CTkFrame(self.result, fg_color="transparent")
        rb.pack(fill="x", padx=18, pady=(0, 18))
        ctk.CTkButton(rb, text="Open workbook", fg_color=OK, hover_color="#26834c", command=self.open_book).pack(side="left")
        ctk.CTkButton(rb, text="Open folder", fg_color="transparent", border_width=1, text_color=BRAND["navy_text"],
                      command=lambda: self.open_path(self.book.parent if self.book else None)).pack(side="left", padx=8)

    def render_export(self):
        self.export_about.configure(text=(
            f"One row per cover, sorted by roll number: Roll No. and Mark (out of {MAX_MARK}). One class test per "
            "workbook." if MODE == "Class test" else
            "One row per student (Section A and B covers merged by roll number), each section = best 3 of its 4 "
            "questions, Final = A + B. Totals are live formulas."))
        left = sum(i["answer"] is None for i in self.items)
        self.export_info.configure(
            text=("All flagged items are checked - ready to export." if not left else
                  f"{left} item(s) not checked yet. They will be yellow in the workbook (you can still export)."),
            text_color=(OK if not left else REVIEW))
        book = self.batch_book()
        self.update_btn.configure(state="normal" if book else "disabled",
                                  text=f"Update {book.name}" if book else "Update the last workbook")

    def export(self):
        try:
            self.items = self.items or load_items()
        except FileNotFoundError:
            messagebox.showinfo("SmartMark", "Nothing scanned yet - scan some photos first.")
            return
        left = sum(x["answer"] is None for x in self.items)
        if left and not messagebox.askyesno("SmartMark", f"{left} item(s) not checked yet. They will stay yellow "
                                                         "in the workbook. Export anyway?"):
            return
        apply_answers(saved_items())  # already in the reports since each Save; repeated to be safe
        self.book = excel.build()
        self.reload_items()  # checked items stay listed, so they can still be changed
        self.result_lbl.configure(text=f"Saved:  {self.book}\n"
                                       f"{'Every value checked.' if not left else f'{left} item(s) left yellow to check in Excel.'}")
        self.result.pack(fill="x", pady=16)
        self.render_export()

    def open_book(self):
        self.open_path(self.book)

    @staticmethod
    def open_path(path):
        if path and Path(path).exists() and hasattr(os, "startfile"):
            os.startfile(path)  # Windows: opens Excel / Explorer


def selftest() -> None:
    """Brand theme applied; every page renders in light and dark; the choice is remembered."""
    url = "http://192.168.0.190:8765/WijVpyF2/"
    qr = np.array(qr_image(url).convert("L"))
    assert cv2.QRCodeDetector().detectAndDecode(qr)[0] == url, "QR code does not read back as the phone address"
    # live size check: corners in find_cover order (top-left, top-right, bottom-right, bottom-left), edges 1200 and 1300
    assert page_px(np.float32([[0, 0], [900, 0], [900, 1300], [0, 1200]])) == 1250
    # auto-capture: one cover is taken once, even when a hand or a blurred frame hides it for a check or two
    cover, other = np.float32([[0, 0], [900, 0], [900, 1300], [0, 1300]]), np.float32([[50, 0], [950, 0], [950, 1300], [50, 1300]])
    sh = AutoShutter()
    shots = [sh.update(o, 2000) for o in (cover, cover, cover, None, cover, cover, cover, None, None, cover, cover)]
    assert shots.count(True) == 1, shots  # hidden for 1-2 checks: still the same cover
    shots = [sh.update(o, 2000, ready) for o, ready in ((cover, False),) * 5 + ((cover, True),) * 3]
    assert not any(shots), shots  # a cover that is only "too small" for a while has not left either
    shots = [sh.update(o, 2000) for o in (None, None, None, other, other)]
    assert shots == [False, False, False, False, True], shots  # gone for 3 checks: the next cover is taken
    sh = AutoShutter()
    shots = [sh.update(cover, 2000, ready=False) for _ in range(4)] + [sh.update(cover, 2000) for _ in range(2)]
    assert shots == [False] * 5 + [True], shots  # too small: not taken until it is big enough and still

    def close(w):  # cancel pending timers first, or the next window's event loop reports them as errors
        for job in w.tk.call("after", "info"):
            w.tk.call("after", "cancel", job)
        w.destroy()

    apply_brand_theme()
    t = ctk.ThemeManager.theme
    assert t["CTkButton"]["fg_color"] == ["#2F5F98", "#3B7BD4"], t["CTkButton"]["fg_color"]
    assert t["CTk"]["fg_color"] == ["#F4F6FA", "#121A2B"]
    saved = THEME_FILE.read_text(encoding="utf-8") if THEME_FILE.exists() else None
    saved_zoom = ZOOM_FILE.read_text(encoding="utf-8") if ZOOM_FILE.exists() else None
    saved_focus = FOCUS_FILE.read_text(encoding="utf-8") if FOCUS_FILE.exists() else None
    THEME_FILE.unlink(missing_ok=True)
    app = SmartMarkApp()
    try:
        app.cam_zoom_changed(173.4)  # no camera running: only remembered
        assert ZOOM_FILE.read_text(encoding="utf-8") == "173"
        app.cam_focus.set(120.4)
        app.cam_focus_changed(manual=True)  # moving the slider turns autofocus off
        assert not app.cam_af.get() and FOCUS_FILE.read_text(encoding="utf-8") == "120"
        app.cam_af.select()
        app.cam_focus_changed()
        assert FOCUS_FILE.read_text(encoding="utf-8") == "auto"
        shots = []  # a selfie-stick Bluetooth remote is a keyboard: Volume Up (or Down, or Enter) = take the picture
        app.cam_capture = lambda: shots.append(1)
        app.show("camera")
        app.focus_force()
        app.update()
        for key in ("XF86AudioRaiseVolume", "XF86AudioLowerVolume", "Return", "space"):
            app.event_generate(f"<KeyPress-{key}>", when="tail")
        app.update()
        assert len(shots) == 4, shots
        app.show("review")
        app.update()
        app.event_generate("<KeyPress-XF86AudioRaiseVolume>", when="tail")
        app.update()
        assert len(shots) == 4, "remote must only take pictures on the Live camera page"
        del app.cam_capture
        assert ctk.get_appearance_mode() == "Light"
        for dark in (True, False, True):
            app.set_dark(dark)
            for key in ("scan", "review", "covers", "export", "camera"):
                app.show(key)
                app.update()
        assert THEME_FILE.read_text(encoding="utf-8").strip() == "Dark"
        app.items = []
        app.refresh_list()
        app.update()
        assert not app.badge.winfo_ismapped()  # no "0" badge
        app.items = [{"kind": "cell", "scan_id": "t1", "cell": "q1_a", "read": "8", "conf": "0.4",
                      "why": "low confidence", "images": [], "answer": None}]
        app.refresh_list()
        app.update()
        assert app.badge.cget("text") == "1" and app.badge.winfo_ismapped()
        app.show("scan")
        assert app.nav["scan"].cget("fg_color") in (BRAND["steel"], list(BRAND["steel"]))  # active item filled
    finally:
        close(app)
        THEME_FILE.write_text(saved, encoding="utf-8") if saved is not None else THEME_FILE.unlink(missing_ok=True)
        ZOOM_FILE.write_text(saved_zoom, encoding="utf-8") if saved_zoom is not None else ZOOM_FILE.unlink(missing_ok=True)
        FOCUS_FILE.write_text(saved_focus, encoding="utf-8") if saved_focus is not None else FOCUS_FILE.unlink(missing_ok=True)
    edit_selftest(close)
    slow = SmartMarkApp()  # a slow laptop: building the window takes longer than the zoom delay
    time.sleep(0.6)
    slow.after(1500, slow.quit)
    slow.mainloop()
    zoomed = slow.state() == "zoomed"
    close(slow)
    assert zoomed, "window did not open maximised after a slow start"
    print("selftest ok")


def edit_selftest(close) -> None:
    """Saves go into the reports at once and stay editable; the camera's rewrite keeps them; the cover editor
    and Update Excel work. Runs on a made-up batch in a temporary folder, never on the real reports."""
    import tempfile
    global REPORT_DIR, CORRECTIONS
    real = REPORT_DIR, CORRECTIONS, MODE, MODE_FILE.read_text(encoding="utf-8") if MODE_FILE.exists() else None
    tmp = Path(tempfile.mkdtemp())
    REPORT_DIR, CORRECTIONS = tmp, tmp / "corrections.csv"
    set_mode("Term final")
    cells = reader.MARK_CELLS
    photo = tmp / "cover.jpg"
    cv2.imwrite(str(photo), np.full((400, 300, 3), 200, np.uint8))

    def fixture():  # one cover: roll unsure, q1_a read 8 unsure, every other cell blank
        ANSWERS.unlink(missing_ok=True)
        _write(reader.SHEETS_CSV, [{"scan_id": "s1", "file": str(photo), "status": "review", "section": "A",
                                    "roll_no": "2309037", "reasons": "roll box 3 unclear; lines up to 36 px off template",
                                    "flagged_cells": "q1_a",
                                    **{c: ("8" if c == "q1_a" else "") for c in cells}}],
               ["scan_id", "file", "status", "section", "roll_no", "reasons", "flagged_cells"] + cells)
        _write(reader.CELLS_CSV, [{"scan_id": "s1", "cell": c, "value": "8" if c == "q1_a" else "",
                                   "confidence": "0.40" if c == "q1_a" else "0.99", "note": "",
                                   "flag": "low confidence" if c == "q1_a" else ""} for c in cells],
               ["scan_id", "cell", "value", "confidence", "note", "flag"])

    def now(cell):
        return next(c for c in _read(reader.CELLS_CSV) if c["cell"] == cell)

    saved_box = {k: getattr(messagebox, k) for k in ("askyesno", "showinfo", "showwarning")}
    saved_build = excel.build
    try:
        fixture()
        items = load_items()
        assert [i["cell"] for i in items] == ["roll", "q1_a"], items
        save_answer(items[1], "3")
        assert now("q1_a")["value"] == "3" and not now("q1_a")["flag"], "Save did not reach the reports"
        items = load_items()
        assert [(i["cell"], i["read"], i["answer"]) for i in items] == [("roll", "2309037", None), ("q1_a", "8", "3")]
        save_answer(items[1], "5")  # changed later
        save_answer({"kind": "cell", "scan_id": "s1", "cell": "q2_b", "read": "", "images": ["x"]}, "7")
        assert len(load_saved()) == 2, load_saved()
        with CORRECTIONS.open(encoding="utf-8-sig") as f:
            assert [(r["read"], r["corrected"]) for r in csv.DictReader(f)] == [("8", "3"), ("3", "5"), ("", "7")]
        answers = ANSWERS.read_text(encoding="utf-8")
        fixture()  # the live camera rewrites the reports from what was read ...
        ANSWERS.write_text(answers, encoding="utf-8")
        apply_answers(saved_items())  # ... then puts the answers back
        assert (now("q1_a")["value"], now("q2_b")["value"]) == ("5", "7")

        fixture()
        app = SmartMarkApp()
        app.switch_mode("Term final")
        app.show("review")
        app.update()
        assert not hasattr(app, "keep_btn") and not hasattr(app, "blank_btn"), "only the text box and Save"
        assert app.items[app.i]["cell"] == "roll" and not app.all_done.winfo_ismapped()
        app.entry.delete(0, "end")
        app.entry.insert(0, "2309038")
        app.save()
        assert app.items[app.i]["cell"] == "q1_a" and app.entry.get() == "8"
        app.save()  # keeps the 8
        app.update()
        assert app.all_done.winfo_ismapped(), "no 'all checked' message"
        assert _read(reader.SHEETS_CSV)[0]["status"] == "ok"
        app.jump(0)  # still listed: change it again
        assert app.entry.get() == "2309038"

        ed = CoverEditor(app, "s1", "q2_b")
        ed.entry.delete(0, "end")
        ed.entry.insert(0, "4")
        ed.save()
        assert now("q2_b")["value"] == "4" and ed.tiles["q2_b"].cget("text") == "4"
        ed.pick("section")
        ed.entry.delete(0, "end")
        ed.entry.insert(0, "c")
        ed.save()
        assert "A or B" in ed.msg.cget("text") and _read(reader.SHEETS_CSV)[0]["section"] == "A"
        ed.photo_switch.select()
        ed.toggle_photo()
        ed.update()
        assert ed.photo.winfo_ismapped() and not ed.boxes.grid_info() and ed.photo.cget("image")
        ed.photo_switch.deselect()
        ed.toggle_photo()
        ed.update()
        assert ed.boxes.grid_info() and not ed.photo.winfo_ismapped()
        ed.destroy()

        calls = []
        messagebox.askyesno = lambda *a, **k: True
        messagebox.showinfo = messagebox.showwarning = lambda *a, **k: calls.append(a[1])
        excel.build = lambda out=None: calls.append(out)
        app.update_book()
        assert calls == ["No workbook for this batch yet - use Export Excel."], calls
        app.book = tmp / "SmartMark_marks_test.xlsx"
        app.book.write_bytes(b"")
        calls.clear()
        app.update_book()
        assert calls[0] == app.book, calls  # overwritten in place, not a new file
        excel.build = lambda out=None: (_ for _ in ()).throw(PermissionError())
        calls.clear()
        app.update_book()
        assert "open in Excel" in calls[0], calls
        close(app)
    finally:
        for k, f in saved_box.items():
            setattr(messagebox, k, f)
        excel.build = saved_build
        REPORT_DIR, CORRECTIONS = real[0], real[1]
        set_mode(real[2])
        MODE_FILE.write_text(real[3], encoding="utf-8") if real[3] is not None else MODE_FILE.unlink(missing_ok=True)


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    apply_brand_theme()
    SmartMarkApp().mainloop()


if __name__ == "__main__":
    main()
