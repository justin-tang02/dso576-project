"""Build sparse artist-credit overrides keyed by the original JSONL line number."""

import argparse
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from analysis.attribution import Resolver, objects
from analysis.keys import normalize_key
from clean_listens import iter_json_lines, valid_uuid

SCHEMA = pa.schema([
    ("source_row", pa.int64()), ("artist_key", pa.string()), ("artist_name", pa.string()),
    ("primary_artist_mbid", pa.string()),
])


def write_overrides(source, destination, resolver):
    counts = Counter()
    batch = []
    with pq.ParquetWriter(destination, SCHEMA, compression="zstd") as writer:
        for line, record in iter_json_lines(source, None):
            metadata = record.get("track_metadata") or {}
            artists, method = resolver.resolve(metadata)
            counts[method] += 1
            by_key = {resolver.key(artist): artist for artist in artists}
            counts["multiple_resolved_artists"] += len(by_key) > 1
            if not by_key or method == "raw_name":
                continue
            info, mapping = objects(metadata)
            ids = info.get("artist_mbids") or mapping.get("artist_mbids") or []
            if isinstance(ids, str):
                ids = [ids]
            primary = next((mbid for value in ids if (mbid := valid_uuid(value))), None) if isinstance(ids, list) else None
            raw = metadata.get("artist_name")
            if len(by_key) == 1:
                key, artist = next(iter(by_key.items()))
                if key == normalize_key(raw) and artist.name == raw and artist.mbid == primary:
                    continue
            counts["override_listens"] += 1
            batch.extend({"source_row": line, "artist_key": key, "artist_name": artist.name,
                          "primary_artist_mbid": artist.mbid} for key, artist in by_key.items())
            if len(batch) >= 100_000:
                writer.write_table(pa.Table.from_pylist(batch, schema=SCHEMA))
                batch.clear()
        if batch:
            writer.write_table(pa.Table.from_pylist(batch, schema=SCHEMA))
    print(source, dict(counts), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sep", type=Path, default=Path("9.listens"))
    parser.add_argument("--oct", type=Path, default=Path.home() / "Downloads/10.listens")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    resolver = Resolver()
    for source in (args.sep, args.oct):
        for _, record in iter_json_lines(source, None):
            resolver.observe(record.get("track_metadata") or {})
        print(f"Indexed {source}", flush=True)
    resolver.finish()
    for month, source in (("sep", args.sep), ("oct", args.oct)):
        write_overrides(source, args.out / f"{month}_credits.parquet", resolver)


if __name__ == "__main__":
    main()
