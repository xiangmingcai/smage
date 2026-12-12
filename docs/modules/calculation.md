# Calculation

Builds **new channels** from existing ones with a list of ordered calculation
rows. It is a **map** module: the values are computed on demand for every
module below it and nothing is written to disk. The original data is never
modified.

A module can hold several rows, and a row may use the channel produced by a
row above it. This makes multi-step calculations possible (for example:
clip a channel, then scale it, then combine it with another channel).

Select the data files on the left before adding rows. A new Calculation
module starts with **no files selected**, so it never processes a file you
did not choose.

![Calculation](../assets/screenshots/calculation.png)

## Rows

| Column | Meaning |
|---|---|
| Type | Compare (the default for a new row), Clip, Scale, Add, Contrast or Boolean. |
| Files | The files this row applies to. Defaults to every file selected on the left; a subset is allowed. |
| Parameters | Channel inputs and the settings of the chosen type. |
| New channel | The name of the produced channel. Names are filled automatically as `channel_1`, `channel_2`, … and must not collide with an existing column or another row. |
| Downstream | When unticked, the row still feeds later rows in this module but its channel is hidden from downstream modules. |

Rows can be dragged by their handle. A row may reference only rows **above**
it; a move or deletion that would break a dependency is refused with an
explanation. Drag the grip between the **Type**, **Files**, **New channel**
or **Visible** headers to resize that column. The grip on the **Parameters /
New channel** boundary resizes **Parameters** itself; double-click it to
return Parameters to filling the panel. The header and the rows stay aligned,
and scroll together horizontally when the columns do not fit; Parameters is
never narrower than the editor needs.

When a row uses a channel produced by another row, its **Files** must be a
subset of that row's files. This guarantees the referenced channel exists in
every file the row touches.

## Calculation types

### Clip

Forces every value below **Min** onto Min and every value above **Max** onto
Max. The thresholds are first filled from the **first file's** data range, so
a new row starts as a no-op and opening the module never scans every file.
The status line marks those values as temporary. **Check min max** asks for
confirmation and then checks the range over all files of the row (large files
can take a while); **Cancel** keeps the first-file range. Edit a threshold to
clip; minimum must be below maximum and negative thresholds are allowed.

### Scale

Applies a real value transform (unlike the [Scale](scale.md) module, which
only changes how values are displayed):

- **Log** — `sign(x) · log10(|x|)`; zero stays zero, negatives stay negative.
- **Asinh** — `sign(x) · arcsinh(|x| / cofactor)`; cofactor defaults to 5.

### Add

A weighted sum of one or more channels plus an optional constant:
`Σ weight × channel + constant`. The weight is 1 by default, may be negative
or zero, and the same channel may appear more than once. Terms can be added
and removed (the delete button is disabled when only one term remains).

**Constant** is added once to the sum, defaults to 0, and may be negative —
for example a background offset that is subtracted from every value.

### Boolean

Combines 0/1 channels with a boolean operation and produces a new 0/1 channel.
**Any non-zero value counts as true**, and missing values (NaN) count as
**false**; the output is always `0` or `1`, so it can feed another Boolean row
or any downstream module.

| Operation | Inputs | Result |
|---|---|---|
| AND | 2 or more | 1 only when every input is true |
| OR | 2 or more | 1 when any input is true |
| NOT | exactly 1 | the input, inverted |
| XOR | exactly 2 | 1 when exactly one input is true |
| NAND | 2 or more | NOT(AND): 0 only when every input is true |
| NOR | 2 or more | NOT(OR): 1 only when no input is true |

Typical uses: combine 0/1 columns from [Gate2Col](gate2col.md) or
[Region (table)](region-table.md), exclude double-positive cells with NAND,
keep exactly one of two regions with XOR, or select double-negative cells with
NOR. Inputs may be file columns or channels produced by rows above. NOT and
XOR show exactly the inputs they use; AND/OR/NAND/NOR accept more.

### Compare

Tests one channel against a value and produces a 0/1 channel: `1` where the
comparison holds, `0` elsewhere. Choose the channel, the operation and the
value:

| Operation | Result |
|---|---|
| `<` | 1 where the channel is below the value |
| `≤` | 1 where the channel is at most the value |
| `=` | 1 where the channel equals the value exactly |
| `≥` | 1 where the channel is at least the value |
| `>` | 1 where the channel is above the value |

Missing values (NaN) fail every comparison and produce `0`. The equality test
is exact — there is no tolerance, so `=` suits discrete values such as mask
ids and label codes; for measurements use a range (`≥` / `<`). The output can
feed a [Boolean](#boolean) row or any downstream module. A new row starts as
Compare on the first common column, above 0; change the type in the row's
first column.

### Contrast

An adjustable transfer curve. Click the plot to add an anchor, drag an anchor
to move it, right-click an interior anchor to remove it, and use **Reset to
identity** to start over. The curve is interpolated with a cubic spline and is
not required to be monotonic, so inverted curves are possible.

The **input range** (Min/Max) is filled from the **first file's** range and
marked as temporary. Editing it switches to manual; **Auto** and
**Recompute** restore the automatic filling (still from the first file).
**Check min max** asks for confirmation and then checks the range over all
files of the row. Values outside the range are clamped to its ends; the output
uses the same units as the input.

## Preview

The right-hand panel shows the selected row's new channel as a scatter,
histogram or image plot. Preview settings (file, axes, color, ranges and
display toggles) work like the other plotting modules. Changing a row's
parameters updates the preview automatically, and image plots are available
only when the selected file is an image. Scatter and histogram previews draw
a fixed sample of the file (like the Figure plots), so a parameter change does
not read the whole file; numeric fields apply when you press Enter, Tab or
click elsewhere, not while you are still typing.

For an image preview, the axes are always the image's pixel coordinates
**x** and **y**. **Color channel** only chooses which channel is painted and
reported under the cursor; it never changes the axes.

The preview always reflects **unsaved** rows. Downstream modules only see the
rows after **Save**.

## Notes

- The channel lists of rows only include the variables shared by the files
  that row applies to.
- A row whose name conflicts with an existing column or another row is marked
  in red and cannot be saved until the name is changed.
- In an image plot zoomed far out, nonlinear rows (Clip, Contrast) are applied
  to the coarse image blocks for display; the stored values and statistics use
  the exact pixel data.

## Related

[Scale](scale.md) · [Rename](rename.md) · [Figure](figure.md) · [Gating](gating.md)
