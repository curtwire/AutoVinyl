from matching import search_terms, to_camelot
from providers import Provider, register

URL = "https://api.getsong.co/search/"

# GetSongBPM and GetSongKEY share this API, so one search returns both the tempo and the key
@register("getsongbpm")
class GetSongBPM(Provider):
    gives = {"bpm", "key"}

    def query(self, track):
        base_title, first_artist = search_terms(track.artist, track.title)
        return f"song:{base_title} artist:{first_artist}"

    def search(self, query):
        results = self.get(URL, {"api_key": self.api_key, "type": "both", "lookup": query}).json().get("search")
        # A miss comes back as {"error": "no result"} rather than a list
        return results if isinstance(results, list) else []

    def candidate(self, raw):
        return raw.get("artist", {}).get("name", ""), raw.get("title", ""), None

    def values(self, raw):
        tempo = raw.get("tempo")
        return {"bpm": float(tempo) if tempo else None, "key": to_camelot(raw.get("key_of"))}
