---
name: artist-attribution-cleaning
description: Identify, correct, and validate artist attribution issues in ListenBrainz data.
---

# Artist Attribution Cleaning

## Purpose

Address Phase 3 instructor feedback regarding collaborating
artists being treated as a single artist in the Emerging
Artist Exposure dashboard.

## Outputs

- Assessment of individual artist ID and name coverage.
- Recommended cleaning approach with supporting evidence.
- Updated processing scripts and affected datasets.
- Before and after comparisons of artist attribution.
- Independent calculation checks and automated tests.
- Documentation of unresolved attribution issues.

## Rules

- Prioritize unique artist IDs and structured artist metadata.
- Do not assume IDs from different platforms are interchangeable.
- Do not blindly split artist names based on punctuation.
- Preserve legitimate band names.
- Avoid double-counting unique listeners within each artist.
- Apply consistent cleaning rules to both snapshots.
- Preserve the existing scoring methodology, dashboard
  functionality, and layout.
- Preserve the original datasets.
- Flag ambiguous records rather than guessing.
- Limit changes to artist identification and attribution.
- Present findings and recommendations before making edits.
- Wait for human approval before implementing changes.
- Independently verify calculations after implementation.
- Do not commit, push, or deploy without approval.

## Tools

- Python
- Pandas
- Terminal
- pytest
- Repository inspection

## Sources

- September dataset: repository-root `9.listens` (September 29 incremental dump)
- October dataset: ~/Downloads/10.listens
- Existing data processing scripts
- Existing processed Parquet files
- Dashboard source code in app_final/
- PHASE5_ACTION_LIST.md
- Phase 3 instructor feedback
