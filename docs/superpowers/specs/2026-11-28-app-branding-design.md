# SmartMark app branding — short design (approved 2026-11-28)

## Intent
The app works but looks plain. It is presented for approval today; if approved, teachers use it to
scan and check covers. It should look like a branded product that matches the printed SmartMark covers.

## Goals
- Navy sidebar look (mockup "A"), colours from the cover: navy `#1E2A47`, steel blue `#2F5F98`.
- Light and dark mode, switched by a sun/moon toggle at the bottom of the sidebar; remembered between runs.
- Every screen (Scan, Check flagged, All covers, Export Excel, Live camera, page viewer) in the same style.

## Non-goals / anti-goals
- No website, no rewrite into another toolkit.
- No change to reading, Excel, camera or exe build behaviour. A restyle that breaks a working flow is a failure.

## Approaches
- **Restyle the current CustomTkinter app in place (chosen).** It already supports (light, dark) colour pairs,
  so every screen keeps its code and only colours, fonts and the sidebar change. Doable today.
- Rewrite as a web UI (pywebview / browser): prettier ceiling, days of work, risks the working flows. Rejected.
- Rewrite in Qt: new dependency and a full rewrite. Rejected.

## Design
- Sidebar (always navy, darker in dark mode):
  - "SM" badge, then "Smart**Mark**" with Mark in light steel blue, and "Assessment & Evaluation" under it.
  - Term final / Class test segmented switch.
  - Menu: Scan, Check flagged + amber count badge, All covers, Export Excel, Live camera. The active item is
    filled steel blue.
  - The sun/moon switch at the bottom replaces the current Appearance option menu.
- Work area: light grey-blue background (`#F4F6FA`; dark `#121A2B`) with white cards (dark `#1A2438`).
- Result cards have a 4 px coloured left edge: green = clean, amber = to check, red = retake.
- Buttons: primary steel blue; Keep green; Blank grey; secondary outlined.
- Check flagged: shows "Item n of N", the roll / section / cell, the reason on an amber strip, and a progress bar
  under the item list.
- "SM" is a placeholder mark until a real logo exists.

## Left to the builder
Exact spacing, font sizes and the dark-mode tints, kept close to the mockups in `.superpowers/brainstorm/`.
