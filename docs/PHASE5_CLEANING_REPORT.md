# Phase 5 artist attribution cleaning

## Instructor feedback and decision

The instructor identified collaborations appearing as single artists in the Emerging Artist Exposure dashboard. The current investigation used the artist-attribution-cleaning skill and [Phase 5 action list](../PHASE5_ACTION_LIST.md). The approved approach prioritizes verified MusicBrainz artist IDs and structured individual names, uses one attribution policy across snapshots, and preserves punctuation within names.

The original proposal included a manually reviewed table for sparse records. The approved revision uses reusable mappings learned from the source metadata. The resolver learns credits from explicit artist ID/name pairs and reuses compatible credits for the same recording MBID. For records with sparse metadata, it can also reuse an exact normalized track and submitted-credit combination when the observed paired credits agree. That lookup excludes observed solo labels from its index. The build required no manually supplied mappings.

## Source investigation

The repository-root `9.listens` is the documented September source for the dashboard. Its SHA-256 is `54cfe730df6eaf3aac9dd16421a262f96fd69887a6216658c699ec738bb75fcb`. The earlier `~/Downloads/9.listens` ends September 16 UTC and contains no September 28 listens. October uses `~/Downloads/10.listens`. The skill now points to the repository-root September file.

| Raw file | Listen rows | At least one submitted artist MBID | Structured names | Multiple distinct submitted artist MBIDs | Multiple structured names |
| --- | ---: | ---: | ---: | ---: | ---: |
| Repository `9.listens` | 5,022,599 | 221,440 | 513,774 | 15,946 | 64,295 |
| `~/Downloads/10.listens` | 5,509,947 | 195,805 | 533,833 | 17,642 | 71,946 |
| Earlier `~/Downloads/9.listens` | 3,979,431 | 180,992 | 461,640 | 16,796 | 61,803 |

The table measures `track_metadata.additional_info` across the raw files. On the two scoring dates, before panel filtering, structured names covered 37.5% of September 28 listens and 38.1% of October 27 listens. Multiple distinct MBIDs accompanied by complete name arrays of the same size covered 0.84% and 0.93%, respectively. The additional `track_metadata.mbid_mapping.artists` field explicitly associates an MBID and credited name on 950 dashboard-source September rows and 1,158 October rows.

- **“Sunflower”** supplies individual credits for Post Malone and Swae Lee. Some enriched rows list only Post Malone in the submitted display field. The old rankings had separate entries for the comma and ampersand spellings of the collaboration.
- **“Fortnight”** has records with a shared recording MBID and either a partial Taylor Swift credit or a full Taylor Swift and Post Malone credit. **“exile”** includes credit evidence for Taylor Swift and Bon Iver in ID-only and name-only forms. **“Florida!!!”** identifies Taylor Swift and Florence + the Machine as separate artists.
- **Earth, Wind & Fire**, **Tyler, The Creator**, **AC/DC**, and **Florence + the Machine** each appear with one structured artist name and one MBID. The resolver keeps these names intact.

## Implementation and alternatives

`analysis/attribution.py` resolves credits before artist aggregation. For artist IDs with observed names, it selects the most frequently observed credited name and uses a deterministic tie break. When the same normalized name is associated with more than one verified MBID, the MBID disambiguates ID-backed grouping keys. Structured names can supply credits when IDs are absent. Partial recording credits can reuse a compatible fuller credit. Incompatible credits and mismatched arrays retain their source label if the available evidence cannot resolve the artist list. Spotify identifiers remain outside the MusicBrainz identity mapping.

`build_attribution.py` writes sparse, reproducible credit overrides keyed by original line number, one file per snapshot. V3 period metrics and the September artist aggregates read those overrides. September listener segments and daily totals still use original event rows. The V3 matched cohort is selected before expanding credits. The implementation retains the existing filters on original non-artist labels, scoring dates, ranking weights, score formulas, and eligibility thresholds. A listen can count for each credited artist, and each listener counts once per artist per period.

Using only metadata on the individual listen would require fewer lookups but would leave demonstrated incomplete records unresolved. A general MusicBrainz recording-credit enrichment pass could increase coverage, with more matching and review work. Delimiter rules were rejected because the same characters appear inside valid artist names.

## Before and after

Listener counts below are from the matched V3 panel. Ranks are positions in the score file. A dash indicates the row fell outside the existing eligibility rules.

| Artist or submitted credit | September listeners | October listeners | Recurring listeners | Rank |
| --- | ---: | ---: | ---: | ---: |
| Post Malone | 150 → 206 | 150 → 213 | 32 → 41 | 1,596 → — |
| Swae Lee | 6 → 65 | 1 → 55 | 0 → 4 | — → 8,855 |
| Taylor Swift | 531 → 532 | 380 → 382 | 169 → 169 | — → — |
| Bon Iver | 57 → 69 | 63 → 82 | 8 → 10 | 1,681 → 1,440 |
| Florence + the Machine | 143 → 152 | 143 → 159 | 27 → 28 | 1,606 → 859 |
| Post Malone, Swae Lee | 21 → 7 | 13 → 4 | 3 → 2 | 7,145 → — |
| Post Malone & Swae Lee | 12 → 2 | 10 → 2 | 1 → 0 | 6,682 → — |
| Taylor Swift, Post Malone | 5 → 3 | 6 → 1 | 0 → 0 | 5,025 → — |
| AC/DC | 210 → 210 | 212 → 212 | 43 → 43 | — → — |
| Earth, Wind & Fire | 93 → 94 | 72 → 75 | 8 → 8 | 6,868 → 7,974 |
| Tyler, The Creator | 245 → 294 | 262 → 294 | 63 → 77 | — → — |

Post Malone crossed the October ceiling of 200 listeners. Swae Lee gained enough listeners to qualify. The number of V3 artist rows changed from 222,983 to 208,668, and the number eligible for scoring rose from 7,929 to 9,333. Frontierer previously led at 94.7. The new leader is (G)I‐DLE at 94.9, followed by Nsqk at 94.7 and Frontierer at 94.6.

| Coverage measure | Before | After |
| --- | ---: | ---: |
| Matched V3 listeners | 17,827 | 17,827 |
| September matched-panel source listens | 1,129,670 | 1,129,670 |
| October matched-panel source listens | 1,065,737 | 1,065,737 |
| September matched-panel artist-credit rows | 1,129,197 | 1,203,978 |
| October matched-panel artist-credit rows | 1,065,737 | 1,142,130 |
| September 1–28 source listens | 1,415,262 | 1,415,262 |
| September 1–28 source listeners | 24,618 | 24,618 |
| September 1–28 distinct artist keys | 166,127 | 158,044 |
| September 1–28 source listens linked to at least one artist MBID | 15.01% | 29.83% |

Across the full raw files, the resolver found multiple artists on 78,345 September and 87,763 October listens. The exact track-and-credit lookup was used on 11,161 September and 13,099 October listens. There were 39,958 September and 35,803 October rows with unresolved or insufficient structured evidence. Those counts include historical and out-of-panel rows.

## Validation

- The V3 period builder, run with attribution disabled, reproduced every existing metric value for all 222,983 original artist keys.
- An independent event-level tally used the original September input rows, October raw listens, and emitted credit assignments. It reproduced the V3 cohort and source-listen totals, plus the September and October listener counts, recurrence, listen counts, depth, retention, and top-listener share for representative artists. It independently recomputed scores of 23.2 for Swae Lee, 67.9 for Bon Iver, and 94.9 for (G)I‐DLE. The full eligible artist-key set matched the existing thresholds.
- Independent September checks reproduced Swae Lee’s 125 listens, 83 unique listeners, 83 new listeners, and 32 entry tracks. The artist’s listener segments summed to 83. Separate submission titles for “Sunflower” remain distinct track keys under the existing track policy.
- Every regenerated Parquet preserved its existing Arrow schema. The staged daily coverage and segment-user tables matched the originals exactly, so the repository copies were retained. The original source files and demo data were preserved.
- Local Streamlit AppTest checks passed for all four tabs, Swae Lee search and detail selection, Earth, Wind & Fire search, the maximum-listener filter, a no-results search, and an empty artist comparison. The local checks passed under Streamlit 1.66.1.
- The automated suite passed 17 tests covering the existing analysis and the new credit handling, including recording and exact-credit reuse, punctuation, ambiguous metadata, and deduplicated listener counts.

## Reproduction

Run from the repository root in an environment with pandas and PyArrow. The Phase 5 artifact run used the existing 5,022,599-row September processed table in the sibling rebuild directory. To recreate that input locally, run the cleaning and preparation stages first. Keep both raw snapshots available until after building the credit overrides.

```sh
python clean_listens.py --input 9.listens --year 2026 --month 9
python prepare_analysis_data.py
python build_attribution.py --sep 9.listens --oct ~/Downloads/10.listens --out outputs/phase5_credits
python build_aggregates.py --credits outputs/phase5_credits/sep_credits.parquet --out outputs/phase5_aggregates
python build_v3_periods.py --oct ~/Downloads/10.listens --credits outputs/phase5_credits
python score_v3.py
python -m pytest -q
```

Compare the staged daily coverage and segment-user tables to the existing copies. Update the four artist-level aggregate Parquets and manifest from the staged directory. Credit overrides use source line numbers and must be rebuilt if the raw input files are replaced or reordered.

## Remaining limitations

Some submitted credit strings lack enough evidence to resolve all collaborators. The three example composite entries still exist as unresolved rows in the detailed period metrics, although they no longer qualify for the shortlist. A recording MBID can be absent, inconsistent, or supplied with partial credits. Exact track-and-credit evidence can miss spelling or version variants and assumes the same observed credit applies to identically submitted rows. Name-only records can remain ambiguous when multiple artists share a name. Structured evidence certifies a submitted credit assignment within these data and does not independently establish that every client supplied the complete recording credit. Results describe the matched panel and the two sampled days.
