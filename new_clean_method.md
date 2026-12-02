# ListenBrainz event cleaning and validation

This workflow prepares individual listening events for artist reach, listening depth, and repeat-listening analysis. One row represents one submitted listen. In September dump 2686, all **5,022,599 events** passed the required-field, snapshot-time, and exact-duplicate checks. A further **175,762 events (3.50%)** met at least one review rule. They remain in the cleaned data.

The September release contains historical submissions dating back to 2005. The analysis window runs from September 1 through September 28, 2026, in UTC. The October event file was unavailable for this run. The results below cover September. The dashboard's two-snapshot ranking would require cleaning the October events and rebuilding the matched-listener panel. [September run manifest](cleaning_evidence/september_2026/cleaning_manifest.json)

## How an event moves through the cleaner

| Step | Rule | Effect on analysis |
| --- | --- | --- |
| 1. Identify the input | Read JSON lines in source order. Record the input name, byte size, SHA-256 of the bytes read, line limit, reporting month, and inclusive UTC cutoff. | A reviewer can distinguish a full run from a preview and identify the source release. |
| 2. Validate the event | Require a populated user ID and a usable Unix timestamp. Convert the time to UTC. Reject events after the snapshot cutoff before computing listener activity. | Replaying a snapshot later produces the same time boundary. Older events remain available as observed listening history. |
| 3. Standardize names and IDs | Trim and collapse whitespace for display. Apply Unicode NFKC normalization and case folding for artist and track grouping keys. Read valid MusicBrainz IDs from `additional_info`, then try `mbid_mapping` separately for artist and recording IDs. Preserve the credited artist ID list in source order. | Artists can still be grouped by their credited names when IDs are missing. The first valid artist ID is a primary-ID attribute. Names alone never create a MusicBrainz match. |
| 4. Check event identity | Remove later copies of an identical normalized event. Flag retained rows that share a complete listener, timestamp, and recording MSID key. Independently flag groups with the same listener, exact UTC timestamp, normalized artist name, and normalized track name. | A candidate group may contain multiple recording versions. Every candidate remains available for inspecting metadata and testing how the grouping would change play counts. |
| 5. Check durations and credits | Prefer `duration_ms`. Otherwise convert seconds to milliseconds. Flag supplied values that fail conversion, are zero or negative, or exceed two hours. Flag missing and known placeholder artist credits, including `[unknown artist]` and `[object object]`. | Cleaned events retain the duration and artist flags. Duration totals use valid known durations. Artist-level analyses exclude non-artist credits. A separate identity audit lists names associated with multiple primary artist IDs. |
| 6. Separate manual review from coverage | Queue events with a suspected duplicate, conflicting recording key, invalid duration, or non-artist credit. Write the applicable reasons on each row. Count out-of-month events, heavy-listener events, and missing MBIDs separately. A heavy listener exceeds the nearest-rank 99.5th percentile of retained event counts across this snapshot. | The queue focuses on questions a reviewer can resolve. An artist can have meaningful listening activity even when the source supplies no MBID. |

An explicit `--as-of` takes precedence over dump metadata. For an extracted dump the cleaner reads `END_TIMESTAMP` next to the input or above the standard `listens/YYYY/` layout. The repository's September input and sample use the recorded cutoff **2026-09-29 00:00:03.285257 UTC**. A standalone file with no known cutoff uses the end of the requested reporting month and records that fallback. Supply the actual cutoff when cleaning another snapshot. [Cleaning implementation](clean_listens.py) · [Artist key rules](analysis/keys.py)

## September results

| Check | Verified result | Interpretation |
| --- | ---: | --- |
| Retained events / input events | 5,022,599 / 5,022,599 | All rows reconcile. No required-field, cutoff, or exact-duplicate removals occurred. |
| Distinct listeners in the full dump | 24,625 | Includes listeners with historical events. |
| Suspected duplicate groups / events | 86,597 / 173,564 | Counting one event per group would reduce the full-dump total by 86,967. This is a sensitivity calculation. |
| Artist / recording IDs recovered from fallback | 950 / 955 events | The two fields are counted separately and can occur on the same event. |
| Events with a primary artist MBID | 222,390 | Name-based grouping preserves coverage for the other 4,800,209 events. |
| Names linked to multiple primary MBIDs | 491 | These names are candidates for identity review. A count above one can also reflect collaborations or inconsistent source metadata. |
| Invalid durations / non-artist credits | 316 / 1,944 events | Flags may overlap with other review reasons. |
| Actionable review queue | 175,762 events | The earlier September run queued 4,847,510 events, largely because missing MBIDs or context flags also triggered review. |

The published sample includes 50 actual cleaned events with source-row references, musical metadata, and quality flags. It deliberately includes review cases, so review prevalence should be calculated from the full-run counts. Listener IDs and usernames are omitted from the branch sample. [Cleaned sample](cleaning_evidence/september_2026/cleaned_sample.csv) · [Flag counts](cleaning_evidence/september_2026/data_quality_flags.csv) · [Duplicate sensitivity](cleaning_evidence/september_2026/duplicate_sensitivity.csv) · [Artist identity review](cleaning_evidence/september_2026/artist_identity_review.csv)

## What the September window can support

The window contains **1,415,262 listens**. September 28 accounts for **1,329,176 (93.92%)**. Counting one event per suspected duplicate group within the window would reduce the total by **86,703 (6.13%)**. Artist reach and play-count-based depth answer different questions, so preserve event-level flags when comparing them.

For an entry track, an eligible listener must first be observed with the artist early enough to allow seven days of follow-up. Across **205,861 artist–track pairs** in the rebuilt all-listener aggregates, the largest eligible group had **two listeners**. No pair reached the artist detail page's five-listener display threshold. The September data support counts of first observed tracks. A comparison of track-level return rates requires more follow-up observations. [Daily coverage](cleaning_evidence/september_2026/daily_coverage.csv) · [Window and entry-track checks](cleaning_evidence/september_2026/validation.json)

## Reproduce the run

From the repository root, install the dependencies in a Python environment. Python 3.13 was used for the verified run. The repository sample provides a quick check without the full dump.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python clean_listens.py --input data_sample.jsonl --output-dir outputs/sample_check
```

For the full September build, place the original dump at `9.listens` in the project root. Its SHA-256 is `54cfe730df6eaf3aac9dd16421a262f96fd69887a6216658c699ec738bb75fcb`.

```sh
python clean_listens.py --input 9.listens --year 2026 --month 9 --output-dir outputs/september_cleaning/cleaned
python prepare_analysis_data.py --input outputs/september_cleaning/cleaned/listens_clean.csv --output outputs/september_cleaning/listens.parquet
python build_aggregates.py --listens outputs/september_cleaning/listens.parquet --out outputs/september_cleaning/aggregates
python verify_cleaning.py --run-dir outputs/september_cleaning --output-dir outputs/september_cleaning/evidence
```

The full CSV under `outputs/september_cleaning/cleaned/` includes event identifiers, original source-row numbers, durations, and review flags. The smaller Parquet at `outputs/september_cleaning/listens.parquet` contains the typed analysis columns. Historical inputs that predate the two new flags receive nulls for those flags, meaning the checks were unavailable. The converter validates the staged Parquet row count before replacing any previous file.

The verification script independently rebuilds duplicate groups from Parquet columns, compares the flag on every event, reconciles full and window totals, and measures entry-track follow-up coverage. The branch contains the resulting [compact evidence directory](cleaning_evidence/september_2026/). The full event files are local build products. [Conversion](prepare_analysis_data.py) · [Verification](verify_cleaning.py) · [Regression tests](tests/test_cleaning.py)
