import csv
import hashlib
import json
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import pytest

import clean_listens as cleaner
import prepare_analysis_data as converter
from analysis.load import OPTIONAL_QUALITY_FLAGS, artist_rows, load_listens


def uid(index):
    return f"00000000-0000-0000-0000-{index:012d}"


def event(user=1, time=100, msid=1, artist=" Band ", track="Song", info=None, mapping=None):
    return {
        "user_id": user, "timestamp": time, "recording_msid": uid(msid),
        "track_metadata": {"artist_name": artist, "track_name": track,
                           "additional_info": info, "mbid_mapping": mapping},
    }


def run_clean(tmp_path, records, cutoff="1970-01-01T00:01:40Z"):
    source = tmp_path / "input.jsonl"
    source.write_text("".join(json.dumps(row) + "\n" for row in records))
    out = tmp_path / "clean"
    cleaner.clean_file(source, out, 1970, 1, as_of=cutoff)
    return out


def rows(path):
    with path.open(newline="") as source:
        return list(csv.DictReader(source))


def test_groups_ids_dispositions_and_review_reasons(tmp_path):
    mapped = event(info={"duration": "2", "artist_mbids": ["bad"]},
                   mapping={"artist_mbids": [uid(10)], "recording_mbid": uid(11)})
    alternate = event(msid=2, artist="ＢＡＮＤ", info={"duration_ms": "2000", "artist_mbids": [uid(12)],
                                                        "recording_mbid": uid(13)},
                      mapping={"artist_mbids": [uid(10)], "recording_mbid": uid(11)})
    out = run_clean(tmp_path, [mapped, alternate, mapped, event(time=101), event(user=None),
                               event(user=2, artist="[Unknown Artist]"), event(user=3, track="Other")])
    clean = rows(out / "listens_clean.csv")
    assert [r["source_row"] for r in clean] == ["1", "2", "6", "7"]
    assert [r["flag_suspected_duplicate"] for r in clean] == ["True", "True", "False", "False"]
    assert [r["primary_artist_mbid"] for r in clean[:2]] == [uid(10), uid(12)]
    assert [r["recording_mbid"] for r in clean[:2]] == [uid(11), uid(13)]
    assert [float(r["duration_ms"]) for r in clean[:2]] == [2000, 2000]
    assert rows(out / "artist_identity_review.csv") == [{"artist_key": "band", "distinct_primary_mbids": "2"}]
    assert [r["review_reasons"] for r in rows(out / "needs_review.csv")] == [
        "flag_suspected_duplicate", "flag_suspected_duplicate", "flag_non_artist"]
    checks = rows(out / "record_checks.csv")
    assert [r["actual_disposition"] for r in checks] == [
        "kept", "kept", "exact duplicate", "after snapshot cutoff", "missing user or timestamp"]
    assert all(r["matches_expected_disposition"] == "True" for r in checks)
    assert checks[3]["actual_listened_at"] == checks[3]["matches_expected_values"] == ""
    manifest = json.loads((out / "cleaning_manifest.json").read_text())
    assert manifest["fallback_input_rows"] == {"artist_mbids": 2, "recording_mbid": 2}
    assert manifest["sha256_read_bytes"] == hashlib.sha256((tmp_path / "input.jsonl").read_bytes()).hexdigest()
    source_units = rows(out / "type_conversion_log.csv")[1]
    assert (source_units["source_seconds"], source_units["source_milliseconds"]) == ("2", "1")
    pq_path = tmp_path / "listens.parquet"
    assert converter.prepare(out / "listens_clean.csv", pq_path) == 4
    typed = load_listens(pq_path)
    assert typed.flag_suspected_duplicate.tolist() == [True, True, False, False]
    assert artist_rows(typed).source_row.tolist() == [1, 2, 7]


def test_cutoff_metadata_and_retained_heavy_counts(tmp_path):
    source = tmp_path / "listens" / "1970" / "1.listens"
    source.parent.mkdir(parents=True)
    (tmp_path / "END_TIMESTAMP").write_text("1970-01-01 01:01:40+01:00")
    data = [event(user=i) for i in range(200)] + [event(user=0, time=100.1)]
    source.write_text("".join(json.dumps(r) + "\n" for r in data))
    out = tmp_path / "clean"
    cleaner.clean_file(source, out, 1970, 1)
    clean = rows(out / "listens_clean.csv")
    assert len(clean) == 200 and all(r["flag_heavy_user"] == "False" for r in clean)
    assert len(rows(out / "sample_50_rows.csv")) == 50
    assert rows(out / "needs_review.csv") == []
    assert json.loads((out / "cleaning_manifest.json").read_text())["cutoff_source"] == "END_TIMESTAMP"
    with pytest.raises(ValueError, match="timezone"):
        cleaner.clean_file(source, out, 1970, 1, as_of="1970-01-01")


def test_malformed_metadata_and_atomic_failures(tmp_path, monkeypatch):
    records = [event(info={"duration": "bad"}), event(user=2), event(user=3)]
    records[1]["track_metadata"] = "bad"
    out = run_clean(tmp_path, records)
    clean = rows(out / "listens_clean.csv")
    assert clean[0]["flag_bad_duration"] == clean[1]["flag_non_artist"] == "True"
    source = tmp_path / "input.jsonl"
    original = (out / "listens_clean.csv").read_bytes()
    source.write_text("bad json\n")
    with pytest.raises(ValueError, match="source line 1"):
        cleaner.clean_file(source, out, 1970, 1)
    assert (out / "listens_clean.csv").read_bytes() == original
    good = out / "listens_clean.csv"
    pq_path = tmp_path / "listens.parquet"
    converter.prepare(good, pq_path)
    before = pq_path.read_bytes()
    broken = pd.read_csv(good, dtype=str, keep_default_na=False)
    broken.loc[2, "flag_heavy_user"] = "not a boolean"
    broken.to_csv(tmp_path / "broken.csv", index=False)
    monkeypatch.setattr(converter, "CHUNK_ROWS", 1)
    with pytest.raises(ValueError, match="Invalid boolean"):
        converter.prepare(tmp_path / "broken.csv", pq_path)
    assert pq_path.read_bytes() == before


def test_legacy_and_empty_inputs(tmp_path):
    out = run_clean(tmp_path, [])
    target = tmp_path / "empty.parquet"
    assert converter.prepare(out / "listens_clean.csv", target) == 0
    assert pq.read_metadata(target).num_rows == 0
    out = run_clean(tmp_path, [event()])
    old = pd.read_csv(out / "listens_clean.csv").drop(columns=list(OPTIONAL_QUALITY_FLAGS))
    old.to_csv(tmp_path / "old.csv", index=False)
    converter.prepare(tmp_path / "old.csv", target)
    assert load_listens(target)[list(OPTIONAL_QUALITY_FLAGS)].isna().all().all()
    old_table = pq.read_table(target).drop(list(OPTIONAL_QUALITY_FLAGS))
    pq.write_table(old_table, target)
    assert load_listens(target)[list(OPTIONAL_QUALITY_FLAGS)].isna().all().all()


def test_failed_publish_restores_previous_clean_run(tmp_path, monkeypatch):
    out = run_clean(tmp_path, [event()])
    previous = {p.name: p.read_bytes() for p in out.iterdir() if p.suffix in (".csv", ".json")}
    replace = Path.replace

    def fail_during_publish(source, target):
        if source.name == "listens_clean.csv" and source.parent.name.startswith(".clean-"):
            raise OSError("interrupted replacement")
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_during_publish)
    with pytest.raises(OSError, match="interrupted replacement"):
        run_clean(tmp_path, [event(user=2), event(user=3)])
    assert {p.name: p.read_bytes() for p in out.iterdir() if p.suffix in (".csv", ".json")} == previous
