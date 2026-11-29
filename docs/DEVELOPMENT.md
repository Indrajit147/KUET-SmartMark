# SmartMark development guide

Everything needed to rebuild SmartMark from the photos: labelling, template, alignment, digit dataset,
training, end-to-end reading, the workbook and the teacher app. Commands are for Windows Command Prompt,
run from the project folder. Each section names the milestone (M1-M7) it belongs to.

## Requirements

- Windows laptop, VS Code, a **standard** Python 3.10–3.14 (not the free-threaded "3.14t" build: OpenCV has no ready-made package for it). `py -0p` lists the installed versions.
- Permission to use the scans; keep real exam data private
- At least one JPG, JPEG, PNG, BMP, TIFF or WEBP scan

## 1 — Set up (Command Prompt)

Open **Command Prompt** (or VS Code's terminal set to *Command Prompt*) and run:

```bat
E:
cd "E:\3-2\KUET_SmartMark_Milestone1_Starter\KUET_SmartMark_Starter"
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
```

`--only-binary=:all:` stops pip from trying to compile a package from source (that needs Visual Studio).
The virtual environment lives inside this folder on E:, so nothing is installed to C:.
(To keep pip's download cache off C: too, run `set PIP_CACHE_DIR=E:\pip-cache` first.)

## 2 — Place scans

Print the blank covers in `FrontSheet\` (Set A for questions 1-4, Set B for 5-8), fill them in, photograph them
and copy the photos to `data\raw\`. Do NOT overwrite or modify originals. `data\raw\`, everything made from it
and the label CSVs are in `.gitignore`, because they hold students' roll numbers and marks. Subfolders are allowed (`data\raw\section_A\`, ...).

Naming convention: `a###.jpg` for Section A covers and `b###.jpg` for Section B covers. The validator uses the first letter to catch a wrong `section` value.

If the source consists of PDF pages, export them to high-resolution JPG/PNG first; do not take low-resolution screenshots.

## 3 — Inspect

```bat
.venv\Scripts\python.exe scripts\01_inspect_dataset.py
```

Generated files:

- `reports\image_inventory.csv`: image dimensions, file hashes, probable exact duplicates, and warnings to review.
- `data\preview\contact_sheet.jpg`: quick visual overview of the scanned sheets.
- `annotations\sheet_labels.csv`: label rows matched to each scan. `scan_id` is the file name without extension (`a001`).

## 4 — Label in Excel, then import

Read `annotations\LABELING_GUIDE.md`, copy `annotations\SmartMark_label_template.xlsx` to
`annotations\SmartMark_labels.xlsx` (kept out of git) and type labels there: one row per student, with the Section A
photo in `scan_A` (Q1-Q4) and the Section B photo in `scan_B` (Q5-Q8), e.g. `a2121` / `b2121`. Save, then:

```bat
.venv\Scripts\python.exe scripts\02_import_xlsx_labels.py
```

This rebuilds `annotations\sheet_labels.csv` (one row per photo) from the workbook (a copy of the previous CSV is kept as
`sheet_labels.backup.csv`). Excel is the source of truth — always edit Excel and re-import; don't hand-edit the CSV.
Close the workbook in Excel if the script says it can't open it.

## 5 — Validate the labels

```bat
.venv\Scripts\python.exe scripts\03_validate_labels.py
```

- `ERROR` = the label is wrong or inconsistent (wrong section for the file name, mark outside the section,
  bad roll number, mark > 35, the same roll + section appearing twice, missing image file).
- `REVIEW` = probably fine but worth a look (`?` marks, a question totalling exactly 35, fewer than 3 questions attempted).
- The full list is written to `reports\label_issues.csv`.

The validator checks annotation consistency only; it does **not** judge image recognition accuracy.

## Identity of a script

A student has one Section A cover and one Section B cover with the same roll number.
So a script is identified by **roll_no + section**, never roll_no alone. Every later step (merging, the final
marks spreadsheet) must key on both.

## 6 — Template and region map (Milestone 1, rebuilt for the SmartMark cover)

`templates\smartmark_cover_v1\` holds the alignment template made from the blank Set A cover
(`FrontSheet\SmartMark_Front_Sheet_Set_A.jpg`), the region map `regions.json` (7 roll boxes, the 8x4 marks grid,
the A/B letter) and `regions_preview.jpg` showing those regions; the B letter comes from the Set B cover.
Rebuild only if the cover design changes (export the new design as full-page JPG/PNG images first):

```bat
.venv\Scripts\python.exe scripts\build_template.py
```

Common photo problems and how they are handled: `docs\IMAGE_ISSUES.md`.

The Class Test cover has its own template, `templates\smartmark_ct_v1\` (7 roll boxes + 2 mark boxes, tens and
units; no grid, no section letter), built from `FrontSheet\SmartMark_Class_Test_Cover.png` (rendered at 300 dpi
from the PDF next to it - the command is in the script's docstring, needs `pip install pypdfium2` once):

```bat
.venv\Scripts\python.exe scripts\build_template_ct.py
```

The blank CT cover has few printed features (~430, the term-final one ~6x more), so its `regions.json` sets
`"min_inliers": 30` (real photos match 36-190; term-final photos match at most ~21 and are refused).

## 7 — Align and crop every scan (Milestone 2)

```bat
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe scripts\04_align_and_crop.py
.venv\Scripts\python.exe scripts\05_evaluate_m2.py
```

- `data\processed\<scan_id>\`: aligned page, 7 roll-box crops, 32 mark-cell crops, ink masks (`mask\`), `sheet.json`.
- `data\preview\m2\<scan_id>.jpg`: crops laid out like the sheet, ink tinted, written cells boxed green — check these by eye.
- `reports\m2_alignment.csv`: per scan `ok` / `review` / `fail` with the reason (e.g. empty roll boxes).
- `reports\m2_evaluation.txt`: the M2 exit-gate check against your labels.
- About 1–2 seconds per photo on a laptop CPU.

## 8 — Digit dataset from your sheets (Milestone 3)

```bat
.venv\Scripts\python.exe scripts\06_extract_digits.py
```

- Splits every written cell and roll box into single digits, labels them from `sheet_labels.csv`
  and saves them MNIST-style (28x28) in `data\digits\train\<class>\` and `data\digits\test\<class>\`.
  `data\digits\index.csv` lists every image. Class `x` = scribble / dash / crossed-out = read as EMPTY.
- Leading zeros ("09" labeled 9) and faint, broken strokes are handled automatically. An extra piece in front of
  the mark counts as a leading 0 only if it has a loop; otherwise it is `x` (a border line or open scribble).
- Check `data\preview\m3_extra_piece.jpg`: every cell with an extra piece in front. A scribbled digit there
  (e.g. a struck-out 8 before "10") would be learnt as "0" - add it to `annotations\digit_overrides.csv`.
- Cells it cannot match go to `reports\m3_review.csv`. Fix a cell by adding a line to
  `annotations\digit_overrides.csv` (`scan_id,crop,labels`, e.g. `a2403,q2_c,x10` = scribble, 1, 0).
- Test set: `TEST_STUDENTS` in the script (default 0 = every photo trains; test on a separate photo set
  with step 11). Set it to e.g. 6 to hold out whole students for `reports\m4_report.txt` scores.
- `08_train_digits.py` needs this step. It also trains on `data\digits\old_kuet\` when that folder exists:
  1,035 digits from the 48 photos of the earlier KUET-logo cover, restored from git history (gitignored):
  `git archive f9e97af^ data/digits/train data/digits/test | tar -x -C data/digits/old_kuet --strip-components=2`,
  plus `index.csv` with paths rewritten to `data/digits/old_kuet/...` and every split set to `train`.
- Visual check: `data\preview\m3_digits.jpg`.

## 9 — Public digit datasets (Milestone 3)

Download EMNIST "digits" (280,000 handwritten digits, NIST) straight to E: with Windows' built-in
`curl` and `tar` (about 560 MB download, ~20 MB kept):

```bat
cd /d "E:\3-2\KUET_SmartMark_Milestone1_Starter\KUET_SmartMark_Starter"
mkdir data\external\emnist
curl -L -o data\external\emnist\gzip.zip https://biometrics.nist.gov/cs_links/EMNIST/gzip.zip
tar -xf data\external\emnist\gzip.zip -C data\external\emnist gzip/emnist-digits-train-images-idx3-ubyte.gz gzip/emnist-digits-train-labels-idx1-ubyte.gz gzip/emnist-digits-test-images-idx3-ubyte.gz gzip/emnist-digits-test-labels-idx1-ubyte.gz
del data\external\emnist\gzip.zip
.venv\Scripts\python.exe scripts\07_import_public_digits.py
```

Result: `data\digits\public.npz` + `data\preview\m3_public.jpg` (each row one digit, upright).
If the NIST download fails, MNIST works too: put its four `*-idx?-ubyte.gz` files in `data\external\mnist\`.

## 9b — Touching digits and real strike-outs (Milestone 8, optional)

Two more public datasets teach the reader the two things EMNIST does not show: digits that touch, and
marks crossed out with a real pen. Download each from its authors' page and unpack it so the folders look like this:

```
data\external\ufpr_touching\BaseSinteticaClassificada\00 ... 99\      UFPR Touching Pairs (TPDatabase.tar.gz), built from NIST SD19
data\external\strikethrough\train, validation, test\                  Heil, Vats & Hast (ICDAR 2021) single-writer genuine strikethrough set, CC BY-SA 4.0
```

Both folders and the file built from them are in `.gitignore`: they are third-party data, not ours to republish.

```bat
.venv\Scripts\python.exe scripts\07b_import_touching_strikes.py --selftest
.venv\Scripts\python.exe scripts\07b_import_touching_strikes.py
```

- Takes about 30 minutes (159,000 small files). Result: `data\digits\public_extra.npz` + `data\preview\m8_extra.jpg`
  (top half = digits with a bit of a neighbour left on, bottom half = crossed out).
- Touching pairs are cut by the same splitter the reader uses; pairs cut far from the true point are dropped.
- Every 7th touching-pair writer and the strikethrough `test` split are never used for training - step 10b tests on them.
- `08_train_digits.py` picks the file up by itself when it exists; without it, training works as before.

## 10 — Train the digit reader (Milestone 4)

Runs on your laptop CPU; your images never leave the machine. One-time install (into `.venv` on E:):

```bat
set PIP_CACHE_DIR=E:\pip-cache
.venv\Scripts\python.exe -m pip install --only-binary=:all: torch onnx onnxscript
```

Then a 2-minute setup check, followed by the real run (about 10-20 minutes):

```bat
.venv\Scripts\python.exe scripts\08_train_digits.py --quick
.venv\Scripts\python.exe scripts\08_train_digits.py
```

- Pre-trains on the 280,000 public digits + generated scribbles, then fine-tunes on your digits.
- Classes: 0-9 and `x` (scribble / dash / crossed-out = read as EMPTY).
- `reports\m4_report.txt`: accuracy on the held-out students per digit, per cell, per roll number,
  before and after fine-tuning, plus the M4 gate (digit >= 99%, cell >= 98%, roll >= 97%).
  With no held-out students it only says so: test the model on a separate photo set with step 11.
- `data\preview\m4_mistakes.jpg`: every wrong answer, labeled `true>predicted`.
- `models\digit_cnn.onnx`: the model, checked to give the same answers in OpenCV (no PyTorch needed to use it).

## 10b — Compare models on outside handwriting (Milestone 8)

Keep a copy of the old model before retraining (`models\backup_pre_m8\`), then:

```bat
.venv\Scripts\python.exe scripts\08b_benchmark_public.py models\backup_pre_m8\digit_cnn.onnx models\digit_cnn.onnx
```

Writes `reports\m8_benchmark.txt`. The column that matters is `silent`: wrong and not flagged.
Result of the M8 retrain (1,500 samples per test, old -> new):

| test | right | silent |
|---|---|---|
| single digit | 97.4% -> 97.1% | 0.5% -> 0.6% |
| two digits apart | 97.7% -> 97.9% | 0.1% -> 0.1% |
| crossed out (should read empty) | 19.0% -> 79.0% | 11.0% -> 4.1% |
| touching pair | 51.5% -> 62.9% | 11.7% -> 11.7% |

Crossed-out marks are much better. Touching pairs are read right more often, but the silent errors did not
move: that is the next thing to fix (see "Next milestone").
A new model replaces the old one only if step 11 still shows 0 accepted-wrong cells on the held-out students
at the 0.85 threshold (it does: 127 accepted, 0 wrong, 16 flagged; rolls 12/12).

## 11 — Read covers end to end (Milestone 5)

```bat
.venv\Scripts\python.exe scripts\09_read_sheets.py
.venv\Scripts\python.exe scripts\09_read_sheets.py D:\scans\new_batch
```

Photo -> section letter, roll number and all 32 marks, each with a confidence. About 1-2 s per photo.
Ink of any pen colour inside a box is read (`sm_align.ink_mask`); check it with
`scripts\09_read_sheets.py --selftest`.
Doubtful cells are **flagged, never guessed**: confidence below `--threshold` (default `CONF_THRESHOLD` = 0.85 at the top of the script), a mark above 35,
a question totalling above 35, crossed-out ink that still looks like a digit. Writing in the other section's rows
(Q5-Q8 on an A cover, Q1-Q4 on a B cover) is ignored: those questions are not allowed there.
Crossed-out / scribbled marks are read as empty. Sheets with empty or unclear roll boxes, or a repeated
roll + section in the batch, are marked `review`.

- `reports\m5_sheets.csv`: one row per photo (status, section, roll, marks, reasons).
- `reports\m5_cells.csv`: one row per cell (value, confidence, flag).
- `data\preview\m5\<scan_id>.jpg`: crops with the value read; orange = flagged.
- `reports\m5_evaluation.txt`: for labeled sheets, wrong values that were NOT flagged vs. flag rate, per threshold.

## 12 — The marks workbook (Milestone 6)

```bat
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.venv\Scripts\python.exe scripts\09_read_sheets.py
.venv\Scripts\python.exe scripts\10_fill_excel.py
```

Creates a **new** `output\SmartMark_marks_<date>_<time>.xlsx` every run (an edited workbook is never overwritten):

- **Marks**: one row per student, Section A and B covers merged by roll number. Q1a-Q8d, question totals,
  each section = **best 3 of its 4 questions**, Final = A + B. Totals are formulas, so fixing a cell
  updates everything. **Yellow** = check this cell (hover for the comment: what was read and why);
  **Status** says `OK` or `CHECK n`. Missing covers and unreadable roll numbers get their own note / row.
- **Review**: every yellow cell with the photo of what was written, so checking is quick.
- **Covers**: every photo with its status.

## 13 — Teacher app (Milestone 7)

```bat
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.venv\Scripts\python.exe scripts\smartmark_app.py
```

A modern window (light / dark / system theme) with four steps in the sidebar:

1. **Scan photos**: choose the folder, press Scan; live progress bar, colour-coded log and counters
   (covers scanned, read cleanly, items to check, photos to retake).
2. **Check flagged**: one doubtful item at a time: the photo of what was written, what was read, a
   "how sure" chip and the reason. **Keep** / **Blank** / type + **Enter**; Up/Down to move; a list of all
   items with ticks (click to jump); "Show the whole cover" opens the page with what was read.
3. **All covers**: every cover with an OK / CHECK / RETAKE chip, filter buttons, and View for the whole page.
4. **Export Excel**: applies the answers, writes a new workbook in `output\`; Open workbook / Open folder.

Answers are saved as you go; every correction is logged in `reports\teacher_corrections.csv` for retraining.

**Live camera** (sidebar step 2): hold each cover under a camera; when the cover is found (green outline)
and held still, SmartMark takes the picture, reads it, shows OK / CHECK / RETAKE at once and updates
`output\SmartMark_live_<batch>.xlsx`. Space = take the picture manually; Undo last; New batch.
Photos are kept in `data\captures\<batch>\`.
- **Phone browser (no app needed)** - the default: SmartMark serves a small page on the Wi-Fi (port 8765+,
  random token in the address, a new one at every Start). The page opens the phone's own camera, uploads the
  full-resolution JPEG/PNG (max 40 MB) into `data\inbox\<batch>\` and shows the result on the phone. If the
  phone cannot open the page, allow the port in the Windows firewall (CMD as administrator):
  `netsh advfirewall firewall add rule name="SmartMark phone page" dir=in action=allow protocol=TCP localport=8765-8784`
- **Phone photos (watch a folder)** - best quality without Wi-Fi between phone and laptop: photos taken with the phone's own
  camera app sync to a laptop folder (OneDrive camera upload, Syncthing). SmartMark polls the folder every
  second and reads each *new* JPG/PNG once its size stops changing (so half-synced files are skipped);
  photos already in the folder when watching starts are ignored; HEIC photos get a "save JPEG" hint.
- **Use a phone camera**: Android app *IP Webcam* -> Start server -> type its address (e.g.
  `http://192.168.0.105:8080`). Live preview comes from `/video`; the picture that is read is the phone's
  full-resolution photo (`/photoaf.jpg`, focus first).
- **Resolution rule**: the cover's page must be at least 1475 px tall in the picture (a whole cover filling a
  1080p frame, phone held upright, is ~1500 px). Below 3000 px digits need 0.90 confidence (`LOWRES_THRESHOLD`, 0.95 before 2026-11-29)
  instead of `CONF_THRESHOLD`. On the 48 photos of the earlier cover design shrunk to 1500 px, about 1 in 4 values is flagged (about
  1 in 20 at full resolution) and none is wrong and unflagged. The 1475 px floor was set with the earlier red-ink
  reader and has not been retested. A cell is not called blank while it holds fainter writing beside a darker
  speck - it is flagged "faint writing - check" instead. Writing below the darkness cut-off (`INK_DARK`, e.g. light
  pencil) is read as blank.
  Real 1080p photos (6 captures of one test cover): 0 unflagged wrong marks, 21 cells flagged (45 with the
  red-ink reader). For real work use the phone's own camera (phone browser or watch a folder).
- **Photo quality matters**: take photos in good light and let the phone focus. Dull and blurred copies were last
  tested at full resolution with the red-ink reader (1-3 confident digit mistakes).
Needs a Python with Tkinter (the python.org installer's "tcl/tk" option).

## 13b — Class tests

Photos in `data\raw_ct\` (file name = scan id, e.g. `2501.jpg`). Labels in `annotations\SmartMark_CT_labels.xlsx`
(copy `SmartMark_CT_label_template.xlsx`; kept out of git): one row per photo - `scan`, `roll_no` (as written),
`mark_1`, `mark_2` (the tens and units box: a digit, `x` for a crossed-out digit, empty for an empty box),
`label_status`. Only `verified` rows are used.

```bat
.venv\Scripts\python.exe scripts\09b_read_ct.py --selftest
.venv\Scripts\python.exe scripts\09b_read_ct.py                 (or a folder of CT photos)
.venv\Scripts\python.exe scripts\10b_ct_excel.py
```

- `06_extract_digits.py` adds every verified CT roll box and mark box to the training digits (always training;
  test on a separate photo set), so step 10 trains one model for both covers.
- `09b` writes `reports\ct_sheets.csv`, `ct_cells.csv`, `ct_evaluation.txt` (against the labels) and
  `data\preview\ct\`. Rules: low confidence, mark above 20, empty mark boxes, two digits in one box or only the tens
  box filled -> flagged; a crossed-out digit is read as empty.
- `10b` writes `output\SmartMark_CT_<date>_<time>.xlsx`: one row per cover (Roll No., Mark), Review and Covers sheets.
- The app's "Term final / Class test" switch picks 09 + 10 or 09b + 10b; each keeps its own reports and answers.

## 14 — SmartMark.exe for teachers (Milestone 7)

```bat
build_exe.bat
```

Builds `dist\SmartMark\` (about 250 MB): `SmartMark.exe`, the template, the model and
`How to use SmartMark.txt` (from `docs\TEACHER_GUIDE.md`). Zip that folder and give it to teachers:
no Python or internet needed. Scans, reports and workbooks are saved inside that folder.

## Next milestone

M8 (rest) - pilot with teachers on new scripts: time saved, errors left after review, retrain with covers from 10-20 new writers.

Also open from step 10b: touching pairs still give about 12% silent errors on outside handwriting.
