# -*- coding: utf-8 -*-

from providerModules.a4kScrapers import core

# Scrapers that stay in the pack but are not listed, so Seren neither offers nor runs them (2.99.165).
# dmm: debridmediamanager.com answers every tool request with HTTP 403 and its torrent API now needs a paid sponsor key;
# dmm.py, its urls.json entry and its place in core._FALLBACK_ON_EMPTY are kept for the day DMM opens up again.
# To bring a scraper back, remove its name from this set.
_HIDDEN = {'dmm'}

__all__ = [name for name in core.get_all_relative_py_files(__file__) if name not in _HIDDEN]
