import time

from matching import search_terms
from providers import Provider, RateLimited, register

URL = "https://api.deezer.com"

@register("deezer")
class Deezer(Provider):
    gives = {"bpm", "preview"}

    def deezer_get(self, path, params=None):
        data = self.get(f"{URL}{path}", params).json()
        # Back off once if we hit deezer's quota (50 requests / 5 seconds), which comes back as a normal response
        if isinstance(data.get("error"), dict) and data["error"].get("code") == 4:
            time.sleep(5)
            data = self.get(f"{URL}{path}", params).json()
            if isinstance(data.get("error"), dict) and data["error"].get("code") == 4:
                raise RateLimited()
        return data

    # Deezer's artist:"" track:"" syntax currently returns nothing, so use a plain search and let is_same_track filter
    def query(self, track):
        base_title, first_artist = search_terms(track.artist, track.title)
        return f"{first_artist} {base_title}"

    def search(self, query):
        return self.deezer_get("/search", {"q": query, "limit": 25}).get("data", [])

    def candidate(self, raw):
        # Deezer sometimes keeps the version in a separate field
        title = raw["title"]
        if raw.get("title_version") and raw["title_version"] not in title:
            title += " " + raw["title_version"]
        return raw["artist"]["name"], title, raw.get("duration")

    def values(self, raw):
        # Deezer uses 0 for an unknown bpm
        details = self.deezer_get(f"/track/{raw['id']}")
        return {"bpm": details.get("bpm") or None, "preview_url": raw.get("preview") or None,
                "isrc": details.get("isrc") or None}
