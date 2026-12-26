"""Overpass requests with fallback across public servers.

osmnx sends every query to one server, and when that server is busy (HTTP
429/502/504) it waits 55 s and asks the same server again, forever. With the
main server at capacity that meant 10-15 minute waits. This module replaces
osmnx's request function: it asks the servers in turn, moves on at once when
one is busy or broken, and only pauses after all of them have failed.

The osmnx cache is checked for every server first, so data already downloaded
from any of them is reused.

Override the server list with MAPPOSTER_OVERPASS="https://a/api,https://b/api".
"""

import os
import time
from urllib.parse import urlparse

import osmnx as ox
import requests
from osmnx import _http, _overpass
from osmnx.features import _POLYGON_FEATURES

DEFAULT_SERVERS = [
    "https://overpass-api.de/api",            # the main one: freshest data, often busy
    "https://overpass.private.coffee/api",
    "https://overpass.kumi.systems/api",      # data can lag by months
    "https://maps.mail.ru/osm/tools/overpass/api",
]
BUSY = {429, 502, 503, 504}
ROUND_PAUSES = (20, 60)     # seconds to wait before the 2nd and 3rd round
CONNECT_TIMEOUT = 10        # seconds
READ_TIMEOUT = 240          # seconds; big areas legitimately take a while


class ServersBusy(RuntimeError):
    """No server could answer the query."""
    code = "busy"


log = print   # set by the caller to route progress lines (CLI print, web job log)
sleep = time.sleep
keep_tags = None   # set by the caller: the tag names it needs, None = all of them


def servers():
    env = os.environ.get("MAPPOSTER_OVERPASS", "")
    return [s.strip().rstrip("/") for s in env.split(",") if s.strip()] or DEFAULT_SERVERS


def _prepared(url, data):
    """The URL osmnx uses as the cache key for this query on this server."""
    return str(requests.Request("GET", url, params=data).prepare().url)


def _try(url, data):
    """One attempt. Returns (json, None) on success or (None, reason) on failure."""
    try:
        resp = requests.post(url, data=data, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                             headers=_http._get_http_headers(), **ox.settings.requests_kwargs)
    except requests.RequestException as e:
        return None, type(e).__name__
    if resp.status_code in BUSY:
        return None, f"busy ({resp.status_code})"
    if not resp.ok:
        return None, f"HTTP {resp.status_code}"
    try:
        result = resp.json()
    except ValueError:
        return None, "error page instead of data"
    if not isinstance(result, dict):
        return None, "unexpected answer"
    remark = str(result.get("remark", ""))
    if "error" in remark.lower():     # e.g. a timeout part-way: results would be incomplete
        return None, remark[:90]
    return result, None


def trim_tags(result, keep):
    """Drop the tags nobody needs from an answer, in place.

    osmnx makes one table column per tag name, so the hundreds of unused ones in
    a city cost close to a gigabyte. Tags osmnx reads itself always stay: they
    decide whether a closed way is an area, and what kind of relation it is.
    """
    if keep is None:
        return result
    keep = {*keep, *_POLYGON_FEATURES, "area", "type"}
    for element in result.get("elements", []):
        if "tags" in element:
            element["tags"] = {k: v for k, v in element["tags"].items() if k in keep}
    return result


def overpass_request(data):
    """Drop-in replacement for osmnx._overpass._overpass_request."""
    urls = [s + "/interpreter" for s in servers()]
    for url in urls:
        cached = _http._retrieve_from_cache(_prepared(url, data))
        if isinstance(cached, dict):
            log(f"  using cached data (from {urlparse(url).hostname})")
            return trim_tags(cached, keep_tags)

    reasons = []
    for round_no in range(len(ROUND_PAUSES) + 1):
        if round_no:
            pause = ROUND_PAUSES[round_no - 1]
            log(f"  all servers failed; trying again in {pause} s ...")
            sleep(pause)
        reasons = []
        for url in urls:
            host = urlparse(url).hostname
            result, reason = _try(url, data)
            if result is None:
                log(f"  {host}: {reason}, trying the next server")
                reasons.append(f"{host}: {reason}")
                continue
            stamp = result.get("osm3s", {}).get("timestamp_osm_base", "")
            log(f"  answered by {host}" + (f" (data as of {stamp[:10]})" if stamp else ""))
            _http._save_to_cache(_prepared(url, data), result, True)
            return trim_tags(result, keep_tags)   # the cache keeps every tag
    raise ServersBusy("No map data server could answer right now. Try again in a while.\n  "
                      + "\n  ".join(reasons))


def install():
    """Route osmnx's Overpass queries through overpass_request."""
    _overpass._overpass_request = overpass_request
