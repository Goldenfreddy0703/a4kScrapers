# -*- coding: utf-8 -*-

from . import torrent
from . import hosters
from . import direct

def get_torrent():
    return torrent.__all__

def get_hosters():
    return hosters.__all__

def get_direct():
    return direct.__all__

# Optional hint for addons that scrape in tiers (Prism); others ignore it.
# Unlisted scrapers default to tier 1.
_TIERS = (
    ('torrentio', 'comet', 'mediafusion', 'meteor', 'aiostreams', 'zilean',
     'torz', 'bitmagnet', 'torrentsdb', 'cached', 'dmm'),
    ('animetosho', 'nyaa', 'nekobt', 'subsplease', 'tokyotosho', 'tsukihime'),
    ('bitsearch', 'knaben', 'torrentscsv', 'eztv', 'kickass', 'piratebay',
     'yts', 'torlock', 'torrentfunk', 'therarbg'),
    ('kickass2', 'leet', 'magnetdl', 'showrss'),
)
_ANIME_TIER = 2

def get_provider_info():
    return {
        name: {'tier': tier, 'anime_only': tier == _ANIME_TIER}
        for tier, names in enumerate(_TIERS, 1)
        for name in names
    }
