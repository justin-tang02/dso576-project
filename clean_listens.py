"""Stream and clean a ListenBrainz JSON-lines listens dump."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional
from analysis.keys import NON_ARTIST_KEYS, clean_text, normalize_key


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = PROJECT_DIR / "9.listens"
DEFAULT_OUTPUT = PROJECT_DIR / "outputs"
SEPTEMBER_CUTOFF = datetime.fromisoformat("2026-09-29T00:00:03.285257+00:00")
UUID_PATTERN = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
FIELDS = [
    "source_row", "user_id", "user_name", "listened_at", "recording_msid",
    "recording_mbid", "artist_mbids", "primary_artist_mbid",
    "n_credited_artists", "artist_name", "artist_key", "track_name", "track_key",
    "release_name", "duration_ms", "flag_key_conflict", "flag_outside_month",
    "flag_future", "flag_bad_duration", "flag_heavy_user", "flag_suspected_duplicate",
    "flag_non_artist",
]
FLAG_FIELDS = [name for name in FIELDS if name.startswith("flag_")]
REVIEW_FLAGS = ["flag_suspected_duplicate", "flag_key_conflict", "flag_bad_duration", "flag_non_artist"]
AUDIT_FIELDS = [
    "user_id", "user_name", "listened_at", "recording_msid", "recording_mbid",
    "artist_mbids", "primary_artist_mbid", "artist_name", "track_name",
    "release_name", "duration_ms",
]
TEXT_SOURCE_FIELDS = {
    "user_name": "user_name",
    "artist_name": "artist_name",
    "track_name": "track_name",
    "release_name": "release_name",
}
RECORD_CHECK_ROWS = range(1, 6)
# Fixed reference values for the first five events of the supplied September file.
SAMPLE_VALUES = {
    ("13a11b06-d55c-4eb3-a2d7-4121a15e788f", "1790545436"): ("2026-09-27T21:43:56Z", 112000, None),
    ("a4167d77-26e9-47c7-9fa9-c7ba5fddc756", "1790553602"): ("2026-09-28T00:00:02Z", 186860, "0976dbd8-e7fe-4161-9a49-58c57f7a7787"),
    ("5439531a-db20-4aa8-9da4-0a15da0bb6f3", "1790553558"): ("2026-09-27T23:59:18Z", 87085, None),
    ("1ff57c3c-c771-40e3-9d62-37550202924a", "1790553524"): ("2026-09-27T23:58:44Z", 157361, None),
    ("e98fbdba-4812-4445-b26b-a12089ecb91f", "1790553534"): ("2026-09-27T23:58:54Z", 128000, None),
}
DECISION_LOG = [
    {"rule": "Parse timestamp as Unix seconds and write UTC ISO-8601", "reason": "ListenBrainz source records use a top-level Unix timestamp.", "check": "type_conversion_log.csv; record_checks.csv"},
    {"rule": "Trim text and collapse repeated whitespace; preserve display-name case", "reason": "Remove formatting noise without changing intended artist or track names.", "check": "text_standardization_log.csv"},
    {"rule": "Convert duration seconds to milliseconds; keep duration_ms as provided", "reason": "The sample contains both source representations.", "check": "type_conversion_log.csv; record_checks.csv"},
    {"rule": "Keep UUID-shaped MBIDs; store credited artist IDs as a pipe-separated list", "reason": "IDs support later artist-level grouping; malformed IDs cannot join reliably.", "check": "listens_clean.csv; missing_value_audit.csv"},
    {"rule": "Remove exact duplicates after normalization, but retain key conflicts and flag them", "reason": "Exact repeated submissions add no event information; different payloads sharing the listen key may be distinct events.", "check": "duplicate_audit.csv; data_quality_flags.csv"},
    {"rule": "Drop rows without user_id or a parseable timestamp; leave other missing fields missing", "reason": "Those rows cannot be assigned to a listener or time period, while incomplete metadata can still represent a real listen.", "check": "missing_value_audit.csv; cleaning_summary.csv"},
    {"rule": "Remove listens after the snapshot cutoff before counting retained users", "reason": "The same snapshot and cutoff must reproduce the same event population.", "check": "cleaning_manifest.json; cleaning_summary.csv"},
    {"rule": "Flag repeated listener, time, artist key and track key combinations", "reason": "Different recording identifiers can describe a replay, another version, or a duplicate submission. Preserve all candidates.", "check": "duplicate_audit.csv; needs_review.csv"},
    {"rule": "Prefer valid additional_info IDs and use mbid_mapping as fallback", "reason": "A verified alternate ID can recover missing artist or recording metadata.", "check": "cleaning_manifest.json"},
    {"rule": "Flag users above the 99.5th percentile of retained listen counts", "reason": "Heavy activity is unusual but not necessarily erroneous.", "check": "data_quality_flags.csv"},
]


def valid_uuid(value: Any) -> Optional[str]:
    normalized = value.strip() if isinstance(value, str) else None
    if normalized is None or not UUID_PATTERN.fullmatch(normalized):
        return None
    return normalized.lower()


def epoch_to_iso(value: Any) -> Optional[str]:
    try:
        seconds = float(value)
        if not math.isfinite(seconds):
            return None
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def artist_id_values(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def valid_artist_ids(value: Any) -> list[str]:
    return [uid for item in artist_id_values(value) if (uid := valid_uuid(item))]


def normalize_record(source_row: int, record: dict[str, Any]) -> dict[str, Any]:
    metadata = as_dict(record.get("track_metadata"))
    additional = as_dict(metadata.get("additional_info"))
    mapping = as_dict(metadata.get("mbid_mapping"))
    artist_ids = valid_artist_ids(additional.get("artist_mbids")) or valid_artist_ids(mapping.get("artist_mbids"))

    duration = additional.get("duration_ms")
    if duration is None and additional.get("duration") is not None:
        try:
            duration = float(additional["duration"]) * 1000
        except (TypeError, ValueError, OverflowError):
            duration = None
    try:
        duration = float(duration) if duration is not None else None
    except (TypeError, ValueError, OverflowError):
        duration = None
    if duration is not None and not math.isfinite(duration):
        duration = None

    recording_msid = valid_uuid(record.get("recording_msid")) or valid_uuid(additional.get("recording_msid"))
    return {
        "source_row": source_row,
        "user_id": clean_text(record.get("user_id")),
        "user_name": clean_text(record.get("user_name")),
        "listened_at": epoch_to_iso(record.get("timestamp", record.get("listened_at"))),
        "recording_msid": recording_msid,
        "recording_mbid": valid_uuid(additional.get("recording_mbid")) or valid_uuid(mapping.get("recording_mbid")),
        "artist_mbids": "|".join(artist_ids) or None,
        "primary_artist_mbid": artist_ids[0] if artist_ids else None,
        "n_credited_artists": len(artist_ids),
        "artist_name": clean_text(metadata.get("artist_name")),
        "artist_key": normalize_key(metadata.get("artist_name")),
        "track_name": clean_text(metadata.get("track_name")),
        "track_key": normalize_key(metadata.get("track_name")),
        "release_name": clean_text(metadata.get("release_name")),
        "duration_ms": duration,
    }


def iter_json_lines(path: Path, limit: int | None, digest=None) -> Iterator[tuple[int, dict[str, Any]]]:
    with path.open("rb") as source:
        for line_number, line in enumerate(source, start=1):
            if limit is not None and line_number > limit:
                break
            if digest is not None:
                digest.update(line)
            if not line.strip():
                continue
            try:
                record = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on source line {line_number}: {error}") from error
            if not isinstance(record, dict):
                raise ValueError(f"Expected a JSON object on source line {line_number}")
            yield line_number, record


def write_csv(path: Path, rows: Iterator[dict[str, Any]], fields: list[str]) -> int:
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        count = 0
        for row in rows:
            writer.writerow(row)
            count += 1
    return count


def record_checks(inputs: dict, emitted: dict, removed: dict, cutoff: datetime) -> list[dict]:
    """Reconcile the first source lines against the actual output and any rejection."""
    checks = []
    seen = []
    for number, original in inputs.items():
        fields = normalize_record(number, original)
        fields.pop("source_row")
        info = as_dict(as_dict(original.get("track_metadata")).get("additional_info"))
        has_duration = info.get("duration_ms") is not None or info.get("duration") is not None
        normalized = (fields, has_duration and fields["duration_ms"] is None)
        expected = "kept"
        if not fields["user_id"] or fields["listened_at"] is None:
            expected = "missing user or timestamp"
        elif utc_cutoff(fields["listened_at"]) > cutoff:
            expected = "after snapshot cutoff"
        elif normalized in seen:
            expected = "exact duplicate"
        else:
            seen.append(normalized)
        actual = emitted.get(number, {})
        disposition = "kept" if actual else removed.get(number, "unaccounted")
        columns = ("listened_at", "duration_ms", "primary_artist_mbid")
        expected_values = tuple(fields[key] for key in columns)
        reason = expected
        # A recording MSID can recur across events. Match the source timestamp too.
        reference = SAMPLE_VALUES.get((fields["recording_msid"], str(original.get("timestamp"))))
        if expected == "kept" and reference:
            expected_values = reference
            reason = f"Keep with verified UTC time, duration {reference[1]} ms and primary artist ID."
        checks.append({
            "source_row": number, "original_timestamp": original.get("timestamp", original.get("listened_at")),
            "original_duration_seconds": info.get("duration"), "original_duration_ms": info.get("duration_ms"),
            "original_artist_mbids": json.dumps(info.get("artist_mbids")),
            "original_record_json": json.dumps(original, ensure_ascii=False, sort_keys=True),
            "expected_result_and_reason": reason, "actual_disposition": disposition,
            "actual_listened_at": actual.get("listened_at"), "actual_duration_ms": actual.get("duration_ms"),
            "actual_primary_artist_mbid": actual.get("primary_artist_mbid"),
            "matches_expected_disposition": disposition == expected,
            "matches_expected_values": tuple(actual.get(key) for key in columns) == expected_values if actual else None,
        })
    return checks


def utc_cutoff(value: str | datetime) -> datetime:
    when = datetime.fromisoformat(value.strip().replace("Z", "+00:00")) if isinstance(value, str) else value
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("as-of must include a timezone (for example, 2026-09-29T00:00:03Z)")
    return when.astimezone(timezone.utc)


def snapshot_cutoff(path: Path, as_of: str | datetime | None, month_end: datetime) -> tuple[datetime, str]:
    if as_of is not None:
        return utc_cutoff(as_of), "explicit"
    directories = [path.parent]
    if path.parent.parent.name == "listens":
        directories.append(path.parent.parent.parent)
    for directory in directories:
        metadata = directory / "END_TIMESTAMP"
        if metadata.is_file():
            return utc_cutoff(metadata.read_text(encoding="utf-8")), "END_TIMESTAMP"
    if path.resolve() in (DEFAULT_INPUT, PROJECT_DIR / "data_sample.jsonl"):
        return SEPTEMBER_CUTOFF, "ListenBrainz dump 2686 END_TIMESTAMP"
    return month_end - timedelta(microseconds=1), "reporting month end (fallback)"


def clean_file(input_path: Path, output_dir: Path, year: int, month: int,
               limit: int | None = None, as_of: str | datetime | None = None) -> None:
    if limit is not None and limit < 0:
        raise ValueError("limit must be nonnegative")
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".clean-", dir=output_dir) as staging:
        stage = Path(staging)
        _clean(input_path, stage, year, month, limit, as_of)
        publish_run(stage, output_dir)
    print(f"Outputs: {output_dir}")


def publish_run(stage: Path, output_dir: Path) -> None:
    """Serialize publishers and restore prior files on a failed replacement."""
    files = [*sorted(stage.glob("*.csv")), stage / "cleaning_manifest.json"]
    backups = stage / "previous"
    backups.mkdir()
    with closing(sqlite3.connect(output_dir / ".clean-publish.sqlite3", timeout=60)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        for item in files:
            previous = output_dir / item.name
            if previous.exists():
                os.link(previous, backups / item.name)
        published = []
        try:
            for item in files:
                item.replace(output_dir / item.name)
                published.append(item.name)
        except BaseException:
            for name in reversed(published):
                backup = backups / name
                if backup.exists():
                    backup.replace(output_dir / name)
                else:
                    (output_dir / name).unlink()
            raise


def _clean(input_path: Path, output_dir: Path, year: int, month: int,
           limit: int | None, as_of: str | datetime | None) -> None:
    month_start = datetime(year, month, 1, tzinfo=timezone.utc)
    month_end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    cutoff, cutoff_source = snapshot_cutoff(input_path, as_of, month_end)
    digest = hashlib.sha256()
    check_inputs = {}
    check_outputs = {}
    removed_checks = {}
    counts = {"input_lines": 0, "missing_user_or_time": 0, "exact_duplicates": 0,
              "future_listens": 0, "clean_rows": 0, "review_rows": 0}
    missing_before = {name: 0 for name in AUDIT_FIELDS}
    missing_after = {name: 0 for name in AUDIT_FIELDS}
    conversion_counts = {
        "timestamp": {"known": 0, "failed": 0},
        "duration": {"known": 0, "failed": 0},
    }
    duration_sources = {"source_seconds": 0, "source_milliseconds": 0}
    fallback_counts = {"artist_mbids": 0, "recording_mbid": 0}
    flag_counts = dict.fromkeys(FLAG_FIELDS, 0)
    text_counts = {name: {"changed": 0, "blank_to_missing": 0} for name in TEXT_SOURCE_FIELDS}
    text_examples = []
    invalid_mbid_values = 0
    artist_mbid_rows = 0
    source_valid_duration_ms = 0.0
    source_valid_duration_rows = 0

    with tempfile.TemporaryDirectory(prefix="listenbrainz-clean-") as temporary_dir:
        database_path = Path(temporary_dir) / "index.sqlite"
        connection = sqlite3.connect(database_path)
        connection.execute("""CREATE TABLE records (
            source_row INTEGER PRIMARY KEY, signature BLOB UNIQUE, user_id TEXT,
            listen_key TEXT, candidate_key TEXT, payload TEXT, duration_failed INTEGER
        )""")
        connection.execute("CREATE TABLE user_counts (user_id TEXT PRIMARY KEY, listens INTEGER NOT NULL)")
        connection.execute("CREATE TABLE final_users (user_id TEXT PRIMARY KEY)")
        connection.execute("CREATE TABLE final_artists (artist_mbid TEXT PRIMARY KEY)")
        connection.execute("CREATE TABLE final_artist_keys (artist_key TEXT PRIMARY KEY)")
        connection.execute("""CREATE TABLE artist_ids (
            artist_key TEXT, artist_mbid TEXT, PRIMARY KEY (artist_key, artist_mbid)
        ) WITHOUT ROWID""")
        total_duration_ms = 0.0
        known_duration_rows = 0
        difficult_sample = []
        ordinary_sample = []

        for source_row, original in iter_json_lines(input_path, limit, digest):
            counts["input_lines"] += 1
            row = normalize_record(source_row, original)
            timestamp_raw = original.get("timestamp", original.get("listened_at"))
            if timestamp_raw is not None:
                conversion_counts["timestamp"]["known"] += 1
                conversion_counts["timestamp"]["failed"] += int(row["listened_at"] is None)
            metadata = as_dict(original.get("track_metadata"))
            additional = as_dict(metadata.get("additional_info"))
            mapping = as_dict(metadata.get("mbid_mapping"))
            if mapping:
                fallback_counts["artist_mbids"] += int(bool(row["artist_mbids"]) and not valid_artist_ids(additional.get("artist_mbids")))
                fallback_counts["recording_mbid"] += int(bool(row["recording_mbid"]) and not valid_uuid(additional.get("recording_mbid")))
            duration_raw = additional.get("duration_ms")
            if duration_raw is None:
                duration_raw = additional.get("duration")
                if duration_raw is not None:
                    duration_sources["source_seconds"] += 1
            else:
                duration_sources["source_milliseconds"] += 1
            if duration_raw is not None:
                conversion_counts["duration"]["known"] += 1
                conversion_counts["duration"]["failed"] += int(row["duration_ms"] is None)
            if row["duration_ms"] is not None and 0 < row["duration_ms"] <= 7_200_000:
                source_valid_duration_ms += row["duration_ms"]
                source_valid_duration_rows += 1
            for column, source_field in TEXT_SOURCE_FIELDS.items():
                if source_field == "user_name":
                    original_text = original.get(source_field)
                else:
                    original_text = metadata.get(source_field)
                cleaned_text = row[column]
                if original_text is not None:
                    changed = str(original_text) != (cleaned_text or "")
                    text_counts[column]["changed"] += int(changed)
                    text_counts[column]["blank_to_missing"] += int(cleaned_text is None)
                    if changed and len(text_examples) < 10:
                        text_examples.append({
                            "source_row": source_row,
                            "column": column,
                            "before": str(original_text),
                            "after": cleaned_text,
                        })
            raw_ids = [original.get("recording_msid"), additional.get("recording_msid"),
                       additional.get("recording_mbid"), mapping.get("recording_mbid"),
                       *artist_id_values(additional.get("artist_mbids")), *artist_id_values(mapping.get("artist_mbids"))]
            invalid_mbid_values += sum(valid_uuid(value) is None for value in raw_ids if value is not None)
            for column in AUDIT_FIELDS:
                missing_before[column] += int(row[column] is None)
            if source_row in RECORD_CHECK_ROWS:
                check_inputs[source_row] = original
            if not row["user_id"] or not row["listened_at"]:
                counts["missing_user_or_time"] += 1
                if source_row in check_inputs:
                    removed_checks[source_row] = "missing user or timestamp"
                continue
            if datetime.fromisoformat(row["listened_at"].replace("Z", "+00:00")) > cutoff:
                counts["future_listens"] += 1
                if source_row in check_inputs:
                    removed_checks[source_row] = "after snapshot cutoff"
                continue

            payload = {key: value for key, value in row.items() if key != "source_row"}
            serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            duration_failed = duration_raw is not None and row["duration_ms"] is None
            signature = hashlib.sha256(bytes([duration_failed]) + serialized.encode("utf-8")).digest()
            identity = [row["user_id"], row["listened_at"]]
            listen_key = json.dumps([*identity, row["recording_msid"]]) if row["recording_msid"] else None
            candidate_key = None
            if row["artist_key"] and row["track_key"]:
                candidate_key = json.dumps([*identity, row["artist_key"], row["track_key"]], ensure_ascii=False)
            cursor = connection.execute(
                "INSERT OR IGNORE INTO records VALUES (?, ?, ?, ?, ?, ?, ?)",
                (source_row, signature, row["user_id"], listen_key, candidate_key, json.dumps(row, ensure_ascii=False),
                 duration_failed),
            )
            if cursor.rowcount == 0:
                counts["exact_duplicates"] += 1
                if source_row in check_inputs:
                    removed_checks[source_row] = "exact duplicate"
                continue

            connection.execute(
                "INSERT INTO user_counts VALUES (?, 1) ON CONFLICT(user_id) DO UPDATE SET listens = listens + 1",
                (row["user_id"],),
            )
            if counts["input_lines"] % 100_000 == 0:
                connection.commit()

        connection.commit()
        # Keep only repeated keys in the lookup tables. NULL represents an incomplete key.
        for key in ("listen_key", "candidate_key"):
            connection.execute(f"""CREATE TABLE repeated_{key} AS
                SELECT {key}, COUNT(*) AS occurrences FROM records
                WHERE {key} IS NOT NULL GROUP BY {key} HAVING COUNT(*) > 1""")
            connection.execute(f"CREATE UNIQUE INDEX idx_{key} ON repeated_{key} ({key})")
        user_count = connection.execute("SELECT COUNT(*) FROM user_counts").fetchone()[0]
        heavy_threshold = None
        if user_count:
            percentile_position = max(0, math.ceil(0.995 * user_count) - 1)
            heavy_threshold = connection.execute(
                "SELECT listens FROM user_counts ORDER BY listens LIMIT 1 OFFSET ?",
                (percentile_position,),
            ).fetchone()[0]

        def output_rows() -> Iterator[dict[str, Any]]:
            nonlocal total_duration_ms, known_duration_rows, artist_mbid_rows
            cursor = connection.execute(
                "SELECT records.payload, repeated_listen_key.occurrences, repeated_candidate_key.occurrences, "
                "user_counts.listens, records.duration_failed FROM records "
                "LEFT JOIN repeated_listen_key USING (listen_key) "
                "LEFT JOIN repeated_candidate_key USING (candidate_key) "
                "JOIN user_counts USING (user_id) ORDER BY records.source_row"
            )
            for payload, key_conflict, candidate_count, user_listens, duration_failed in cursor:
                row = json.loads(payload)
                listened = datetime.fromisoformat(row["listened_at"].replace("Z", "+00:00"))
                duration = row["duration_ms"]
                row.update({
                    "flag_key_conflict": bool(key_conflict),
                    "flag_outside_month": not month_start <= listened < month_end,
                    "flag_future": False,
                    "flag_bad_duration": bool(duration_failed) or (duration is not None and (duration <= 0 or duration > 7_200_000)),
                    "flag_heavy_user": heavy_threshold is not None and user_listens > heavy_threshold,
                    "flag_suspected_duplicate": bool(candidate_count),
                    "flag_non_artist": row["artist_key"] is None or row["artist_key"] in NON_ARTIST_KEYS,
                })
                for flag in FLAG_FIELDS:
                    flag_counts[flag] += int(row[flag])
                if row["source_row"] in check_inputs:
                    check_outputs[row["source_row"]] = row
                counts["clean_rows"] += 1
                for column in AUDIT_FIELDS:
                    missing_after[column] += int(row[column] is None)
                connection.execute("INSERT OR IGNORE INTO final_users VALUES (?)", (row["user_id"],))
                if row["primary_artist_mbid"]:
                    artist_mbid_rows += 1
                    connection.execute("INSERT OR IGNORE INTO final_artists VALUES (?)", (row["primary_artist_mbid"],))
                    if row["artist_key"]:
                        connection.execute("INSERT OR IGNORE INTO artist_ids VALUES (?, ?)",
                                           (row["artist_key"], row["primary_artist_mbid"]))
                if row["artist_key"]:
                    connection.execute("INSERT OR IGNORE INTO final_artist_keys VALUES (?)", (row["artist_key"],))
                if duration is not None and 0 < duration <= 7_200_000:
                    total_duration_ms += duration
                    known_duration_rows += 1
                if any(row[field] for field in REVIEW_FLAGS):
                    counts["review_rows"] += 1
                    if len(difficult_sample) < 50:
                        difficult_sample.append(row.copy())
                else:
                    rank = hashlib.sha256(str(row["source_row"]).encode("ascii")).hexdigest()
                    if len(ordinary_sample) < 50 or rank < ordinary_sample[-1][0]:
                        ordinary_sample.append((rank, row.copy()))
                        ordinary_sample.sort(key=lambda item: item[0])
                        del ordinary_sample[50:]
                yield row

        def write_outputs() -> None:
            clean_path = output_dir / "listens_clean.csv"
            review_path = output_dir / "needs_review.csv"
            with clean_path.open("w", newline="", encoding="utf-8") as clean_file, review_path.open(
                "w", newline="", encoding="utf-8"
            ) as review_file:
                clean_writer = csv.DictWriter(clean_file, fieldnames=FIELDS)
                review_writer = csv.DictWriter(review_file, fieldnames=[*FIELDS, "review_reasons"])
                clean_writer.writeheader()
                review_writer.writeheader()
                for row in output_rows():
                    clean_writer.writerow(row)
                    reasons = [flag for flag in REVIEW_FLAGS if row[flag]]
                    if reasons:
                        review_writer.writerow({**row, "review_reasons": "|".join(reasons)})
            review_slots = max(25, 50 - len(ordinary_sample))
            selected_sample = difficult_sample[:review_slots]
            selected_sample.extend(row for _, row in ordinary_sample[:50 - len(selected_sample)])
            selected_sample.sort(key=lambda row: row["source_row"])
            write_csv(output_dir / "sample_50_rows.csv", iter(selected_sample), FIELDS)

        write_outputs()

        flag_counts["flag_future"] = counts["future_listens"]
        duplicate_rows = connection.execute(
            "SELECT COALESCE(SUM(occurrences), 0), COUNT(*) FROM repeated_listen_key"
        ).fetchone()
        candidate_rows, candidate_groups = connection.execute(
            "SELECT COALESCE(SUM(occurrences), 0), COUNT(*) FROM repeated_candidate_key"
        ).fetchone()
        ambiguous_names = connection.execute("""
            SELECT artist_key, COUNT(*) AS n FROM artist_ids GROUP BY artist_key
            HAVING COUNT(*) > 1 ORDER BY n DESC, artist_key""")
        ambiguous_count = write_csv(output_dir / "artist_identity_review.csv",
                                    ({"artist_key": key, "distinct_primary_mbids": n} for key, n in ambiguous_names),
                                    ["artist_key", "distinct_primary_mbids"])
        if counts["input_lines"] != sum(counts[name] for name in
                ("missing_user_or_time", "future_listens", "exact_duplicates", "clean_rows")):
            raise ValueError("Raw and retained event counts do not reconcile")
        if flag_counts["flag_suspected_duplicate"] != candidate_rows:
            raise ValueError("Suspected duplicate flags and group counts do not reconcile")
        write_csv(
            output_dir / "cleaning_summary.csv",
            iter([
                {"step": "input lines read", "rows": counts["input_lines"]},
                {"step": "rows missing user or timestamp", "rows": counts["missing_user_or_time"]},
                {"step": "exact duplicate rows removed", "rows": counts["exact_duplicates"]},
                {"step": "future listens removed", "rows": counts["future_listens"]},
                {"step": "clean rows written", "rows": counts["clean_rows"]},
                {"step": "rows needing review", "rows": counts["review_rows"]},
            ]),
            ["step", "rows"],
        )
        write_csv(
            output_dir / "data_quality_flags.csv",
            iter({"flag": name, "rows_flagged": amount} for name, amount in flag_counts.items()),
            ["flag", "rows_flagged"],
        )

        type_rows = [
            {"column": "timestamp", "conversion": "Unix seconds to UTC ISO-8601", **conversion_counts["timestamp"], "source_seconds": "", "source_milliseconds": ""},
            {"column": "duration", "conversion": "duration seconds to milliseconds or preserve duration_ms", **conversion_counts["duration"], **duration_sources},
            {"column": "MBID fields", "conversion": "validate UUID shape and lowercase valid IDs", "known": "not separately typed", "failed": invalid_mbid_values, "source_seconds": "", "source_milliseconds": ""},
        ]
        write_csv(output_dir / "type_conversion_log.csv", iter(type_rows), ["column", "conversion", "known", "failed", "source_seconds", "source_milliseconds"])
        write_csv(
            output_dir / "text_standardization_log.csv",
            iter({"column": name, **values} for name, values in text_counts.items()),
            ["column", "changed", "blank_to_missing"],
        )
        write_csv(
            output_dir / "text_before_after.csv", iter(text_examples),
            ["source_row", "column", "before", "after"],
        )
        missing_reasons = {
            "user_id": "Required for listener-level analysis; rows missing it are dropped.",
            "listened_at": "Required for time-based analysis; rows with invalid or missing timestamps are dropped.",
            "recording_msid": "Retained as missing; listen may still be valid but cannot be recording-keyed.",
            "recording_mbid": "Retained as missing; external recording enrichment is unavailable.",
            "artist_mbids": "Retained as missing; artist name remains available when present.",
            "primary_artist_mbid": "Retained as missing; artist-name grouping remains available.",
            "duration_ms": "Retained as missing; excluded from duration totals and averages.",
        }
        write_csv(
            output_dir / "missing_value_audit.csv",
            iter({
                "column": name,
                "missing_before": missing_before[name],
                "missing_after": missing_after[name],
                "handling": missing_reasons.get(name, "Retained as missing unless required user or timestamp is absent."),
            } for name in AUDIT_FIELDS),
            ["column", "missing_before", "missing_after", "handling"],
        )
        write_csv(
            output_dir / "duplicate_audit.csv",
            iter([
                {"duplicate_type": "exact normalized duplicate rows", "count": counts["exact_duplicates"], "handling": "Remove later copies; first source row is retained."},
                {"duplicate_type": "rows participating in repeated listen keys", "count": duplicate_rows[0], "handling": "Keep; repeated user_id + listened_at + recording_msid can describe repeated submissions or plays."},
                {"duplicate_type": "distinct repeated listen keys", "count": duplicate_rows[1], "handling": "Review separately from exact duplicates."},
                {"duplicate_type": "rows in conflicting listen keys", "count": duplicate_rows[0], "handling": "Keep and flag because normalized content differs."},
                {"duplicate_type": "suspected duplicate groups", "count": candidate_groups, "handling": "Group by listener, UTC timestamp, artist key and track key. Keep all rows."},
                {"duplicate_type": "suspected duplicate rows", "count": candidate_rows, "handling": "Flag every member of a repeated name-based event key."},
                {"duplicate_type": "excess rows if one per suspected group", "count": candidate_rows - candidate_groups, "handling": "Sensitivity count only."},
                {"duplicate_type": "conflicting listen keys", "count": duplicate_rows[1], "handling": "Keep and flag because normalized content differs."},
            ]),
            ["duplicate_type", "count", "handling"],
        )
        write_csv(output_dir / "cleaning_decision_log.csv", iter(DECISION_LOG), ["rule", "reason", "check"])
        write_csv(
            output_dir / "merge_audit.csv",
            iter([{"status": "Not applicable", "reason": "This cleaning workflow does not merge an external artist or recording table.", "rows_before": "", "rows_after": "", "unmatched_keys": ""}]),
            ["status", "reason", "rows_before", "rows_after", "unmatched_keys"],
        )
        artist_missing_rows = counts["clean_rows"] - artist_mbid_rows
        metric_rows = [
            {"metric": "total cleaned listens", "records": counts["clean_rows"], "denominator_or_note": "One row per retained listen event."},
            {"metric": "valid known listening time before cleaning (hours)", "records": round(source_valid_duration_ms / 3_600_000, 3), "denominator_or_note": f"Source valid durations before required-field, duplicate, and future-row removals; denominator rows={source_valid_duration_rows}."},
            {"metric": "listens with primary artist MBID", "records": artist_mbid_rows, "denominator_or_note": "Count of cleaned listen rows with a valid primary artist MBID."},
            {"metric": "listens without primary artist MBID", "records": artist_missing_rows, "denominator_or_note": "Kept as an explicit missing-artist group."},
            {"metric": "listens with valid known duration", "records": known_duration_rows, "denominator_or_note": "Nonmissing durations > 0 and <= 7,200,000 ms; implausible and missing values are excluded from time totals."},
            {"metric": "distinct users", "records": connection.execute("SELECT COUNT(*) FROM final_users").fetchone()[0], "denominator_or_note": "Distinct user_id among cleaned listens."},
            {"metric": "distinct artists by MBID", "records": connection.execute("SELECT COUNT(*) FROM final_artists").fetchone()[0], "denominator_or_note": "Distinct nonmissing primary_artist_mbid; not distinct display names."},
            {"metric": "distinct artist name keys", "records": connection.execute("SELECT COUNT(*) FROM final_artist_keys").fetchone()[0], "denominator_or_note": "Distinct case-folded, whitespace-normalized artist_name; includes artists without MBIDs but may conflate or split ambiguous names."},
            {"metric": "valid known total listening time (hours)", "records": round(total_duration_ms / 3_600_000, 3), "denominator_or_note": "Sum of valid duration_ms divided by 3,600,000; missing and flagged durations excluded."},
        ]
        write_csv(output_dir / "metric_counts.csv", iter(metric_rows), ["metric", "records", "denominator_or_note"])

        record_check_rows = record_checks(check_inputs, check_outputs, removed_checks, cutoff)
        write_csv(
            output_dir / "record_checks.csv", iter(record_check_rows),
            ["source_row", "original_timestamp", "original_duration_seconds", "original_duration_ms", "original_artist_mbids", "original_record_json", "expected_result_and_reason", "actual_disposition", "actual_listened_at", "actual_duration_ms", "actual_primary_artist_mbid", "matches_expected_disposition", "matches_expected_values"],
        )
        connection.close()

    manifest = {
        "input_file": input_path.name, "input_bytes": input_path.stat().st_size,
        "sha256_read_bytes": digest.hexdigest(), "line_limit": limit,
        "as_of_utc": cutoff.isoformat(), "cutoff_source": cutoff_source,
        "reporting_month": f"{year:04d}-{month:02d}", "counts": counts,
        "fallback_input_rows": fallback_counts, "review_flags": REVIEW_FLAGS,
        "heavy_user_threshold_exclusive": heavy_threshold,
        "suspected_duplicate_groups": candidate_groups, "artist_keys_with_multiple_primary_mbids": ambiguous_count,
    }
    (output_dir / "cleaning_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Read {counts['input_lines']:,} records; wrote {counts['clean_rows']:,} clean rows.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="Input JSON-lines dump")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT, help="Directory for CSV outputs")
    parser.add_argument("--year", type=int, default=2026, help="Year represented by the 9.listens sample")
    parser.add_argument("--month", type=int, default=9, choices=range(1, 13), help="Month represented by the input")
    parser.add_argument("--as-of", type=utc_cutoff, help="Inclusive ISO-8601 snapshot cutoff with timezone")
    parser.add_argument("--limit", type=int, help="Process only the first N source lines (for a preview)")
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    if not arguments.input.is_file():
        sys.exit(f"Input file not found: {arguments.input}")
    clean_file(arguments.input, arguments.output_dir, arguments.year, arguments.month, arguments.limit, arguments.as_of)
