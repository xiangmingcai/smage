"""Read the external CSV files used by the Append module.

Supported input: comma-separated CSV with a header row.  Values are read as
text so identifiers keep their spelling (``0012`` stays ``0012``); numeric
columns are converted explicitly by the caller.  The encoding is detected
from the header (UTF-8 with or without BOM, then GBK, then Latin-1) and the
same encoding is used for the full read, with a fallback when the body turns
out not to decode.

Qt-free: pandas/numpy are imported locally.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

_ENCODINGS = ("utf-8-sig", "gbk", "latin-1")
# Values that mean "no value" rather than "a non-numeric entry".
_MISSING_TEXTS = ("", "na", "n/a", "nan")
_HEADER_CACHE: dict = {}
_HEADER_CACHE_LIMIT = 256


def _stat_token(path):
    """(size, mtime_ns) of a file, or None when it cannot be stat'ed."""
    try:
        stat = Path(str(path)).stat()
    except OSError:
        return None
    return (int(stat.st_size), int(stat.st_mtime_ns))


def _require_file(path) -> Path:
    resolved = Path(str(path))
    if not resolved.is_file():
        raise ValueError(f"The external CSV file is missing: {resolved}")
    return resolved


def _header(path):
    """Return ``(column_names, encoding)`` for one CSV, cached by stat."""
    resolved = _require_file(path)
    key = str(resolved)
    token = _stat_token(resolved)
    hit = _HEADER_CACHE.get(key)
    if hit is not None and hit[0] == token:
        return list(hit[1]), hit[2]
    last_error = None
    for encoding in _ENCODINGS:
        try:
            with resolved.open("r", encoding=encoding, newline="") as handle:
                row = []
                for candidate in csv.reader(handle):
                    if any(str(cell).strip() for cell in candidate):
                        row = candidate
                        break
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        names = [str(name).lstrip("﻿").strip() for name in row]
        while names and not names[-1]:
            names.pop()
        if not names:
            raise ValueError(f"The external CSV has no header row: {resolved}")
        if len(_HEADER_CACHE) > _HEADER_CACHE_LIMIT:
            _HEADER_CACHE.clear()
        _HEADER_CACHE[key] = (token, list(names), encoding)
        return names, encoding
    raise ValueError(
        f"The external CSV could not be decoded as text: {resolved} "
        f"({last_error})"
    )


def _read_frame(path, encoding, positions):
    """Read the selected columns as text, retrying on a decoding failure."""
    import pandas as pd

    columns = sorted(set(positions))
    last_error = None
    order = [encoding] + [item for item in _ENCODINGS if item != encoding]
    for candidate in order:
        try:
            return pd.read_csv(
                str(path),
                header=0,
                dtype=str,
                keep_default_na=False,
                encoding=candidate,
                engine="c",
                usecols=columns,
            )
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        except Exception as exc:  # noqa: BLE001 - report it against this file
            raise ValueError(
                f"The external CSV could not be read: {Path(str(path)).name}: "
                f"{exc}"
            ) from exc
    raise ValueError(
        f"The external CSV could not be decoded as text: "
        f"{Path(str(path)).name} ({last_error})"
    )


def _text_columns(path, columns):
    """{column: text Series} for the requested columns (first occurrence).

    Raises ValueError naming every requested column the header does not have,
    so the module can mark that one file as failed with a clear reason.
    """
    names, encoding = _header(path)
    unique = list(dict.fromkeys(str(column) for column in columns))
    missing = [column for column in unique if column not in names]
    if missing:
        raise ValueError(
            "The external CSV has no column(s): " + ", ".join(missing)
        )
    positions = {column: names.index(column) for column in unique}
    ordered = sorted(set(positions.values()))
    frame = _read_frame(path, encoding, ordered)
    if frame.shape[1] != len(ordered):
        raise ValueError(
            f"The external CSV changed while it was being read: "
            f"{Path(str(path)).name}"
        )
    local = {position: index for index, position in enumerate(ordered)}
    out = {}
    for column, position in positions.items():
        out[column] = frame.iloc[:, local[position]].fillna("")
    return out


def _external_key_text(path, column):
    """Text values of one key column (missing entries kept as empty text)."""
    return _text_columns(path, [column])[column]


def _numeric_values(text_series):
    """``(float64 values, non_numeric_count)`` for one text column.

    Empty entries and the usual missing markers (``NA``, ``N/A``, ``NaN``)
    become NaN without counting as bad values; any other text that is not a
    number is counted so the caller can fail the file with a clear message.
    """
    import pandas as pd

    text = text_series.astype("string")
    clean = text.str.strip()
    missing = clean.str.lower().isin(_MISSING_TEXTS)
    numbers = pd.to_numeric(clean.where(~missing), errors="coerce")
    return (
        numbers.to_numpy(dtype="float64"),
        int((~missing & numbers.isna()).sum()),
    )


def _external_numeric_columns(path, columns):
    """``({column: float64 array}, {column: non_numeric_count})``."""
    unique = list(dict.fromkeys(str(column) for column in columns))
    texts = _text_columns(path, unique)
    values = {}
    bad = {}
    for column in unique:
        values[column], bad[column] = _numeric_values(texts[column])
    return values, bad


def _key_text(value) -> str:
    """Canonical text of one key value (``""`` means missing)."""
    if value is None:
        return ""
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        return str(value).strip()
    text = str(value).strip()
    if text.lower() in ("", "nan", "none", "<na>"):
        return ""
    return text


def _key_text_series(values):
    """Canonical text keys of a column, as an object Series."""
    import pandas as pd

    series = pd.Series(values, dtype="object")
    return series.map(_key_text).astype("object")


def _numeric_ready(series) -> bool:
    """True when every non-empty key parses as a number."""
    import pandas as pd

    nonempty = series[series != ""]
    if nonempty.empty:
        return False
    return not bool(pd.to_numeric(nonempty, errors="coerce").isna().any())


def _normalize_keys(internal_values, external_values):
    """Return ``(internal_keys, external_keys, numeric_mode)``.

    Both sides use the same mode so the merge compares like with like: as
    numbers when every key on both sides is numeric (``1`` matches ``1.0``),
    otherwise as stripped text (``0012`` stays ``0012``).  Missing keys stay
    NaN/None and match nothing.
    """
    import pandas as pd

    internal_text = _key_text_series(internal_values)
    external_text = _key_text_series(external_values)
    numeric = _numeric_ready(internal_text) and _numeric_ready(external_text)
    if numeric:
        return (
            pd.to_numeric(internal_text.where(internal_text != ""),
                          errors="coerce"),
            pd.to_numeric(external_text.where(external_text != ""),
                          errors="coerce"),
            True,
        )
    return (
        internal_text.where(internal_text != "", None),
        external_text.where(external_text != "", None),
        False,
    )
