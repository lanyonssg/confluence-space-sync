"""The plugin's settings in _config.yml."""
from dataclasses import dataclass
from urllib.parse import urlsplit

SETTINGS = "confluence-space-sync"


@dataclass(frozen=True)
class Settings:
    url: str  # up to and including /wiki
    spaces: dict  # {space key: collection name}


def load_settings(site):
    """The settings, or None (after a warning) if they can't be used."""
    try:
        return _parse(site)
    except ValueError as exc:
        print(f"WARNING: confluence: not syncing, because {exc}")
        return None


def _parse(site):
    settings = site.get(SETTINGS)
    if not isinstance(settings, dict):
        raise ValueError(f"_config.yml has no {SETTINGS} settings")
    url = settings.get("url")
    parts = urlsplit(url) if isinstance(url, str) else None
    # The API token is sent there, so it has to be encrypted.
    if not parts or not parts.hostname or (parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1")):
        raise ValueError(f"{SETTINGS}.url must be like https://example.atlassian.net/wiki, not {url!r}")
    spaces = settings.get("spaces")
    if not isinstance(spaces, dict) or not spaces:
        raise ValueError(f"{SETTINGS}.spaces must list space keys and collections, like `DOCS: docs`")
    names = [collection["name"] for collection in site.get("collections") or []]
    for key, collection in spaces.items():
        if not isinstance(key, str):
            raise ValueError(f"the space key {key!r} needs quotes in _config.yml")
        if collection not in names:
            raise ValueError(f"space {key} is set to {collection!r}, which isn't a collection in _config.yml")
    return Settings(url.rstrip("/"), spaces)
