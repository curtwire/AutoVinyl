from matching import camelot_from_pitch, search_terms
from providers import Provider, register

URL = "https://api.reccobeats.com/v1"

# ReccoBeats serves Spotify-style audio features (tempo, key, mode) without an API key.
# Its name search only matches titles, so it looks a track up by the ISRC an earlier tier found when it can.
# /track?ids= accepting an ISRC is undocumented, so the title search stays as the fallback
@register("reccobeats")
class ReccoBeats(Provider):
    gives = {"bpm", "key"}

    def query(self, track):
        if track.isrc:
            return f"isrc:{track.isrc}"
        return search_terms(track.artist, track.title)[0]

    def search(self, query):
        if query.startswith("isrc:"):
            return self.get(f"{URL}/track", {"ids": query.removeprefix("isrc:")}).json().get("content", [])
        return self.get(f"{URL}/track/search", {"searchText": query, "size": 50}).json().get("content", [])

    def candidate(self, raw):
        artists = ", ".join(artist["name"] for artist in raw.get("artists", []))
        seconds = raw["durationMs"] / 1000 if raw.get("durationMs") else None
        return artists, raw.get("trackTitle", ""), seconds

    def values(self, raw):
        features = self.get(f"{URL}/track/{raw['id']}/audio-features").json()
        # -1 means no key was detected; mode is 1 for major, 0 for minor
        key = features.get("key")
        camelot = camelot_from_pitch(key, features.get("mode") == 0) if key is not None and key >= 0 else None
        return {"bpm": round(features["tempo"], 1) if features.get("tempo") else None, "key": camelot}
