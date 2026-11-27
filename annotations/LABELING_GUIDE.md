# SmartMark labeling rules

Label only copies of original scans you are authorized to use. Keep images and labels private.

## The workbook

Copy the blank `SmartMark_label_template.xlsx` to `SmartMark_labels.xlsx` (kept out of git: it holds real roll numbers
and marks) and type **one row per student**: that student's Section A cover and Section B cover together.

## Fields

- `roll_no`: Transcribe the seven boxed digits. Keep as TEXT so leading zeros are preserved.
- `label_status`: `unlabeled`, `in_progress`, or `verified`. **Do not mark verified until every cell of both covers has been checked visually.**
- `scan_A` / `scan_B`: The photo file name of the Section A / Section B cover, without extension (`a2121`). Leave one blank if that cover is missing.
- `quality_A` / `quality_B`: `good`, `review`, or `unusable` for each photo. Quality is checked by a person, not inferred from file size.
- `q1_a` ... `q4_d`: marks from the Section A cover. `q5_a` ... `q8_d`: marks from the Section B cover.
  Section A may answer only Q1–Q4 and Section B only Q5–Q8; writing in the other rows is ignored, so don't label it.
  - Empty value = truly blank (do not enter 0 for blanks).
  - `0` = handwritten zero, which counts as attempted.
  - `1` ... `35` = transcribed numeric marks.
  - `?` = unreadable; flag for review, never guess.
  - Written with a leading zero (`05`, `01`)? Enter the number (`5`, `1`); the import script also normalises this.
  - Scratched out / scribbled over with no clean replacement = leave blank and write e.g. `Q8 crossed out` in `notes`.
    If a new number is written beside the crossed-out one, label the new number and note it.
- `notes`: **Name a question here (`Q8`, `Q8a`) only when it is crossed out** - training treats every question named
  in the notes as a crossed-out mark. Write other remarks without question numbers.

**Never alter raw marks to implement the highest-three rule.** Raw marks are labels; scoring is computed separately.

## Important

Run `scripts\02_import_xlsx_labels.py` after saving; it splits each row into one row per photo in `sheet_labels.csv`
(what the later scripts read). Don't edit the CSV by hand.

Have a second person verify at least a few rows independently if possible. Do not share student-identifying
screenshots publicly.

## Class Test covers

1. Copy `SmartMark_CT_label_template.xlsx` to `SmartMark_CT_labels.xlsx` (kept out of git).
2. One row per photo in `data\raw_ct\`: `scan` = file name without `.jpg` (e.g. `2501`),
   `roll_no` = the 7 digits **as written** on the cover (even if the student wrote it wrong).
3. `mark_1` = what is in the tens box, `mark_2` = what is in the units box: one digit, `x` if it is crossed out
   or scribbled, empty if the box is empty. "07" -> `0`, `7`.
4. Set `label_status` to `verified` once checked; leave doubtful rows `in_progress` (they are not trained on) and
   say why in `notes`.
