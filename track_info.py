# Import standard libraries
import io
import os
import re
import sqlite3
import time
import unicodedata

# Import third party libraries
import av
import librosa
import numpy
import requests
from dotenv import load_dotenv

# GetSongBPM is optional until a key is added to .env
load_dotenv()
GETSONGBPM_API_KEY = os.environ.get("GETSONGBPM_API_KEY")

GETSONGBPM_URL = "https://api.getsong.co/search/"
DEEZER_URL = "https://api.deezer.com"
HEADERS = {"User-Agent": "AutoVinyl/0.1"}

session = requests.Session()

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

# The single place a search result is accepted: same base title, same version (so remixes don't get mixed up),
# an overlapping artist, and a close duration when both sides have one
def is_same_track(artist, title, duration, cand_artist, cand_title, cand_seconds=None):
    if split_title(title) != split_title(cand_title):
        return False
    # Artists match if any name is shared, or all the words of one are in the other
    # (discogs' "Joy Overmono" vs a shop's "Joy Orbison & Overmono")
    artist_words, cand_words = set(normalise(clean_artist(artist)).split()), set(normalise(cand_artist).split())
    if not (split_artists(artist) & split_artists(cand_artist)
            or artist_words <= cand_words or cand_words <= artist_words):
        return False
    if duration and cand_seconds:
        try:
            if abs(duration_seconds(duration) - cand_seconds) > 10:
                return False
        except ValueError:
            pass
    return True

# SOURCES
# -------

# Look a track up on GetSongBPM, returning (bpm, camelot key) for the first result that is the same track
def getsongbpm_lookup(artist, title, duration):
    base_title = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title).split(" - ")[0].strip()
    first_artist = clean_artist(artist.split(",")[0])
    response = session.get(GETSONGBPM_URL, headers=HEADERS, params={
        "api_key": GETSONGBPM_API_KEY,
        "type": "both",
        "lookup": f"song:{base_title} artist:{first_artist}",
    })
    if response.status_code != 200:
        print(f"GetSongBPM failed with {response.status_code}")
        return None, None
    results = response.json().get("search")
    # A miss comes back as {"error": "no result"} rather than a list
    if not isinstance(results, list):
        return None, None
    for result in results:
        if is_same_track(artist, title, duration, result.get("artist", {}).get("name", ""), result.get("title", "")):
            tempo = result.get("tempo")
            return (float(tempo) if tempo else None), to_camelot(result.get("key_of"))
    return None, None

def deezer_get(path, params=None):
    response = session.get(f"{DEEZER_URL}{path}", headers=HEADERS, params=params)
    data = response.json()
    # Back off once if we hit deezer's quota (50 requests / 5 seconds)
    if isinstance(data.get("error"), dict) and data["error"].get("code") == 4:
        time.sleep(5)
        data = session.get(f"{DEEZER_URL}{path}", headers=HEADERS, params=params).json()
    return data

# Look a track up on Deezer, returning (bpm, preview mp3 url) for the first result that is the same track
def deezer_lookup(artist, title, duration):
    base_title = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title).split(" - ")[0].strip()
    first_artist = clean_artist(artist.split(",")[0])
    # Deezer's artist:"" track:"" syntax currently returns nothing, so use a plain search and let is_same_track filter
    results = deezer_get("/search", {"q": f"{first_artist} {base_title}", "limit": 25}).get("data", [])
    for result in results:
        # Deezer sometimes keeps the version in a separate field
        cand_title = result["title"]
        if result.get("title_version") and result["title_version"] not in cand_title:
            cand_title += " " + result["title_version"]
        if is_same_track(artist, title, duration, result["artist"]["name"], cand_title, result.get("duration")):
            # Deezer uses 0 for an unknown bpm
            bpm = deezer_get(f"/track/{result['id']}").get("bpm") or None
            return bpm, result.get("preview") or None
    return None, None

# Look a track up on iTunes, returning a preview mp3 url for the first result that is the same track.
# iTunes has no bpm, but its catalogue fills a lot of deezer's gaps
def itunes_preview(artist, title, duration):
    base_title = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title).split(" - ")[0].strip()
    first_artist = clean_artist(artist.split(",")[0])
    response = session.get("https://itunes.apple.com/search", headers=HEADERS,
                           params={"term": f"{first_artist} {base_title}", "entity": "song", "limit": 25})
    # iTunes allows roughly 20 requests a minute
    time.sleep(3)
    if response.status_code != 200:
        print(f"iTunes failed with {response.status_code}")
        return None
    for result in response.json().get("results", []):
        seconds = result["trackTimeMillis"] / 1000 if result.get("trackTimeMillis") else None
        if is_same_track(artist, title, duration, result.get("artistName", ""), result.get("trackName", ""), seconds):
            return result.get("previewUrl") or None
    return None

# Krumhansl-Schmuckler key profiles, starting from the tonic
MAJOR_PROFILE = numpy.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = numpy.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

# Download a preview (deezer mp3 or iTunes m4a) and decode it with PyAV, returning (audio, sample rate) or None
def load_preview(preview_url):
    response = session.get(preview_url, headers=HEADERS)
    if response.status_code != 200:
        return None
    resampler = av.AudioResampler(format="flt", layout="mono", rate=22050)
    with av.open(io.BytesIO(response.content)) as container:
        chunks = [frame.to_ndarray().ravel()
                  for decoded in container.decode(audio=0)
                  for frame in resampler.resample(decoded)]
    return numpy.concatenate(chunks), 22050

# Beat trackers often land on half or double time, so fold estimates into this range (covers house to drum & bass)
BPM_RANGE = (90, 180)

# Estimate the tempo of a preview, folded into BPM_RANGE
def estimate_bpm(audio, sample_rate):
    bpm = float(librosa.feature.tempo(y=audio, sr=sample_rate)[0])
    if bpm <= 0:
        return None
    while bpm < BPM_RANGE[0]:
        bpm *= 2
    while bpm >= BPM_RANGE[1]:
        bpm /= 2
    return round(bpm, 1)

# Estimate the key of a preview by matching its average chroma against each key profile
def estimate_key(audio, sample_rate):
    chroma = librosa.feature.chroma_cqt(y=audio, sr=sample_rate).mean(axis=1)
    scores = [
        (numpy.corrcoef(numpy.roll(profile, tonic), chroma)[0, 1], tonic, minor)
        for tonic in range(12)
        for profile, minor in ((MAJOR_PROFILE, False), (MINOR_PROFILE, True))
    ]
    _, tonic, minor = max(scores)
    return camelot_from_pitch(tonic, minor)

# MAIN PASS
# ---------

# Fill in missing bpm and key for every track, never overwriting values already stored. Safe to stop and re-run
def fill_bpm_key():
    if not GETSONGBPM_API_KEY:
        print("GETSONGBPM_API_KEY not set in .env, skipping GetSongBPM")
    with sqlite3.connect("library.db") as connection:
        tracks = connection.execute("""
            SELECT track_id, artist, title, duration, bpm, key FROM tracks
            WHERE (bpm IS NULL OR key IS NULL) AND artist IS NOT NULL AND title IS NOT NULL
        """).fetchall()
        print(f"Looking up bpm/key for {len(tracks)} tracks")

        for number, (track_id, artist, title, duration, bpm, key) in enumerate(tracks, start=1):
            bpm_source = key_source = None
            try:
                if GETSONGBPM_API_KEY:
                    found_bpm, found_key = getsongbpm_lookup(artist, title, duration)
                    if bpm is None and found_bpm:
                        bpm, bpm_source = found_bpm, "getsongbpm"
                    if key is None and found_key:
                        key, key_source = found_key, "getsongbpm"
                if bpm is None or key is None:
                    found_bpm, preview_url = deezer_lookup(artist, title, duration)
                    preview_source = "deezer"
                    if bpm is None and found_bpm:
                        bpm, bpm_source = found_bpm, "deezer"
                    # Fall back to iTunes for a preview when deezer has none
                    if (bpm is None or key is None) and not preview_url:
                        preview_url, preview_source = itunes_preview(artist, title, duration), "itunes"
                    preview = load_preview(preview_url) if (bpm is None or key is None) and preview_url else None
                    if preview:
                        if key is None:
                            key, key_source = estimate_key(*preview), f"{preview_source}-preview-estimate"
                        if bpm is None:
                            found_bpm = estimate_bpm(*preview)
                            if found_bpm:
                                bpm, bpm_source = found_bpm, f"{preview_source}-preview-estimate"
            except (requests.RequestException, av.FFmpegError, ValueError) as error:
                print(f"[{number}/{len(tracks)}] {artist} - {title}: failed ({error})")
                continue

            # Only write the fields found in this pass, and only where they are still empty
            if bpm_source:
                connection.execute("UPDATE tracks SET bpm = ?, bpm_source = ? WHERE track_id = ? AND bpm IS NULL",
                                   (bpm, bpm_source, track_id))
            if key_source:
                connection.execute("UPDATE tracks SET key = ?, key_source = ? WHERE track_id = ? AND key IS NULL",
                                   (key, key_source, track_id))
            connection.commit()
            print(f"[{number}/{len(tracks)}] {artist} - {title}: bpm {bpm}, key {key}")
            time.sleep(1)
