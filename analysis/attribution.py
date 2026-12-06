"""Resolve artist credits using only evidence from the two source snapshots."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
import re

from .keys import NON_ARTIST_KEYS, clean_text, normalize_key


text_key = lru_cache(maxsize=65536)(normalize_key)


def artist_mbid(value):
    return _valid_mbid(value) if isinstance(value, str) else None


@lru_cache(maxsize=65536)
def _valid_mbid(value):
    if re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", value, re.I):
        return value.lower()
    return None


def objects(metadata):
    info = metadata.get("additional_info")
    mapping = metadata.get("mbid_mapping")
    return (info if isinstance(info, dict) else {}, mapping if isinstance(mapping, dict) else {})


def name(value):
    return _name(value) if isinstance(value, str) else None


@lru_cache(maxsize=65536)
def _name(value):
    return clean_text(value) if text_key(value) not in NON_ARTIST_KEYS else None


@dataclass(frozen=True)
class Artist:
    name: str
    mbid: str | None = None


def submitted(metadata):
    """Return independent credit lists. Keep array positions until pairs are validated."""
    info, mapping = objects(metadata)
    names = info.get("artist_names")
    ids = info.get("artist_mbids")
    names = tuple(map(name, names)) if isinstance(names, list) else ()
    ids = tuple(artist_mbid(value) if isinstance(value, str) else None for value in ids) if isinstance(ids, list) else ()
    mapped = mapping.get("artists")
    mapped = tuple(
        Artist(name(row.get("artist_credit_name")), artist_mbid(row.get("artist_mbid")))
        for row in mapped if isinstance(row, dict)
    ) if isinstance(mapped, list) else ()
    return names, ids, mapped


def pairs(names, ids, mapped):
    """Accept complete pairs only. Array length alone does not imply a valid pairing."""
    if mapped and all(artist.name and artist.mbid for artist in mapped):
        yield mapped
    if names and len(names) == len(ids) and all(names) and all(ids):
        yield tuple(Artist(label, mbid) for label, mbid in zip(names, ids))


def recording(metadata):
    info, mapping = objects(metadata)
    ids = {artist_mbid(value) for value in (info.get("recording_mbid"), mapping.get("recording_mbid")) if isinstance(value, str)}
    ids.discard(None)
    return next(iter(ids)) if len(ids) == 1 else None


def signature(metadata):
    return text_key(metadata.get("track_name")), text_key(metadata.get("artist_name"))


def compatible(credits):
    """Accept a uniquely supported credit that contains any observed partial credit."""
    if not credits:
        return None
    largest = max(credits, key=len)
    return largest if all(credit <= largest for credit in credits) else None


class Resolver:
    def __init__(self):
        self.names = defaultdict(Counter)
        self.aliases = defaultdict(set)
        self.recordings = defaultdict(set)
        self.text_credits = defaultdict(set)

    def observe(self, metadata):
        names, ids, mapped = submitted(metadata)
        rec = recording(metadata)
        key = signature(metadata)
        for credit in pairs(names, ids, mapped):
            artist_ids = frozenset(artist.mbid for artist in credit)
            for artist in credit:
                self.names[artist.mbid][artist.name] += 1
                self.aliases[text_key(artist.name)].add(artist.mbid)
            if rec:
                self.recordings[rec].add(artist_ids)
            # A solo submitted label cannot identify which untagged versions are collaborations.
            if all(key) and key[1] not in {text_key(artist.name) for artist in credit}:
                self.text_credits[key].add(artist_ids)

    def finish(self):
        self.labels = {
            mbid: min(counts, key=lambda label: (-counts[label], label.casefold(), label))
            for mbid, counts in self.names.items()
        }
        self.recordings = {key: compatible(credits) for key, credits in self.recordings.items()}
        # Require agreement across observed complete credits for a text lookup.
        self.text_credits = {
            key: next(iter(credits)) for key, credits in self.text_credits.items()
            if len(credits) == 1 and len(next(iter(credits))) > 1
        }

    def key(self, artist):
        key = text_key(artist.name)
        if artist.mbid and len(self.aliases.get(key, ())) > 1:
            return f"{key} [mbid:{artist.mbid}]"
        return key

    def by_name(self, label):
        ids = self.aliases.get(text_key(label), ())
        if len(ids) == 1:
            mbid = next(iter(ids))
            return Artist(self.labels[mbid], mbid)
        return Artist(label)

    def resolve(self, metadata):
        names, ids, mapped = submitted(metadata)
        direct = list(pairs(names, ids, mapped))
        claimed = [frozenset(artist.mbid for artist in credit) for credit in direct]
        if ids and all(ids):
            claimed.append(frozenset(ids))
        named = tuple(self.by_name(label) for label in names) if names and all(names) else ()
        if named and all(artist.mbid for artist in named):
            claimed.append(frozenset(artist.mbid for artist in named))
        rec = recording(metadata)
        rec_credit = self.recordings.get(rec)
        if rec_credit:
            claimed.append(rec_credit)
        verified = compatible(claimed)
        # A shorter ID list cannot account for separately submitted names.
        distinct_names = {text_key(label) for label in names if label}
        names_fit = not names or (
            verified and all(names) and len(verified) >= len(distinct_names)
        )
        raw = name(metadata.get("artist_name"))
        # A singleton ID on a different submitted label may describe just the lead artist.
        complete = verified and (
            len(verified) > 1 or raw is None or verified == self.aliases.get(text_key(raw))
        )
        if complete and names_fit and all(mbid in self.labels for mbid in verified):
            return tuple(Artist(self.labels[mbid], mbid) for mbid in sorted(verified)), "verified_ids"
        credit = self.text_credits.get(signature(metadata))
        if (credit and (rec not in self.recordings or rec_credit)
                and all(observed <= credit for observed in claimed)
                and (not names or (named and all(a.mbid in credit for a in named)))):
            return tuple(Artist(self.labels[mbid], mbid) for mbid in sorted(credit)), "observed_credit"
        if not claimed and named and not ids:
            if len(distinct_names) > 1 or raw is None or text_key(raw) in distinct_names:
                return named, "structured_names"
        ambiguous = bool(claimed or names or ids or mapped or rec in self.recordings)
        if not raw:
            return (), "ambiguous" if ambiguous else "no_artist"
        # Preserve the source label when evidence conflicts or cannot identify all members.
        return (Artist(raw),), "ambiguous" if ambiguous else "raw_name"
