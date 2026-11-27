# Common image issues (Milestone 1)

Seen on the 48 photos of the earlier demo cover (24 students x Section A + Section B; those photos are no longer
in the repository). The same handling applies to the SmartMark cover.

| Issue | How it is handled |
|---|---|
| Different cameras and resolutions | Everything is warped onto one 300-dpi template canvas (2480x3508), so resolution no longer matters |
| Patterned cloth background - page edge cannot be found reliably | Alignment matches printed text/lines to the template (SIFT + MAGSAC homography), not the page edge |
| Other papers / a stack of sheets in the frame | Only features matching the printed cover are used; outliers are rejected |
| Perspective tilt and slight rotation | Homography removes it; printed grid lines are then re-found and cells snapped to them (max 15 px residual seen) |
| Shadows / uneven light hiding some printed lines | Missing lines are placed using the offset of the lines that were found; sheet flagged only if < 75% are found |
| Back-side print showing through the paper | Ink must be at least half as dark as the cell's darkest ink |
| Thin, faint strokes (low colour saturation after JPEG) | Darkness is measured against the paper around each stroke, in the weakest colour channel |
| Writing that overflows into the neighbouring cell | Ink that only pokes in from a cell edge (< 30% deep) is ignored |
| Digits touching or crossing grid lines | Cells are cropped 6 px inside the snapped lines; straight lines at the cell edge are removed |
| Leading zeros ("01", "05", "09") | Labels store the number (1, 5, 9); digit splitting expects the extra 0 |
| Crossed-out / scribbled marks, a dash instead of a number | Read by the "x" class as not attempted (empty); a clean number beside them is kept |
| Roll boxes left empty | Sheet flagged "review"; the teacher types the roll number |
| Header fields filled inconsistently | Not used - only the roll boxes, marks grid and A/B letter are read |
