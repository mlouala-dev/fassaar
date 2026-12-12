"""Moteur de traduction et de rapports Fassaar."""

import os
from pathlib import Path


_PACKAGE = Path(__file__).resolve().parent
DEFAULT_CONFIG = _PACKAGE / "config.yml"
DEFAULT_LEXICON = _PACKAGE / "rsc" / "demo-lexicon.sqlite"
DEFAULT_FREQUENCY_LIST = _PACKAGE / "rsc" / "freqlist.txt"


def _cache_directory():
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Fassaar" / ".cache"
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    cache = Path(xdg_cache) if xdg_cache else Path.home() / ".cache"
    return cache / "fassaar"


DEFAULT_INDEX = _cache_directory() / "lexicon-search.sqlite"
