# Import standard libraries
import json
import os
import sqlite3
import sys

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

# Test response from discogs before doing anything else
session = requests.Session()
discogs_response = session.get(BASE_URL, headers=HEADERS)

if discogs_response.status_code == 200:
    print("(In hacker voice) 'I'm in'")
else:
    print("Fuck")
    print(discogs_response.status_code)
    print(discogs_response.json())       
    sys.exit() 

# ----------------------

# Define Function to return the user's library
def get_library():
    rows = []
    page = 1
    pages = 1

    # Discogs paginates the collection, so keep requesting until the last page
    while page <= pages:
        discogs_response = session.get(
            f"{BASE_URL}/users/{USERNAME}/collection/folders/0/releases",
            headers=HEADERS,
            params={"page": page, "per_page": 100},
        )
        print(discogs_response.status_code)
        discogs_json_response = discogs_response.json()
        pages = discogs_json_response["pagination"]["pages"]

        # Flatten each release into one row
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

def get_seller_inventory():
    discogs_response = session.get(f"{BASE_URL}/users/{USERNAME}/inventory", headers=HEADERS)
    print(discogs_response.status_code)
    discogs_json_response = discogs_response.json()
    print(json.dumps(discogs_json_response, indent = 2))

# ----------------------

# Query the user's next action
while True:
    next_action = input("Choose your next action:\n[0] To exit\n[1] To get your collection\n[2] To get your inventory\n")
    match next_action:
        case '0':
            sys.exit()
        case '1':
            get_library()
        case '2':
            get_seller_inventory()