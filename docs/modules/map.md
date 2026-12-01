# Map

Maps columns between a **feature table** and the event-level files it was
built from — in either direction. A per-class value can be copied back onto
every event (gating, plots and export then see it), or an event-level channel
can be copied into a feature table.

![Map](../assets/screenshots/map.png)

## Settings

| Setting | Description |
|---|---|
| From Files | The files whose channels are mapped across. |
| To Files | The files that receive the mapped channels. |
| Key in From Files | The column that identifies a class in the From files. |
| Key in To Files | The column that matches that key in the To files. |
| Match | How keys are matched (exact value, renamed pairs, …). |
| Channels to map | The From channels that should be copied to the To files. Drag a row to change the order of the new columns. |

## Matching files

**Match** pairs each From file with a To file by their visible names. A name
pairs with another when one is the other plus a suffix at a separator — so
`cells` pairs with `cells_Mask` — **in either direction**. That means the same
rule works when the feature table is the From side (mapping values back to
events) and when it is the To side (mapping an event file's channels into a
feature table). The closest name wins, and a genuinely different sample
(`cells2`) is not paired with `cells`.

Matching is two separate steps:

- **Match** pairs each From file with a To file by name. Nothing is read from
  the files, so it is fast even for hundreds of them; it clears the key counts
  of the pairings it changes.
- **Check key overlap** reads both key columns of every matched pair and fills
  **From keys / To keys / From only / To only**. It never changes the pairing;
  files without a matched To file are skipped and listed in the log.

Both run in the background, one file at a time, and each finished file's row is
updated immediately with a log line (`Paired …` or
`Checked 12/240 — cells_Mask → cells.tiff (12,345 keys, 12,300 shared)`).
**Cancel** stops after the file being read now; finished rows are kept.
Picking a To file for one row by hand clears that row's counts and reads them
again in the background.

The pairing and the key counts are **saved with the module**: reopening the
project shows the same Match table without reading any source file. Rows whose
counts are missing — an older project, or a row changed after the counts were
made — show `—` until **Check key overlap** fills them. Every pairing can be
changed in the Match table, which also shows how many key values the two files
share.

Changing the **Data files** selections keeps everything that is still valid:
a From file that stays selected keeps its pairing and counts, and adding To
files only adds options to the dropdowns. Deselecting a To file clears the
pairings (and their counts) that pointed at it, so nothing is written to a
file that is no longer part of the module.

## Choosing rows and the status column

The first column of the Match table is a check box: **Calculate** processes
only the checked rows. Shift-click a check box to apply the same state to a
range of rows, and the box in the column header checks or clears every row.
The selection is saved with the module, and an unchecked row keeps its
existing output untouched.

The last column shows each row's output state:

| Status | Meaning |
|---|---|
| `Not calculated` | The row is matched but has no output yet. |
| `Up to date` | The saved output matches the current channels, names and keys. |
| `Outdated - regenerate` | These settings changed after the output was made; run Calculate again. |
| `No To file` / `To file missing` | The row has no To file, or that file is gone. |

The statuses are computed in the background when the module opens and after
matching, channel edits, key changes or Calculate — hundreds of large files
fill the column in row by row without freezing the window.

## Output

New columns on each **To** file: every event receives the value of its class.
The output is registered as a generated data file for downstream modules.

The **Channels to map** table can be reordered by dragging a row; the new
columns are written, and offered downstream, in that order.

## Notes

- Typical use: aggregate a marker per cluster with [Aggregation](aggregation.md),
  then map the cluster mean back to every cell for plotting or gating.
- Unmatched keys leave the new column empty; the module warns when this
  happens.

## Related

[Aggregation](aggregation.md) · [Gate2Col](gate2col.md) · [Figure](figure.md)
