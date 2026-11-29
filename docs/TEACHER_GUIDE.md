SmartMark - teacher guide
=========================

SmartMark reads the marks and roll number from photos of answer-script covers and fills an
Excel workbook for you. You only check the few values it is unsure about.

WHAT YOU NEED
- The SmartMark folder. Open it and double-click SmartMark.exe. No internet and no installation needed.
- Photos of the covers (JPG or PNG), all in one folder.

TERM FINAL OR CLASS TEST
- At the top left choose "Term final" or "Class test" before scanning. SmartMark remembers the choice.
- Term final: the SmartMark answer-script covers, Set A (questions 1-4) and Set B (questions 5-8).
  Marks written in the other set's rows (Q5-8 on Set A, Q1-4 on Set B) are ignored.
- Class test: the "SmartMark - Class Test" cover. Write the mark in the two Mark boxes, one digit per box,
  tens then units: 07, 15, 20. The highest class-test mark is 20; anything above is flagged.
  The workbook has one row per cover (Roll No., Mark), sorted by roll. Scan one class test per batch.
- A cover scanned in the wrong mode is refused with a note saying which mode to switch to.
- Each mode keeps its own last scan and its own answers, so switching does not lose anything.
- The sun/moon switch at the bottom left changes between light and dark; SmartMark remembers it.

TAKING THE PHOTOS
- Only the SmartMark covers are recognised.
- Lay the cover flat, take the photo from straight above, and fit the whole page in the picture.
- Avoid strong shadows or glare over the marks table and the roll-number boxes.
- Any pen colour works (red, black, blue, green) if it shows clearly; write inside the boxes. Any background is fine.

LIVE: PHONE BROWSER (easiest - no app to install)
- In SmartMark: "Live camera" -> "Phone browser (no app needed)" -> Start. SmartMark shows an address such as
  http://192.168.1.20:8765/Ab3xYz9/ and a QR code. Point the phone's camera at the QR code and open the link
  (or type the address in the phone's browser), then tap "Take photo".
- The phone's own camera opens (full quality). Take the photo, press OK: SmartMark reads it in a few seconds and
  the result (OK / CHECK / RETAKE, section, roll) appears on the phone. Then tap "Take photo" for the next cover.
- Phone and laptop must be on the same Wi-Fi. If the campus Wi-Fi blocks it, turn on the phone's hotspot and
  connect the laptop to it. The first time, Windows asks about the firewall: allow Python on private networks.
- The address changes every time you press Start, so only your phone can send photos.

LIVE: PHONE PHOTOS ARRIVE ON THEIR OWN (best quality)
- Take each photo with the phone's normal camera app (full quality). Let the photos sync to a folder on the
  laptop, for example:
  * OneDrive app on the phone -> Camera upload ON; on the laptop the photos appear in OneDrive\Pictures\Camera Roll.
  * Syncthing (free, works over Wi-Fi without internet): share the phone's Camera folder with a laptop folder.
- In SmartMark: "Live camera" -> "Phone photos (watch a folder)" -> choose that folder -> Start.
  Every NEW photo that arrives is read and added to the live workbook (photos already there are ignored).
- Set the phone camera to save JPEG (not HEIC). Stop watching when the class is done.

LIVE CAMERA (instead of taking photos first)
- Best with a phone camera. On an Android phone install the free app "IP Webcam", open it, scroll down and tap
  "Start server". It shows an address such as http://192.168.0.105:8080. The phone and the laptop must be on
  the same Wi-Fi. In SmartMark: "Live camera" -> choose "Phone camera" -> type that address -> Start.
- Hold each cover flat under the phone, filling most of the picture. When the green frame appears and the cover
  is still, SmartMark takes the picture by itself, reads it and updates the live workbook
  (output\SmartMark_live_....xlsx). Then take the cover fully out of view for about 2 seconds and put the
  next one under the camera (a cover that never leaves the view is taken only once). Space = take the
  picture yourself.
- With the IP Webcam app (1080p photos) hold the phone upright and let the cover fill the whole picture.
  SmartMark then reads it, but a third to two thirds of the values go to "Check flagged". Photos from
  the phone's own camera (folder watch above) need far fewer checks. A laptop webcam is usually too small:
  SmartMark says "photo resolution too low" and asks for a retake - it never guesses from a blurry picture.
- USB webcam on a stand: the cover outline turns orange with "Cover too small" until the cover is big enough;
  nothing is taken until then. Centre the cover and move the "Webcam zoom" slider (or lower the camera) until
  the outline turns green. The zoom is remembered for next time. If the digits look blurry (the camera
  focuses on the big section letter), drag "Webcam focus" until they are sharp; "Auto" gives focus back to
  the camera.
- "Undo last" removes the last cover; "New batch" starts a new class.
- Selfie-stick Bluetooth remote: pair it with the laptop in Windows Settings > Bluetooth & devices. On the
  Live camera page each click takes the picture, like Space (works with a webcam and with the IP Webcam
  phone app; the SmartMark window must be the active window). The remote acts as a volume key, so the
  laptop volume may change with each click. With "Phone browser" pair the remote with the phone instead:
  it works as the shutter in the phone's camera, then tap the tick to send the photo.

STEP 1 - SCAN PHOTOS
- Click "Browse...", choose the folder with the photos, then click "Scan".
- About 1 second per photo. The cards show how many covers were read cleanly,
  how many items need a look, and which photos must be retaken.

STEP 2 - CHECK FLAGGED
- SmartMark shows each doubtful item: the photo of what was written, what it read, how sure it is, and why.
- The box already holds what SmartMark read. If it is right, press Save (or Enter). If not, type the right
  value and press Save. For a crossed-out or empty cell, clear the box and press Save.
- Roll number: type all 7 digits. Section: type A or B.
- Every Save goes into the results at once. Checked items stay in the list with a tick: click one to change it.
- When every item is checked, a green message appears with "Go to Export Excel".
- Up/Down arrows move between items; click any item in the list to jump to it.
- Your answers are saved as you go - you can close SmartMark and continue later.

STEP 3 - ALL COVERS (optional)
- Every cover with its status. Click a cover to open it: every box with its value as it is now
  (orange = still to check, green = checked by you). Click any box, type the right value, press Save.
- "Show the photo" (top right) swaps the boxes for the photo that was scanned, to compare with the real cover.
  "Open photo full size" opens it in Windows' photo viewer, where you can zoom in on any digit.

STEP 4 - EXPORT EXCEL
- Click "Export Excel workbook", then "Open workbook".
- One row per student (the Section A and Section B covers are joined by roll number).
- Each section counts the best 3 of its 4 questions; Final = Section A + Section B.
- Totals are formulas: if you change a mark in Excel, the totals update.
- Any cell still yellow was not checked yet - hover over it to see why it was flagged.
- Changed a value after exporting? Press "Update SmartMark_....xlsx" (on this page or in the cover window).
  It rewrites that workbook with the new values. Anything you typed into that file in Excel is replaced,
  so make changes in SmartMark. Close the workbook in Excel first.

IF SOMETHING GOES WRONG
- "Photo not recognised / retake": the whole cover was not visible or was too blurred. Take the photo again.
- "Roll boxes empty": the student did not fill the roll boxes. Type the roll number from the cover.
- "Section B cover missing": that student's other cover was not in the folder. Add the photo and scan again.
- "Export Excel workbook" always makes a new file in the "output" folder. Only "Update ..." rewrites one.
