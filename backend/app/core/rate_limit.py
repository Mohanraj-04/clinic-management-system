from collections import deque
from threading import Lock
import time

from fastapi import HTTPException, Request, status

from app.core.config import settings

_MAX_TRACKED_KEYS = 10_000


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter with bounded key storage."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._buckets: dict[str, deque[float]] = {}

    def reset(self) -> None:
        """Clear all tracked rate-limit buckets."""
        with self._lock:
            self._buckets.clear()

    def check(
        self,
        key: str,
        *,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Record a hit if below limit; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if len(self._buckets) >= _MAX_TRACKED_KEYS and key not in self._buckets:
                # Evict stale keys first to keep memory bounded under high-cardinality traffic.
                stale_keys = [
                    k
                    for k, timestamps in self._buckets.items()
                    if not timestamps or timestamps[-1] <= cutoff
                ]
                for stale in stale_keys:
                    del self._buckets[stale]
                if len(self._buckets) >= _MAX_TRACKED_KEYS:
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]

            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0


auth_rate_limiter = SlidingWindowRateLimiter()
integration_rate_limiter = SlidingWindowRateLimiter()


def _extract_client_ip(request: Request) -> str:
    if settings.trust_proxy_headers:
        forwarded_for = request.headers.get("x-forwarded-for", "")
        if forwarded_for:
            first_hop = forwarded_for.split(",")[0].strip()
            if first_hop:
                return first_hop
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def enforce_auth_rate_limit(request: Request) -> None:
    """FastAPI dependency enforcing rate limits on authentication endpoints."""
    if not settings.rate_limit_enabled:
        return

    client_ip = _extract_client_ip(request)
    route_key = f"auth:{request.url.path}:{client_ip}"
    allowed, retry_after = auth_rate_limiter.check(
        route_key,
        max_requests=settings.auth_rate_limit_requests,
        window_seconds=settings.auth_rate_limit_window_seconds,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def enforce_integration_rate_limit(
    request: Request,
    *,
    bucket_name: str,
    clinic_id: int,
    api_key_id: int,
) -> None:
    """Single-process sliding-window throttle keyed by clinic/API key and IP.

    NOTE: Uses in-process memory buckets (not shared across multiple workers or
    instances); multi-worker deployments require Redis + gateway/WAF throttling.
    """
    if not settings.rate_limit_enabled:
        return

    client_ip = _extract_client_ip(request)
    for key in (
        f"integ:{bucket_name}:clinic:{clinic_id}:key:{api_key_id}",
        f"integ:{bucket_name}:clinic:{clinic_id}:key:{api_key_id}:ip:{client_ip}",
    ):
        allowed, retry_after = integration_rate_limiter.check(
            key,
            max_requests=settings.integration_rate_limit_requests,
            window_seconds=settings.integration_rate_limit_window_seconds,
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Integration rate limit exceeded. Please retry later.",
                headers={"Retry-After": str(retry_after)},
            )
