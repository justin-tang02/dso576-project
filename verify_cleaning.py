"""Reconcile one cleaned snapshot and export a compact set of branch-ready evidence."""

import argparse
import csv
import json
import tempfile
from pathlib import Path

import duckdb
import pandas as pd

from analysis.keys import NON_ARTIST_KEYS


def require_equal(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label}: observed {actual!r}, expected {expected!r}")


def export_evidence(run_dir: Path, destination: Path) -> None:
    clean = run_dir / "cleaned"
    manifest = json.loads((clean / "cleaning_manifest.json").read_text())
    aggregates = run_dir / "aggregates"
    aggregate_manifest = json.loads((aggregates / "manifest.json").read_text())
    listens = run_dir / "listens.parquet"
    if Path(aggregate_manifest["source_listens"]).resolve() != listens.resolve():
        raise ValueError("The aggregate manifest points to a different listens file")
    counts = manifest["counts"]
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as directory, duckdb.connect() as db:
        stage = Path(directory)
        db.execute("SET TimeZone = 'UTC'")
        db.read_parquet(str(listens)).create_view("events")
        quality = aggregate_manifest["data_quality"]
        bounds = [quality["window_start"], quality["window_end"]]
        event_count, source_rows, listeners, future, review_rows = db.execute("""
            SELECT count(*), count(DISTINCT source_row), count(DISTINCT user_id),
                   count_if(listened_at > ?::TIMESTAMPTZ),
                   count_if(flag_key_conflict OR flag_bad_duration OR flag_non_artist OR flag_suspected_duplicate)
            FROM events
        """, [manifest["as_of_utc"]]).fetchone()
        require_equal("retained rows", event_count, counts["clean_rows"])
        require_equal("distinct source rows", source_rows, event_count)
        require_equal("after cutoff", future or 0, 0)
        require_equal("review flags", review_rows or 0, counts["review_rows"])
        require_equal("aggregate input rows", quality["total_listens"], event_count)
        metrics = pd.read_csv(clean / "metric_counts.csv").set_index("metric")["records"]
        require_equal("distinct listeners", listeners, int(metrics["distinct users"]))
        require_equal("raw row accounting", counts["input_lines"], event_count + counts["missing_user_or_time"]
                      + counts["exact_duplicates"] + counts["future_listens"])

        # Recompute group membership from event columns independently of the cleaner's SQLite keys.
        db.execute("""CREATE TEMP TABLE repeated AS
            SELECT user_id, listened_at, artist_key, track_key, count(*) AS n
            FROM events WHERE artist_key IS NOT NULL AND track_key IS NOT NULL
            GROUP BY ALL HAVING count(*) > 1""")
        mismatch = db.execute("""SELECT count(*) FROM events LEFT JOIN repeated
            USING(user_id, listened_at, artist_key, track_key)
            WHERE flag_suspected_duplicate IS DISTINCT FROM (n IS NOT NULL)""").fetchone()[0]
        require_equal("row-level suspected duplicate flags", mismatch, 0)
        sensitivity = db.execute("""
            SELECT 'full_snapshot' AS scope, count(*) AS groups, coalesce(sum(n),0)::BIGINT AS flagged_rows,
                   coalesce(sum(n-1),0)::BIGINT AS excess_if_one_per_group FROM repeated
            UNION ALL
            SELECT 'analysis_window', count(*), coalesce(sum(n),0)::BIGINT, coalesce(sum(n-1),0)::BIGINT
            FROM repeated WHERE CAST(listened_at AS DATE) BETWEEN ?::DATE AND ?::DATE
        """, bounds).df()
        require_equal("suspected duplicate groups", int(sensitivity.iloc[0]["groups"]),
                      manifest["suspected_duplicate_groups"])
        sensitivity.to_csv(stage / "duplicate_sensitivity.csv", index=False)

        daily = db.execute("""
            WITH calendar AS (SELECT day::DATE AS utc_day FROM generate_series(
                ?::DATE, ?::DATE, INTERVAL 1 DAY) AS dates(day)),
            activity AS (SELECT listened_at::DATE AS utc_day, count(*) AS listens,
                count(DISTINCT user_id) AS listeners, count_if(flag_suspected_duplicate) AS suspected_duplicate_rows
                FROM events WHERE listened_at::DATE BETWEEN ?::DATE AND ?::DATE GROUP BY 1)
            SELECT calendar.utc_day, coalesce(listens,0) AS listens, coalesce(listeners,0) AS listeners,
                coalesce(suspected_duplicate_rows,0)::BIGINT AS suspected_duplicate_rows
            FROM calendar LEFT JOIN activity USING(utc_day) ORDER BY utc_day
        """, bounds + bounds).df()
        require_equal("window listens", int(daily.listens.sum()), quality["window_listens"])
        daily.to_csv(stage / "daily_coverage.csv", index=False)
        entry = pd.read_parquet(aggregates / "entry_tracks.parquet", filters=[("population", "==", "all")])
        if entry.artist_key.isin(NON_ARTIST_KEYS).any():
            raise ValueError("Non-artist credit in entry-track aggregates")
        eligible = entry.eligible_new_listeners
        threshold = 5  # Display threshold in app_final/views/artist.py.
        summary = {
            "parquet_rows": event_count, "distinct_source_rows": source_rows,
            "rows_after_snapshot_cutoff": future or 0, "review_rows_recomputed": review_rows or 0,
            "suspected_duplicate_flag_mismatches": mismatch,
            "distinct_listeners_full_snapshot": listeners,
            "window_start_utc": bounds[0], "window_end_utc": bounds[1],
            "window_listens": quality["window_listens"], "window_listeners": quality["window_listeners"],
            "peak_day_utc": str(daily.loc[daily.listens.idxmax(), "utc_day"].date()) if daily.listens.any() else None,
            "peak_day_listens": int(daily.listens.max()),
            "entry_artist_track_pairs": len(entry), "entry_min_eligible_to_display": threshold,
            "entry_pairs_meeting_minimum": int(eligible.ge(threshold).sum()),
            "entry_max_eligible_listeners": int(eligible.max()) if len(entry) else 0,
        }
        (stage / "validation.json").write_text(json.dumps(summary, indent=2) + "\n")
        for name in ("cleaning_manifest.json", "cleaning_summary.csv", "data_quality_flags.csv",
                     "duplicate_audit.csv", "type_conversion_log.csv", "missing_value_audit.csv",
                     "artist_identity_review.csv", "metric_counts.csv"):
            (stage / name).write_text((clean / name).read_text(encoding="utf-8"), encoding="utf-8")
        # Keep musical metadata, source-row references, and flags in the public sample.
        with (clean / "sample_50_rows.csv").open(newline="", encoding="utf-8") as source, (
            stage / "cleaned_sample.csv"
        ).open("w", newline="", encoding="utf-8") as target:
            sample = csv.DictReader(source)
            columns = [name for name in sample.fieldnames if name not in ("user_name", "user_id")]
            writer = csv.DictWriter(target, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
            writer.writeheader()
            writer.writerows(sample)
        for item in stage.iterdir():
            item.replace(destination / item.name)
    print(f"Verified {event_count:,} events. Wrote evidence to {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    export_evidence(args.run_dir, args.output_dir)
