from matching import search_terms
from providers import Provider, register

URL = "https://itunes.apple.com/search"

# iTunes has no bpm or key, but its previews fill a lot of deezer's gaps for audio analysis
@register("itunes")
class ITunes(Provider):
    gives = {"preview"}

    def query(self, track):
        base_title, first_artist = search_terms(track.artist, track.title)
        return f"{first_artist} {base_title}"

    def search(self, query):
        return self.get(URL, {"term": query, "entity": "song", "limit": 25}).json().get("results", [])

    def candidate(self, raw):
        seconds = raw["trackTimeMillis"] / 1000 if raw.get("trackTimeMillis") else None
        return raw.get("artistName", ""), raw.get("trackName", ""), seconds

    def values(self, raw):
        return {"preview_url": raw.get("previewUrl") or None}
