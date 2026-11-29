# SmartMark

**Read handwritten marks from exam answer-script covers and fill the marks spreadsheet automatically.**

SmartMark takes a photo of a SmartMark answer-script cover ([Set A](FrontSheet/SmartMark_Front_Sheet_Set_A.jpg),
[Set B](FrontSheet/SmartMark_Front_Sheet_Set_B.jpg)), finds the 7-digit roll number and the handwritten marks
in the 8 × 4 marks table, and writes them into an Excel workbook. Anything it is not sure about is flagged for
the teacher to confirm instead of being guessed. It runs fully offline on an ordinary Windows laptop.

---

## Features

- **Photo to Excel in about 1–2 seconds per cover**: section (A/B), roll number and all 32 mark cells.
- **Flags instead of guesses**: low-confidence digits, marks above 35, question totals above 35, writing in
  the wrong section, empty or unclear roll boxes, duplicate covers and writing too faint to read.
- **Crossed-out marks are read as empty**, and a clean correction written beside them is kept.
- **Teacher app** with a review screen: the photo of each doubtful value, what was read, how sure, and why.
  Keep, Blank or type the right value; progress is saved as you go.
- **Live capture**: take photos with a phone through its browser (no app needed), watch a synced photo
  folder, or use a webcam. The live workbook updates after every cover.
- **Excel output with live formulas**: one row per student (Section A and B covers joined by roll number),
  question totals, best 3 of 4 questions per section, final total, yellow cells and comments for anything
  still to check, plus a review sheet with the cropped photos.
- **Private by design**: no internet connection, no cloud service; photos and marks stay on the laptop.
- **Standalone `SmartMark.exe`** for teachers; no Python installation needed.

## How it works

```mermaid
flowchart LR
    A[Cover photo] --> B[Align to template<br/>SIFT + homography]
    B --> C[Snap grid and roll-box lines]
    C --> D[Isolate pen ink<br/>per cell]
    D --> E[Split into digits]
    E --> F[CNN digit reader<br/>0-9 + crossed-out]
    F --> G[Rule checks<br/>and confidence flags]
    G --> H[Excel workbook<br/>+ review sheet]
```

1. **Alignment**: SIFT features of the photo are matched to a template of the printed cover and a homography
   flattens the page onto a 300-dpi canvas. Printed lines are then located precisely, so every cell crop
   follows the real grid even on curved or tilted photos.
2. **Ink detection**: pen ink of any colour is separated from the paper by how dark it is inside each box.
   Fainter marks, such as print showing through from the back of the page, are ignored.
3. **Digit reading**: a small convolutional network (pre-trained on 280,000 EMNIST digits plus synthetic
   scribbles, fine-tuned on real handwritten mark digits) reads each digit or marks it as crossed out. It runs through
   OpenCV's DNN module from an ONNX file, so the app does not need PyTorch.
4. **Safety checks**: confidence threshold (0.85 by default, 0.90 for small photos such as a 1080p webcam), mark-range and section
   rules, and a check that no cell holding dark writing is ever reported as blank.

## Results

The cover design changed to the SmartMark Set A / Set B sheets in `FrontSheet/`. Real photos of filled-in
sheets are still to be collected, so for now:

| Measure | Result |
|---|---|
| Simulated phone photos of the new sheets (80 covers: 4 pen colours, tilted, 1600-4000 px page, blurred, dull, JPEG-70) | all aligned; section letter right on 80/80 |
| Mark cells right on those photos | 96.3 % (1,005 of 1,044); 1 wrong and not flagged |
| Roll numbers right | 73 of 80; the other 7 flagged |
| Earlier cover design, 48 real photos (6 held-out students never used for training) | 0 wrong values unflagged at the 0.85 threshold |

The simulated covers use public EMNIST handwriting pasted into the blank sheets, so they check the template
and alignment, not accuracy on real writers (milestone M8b).

## Getting started

### For teachers

1. Get the `SmartMark` folder (built with `build_exe.bat`, see below) and double-click `SmartMark.exe`.
2. Follow `How to use SmartMark.txt` inside the folder (the same text as [docs/TEACHER_GUIDE.md](docs/TEACHER_GUIDE.md)).

### For developers

Requirements: Windows 10/11, a standard Python 3.10–3.14 (not the free-threaded build) with Tkinter (python.org installer, "tcl/tk" option).

```bat
cd /d E:\path\to\SmartMark
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.venv\Scripts\python.exe scripts\smartmark_app.py
```

Build the teacher package (output: `dist\SmartMark\`, about 250 MB; zip the folder to share it):

```bat
build_exe.bat
```

## Using the app

| Step | What it does |
|---|---|
| **1 Scan a folder** | Reads every photo in a folder, with live progress and counts (read cleanly, to check, to retake). |
| **2 Live camera** | Capture covers one by one; each is read at once and added to the live workbook. |
| **3 Check flagged** | One doubtful value at a time: photo, reading, confidence and reason. Keep, Blank or type + Enter. |
| **4 All covers** | Every cover with an OK / CHECK / RETAKE status and a full-page view of what was read. |
| **5 Export Excel** | Applies your answers and writes a new workbook in `output\`. Earlier workbooks are never overwritten. |

Live camera sources:

| Source | Notes |
|---|---|
| **Phone browser** (recommended) | SmartMark shows an address; open it in the phone's browser and tap *Take photo*. Full-resolution photos, result shown on the phone. Phone and laptop on the same Wi-Fi (or the laptop on the phone's hotspot). |
| **Watch a folder** | Reads each new photo that appears in a folder, e.g. one synced from the phone by OneDrive or Syncthing. |
| **IP Webcam / webcam** | Live preview with automatic capture when the cover is held still. Lower resolution, so more values are flagged. |

Photo tips: lay the cover flat, photograph from straight above, fill most of the picture with the page, and
use good light. Any clearly visible pen colour works.

## Project structure

```
SmartMark/
├── scripts/
│   ├── smartmark_app.py       teacher app (CustomTkinter)
│   ├── sm_align.py            alignment, cell geometry, ink detection, digit segmentation
│   ├── sm_camera.py           webcam / phone page / folder-watch capture
│   ├── 01-03_*.py             dataset inventory, label import and validation
│   ├── 04-05_*.py             alignment and cropping + evaluation
│   ├── 06-08_*.py             digit dataset, public digits, model training
│   ├── 09_read_sheets.py      end-to-end reader (confidence threshold: CONF_THRESHOLD)
│   └── 10_fill_excel.py       marks workbook
├── FrontSheet/                blank Set A / Set B covers to print
├── templates/smartmark_cover_v1/  cover template and region map (scripts/build_template.py)
├── models/                    digit reader (ONNX + PyTorch weights)
├── annotations/               label workbook for your cover photos (Excel is the source of truth)
├── data/raw/                  your cover photos (kept out of git)
├── docs/                      teacher guide, development guide, photo issues
├── reports/                   evaluation reports
└── build_exe.bat              builds SmartMark.exe
```

The full pipeline (labelling, training, evaluation, every script and its outputs) is documented in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). Common photo problems are listed in
[docs/IMAGE_ISSUES.md](docs/IMAGE_ISSUES.md).

## Roadmap

- [x] M1 Dataset inspection, labelling workflow and cover template
- [x] M2 Alignment and cell cropping
- [x] M3 Digit dataset from real covers + public EMNIST digits
- [x] M4 Digit reader (CNN, ONNX)
- [x] M5 End-to-end reading with safety flags
- [x] M6 Excel marks workbook
- [x] M7 Teacher app, live capture and `SmartMark.exe`
- [x] M8a Touching digits and pen strike-outs, any pen colour, new SmartMark cover design
- [ ] M8b Collect 20–30 real filled-in SmartMark covers, label them, retrain and re-measure

## Limitations

- Built for one cover design (SmartMark Set A / Set B). A new design needs a new template (`scripts/build_template.py`).
- Pen colours other than red have had little testing on real covers; very pale writing may be missed.
- The digit reader has so far been trained and tested on a small number of writers.
- Low-resolution photos (below about 1,475 px page height) are refused and must be retaken.

## Author

**Indrajit** ([@Indrajit147](https://github.com/Indrajit147)), Department of Electrical and Computer Engineering,
Khulna University of Engineering & Technology (KUET).

This repository does not include a license yet.
