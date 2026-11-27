"""Build the alignment template + region map for the SmartMark Class Test cover.

The blank cover (FrontSheet\\SmartMark_Class_Test_Cover.png, rendered at 300 dpi from the PDF of the same name)
is scaled onto the A4 canvas and the roll-box and mark-box lines are measured.
To re-render the PNG from the PDF (one-time, needs: pip install pypdfium2):
    .venv\\Scripts\\python.exe -c "import pypdfium2 as p; p.PdfDocument('FrontSheet/SmartMark_Class_Test_Cover.pdf')[0]
        .render(scale=300/72).to_pil().convert('RGB').save('FrontSheet/SmartMark_Class_Test_Cover.png')"

Usage:  .venv\\Scripts\\python.exe scripts\\build_template_ct.py
Output: templates\\smartmark_ct_v1\\ template.png, kp_mask.png, regions.json, regions_preview.jpg
"""
from __future__ import annotations

import json

import cv2
import numpy as np

from build_template import H, SHEETS, W, band_lines
from sm_align import CT_TEMPLATE_DIR, line_masks

REF = SHEETS / "SmartMark_Class_Test_Cover.png"
# where people write outside the roll and mark boxes (course / subject / name, the answer area): no features there
HANDWRITING = [(230, 360, 1290, 800), (170, 870, 2310, 3350)]


def main() -> None:
    img = cv2.imread(str(REF))
    if img is None:
        raise SystemExit(f"Cannot open {REF}")
    gray = cv2.cvtColor(cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    h, v = line_masks(gray)
    roll_y = band_lines(h, True, 320, 560, 1450, 2330, 500)
    roll_x = band_lines(v, False, 1400, 2318, roll_y[0] + 5, roll_y[-1] - 5, 0.6 * (roll_y[-1] - roll_y[0]))
    mark_y = band_lines(h, True, 560, 830, 1950, 2330, 250)
    mark_x = band_lines(v, False, 1900, 2318, mark_y[0] + 5, mark_y[-1] - 5, 0.6 * (mark_y[-1] - mark_y[0]))
    if (len(roll_y), len(roll_x), len(mark_y), len(mark_x)) != (2, 8, 2, 3):
        raise SystemExit(f"Unexpected line count roll {len(roll_y)}x{len(roll_x)}, mark {len(mark_y)}x{len(mark_x)}")

    mask = np.full((H, W), 255, np.uint8)
    for x0, y0, x1, y1 in HANDWRITING:
        mask[y0:y1, x0:x1] = 0
    mask[roll_y[0] - 10:roll_y[1] + 10, roll_x[0] - 10:roll_x[-1] + 10] = 0
    mask[mark_y[0] - 10:mark_y[1] + 10, mark_x[0] - 10:mark_x[-1] + 10] = 0

    CT_TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    regions = {"form": "SmartMark Class Test cover", "canvas": [W, H], "dpi": 300, "reference": REF.stem,
               "lines": {"roll_y": roll_y, "roll_x": roll_x, "mark_y": mark_y, "mark_x": mark_x},
               # the blank cover has ~430 features (the term-final one ~6x more): real photos match 36-190 of them;
               # a wrong alignment is still caught by the printed-line check
               "min_inliers": 30}
    cv2.imwrite(str(CT_TEMPLATE_DIR / "template.png"), gray)
    cv2.imwrite(str(CT_TEMPLATE_DIR / "kp_mask.png"), mask)
    (CT_TEMPLATE_DIR / "regions.json").write_text(json.dumps(regions, indent=1), encoding="utf-8")

    vis = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    for k in range(7):
        cv2.rectangle(vis, (roll_x[k], roll_y[0]), (roll_x[k + 1], roll_y[1]), (255, 0, 0), 4)
    for k in range(2):
        cv2.rectangle(vis, (mark_x[k], mark_y[0]), (mark_x[k + 1], mark_y[1]), (0, 160, 0), 4)
    vis[mask == 0] = (vis[mask == 0] * 0.7 + np.array([0, 0, 80])).astype(np.uint8)
    cv2.imwrite(str(CT_TEMPLATE_DIR / "regions_preview.jpg"), cv2.resize(vis, (1000, 1414)),
                [cv2.IMWRITE_JPEG_QUALITY, 80])
    print(f"Template written to {CT_TEMPLATE_DIR} | roll x {roll_x} y {roll_y} | mark x {mark_x} y {mark_y}")


if __name__ == "__main__":
    main()
