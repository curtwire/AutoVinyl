# Which bpm/key sources run, and how. Each name matches a module in providers/.
#   tier:        1 runs in parallel for every track; 2 runs only when tier 1 doesn't agree
#   trust:       weight of the source's vote, used to break ties when sources disagree
#   enabled:     set False to switch a source off
#   rate_limit:  minimum seconds between two requests to the source
#   api_key_env: the .env variable holding the source's API key, or None if it needs none.
#                A source whose key isn't set is skipped
PROVIDERS = {
    "getsongbpm": {"tier": 1, "trust": 1.0, "enabled": True, "rate_limit": 1.0, "api_key_env": "GETSONGBPM_API_KEY"},
    "deezer":     {"tier": 1, "trust": 0.9, "enabled": True, "rate_limit": 0.2, "api_key_env": None},
    # Tier 2 so it can use the ISRC deezer found; tempo and key are Spotify-style audio features
    "reccobeats": {"tier": 2, "trust": 0.8, "enabled": True, "rate_limit": 0.5, "api_key_env": None},
    # Only supplies a preview clip for audio analysis, so its trust is unused
    "itunes":     {"tier": 2, "trust": 0.5, "enabled": True, "rate_limit": 3.0, "api_key_env": None},
}

# Tier 3: estimate bpm and key from a preview clip when the APIs still haven't agreed
AUDIO_ANALYSIS = {"enabled": True, "trust": 0.6}
