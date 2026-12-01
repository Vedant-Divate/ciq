"""Redis connectivity check for readiness.

Phase 0 only checks connectivity; queue processing arrives in Phase 3.
"""

from redis import Redis

from ciq.config import get_settings


def queue_available() -> bool:
    """Return True when Redis answers PING."""

    try:
        client = Redis.from_url(get_settings().redis_url, socket_connect_timeout=2)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception:
        return False
