# Import standard libraries
import json
import os
import sqlite3
import sys
import time

# Import third party libraries
import pandas
import requests
from dotenv import load_dotenv

# Load latest tokens etc from the library and assign them to variables
load_dotenv()
USERNAME = os.environ["DISCOGS_USERNAME"]
TOKEN = os.environ["DISCOGS_TOKEN"]

# Use base URL fror discogs' api connection, add headers that discogs expects
BASE_URL = "https://api.discogs.com"
HEADERS = {
    # Discogs requires a descriptive User-Agent
    "User-Agent": "AutoVinyl/0.1",
    "Authorization": f"Discogs token={TOKEN}",
}

# Abbreviate session method from requests
session = requests.Session()

# MAIN FUNCTIONS FOR API
# ----------------------

# Test response from discogs before doing anything else
def test_connection():
    discogs_response = session.get(BASE_URL, headers=HEADERS)
    print(discogs_response.status_code)
    if discogs_response.status_code == 200:
        print("Successful connection to discogs")
    else:
        print(discogs_response.json)
        sys.exit()

# Function to return the user's library of records and store it in a SQLite database
def get_library():
    rows = []
    page = 1
    pages = 1

    # Discogs paginates the collection, so you keep requesting until the last page
    while page <= pages:
        discogs_response = session.get(
            f"{BASE_URL}/users/{USERNAME}/collection/folders/0/releases",
            headers=HEADERS,
            params={"page": page, "per_page": 100},
        )
        if discogs_response.status_code != 200: print(discogs_response.status_code)
        discogs_json_response = discogs_response.json()
        pages = discogs_json_response["pagination"]["pages"]

        # Flatten each release into a single row
        for release in discogs_json_response["releases"]:
            info = release["basic_information"]
            rows.append({
                "instance_id": release["instance_id"],
                "release_id": release["id"],
                "title": info["title"],
                "artist": ", ".join(a["name"] for a in info["artists"]),
                "label": ", ".join(l["name"] for l in info["labels"]),
                "format": ", ".join(f["name"] for f in info["formats"]),
                "genres": ", ".join(info["genres"]),
                "year": info["year"],
                "date_added": release["date_added"],
            })
        page += 1

    # Store the table in the SQLite database, replacing the previous copy
    library = pandas.DataFrame(rows)
    with sqlite3.connect("library.db") as connection:
        library.to_sql("library", connection, if_exists="replace", index=False)
    print(f"Saved {len(library)} releases to library.db")

# Create the tracklist if needed (Only needs running once). Unlike the library, it is never replaced because it holds hand-entered or imported key and bpm data
def init_tracklist_library(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS tracks (
            track_id    INTEGER PRIMARY KEY,
            release_id  INTEGER NOT NULL,
            position    TEXT NOT NULL,
            title       TEXT,
            artist      TEXT,
            duration    TEXT,
            key         TEXT,
            key_source  TEXT,
            bpm         REAL,
            bpm_source  TEXT,
            UNIQUE (release_id, position)
        )
    """)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_tracks_release ON tracks (release_id)")

# Fetch the tracklist for one release from discogs
def fetch_tracklist(release_id):
    discogs_response = session.get(f"{BASE_URL}/releases/{release_id}", headers=HEADERS)
    # Back off once if we hit discogs' rate limit
    if discogs_response.status_code == 429:
        time.sleep(60)
        discogs_response = session.get(f"{BASE_URL}/releases/{release_id}", headers=HEADERS)
    if discogs_response.status_code != 200:
        print(f"Release {release_id} failed with {discogs_response.status_code}")
        return []

    release = discogs_response.json()
    # discogs only lists a track's artists when they differ from the release artist, so fall back to that
    release_artist = ", ".join(a["name"] for a in release.get("artists", []))

    # Skip headings/index entries, keep only real tracks
    return [
        (
            release_id,
            track["position"],
            track["title"],
            ", ".join(a["name"] for a in track.get("artists", [])) or release_artist or None,
            track["duration"] or None,
        )
        for track in release["tracklist"]
        if track["type_"] == "track"
    ]

# Fetch tracks for every library release that has none stored yet
def get_tracks():
    with sqlite3.connect("library.db") as connection:
        init_tracklist_library(connection)
        release_ids = [row[0] for row in connection.execute("""
            SELECT DISTINCT release_id FROM library
            WHERE release_id NOT IN (SELECT release_id FROM tracks)
        """)]
        print(f"Fetching tracks for {len(release_ids)} releases")

        for number, release_id in enumerate(release_ids, start=1):
            tracks = fetch_tracklist(release_id)
            # Upsert so key/bpm columns are left untouched on re-fetch
            connection.executemany("""
                INSERT INTO tracks (release_id, position, title, artist, duration)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (release_id, position) DO UPDATE SET
                    title = excluded.title,
                    artist = excluded.artist,
                    duration = excluded.duration
            """, tracks)
            connection.commit()
            print(f"[{number}/{len(release_ids)}] release {release_id}: {len(tracks)} tracks")
            # Stay under discogs' 60 requests/minute limit
            time.sleep(1.1)

def get_seller_inventory():
    discogs_response = session.get(f"{BASE_URL}/users/{USERNAME}/inventory", headers=HEADERS)
    if discogs_response.status_code != 200: print(discogs_response.status_code)
    discogs_json_response = discogs_response.json()
    print(json.dumps(discogs_json_response, indent = 2))