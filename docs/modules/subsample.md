# Subsample

Keeps a fixed random number of events per file for everything downstream —
useful when a file has millions of events and only a sample is needed for
clustering, embedding or plotting. Sampling can be restricted to one or more
gate populations.

![Subsample](../assets/screenshots/subsample.png)

## Settings

| Setting | Description |
|---|---|
| Files | The files to sample. |
| Filter | Gates to sample inside. Only gates available for every selected file are listed; multiple gates are combined with OR. |
| Sampling method | Whether the target is per file or a total across files. |
| Count by | Whether the target is a number of points or a percentage of the in-gate points. |
| Points per file | Target number of events (or percentage). |
| Allocation | How the total is distributed across files (equal, proportional to in-gate size, …). |

## Counting files

Reading a file to count its points is slow, so the **Sampling** table starts
empty and only fills in when asked:

| Column | Meaning |
|---|---|
| (checkbox) | The files **Estimate** evaluates. All files start checked; the header checkbox checks or clears every row. |
| Original points | Rows the file has when it reaches this module. |
| In gates | Rows inside the selected gates (`—` without a filter). |
| Sampled points | Rows this module keeps. Editable once the file is estimated. |

The tick boxes and the **Estimate** / **Pause** / **Continue** / **Cancel**
buttons only control this preview. They never decide which files are
sampled: every file selected under **Data files** participates, whatever its
checkbox says.

- **Estimate** reads the checked files one by one and fills their rows. Files
  whose counts are already current are skipped, so it can be used to finish
  an interrupted pass.
- **Pause** stops after the file being evaluated finishes; **Continue**
  resumes the remaining files.
- **Cancel** stops and keeps everything already computed.
- The evaluated counts are saved with the module (`estimate.json` in its
  folder) and shown again when the module is reopened, so a batch does not
  have to be read twice.
- Changing the gate filter invalidates only the **In gates** value (the
  original count is kept); changing the sampling target or allocation never
  invalidates anything. A moved gate, a changed upstream module or a rewritten
  file invalidates the affected values on the next open.
- With a **Total** target the **Sampled points** column appears once every
  selected file has been estimated, because the total is split across all of
  them. A per-file target fills each row as soon as that file is estimated.

## Output

A row subset. Downstream modules see only the sampled rows; when sampling
inside a gate filter, rows outside the selected gates are hidden as well.
Unsampled rows are reported as *not evaluated* (NaN) where a full-length
column is required.

## Notes

- A gate filter is active once a **Sampling method** is chosen. It then
  contains the gate and all its ancestors, so a child gate keeps its parent's
  condition.
- The **In gates** column shows how many points each file has inside the
  selected gates. Percentages, the Total allocation and manual count edits all
  use this number, not the full file size.
- Gates edited after saving this module invalidate the sampling masks. Press
  **Estimate** to refresh the **In gates** counts, then save the module
  again.
- The sample is deterministic for a given file and target size, so re-running
  an analysis reproduces the same rows.
- Plotting and gate statistics operate on the sampled rows, which keeps
  interactive work fast.

## Related

[Subset](subset.md) · [Cluster](cluster.md) · [Dimensionality Reduction](dimred.md)
