# Changelog

All notable changes to Smage are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [0.10.3] — 2026-12-12

### Changed

- **Calculation** Compare is now the first type in the dropdown and the
  default for a new row.
- **Calculation** stays responsive with large files. Numeric fields commit
  when editing finishes (Enter, Tab or clicking away) instead of on every
  keystroke; scatter/histogram previews draw a sampled pool and evaluate the
  unsaved rows on that sample instead of reading whole columns; column lists
  are cached and a type switch rebuilds only its own row.
- **Calculation** Clip and Contrast fill their Min/Max from the **first
  file** of the row and mark the values as temporary. A new **Check min max**
  button on its own line asks for confirmation and then checks the range over
  every file of the row (large files can take a while).
- **Calculation** row columns (**Type**, **Files**, **New channel**,
  **Visible**) can be resized by dragging the grip between their headers. The
  **Parameters / New channel** boundary resizes the Parameters column itself
  (double-click restores auto-fill). The header and rows are
  width-synchronised and scroll together, so the columns stay aligned and the
  editors never overlap.
- Changing a plot's appearance (colour mode/parameter, palette, point size,
  histogram bins, display toggles, image-layer colour/alpha/Min-Max) no
  longer resets a zoomed or panned view. Only an axis/file/type or axis-range
  change re-fits it; this applies to Figure and to the previews that use the
  same renderer (Calculation, Illumination, Scale, Segmentation, Gating).

## [0.10.2] — 2026-12-12

### Added

- **Calculation** gains a **Compare** row type: an exact numeric comparison
  (`<`, `≤`, `=`, `≥`, `>`) of one channel against a value, producing a 0/1
  channel. Missing values count as 0; `=` uses exact equality.

## [0.10.1] — 2026-12-12

### Added

- **Calculation** gains a **Boolean** row type: AND, OR, NOT, XOR, NAND and
  NOR over 0/1 channels (non-zero counts as true, missing values as false).
  NOT takes one input, XOR exactly two, the others two or more; the output is
  a new 0/1 channel that downstream modules can use.
- Figure image channels: a per-channel **Alpha** column (0–1, default 1) sets
  each layer's opacity, and the Channels table columns can be dragged to a new
  width (the widths are kept while the module is open).
- **Random labels** palette for mask / label channels: colours are taken from
  a fixed 24-colour table by `value mod 24`, so neighbouring mask ids always
  get different colours and the same id keeps its colour across files and
  sessions. A **Transparent value** field hides one chosen value. Available in
  scatter plots (Figure, Region (table)), image layers (per-layer Palette and
  Transp columns) and Heatmap (discrete colour bar).
- **Append** module: add columns from an external CSV file to the internal
  table files, matched on a key column present on both sides. The left panel
  selects the internal files, the external CSVs and the two keys; the match
  table pairs files by name and shows the key overlap, and the right panel
  picks the columns to append and their new names. Running it writes one
  companion parquet per ticked file and exposes the new columns to every
  downstream module (Figure, Gating, Aggregation, Export, …). Files left
  unticked keep their earlier columns; a changed CSV, key or column list marks
  an output as out of date.

### Changed

- **Subsample** no longer reads file sizes and in-gate counts automatically
  when the page opens or a filter is picked. The Sampling table has a tick
  column and **Estimate / Pause / Continue / Cancel** buttons, so a large
  batch is only read when asked. Evaluated counts are saved with the module
  and reused when it is reopened until their inputs (gates, upstream modules,
  the file itself) change. The tick boxes control this preview only — every
  selected file is still sampled.
- **Append**: changing an **External Column** now updates the row's
  **New Column Name** to match the chosen column.

## [0.9.8] — 2026-12-08

### Fixed

- Copied branches no longer keep using the **source Gating module's** gates.
  A pasted Region (table) or Figure plot now re-attaches its preview filter
  and overlay layers to the copied Gating task, and a rebuilt gate tree is
  followed by gate name; references that no longer exist are dropped instead
  of silently reading another branch.
- **Gate2Col** rules follow the copied Gating task and are re-attached by gate
  name when a gate tree is rebuilt; the module is marked unsaved when this
  happens.
- **Subsample** gate filters are remapped when a branch is pasted and healed on
  open (the gate name is now stored with the filter), so sampling can no
  longer silently use an older Gating module's gates. The module is marked
  unsaved when a filter is re-attached.
- **Region Size** rewrites its `task|region` keys when a branch is pasted and
  re-attaches selections to the nearest upstream Region module on open, so a
  copied report measures the copied Regions rather than the source branch.
- The same applies to **Figure** plots (filter for every plot type, layers for
  overlay) and to **Region (table)** previews in both Scatter and Overlay
  modes.

## [0.9.7] — 2026-12-08

### Fixed

- The application no longer aborts with a native Windows error
  (`0x80010108`, `RPC_E_DISCONNECTED`) during long sessions. CPython's
  automatic cyclic garbage collection could run inside a Qt call — creating
  Figure scatter items, painting axes, loading Region stores or saving a
  project — and finalising PySide6 objects there aborted the process.
  Automatic cyclic GC is now disabled; it runs from an idle collector when
  no mouse button is held and no modal/popup window is open (checked every
  10 s, at most one collection per 30 s). Normal reference-counted objects
  are still freed immediately.
- Native crash stacks are now written next to the project's session log
  (`log/fault_<session>.log`) as well as `%APPDATA%\Smage\fault.log`, so a
  crash report copied from another computer includes the stack.

## [0.9.6] — 2026-12-06

### Added

- **Region (table)**: while drawing a polygon, **Space** adds an anchor at
  the cursor, in addition to a left click. Delete / Backspace still undo
  the last anchor. It works for **Region in**, **Region out**,
  **Add Sub-region** and the detection-gate **Polygon** tool, and Space
  never pans or drags the plot.

### Fixed

- Opening a module no longer leaves the toolbar's **Close** (or **Save**)
  button with the keyboard focus: pressing Space right after opening could
  close the module. The focus now stays on the tab bar when a module tab
  becomes current from the Workflow tab; deliberately focusing a toolbar
  button still lets Space activate it. This affected every module type.

## [0.9.5] — 2026-12-06

### Changed

- **Region (table)** stays responsive with hundreds of Regions: selecting a
  Sub-region (in the plot or the tree) no longer rebuilds the whole Region
  tree, and overlay items are updated in place — a selection only repaints
  the affected outline instead of rebuilding every Sub-region path.
- **Region (table)**: **Add New Region**, **Region in** / **Region out**,
  **Add Sample** and new Sub-regions insert or refresh only the affected
  tree rows; they no longer recompute the Convert status of every Region.
- Click hit-testing skips Sub-regions whose drawn path does not cover the
  click, so a click on empty space is fast with many Regions.

### Fixed

- **Region (table)**: the click that closes a polygon (clicking its first
  anchor) no longer selects and scrolls to the Region under the cursor; the
  drawing tool keeps the selection it started with.

## [0.9.4] — 2026-12-05

### Added

- **Region (table)**: **Region move** drags the selected Sub-region. Click
  the button (the plot cursor becomes a crosshair), drag as many times as
  needed, and click it again to stop. The drag is applied live in memory and
  nothing is saved until the module is saved, so it stays smooth in large
  projects.
- While a polygon is being drawn, **Delete** or **Backspace** removes the
  anchor added last (repeatably), for **Region in**, **Region out**,
  **Add Sub-region** and the detection-gate **Polygon** tool.

### Changed

- **Region (table)**: **Region in** / **Region out** combine polygons with
  the Sub-region exactly in data coordinates (shapely) instead of
  re-tracing a 512-cell mask, so an unchanged boundary keeps every vertex
  and no longer shifts slightly after an edit. A drawn polygon far from the
  Sub-region no longer coarsens or distorts it.
- Hidden Sub-regions (**Show** off) can no longer be moved or edited with
  Region in / Region out; show them first. The same applies when the parent
  Region or Sample is hidden for Region move.
- Gate ROIs and their handles step aside while a drawing or move drag owns
  the mouse, so anchors and drags are never swallowed by a gate.

### Fixed

- **Region (table)**: a hidden Sub-region no longer receives an invisible
  edit or move.

## [0.9.3] — 2026-12-04

### Fixed

- **Region (table)**: polygon anchors can be placed on top of a plotted
  point again. The preview scatter no longer consumes the click, which had
  blocked **Region in**, **Region out**, **Add Sub-region** and the
  detection-gate polygon tool wherever a cell happened to lie under the
  cursor.
- **Region (table)**: anchors can also be placed over a detection gate.
  Gate ROIs are made non-movable while a drawing tool is active, so their
  shape no longer swallows the click; they are restored when drawing ends.

## [0.9.2] — 2026-12-03

### Added

- **Region Size**: **Boolean regions** combine the selected Regions with
  **AND**, **OR** or **NOT** into new measurable entries. Each result is
  named by its expression (`A OR (B, C)`) and appears as its own row in the
  area table. A sample without one of the component Regions treats it as the
  empty set and reports the case in the log.
- **Region Size** computes **Coordinate area** for table Regions exactly on
  the stored polygons, including Boolean results (new dependency: shapely).
- **Region (table)**: **Plot type** switches the preview between **Scatter**
  and **Overlay**. Scatter colours the points by a channel with a chosen
  **Palette**; Overlay paints them by upstream **Gating** gates with colours
  and drag-to-reorder layers, exactly like a Figure overlay plot. Both types
  have a **Filter** and a fixed **Point size**.

### Changed

- **Region Size** is split into three parts (Regions, Boolean regions, Area
  setting with Calculate). Calculations run in the background, the table
  fills file by file with `…` for values still being computed, and the new
  **Cancel** button stops the run.
- The **Region Size** area table measures every row according to the current
  **Area** setting — event count or coordinate area — and includes the
  Boolean regions.
- **Region (table)** keeps its preview filter, layers, palette, plot type
  and point size when the data file changes, and saves them with the module.
- **Region (table)** Regions tree columns can be dragged to any width; they
  start at a 4 : 1 : 2 : 1 : 1 ratio.
- The point-size arrows in **Figure** and **Region (table)** change the size
  by one pixel instead of a factor of ten.
- The overlay-plot settings shared by **Figure** and **Region (table)** now
  live in one widget module; Figure's behaviour is unchanged.

## [0.9.1] — 2026-12-02

### Added

- **Calculation** rows of type **Add** take an optional **Constant**, added
  once to the weighted sum: `Σ weight × channel + constant`. It defaults to
  0 and may be negative (for example a background offset to subtract).

### Changed

- **Figure** image plots load their layers on a background worker: the
  module opens immediately, the picture appears once all of its channels are
  ready, and zooming or panning keeps the previous image on screen until the
  new view is read.
- Interactive image views no longer read a whole large file per channel: a
  view finer than the finest pyramid level upscales that level instead of
  reading raw pixels once it covers more than 4 MP. Exports and the Save
  batch still use the exact pixels.
- The per-page image cache keeps every crop the current view needs, so an
  image with many channels always finishes drawing instead of re-reading
  forever.

### Fixed

- **Figure** no longer stalls after opening a large image (for example when
  clicking the file dropdown): a load redraws the image once instead of
  after every channel, and an unchanged colour legend is not rebuilt (which
  had re-triggered the image refresh in a loop).
- **Figure** no longer reads a whole channel on the UI thread for the
  settings histogram when the channel cannot be sampled (segmentation or
  Region masks); the panel says the histogram is unavailable instead.
- **Calculation**: **Close** works without saving first. Its dialogs were
  parented to the context object instead of a widget, so the unsaved-changes
  prompt raised and was silently swallowed. The same bug in the Data Import
  Copy / Paste / Apply-to messages is fixed too.
- **Calculation**: opening a saved module no longer marks it as modified
  when the recomputed automatic range equals the saved one.

## [0.9.0] — 2026-12-01

### Added

- **Figure** has a module **Log** below the plot settings (right panel,
  five to one). It records batch-save progress, is saved with the module and
  survives closing and reopening it.
- **Figure** image plots have a right-click **Save batch…** action, shown
  when a single image plot is selected. It saves one full-image PDF per data
  file, applying the plot's channels, Min/Max, filter and display settings
  (axes, axis names, index ticks, title and font sizes). The window is
  non-modal and offers a sample picker, a 0.01–1 resolution (output pixels =
  image pixels × factor, aspect preserved), a filename suffix and an empty
  output folder, with Start / Pause / Continue / Close. It writes per-file
  progress to the Figure log and follows its module: it hides (and pauses)
  when the module closes and returns when the module reopens.
- Files that cannot use the plot's filter, or that lack one of its channels,
  are still saved; the log says what was skipped.

### Changed

- **Figure** image plots: **Origin** now uses the image's real width/height
  ratio (`W = H × width / height`, plus the side legend width) instead of
  the inverted ratio.
- **Region**: **Add New Region** no longer scans every module and file of
  the project for a free channel name (that check stays on Convert and
  Rename, and is cached). It inserts just the new row and defers the
  overlay redraw, so large projects respond immediately.

### Fixed

- **Figure** Save batch at low resolutions no longer splits the image with a
  blank middle: every band is area-resampled onto the exact output pixels.
- Save batch no longer leaves the export legend in a stray small window.
- Large batch saves stay responsive: the image is composed in horizontal
  bands while the event loop keeps running.

## [0.8.5] — 2026-12-01

### Fixed

- **Figure** image plots no longer stall before the colour picker opens:
  clicking a channel's colour swatch (or any other cell of the Channels
  table) used to read the whole channel column first to build its histogram.
  The histogram is now sampled in the background and drawn when ready, so the
  picker opens immediately; clicking another cell of the channel already
  shown does not read again, and **Auto set** is enabled once the
  distribution has arrived.
- **Figure** image plots no longer show a black grid when zoomed in past
  1:1. The deep-zoom raster grid is never finer than one image pixel and is
  aligned to whole-pixel bounds, so every cell holds a pixel instead of being
  left at the black 0. This also fixes the Gating subset image view.
- **Gating** Copy gate and Copy branch keep per-file gates: the per-file
  switch and every file's own shape are copied, and Paste gate / Paste
  branch attach them to the new gate ids.

### Changed

- The background channel sampler and the histogram drawing keep the cyclic
  GC out of Qt work, like the other pyqtgraph paths on Windows, and a Figure
  page stops its sampler when the page goes away without the Close button.

## [0.8.4] — 2026-12-01

### Added

- **Map** rows can be ticked in the new first column of the Match table;
  **Calculate** processes only the checked rows. Shift-click applies the
  state to a range, the box in the column header checks or clears every row,
  and the selection is saved with the module. An unchecked row keeps its
  existing output untouched.
- **Map** has a **Status** column: `Not calculated`, `Up to date`,
  `Outdated - regenerate` (the channels, names, keys or files changed after
  the output was made), `No To file` or `To file missing`. The statuses are
  computed in the background when the module opens and after matching,
  channel edits, key changes or Calculate, so hundreds of large files fill
  the column in row by row without freezing the window.

### Fixed

- **Map** channel drag ordering no longer loses the dragged channel's name
  and no longer stalls on modules with many To files: the table is rebuilt
  after the drop (Qt's internal-move cleanup removed a row of the old
  synchronous rebuild), and the To-column lookup is cached.

## [0.8.3] — 2026-12-01

### Added

- **Map** channels can be reordered by dragging a row in the **Channels to
  map** table. The new columns are written to the To files, and offered
  downstream, in that order.

### Changed

- **Map** keeps everything that is still valid when the Data files selection
  changes: a From file that stays selected keeps its pairing and key counts,
  and adding To files only adds dropdown options. Deselecting a To file now
  clears the pairings (and their counts) that pointed at it, so Calculate
  cannot keep writing to a file the module no longer includes.

## [0.8.2] — 2026-12-01

### Changed

- **Map** separates pairing from the key check. **Match** now only pairs the
  From and To files by name — nothing is read, so it stays fast for hundreds
  of files — and the new **Check key overlap** button reads both key columns
  of every matched pair to fill **From keys / To keys / From only / To only**
  without changing the pairing. Both run in the background, one file at a
  time; **Cancel** stops after the file being processed now, and picking a To
  file for one row clears that row's counts and reads them again in the
  background.

## [0.8.1] — 2026-12-01

### Changed

- **Map** matches files in the background, one file at a time. Clicking
  **Match** no longer freezes the window on hundreds of large files: each
  finished file fills its table row and adds a log line
  (`Matched 12/240 — cells_Mask → cells.tiff (12,345 keys, 12,300 shared)`),
  the status bar follows the progress, and a new **Cancel matching** button
  stops after the file being read. Picking a To file for one row re-reads
  only that row, also in the background.
- The **Match table is saved with the module**: the pairing and the key
  counts are stored, so reopening a project shows the same table without
  reading any source file. Rows without saved counts (an older project, or a
  row whose To file or key column changed) show `—` until Match — or a new To
  choice — fills them.
- The To-file dropdown fills its list only when it is first opened, so a
  module with hundreds of files no longer builds hundreds of items per row.

## [0.8.0] — 2026-11-30

### Changed

- **Feature Down** is renamed **Aggregation** (task type `aggregation`) and
  **Feature Up** is renamed **Map** (task type `map`) — in the workflow tree,
  the Add-module menu, module titles and dialogs, logs, documentation and the
  release package. The module icons are unchanged.
- Opening a project saved with the old module types upgrades it: the task
  type becomes the new one and the default module name is renamed
  (`Feature Down`, `Feature Up`, and duplicates such as `Feature Down 2`).
  A name you typed yourself is kept. Task ids (`feature-xxxxxxxx`) do not
  change, so `Module/` folders, saved outputs, Region channels, Subset
  filters and Gating stores stay valid. The upgrade is written to
  `project.json` immediately, so it survives closing without saving.
- **Map** pairs files by name in **either direction**: a feature table
  (`cells_Mask`) and its event file (`cells.tif`) match whether the table is
  the From or the To side, so channels can be mapped onto events and event
  channels into a feature table. Names pair at a separator boundary
  (`cells` matches `cells_Mask`, but not an unrelated `cells2`), and the
  closest name wins. The From/To help text no longer calls the files
  "aggregated" / "target", since either direction is valid.

## [0.7.7] — 2026-11-30

### Added

- **Subset** columns can be reordered by dragging a row in the **Columns**
  list. The order applies after **Save** and is used by every downstream
  module — channel dropdowns, figure axes and export column order all follow
  it. Columns created *below* the Subset (which its picker could not offer)
  keep their natural position after the arranged ones.

### Fixed

- **Gating** no longer closes on Windows while a gate is in its active subset
  view. Building the mask-filtered scatter — or saving the gate tree — could
  start a cyclic garbage collection in the middle of Qt object construction;
  finalising PySide6 objects there reached a disconnected Windows COM
  endpoint (`RPC_E_DISCONNECTED` / `0x80010108`) and the process aborted with
  no message. Cyclic collections are now deferred out of the gating
  render/file switch/save and out of the pooled plot rendering, so they run
  when Qt is not building an item.
- Marking a gate as **Per-file gate** (or using **Apply one file to all…**)
  no longer makes every gate visible until the next view change; the view
  keeps exactly the gates it showed before the action.
- Dense scatter plots create far fewer brush and sprite objects: colours are
  quantised to 256 levels, so a 50,000-point density plot no longer builds up
  to 50,000 brushes. Drawing is quicker and the GC has much less to do.

## [0.7.6] — 2026-11-29

### Fixed

- **Gating** shows count and percent for a gate drawn on a generated column
  — a converted **Region (table)** channel, a **Segmentation** mask, a
  **Gate2Col** column, a **Cluster** label, a **Data Clean** flag, a
  **Feature Up** column or a **Dimensionality Reduction** column. The
  statistics worker read only the columns stored in the data file and
  resolved Segmentation masks by itself, so a gate on any other generated
  column was drawn and filtered correctly but its count stayed blank — and
  every gate below it inherited the blank count. All generated columns the
  gates need are now resolved through the same path the plot uses and handed
  to the worker.
- Building or closing a window no longer leaves a queued callback pointing at
  a widget that was already destroyed: the workflow-tree scroll restore and
  the settings-panel scroll restore are bound to their window, so the call
  is dropped instead of raising from the event loop.

## [0.7.5] — 2026-11-29

### Fixed

- **Subset** no longer hides columns created *below* it. A Subset's saved
  column list can only contain columns its picker offered, so a Region
  (table) channel, Segmentation mask or other generated column — which did
  not exist at the Subset's position — is now exempt from that list. This
  made a converted Region disappear from downstream Figure and Gating
  modules while Region Size still listed it. A Subset placed below the
  generating module can still hide its column deliberately.
- **Region (table) Convert** stays responsive with many files. The name
  conflict check, polygon extraction and geometry signatures run in the
  conversion worker; each finished file updates only that Region's row
  instead of rebuilding the whole tree, and companion-parquet column lists
  and data row counts are cached by file stamp.

## [0.7.4] — 2026-11-29

### Fixed

- **Image index**: an imported image keeps its display pyramid after the
  project is copied to another disk or computer. Copies usually preserve the
  parquet bytes but not its modification time, and the index validation
  required an exact match, so every image plot showed “No image index —
  re-import if this is an image.” A stored index is now accepted when the
  file size, row count and channel names still match, and the new timestamp
  is written back into its manifest so later checks are exact. A genuinely
  rewritten file (size, rows or channels changed) is still invalidated.
  Rejected or unreadable indexes are recorded in the project log as
  `image_index.rejected` / `image_index.unreadable` for diagnosis.

## [0.7.3] — 2026-11-29

### Fixed

- **Region (table)**: converted columns stay visible in downstream Gating,
  Figure and other modules when the Region was drawn on a **Feature Down**
  output file. A feature output's path was built from its saved relative name
  while the Region module's own records are decoded from `project://` values
  with `Path.resolve` (which canonicalises case on Windows). When the saved
  spelling differed — for example a project created or synced on a
  case-sensitive file system — the two strings no longer matched: the column
  disappeared downstream although Region Size still listed the Region.
  Feature output paths are now canonicalised, and the Region / Region
  (table) adapters compare path keys so case (or short-name) differences
  cannot hide a column.

## [0.7.2] — 2026-11-29

### Fixed

- **Region (table)**: a collapsed Region row keeps its expand arrow. The tree
  builds a Region's Sample and Sub-region rows lazily, so a collapsed row had
  no children and `QTreeWidget` stopped drawing the expander — after
  collapsing every Region, or reopening a saved module with all rows
  collapsed, the tree could no longer be opened. A hidden placeholder child
  now keeps the arrow until the real rows are built on expand.

## [0.7.1] — 2026-11-28

### Added

- **Region (table)**: a new module that detects and manages regions in table
  data — areas of a two-column plane whose X/Y columns are chosen in the
  **Axes** panel (linear). Detection bins each file's events into a
  **W × H grid** over that file's own X/Y percentile range (default
  0.1 % – 99.9 %), with one extra ring of bins for events outside the range.
  A bin's value is the median of its events, or the median above a per-file
  signal cut-off (**Bin value**); Signal Expansion (count-weighted smoothing,
  Otsu / percentile / manual threshold, expansion, hole filling, minimum
  area) traces the bins into polygons. **Internal detection gates** limit
  where detection runs, and **Region in** / **Region out** polygons edit the
  tree. **Convert** writes each Region as a 0/1 column into a companion
  parquet and **Downstream visible** publishes it, so regions can be plotted,
  aggregated and exported like any other channel. **Plot settings** colour
  the scatter by a chosen channel with Min/Max, a sampled histogram, **Auto
  set** and **Reset**. The Detect panel has a **file selector** for running
  detection on a subset of the module's files.

- **Region (table)** stays responsive while it detects: the preview never
  draws more points than the plot limit and does not repaint during a run,
  and a collapsed Region builds its hidden rows only when expanded. The
  default **Tolerance** is now 0 bins; the **Bin threshold** hint explains
  that a larger percentile/value lets fewer bins pass.
- **Region (table)** detection has a **Bin value** choice: **Median (all
  events)** (default, for cell/object-level tables) or **Median above cut-off**
  (for dense pixel-level tables). The defaults now suit cell/object tables:
  bin threshold **Percentile 95 %**, **Expand 1** bin. A **Show** checkbox
  next to the grid size draws the detection grid (with its one-bin ring) on
  the plot; it is off by default.

- **Region Size** now measures Regions from **Region (table)** modules too.
  Its table is a long table with **Region | Sample | X | Y | Area size**
  columns (one row per Region × file, **NA** rows kept for files without a
  conversion) and names the X/Y axes each Region was drawn on. A new **Area
  setting** panel above **Calculate** chooses what a table Region's area
  means: **Coordinate area** (default; exact polygon area in the Region's X/Y
  plane) or **Events** (the converted 0/1 column's count). Image Regions keep
  the unchanged **Pixels** value. The results panel is now titled **Area**,
  and previously saved tables migrate to the row layout on open.

### Fixed

- **Region (table)** **Region in** / **Region out** now work like the image
  Region's: a drawn polygon is combined with the Sub-region's existing area
  (union for in, subtraction for out) and the boundary is re-traced, instead
  of appending another even-odd ring. Overlapping polygons no longer punch a
  hole in their overlap, an out polygon genuinely cuts, and an out that
  removes the whole Sub-region deletes it.
- **Region (table)**: clicking a Sub-region in the plot selects it without
  resetting the view; selecting a row of the file already shown no longer
  re-fits the scatter.
- **Region (table)** remembers the Region tree's expanded rows and **Show**
  ticks when the module is saved. Tree updates (add, delete, detect) no
  longer expand every row or re-show hidden Regions: rows keep the state
  they had, and only a newly detected Region opens.
- **Region (table)** preview: unchecking **Show** now removes a Region's
  overlay, and re-rendering the scatter no longer leaves the previous
  overlays on the plot (viewbox items are removed explicitly, because
  `PlotItem.clear()` does not touch them).
- **Region polygons** keep their corners: closed-contour simplification now
  anchors the ring at its four axis extremes before the Ramer–Douglas–Peucker
  pass. A filled rectangle used to collapse to the midpoints of its four
  sides, cutting every corner by half (or more) of the tolerance.

### Changed

- **Otsu threshold**: a flat or numerically flat distribution now returns the
  single value instead of failing, and auto thresholding keeps cells at that
  value instead of selecting nothing.

## [0.6.2] — 2026-11-27

### Fixed

- **Illumination Correction** keeps the pattern's absolute position at every
  zoom level. A reduced-resolution image is drawn from pyramid blocks, and
  the correction used to sample one pattern cell at the block centre: the
  pattern was aliased, changed with the zoom, and downstream Figure image
  plots — especially generated channels such as Unmix output — could apply
  it at a position taken from the visible crop instead of the image origin.
  The pattern is now measured from the image origin (taken from the file
  when a sampled or cropped read does not contain it) and averaged over the
  pixels each raster block covers. The corrected picture now keeps its
  brightness and pattern position when zooming or panning, and matches the
  full-resolution correction.

## [0.6.1] — 2026-11-27

### Added

- **Illumination Correction**: **Shift** (default 0, any decimal) adds a
  constant to the channel at the submodule's input — the pattern estimate,
  the Before preview and the correction all work on the shifted values — and
  subtracts it again in the data passed downstream. Raising a
  background-subtracted channel above zero keeps its negative background from
  being amplified by the correction while preserving its downstream level.
- **Illumination Correction**: **Pattern floor** (default 100) raises a
  pattern that contains negative values so its minimum equals the floor, so
  every cell — including background-subtracted near-zero areas — takes part
  in the correction instead of being left untouched or dividing by a
  negative value.
- **Illumination Correction**: **Paste illumination pattern** sets the
  pattern from a clipboard matrix (validated against the tile size), and
  **Copy pattern** writes it back as a tab-separated matrix with full
  precision. A pasted pattern is labelled in the module.

### Changed

- **Illumination Correction**: **Correction intensity** accepts negative
  values; a negative intensity inverts the correction (the factor is
  mirrored around 1).
- **Illumination Correction**: the Before/After histograms in **Plot
  settings** follow the Min/Max window, so the visible distribution matches
  the image levels.
- **Illumination Correction**: the preview keeps the uncorrected pixels of
  the current view, so **Update** and a re-recognized pattern re-apply the
  correction without reading the file again; zooming redraws only the plot
  that is being zoomed. Raw-pixel previews are binned to the screen
  resolution instead of one cell per pixel, which removes multi-second
  stalls on very large images.
- **Illumination Correction**: the preview histograms use a spread sample of
  each file instead of scanning it, so changing a parameter no longer starts
  a full-file read in the background.

## [0.5.6] — 2026-11-27

### Fixed

- **Illumination Correction**: the sampled pattern estimation could leave
  stripes in the mask, because the sample read only the first rows of each
  row group and covered part of a tile. The pattern is now estimated from a
  two-dimensional stratified sample: the estimator's blocks are sampled in
  both x and y, with a per-tile phase offset so no block is empty and a
  periodic pattern cannot alias. The sample is deterministic — the same file
  and settings reproduce the same pattern.

## [0.5.5] — 2026-11-27

### Added

- **Illumination Correction**: **Recognize Illumination Pattern** shows the
  file being processed, logs each file's time, and can be cancelled. The
  pattern is estimated from a spread pixel sample of each file instead of a
  full read, so large files finish in seconds and memory stays bounded.
- **Illumination Correction**: the Before/After histograms are read in the
  background from a sample of the channel, so opening the module or switching
  file, channel or parameters no longer blocks the window.

### Changed

- **Illumination Correction**: correction method and intensity are applied
  with an **Update** button instead of on every edit; the line below the
  button shows the method and intensity currently in use.
- **Illumination Correction**: the Before and After image previews share one
  display range, so a method change or a mild correction is visible instead
  of being normalized away.

### Fixed

- **Illumination Correction**: the After preview now applies the correction
  to generated **Unmix** channels; the raster had no x/y, so the illumination
  stage was skipped.

## [0.5.4] — 2026-11-26

### Changed

- **Illumination Correction**: **Correction parameters** are applied with an
  **Update** button instead of on every edit; the line below the button shows
  the method and intensity currently in use.

## [0.5.3] — 2026-11-26

### Added

- **Feature Down**: **Background ignore** now sits under **Data files** and
  has a **Select files…** button that limits the background counting to a
  subset of the selected files; the other files are still aggregated.
- **Feature Down**: the **Data files** table has a checkbox column, so
  **Calculate** only processes the checked files; the checkbox in the header
  checks or clears every file.
- **Illumination Correction**: the settings are split into **Tiles
  calculation** (tile size, grid and files) and **Correction parameters**
  (method and the new **Correction intensity**, 0–100 with 1 decimal,
  default 1). Duplicating a submodule keeps its recognized illumination
  pattern, and Plot settings show read-only **Before** and **After** signal
  histograms.

### Changed

- **Illumination Correction**: correction method and intensity edits update
  the preview immediately but reach downstream channels only when the module
  is saved.

### Fixed

- **Feature Down**: **Calculate** no longer freezes the window while counting
  background values for large files. The default value is resolved by the
  calculation's background worker instead of on the UI thread.

## [0.5.2] — 2026-11-26

### Fixed

- **Illumination Correction**: pattern recognition now accepts generated
  **Unmix** channels (read from their saved output) and reports a clear
  message when the tile size is larger than the image.

## [0.5.1] — 2026-11-26

### Added

- **Export**: **Image Export** lists each selected file with its **Highest
  dtype** and an **Est. size**, plus a **Know more about data type** reference
  with the dtype ranges, precision and third-party software support.
- **Export**: a **Data type** setting for image export with **Highest dtype of
  each file** (default) and **Highest dtype of all files**. The run log lists
  every channel as `source dtype → export dtype`.
- **Segmentation**: the **Expose** column header carries a checkbox that
  checks or clears every listed file at once (partially checked for a mixed
  selection).

### Changed

- **Export**: image export writes each channel in the resolved dtype instead
  of always float32; values are transferred unchanged (no rescaling or
  clipping).
- Module logs keep up to 10,000 lines instead of 400 (500 for Unmix and
  Segmentation, 2,000 for Region), so long runs stay readable.

### Fixed

- **Unmix** outputs created before 0.4.3 (which have no `dtype` field) are
  again listed by downstream modules. Their saved signature no longer has to
  match the newer signature that includes the output data type, so the
  channels reappear in Figure, Gating, Export and the other readers.
- **Batch Align** and **Data Clean** store their log in the module as lines
  are written, so the log is saved with the project and does not depend on
  pressing Save before closing.
- **Export** saves the project when a run finishes, so its log is persisted
  without a separate Save.

## [0.4.4] — 2026-11-25

### Changed

- **Unmix** is much faster on large image files. Modes that decide the output
  dtype from the results (`Keep type (float if negative)` on integer sources
  and `Adapt to results`) now scan the values without writing anything and
  then write the chosen dtype directly, instead of writing a full-size
  float64 temporary file and converting it. Chunks are read and written with
  Arrow rather than pandas, and the image pyramid is accumulated from the
  chunks being written instead of reading the new parquet back.
- **Unmix** shows progress in the status bar, logs each file's size, output
  dtype and elapsed time, and has a **Cancel** button that stops the run
  after the current chunk and deletes the partial output.

## [0.4.3] — 2026-11-25

### Added

- **Unmix** has a **Channel data type** setting: **Keep type (float if
  negative)** (default), **Keep data type**, and **Adapt to results**. It
  controls whether generated parquet channels keep the source dtype, switch
  to a fitting float when negatives are present, or use the smallest dtype
  that can store each file's results.

## [0.4.2] — 2026-11-24

### Changed

- **Unmix**: **Copy matrix to clipboard** now writes 17 significant digits,
  so a matrix copied and pasted into another Unmix module reproduces the
  float64 values exactly instead of being rounded to one decimal.

## [0.4.1] — 2026-11-24

### Added

- **Rename Project…** in the File menu renames an open project folder and
  updates its name. It is disabled while no project is open.

### Changed

- **Projects are now portable.** Paths inside `data/` and `Module/` are stored
  relative to the project (`project://…`), so copying the whole `.smage` folder
  to another folder or computer and opening it there works without repairing
  paths. Existing projects are migrated when opened; saved output signatures
  and Subsample choices stay stable.
- **Save Project As** now copies the complete project (`data/` and `Module/`)
  instead of only the data folder.
- **Unmix is now a pure generate module.** **Run unmix** writes a companion
  unmixed-column parquet for table files and the existing parquet + image
  pyramid for image files. Downstream modules read those generated outputs;
  there is no on-demand matrix computation. Without generated output no
  unmixed channels are exposed, so older projects need one **Run unmix**
  after upgrading. Removing outputs unlocks the upstream modules as before.
- **Segmentation** batches now keep their temporary files under
  `<project>/tmp/segmentation/` instead of the system temp folder. The folder
  is disposable and is cleaned when a run or the project ends.
- **Cellpose / StarDist** batches now use a bounded pipeline: only a couple of
  rasterized inputs are prepared ahead of the external process, and finished
  masks are written by a background writer. Temporary disk use no longer
  grows with the number of selected files, and the UI no longer blocks while
  each mask is saved.
- **Segmentation** has a **Cancel** button for Nuclear Expansion, Cellpose,
  StarDist and Mask Input. Completed masks are kept.
- **Mask Input** now reads and writes masks in the background instead of
  blocking the window.
- **Cluster** and **Batch Alignment** now exchange FlowSOM / PARC training
  matrices and results through `<project>/tmp/cluster/runs/` and
  `<project>/tmp/batch_align/runs/` instead of the system temp folder. Each
  run is removed when it finishes, fails or is cancelled; stale runs are
  cleaned when the project opens, and scratch data is removed when it closes.
- **Segmentation** writes mask Parquet in bounded chunks and uses `uint16`
  labels when they fit, reducing peak memory for large masks. The label
  pyramid skips the per-pixel mode operation when its finest block is 1×1.
- **Nuclear Expansion** computes Otsu from a streaming histogram and performs
  expansion in tiles with a halo, so large images no longer need a full
  float64 distance map plus two full index maps.
- **Figure** no longer clears the shared sampled-column pool when the Figure
  itself is saved; its plot settings cannot change data values.
- **Figure** now reads all requested generated Unmix channels from one
  companion parquet in a single grouped read instead of opening that file
  once per channel.
- The sampled-column pool now records build, hit, miss, failure and eviction
  events in the session log, making large-file performance diagnosable.
- **Figure** pool sampling now follows each plot's own point limit: 20x the
  drawn points, capped at 300k. N×N cards therefore sample far fewer rows
  than full-size scatters, and the pool tier is part of the column-cache key.
- **Figure** scatter, overlay and histogram renders now evaluate upstream map
  stages (including Compensation) on the pooled rows only. The sampled stage
  cache stays at plot size instead of retaining full-file compensation
  arrays. Gate statistics keep their independent 300k/full sampling path.
- **Scale** preview Min/Max autofill now uses the shared pooled sample before
  falling back to a full column read.

### Fixed

- **Figure** no longer leaves **Loading data…** on a scatter or histogram
  after its data has arrived. Temporary status titles now invalidate the
  display-options signature, so the final sample-name title is applied.
- **Unmix for image** now uses the same least-squares solution
  (`X · pinv(matrix)`) as table files instead of a direct projection
  (`X · matrixᵀ`), so the generated image channels match the virtual Unmix
  columns and no longer leak signal between signatures.
- **Unmix for image** now applies upstream map stages — Compensation, a
  previous Unmix, Illumination, Batch Align, Rename and Calculation — while
  reading each batch, matching the table-data pipeline. The saved output
  signature includes those stages, so changing an upstream module regenerates
  the image outputs instead of reusing a stale pyramid.

## [0.3.4] — 2026-11-23

### Added

- **Figure**: selecting several image plots now shows a multi-image
  **Channels** table with Show / Parameter / Color / Min / Max / Name,
  **Add channels…** / **Remove**, a channel histogram with **Auto set** /
  **Reset**, **Show legend**, an image **Y range**, and **Resolution** /
  **Origin** / **Square** controls. Channels are the union of the selected
  images; operations skip images that do not contain a channel.

### Changed

- **Unmix**: clicking **Unmix for image** after deselecting files that were
  already unmixed now asks for confirmation. Continuing deletes their saved
  parquet/pyramid outputs, removes those channels from downstream image plots
  and releases the module's upstream lock when no image output remains;
  cancelling leaves everything unchanged.

### Fixed

- **Figure**: switching a plot (including an **N×N** card) to a file that has
  no fully configured Scale no longer changes an axis from **From scale** to
  **Auto**. The chosen mode is kept; the data extent is used until a Scale is
  available again. Older plots saved as Auto with the internal fallback flag
  are treated as From scale again.
- **Figure image plots** now refresh a generated image pyramid when an
  upstream module rewrites the same output file (for example **Gate2Col**
  after a gate is renamed). The old in-memory index could no longer contain
  the renamed channel, so the image silently fell back to the first column
  (`x`) and appeared as a left-to-right gradient instead of a 0/1 mask.
  A requested channel that is missing from the pyramid is now reported as
  unavailable instead of drawing another column.

## [0.3.3] — 2026-11-21

### Added

- **Gating**: right-clicking the plot offers **Save plot as…**, using the same
  export as Figure: an editable PDF with vector axes and text (gates and
  labels are included), or a PNG/JPEG image.

### Changed

- The Workflow tree keeps its scroll position when a module is added, pasted
  or deleted instead of jumping back to the top.
- **Feature Down**, **Feature Up** and **Gate2Col** now run their Calculate /
  Convert work on a background thread and report progress through the status
  line and log. The window stays responsive while a large file is processed;
  closing the module still stops the run after the current file.
- Workflow **Copy/Paste** keeps the saved **Data files** selection and points
  it at the equivalent files of the new branch (matching the parquet filename,
  then the display name). Selections with no equivalent in the new branch are
  cleared. This covers Gating and Region stores and the preview file.
- **Gating**: switching files while no gate is selected (root) keeps the X/Y
  axes configured in Plot settings; a selected or active gate still uses its
  own axes.

### Fixed

- Scatter **point size** is now always a screen-pixel diameter. With
  **Fixed** checked it could previously be interpreted in data units, so a
  round point became an ellipse when the X and Y axes had different scales.
  Very large sizes saved by older projects fall back to the default.

## [0.3.2] — 2026-11-19

### Fixed

- **Extensions**: installing Cellpose/StarDist dependencies now upgrades pip
  in the target environment to at least 23.2 first. Older pip (for example
  the 22.3.1 bundled with Python 3.11 venvs) rejected the `typing_extensions`
  wheel and then failed to build it because the PyTorch index has no
  `flit_core`.

## [0.3.1] — 2026-11-19

### Added

- The spectral and multiplex image workflow guides now embed video
  walkthroughs for every step.
- README documents the optional Cellpose, StarDist, FlowSOM and PARC
  extensions with their versions, repositories and the Python 3.11 note.

### Fixed

- **Feature Up**: **Match** now pairs files by their visible names instead of
  the stored parquet filename. Imported files are stored as
  `data/<hash>.parquet`, so the old prefix test never matched; a message now
  appears when no automatic pairing is possible.
- **Feature Up**: **Save** now persists the settings and clears the unsaved
  changes flag (the button called a helper that was not registered on the
  context).
- **Feature Up** logs name the mapped output after the visible To file
  (`sample_mapped.parquet`) instead of the internal hash-based filename.

## [0.3.0] — 2026-11-18

### Added

- **Extensions**: the Python environment path field now shows example
  `python.exe` locations for conda environments and venvs.
- **Data Import** image resize offers linked **Width ratio** and **Height
  ratio** fields next to the pixel sizes. Ratios use two decimals
  (`0.01×`–`10.00×`) and stay in sync with the pixel values; pixels remain
  the stored and imported size.
- **Subsample** can sample inside one or more upstream gates. The new
  **Filter** setting lists only gates shared by every selected file; multiple
  gates are combined with OR. The table gains an **In gates** column, and
  percentages, Total allocation and manual count edits are based on the
  in-gate point count. Image coverage masks match the gate restriction.

### Changed

- **Scale**: the preview's **File** list now offers only the files chosen in
  **Data files**, so the preview always shows the module's changes. The first
  selected file opens automatically; deselecting the current file switches to
  the first remaining one, and clearing the selection returns the preview to
  an empty state with a **Select data files to start.** hint.
- **Gating**: a new module no longer draws the first available file. The plot
  stays empty with a **Select data files to start.** hint, and the gate tools
  and Col2Gate are disabled until files are chosen. Selecting files opens the
  first one with its first two channels as X and Y. The preview keeps the
  current file while it remains selected, and returns to the empty state if
  the selection is cleared.
- **Plots**: scatter, overlay and histogram views keep a 5 % border, so the
  active Min/Max sit at 5 % and 95 % of the visible axis instead of on the
  frame. This applies to every range mode and to the Gating, Calculation and
  other previews. Saved and displayed Min/Max are unchanged; image plots keep
  their exact pixel extent. Histogram count axes follow the same rule, so the
  bottom of the axis is slightly below zero.
- **Figure**: plot X/Y ranges now have **Manual**, **From scale** and **Auto**
  modes. From scale (the default) uses the nearest upstream Scale that sets
  both Min and Max, and falls back to Auto when no Scale does; Auto uses the
  drawn data extent and ignores Scale. Overlay plots now use Scale ranges
  too, and histogram count axes offer Manual/Auto. The Gating preview also
  defaults to From scale. X/Y ranges are remembered per channel (in Figure
  plots, Gating previews and Calculation previews), so switching channels
  restores each channel's mode and manual Min/Max; a channel seen for the
  first time starts From scale.
- **Data Import**: the image resize target limit is now 200 megapixels or the
  original pixel count, whichever is larger (previously 64 megapixels).
- **Subsample**: the **Sampling basis** label is now **Sampling method**.
- **Unmix**: the gate-tree action **Re-set as spectrum** is now **Set other
  gate as spectrum**.

### Fixed

- **Tooltips** inside transparent settings panels no longer fall back to the
  dark Windows tooltip. The containers' bare `background: transparent;` rules
  (Data Import's Parameter panel, Figure, Scale, Heatmap, Illumination,
  Region, Subsample, Unmix and Gating settings) are now scoped to the
  container with an object name, so they no longer override QToolTip's
  palette. Colour swatches with tooltips (the Gating **Gate color** button
  and Figure's **Colors differ** button) use the same scoped rule, so their
  tooltips stay light too. The light tooltip rule is kept in the shared
  `TOOLTIP_QSS` constant.
- **Figure multi-selection Manual ranges** are now entered in original units
  and converted through each channel's Scale transform. Previously a value
  such as 10000 was stored as a plot unit, which made arcsinh/log10 axes show
  `nan` (or an empty plot) when converted back.
- **Range mode tooltips** use a white background with dark text instead of the
  platform's dark tooltip palette.
- **Figure**: the image plot's **Channels** table now grows with the number of
  added channels instead of scrolling internally, so every channel stays
  visible; the settings panel scrolls instead.
- StarDist: model downloads now verify TLS with the Windows certificate store
  (`truststore`) or a CA bundle from `SMAGE_CA_BUNDLE`, instead of failing
  with `CERTIFICATE_VERIFY_FAILED` behind a corporate proxy. The StarDist
  extension also installs `certifi` and `truststore`.

## [0.2.0] — 2026-11-16

Second packaged release. Smage is now released under GPL-3.0 with the
approval of Amsterdam UMC, the Netherlands.

### Added

- **DISCLAIMER.md** at the repository root, plus a short statement in
  **Help ▸ About Smage** with a link to it: Smage is research software and
  not a medical device, must not be used for clinical decisions, comes
  without warranty, and the user is responsible for the analysis and its
  results. The document also states how AI-assisted development works and
  which human review, testing and accountability steps apply.
- **Region** (new map module): detects image regions and converts them to
  0/1 channels for downstream modules. It provides an internal detection-gate
  tree and **Signal Expansion** detection, a Region → Sample → Sub-region
  tree with per-item visibility, rename, delete and branch copy/paste, and
  per-Region fill/edge drawing styles.
  Converted Regions are ordinary channels in Figure, Heatmap, Gate2Col and
  Region Size. Internal detection gates support **boolean gates** (NOT /
  AND / OR) and **per-file geometry** (adjust a gate separately on each
  file, or copy one file's shape to all).
- **Region Size** (new module, replaces Area): calculates the pixel area of
  each selected Region in each selected image file as a file × Region table.
  Missing Samples are **NA**, empty Samples are **0**, and overlapping
  sub-regions are counted once. Rows and columns can be reordered and the
  table is copied with **Copy table**. A new module starts with no Regions
  selected; **Calculate** shows the table and **Save** stores it and locks
  the upstream modules. A log box under the table reports progress.
- **Calculation** (new map module): builds new channels from existing ones
  with an ordered list of calculation rows — **Clip**, real-value **Scale**
  (Log/Asinh), weighted **Add**, and a custom **Contrast** curve. A row may
  use a channel produced by a row above it, apply to a subset of the files,
  and be hidden from downstream modules while still feeding later rows. The
  module writes no data: saved rows become a map stage evaluated on demand,
  so every module below it sees the new channels; unsaved edits appear only
  in the live preview.
- Unmix: **Signature source** under Signatures can now be **From spectra**
  (unchanged) or **Manual input**. Manual input replaces the signature editor
  with **Paste matrix**, which accepts the TSV written by **Copy matrix** from
  another Unmix module, checks that the channels match the Spectrum
  Extraction selection, and shows the matrix as an editable table whose rows
  can be dragged into a new order. Columns start compact (20 characters for
  the Signature column, 5 for each value column) and every divider can be
  dragged to widen it. Both sources are saved with the module, so switching
  between them loses nothing. **Copy matrix** now writes one decimal.
- Unmix: the matrix heatmaps (**Signature matrix**, **Similarity matrix**) and
  the **Signature curves** / spectrum plots have a right-click **Save as…**
  menu. Heatmaps export as a PDF with vector cells and editable numbers and
  names, or as PNG/JPEG at three times the screen resolution; plots use the
  same editable-axes PDF / high-resolution image pair as Figure, and the
  signature legend above the curves is included.
- Heatmap: the colour legend now has a **Legend title**. It defaults to the
  Normalize mode (`Raw value`, `Row z-score`, `Column z-score`) and follows
  that setting until the title is edited; clearing the box hides it. The
  title is drawn rotated beside the color scale and is included in exports.
- Heatmap: right-click the heatmap and choose **Save as…** to write it as
  currently shown — a **PDF** with vector cells, grid, dendrograms, color
  scale and editable text, or a **PNG/JPEG** at three times the screen
  resolution.
- Feature Down: **Add batch** next to the rules table. It opens the shared
  multi-select dialog to pick several channels, then one dialog sets the
  Method, Range, Percentile and new-column name suffix for all of them.
  Names are `<channel>_<suffix>` with automatic `_1`, `_2` de-duplication.
- Feature Down: a new **Mode** aggregation rule returns the most frequent
  value in each class (after the range filter). Ties take the smallest
  value, so the result is deterministic. The rules panel explains Mode next
  to the existing Range note.
- Data Import: image files can be **resized while importing**. The Parameter
  panel gains an **Image resize** group with Width/Height (the height follows
  the width when **Keep aspect ratio** is on), and a **Smooth
  (anti-aliased)** / **Nearest neighbor** choice. The original TIFF is not
  changed; only the imported pixel table is smaller (or larger). Resizing
  replaces random sampling for images, which is now disabled for them.
- Segmentation (Nuclear Expansion): optional **Split touching nuclei**, which
  seeds each nucleus at its distance-map maximum and assigns pixels to the
  nearest seed, giving clumped nuclei separate labels. A **split minimum
  separation** setting controls how strong the split is (Auto by default).
- Scale **Min / Max** now act as the default axis range for downstream
  scatter and histogram plots (Figure, N×N cells, Gating, Area) while their
  axis is **Auto**. The nearest upstream Scale wins; a configured side is
  combined with the data extent on the other, and Overlay plots are excluded.
  Ranges saved in a plot always take precedence.
- Image plots show a live cursor readout on a row under the X axis name:
  pixel x/y and the value of every visible layer at that pixel. Values come
  from the raster already used to draw the plot (no disk reads, no extra
  full-image cache): exact pixels at deep zoom, block means when zoomed out.
  The readout hides while a gate is being drawn or dragged.
- Figure: right-click a plot and choose **Save as…** to write the plot as
  it is currently shown, zoom included. **PDF** keeps axes, tick labels,
  titles and the image colour legend as editable text and vector lines,
  while the plot area is embedded as a high-resolution bitmap; **PNG** and
  **JPEG** are written at three times the screen resolution. The right-click
  menu now opens from the plot itself, not only from the card margins.

### Fixed

- Gating: polygon gates drawn on a log or arcsinh axis now use a densely
  sampled outline in data space, so the mask matches the edges drawn on
  screen. Previously only the corner vertices were stored, and the straight
  data-space polygon selected a different set of points.
- Figure: an image plot filtered by a Region kept the filter only on normal
  image channels. Switching to an Unmix, Segmentation, Gate2Col, Feature Up,
  Dimension Reduction, Cluster or Data Clean channel rastered that channel
  from its own saved pyramid and never applied the filter mask, so the full
  image appeared. The shared image renderer now derives the mask coverage
  for those rasters too.
- Figure: applying a Region filter to an image is much faster. The filter
  worker no longer reads x/y for every pixel and tests each ring with ray
  casting; it rasterises the Region rings directly with Pillow. The UI
  thread also skips the x/y column load that was only used to validate a
  purely spatial Region filter, and the filter computation time is written
  to the project log (`image.filter`).
- Region: saving the Region tree now invalidates the cached copy, so
  downstream Region channel lists and Region Size options see the new names
  and conversions immediately instead of the previously loaded tree.
- Region detection: a detected component that touches the image border no
  longer loses its holes. contourpy clips such a mask into open polylines,
  which were all classified as `in` rings, so the even-odd fill showed the
  holes — the empty areas between cells — as Regions and left the real
  foreground unpainted. The mask is padded by one pixel before tracing, so
  the outer contour is closed and holes stay `out` rings.
- Region detection: every component is traced inside its own bounding box
  instead of re-tracing the whole image per component. A detection with
  2053 components spent 129–155 s in the contours stage; it now takes about
  one second.
- Gating: image gate subsets are rasterised at full pixel resolution, so
  block-mean pooling can no longer show pixels from inside a polygon in a
  NOT subset.
- Segmentation: the distance-map peaks used by **Split touching nuclei**
  are smoothed first, so the ridge along a touching neck is no longer
  detected as an extra nucleus.
- Image plots: LOD refreshes no longer re-apply unchanged axis labels,
  titles and tick styles. On an aspect-locked view that re-layout could
  change the range, schedule another refresh and loop forever (visible as
  high-frequency flicker and runaway CPU/memory use, followed by a crash
  elsewhere).
- Export: dragging a channel row onto another row no longer loses rows. The
  list reports the drop and the page reorders its own parameters, so Qt's
  internal move (which can remove the dragged row) is never used; the list
  is rebuilt from the reordered data. Heatmap's channel list gains the text
  fallback for the same drag-and-drop role loss.
- Ellipse gates drawn on a log or arcsinh axis now select exactly the shape
  that was drawn. The outline is stored in data units and used for the mask,
  instead of a data-space ellipse that appears as a skewed diamond.
- Gating / Unmix: reloading an ellipse gate (including the copy created by
  **Duplicate** on a spectrum) keeps a normal ellipse with its handles. The
  stored mask outline is no longer drawn as dozens of polygon anchors; it is
  used only to compute the selection.
- Figure: picking a new color for an Image channel now refreshes that
  channel's swatch in the settings table as well as the legend. Previously
  the swatch kept the old color until the panel was rebuilt.
- Figure / Calculation: Image plots now always label their axes **x** and
  **y** (pixel coordinates). The selected channel is only the colour layer
  and the cursor value, so it can no longer appear as an axis name and the
  left axis no longer shows "Count".
- Calculation: switching the preview from Scatter to Image now renders the
  calculated channel. Pipeline dependency resolution was treating the
  produced channel as a source column, so the image raster request asked
  the parquet file for a column that does not exist and gave up.

### Removed

- The **Area** module was removed; use **Region** + **Region Size** instead.

### Changed

- **Heatmap gate labels**: a gate (row) name no longer carries its module name
  when the name is unique. The module is added only when several upstream
  Gating modules contain a gate with the same name, so those rows stay
  distinguishable without cluttering every label.
- **Gating subset view**: double-clicking a **NOT / AND / OR** gate shows only
  the gates drawn inside it. The gates the boolean gate combines belong to the
  level above and are no longer drawn over the subset, where the outline
  marked points that the boolean gate excludes.
- Region sub-regions now use the `in`/`out` ring representation. Projects
  created with the earlier keyhole-polygon Region format are not migrated.
- Calculation, Region, Region Size and Heatmap: a new module starts with
  **no data files selected**; choose the files explicitly instead of the
  module defaulting to every imported file.
- **Add module**: **Region** now sits in the **Gate & select** group,
  directly after **Gating** (it is a spatial gate producer).
- **Region layout**: seven independent panels — Data files, Detection gates
  and Regions on the left; image and Detect Region in the middle; Image
  settings, Region setting and Log on the right. The columns default to
  2:2:1, the left stack to 1:1:3, the middle to 3:1 and the right to 3:1:1;
  every divider is draggable. **Region drawing** is renamed **Region
  setting**. The Regions tree gives **Region : Show** a default 4:1 width.
- **Region in/out tools**: Sub-regions are now stored as `in` (filled) and
  `out` (hole) rings and evaluated with even-odd fill, so a Region can be
  carved into holes or split into several pieces. The image toolbar now has
  **Gating tools** (rect / ellipse / polygon) and **Region tools**
  (**Region in** / **Region out**); the Cancel button is replaced by Esc,
  clicking the active tool again, or switching tools. Drawing a Region in
  inside an existing hole creates an island without deleting the out ring.
  Anchors are re-traced through a pixel mask after each edit.
- **Region detection threshold**: the **Auto threshold** checkbox is now a
  **Threshold mode** choice — **Auto (Otsu)**, **Percentile** (each file's
  own percentile; 30% leaves about 70% of that file's pixels above the
  cut-off) or **Manual** (one fixed value). Auto and Percentile are computed
  separately for every file, and the threshold actually used is written to
  the log for each file, both on the threshold stage line and on the
  per-file result line. A warning is logged when the foreground covers 80%
  or more of the image, which points at a threshold below the background
  noise or an over-large **Expand**.
- **Region detection**: Signal Expansion now emits `in/out` region parts
  instead of keyhole polygons; Detect Region's spin
  boxes and combos ignore the mouse wheel so a scroll cannot change a
  parameter.
- **Region detection log**: the progress bar under Detect Region is gone;
  per-file progress and results are written to a log panel that uses the
  user-visible file names, is saved with the module and appends across
  runs. Every detection stage logs its own timestamp and elapsed seconds
  (read, gate, smooth, threshold, binarize, expand, fill, filter, contours,
  total) for profiling.
- **Region tree**: clicking a Sample or Sub-region Show checkbox now switches
  the image to that file. Every sample switch explicitly removes the previous
  overlay items, so Regions no longer accumulate on the image when browsing
  Samples (PlotItem.clear() does not remove arbitrary QGraphicsItems).
  Clicking a filled Sub-region directly in the image selects it in the tree.
- **Region tree**: a **Sample** node can now be copied as a branch and
  pasted into another Region, copying all of its Sub-regions with new ids.
  Pasting checks whether that Region already has the Sample and refuses with
  a message instead of creating a duplicate.
- **Region channels**: every Region row now has **Convert as channel**,
  **Status** and **Downstream visible** columns. Converting writes a
  0/1 `[x, y, mask]` parquet plus an index pyramid for every file that has a
  Sample, and the channel becomes available to downstream modules only when
  the visibility box is ticked. Region names are checked against every
  channel name in the data files selected by all modules (rename and
  convert). This is the **only** downstream representation: Regions are no
  longer exposed as gates or filters, so Figure filter options, Gate2Col,
  Heatmap annotations and Figure overlay gates no longer list them. Region
  Size now lists converted + visible Region channels and reads their pixel
  counts from the mask.
- **Region tree**: **Rename** is now available in the context menu for
  Region and Sub-region nodes (Sample still cannot be renamed); the inline
  editor can still be opened by double-clicking the name.
- **Region image**: the right-click menu is removed — pyqtgraph's built-in
  View All / Mouse Mode / Export actions are no longer offered, since the
  Region page has no image context actions yet.
- **Region tree multi-selection**: **Shift** selects a range and **Ctrl**
  toggles individual rows, so several Sub-regions can be selected at once.
  All selected Sub-regions on the displayed file are highlighted together,
  and **Copy Branch** / **Delete** apply to the whole selection. A copied
  group pastes as several Sub-regions with new ids.
- **Sub-region selection**: selecting a Sub-region in the tree or clicking it
  in the image now only highlights its boundary and selects it in the tree.
  The anchor handles are no longer rebuilt on every selection, which made
  complex boundaries freeze the window. **Edit boundary…** in the Sub-region
  context menu shows the anchors; when the boundary has more than 100
  anchors, Smage first warns with the count and asks for confirmation,
  because displaying that many handles can freeze or crash the app.
- **Region setting**: the edge Width spin box ignores the mouse wheel, and
  widths below 3 px are no longer clamped to 3 px when the Region is
  selected.
- **Detect Region panel**: changing the method or a parameter keeps the
  panel's scroll position instead of pulling it to the bottom. Every signal
  option now has a short explanation underneath it, using the same hint
  style as the other modules.
- **Region fill holes**: a new **Max hole area** setting fills only holes up
  to a given pixel area (0 keeps the old behaviour of filling every enclosed
  hole), so large lumens between cells can stay open. Region polygons also
  keep enclosed holes as `out` rings instead of covering them with the
  outer contour, so blank lumens are no longer painted as Regions.
- **Region image settings** now match the image options of the Gating pane:
  file navigation, channel and levels, display toggles (axes, names,
  indices, sample name) and the three font sizes.
- Figure filters and image overlays, Gate2Col and Heatmap now accept Regions
  from upstream Region modules alongside Gating gates.
- Illumination Correction: zooming or panning a preview re-samples the
  image, so magnified views stay sharp instead of showing the initial
  low-resolution raster.
- Illumination Correction: a **Sync view →** / **Sync view ←** button
  below the previews copies the zoom and position of the preview under the
  pointer to the other one. The arrow shows the direction that will be used.
  It replaces the live view link, which could crash while wheel-zooming.
- Scale: an explanatory line at the top of the page states that the module
  only changes visualisation and gate display, never the stored data.
- Export: selecting files no longer preselects every channel automatically;
  the user chooses the channels with **Select channels…**.
- Locked modules: **Unlock** on a module that was not edited no longer
  reloads the page. The untouched draft is adopted as the real module, so
  large modules open immediately instead of being rebuilt.
- Unmix: moving a gate no longer freezes the window. The spectrum is
  recomputed on a worker thread, only the spectra that read the edited tree
  lose their cache, and image plots keep their zoom across re-renders. The
  channel values of the gate tree's file are cached (bounded to two column
  sets), so a gate edit only re-applies the mask instead of re-reading
  millions of rows.
- Unmix: **Samples to be unmixed** now uses the shared multi-select dialog
  (**Select files…**) instead of a checklist with All/None buttons.
- Segmentation: the method chooser now lists Nuclear Expansion, StarDist,
  Cellpose GPU, Cellpose CPU and Mask Input in that order, and Cellpose CPU
  explains under the chooser that it is much slower than the GPU variant.
- Workflow tree: the **Data Import** card no longer offers Copy, Copy
  branch, Delete or Delete branch — it is the fixed root of the workflow.
  **Paste** and **Paste branch** stay (they add a copied module or branch
  at the top level); Rename and Lock remain.
- Terminology: measurement columns are now called **channels** in the UI —
  Segmentation (Select Files), Feature Down (Feature channel / Source
  channel), Batch Alignment, Area, Gate2Col (Convert table, From gate, New
  channel name), Feature Up (Channels to map, Channel in From File),
  Dimension Reduction, Cluster, Heatmap and Export. Unmix uses **Positive
  spectrum / Negative spectrum** in the signature table and **Signature
  matrix / Signature curves** for its matrix tabs. Illumination Correction
  uses **Illumination pattern**, **Files for illumination pattern
  recognition** and **Recognize Illumination Pattern**.
- Segmentation: the calculation log is now a shared dark log box below the
  Calculate button, splitting the parameters panel into a 4:1 parameter/log
  layout.
- Segmentation: the log reports progress per file, is saved with the module,
  is restored when the module reopens, and a rerun appends to the history
  instead of clearing it.
- Segmentation: calculations no longer freeze the window. Nuclear Expansion
  runs on a worker thread, and Cellpose / StarDist rasterize their images on
  a worker thread before the external process starts; the Calculate button
  is disabled until the run finishes.

### Planned

- Code signing for the Windows executable and installer (provider to be selected).
- A dependency lock file so packaged builds are reproducible.
- `CITATION.cff` / Zenodo DOI for academic citation.

## [0.1.0] — 2026-11-09

First packaged (portable Windows) build.

### Added

- Layered application architecture (`core`, `data`, `widgets`, `modules`,
  `app`) with 21 analysis modules: import, gating, compensation, unmix,
  illumination correction, scale, batch align, rename, subsample, subset,
  segmentation, area, cluster, dimensionality reduction, data clean,
  feature down, feature up, gate2col, heatmap, figure and export.
- Workflow tree with module locking, copy/paste, and a project folder
  (`.smage`) holding data, settings and per-project logs.
- Gating: rectangle, ellipse, polygon, quadrant, split and range gates,
  boolean gates, per-file gate geometry, background editing, and gate
  statistics computed in the background.
- Feature Down: aggregation rules per class, percentile ranges, background
  value filtering, and a default group-key row for the feature variable.
- Figure and Heatmap modules with density/parameter colouring, overlays and
  image layers.
- Portable Windows build: PyInstaller onedir bundle, `--self-test` import
  check and `--run-tests` that runs the bundled regression suite in the
  frozen environment.
- Regression suite (225 cases) runnable with `--smoke/--fast/--full` tiers.

### Changed

- Scale is a **display-only** transform; gates are stored in real data
  coordinates and transformed only when drawn.
- Gate statistics use the plotted sample by default, with an explicit
  "Update statistics with full data" button.

### Fixed

- Gate counts and labels now refresh when a gate drag is released, including
  boolean gates that reference the moved gate.
- Gate editing no longer rebuilds the Unmix matrix on every lookup, which
  made label and statistic refreshes take seconds.
- Pool column reads are batched per file and Unmix stages are skipped for
  generated files.
