"""
Low-level GitHub HTTP client.

Handles authentication, connection reuse, retries, and request execution
for both REST and GraphQL API calls.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Mapping
from typing import Any

import requests

from hiero_analytics.config.github import (
    BASE_URL,
    GITHUB_MAX_WORKERS,
    GITHUB_TOKEN,
    HTTP_TIMEOUT_SECONDS,
    REQUEST_DELAY_SECONDS,
    SECONDARY_RATE_LIMIT_FALLBACK_SECONDS,
)

from .adaptive_limiter import AdaptiveConcurrencyLimiter
from .dataset_store import offline_mode_enabled
from .rate_limit import (
    JSON,
    Action,
    RateLimitDecision,
    RateLimitPolicy,
    RateLimitSnapshot,
)
from .usage import UsageLedger

logger = logging.getLogger(__name__)

# One shared limiter for the whole process, so every GitHubClient (and every
# pipeline in run_all) throttles together when GitHub starts returning
# secondary-rate-limit 403s, and recovers together afterwards.
_LIMITER = AdaptiveConcurrencyLimiter(GITHUB_MAX_WORKERS)

MAX_RETRIES = 3
MAX_GRAPHQL_FRESH_RETRIES = 2
RETRY_STATUS_CODES = {500, 502, 503, 504}


class GitHubServerError(requests.HTTPError):
    """GitHub kept answering 5xx after every transport retry.

    A subclass of :class:`requests.HTTPError`, so existing ``except HTTPError`` and
    ``except Exception`` handlers keep working. Callers that can ask for less data
    (GraphQL pagination) catch it specifically and retry with a smaller page.
    """


def _apply_decision(decision: RateLimitDecision) -> Action:
    """Apply a policy decision's sleep side effect and return the action."""
    if decision.sleep_seconds > 0:
        time.sleep(decision.sleep_seconds)
    return decision.action


# --------------------------------------------------------
# HEADERS
# --------------------------------------------------------


def github_headers() -> dict[str, str]:
    """Build HTTP headers required for GitHub API requests."""
    headers: dict[str, str] = {
        "User-Agent": "hiero-analytics",
        "Accept": "application/vnd.github+json",
    }

    if not GITHUB_TOKEN:
        logger.warning("GITHUB_TOKEN not set. Unauthenticated rate limit is 60 requests/hour.")
        return headers

    logger.info("Using GITHUB_TOKEN for authenticated requests. API allows up to 5000 requests per hour.")
    headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return headers


# --------------------------------------------------------
# REST TRANSPORT
# --------------------------------------------------------


class _RestTransport:
    """Low-level HTTP execution shared by the REST and GraphQL paths.

    Owns exactly the transport-layer concerns — network retries, 5xx backoff,
    REST rate-limit headers, and secondary-rate-limit 403s — so the GraphQL
    policy loop above it never has to reason about HTTP.
    """

    def __init__(self, session: requests.Session, policy: RateLimitPolicy, usage: UsageLedger) -> None:
        """Wrap a shared session and rate-limit policy, recording usage to ``usage``."""
        self.session = session
        self._policy = policy
        self._usage = usage

    def request(
        self,
        method: str,
        url: str,
        *,
        graphql: bool = False,
        **kwargs: Any,
    ) -> requests.Response:
        """
        Handle low-level network retries and REST header-based rate limiting.

        ``graphql`` only labels the request for usage accounting; it does not
        change how the request is sent. Returns a successful HTTP response or
        raises.
        """
        if offline_mode_enabled():
            raise RuntimeError("GitHub requests are disabled in offline mode")
        for attempt in range(1, MAX_RETRIES + 1):
            logger.debug(
                "GitHub request -> %s %s (attempt %d)",
                method,
                url,
                attempt,
            )
            start = time.time()

            try:
                with _LIMITER.slot():
                    response = self.session.request(
                        method,
                        url,
                        timeout=HTTP_TIMEOUT_SECONDS,
                        **kwargs,
                    )
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    logger.error(
                        "GitHub request failed after %d attempts",
                        MAX_RETRIES,
                    )
                    raise
                logger.warning(
                    "Request error (%s). Retrying attempt %d...",
                    exc,
                    attempt + 1,
                )
                time.sleep(2**attempt)
                continue

            logger.debug("GitHub response <- %.2fs", time.time() - start)
            # Every response that reached us spent budget, retries included, so
            # this counts per attempt rather than per logical call.
            self._usage.record_request(graphql=graphql)

            # Check REST headers for all endpoints, including GraphQL.
            if response.status_code in RETRY_STATUS_CODES:
                if attempt == MAX_RETRIES:
                    logger.error(
                        "Server error %d after %d attempts",
                        response.status_code,
                        MAX_RETRIES,
                    )
                    raise GitHubServerError(
                        f"{response.status_code} Server Error after {MAX_RETRIES} attempts for url: {url}",
                        response=response,
                    )

                sleep_time = (2**attempt) + random.uniform(0, 1)  # noqa: S311 — backoff jitter, not crypto
                logger.warning(
                    "Server error %d. Retrying in %.2fs...",
                    response.status_code,
                    sleep_time,
                )
                time.sleep(sleep_time)
                continue

            snapshot = RateLimitSnapshot.from_rest_headers(response.headers)
            if snapshot:
                rest_decision = self._policy.check_rest_response(
                    snapshot,
                    status_code=response.status_code,
                    is_ok=response.ok,
                    attempt=attempt,
                    max_retries=MAX_RETRIES,
                )
                action = _apply_decision(rest_decision)
                if action == Action.DELAY_THEN_RETRY_LOOP:
                    logger.info("Retrying due to REST rate limit...")
                    continue

            if response.status_code == 403 and attempt < MAX_RETRIES:
                retry_after = response.headers.get("Retry-After")
                message = ""
                if retry_after is None:
                    try:
                        payload = response.json()
                        if isinstance(payload, dict):
                            message = str(payload.get("message", ""))
                    except ValueError:
                        message = ""
                is_rate_limited = "rate limit" in message.lower()

                if retry_after is not None or is_rate_limited:
                    _LIMITER.on_throttle()  # shrink request concurrency for the whole run
                    if retry_after is not None and retry_after.isdigit():
                        sleep_seconds = max(int(retry_after), 1)
                    else:
                        sleep_seconds = SECONDARY_RATE_LIMIT_FALLBACK_SECONDS
                    logger.warning(
                        "Secondary rate limit hit (403). Sleeping %ds before retry %d.",
                        sleep_seconds,
                        attempt + 1,
                    )
                    time.sleep(sleep_seconds)
                    continue

            response.raise_for_status()
            _LIMITER.on_success()  # clean response — let concurrency recover over time
            return response

        raise RuntimeError("Unreachable request state")


# --------------------------------------------------------
# CLIENT
# --------------------------------------------------------


class GitHubClient:
    """HTTP client for interacting with the GitHub API.

    Two thin request paths — a linear REST path and a GraphQL policy loop —
    share one session, one rate-limit policy, and one :class:`_RestTransport`,
    so transport concerns are handled in exactly one place.
    """

    def __init__(self) -> None:
        """Initialise session headers, rate-limit policy, and usage counters."""
        self.session: requests.Session = requests.Session()
        self.session.headers.update(github_headers())

        # Rate-limit policy: reads signals, returns decisions.
        self._policy = RateLimitPolicy()
        # Per-org / per-dataset attribution of every request (see usage.py).
        self.usage = UsageLedger()
        self._transport = _RestTransport(self.session, self._policy, self.usage)
        # Thread lock to protect usage counters during concurrent execution.
        self._lock = threading.Lock()

        # usage counters to keep track of API usage
        self.requests_made: int = 0
        self.cost_used: int = 0

    def _record_usage(
        self,
        data: JSON,
        *,
        is_graphql: bool,
    ) -> RateLimitSnapshot | None:
        """Extract rate-limit info from response and update usage counters."""
        with self._lock:
            self.requests_made += 1
            if not is_graphql:
                return None

            snapshot = RateLimitSnapshot.from_graphql_payload(data)
            if snapshot and snapshot.cost is not None:
                self.cost_used += snapshot.cost

        # Outside the client lock: the ledger has its own, and nesting them
        # would only add an ordering to get wrong.
        if snapshot:
            self.usage.record_graphql_rate_limit(cost=snapshot.cost, remaining=snapshot.remaining)
        return snapshot

    @staticmethod
    def _pace() -> None:
        """Apply the optional fixed inter-request delay."""
        if REQUEST_DELAY_SECONDS > 0:
            time.sleep(REQUEST_DELAY_SECONDS)

    # --------------------------------------------------------
    # PUBLIC API
    # --------------------------------------------------------

    def get(self, url: str, **kwargs: Any) -> JSON:
        """
        Execute a GET request to a GitHub REST endpoint.

        Args:
            url: Full GitHub API URL.
            **kwargs: Additional keyword arguments forwarded to the underlying request.

        Returns:
            Parsed JSON response.
        """
        response = self.get_response(url, **kwargs)
        data: JSON = response.json()
        return data

    def get_response(self, url: str, **kwargs: Any) -> requests.Response:
        """
        Execute a GET request and return the raw, status-aware response.

        Goes through the same transport as :meth:`get` (retries, rate-limit
        handling, concurrency limiter, usage accounting), but leaves the body
        unparsed so callers can inspect the status code, e.g. a ``202`` that
        means "still being generated" and carries no JSON to decode. Non-2xx
        responses still raise ``requests.HTTPError``.

        Args:
            url: Full GitHub API URL.
            **kwargs: Additional keyword arguments forwarded to the underlying request.

        Returns:
            The successful ``requests.Response``.
        """
        response = self._transport.request("GET", url, **kwargs)
        self._record_usage({}, is_graphql=False)
        self._pace()
        return response

    def get_bytes(self, url: str, **kwargs: Any) -> bytes:
        """
        Execute a GET request and return the raw response body.

        For endpoints that answer with a file rather than JSON, such as an
        Actions artifact archive. Goes through the same transport as :meth:`get`
        (retries, rate-limit handling), and follows redirects: the artifact
        endpoint answers 302 with a short-lived signed URL, to which ``requests``
        does not forward the Authorization header.

        Args:
            url: Full GitHub API URL.
            **kwargs: Additional keyword arguments forwarded to the underlying request.

        Returns:
            The response body, undecoded.
        """
        kwargs.setdefault("allow_redirects", True)
        response = self._transport.request("GET", url, **kwargs)
        content: bytes = response.content
        self._record_usage({}, is_graphql=False)
        self._pace()
        return content

    def graphql(self, query: str, variables: Mapping[str, Any]) -> JSON:
        """
        Execute a GraphQL query against the GitHub API.

        Retries with a fresh request on RATE_LIMIT errors (sleeping until the
        budget resets); any other GraphQL error raises via the policy.

        Args:
            query: GraphQL query string
            variables: Variables passed to the query

        Returns:
            Parsed JSON response
        """
        payload: JSON = {"query": query, "variables": dict(variables)}
        url = f"{BASE_URL}/graphql"

        # No wall-clock guard here on purpose: every sleep in this loop and in the
        # transport below it is legitimate, bounded rate-limit backoff (reset waits,
        # Retry-After, 5xx backoff), and the loop itself is attempt-bounded. A time
        # budget would only convert heavy throttling into spurious timeouts.
        for attempt in range(1, MAX_GRAPHQL_FRESH_RETRIES + 2):
            response = self._transport.request("POST", url, graphql=True, json=payload)
            data: JSON = response.json()
            snapshot = self._record_usage(data, is_graphql=True)

            error_decision = self._policy.check_graphql_errors(data, snapshot)
            if "errors" in data:
                logger.warning(
                    "GraphQL errors (attempt %d): %s",
                    attempt,
                    data["errors"],
                )
            action = _apply_decision(error_decision)

            if action == Action.DELAY_THEN_RETRY_FRESH:
                logger.info("GraphQL retry attempt %d", attempt)
                continue

            if snapshot:
                budget_decision = self._policy.check_graphql_budget(snapshot)
                _apply_decision(budget_decision)

            self._pace()
            return data

        raise RuntimeError("GraphQL fresh retry limit exceeded after RATE_LIMIT responses")
