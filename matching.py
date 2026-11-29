# Import standard libraries
import difflib
import re
import unicodedata

# KEY HELPERS
# -----------

# Camelot number for each major key by pitch class (C=0 ... B=11); minor keys use their relative major
CAMELOT_MAJOR = {0: 8, 1: 3, 2: 10, 3: 5, 4: 12, 5: 7, 6: 2, 7: 9, 8: 4, 9: 11, 10: 6, 11: 1}
NOTES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

def camelot_from_pitch(pitch_class, minor):
    if minor:
        return f"{CAMELOT_MAJOR[(pitch_class + 3) % 12]}A"
    return f"{CAMELOT_MAJOR[pitch_class]}B"

# Turn a key name like "Em", "E minor", "F♯" or "Bb" into Camelot notation, or None if it can't be read
def to_camelot(key_name):
    if not key_name:
        return None
    key_name = key_name.strip().replace("♯", "#").replace("♭", "b")
    match = re.fullmatch(r"([A-Ga-g])([#b]?)\s*(m|min|minor|maj|major)?", key_name)
    if not match:
        return None
    note, accidental, mode = match.groups()
    pitch_class = NOTES[note.upper()] + {"#": 1, "b": -1, "": 0}[accidental]
    return camelot_from_pitch(pitch_class % 12, mode in ("m", "min", "minor"))

# TRACK MATCHING
# --------------

# Version tags that don't change the recording's bpm or key
NEUTRAL_VERSIONS = {"", "original", "original mix", "original version", "album version", "vinyl", "vinyl version"}

# How alike two names must be (0-1) to count as the same in the loose pass
LOOSE_SIMILARITY = 0.85

# Lowercase, strip accents and punctuation so "Diamantè" == "diamante" and "&" == "and"
def normalise(text):
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())

# Drop discogs' disambiguation suffix, e.g. "Trudge (3)" -> "Trudge"
def clean_artist(name):
    return re.sub(r"\s*\(\d+\)$", "", name.strip())

# Split a title into its base and version, e.g. "Revenue (Untold Remix)" -> ("revenue", "untold mix")
def split_title(title):
    versions = re.findall(r"[\(\[]([^\)\]]*)[\)\]]", title)
    base = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title)
    if " - " in base:
        base, extra = base.split(" - ", 1)
        versions.append(extra)
    version_words = []
    for version in map(normalise, versions):
        # Featured artists aren't a different version
        if version.startswith(("feat ", "ft ", "featuring ")):
            continue
        # Shops disagree on "Remix" vs "Mix", and remasters keep the same bpm and key
        version = re.sub(r"\bremix\b", "mix", version)
        version = re.sub(r"\b(19|20)\d\d\b|\bremaster(ed)?\b|\bdigital\b", " ", version)
        version_words.append(" ".join(version.split()))
    version = " ".join(v for v in version_words if v)
    return normalise(base), "" if version in NEUTRAL_VERSIONS else version

def split_artists(artists):
    return {normalise(clean_artist(a)) for a in re.split(r",|&|/|\bfeat\.?|\bft\.?", artists) if a.strip()}

# "6:40" -> 400 seconds
def duration_seconds(duration):
    seconds = 0
    for part in duration.strip().split(":"):
        seconds = seconds * 60 + int(part)
    return seconds

# The (base title, first artist) a source is searched with, e.g. ("Revenue", "Ramadanman")
def search_terms(artist, title):
    base_title = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title).split(" - ")[0].strip()
    return base_title, clean_artist(artist.split(",")[0])

def similar(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio() >= LOOSE_SIMILARITY

# The single place a search result is accepted: same base title, same version (so remixes don't get mixed up),
# an overlapping artist, and a close duration when both sides have one.
# The loose pass ignores the version and fuzzy-matches title and artist, but still needs the duration to match,
# which is what stops a remix of a different length slipping through
def is_same_track(artist, title, duration, cand_artist, cand_title, cand_seconds=None, loose=False):
    (base, version), (cand_base, cand_version) = split_title(title), split_title(cand_title)
    if loose:
        if not similar(base, cand_base):
            return False
    elif (base, version) != (cand_base, cand_version):
        return False
    # Artists match if any name is shared, or all the words of one are in the other
    # (discogs' "Joy Overmono" vs a shop's "Joy Orbison & Overmono")
    artist_words, cand_words = set(normalise(clean_artist(artist)).split()), set(normalise(cand_artist).split())
    if not (split_artists(artist) & split_artists(cand_artist)
            or artist_words <= cand_words or cand_words <= artist_words
            or (loose and similar(normalise(clean_artist(artist)), normalise(cand_artist)))):
        return False
    if duration and cand_seconds:
        try:
            if abs(duration_seconds(duration) - cand_seconds) > 10:
                return False
        except ValueError:
            pass
    return True
