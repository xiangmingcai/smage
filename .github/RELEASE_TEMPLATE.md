# Smage vX.Y.Z

## Highlights

- **Region (table)** is a new module for regions in table data. It detects
  areas of a two-column X/Y plane — a W × H grid over each file's own
  percentile range, with a ring of bins for events outside it — and keeps
  them as an editable Region tree. **Region in** / **Region out** polygons
  edit the areas, internal gates limit detection, detection runs in the
  background without freezing the window, and **Convert** publishes each
  Region as a 0/1 column for plotting, aggregation and export.
- **Region Size** measures Regions from **Region (table)** modules too. Its
  report is a long **Region | Sample | X | Y | Area size** table that names
  each Region's axes and keeps **NA** rows for files without a conversion.
  The new **Area setting** chooses **Coordinate area** (default) or
  **Events** for table Regions; image Regions keep their pixel area.
- **Region in / Region out** now combine a drawn polygon with the existing
  area (union or subtraction) before re-tracing the boundary, so overlapping
  polygons no longer leave holes and an out that removes everything deletes
  the Sub-region. Region trees remember their expanded rows and Show ticks,
  and clicking a Sub-region keeps the current zoom.

## Downloads

- `Smage-vX.Y.Z-win64.zip` — portable Windows bundle (extract and run)
- `SHA256SUMS.txt` — checksum for the archive

## Installation

1. Download `Smage-vX.Y.Z-win64.zip` and `SHA256SUMS.txt`.
2. Extract the whole `Smage` folder to a local disk.
3. Double-click `Smage.exe`.

Windows 10 or 11, 64-bit. No Python installation is required.

## Verification

```bat
certutil -hashfile Smage-vX.Y.Z-win64.zip SHA256
```

Compare the result with `SHA256SUMS.txt`.

> **Code signing:** this build is not signed yet. Code signing will be added
> once the project has established enough adoption for an approved signing
> provider; the planned process is in
> [CODE_SIGNING_POLICY.md](https://github.com/xiangmingcai/smage/blob/main/CODE_SIGNING_POLICY.md).
> Verify the download with `SHA256SUMS.txt`.

## Notes

- Smage is research software, not a medical device, and must not be used for
  clinical decisions. See
  [DISCLAIMER.md](https://github.com/xiangmingcai/smage/blob/main/DISCLAIMER.md).
- Smage is released under GPL-3.0 with the approval of Amsterdam UMC. See
  [LICENSE](https://github.com/xiangmingcai/smage/blob/main/LICENSE) and
  [PRIVACY.md](https://github.com/xiangmingcai/smage/blob/main/PRIVACY.md).
- The full changelog is in
  [CHANGELOG.md](https://github.com/xiangmingcai/smage/blob/main/CHANGELOG.md).
