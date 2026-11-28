# SmartMark App Branding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restyle the SmartMark desktop app to the approved navy-sidebar brand, with a remembered light/dark toggle.

**Architecture:** All changes are in `scripts/smartmark_app.py`.
- The brand colours replace CustomTkinter's built-in "green" theme by editing `ctk.ThemeManager.theme` in code
  before any widget exists. There is no theme JSON file, so `build_exe.bat` needs no new data files.
- The sidebar and a few page details are rebuilt in place. The reading, Excel and camera logic is not touched.

**Tech Stack:** Python 3, CustomTkinter (already used), PyInstaller via `build_exe.bat`.

**Spec:** `docs/superpowers/specs/2026-11-28-app-branding-design.md`

## Global Constraints
- Navy `#1E2A47`, steel blue `#2F5F98`.
- Work-area background `#F4F6FA` (dark `#121A2B`); cards `#FFFFFF` (dark `#1A2438`).
- Sidebar: `#1E2A47` (dark `#0B1220`).
- Status colours: OK green, REVIEW amber, FAIL red. Keep the current names `OK`, `REVIEW`, `FAIL`, `CHIP`.
- The menu order is Scan, Check flagged, All covers, Export Excel, Live camera. The nav keys stay
  `scan`, `review`, `covers`, `export`, `camera`.
- No behaviour change to scanning, review answers, Excel export, the camera or the build.

## Review Focus
- **Switching dark ↔ light while on any page:** no widget may keep the wrong mode's colour. Tuple colours
  only, no single hex on a surface. The Task 1 selftest toggles both ways on every page.
- **First run with no `reports/app_theme.txt`:** the app opens in Light and creates the file on the first
  toggle. The selftest deletes the file first, then restores it.
- **Check flagged badge with 0 items:** the badge is hidden, not shown as "0". Covered in the Task 2 selftest.
- **Term final ↔ Class test switch:** the badge count follows the mode's items. `switch_mode` already calls
  `load_last` and `refresh_list`, and the badge updates in `refresh_list`.
- **The exe:** `ThemeManager` edits happen in code, so PyInstaller needs nothing new. Task 3 runs the
  built exe.

---

### Task 1: Brand theme and the remembered light/dark toggle

**Files:**
- Modify: `scripts/smartmark_app.py`
  - constants near line 163
  - sidebar appearance widgets at lines 229-231
  - `main()` at lines 1018-1021
  - a new `selftest()` and a `--selftest` flag in `main()`

**Interfaces:**
- Produces:
  - `BRAND` dict, a module constant mapping a name to a `(light, dark)` colour pair. Keys: `navy`, `steel`,
    `bg`, `card`, `side`, `side_text`, `muted`, `line`.
  - `apply_brand_theme() -> None`. It edits `ctk.ThemeManager.theme` and needs no widget.
  - `THEME_FILE = REPORT_DIR / "app_theme.txt"`.
  - `SmartMarkApp.set_dark(on: bool) -> None`. It calls `ctk.set_appearance_mode` and writes `THEME_FILE`.
  - `selftest() -> None`.

- [ ] **Step 1: Write the failing selftest** in `scripts/smartmark_app.py`:
```python
def selftest() -> None:
    """Brand theme applied; every page renders in light and dark; the choice is remembered."""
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
    finally:
        app.destroy()
        THEME_FILE.write_text(saved, encoding="utf-8") if saved is not None else THEME_FILE.unlink(missing_ok=True)
    print("selftest ok")
```
  In `main()`, run `selftest()` instead of the app when `"--selftest" in sys.argv`, and add `import sys`.

- [ ] **Step 2: Run it and check that it fails**
  Run: `.venv\Scripts\python.exe scripts\smartmark_app.py --selftest`
  Expected: `NameError: name 'apply_brand_theme' is not defined`

- [ ] **Step 3: Implement**
  - `apply_brand_theme()` loads the "blue" theme (`ctk.set_default_color_theme("blue")`), then overwrites
    these entries with `[light, dark]` lists:
    - `CTk`, `CTkToplevel`: fg_color = bg.
    - `CTkFrame`: fg_color = card, top_fg_color = bg.
    - `CTkButton`: fg_color `["#2F5F98", "#3B7BD4"]`, hover_color `["#264F80", "#2F68B8"]`.
    - `CTkSegmentedButton`: selected_color = the steel pair.
    - `CTkProgressBar`: progress_color = the steel pair.
    - `CTkSwitch`: progress_color = the steel pair.
    - `CTkEntry`: border_color `["#C9D3E6", "#2A3A5E"]`.
    - `CTkScrollableFrame`: label_fg_color = card.
  - Replace the "Appearance" label and option menu (lines 229-231) with a row at the bottom of the sidebar:
    `☀`, a `CTkSwitch` with no text whose command calls `self.set_dark(switch.get() == 1)`, then `☾`.
  - At startup, read `THEME_FILE`: "Dark" means dark and anything else means Light. Set the switch to match.
  - `main()` calls `apply_brand_theme()` instead of `set_default_color_theme("green")`. It calls
    `set_appearance_mode` with the saved mode instead of "System".

- [ ] **Step 4: Run it and check that it passes**
  Run: `.venv\Scripts\python.exe scripts\smartmark_app.py --selftest`
  Expected: `selftest ok`

- [ ] **Step 5: Commit**
  `git add scripts/smartmark_app.py` then
  `git commit -m "App: SmartMark brand colours and a remembered light/dark toggle"`

### Task 2: Navy sidebar, menu badge and page polish

**Files:**
- Modify: `scripts/smartmark_app.py`
  - sidebar at lines 212-228
  - `show()` at lines 281-291
  - `stat_card` at lines 302-309
  - `_build_review` at lines 750-811
  - `refresh_list` at lines 814-833
  - every hard-coded `("gray35", "gray70")` and `("gray10", "gray90")` tuple

**Interfaces:**
- Consumes: `BRAND`, `apply_brand_theme`, `set_dark`, `selftest` from Task 1.
- Produces: `self.badge` (a CTkLabel on the Check flagged menu item), updated in `refresh_list`.

- [ ] **Step 1: Extend the selftest** by adding these lines after the loop:
```python
        app.items = []
        app.refresh_list()
        assert not app.badge.winfo_ismapped()
        app.items = [{"kind": "cell", "scan_id": "t1", "cell": "q1_a", "read": "8", "conf": "0.4",
                      "why": "low confidence", "images": [], "answer": None}]
        app.refresh_list()
        app.update()
        assert app.badge.cget("text") == "1" and app.badge.winfo_ismapped()
        assert app.nav["scan"].cget("fg_color") in (BRAND["steel"], list(BRAND["steel"]))  # active item filled
```
  The test must call `app.show("scan")` before the last assert.

- [ ] **Step 2: Run it and check that it fails**
  Run: `.venv\Scripts\python.exe scripts\smartmark_app.py --selftest`
  Expected: `AttributeError: ... has no attribute 'badge'`

- [ ] **Step 3: Implement**
  - **Sidebar**
    - `CTkFrame(fg_color=BRAND["side"])`, width 230.
    - A header row: a 30×30 "SM" label with a steel fill and white bold text, then "Smart" in white and "Mark"
      in `#6FA3E0`, as two labels side by side at size 24 bold.
    - "Assessment & Evaluation" in `BRAND["side_text"]`, size 12.
    - The segmented mode switch, recoloured: `fg_color`/`unselected_color` `("#2A3A5E", "#1A2438")`,
      `text_color` white.
  - **Menu buttons**
    - Labels: "Scan", "Check flagged", "All covers", "Export Excel", "Live camera". The numbers "1 … 5"
      are dropped.
    - text_color `("#C9D3E6", "#9FB0CC")`, hover `("#2A3A5E", "#1A2438")`.
    - In `show()`, the active item gets fg_color = the steel pair and white text, and the others get
      "transparent".
  - **Badge:** an amber label of size 12 bold with corner_radius 9, placed on the right inside the Check
    flagged button. `refresh_list` sets its text to the number of unanswered items. It is hidden with
    `place_forget` when that number is 0.
  - **stat_card:**
    - The card's fg_color is `BRAND["card"]`.
    - Add a 4 px-wide `CTkFrame` on the left in the status colour. The "covers scanned" card uses
      `BRAND["steel"]`.
    - The number keeps its colour.
  - **Check flagged:**
    - `self.why` becomes an amber strip: `CTkLabel` with fg_color `("#FDF3E1", "#3A2E12")`, text_color
      `("#8A5A00", "#E0A21B")`, corner_radius 6.
    - The "Blank" button's fg_color is `("#8A96AD", "#46526B")`.
    - In `refresh_list`, the selected item's fill is `("#E8EFF9", "#22304A")`.
  - **Grey tuples:** replace every `("gray35", "gray70")` with `BRAND["muted"]` = `("#6B7A99", "#7C8BA6")`.
    Replace every `("gray10", "gray90")` with `BRAND["navy_text"]` = `("#1E2A47", "#D7DEEA")`. Add
    `navy_text` to `BRAND`.

- [ ] **Step 4: Run it and check that it passes**, then look at it
  Run: `.venv\Scripts\python.exe scripts\smartmark_app.py --selftest` and expect `selftest ok`.
  Then run `.venv\Scripts\python.exe scripts\smartmark_app.py`. Toggle dark and light, open each page, and
  compare with the mockups in `.superpowers/brainstorm/*/content/navy-light-dark.html`.

- [ ] **Step 5: Commit**
  `git commit -am "App: navy sidebar, Check flagged badge, branded cards and review strip"`

### Task 3: Build the exe, update the teacher guide, final check

**Files:**
- Modify: `docs/TEACHER_GUIDE.md`. Add one line under "TERM FINAL OR CLASS TEST": "The sun/moon switch at
  the bottom left changes between light and dark; SmartMark remembers it."

- [ ] **Step 1:** Close any running SmartMark. Run `cmd /c "%CD%\build_exe.bat"` and expect `Done:  dist\SmartMark\SmartMark.exe`.
- [ ] **Step 2:** Start `dist\SmartMark\SmartMark.exe` and expect it to still be running after 8 s. Also run
  `.venv\Scripts\python.exe scripts\smartmark_app.py --selftest` and expect `selftest ok`.
- [ ] **Step 3: Commit**
  `git add docs/TEACHER_GUIDE.md docs/superpowers .gitignore` then
  `git commit -m "Teacher guide: light/dark switch; design + plan for the branded app"`
