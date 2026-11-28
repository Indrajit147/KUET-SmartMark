r"""SmartMark - teacher app (Milestone 7). "Term final" / "Class test" switch at the top left: 09 + 10 or 09b + 10b.

    .venv\Scripts\python.exe scripts\smartmark_app.py      (or SmartMark.exe after build_exe.bat)

1  Scan photos     choose the folder of cover photos, press Scan (about 1 s per photo); live progress and counts.
2  Check flagged   each doubtful item: the photo of what was written, what was read, how sure, and why.
                   Type the right value + Enter, or Keep / Blank. Up/Down = previous/next; click any item to jump.
3  All covers      every cover with its status; View shows the whole page with what was read.
4  Export Excel    applies the answers and writes a new workbook in output\ (Open workbook / Open folder).
Answers are saved as you go (reports\review_answers.json), so closing the app loses nothing.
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

from PIL import Image, ImageTk

from common import PREVIEW_DIR, REPORT_DIR, ROOT
from sm_camera import AutoShutter, Camera, FolderWatch, PhoneUpload, find_cover, read_image

PROCESSED = ROOT / "data" / "processed"
CORRECTIONS = REPORT_DIR / "teacher_corrections.csv"
MODE_FILE = REPORT_DIR / "app_mode.txt"
THEME_FILE = REPORT_DIR / "app_theme.txt"  # "Light" or "Dark", set by the sun/moon switch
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
    return "roll" if "roll" in reason else ("section" if "section letter" in reason else "sheet")


def load_items() -> list[dict]:
    """Everything the teacher must look at: flagged cells, unsure roll numbers / section letters, odd pages."""
    items = []
    for s in _read(reader.SHEETS_CSV):
        if s["status"] == "fail":
            continue  # cannot be fixed on screen - listed as 'retake' in the summary
        read_dir = PROCESSED / s["scan_id"] / "read"
        for kind in ("roll", "section", "sheet"):
            why = [r for r in s["reasons"].split("; ") if r and reason_kind(r) == kind]
            if not why:
                continue
            images = {"roll": [read_dir / "roll_row.png"],
                      "section": [read_dir / "letter.png"],
                      "sheet": [PREVIEW_DIR / reader.PREVIEW_SUB / f"{s['scan_id']}.jpg"]}[kind]
            read = {"roll": s["roll_no"], "section": s["section"], "sheet": ""}[kind]
            items.append({"kind": kind, "scan_id": s["scan_id"], "cell": kind, "read": read, "conf": "",
                          "why": "; ".join(why), "images": [str(p) for p in images], "answer": None})
    for c in _read(reader.CELLS_CSV):
        if c["flag"] and c["cell"] in reader.MARK_CELLS:
            items.append({"kind": "cell", "scan_id": c["scan_id"], "cell": c["cell"], "read": c["value"],
                          "conf": c["confidence"], "why": c["flag"],
                          "images": [str(PROCESSED / c["scan_id"] / "read" / f"{c['cell']}.png")], "answer": None})
    saved = json.loads(ANSWERS.read_text(encoding="utf-8")) if ANSWERS.exists() else {}
    for it in items:
        it["answer"] = saved.get(f"{it['scan_id']}|{it['cell']}|{it['read']}")
    return items


def save_answers(items: list[dict]) -> None:
    ANSWERS.write_text(json.dumps({f"{i['scan_id']}|{i['cell']}|{i['read']}": i["answer"] for i in items
                                   if i["answer"] is not None}, indent=1), encoding="utf-8")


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
    if kind == "section":
        return (t.upper(), "") if t.upper() in ("A", "B") else (None, "Type A or B.")
    return "ok", ""  # 'sheet': looking at it and pressing Enter confirms the page was read properly


def apply_answers(items: list[dict]) -> int:
    """Write the teacher's answers into the reports (checked items stop being flagged). Returns how many."""
    sheets, cells = _read(reader.SHEETS_CSV), _read(reader.CELLS_CSV)
    by_sheet = {s["scan_id"]: s for s in sheets}
    by_cell = {(c["scan_id"], c["cell"]): c for c in cells}
    log, done = [], 0
    for it in items:
        if it["answer"] is None:
            continue
        done += 1
        s = by_sheet[it["scan_id"]]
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
        if it["answer"] != it["read"] and it["kind"] != "sheet":
            log.append({"time": time.strftime("%Y-%m-%d %H:%M"), "scan_id": it["scan_id"], "item": it["cell"],
                        "read": it["read"], "corrected": it["answer"], "crop": it["images"][0]})
    for s in sheets:
        s["flagged_cells"] = " ".join(c["cell"] for c in cells if c["scan_id"] == s["scan_id"] and c["flag"])
        if s["status"] != "fail":
            s["status"] = "review" if s["flagged_cells"] or s["reasons"] else "ok"
    _write(reader.SHEETS_CSV, sheets, list(sheets[0]))
    _write(reader.CELLS_CSV, cells, list(cells[0]))
    if log:
        new = not CORRECTIONS.exists()
        with CORRECTIONS.open("a", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(log[0]))
            if new:
                w.writeheader()
            w.writerows(log)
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


class PageViewer(ctk.CTkToplevel):
    """Pop-up showing a whole cover with what was read (orange boxes = flagged)."""
    def __init__(self, master, sid: str):
        super().__init__(master)
        self.title(f"Cover {sid} - what SmartMark read")
        self.geometry("760x900")
        path = PREVIEW_DIR / reader.PREVIEW_SUB / f"{sid}.jpg"
        if path.exists():
            ctk.CTkLabel(self, text="", image=ctk_image(str(path), (720, 840), 1.0)).pack(padx=16, pady=16)
        else:
            ctk.CTkLabel(self, text="No preview for this cover (the photo was not recognised).").pack(padx=30, pady=30)
        self.after(100, self.lift)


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
        self.bind("<Return>", lambda e: self.save() if self.current == "review" else None)
        self.bind("<Up>", lambda e: self.move(-1) if self.current == "review" else None)
        self.bind("<Down>", lambda e: self.move(1) if self.current == "review" else None)
        self.bind("<space>", lambda e: self.cam_capture() if self.current == "camera" else None)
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
        self.cam_snap = ctk.CTkButton(ctl, text="Take picture now  (Space)", height=42, font=self.f_head,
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

    def live_book(self) -> Path:
        return ROOT / "output" / f"SmartMark_{'CT_' if MODE == 'Class test' else ''}live_{self.cam_session}.xlsx"

    def cam_new_batch(self):
        if self.cam_busy:
            self.cam_last.configure(text="Still reading the last picture - try again in a moment.")
            return
        self.cam_results, self.cam_order = {}, []
        self.cam_session = time.strftime("%Y%m%d_%H%M%S")
        ANSWERS.unlink(missing_ok=True)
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
            self.cam_outline = None if out is None else (out / k, f.shape[:2])
            if self.shutter.update(out, float(np.hypot(*small.shape[:2]))) and self.cam_auto.get():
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
                self.cam_snap.configure(state="normal" if isinstance(self.cam, Camera) else "disabled", text="Take picture now  (Space)")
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
            if ol is not None and ol[1] == f.shape[:2]:
                cv2.polylines(f, [ol[0].astype(np.int32)], True, (90, 200, 60), max(3, f.shape[0] // 180))
            watching = isinstance(cam, FolderWatch)
            self.cam_hint.configure(
                text=("Reading the cover..." if self.cam_busy else
                      cam.note or (f"Last photo shown - phone page: {cam.url}" if isinstance(cam, PhoneUpload) else
                                   f"Last photo shown - waiting for the next one in {cam.folder.name}") if watching else
                      "Cover found - hold it still" if ol is not None else "Hold a cover under the camera"),
                text_color=(REVIEW if self.cam_busy or watching and cam.note else OK if ol is not None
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
        self.cam_snap.configure(state="normal" if isinstance(self.cam, Camera) else "disabled", text="Take picture now  (Space)")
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
        self.done_bar = ctk.CTkProgressBar(p, height=10, progress_color=OK)
        self.done_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 16))
        self.done_bar.set(0)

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
        btns = ctk.CTkFrame(info, fg_color="transparent")
        btns.pack(fill="x", padx=18, pady=(6, 4))
        btns.grid_columnconfigure((0, 1, 2), weight=1, uniform="btn")  # equal widths whatever the labels
        self.keep_btn = ctk.CTkButton(btns, text="Keep", fg_color=OK, hover_color="#26834c", command=self.keep)
        self.keep_btn.grid(row=0, column=0, sticky="ew")
        self.blank_btn = ctk.CTkButton(btns, text="Blank", fg_color=("#8A96AD", "#46526B"),
                                       hover_color=("#77839B", "#525F7A"), command=self.blank)
        self.blank_btn.grid(row=0, column=1, sticky="ew", padx=6)
        ctk.CTkButton(btns, text="Save  (Enter)", command=self.save).grid(row=0, column=2, sticky="ew")
        nav = ctk.CTkFrame(info, fg_color="transparent")
        nav.pack(fill="x", padx=18, pady=(4, 16))
        ctk.CTkButton(nav, text="<  Previous", width=120, fg_color="transparent", border_width=1,
                      text_color=BRAND["navy_text"], command=lambda: self.move(-1)).pack(side="left")
        ctk.CTkButton(nav, text="Next  >", width=120, fg_color="transparent", border_width=1,
                      text_color=BRAND["navy_text"], command=lambda: self.move(1)).pack(side="right")
        ctk.CTkLabel(right, text="All items  (click to jump)", anchor="w", font=self.f_head).grid(row=1, column=0, sticky="nw", pady=(14, 0))
        self.list = ctk.CTkScrollableFrame(right, corner_radius=14)
        self.list.grid(row=1, column=0, sticky="nsew", pady=(44, 0))
        self.list_btns: list = []

    def refresh_list(self):
        for b in self.list_btns:
            b.destroy()
        self.list_btns = []
        for k, it in enumerate(self.items):
            done = it["answer"] is not None
            label = {"cell": it["cell"].upper().replace("_", ""), "roll": "Roll no.", "section": "Section",
                     "sheet": "Page"}[it["kind"]]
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
            self.keep_btn.configure(text="Keep")
            return
        it = self.items[self.i]
        label = {"cell": "Mark" if it["cell"] == "mark" else f"Mark {it['cell'].upper().replace('_', '')}",
                 "roll": "Roll number",
                 "section": "Section letter", "sheet": "Whole page"}[it["kind"]]
        self.where.configure(text=f"Cover {it['scan_id']}  ·  {label}      ({self.i + 1} / {len(self.items)})")
        self.read_lbl.configure(text=it["read"] or ("(blank)" if it["kind"] != "sheet" else ""))
        if it["conf"]:
            self.conf_chip.configure(text=f"sure {float(it['conf']):.0%}", fg_color=conf_colour(it["conf"]))
        else:
            self.conf_chip.configure(text="", fg_color="transparent")
        self.why.configure(text=f"Why: {it['why']}")
        self.ask.configure(text={"cell": "Correct mark (empty = blank cell)", "roll": "Correct roll number (7 digits)",
                                 "section": "Section (A or B)", "sheet": "Page read correctly? Press Enter / Keep"}[it["kind"]])
        self.keep_btn.configure(text=f"Keep  {it['read']}" if it["read"] else "Keep")
        self.blank_btn.configure(state="normal" if it["kind"] == "cell" else "disabled")
        for p in it["images"]:
            if Path(p).exists():
                box = (620, 520) if it["kind"] == "sheet" else (620, 240)
                ctk.CTkLabel(self.crop_box, text="", image=ctk_image(p, box)).pack(anchor="center", pady=6)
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
        it["answer"] = value
        save_answers(self.items)
        nxt = next((k for k in list(range(self.i + 1, len(self.items))) + list(range(self.i))
                    if self.items[k]["answer"] is None), None)
        if nxt is not None:
            self.i = nxt
        self.refresh_list()
        self.render_item()
        if nxt is None:
            self.where.configure(text="All items checked  ✓   Go to Export Excel.")

    def save(self):
        self._store(self.entry.get())

    def keep(self):
        self._store(self.items[self.i]["read"] if self.items else "")

    def blank(self):
        self._store("")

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
            PageViewer(self, self.items[self.i]["scan_id"])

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
        ctk.CTkLabel(p, text="Click a cover to see the whole page with what was read (orange = flagged).",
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
            ctk.CTkLabel(row, text={"ok": "OK", "review": "CHECK", "fail": "RETAKE"}[s["status"]], width=74,
                         corner_radius=8, fg_color=CHIP[s["status"]], text_color="white").pack(side="left", padx=10, pady=8)
            ctk.CTkLabel(row, text=s["scan_id"], font=self.f_head, width=70, anchor="w").pack(side="left")
            ctk.CTkLabel(row, text=self.what(s), width=230, anchor="w").pack(side="left")
            flagged = len(s["flagged_cells"].split())
            note = "; ".join(filter(None, [f"{flagged} mark(s) to check" if flagged else "", s["reasons"]]))
            ctk.CTkLabel(row, text=note, anchor="w", text_color=BRAND["muted"]).pack(side="left", fill="x", expand=True)
            ctk.CTkButton(row, text="View", width=70, command=lambda sid=s["scan_id"]: PageViewer(self, sid)).pack(side="right", padx=10)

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
        ctk.CTkButton(card, text="Export Excel workbook", height=46, font=self.f_head,
                      command=self.export).pack(anchor="w", padx=18, pady=(6, 18))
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
        apply_answers(self.items)
        ANSWERS.unlink(missing_ok=True)
        self.book = excel.build()
        self.items = load_items()  # whatever is still flagged after the corrections
        self.i = 0
        self.refresh_list()
        self.result_lbl.configure(text=f"Saved:  {self.book}\n"
                                       f"{'Every value checked.' if not self.items else f'{len(self.items)} cell(s) left yellow to check in Excel.'}")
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

    def close(w):  # cancel pending timers first, or the next window's event loop reports them as errors
        for job in w.tk.call("after", "info"):
            w.tk.call("after", "cancel", job)
        w.destroy()

    apply_brand_theme()
    t = ctk.ThemeManager.theme
    assert t["CTkButton"]["fg_color"] == ["#2F5F98", "#3B7BD4"], t["CTkButton"]["fg_color"]
    assert t["CTk"]["fg_color"] == ["#F4F6FA", "#121A2B"]
    saved = THEME_FILE.read_text(encoding="utf-8") if THEME_FILE.exists() else None
    THEME_FILE.unlink(missing_ok=True)
    app = SmartMarkApp()
    try:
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
    slow = SmartMarkApp()  # a slow laptop: building the window takes longer than the zoom delay
    time.sleep(0.6)
    slow.after(1500, slow.quit)
    slow.mainloop()
    zoomed = slow.state() == "zoomed"
    close(slow)
    assert zoomed, "window did not open maximised after a slow start"
    print("selftest ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    apply_brand_theme()
    SmartMarkApp().mainloop()


if __name__ == "__main__":
    main()
