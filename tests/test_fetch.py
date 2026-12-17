import httpx
import pytest

from iteka import fetch
from iteka.config import Settings
from iteka.fetch import (
    DisallowedByRobots,
    PageFailed,
    PoliteFetcher,
    SiteDown,
    StopScraping,
    exit_code,
)


def make_fetcher(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(fetch.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    return PoliteFetcher(Settings(base_url="https://test.local", delay_s=0, jitter_s=0))


def test_page_that_keeps_failing_raises_pagefailed(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        # The handler plays the server: look at the request, return a response.
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(500)

    f = make_fetcher(monkeypatch, handler)
    with pytest.raises(PageFailed):
        f.get("/some/page")


def test_403_stops_the_whole_run(monkeypatch):
    # 403 means "you are blocked": never retry, never skip, stop everything.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(403)

    f = make_fetcher(monkeypatch, handler)
    with pytest.raises(StopScraping):
        f.get("/some/page")


def test_disallowed_url_is_never_requested(monkeypatch):
    # robots.txt is checked BEFORE the request, so the server must never
    # even see a forbidden URL. We record every path the "server" gets.
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /cart/")
        return httpx.Response(200, text="<html>ok</html>")

    f = make_fetcher(monkeypatch, handler)
    with pytest.raises(DisallowedByRobots):
        f.get("/cart/checkout")
    assert seen == ["/robots.txt"]


def test_failing_page_is_tried_exactly_max_retries_plus_one_times(monkeypatch):
    # Guards politeness: a bug in the retry loop could hit one URL forever.
    page_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal page_requests
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        page_requests += 1
        return httpx.Response(500)

    f = make_fetcher(monkeypatch, handler)  # default max_retries=2
    with pytest.raises(PageFailed):
        f.get("/some/page")
    assert page_requests == 3

def test_timeouts_in_a_row_mean_site_down_not_blocked(monkeypatch):
    # 2026-12-17: the site timed out for everyone. That must not end the day
    # like a block (exit 2): it is SiteDown, and the jobs retry in an hour (3).
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        raise httpx.ReadTimeout("The read operation timed out", request=request)

    f = make_fetcher(monkeypatch, handler)
    with pytest.raises(SiteDown) as stopped:
        for n in range(5):
            try:
                f.get(f"/page/{n}")
            except PageFailed:
                pass  # one bad page is skipped; the run goes on until 5 in a row
    assert exit_code(stopped.value) == 3


def test_a_block_is_still_final(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(403)

    f = make_fetcher(monkeypatch, handler)
    with pytest.raises(StopScraping) as stopped:
        f.get("/some/page")
    assert not isinstance(stopped.value, SiteDown)
    assert exit_code(stopped.value) == 2
