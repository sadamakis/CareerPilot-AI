"""Shared HTTP client. Access rules live here so that no job source can skip them."""

from __future__ import annotations

import ipaddress
import ssl
import time
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import truststore

from careerpilot import __version__, modes

USER_AGENT = f"CareerPilot/{__version__} (personal job-search assistant)"

# Sites whose terms prohibit automated access. Links to them are kept as leads, never fetched.
NO_AUTOMATION_HOSTS = ("linkedin.com", "lnkd.in", "indeed.com", "glassdoor.com")

MAX_PAGE_BYTES = 5_000_000


class AccessNotAllowed(RuntimeError):
    """The request was refused by our own access rules; nothing was sent."""


def host_matches(host: str, domains: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in domains)


def is_no_automation_url(url: str) -> bool:
    return host_matches(urlsplit(url).hostname or "", NO_AUTOMATION_HOSTS)


def _guard(request: httpx.Request) -> None:
    host = request.url.host
    if request.url.scheme not in ("http", "https"):
        raise AccessNotAllowed(f"Unsupported URL scheme: {request.url.scheme}")
    if host_matches(host, NO_AUTOMATION_HOSTS):
        raise AccessNotAllowed(f"{host} does not permit automated access")
    try:
        internal = not ipaddress.ip_address(host.strip("[]")).is_global
    except ValueError:
        internal = host == "localhost" or "." not in host
    if internal:
        raise AccessNotAllowed(f"{host} is not a public address")


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    if transport is None:
        modes.require_network("reading job sites")
    # truststore uses the Windows certificate store, needed behind TLS-inspecting proxies.
    return httpx.Client(
        transport=transport,
        verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        headers={"User-Agent": USER_AGENT},
        timeout=30,
        follow_redirects=False,
        event_hooks={"request": [_guard]},
    )


def get_json(
    client: httpx.Client,
    url: str,
    params: dict | None = None,
    *,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
):
    """GET JSON, backing off on rate limits and transient server errors."""
    for attempt in range(1, attempts + 1):
        response = client.get(url, params=params, headers={"Accept": "application/json"})
        transient = response.status_code == 429 or response.status_code >= 500
        if not transient or attempt == attempts:
            break
        retry_after = response.headers.get("Retry-After", "")
        sleep(min(float(retry_after) if retry_after.isdigit() else 2.0**attempt, 60))
    response.raise_for_status()
    return response.json()


def _robots_allow(client: httpx.Client, url: str) -> bool:
    parts = urlsplit(url)
    try:
        response = client.get(f"{parts.scheme}://{parts.netloc}/robots.txt")
    except httpx.HTTPError:
        return False
    if response.is_server_error:
        return False
    if not response.is_success:
        return True
    parser = RobotFileParser()
    parser.parse(response.text.splitlines())
    return parser.can_fetch(USER_AGENT, url)


def get_page(client: httpx.Client, url: str) -> tuple[str, str]:
    """Fetch a public page, honoring robots.txt at every redirect. Returns (final_url, html)."""
    for _ in range(6):
        if not _robots_allow(client, url):
            raise AccessNotAllowed(f"robots.txt does not permit fetching {url}")
        response = client.get(url)
        if response.is_redirect:
            url = urljoin(url, response.headers["Location"])
            continue
        response.raise_for_status()
        if len(response.content) > MAX_PAGE_BYTES:
            raise AccessNotAllowed(f"Page is too large: {url}")
        return url, response.text
    raise AccessNotAllowed("Too many redirects")
