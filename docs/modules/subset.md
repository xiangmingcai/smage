# Subset

Restricts which **files** and **columns** downstream modules can see. It does
not remove rows.

![Subset](../assets/screenshots/subset.png)

## Settings

| Setting | Description |
|---|---|
| Data files | The files that stay visible below this module. An empty selection keeps every file. |
| Columns | The columns that stay visible below this module. The list is the union of the kept files' columns. Drag a row to set the order every downstream picker uses; the order applies after Save. An empty selection keeps every column. |

## Output

A filtered view of the pipeline. Modules below only offer the kept files and
columns; generated outputs above remain untouched.

The **Columns** list is ordered: after Save, downstream modules list the
columns in exactly the order arranged here (channel dropdowns, figure axes,
export column order). A column created **below** this module cannot be in the
list, so it follows the arranged columns in its natural position.

Columns created **below** this module — for example a Region (table) channel,
a Segmentation mask or a Gate2Col column — are not hidden by the saved
column list, because the Subset's picker could not offer them. To hide such a
column, add a second Subset below the module that creates it and deselect it
there.

## Notes

- Use Subset to keep a branch of the workflow focused (for example only the
  markers a clustering step needs) without deleting data.
- The Subset module is a view, not a copy: no new Parquet file is written.

## Related

[Data Import](import.md) · [Rename](rename.md) · [Subsample](subsample.md)
