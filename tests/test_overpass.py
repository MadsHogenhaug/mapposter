"""Server fallback with fake responses: no network."""

import pytest
import requests

from mapposter import overpass

DATA = {"data": "[out:json];node(1);out;"}
GOOD = {"elements": [], "osm3s": {"timestamp_osm_base": "2026-12-18T10:00:00Z"}}


class FakeResponse:
    def __init__(self, status=200, body=None, text=False):
        self.status_code, self._body, self._text = status, body, text
        self.ok = 200 <= status < 300

    def json(self):
        if self._text:
            raise ValueError("not json")
        return self._body


@pytest.fixture
def fake(monkeypatch):
    """Script server answers per host; record posts, sleeps, cache writes and log lines."""
    state = {"answers": {}, "posts": [], "sleeps": [], "saved": [], "log": [], "cache": {}}

    def post(url, **kwargs):
        host = url.split("/")[2]
        state["posts"].append(host)
        answer = state["answers"][host]
        if isinstance(answer, list):           # a different answer per round
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(overpass.requests, "post", post)
    monkeypatch.setattr(overpass, "sleep", lambda s: state["sleeps"].append(s))
    monkeypatch.setattr(overpass, "log", state["log"].append)
    monkeypatch.setattr(overpass._http, "_retrieve_from_cache", lambda url: state["cache"].get(url))
    monkeypatch.setattr(overpass._http, "_save_to_cache",
                        lambda url, js, ok: state["saved"].append(url.split("/")[2]))
    monkeypatch.setenv("MAPPOSTER_OVERPASS", "https://a.test/api,https://b.test/api")
    return state


def test_busy_server_falls_through_to_next(fake):
    fake["answers"] = {"a.test": FakeResponse(502), "b.test": FakeResponse(200, GOOD)}
    assert overpass.overpass_request(DATA) == GOOD
    assert fake["posts"] == ["a.test", "b.test"]
    assert fake["sleeps"] == []                       # no waiting when another server works
    assert fake["saved"] == ["b.test"]
    assert any("answered by b.test (data as of 2026-12-18)" in line for line in fake["log"])


@pytest.mark.parametrize("bad", [
    FakeResponse(200, text=True),                                  # HTML error page
    FakeResponse(200, {"elements": [], "remark": "runtime error: Query timed out"}),
    FakeResponse(429), FakeResponse(500),
    requests.ConnectionError("down"), requests.Timeout("slow"),
])
def test_each_kind_of_failure_moves_on(fake, bad):
    fake["answers"] = {"a.test": bad, "b.test": FakeResponse(200, GOOD)}
    assert overpass.overpass_request(DATA) == GOOD


def test_all_fail_then_retry_rounds_then_give_up(fake):
    fake["answers"] = {"a.test": FakeResponse(504), "b.test": FakeResponse(429)}
    with pytest.raises(overpass.ServersBusy, match="a.test: busy \\(504\\)"):
        overpass.overpass_request(DATA)
    assert fake["sleeps"] == list(overpass.ROUND_PAUSES)
    assert len(fake["posts"]) == 2 * (len(overpass.ROUND_PAUSES) + 1)


def test_second_round_can_succeed(fake):
    fake["answers"] = {"a.test": [FakeResponse(502), FakeResponse(200, GOOD)],
                       "b.test": [FakeResponse(502)]}
    assert overpass.overpass_request(DATA) == GOOD
    assert fake["sleeps"] == [overpass.ROUND_PAUSES[0]]


def test_cache_from_any_server_is_used_without_posting(fake):
    b_url = overpass._prepared("https://b.test/api/interpreter", DATA)
    fake["cache"][b_url] = GOOD
    assert overpass.overpass_request(DATA) == GOOD
    assert fake["posts"] == []


def test_remark_without_error_is_kept(fake):
    body = {"elements": [], "remark": "note: something harmless"}
    fake["answers"] = {"a.test": FakeResponse(200, body)}
    assert overpass.overpass_request(DATA) == body


def test_install_replaces_osmnx_request():
    overpass.install()
    assert overpass._overpass._overpass_request is overpass.overpass_request


def test_default_servers_without_env(monkeypatch):
    monkeypatch.delenv("MAPPOSTER_OVERPASS", raising=False)
    assert overpass.servers() == overpass.DEFAULT_SERVERS
