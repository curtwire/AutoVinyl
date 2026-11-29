# Fill bpm and key for the tracks table by cross-checking several sources (see config.py and providers/)

# Import standard libraries
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone

# Import third party libraries
import av
import requests
from dotenv import load_dotenv

import audio_analysis
import config
from providers import HEADERS, REGISTRY, Track

load_dotenv()

# Two bpms within this fraction of each other (after allowing for half and double time) count as agreeing.
# librosa's estimates come in steps of about 6% around 130 bpm, so this covers half a step
BPM_TOLERANCE = 0.03

def bpm_close(a, b):
    return abs(a - b) <= BPM_TOLERANCE * max(a, b)

# Statuses a re-run leaves alone; anything else (not yet looked up, or not found) is retried
FINAL_STATUSES = ("matched", "low_confidence", "conflict")

# DATABASE
# --------

def init_lookup_tables(connection):
    columns = {row[1] for row in connection.execute("PRAGMA table_info(tracks)")}
    if "lookup_status" not in columns:
        connection.execute("ALTER TABLE tracks ADD COLUMN lookup_status TEXT")
    # Set by hand for tracks whose tempo drifts noticeably, like live-drummed 70s disco
    if "high_variance" not in columns:
        connection.execute("ALTER TABLE tracks ADD COLUMN high_variance INTEGER NOT NULL DEFAULT 0")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS lookup_attempts (
            attempt_id   INTEGER PRIMARY KEY,
            track_id     INTEGER NOT NULL REFERENCES tracks (track_id),
            source       TEXT NOT NULL,
            query        TEXT,
            pass         INTEGER NOT NULL,
            outcome      TEXT NOT NULL,
            bpm          REAL,
            key          TEXT,
            confidence   REAL,
            raw          TEXT,
            attempted_at TEXT NOT NULL
        )
    """)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_attempts_track ON lookup_attempts (track_id)")

# Values this app wrote itself may be replaced by a better cross-check; anything else was entered by hand
def is_automatic(source):
    return source is not None and (source in REGISTRY or source.removesuffix("-preview-estimate") in REGISTRY)

# The enabled sources from config.py, sorted by tier
def build_providers():
    providers = []
    for name, settings in config.PROVIDERS.items():
        if not settings["enabled"]:
            continue
        api_key = os.environ.get(settings["api_key_env"]) if settings["api_key_env"] else None
        if settings["api_key_env"] and not api_key:
            print(f"{settings['api_key_env']} not set in .env, skipping {name}")
            continue
        providers.append(REGISTRY[name](settings["tier"], settings["trust"], settings["rate_limit"], api_key))
    return sorted(providers, key=lambda provider: provider.tier)

# CROSS-REFERENCING
# -----------------

@dataclass
class Vote:
    source: str
    value: float | str
    weight: float
    strict: bool    # came from a strict-pass match

def bpm_agrees(a, b):
    return any(bpm_close(a, b * factor) for factor in (0.5, 1, 2))

def key_agrees(a, b):
    return a == b

# Weigh the votes for one field, returning (value, source, confidence). The value comes from the most trusted
# source in the largest agreeing group. Confidence is "high" when two or more sources agree and at least one of
# them is a strict match, "low" when nothing disagrees but that bar isn't met, and "conflict" when sources disagree
def decide(votes, agrees):
    if not votes:
        return None, None, None
    groups = [[other for other in votes if agrees(vote.value, other.value)] for vote in votes]
    best = max(groups, key=lambda group: sum(vote.weight for vote in group))
    top = max(best, key=lambda vote: vote.weight)
    if len(best) >= 2 and any(vote.strict for vote in best):
        confidence = "high"
    elif len(best) == len(votes):
        confidence = "low"
    else:
        confidence = "conflict"
    return top.value, top.source, confidence

def track_status(bpm_confidence, key_confidence):
    if "conflict" in (bpm_confidence, key_confidence):
        return "conflict"
    if bpm_confidence is None and key_confidence is None:
        return "not_found"
    if bpm_confidence == key_confidence == "high":
        return "matched"
    return "low_confidence"

# LOOKUP
# ------

# Run the passes for one track, stopping as soon as bpm and key are both agreed by two sources:
#   pass 1 strict match, tier by tier; pass 2 loose match for sources that missed; pass 3 audio analysis.
# Returns the bpm and key decisions and every attempt made, as (source, pass, Result or Analysis, query)
def look_up(track, providers):
    attempts, matches, bpm_votes, key_votes = [], {}, [], []

    def settled():
        return (decide(bpm_votes, bpm_agrees)[2] == "high", decide(key_votes, key_agrees)[2] == "high")

    def needed(provider):
        bpm_settled, key_settled = settled()
        wants = {"bpm"} if not bpm_settled else set()
        wants |= {"key"} if not key_settled else set()
        if wants and config.AUDIO_ANALYSIS["enabled"] and not any(r.preview_url for r in matches.values()):
            wants.add("preview")
        return provider.name not in matches and provider.gives & wants

    for pass_number, loose in ((1, False), (2, True)):
        for tier in sorted({provider.tier for provider in providers}):
            batch = [p for p in providers if p.tier == tier and needed(p)]
            if not batch:
                continue
            with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                results = list(pool.map(lambda provider: provider.lookup(track, loose), batch))
            for provider, result in zip(batch, results):
                attempts.append((provider.name, pass_number, result, result.query))
                if result.outcome != "match":
                    continue
                matches[provider.name] = result
                # Later tiers can look the recording up by its ISRC; prefer one from a strict match
                if result.isrc and (not track.isrc or result.confidence == 1.0):
                    track.isrc = result.isrc
                strict = result.confidence == 1.0
                if result.bpm:
                    bpm_votes.append(Vote(provider.name, result.bpm, provider.trust * result.confidence, strict))
                if result.key:
                    key_votes.append(Vote(provider.name, result.key, provider.trust * result.confidence, strict))

    # Pass 3: analyse a preview, preferring one from a strict match and a trusted source
    if config.AUDIO_ANALYSIS["enabled"] and settled() != (True, True):
        trust = {provider.name: provider.trust for provider in providers}
        previews = sorted(((r.confidence, trust[name], name, r.preview_url) for name, r in matches.items() if r.preview_url),
                          reverse=True)
        if previews:
            match_confidence, _, name, preview_url = previews[0]
            source = f"{name}-preview-estimate"
            try:
                response = requests.get(preview_url, headers=HEADERS, timeout=20)
                response.raise_for_status()
                analysis = audio_analysis.analyse(response.content)
            except (requests.RequestException, av.FFmpegError, ValueError) as error:
                attempts.append((source, 3, {"error": str(error)}, preview_url))
            else:
                attempts.append((source, 3, analysis, preview_url))
                weight, strict = config.AUDIO_ANALYSIS["trust"] * match_confidence, match_confidence == 1.0
                if analysis.bpm:
                    bpm_votes.append(Vote(source, analysis.bpm, weight, strict))
                key_votes.append(Vote(source, analysis.key, weight * analysis.confidence, strict))

    return decide(bpm_votes, bpm_agrees), decide(key_votes, key_agrees), attempts

def log_attempts(connection, track_id, attempts):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for source, pass_number, result, query in attempts:
        if isinstance(result, audio_analysis.Analysis):
            rows.append((track_id, source, query, pass_number, "match", result.bpm, result.key, result.confidence,
                         json.dumps({"sample_seconds": result.seconds}), now))
        elif isinstance(result, dict):
            rows.append((track_id, source, query, pass_number, "error", None, None, None, json.dumps(result), now))
        else:
            rows.append((track_id, source, query, pass_number, result.outcome, result.bpm, result.key,
                         result.confidence or None, json.dumps(result.raw) if result.raw else None, now))
    connection.executemany("""
        INSERT INTO lookup_attempts (track_id, source, query, pass, outcome, bpm, key, confidence, raw, attempted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, rows)

# Fill an empty field with any decision; replace a value this app wrote earlier only with a different,
# high-confidence one; never touch a hand-entered value
def should_write(stored, stored_source, value, confidence, same):
    if value is None:
        return False
    if stored is None:
        return True
    return is_automatic(stored_source) and confidence == "high" and not same(stored, value)

# MAIN PASS
# ---------

# Look up every track that has no final status yet. Safe to stop and re-run
def fill_bpm_key():
    providers = build_providers()
    with sqlite3.connect("library.db") as connection:
        init_lookup_tables(connection)
        tracks = connection.execute(f"""
            SELECT track_id, artist, title, duration, bpm, bpm_source, key, key_source FROM tracks
            WHERE (lookup_status IS NULL OR lookup_status NOT IN ({",".join("?" * len(FINAL_STATUSES))}))
              AND artist IS NOT NULL AND title IS NOT NULL
        """, FINAL_STATUSES).fetchall()
        print(f"Looking up bpm/key for {len(tracks)} tracks")

        for number, (track_id, artist, title, duration, bpm, bpm_source, key, key_source) in enumerate(tracks, start=1):
            # Nothing can change a track whose bpm and key were both entered by hand
            if bpm is not None and key is not None and not is_automatic(bpm_source) and not is_automatic(key_source):
                continue
            track = Track(track_id, artist, title, duration)
            (new_bpm, new_bpm_source, bpm_confidence), (new_key, new_key_source, key_confidence), attempts = \
                look_up(track, providers)

            log_attempts(connection, track_id, attempts)
            if should_write(bpm, bpm_source, new_bpm, bpm_confidence, bpm_close):
                connection.execute("UPDATE tracks SET bpm = ?, bpm_source = ? WHERE track_id = ?",
                                   (new_bpm, new_bpm_source, track_id))
                bpm = new_bpm
            if should_write(key, key_source, new_key, key_confidence, key_agrees):
                connection.execute("UPDATE tracks SET key = ?, key_source = ? WHERE track_id = ?",
                                   (new_key, new_key_source, track_id))
                key = new_key
            status = track_status(bpm_confidence, key_confidence)
            connection.execute("UPDATE tracks SET lookup_status = ? WHERE track_id = ?", (status, track_id))
            connection.commit()
            print(f"[{number}/{len(tracks)}] {artist} - {title}: "
                  f"bpm {bpm} ({bpm_confidence or 'none'}), key {key} ({key_confidence or 'none'}) -> {status}")
