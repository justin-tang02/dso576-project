"""Build the two-snapshot artist metrics with the original V3 panel and dates."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from analysis.config import LISTENS_PARQUET, PROJECT_DIR
from analysis.keys import NON_ARTIST_KEYS, normalize_key
from analysis.load import artist_rows, attributed_rows
from clean_listens import iter_json_lines, normalize_record

V3_DIR = PROJECT_DIR / "data/v3"
SEP_START = pd.Timestamp("2026-09-28", tz="UTC")
SEP_END = pd.Timestamp("2026-09-29", tz="UTC")
OCT_START = int(pd.Timestamp("2026-10-27", tz="UTC").timestamp())
OCT_END = int(pd.Timestamp("2026-10-28", tz="UTC").timestamp())


def october_listens(path):
    seen = set()
    rows = []
    for line, record in iter_json_lines(path, None):
        timestamp = record.get("timestamp")
        user = record.get("user_id")
        if timestamp is None or user is None or not OCT_START <= float(timestamp) < OCT_END:
            continue
        metadata = record.get("track_metadata") or {}
        if not isinstance(metadata, dict):
            continue
        artist = metadata.get("artist_name")
        key = normalize_key(artist)
        if not key or key in NON_ARTIST_KEYS:
            continue
        normalized = normalize_record(line, record)
        normalized.pop("source_row")
        payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        signature = hashlib.sha256(payload.encode("utf-8")).digest()
        if signature not in seen:
            seen.add(signature)
            rows.append((line, int(user), key, artist, normalized["primary_artist_mbid"]))
    return pd.DataFrame(rows, columns=["source_row", "user_id", "artist_key", "artist_name", "primary_artist_mbid"])


def period_metrics(sep, oct_rows):
    def summarize(rows, period):
        pairs = rows.groupby(["artist_key", "user_id"], sort=False).size()
        by_artist = pairs.groupby(level="artist_key", sort=False)
        totals = pd.DataFrame({
            f"{period}_listeners": by_artist.size(),
            f"{period}_listens": by_artist.sum(),
        })
        return pairs, totals

    sep_pairs, sep_totals = summarize(sep, "sep")
    oct_pairs, oct_totals = summarize(oct_rows, "oct")
    artist_order = pd.Index(pd.concat([sep["artist_key"], oct_rows["artist_key"]]).unique(), name="artist_key")
    metrics = pd.concat([sep_totals, oct_totals], axis=1).reindex(artist_order).fillna(0).astype("int64")
    recurring = sep_pairs.index.intersection(oct_pairs.index).get_level_values("artist_key").value_counts()
    metrics["recurring_listeners"] = recurring.reindex(metrics.index, fill_value=0)
    sep_names = sep.drop_duplicates("artist_key", keep="last").set_index("artist_key")["artist_name"]
    oct_names = oct_rows.drop_duplicates("artist_key").set_index("artist_key")["artist_name"]
    metrics["artist_name"] = sep_names.combine_first(oct_names)
    a, b = metrics["sep_listeners"], metrics["oct_listeners"]
    metrics["audience_change"] = b - a
    metrics["audience_growth_pct"] = metrics["audience_change"] / a.where(a > 0) * 100
    metrics["retention_rate"] = metrics["recurring_listeners"] / a.where(a > 0)
    metrics["sep_depth"] = metrics["sep_listens"] / a.where(a > 0)
    metrics["oct_depth"] = metrics["oct_listens"] / b.where(b > 0)
    metrics["oct_top_listener_share"] = oct_pairs.groupby(level="artist_key").max() / metrics["oct_listens"].where(b > 0)
    return metrics.reset_index()[[
        "artist_key", "artist_name", "sep_listeners", "oct_listeners", "recurring_listeners",
        "sep_listens", "oct_listens", "audience_change", "audience_growth_pct", "retention_rate",
        "sep_depth", "oct_depth", "oct_top_listener_share",
    ]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sep", type=Path, default=LISTENS_PARQUET)
    parser.add_argument("--oct", type=Path, default=Path.home() / "Downloads/10.listens")
    parser.add_argument("--credits", type=Path, help="Directory containing both snapshot credit overrides")
    parser.add_argument("--out", type=Path, default=V3_DIR / "artist_period_metrics.parquet")
    args = parser.parse_args()
    columns = ["source_row", "user_id", "artist_key", "artist_name", "primary_artist_mbid"]
    sep = pd.read_parquet(args.sep, columns=[*columns, "listened_at"],
                          filters=[("listened_at", ">=", SEP_START), ("listened_at", "<", SEP_END)])
    oct_rows = october_listens(args.oct)
    panel = set(sep["user_id"]) & set(oct_rows["user_id"])
    sep = sep.loc[sep["user_id"].isin(panel), columns]
    oct_rows = oct_rows.loc[oct_rows["user_id"].isin(panel)]
    print(f"Matched users: {len(panel):,}; original panel listens: September {len(sep):,}; October {len(oct_rows):,}", flush=True)
    sep = artist_rows(sep)
    if args.credits:
        sep = attributed_rows(sep, pd.read_parquet(args.credits / "sep_credits.parquet"))
        oct_rows = attributed_rows(oct_rows, pd.read_parquet(args.credits / "oct_credits.parquet"))
    print(f"Artist credits: September {len(sep):,}; October {len(oct_rows):,}", flush=True)
    metrics = period_metrics(sep, oct_rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    metrics.to_parquet(args.out, index=False)
    print(f"Wrote {len(metrics):,} artist rows to {args.out}", flush=True)


if __name__ == "__main__":
    main()
