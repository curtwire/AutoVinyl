# The shared interface every bpm/key source implements. Each source is one module in this folder that
# subclasses Provider and registers itself with @register("name"); it is switched on by an entry in config.py

# Import standard libraries
import importlib
import pkgutil
import threading
import time
from dataclasses import dataclass

# Import third party libraries
import requests

from matching import is_same_track

HEADERS = {"User-Agent": "AutoVinyl/0.1"}

# A loose-pass match is less certain than a strict one, so its vote counts for less
LOOSE_CONFIDENCE = 0.6

@dataclass
class Track:
    track_id: int
    artist: str
    title: str
    duration: str | None
    isrc: str | None = None         # filled in from an earlier tier's match, for sources that look up by ISRC

@dataclass
class Result:
    outcome: str                    # "match", "miss", "error" or "rate_limited"
    query: str = ""
    bpm: float | None = None
    key: str | None = None          # Camelot notation
    preview_url: str | None = None
    isrc: str | None = None
    confidence: float = 0.0         # 1.0 for a strict match, LOOSE_CONFIDENCE for a loose one
    raw: dict | None = None         # the matched search result, or the error

class RateLimited(Exception):
    pass

REGISTRY = {}

def register(name):
    def decorator(cls):
        cls.name = name
        REGISTRY[name] = cls
        return cls
    return decorator

class Provider:
    name = ""
    # Which of "bpm", "key" and "preview" this source can return, so it is skipped when none are still needed
    gives = set()

    def __init__(self, tier, trust, rate_limit, api_key=None):
        self.tier, self.trust, self.rate_limit, self.api_key = tier, trust, rate_limit, api_key
        self.session = requests.Session()
        self._lock = threading.Lock()
        self._last_request = 0.0
        # The last search, so the loose pass re-reads it rather than sending the same query again
        self._cached = (None, None)

    # A GET that waits out this source's rate limit and raises on a failed response
    def get(self, url, params=None):
        with self._lock:
            time.sleep(max(0.0, self._last_request + self.rate_limit - time.monotonic()))
            self._last_request = time.monotonic()
        response = self.session.get(url, headers=HEADERS, params=params, timeout=20)
        if response.status_code == 429:
            raise RateLimited()
        response.raise_for_status()
        return response

    # Each source fills these in
    def query(self, track):
        """The search string sent for a track"""
        raise NotImplementedError

    def search(self, query):
        """The raw search results for a query"""
        raise NotImplementedError

    def candidate(self, raw):
        """(artist, title, duration in seconds or None) of one search result"""
        raise NotImplementedError

    def values(self, raw):
        """The bpm, key and/or preview_url of a matched search result, as a dict"""
        raise NotImplementedError

    # Look a track up, returning the first search result that is the same track.
    # The loose pass still prefers a strict match, so it never downgrades one
    def lookup(self, track, loose=False):
        query = self.query(track)
        try:
            if self._cached[0] != query:
                self._cached = (query, self.search(query))
            for loose_mode in ((False, True) if loose else (False,)):
                for raw in self._cached[1]:
                    if is_same_track(track.artist, track.title, track.duration, *self.candidate(raw), loose=loose_mode):
                        return Result("match", query, confidence=LOOSE_CONFIDENCE if loose_mode else 1.0,
                                      raw=raw, **self.values(raw))
        except RateLimited:
            return Result("rate_limited", query)
        except (requests.RequestException, ValueError, KeyError) as error:
            return Result("error", query, raw={"error": str(error)})
        return Result("miss", query)

# Import every module in this folder so each one registers itself
for module in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{module.name}")
