"""Step 2 of the data flow: cleaned CSV -> typed, analysis-ready Parquet.

Reads ``outputs/listens_clean.csv`` (written by clean_listens.py) in chunks,
keeps the columns the analysis needs, sets explicit types, and writes
``data/processed/listens.parquet``. No rows are dropped here: exclusions are
analysis rules applied in ``analysis.load`` so they stay visible and testable.

    python prepare_analysis_data.py
    python prepare_analysis_data.py --input outputs/demo/listens_clean.csv --output data/demo/listens.parquet
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from analysis.config import CLEAN_CSV, LISTENS_PARQUET
from analysis.load import LISTENS_SCHEMA, OPTIONAL_QUALITY_FLAGS, REQUIRED_COLUMNS

CHUNK_ROWS = 500_000
BOOL_COLUMNS = ["flag_heavy_user", "flag_bad_duration", "flag_key_conflict"]
TEXT_COLUMNS = ["artist_key", "artist_name", "primary_artist_mbid", "track_key", "track_name"]


def to_bool(series: pd.Series) -> pd.Series:
    """The cleaner writes Python booleans as the text True/False."""
    tokens = series.astype("string").str.strip().str.lower()
    if not tokens.isin(["true", "false"]).all():
        raise ValueError(f"Invalid boolean in {series.name}; expected True or False")
    return tokens.eq("true").astype(bool)


def prepare_chunk(chunk: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame({
        "source_row": chunk["source_row"].astype("int64"),
        "user_id": chunk["user_id"].astype("int64"),
        "listened_at": pd.to_datetime(chunk["listened_at"], format="ISO8601", utc=True, errors="raise"),
    })
    if out["listened_at"].isna().any():
        raise ValueError("Missing listened_at in cleaned CSV")
    for column in TEXT_COLUMNS:
        values = chunk[column].astype("string")
        out[column] = values.where(values.str.len() > 0)
    for column in BOOL_COLUMNS:
        out[column] = to_bool(chunk[column])
    for column in OPTIONAL_QUALITY_FLAGS:
        if column in chunk:
            out[column] = to_bool(chunk[column])
        else:
            out[column] = pd.Series(pd.NA, index=chunk.index, dtype="boolean")
    return out[list(LISTENS_SCHEMA.names)]


def prepare(input_path: Path, output_path: Path) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    header = pd.read_csv(input_path, nrows=0).columns
    usecols = [*REQUIRED_COLUMNS, *(name for name in OPTIONAL_QUALITY_FLAGS if name in header)]
    rows = 0
    with tempfile.TemporaryDirectory(dir=output_path.parent, prefix=".prepare-") as directory:
        staged = Path(directory) / "listens.parquet"
        with pq.ParquetWriter(staged, LISTENS_SCHEMA, compression="zstd") as writer, pd.read_csv(
            input_path, usecols=usecols, dtype=str, keep_default_na=False,
            chunksize=CHUNK_ROWS, encoding="utf-8",
        ) as reader:
            for chunk in reader:
                table = pa.Table.from_pandas(prepare_chunk(chunk), schema=LISTENS_SCHEMA, preserve_index=False)
                writer.write_table(table)
                rows += len(chunk)
        if pq.read_metadata(staged).num_rows != rows:
            raise ValueError("Staged Parquet row count differs from its cleaned CSV input")
        staged.replace(output_path)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, default=CLEAN_CSV)
    parser.add_argument("--output", type=Path, default=LISTENS_PARQUET)
    args = parser.parse_args()
    if not args.input.is_file():
        sys.exit(f"Cleaned CSV not found: {args.input}. Run clean_listens.py first.")
    rows = prepare(args.input, args.output)
    print(f"Wrote {rows:,} rows to {args.output}")


if __name__ == "__main__":
    main()
