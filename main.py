import os
import sys

from dotenv import load_dotenv

import discogs_api

load_dotenv()

# Check discogs connection
discogs_api.test_connection()

# Query the user's next action
while True:
    next_action = input("Choose your next action:\n[0] To exit\n[1] To get your collection\n[2] To get your inventory\n[3] To get the tracklist for your library\n")
    match next_action:
        case '0':
            sys.exit()
        case '1':
            discogs_api.get_library()
        case '2':
            discogs_api.get_seller_inventory()
        case '3':
            discogs_api.get_tracks()