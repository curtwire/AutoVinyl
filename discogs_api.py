import os
import requests

from dotenv import load_dotenv

load_dotenv()

USERNAME = os.environ["DISCOGS_USERNAME"]
TOKEN = os.environ["DISCOGS_TOKEN"]

BASE_URL = "https://api.discogs.com"

session = requests.Session()

HEADERS = {
    # Discogs requires a descriptive User-Agent
    "User-Agent": "AutoVinyl/0.1",
    "Authorization": f"Discogs token={TOKEN}",
}


connection_test = session.get(BASE_URL, headers=HEADERS)
print(connection_test.status_code)