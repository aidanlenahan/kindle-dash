"""A small stand-in for `requests`, so the renderer's data code runs unchanged in the browser.

Three kinds of address:
- demo services (Spotify, Todontist, ntfy, the calendar): answered by demo.py, nothing leaves the page;
- open APIs that allow cross-origin requests (Open-Meteo, Wikipedia, zippopotam.us): fetched live
  with a synchronous XMLHttpRequest (allowed in the web worker the simulator runs in);
- everything else (news feeds, articles, Yahoo Finance): not reachable from a browser, so the call fails
  and kdcore's file cache answers instead. The site's build fills that cache from a snapshot.
"""
from __future__ import annotations

import json as _json
import sys
from urllib.parse import quote as _quote, urlencode, urlparse

LIVE = {"api.open-meteo.com", "air-quality-api.open-meteo.com", "en.wikipedia.org", "api.zippopotam.us"}


class RequestException(Exception):
    pass


class ConnectionError(RequestException):  # noqa: A001 (same name as requests')
    pass


class HTTPError(RequestException):
    pass


class Timeout(RequestException):
    pass


class exceptions:  # noqa: N801
    RequestException = RequestException
    ConnectionError = ConnectionError
    HTTPError = HTTPError
    Timeout = Timeout


class utils:  # noqa: N801
    quote = staticmethod(_quote)


class Response:
    def __init__(self, status_code: int = 200, content: bytes = b"", url: str = ""):
        self.status_code = status_code
        self.content = content
        self.url = url

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return _json.loads(self.content)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise HTTPError(f"{self.status_code} for {self.url}")


def _with_params(url: str, params) -> str:
    if not params:
        return url
    return url + ("&" if "?" in url else "?") + urlencode(params, doseq=True)


def _fetch(url: str) -> Response:
    if sys.platform == "emscripten":
        from js import Uint8Array, XMLHttpRequest
        x = XMLHttpRequest.new()
        x.open("GET", url, False)
        x.responseType = "arraybuffer"
        try:
            x.send(None)
        except Exception as e:  # network error / CORS refusal
            raise ConnectionError(str(e)[:80]) from None
        if not x.status:
            raise ConnectionError(f"can't reach {urlparse(url).hostname}")
        return Response(int(x.status), Uint8Array.new(x.response).to_bytes(), url)
    # outside the browser (testing the simulator with plain Python)
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "kindle-dash-sim"}),
                                    timeout=15) as r:
            return Response(r.status, r.read(), url)
    except urllib.error.HTTPError as e:
        return Response(e.code, e.read(), url)
    except OSError as e:
        raise ConnectionError(str(e)[:80]) from None


def request(method: str, url: str, params=None, data=None, json=None, headers=None, timeout=None,
            auth=None, allow_redirects=True, **_kw) -> Response:
    import demo
    full = _with_params(url, params)
    u = urlparse(full)
    answer = demo.handle(method.upper(), u, data=data, json=json)
    if answer is not None:
        status, body = answer
        if isinstance(body, (dict, list)):
            body = _json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        return Response(status, body or b"", full)
    if u.hostname in LIVE and method.upper() == "GET":
        return _fetch(full)
    raise ConnectionError(f"{u.hostname} isn't reachable from the simulator")


def get(url, **kw) -> Response:
    return request("GET", url, **kw)


def post(url, **kw) -> Response:
    return request("POST", url, **kw)


def put(url, **kw) -> Response:
    return request("PUT", url, **kw)
