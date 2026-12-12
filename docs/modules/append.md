# Append

Adds new columns to the internal table files from an **external CSV file**.
Rows are matched on a key column present in both the internal file and the
CSV, so per-sample annotations (areas, counts, group labels stored as numbers,
…) become ordinary channels below this module.

Append only works on **table** files; image files are not offered. The internal
data is never rewritten — the new columns are written to the module's own
folder and exposed downstream, exactly like the columns produced by
[Map](map.md) and [Gate2Col](gate2col.md).

## Layout

| Area | Contents |
|---|---|
| Left, top | The internal table files this module works on. |
| Left, middle | The external CSV files. **Add…** multi-selects, **Remove** drops the selected rows; the same file cannot be added twice. |
| Left, bottom | The two key columns, **Update**, **Match**, **Check Overlay** and **Cancel**. |
| Middle | One row per internal file: include tick box, internal file, external CSV, key counts and status. |
| Right, top | The columns to append (external column → new name) plus **Start Append**. |
| Right, bottom | The log, saved with the module and continued after reopening. |

The left part is split 3 : 3 : 1 (internal files / external files / keys).

## Choosing the key

Both sides need a key column:

- **Key in internal files** lists the columns shared by every selected
  internal file and follows the selection automatically.
- **Key in external file** is filled by **Update**, which reads only the
  **first** external file's header (in the background), and is also the source
  of the columns offered on the right.

Keys are compared in one of two modes, chosen automatically per file:

- **Numeric** when every key value on both sides parses as a number, so `1`
  matches `1.0`;
- **Text** otherwise, after trimming spaces, so identifiers such as `0012`
  keep their spelling.

When the external CSV repeats a key, the **first row** is used and the log
reports how many duplicates were found. Internal rows whose key has no
external row are appended as **empty** values; the log reports the count.

## Match and Check Overlay

- **Match** pairs each ticked internal file with an external CSV by name, in
  either direction and at a separator boundary (`cells` pairs with
  `cells_mask`), skipping unticked rows. One external file can feed only one
  internal file.
- **Check Overlay** reads both key columns of every matched pair and fills
  **Int keys / Ext keys / Int only / Ext only**. It is optional: Start Append
  does not require it. Missing values (the *Int only* column) are appended
  empty; values only in the CSV (*Ext only*) are simply unused.
- Picking an external file for a row by hand reads its key column in the
  background.

Both run one file at a time in the background; each finished row is updated
immediately. **Cancel** stops after the file being processed now and keeps the
finished rows.

## Columns to append

Add one row per external column. The **External Column** dropdown lists the
first external CSV's header **after Update**. **New Column Name** follows the
chosen external column and is replaced whenever the dropdown changes; it can
still be edited by hand afterwards (the next change overwrites it again). A
name that already exists on the selected internal files (including columns
produced by upstream modules) or that appears twice is marked and blocks
Start Append. Rows cannot be reordered by dragging.

## Start Append

**Start Append** asks for confirmation and processes only the ticked files:

1. Read the CSV, keeping only the key and the selected columns.
2. Match by key (first row wins on duplicates), leaving unmatched rows empty.
3. Write `Module/<append-id>/<file>_appended.parquet` with the new columns,
   row-aligned to the internal file.
4. Log the result for every file and update its status.

After a successful run the module stores its output and **locks the modules
above it**, like other modules that produce data.

Running again replaces the columns this module appended to the **ticked**
files; files that are left unticked keep their previous columns and show
**Appended**. Other Append modules are independent.

### Status column

| Status | Meaning |
|---|---|
| `Not appended` | No columns from this module for the file yet. |
| `Appended` | Columns from an earlier run are used downstream. |
| `Appended (out of date)` | The CSV, key, column mapping or source file changed; run Start Append again. |
| `Success` | Written by the latest run. |
| `Failed` | The latest run skipped this file; hover for the reason. |
| `External CSV missing` | The CSV is no longer at its stored path. |

## Requirements and limits

- External data must be **comma-separated CSV with a header row**. UTF-8
  (with or without BOM), GBK and Latin-1 are detected automatically; the log
  names the encoding that was used.
- Appended values must be **numeric**. Text such as `NA`, `N/A` or an empty
  cell is treated as a missing value; any other non-numeric value fails that
  file with a message naming the column and the count.
- External CSVs are referenced by their **absolute path** — they are not
  copied into the project, so keep them where they are. After moving the
  project to another computer, reselect the files there.
- Files without the key column, or without a selected column, are skipped and
  marked **Failed**; the other files continue.

## Related

[Map](map.md) · [Gate2Col](gate2col.md) · [Aggregation](aggregation.md) ·
[Figure](figure.md)
