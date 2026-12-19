# -*- coding: utf-8 -*-

import re
from urllib.parse import unquote
from providerModules.a4kScrapers import core
from providerModules.a4kScrapers.polite import PoliteRequest

class sources(core.DefaultSources):
    def __init__(self, *args, **kwargs):
        # at most 5 requests a lookup across all mirrors; a server error ends that domain
        super(sources, self).__init__(__name__, *args, request=PoliteRequest(
            'kickass2', max_requests=5, stop_5xx=True), **kwargs)
        self._request.cancel_token = self._cancellation_token

    def _search_request(self, url, query):
        if not query:
            return []
        # The site no longer returns rows for the "category:movies|tv" suffix (empty page), and
        # the page number belongs in the path, before the query string.  Movie/TV filtering is
        # done by the a4k title filters, so a plain query is enough.
        query = core.quote_plus(query).replace('+', '%20')
        any_success = False
        results = []
        for page_path in ['']:   # page 1 only: the limit is per query
            request_url = url.base + '/usearch/%s/%s?field=size&sorder=desc' % (query, page_path)
            response = self._request.get(request_url)
            if response is None or response.status_code != 200:
                continue
            any_success = True
            try:
                rows = re.findall(r'<tr[^>]*id="torrent_latest_torrents"[^>]*>(.*?)</tr>', response.text, re.DOTALL)
            except:
                continue
            for row in rows:
                try:
                    columns = re.findall(r'<td[^>]*>(.*?)</td>', row, re.DOTALL)
                    if len(columns) < 4:
                        continue
                    raw = unquote(columns[0].replace('&amp;', '&'))
                    magnet_match = re.search(r'(magnet:.+?)(?:&tr=|")', raw, re.I)
                    if not magnet_match:
                        continue
                    magnet_url = magnet_match.group(1).replace(' ', '.')
                    hash_match = re.search(r'btih:(.*?)&', magnet_url, re.I)
                    if not hash_match:
                        continue
                    dn_match = re.search(r'&dn=(.*?)(?:&|$)', magnet_url)
                    title = dn_match.group(1) if dn_match else ''
                    size_text = re.sub(r'<[^>]+>', '', columns[1]).strip() if len(columns) > 1 else ''
                    try:
                        seeds = int(re.sub(r'<[^>]+>', '', columns[3]).strip().replace(',', ''))
                    except:
                        seeds = 0
                    results.append({
                        'title': title,
                        'hash': hash_match.group(1),
                        'size_text': size_text,
                        'seeds': seeds,
                    })
                except:
                    continue
        if not any_success:
            self._request.exc_msg = ''
            return None
        return results

    def _soup_filter(self, response):
        return response

    def _title_filter(self, el):
        return el.get('title', '')

    def _info(self, el, url, torrent):
        torrent['hash'] = el.get('hash', '')
        try:
            torrent['size'] = core.source_utils.de_string_size(el.get('size_text', ''))
        except:
            torrent['size'] = 0
        torrent['seeds'] = el.get('seeds', 0)
        return torrent
