"""Polite HTTP fetcher for i-teka.kz.

Rules this module enforces (and why):
- robots.txt is checked before every URL. We use `protego` instead of the
  stdlib `urllib.robotparser` because i-teka's rules use wildcards like
  `/*/*?searchstr=*`, which the stdlib parser does not understand.
- One request at a time, with `delay_s ± jitter_s` between requests. Jitter
  avoids a perfectly regular beat; the floor is enforced in config.py.
- Honest User-Agent (from config). No proxies, no IP rotation, no spoofing.
- Transient errors (timeouts, 5xx, 429 with a short Retry-After) are retried a
  little with backoff. Signs that the site does not want us (403, CAPTCHA,
  long Retry-After) stop the whole run immediately: we never try to get around
  a block.
- After `max_consecutive_errors` failures in a row (timeouts, 5xx) we stop:
  the site or the network is down, and hammering won't fix it. That is
  SiteDown, not a block: the jobs try again an hour later, while a block (403,
  CAPTCHA, long Retry-After) ends the day. Seen on 2026-12-17: the site timed
  out for everyone, and treating that like a block lost the whole day.
"""

import logging
import random
import time
from urllib.parse import urljoin

import httpx
from protego import Protego

from iteka.config import Settings

log = logging.getLogger(__name__)

# Text that suggests a bot-check page instead of real content.
CAPTCHA_MARKERS = ("captcha", "g-recaptcha", "cf-challenge", "hcaptcha")

MAX_RETRY_AFTER_S = 120  # Longer than this means "go away", not "wait a bit".


class StopScraping(Exception):
    """The site signalled we should stop (block, CAPTCHA, too many errors)."""


class SiteDown(StopScraping):
    """Many timeouts or 5xx errors in a row: the site (or our network) is down.

    Stop now, like any StopScraping, but it is not a sign that the site wants
    us gone, so the jobs may try again later (exit code 3, see EXIT_SITE_DOWN).
    """


EXIT_BLOCKED = 2  # exit code: the site wants us gone; final for the day
EXIT_SITE_DOWN = 3  # exit code: the site isn't answering; try again in an hour


def exit_code(e: StopScraping) -> int:
    """The exit code a crawler ends with after StopScraping."""
    return EXIT_SITE_DOWN if isinstance(e, SiteDown) else EXIT_BLOCKED


class PageFailed(Exception):
    """One page kept failing (5xx/timeouts) after all retries.

    The site itself is fine; the caller should skip this page and go on.
    """


class DisallowedByRobots(Exception):
    """robots.txt forbids this URL; the caller must skip it."""


class PoliteFetcher:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.client = httpx.Client(
            headers={"User-Agent": settings.user_agent, "Accept-Language": "ru"},
            timeout=settings.timeout_s,
            follow_redirects=True,
        )
        self._last_request_at = 0.0
        self._consecutive_errors = 0
        self._robots = self._load_robots()

    # Context manager so the HTTP connection is always closed.
    def __enter__(self) -> "PoliteFetcher":
        return self

    def __exit__(self, *exc: object) -> None:
        self.client.close()

    def _load_robots(self) -> Protego:
        url = urljoin(self.s.base_url, "/robots.txt")
        resp = self._request(url)
        if resp.status_code != 200:
            # No readable robots.txt: be conservative and refuse to crawl.
            raise StopScraping(f"robots.txt returned {resp.status_code}")
        self.robots_txt = resp.text
        return Protego.parse(resp.text)

    def allowed(self, url: str) -> bool:
        return self._robots.can_fetch(url, self.s.user_agent)

    def _wait_turn(self) -> None:
        """Sleep so there are delay_s ± jitter_s between the END of the last
        response and the start of the next request. (Counting from the start
        would let a slow server response eat our delay.)"""
        gap = self.s.delay_s + random.uniform(-self.s.jitter_s, self.s.jitter_s)
        wait = self._last_request_at + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def _request(self, url: str) -> httpx.Response:
        self._wait_turn()
        try:
            return self.client.get(url)
        finally:
            self._last_request_at = time.monotonic()  # response finished (or failed)

    def get(self, path_or_url: str) -> str | None:
        """Fetch a page politely. Returns HTML, or None for 404."""
        resp = self.get_response(path_or_url)
        return None if resp is None else resp.text

    def get_response(self, path_or_url: str) -> httpx.Response | None:
        """Same, but the whole response: for files that are not text (photos).

        Raises DisallowedByRobots for forbidden URLs, PageFailed when this one
        page keeps failing, and StopScraping when the whole run must end.
        """
        url = urljoin(self.s.base_url, path_or_url)
        if not self.allowed(url):
            raise DisallowedByRobots(url)

        for attempt in range(self.s.max_retries + 1):
            try:
                resp = self._request(url)
            except httpx.TransportError as e:  # timeouts, DNS, connection resets
                log.warning("network error on %s: %s", url, e)
                self._fail(url)
                self._backoff(attempt)
                continue

            code = resp.status_code
            if code == 200:
                is_text = "text/" in resp.headers.get("content-type", "text/")
                if is_text and any(m in resp.text[:20_000].lower() for m in CAPTCHA_MARKERS):
                    raise StopScraping(f"CAPTCHA page at {url}")
                self._consecutive_errors = 0
                return resp
            if code == 404:
                self._consecutive_errors = 0
                return None
            if code == 403:
                raise StopScraping(f"403 Forbidden at {url}: we are blocked")
            if code == 429:
                retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                if retry_after is None or retry_after > MAX_RETRY_AFTER_S:
                    raise StopScraping(f"429 at {url}, Retry-After={retry_after}")
                log.warning("429 at %s, waiting %ss as asked", url, retry_after)
                time.sleep(retry_after)
                continue
            if 500 <= code < 600:
                log.warning("server error %s on %s", code, url)
                self._fail(url)
                self._backoff(attempt)
                continue
            # Anything else (3xx loops, 4xx we don't expect): don't guess.
            raise StopScraping(f"unexpected status {code} at {url}")

        raise PageFailed(f"gave up on {url} after {self.s.max_retries + 1} attempts")

    def _fail(self, url: str) -> None:
        self._consecutive_errors += 1
        if self._consecutive_errors >= self.s.max_consecutive_errors:
            raise SiteDown(
                f"{self._consecutive_errors} errors in a row (last: {url})"
            )

    def _backoff(self, attempt: int) -> None:
        # Exponential backoff on top of the normal delay: 10s, 20s, 40s...
        time.sleep(10 * 2**attempt)


def _parse_retry_after(value: str | None) -> float | None:
    """Retry-After may be seconds or an HTTP date; we only trust seconds."""
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None
