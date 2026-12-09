import pytest

from app.core.rate_limit import auth_rate_limiter, integration_rate_limiter


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """Reset in-memory rate limits before each test for isolation."""
    auth_rate_limiter.reset()
    integration_rate_limiter.reset()
