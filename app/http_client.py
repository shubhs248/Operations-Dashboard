"""Centralized HTTP session factory with configurable TLS verification and retries."""
import logging
import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.config import get_settings

logger = logging.getLogger(__name__)
_insecure_warned = False


def get_ssl_verify() -> bool | str:
    """Return TLS verification setting: CA bundle path, True, or False."""
    global _insecure_warned
    settings = get_settings()
    if settings.ca_bundle_path:
        return settings.ca_bundle_path
    if not settings.ssl_verify:
        if not _insecure_warned:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            logger.warning(
                "SSL_VERIFY=false — outbound TLS certificate verification is disabled. "
                "Set SSL_VERIFY=true and CA_BUNDLE_PATH in production."
            )
            _insecure_warned = True
        return False
    return True


def create_http_session(
    bearer_token: str = "",
    trust_env: bool = False,
    retries: int = 2,
) -> requests.Session:
    """Build a requests.Session with TLS settings and idempotent GET retry backoff."""
    session = requests.Session()
    session.verify = get_ssl_verify()
    session.trust_env = trust_env

    if retries > 0:
        retry_strategy = Retry(
            total=retries,
            backoff_factor=0.5,
            status_forcelist=(429, 502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD", "OPTIONS"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry_strategy, pool_maxsize=10)
        session.mount("https://", adapter)
        session.mount("http://", adapter)

    if bearer_token:
        session.headers["Authorization"] = f"Bearer {bearer_token}"
    return session
