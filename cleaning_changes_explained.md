# How we clean listening records and what changed

Both versions kept all **5,022,599 listening records** in the September release. The biggest change is what a person needs to check. The earlier version sent **96.5%** of records for review. The revised version sends **3.5%** and gives a reason for each one. [Earlier results](submission_evidence/cleaning_summary.csv) · [Revised results](cleaning_evidence/september_2026/cleaning_summary.csv)

We start with one record per reported play. Both versions tidy up names so an extra space does not split one artist into two. They remove exact copies and records missing a listener or a usable time. When the evidence is uncertain, we keep the play and explain what needs checking.

## One song, two entries

On September 27, the same listener appears twice playing “I’ve Been Around” by The Animals at exactly the same second. The two entries carry different recording IDs. The earlier version kept both. The revised version also keeps both and flags the pair. The title and time suggest a possible double count, but the entries could refer to different recordings. Either way, they represent one listener. The uncertainty affects the play count.

This example comes from source rows 137 and 4,419. Across the full release, the new check found **86,597 groups** worth a second look. [Cleaned sample, including row 137](cleaning_evidence/september_2026/cleaned_sample.csv) · [Duplicate counts](cleaning_evidence/september_2026/duplicate_audit.csv)

## How the two versions handle common cases

| When this happens | Earlier version from the team’s main branch | Revised version on this branch |
| --- | --- | --- |
| A music ID is missing from its usual place | Read IDs from one place. A missing artist ID sent the listen for review. | Checks a second place in the same record. This recovered artist IDs for 950 listens and recording IDs for 955 listens. A missing artist ID alone no longer sends a listen for review. |
| An artist is listed as `[unknown artist]` | Recognized several unknown labels, but missed this spelling in brackets. | Keeps the listen in the overall total and leaves the placeholder out of artist comparisons. Also lists names linked to several artist IDs for a person to check. |
| A listen has a date after the data collection ended | Checked whether the date was later than the day someone ran the cleaning. | Uses the date and time the collection closed. Running the check next month gives the same answer. Every September record passed this check. |
| Someone listened very often, or a play occurred outside September | Either condition put the record on the review list. | Counts these patterns separately. Review focuses on possible double counts, conflicting entries, unusual song lengths, and unclear artist names. |

The team had already written down the backup-ID and collection-date rules. This branch puts both into practice. The comparison uses the cleaner in the last pulled version of `main` (`e9d5d8e`) and the revised September run (`a200bae`). [Team’s original decisions](https://github.com/justin-tang02/dso576-project/blob/e9d5d8e2a5c722439107e6747556b7d681e5e4b7/docs/DATA_DECISIONS.md) · [Full cleaning method](new_clean_method.md)
