# Figure

Creates publication-style plots from any point of the pipeline: scatter,
histogram and image plots, several per module.

![Figure](../assets/screenshots/figure.png)

## Settings

| Setting | Description |
|---|---|
| Plot type | Scatter, histogram or image. |
| File | The data file plotted by this figure. |
| Filter | Restrict the plotted events or pixels to an upstream Gating gate. [Regions](region.md) are not filters; once converted they appear as ordinary 0/1 channels in the Channels table. Image plots keep a gate filter on every channel, including unmixed and other generated channels. |
| X/Y range | Each axis has three modes. **Manual** uses the entered Min/Max. **From scale** (default) uses the nearest upstream [Scale](scale.md) that sets **both** Min and Max for that channel; when none does, it keeps From scale selected and uses the data extent until a Scale is available. **Auto** uses the extent of the drawn data and ignores Scale. The mode applies to scatter, overlay and histogram plots; a histogram's Y axis (counts) offers Manual/Auto only. Image plots show both X and Y ranges, with an Auto checkbox. |
| X / Y parameter | The axes (Y is hidden for histograms). |
| Color mode | Density, a parameter value, or a solid color. |
| Color parameter / palette / point size | Appearance of the points. |
| Bins / display mode | Histogram binning and how bars are drawn. |
| Size (px) / resolution | Output size and DPI of the exported image. |
| Layers (image) | One layer per channel, with its own color **or palette**, transparent label value, **alpha (0–1)**, min/max and order. |
| Display toggles | Axes, axis names, tick indices and sample name. |

For **From scale**, a Scale module counts only when it sets both Min and Max
for that channel. When no such module exists, the axis keeps From scale and
draws the data extent until a usable Scale is available. Explicitly choosing
Auto keeps it on Auto.

Range settings are remembered **per channel**: each X/Y channel keeps its own
mode and manual Min/Max, so switching away and back restores them. A channel
seen for the first time starts in From scale. The same applies to the Gating
and Calculation previews.

A multi-plot **Manual** range is entered in original units and converted
through each channel's own Scale transform, so a value such as 0–10000 means
the same thing on a linear, log10 or arcsinh channel.

Every mode leaves a border: the active Min/Max sit at 5 % and 95 % of the
visible axis, so points, bars and curves do not touch the frame. The saved
and displayed Min/Max are unchanged; the margin is applied to the view only.
Histogram count axes follow the same rule, so their bottom edge is slightly
below zero. Image plots keep their exact pixel extent.

Changing appearance settings keeps the current zoom and pan: colour mode,
colour parameter, palette, solid colour, point size, histogram bins, display
toggles and image-layer colour/alpha/Min-Max re-render without moving the
view. Only changing an axis parameter, the file, the plot type or an axis
Min/Max/Auto re-fits the plot. The same rule applies to the previews of other
modules that use the shared plot renderer (Calculation, Illumination, Scale,
Segmentation and the Gating subset view).

## Random labels palette

`Random labels` colours points and image pixels by the **value itself**
instead of a value range: a value *v* gets colour number `v mod 24` from a
fixed 24-colour table. Neighbouring mask/label ids therefore always get
clearly different colours, and the same id keeps its colour in every file,
plot and session. It is meant for mask / label channels with a large integer
range; after 24 labels the colours repeat.

- **Transparent value** (shown when Random labels is selected): one value that
  is drawn invisible. Leave it empty to colour every value. The comparison uses
  the rounded value, so `0` hides label 0 and `3.4` is treated as `3`.
- A display [Scale](scale.md) transform is ignored for the colour in this
  mode — otherwise log10/arcsinh would destroy the integer identity.
- Image layers: the Channels table gains a **Palette** column (Solid or any
  colormap) and a **Transp** column that appears when at least one layer uses
  Random labels. Min/Max do not apply to Random labels. With a continuous
  palette, the normalised value also acts as opacity; palette layers are
  composited over the layers below them.
- Multi-selection: the combined Channels table has the same two columns; a
  value is applied to every selected image that contains the channel.

## Image channel table

Each row is one channel layer. **Alpha** (0–1, default 1) scales that layer's
contribution: solid layers become dimmer, palette layers become more
transparent, and 0 hides the layer without removing it. A layer's Alpha
multiplies the palette opacity (and the label transparency), so `Alpha 0.5`
with `Transp 0` still hides label 0 completely.

Every column can be **dragged to a new width**; the widths are kept while the
module stays open, and a horizontal scrollbar appears when the table is wider
than the settings panel.

## Multiple plots

A Figure module can hold several plots; each has its own settings and its own
place in the export. Plots are listed in the module and can be removed
individually.

When several plots are selected, the settings panel edits them together and
shows a value only where all selected plots agree. For image plots the
**Channels** table lists the union of their layers: Show, Parameter, Palette,
Transp, Color, Min, Max, Name and Alpha, plus **Add channels…**, **Remove**, **Auto set**,
**Reset** and **Show legend**. Editing a row applies it to every selected
image that contains that channel; images without the channel are skipped and
the row tooltip reports how many are missing. A **Preview file** selector
chooses which image feeds the channel histogram. Multi-image settings also
include the image **Y range**, **Resolution**, **Origin** and **Square**.

## Saving a plot

Right-click a plot and choose **Save as…**. The saved file shows the plot
exactly as it currently looks, including the current zoom and pan:

| Format | What is saved |
|---|---|
| PDF | Editable axes, tick labels, titles and image legend; the plot area is a high-resolution bitmap. |
| PNG | A lossless image at three times the screen resolution. |
| JPEG | A compressed image at three times the screen resolution. |

The A/F corner buttons and the cursor readout are not part of the saved
figure.

![Save a plot](../assets/screenshots/figure-save-as.png)

To write plot data or a whole batch of files, use [Export](export.md).

## Notes

- Display transforms from an upstream [Scale](scale.md) module are applied
  automatically, and range fields are shown in the transformed units.
- Image plots can overlay a gate mask or a segmentation mask.
- Image plots show a cursor readout on a row below the X axis name: pixel
  x/y and the value of every visible layer under the cursor. It reads the
  raster already drawn, so it is instant; zoomed-out values are block means
  and deep-zoom values are exact pixels.

## Related

[Heatmap](heatmap.md) · [Export](export.md) · [Scale](scale.md)
