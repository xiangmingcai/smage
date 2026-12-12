# Smage vX.Y.Z

## Highlights

- New **Append** module: add columns from an external CSV file to the
  internal table files, matched on a key column. The new columns are exposed
  to every downstream module; files left unticked keep their earlier columns.
- **Calculation** gains a **Boolean** row type (AND, OR, NOT, XOR, NAND,
  NOR) over 0/1 channels; non-zero counts as true and missing values as
  false.
- **Random labels** palette for mask and label channels, with a **Transparent
  value** field, in Figure scatter plots, Region (table), image layers and
  Heatmap. Figure image channels also gain an **Alpha** column and draggable
  column widths.
- **Subsample** no longer reads file sizes and gate counts automatically:
  an **Estimate** pass fills the Sampling table (with Pause / Continue /
  Cancel), every selected file is still sampled, and evaluated counts are
  saved with the module and reused on reopen.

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
