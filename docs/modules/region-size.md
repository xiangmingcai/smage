# Region Size

Calculates the **area of every Region** in every selected file. It replaces the
old Area module and produces a report table only; it does not change the data
that flows downstream.

![Region Size](../assets/screenshots/region-size.png)

## Inputs

| Side | Contents |
|---|---|
| Left | Image and table files. |
| Middle | Three parts, 3 : 3 : 2 by default: **Regions** (top), **Boolean regions** (middle), and the **Area setting** with **Calculate** (bottom). |
| Right | The Region × Sample area table. |

Only Regions that were converted to a channel or companion column and ticked
**Downstream visible** are listed. An unconverted Region, or one whose
visibility is off, does not appear. Regions from several upstream modules can
be combined. If selected Regions share a name, the label is prefixed with the
module name (`Module/Region`).

A new Region Size module starts with **no files and no Regions selected**. Use
**Select files…** and **Select regions…** to choose them before pressing
**Calculate**.

The right-hand **Area** panel is split into the table (top) and a log
(bottom); drag the divider to change the 4:1 default. The log reports each
file while Calculate runs.

## Area setting

The **Area setting** panel above Calculate chooses what **Area size** means:

- **Image Regions** — **Pixels** only. The value is the number of pixels with
  mask value **1** in the Region's converted channel, so the calculation is
  unchanged from earlier versions.
- **Table Regions** — **Coordinate area** (default) or **Events**:
  - **Coordinate area** — the exact polygon area of the Region in its X/Y
    coordinate plane, in X-unit × Y-unit. The in-ring areas minus the
    out-ring (hole) areas are summed, so the value can be fractional.
  - **Events** — the number of events inside the Region, read from the 0/1
    column the Region (table) module wrote when it converted the Region.

The two table choices are enabled only while a table Region is selected. A
Region can be converted for some files only; a file that has no converted
record, or no Sample for that Region, shows **NA** (not 0).

Changing the setting discards an unsaved calculated table, because its numbers
were measured with the previous meaning; press **Calculate** again.

## Boolean regions

The **Boolean regions** part combines the selected Regions and measures the
result as one more entry in the table:

- **Add boolean region…** opens a dialog: choose the first Region, an
  operation (**AND**, **OR** or **NOT**) and the other Regions with the
  multi-select picker. Only Regions of the same type and the same X/Y axes
  are offered, so image and table Regions are never mixed.
- **AND** is the intersection (`first ∩ others`), **OR** the union
  (`first ∪ others`) and **NOT** the difference (`first − others`).
- The new Boolean Region appears in the list under its expression as the
  name, for example `A OR (B, C)`. Click it and press **Delete** to remove
  it. Adding or deleting one discards the pending table; press **Calculate**
  again. A definition that already exists is not added twice.

How a Boolean Region is measured:

- **Image Regions** — the converted 0/1 masks are combined and the result's
  pixel count is reported.
- **Table Regions, Events** — the converted 0/1 columns are combined and the
  number of events in the result is reported.
- **Table Regions, Coordinate area** — the Region polygons are combined
  geometrically (with a polygon-clipping engine) and the exact area of the
  result is reported.

A file where one of the components has no converted record treats that
component as the empty set, so AND gives 0, OR ignores it and NOT subtracts
nothing; every such case is written to the module log. If a component Region
is later removed from the **Regions** selection, the Boolean Region is flagged
in the list and skipped by Calculate (with a warning and a log line).

## Results

- Columns: **Region**, **Sample**, **X**, **Y**, **Area size**.
- One row per selected Region × selected file, then one row per Boolean
  Region × selected file (labelled with the Boolean Region's name).
- **X** and **Y** name the axes the Region was drawn on: image Regions show
  `x` / `y`; table Regions show the X/Y columns chosen in their module.
  A Boolean Region uses its components' axes.
- **Area size** is the pixel count for image Regions, and the chosen
  Events / Coordinate area value for table Regions. Boolean Regions follow
  the same rule for their components' type.
- A file **without** a converted record for a plain Region shows **NA**.
  This includes files on which the Region has no Sample. For a Boolean
  Region the same file treats the missing component as the empty set and
  shows **0** (logged).
- A Sample with **no sub-regions** was converted to an all-zero mask and
  shows **0** pixels / **0** events; its coordinate area is **0**.

Rows are sorted by Region selection order and then Sample name. Drag the row
handle to change the order; it is saved with the results.

**Copy table** copies the five columns in the current visual order, ready to
paste into Excel.

## Calculate, Save and locking

Press **Calculate** to run the measurement in the background. The table is
built at once with the current Regions and files; a file that has not been
read yet shows **…**, and its rows fill in as soon as that file finishes, so
a large batch can be followed file by file. **Cancel** (below Calculate)
stops the run after the file being read: the partial table is discarded, the
last saved table is shown again, and nothing is stored. The log below the
table reports each file and is kept with the module; another Calculate
appends to it instead of clearing it.

The calculated table is **pending**: it is shown in the window but not yet
stored. Press **Save** to write it with the module and lock the upstream
modules. Closing the page with an unsaved table asks for confirmation first.

The table updates on Calculate; changing the file or Region selection keeps
the previous table visible with a hint until Calculate is pressed again. A
Region Size module has no automatic result removal: delete the module, or
unlock the upstream modules for the session, to change inputs after saving.
