"""Central settings for the scraper.

Why a single config module:
- Every limit (delay, retries, stop rules) lives in one place, so it is easy to
  review that the scraper stays polite.
- Values come from environment variables with safe defaults, so the VM's cron
  job can change them without code changes, and secrets never live in code.
- Loading is a pure function (no folders created, no network calls), so
  importing this module has no side effects and is trivial to test.
"""

import os
from dataclasses import dataclass
from pathlib import Path

# Honest, identifiable User-Agent: says who we are and where to read about us.
# Override ITEKA_USER_AGENT to point at your own public repo URL.
DEFAULT_USER_AGENT = (
    "iteka-prices/0.1 (learning project; daily, rate-limited; "
    "+https://github.com/moonicer/iteka-prices)"
)


@dataclass(frozen=True)
class Settings:
    base_url: str = "https://i-teka.kz"
    city: str = "astana"
    # Which dt= folder to write to (YYYY-MM-DD); None = today in Kazakhstan.
    # The nightly job fixes it once, so a run that passes midnight stays one day.
    run_date: str | None = None
    user_agent: str = DEFAULT_USER_AGENT

    # Politeness: one request at a time, delay_s ± jitter_s between requests.
    delay_s: float = 4.0
    jitter_s: float = 1.5
    timeout_s: float = 30.0

    # Failure handling: retry transient errors a little, then give up loudly.
    max_retries: int = 2
    max_consecutive_errors: int = 5

    # Where raw HTML snapshots go (local disk for now, S3 later).
    data_dir: Path = Path("data")


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def load_settings() -> Settings:
    """Build Settings from ITEKA_* environment variables."""
    d = Settings()
    s = Settings(
        base_url=_env("ITEKA_BASE_URL", d.base_url).rstrip("/"),
        city=_env("ITEKA_CITY", d.city),
        run_date=os.environ.get("ITEKA_DT") or None,
        user_agent=_env("ITEKA_USER_AGENT", d.user_agent),
        delay_s=float(_env("ITEKA_DELAY_S", str(d.delay_s))),
        jitter_s=float(_env("ITEKA_JITTER_S", str(d.jitter_s))),
        timeout_s=float(_env("ITEKA_TIMEOUT_S", str(d.timeout_s))),
        max_retries=int(_env("ITEKA_MAX_RETRIES", str(d.max_retries))),
        max_consecutive_errors=int(
            _env("ITEKA_MAX_CONSECUTIVE_ERRORS", str(d.max_consecutive_errors))
        ),
        data_dir=Path(_env("ITEKA_DATA_DIR", str(d.data_dir))),
    )
    # Guardrail: never allow a config that would hammer the site.
    if s.delay_s - s.jitter_s < 2.0:
        raise ValueError("delay_s - jitter_s must be >= 2 seconds (politeness floor)")
    return s
