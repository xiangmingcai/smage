# Release notes

The authoritative changelog lives in
[CHANGELOG.md](https://github.com/xiangmingcai/smage/blob/main/CHANGELOG.md).

## 0.10.3 — 2026-12-12

- **Calculation** stays responsive with large files: numeric fields apply when
  editing finishes (Enter, Tab or clicking away), scatter/histogram previews
  draw a sampled pool, and a type switch rebuilds only its own row. Compare is
  now the first type and the default for a new row.
- **Calculation** Clip and Contrast fill their Min/Max from the first file and
  mark them temporary; **Check min max** asks for confirmation and then checks
  every file of the row.
- **Calculation** row columns can be resized by dragging the header grips; the
  **Parameters / New channel** boundary resizes Parameters (double-click
  restores auto-fill), and header and rows stay aligned and scroll together.
- Plots keep their zoom and pan when only the appearance changes — colour
  mode/parameter, palette, point size, histogram bins, display toggles or
  image-layer settings — in Figure and the shared previews (Calculation,
  Illumination, Scale, Segmentation, Gating). Only an axis, file, type or
  axis-range change re-fits the view.

See CHANGELOG.md for the complete list.

## 0.10.2 — 2026-12-12

- **Calculation** gains a **Compare** row type: an exact numeric comparison
  (`<`, `≤`, `=`, `≥`, `>`) of one channel against a value, producing a 0/1
  channel. Missing values count as 0, and the result can feed a Boolean row
  or any downstream module.

See CHANGELOG.md for the complete list.

## 0.10.1 — 2026-12-12

- New **Append** module: adds columns from an external CSV file to the
  internal table files, matched on a key column, and exposes them to every
  downstream module.
- **Calculation** gains a **Boolean** row type (AND, OR, NOT, XOR, NAND,
  NOR) over 0/1 channels; non-zero counts as true and missing values as
  false.
- **Random labels** palette for mask and label channels, with a **Transparent
  value** field, in Figure scatter plots, Region (table), image layers and
  Heatmap. Figure image channels also gain an **Alpha** column and draggable
  column widths.
- **Subsample** no longer reads file sizes and gate counts automatically.
  An **Estimate** pass fills the Sampling table (Pause / Continue / Cancel),
  every selected file is still sampled, and evaluated counts are saved with
  the module and reused on reopen.
- **Append** row names follow the chosen external column.

See CHANGELOG.md for the complete list.

## 0.9.8 — 2026-12-08

- Copied branches no longer keep using the **source Gating module's** gates.
  Region (table) and Figure preview filters/overlay layers follow the pasted
  Gating task, and a rebuilt gate tree is followed by gate name; unknown
  references are dropped rather than reading another branch.
- **Gate2Col** rules, **Subsample** gate filters and **Region Size**
  `task|region` selections are remapped when a branch is pasted and healed
  when the module is opened. Subsample and Gate2Col mark the module unsaved
  when a reference is re-attached.
- Region (table)'s **Filter** applies to Scatter as well as Overlay; Figure's
  **Filter** applies to every plot type. Both are covered.

See CHANGELOG.md for the complete list.

## 0.9.7 — 2026-12-08

- Fixed a native Windows crash (`0x80010108`, `RPC_E_DISCONNECTED`) in long
  sessions. Automatic cyclic garbage collection is now disabled and runs
  only from an idle collector (no mouse button held, no modal window), so it
  can no longer finalise Qt objects inside a Figure render, an axis paint, a
  Region load or a project save.
- Native crash stacks are also written to the project's
  `log/fault_<session>.log`, so they travel with a project's logs.

See CHANGELOG.md for the complete list.

## 0.9.6 — 2026-12-06

- **Region (table)**: **Space** adds a polygon anchor at the cursor while
  drawing (Region in / out, Add Sub-region and the detection-gate Polygon
  tool). It never pans or drags the plot; Delete / Backspace still undo.
- Opening a module no longer puts the keyboard focus on the toolbar's
  **Close** (or **Save**) button, so pressing Space right after opening
  cannot close the module. Deliberately focusing those buttons still works
  as before.

See CHANGELOG.md for the complete list.

## 0.9.5 — 2026-12-06

- **Region (table)** stays responsive with hundreds of Regions: selecting a
  Sub-region no longer rebuilds the whole Region tree, and overlays are
  updated in place (a selection only repaints the affected outline).
- Adding a Region, editing with Region in / out, adding a Sample or a new
  Sub-region updates only the affected tree rows.
- Click hit-testing skips Sub-regions whose drawn path does not cover the
  click.
- The click that closes a polygon no longer selects the Region underneath
  it; the drawing tool keeps its selection.

See CHANGELOG.md for the complete list.

## 0.9.4 — 2026-12-05

- **Region (table)** has a **Region move** tool: drag the selected
  Sub-region (the cursor becomes a crosshair), repeat, and click again to
  stop. Moves are kept in memory; the module is written only when you save.
- While drawing a polygon, **Delete** / **Backspace** undo the last anchor;
  press repeatedly to remove several. Works for Region in / out,
  Add Sub-region and the detection-gate Polygon tool.
- Region in / out now combine polygons with the Sub-region exactly (shapely),
  so an unchanged boundary no longer shifts after an edit and a far-away
  polygon never distorts it.
- Hidden Sub-regions cannot be moved or edited until they are shown; gate
  ROIs and handles no longer intercept anchors or move drags.

See CHANGELOG.md for the complete list.

## 0.9.3 — 2026-12-04

- **Region (table)**: polygon anchors can be placed on a plotted point
  again — **Region in**, **Region out**, **Add Sub-region** and the
  detection-gate polygon tool no longer lose the click when a cell lies
  under the cursor.
- **Region (table)**: anchors can also be placed over a detection gate;
  gate ROIs are non-movable while drawing and restored afterwards.

See CHANGELOG.md for the complete list.

## 0.9.2 — 2026-12-03

- **Region Size**: **Boolean regions** combine selected Regions with
  **AND** / **OR** / **NOT**; each result is named by its expression and
  added to the area table. A sample missing a component treats it as the
  empty set and logs it.
- **Region Size** measures table coordinate area exactly on the polygons,
  Boolean results included (new dependency: shapely), and runs calculations
  in the background: the table fills file by file, and **Cancel** stops it.
- **Region (table)** preview has a **Plot type**: **Scatter** (channel
  colouring with a **Palette**) or **Overlay** (the same gate layers,
  colours and order as a Figure overlay plot). Both have a **Filter** and a
  fixed **Point size**; the settings survive file changes and are saved.
- The **Region (table)** Regions tree can be resized column by column; the
  columns start at 4 : 1 : 2 : 1 : 1.
- Point-size arrows in **Figure** and **Region (table)** step by one pixel.

See CHANGELOG.md for the complete list.

## 0.9.1 — 2026-12-02

- **Figure** image plots load in the background: the module opens at once,
  the picture appears when all of its channels are ready, and zooming or
  panning keeps the current image until the new view is read.
- Interactive image views no longer read a whole large file for a full-frame
  view; the finest pyramid level is upscaled once the view covers more than
  4 MP. Exports and Save batch keep the exact pixels.
- An image with many channels now finishes drawing (the cache keeps every
  crop the view needs), and the module no longer stalls after opening a
  large image — for example when clicking the file dropdown.
- The settings histogram for channels that cannot be sampled (segmentation
  or Region masks) no longer reads the whole channel on the UI thread.
- **Calculation**: **Add** rows take an optional **Constant**
  (`Σ weight × channel + constant`, default 0, may be negative).
- **Calculation** **Close** works without saving first; the unsaved-changes
  prompt was silently swallowed by a dialog-parent error (the same error in
  Data Import's Copy / Paste / Apply-to messages is fixed).
- Opening a saved **Calculation** module no longer marks it as modified.

See CHANGELOG.md for the complete list.

## 0.9.0 — 2026-12-01

- **Figure** image plots: right-click → **Save batch…** writes one
  full-image PDF per data file, applying the plot's channels, Min/Max,
  filter and display settings. Pick the samples, a resolution (0.01–1 of the
  original pixels, aspect preserved), a filename suffix and an empty folder;
  Start / Pause / Continue / Close, with per-file progress in the Figure log.
- **Figure** has a module **Log** below the plot settings; it is saved with
  the module and survives closing and reopening it.
- **Origin** now follows the image's real width/height ratio.
- **Region**: **Add New Region** is immediate in large projects (no
  project-wide channel-name scan; incremental tree update).
- Save batch at low resolutions no longer splits the image with a blank
  middle, and no longer leaves the export legend in a stray window.

See CHANGELOG.md for the complete list.

## 0.8.5 — 2026-12-01

- **Figure** image plots open the colour picker immediately: a channel's
  histogram is now sampled in the background instead of reading the whole
  column when a table cell is clicked. Clicking another cell of the same
  channel does not read again, and **Auto set** is enabled when the
  distribution is ready.
- Image plots no longer show a black grid when zoomed in past 1:1; the
  deep-zoom raster grid is never finer than one pixel (this also fixes the
  Gating subset image view).
- **Gating** Copy gate / Copy branch keep per-file gates, and Paste gate /
  Paste branch restore the per-file switch and every file's own shape.

See CHANGELOG.md for the complete list.

## 0.8.4 — 2026-12-01

- **Map**: the Match table has a check column; **Calculate** processes only
  the checked rows. Shift-click selects a range, the header box checks or
  clears every row, and the selection is saved with the module.
- **Map** has a **Status** column (`Not calculated`, `Up to date`,
  `Outdated - regenerate`, `No To file`, `To file missing`) computed in the
  background on open and after edits.
- Dragging a row in **Channels to map** no longer loses the channel name and
  no longer stalls on modules with many To files.

See CHANGELOG.md for the complete list.

## 0.8.3 — 2026-12-01

- **Map**: drag a row in the **Channels to map** table to change the order of
  the new columns; they are written to the To files and offered downstream in
  that order.
- Changing the Data files selection keeps what is still valid: a From file
  that stays selected keeps its pairing and key counts, and adding To files
  only adds dropdown options. Deselecting a To file clears the pairings (and
  counts) that pointed at it.

See CHANGELOG.md for the complete list.

## 0.8.2 — 2026-12-01

- **Map** separates the two steps: **Match** only pairs the From and To files
  by name (nothing is read, fast for hundreds of files), and **Check key
  overlap** reads both key columns of every matched pair to fill From keys /
  To keys / From only / To only without changing the pairing.
- Both run in the background, one file at a time, updating each row and the
  log as they go; **Cancel** stops after the current file. Choosing a To file
  for one row clears that row's counts and reads them again in the background.

See CHANGELOG.md for the complete list.

## 0.8.1 — 2026-12-01

- **Map** matches files in the background, one file at a time. Each finished
  file fills its table row and adds a log line, the status bar shows the
  progress, and **Cancel matching** stops after the file being read. A row
  whose To file is picked by hand re-reads only that row.
- The **Match table is saved with the module** (pairing and key counts), so
  reopening a project shows it without reading any source file. Rows without
  saved counts show `—` until Match fills them.
- The To-file dropdown fills its list only when it is first opened.

See CHANGELOG.md for the complete list.

## 0.8.0 — 2026-11-30

- **Feature Down** is renamed **Aggregation** and **Feature Up** is renamed
  **Map** (task types `aggregation` / `map`). Projects saved with the old
  types are upgraded when opened: the type and the default module name
  change, while your own names, task ids, module folders and saved outputs
  stay valid. The upgrade is written to `project.json` immediately.
- **Map** matches files in either direction: a feature table and its event
  file pair by name whether the table is the From or the To side, so
  channels can be mapped onto events and event channels into a feature
  table. Names pair at a separator (`cells` ↔ `cells_Mask`, not `cells2`),
  and the closest name wins.
- The Map From/To help text no longer calls the files "aggregated" or
  "target", since either direction is valid.

See CHANGELOG.md for the complete list.

## 0.7.7 — 2026-11-30

- **Subset** columns can be reordered by dragging a row in the **Columns**
  list; the order applies after **Save** and every downstream module follows
  it (channel dropdowns, figure axes, export order). Columns created below
  the Subset keep their natural position after the arranged ones.
- **Gating** no longer closes on Windows while a gate is in its active subset
  view. A cyclic garbage collection could start while the mask-filtered
  scatter was being built or the gate tree saved; finalising Qt objects there
  hit a disconnected Windows COM endpoint and aborted the process. Cyclic
  collections are now deferred out of those paths.
- **Per-file gate** (and **Apply one file to all…**) keeps the view exactly
  as it was instead of showing every gate until the next click.
- Dense scatter plots build far fewer brush/sprite objects (colours quantised
  to 256 levels), so drawing is faster and allocates much less.

See CHANGELOG.md for the complete list.

## 0.7.6 — 2026-11-29

- **Gating** shows the count and percent of a gate drawn on a generated
  column: a converted **Region (table)** channel, a **Segmentation** mask,
  a **Gate2Col** column, a **Cluster** label, a **Data Clean** flag, a
  **Feature Up** column or a **Dimensionality Reduction** column. Such a
  gate was drawn and filtered correctly, but the statistics worker — which
  reads the data file itself — could not see a column stored in a companion
  parquet, so the count stayed blank for the gate and for every gate below
  it. The generated columns a gate needs are now resolved through the same
  path the plot uses and handed to the worker.
- Closing a window can no longer raise from a queued callback that pointed at
  an already-destroyed widget (workflow-tree and settings-panel scroll
  restore).

See CHANGELOG.md for the complete list.

## 0.7.5 — 2026-11-29

- **Subset** no longer hides columns that are created below it: a Region
  (table) channel, Segmentation mask or other generated column is exempt from
  a Subset column list saved before the column existed, so it stays visible
  in downstream Figure and Gating modules. A Subset below the generating
  module can still hide its column deliberately.
- **Region (table) Convert** stays responsive with many files: the name
  check, polygon extraction and geometry signatures run in the background,
  per-file progress only updates that Region's row, and parquet metadata is
  cached.

See CHANGELOG.md for the complete list.

## 0.7.4 — 2026-11-29

- **Imported images** keep their display pyramid when a project is copied to
  another computer. Copies usually preserve the parquet bytes but not its
  modification time; the image index was then rejected and every image plot
  showed “No image index — re-import if this is an image.” A stored index is
  now accepted when the file size, row count and channel names still match,
  and the new timestamp is written back to its manifest. A genuinely
  rewritten file is still rejected.

See CHANGELOG.md for the complete list.

## 0.7.3 — 2026-11-29

- **Region (table)** converted columns stay visible in downstream Gating and
  Figure modules when the Region was drawn on a **Feature Down** output. The
  feature output path was built from its saved relative name while the
  module's records are decoded (and case-canonicalised) from `project://`
  values; when the spelling differed, the lookup missed and the column
  disappeared even though Region Size still listed it. Feature output paths
  are now canonicalised, and the Region adapters compare path keys so case
  differences cannot hide a column.

See CHANGELOG.md for the complete list.

## 0.7.2 — 2026-11-29

- **Region (table)** keeps the expand arrow on a collapsed Region. When every
  Region is collapsed — or a saved module is reopened with all rows collapsed
  — the arrow used to disappear because a lazily built row had no children
  yet, so the tree could no longer be opened. A hidden placeholder child now
  keeps the expander until the Sample and Sub-region rows are built.

See CHANGELOG.md for the complete list.

## 0.7.1 — 2026-11-28

- **Region (table)** is a new module for regions in table data. It detects
  areas in a two-column X/Y plane over each file's own percentile range, with
  a ring of bins for events outside it, and keeps them as an editable Region
  tree. **Region in** / **Region out** polygons edit the areas, detection
  runs in the background, and **Convert** publishes each Region as a 0/1
  column for plotting, aggregation and export.
- **Region Size** now measures Regions from **Region (table)** modules too,
  in a long **Region | Sample | X | Y | Area size** table with **NA** rows
  kept. The new **Area setting** chooses **Coordinate area** (default) or
  **Events** for table Regions; image Regions keep their pixel area.
- **Region in / Region out** combine a drawn polygon with the existing area
  before re-tracing the boundary, so overlaps no longer create holes and a
  full removal deletes the Sub-region. Region trees remember expansion and
  Show ticks, and clicking a Sub-region keeps the current zoom.

See CHANGELOG.md for the complete list.

## 0.6.2 — 2026-11-27

- **Illumination Correction** keeps the pattern's absolute position at every
  zoom level: the correction is measured from the image origin — also for
  sampled or cropped reads and for generated channels such as Unmix output —
  and averaged over the pixels each reduced-resolution block covers. The
  corrected picture keeps its brightness and the pattern its position when
  zooming or panning, in the module and in every downstream image plot.

See CHANGELOG.md for the complete list.

## 0.6.1 — 2026-11-27

- **Illumination Correction** handles background-subtracted channels:
  **Shift** adds a constant to the channel at the submodule's input (pattern
  estimate, Before preview and correction all work on the shifted values) and
  removes it again downstream, so a negative background is no longer
  amplified. **Pattern floor** raises a pattern that contains negative
  values, and **Paste illumination pattern** / **Copy pattern** move a
  pattern in and out through the clipboard.
- **Illumination Correction** responds immediately: **Update** and a
  re-recognized pattern re-apply the correction to the cached pixels of the
  current view, zooming redraws only the plot being zoomed, and raw-pixel
  previews are binned to the screen resolution. The histograms follow the
  Min/Max window, and **Correction intensity** accepts negative values
  (inverting the correction).

See CHANGELOG.md for the complete list.

## 0.5.6 — 2026-11-27

- **Illumination Correction**: the pattern estimate no longer leaves stripes
  in the mask. The sample is now two-dimensional and stratified on the
  estimator's own blocks, so every block of every tile is covered in both x
  and y, with a per-tile phase offset that prevents aliasing. The sample is
  deterministic: the same file and settings give the same pattern.

See CHANGELOG.md for the complete list.

## 0.5.5 — 2026-11-27

- **Illumination Correction** handles large files: **Recognize Illumination
  Pattern** estimates the pattern from a spread pixel sample of each file
  instead of loading it whole (seconds per multi-gigabyte file, bounded
  memory), shows the current file, and can be cancelled. The Before/After
  histograms are read in the background from a sample, so switching file,
  channel or parameters no longer blocks the window. The two image previews
  share one display range, and the After preview applies the correction to
  generated **Unmix** channels.

See CHANGELOG.md for the complete list.

## 0.5.4 — 2026-11-26

- **Illumination Correction**: changes to the correction method or intensity
  are applied with the **Update** button, so editing a number no longer
  re-renders the preview on every keystroke. The line below the button shows
  the method and intensity currently in use.

See CHANGELOG.md for the complete list.

## 0.5.3 — 2026-11-26

- **Illumination Correction** is split into **Tiles calculation** and
  **Correction parameters**, with a new **Correction intensity** (0–100,
  default 1). Duplicating a submodule keeps its recognized pattern, Plot
  settings show read-only **Before** and **After** histograms, and
  correction-parameter edits reach downstream channels only after **Save**.
- **Feature Down**: **Background ignore** sits under **Data files** and can
  count from a chosen subset of files. The **Data files** table has a
  checkbox column for choosing what **Calculate** processes, and the default
  background value is counted off the UI thread.

See CHANGELOG.md for the complete list.

## 0.5.2 — 2026-11-26

- **Illumination Correction** pattern recognition accepts generated **Unmix**
  channels; the tile calculation reads them from their saved output.
- A tile size larger than the image now gets a clear message in the calculation
  result and a hint in the panel, instead of "No tile data was found".

See CHANGELOG.md for the complete list.

## 0.5.1 — 2026-11-26

- **Export — Image Export** lists each file's **Highest dtype** and an
  **Est. size**, with a **Know more about data type** reference. A **Data
  type** setting writes each file's own highest dtype or one dtype for the
  whole batch; the log lists every channel's source and export dtype. Values
  are transferred unchanged.
- **Segmentation** has a checkbox in the **Expose** column header that checks
  or clears every file at once.
- Module logs keep up to 10,000 lines and are stored as they are written, so
  they survive saving and reopening; **Batch Align**, **Data Clean** and
  **Export** now persist their logs automatically.
- **Fixed:** Unmix outputs created before 0.4.3 are visible to downstream
  modules again.

See CHANGELOG.md for the complete list.

## 0.4.4 — 2026-11-25

- **Unmix** is much faster on large image files. Output dtypes that depend on
  the results are decided by a scan that writes nothing, so the full-size
  float64 temporary file is gone; chunks are read and written with Arrow
  instead of pandas; and the image pyramid is built from the chunks being
  written instead of reading the new parquet back.
- **Unmix** shows progress in the status bar, logs each file's size, output
  dtype and elapsed time, and has a **Cancel** button that stops the run
  after the current chunk and deletes the partial output.

See CHANGELOG.md for the complete list.

## 0.4.3 — 2026-11-25

- **Unmix** has a **Channel data type** setting: **Keep type (float if
  negative)** (default), **Keep data type**, and **Adapt to results**. It
  controls whether generated parquet channels keep the source dtype, switch
  to a fitting float when negatives are present, or use the smallest dtype
  that can store each file's results.

See CHANGELOG.md for the complete list.

## 0.4.2 — 2026-11-24

- **Unmix**: **Copy matrix to clipboard** now writes 17 significant digits,
  enough to round-trip every float64 value. A matrix copied and pasted into
  another Unmix module reproduces the source values exactly, so unmixed
  results stay identical.

See CHANGELOG.md for the complete list.

## 0.4.1 — 2026-11-24

- **Portable projects**: project-internal paths are stored relative to the
  `.smage` folder, so the whole folder can be copied to another folder or
  computer and opened directly. Existing projects migrate on first open.
- **Rename Project…** in the File menu renames the project folder and project
  name together; it is available only while a project is open.
- **Save Project As** copies the complete project, including `Module/`, instead
  of only the data folder.
- **Unmix** is now a pure generate module: **Run unmix** writes companion
  unmixed columns, and downstream modules read those generated outputs.
- **Segmentation** batches run through a bounded background pipeline with
  **Cancel**, and disposable files live under the project `tmp/` folder.
- **Figure** uses per-plot sampled pools and no longer retains full-file
  Compensation arrays, reducing memory use when switching large files.

See CHANGELOG.md for the complete list.

## 0.3.4 — 2026-11-23

- **Figure**: multi-selected image plots now share a **Channels** table with
  Show / Parameter / Color / Min / Max / Name, Add/Remove, a channel histogram
  with Auto set/Reset, Show legend, an image Y range, and Resolution / Origin /
  Square controls.
- **Unmix**: after deselecting files that were already unmixed, **Unmix for
  image** asks for confirmation before deleting their saved outputs and
  removing the channels from downstream image plots.
- **Figure image plots** reload a generated image pyramid when an upstream
  module rewrites the same output file, so a renamed Gate2Col channel is shown
  as its 0/1 mask instead of falling back to the x gradient.
- **From scale** remains selected when the current file has no Scale and uses
  the data extent until one is available.

See CHANGELOG.md for the complete list.

## 0.3.3 — 2026-11-21

- **Gating** plots can be saved from the right-click menu as an editable PDF,
  PNG or JPEG, with gates and labels included.
- **Feature Down**, **Feature Up** and **Gate2Col** calculate in the background,
  so the window stays responsive; progress appears in the status line and log.
- Workflow **Copy/Paste** keeps the saved **Data files** selection and remaps it
  to the equivalent files in the new branch. The workflow view also keeps its
  scroll position when modules are added or deleted.
- Scatter **Fixed** point size is now a screen-pixel diameter, so points stay
  round when the X and Y axes have different scales.
- **Gating** keeps the Plot settings axes when switching files at the root;
  selecting a gate still uses that gate's axes.

See CHANGELOG.md for the complete list.

## 0.3.2 — 2026-11-19

- **Extensions**: **Install dependencies** now upgrades pip in the target
  environment to at least 23.2 before installing Cellpose/StarDist packages.
  This fixes the `typing_extensions` / `flit_core` failure with the old pip
  bundled in some Python 3.11 venvs.

See CHANGELOG.md for the complete list.

## 0.3.1 — 2026-11-19

- **Feature Up**: **Match** pairs files by their visible names, **Save**
  persists the settings, and the log shows mapped names instead of internal
  file ids.
- The spectral and multiplex image workflow guides embed video walkthroughs
  for every step.
- README documents the optional Cellpose, StarDist, FlowSOM and PARC
  extensions, including their Python 3.11 requirement.

See CHANGELOG.md for the complete list.

## 0.3.0 — 2026-11-18

Third release.

- **Subsample** can restrict sampling to gates shared by every selected file,
  with an **In gates** column and gate-based percentages, Total allocation and
  manual overrides.
- **Data Import** image resize gains linked **Width ratio** / **Height ratio**
  fields; the target limit is now 200 megapixels or the original image size.
- **Figure**, **Gating** and **Calculation** plot axes have **Manual**,
  **From scale** and **Auto** range modes, remember settings per channel, and
  leave a 5 % border so the data no longer touches the axis frame.
- **Gating** starts empty until **Data files** are chosen; **Scale** previews
  only offer the files selected in its Data files panel.
- Tooltips inside settings panels and on colour swatches now use the light
  app style on every Windows theme.
- **Unmix**: the gate-tree action is now **Set other gate as spectrum**.
- **Extensions**: the environment path field shows example `python.exe`
  locations. StarDist model downloads verify TLS with the Windows trust store.

See CHANGELOG.md for the complete list.

## 0.2.0 — 2026-11-16

Second release, published under GPL-3.0 with the approval of Amsterdam UMC.

- New **Calculation**, **Region** and **Region Size** modules; the Area
  module is removed.
- Region 0/1 channels, per-file Region detection thresholds, boundary
  editing, multi-selection and a detection log.
- Unmix **Manual input**: paste a matrix copied from another module, edit
  cells and reorder rows; both signature sources are kept.
- Heatmap legend titles and **Save as…** for heatmaps and plots.
- Feature Down **Mode** aggregation and **Add batch**.
- Research-use disclaimer and clearer intended-use wording.

See CHANGELOG.md for the complete list.

## 0.1.0 — 2026-11-09

First packaged (portable Windows) build.

- 21 analysis modules: import, gating, compensation, unmix, illumination
  correction, scale, batch align, rename, subsample, subset, segmentation,
  area, cluster, dimensionality reduction, data clean, feature down, feature
  up, gate2col, heatmap, figure and export.
- Portable PyInstaller bundle with a bundled regression suite
  (`Smage.exe --run-tests`) and import self-check (`Smage.exe --self-test`).
- Gating with rectangle, ellipse, polygon, quadrant, split and range gates,
  boolean gates, per-file geometry and background statistics.
- Scale is display-only; gates are stored in original data units.
- Feature Down includes a deletable group-key row for the feature variable.
