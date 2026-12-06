import pandas as pd
import pytest

from analysis.attribution import Resolver
from analysis.load import attributed_rows
from build_v3_periods import period_metrics

A = "20244d07-534f-4eff-b4d4-930878889970"
B = "5fee3020-513b-48c2-b1f7-4681b01db0c6"
C = "535afeda-2538-435d-9dd1-5e10be586774"
RECORDING = "8e857bc8-4214-42b5-878a-c00567a9a3d1"


def metadata(raw, names=(), ids=(), recording=None, track="Florida!!!"):
    return {"artist_name": raw, "track_name": track, "additional_info": {
        "artist_names": list(names), "artist_mbids": list(ids), "recording_mbid": recording,
    }}


def resolved(*observations):
    resolver = Resolver()
    for row in observations:
        resolver.observe(row)
    resolver.finish()
    return resolver


def test_reusable_collaboration_evidence():
    raw = "Taylor Swift feat. Florence + the Machine"
    both = metadata(raw, ["Taylor Swift", "Florence + the Machine"], [A, B], RECORDING)
    partial = metadata("Taylor Swift", ["Taylor Swift"], [A], RECORDING)
    resolver = resolved(both, partial)
    cases = [both, partial, metadata(raw), metadata("Taylor Swift", ids=[A, B]),
             metadata(raw, names=["Taylor Swift", "Florence + the Machine"])]
    for row in cases:
        artists, _ = resolver.resolve(row)
        assert {(a.name, a.mbid) for a in artists} == {
            ("Taylor Swift", A), ("Florence + the Machine", B),
        }
    assert len(resolver.resolve(metadata(raw, track="Another recording"))[0]) == 1
    assert resolver.resolve(metadata(raw, ["Taylor Swift"], [A]))[1] == "observed_credit"
    assert resolver.resolve(metadata("A different & unresolved credit", ["Taylor Swift"], [A]))[1] == "ambiguous"


@pytest.mark.parametrize("label", ["Earth, Wind & Fire", "AC/DC", "Tyler, The Creator", "Florence + the Machine"])
def test_punctuation_is_part_of_one_artist_name(label):
    row = metadata(label, [label], [C])
    resolver = resolved(row)
    artists, _ = resolver.resolve(row)
    assert [(a.name, a.mbid) for a in artists] == [(label, C)]
    assert [a.name for a in resolver.resolve(metadata(label))[0]] == [label]


def test_conflicts_and_mismatched_arrays_are_not_expanded():
    first = metadata("A & B", ["A", "B"], [A, B], RECORDING)
    second = metadata("A & C", ["A", "C"], [A, C], RECORDING)
    resolver = resolved(first, second)
    artists, method = resolver.resolve(metadata("A, other", recording=RECORDING))
    assert [(a.name, a.mbid) for a in artists] == [("A, other", None)]
    assert method == "ambiguous"
    artists, method = resolver.resolve(metadata("A & Unknown", ["A", "Unknown"], [A]))
    assert [(a.name, a.mbid) for a in artists] == [("A & Unknown", None)]
    assert method == "ambiguous"
    artists, _ = resolver.resolve(first)
    assert {artist.mbid for artist in artists} == {A, B}


def test_credit_expansion_preserves_event_grain_and_counts_unique_listeners():
    columns = ["source_row", "user_id", "artist_key", "artist_name", "primary_artist_mbid"]
    sep = pd.DataFrame([(1, 7, "a & b", "A & B", None), (2, 7, "a", "A", A),
                        (3, 8, "a", "A", A)], columns=columns)
    credit_columns = ["source_row", "artist_key", "artist_name", "primary_artist_mbid"]
    overrides = pd.DataFrame([(1, "a", "A", A), (1, "b", "B", B)], columns=credit_columns)
    expanded = attributed_rows(sep, overrides)
    oct_rows = expanded.loc[expanded.user_id == 7]
    result = period_metrics(expanded, oct_rows).set_index("artist_key")
    assert expanded.source_row.nunique() == len(sep) == 3
    assert tuple(result.loc["a", ["sep_listens", "sep_listeners", "oct_listens",
                                  "oct_listeners", "recurring_listeners"]]) == (3, 2, 2, 1, 1)
    assert result.loc["a", "retention_rate"] == 0.5
    assert result.loc["b", "sep_listeners"] == 1
    with pytest.raises(ValueError, match="duplicate"):
        attributed_rows(sep, pd.concat([overrides, overrides]))
