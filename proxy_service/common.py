"""Shared launch contract. No pywb or networking imports in the Flask process."""

import ipaddress
import re
from urllib.parse import quote, urlsplit

from itsdangerous import URLSafeTimedSerializer


def launch_signer(key):
    """Keep launch signatures separate from replay cookies."""
    return URLSafeTimedSerializer(key, salt="proxy-launch-v1")


def proxy_origin(value):
    """Only accept a dedicated HTTPS origin mounted at the site root."""
    if re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?/?", value):
        return value.rstrip("/")
    return None


def check_ip(address):
    """Require a global unicast address."""
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("Non-public address")


def _host(name):
    name = name.rstrip(".").encode("idna").decode("ascii")
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z0-9-]+", name):
            raise ValueError("Invalid domain") from None
        if name.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            raise ValueError("Local domain") from None
        return name
    check_ip(address)
    return f"[{address}]" if address.version == 6 else str(address)


def target_url(url):
    """Encode individual URI components once, keeping existing escapes and query separators."""
    if not url or len(url) > 8192 or re.search(r"[\x00-\x1f\\]", url):
        raise ValueError("Invalid URL")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("Invalid URL authority")
    if parts.port not in (None, 443 if parts.scheme == "https" else 80):
        raise ValueError("Unexpected port")
    host = _host(parts.hostname)
    safe = "/%:@!$&'()*+,;=-._~"
    return parts._replace(
        netloc=host if parts.port is None else f"{host}:{parts.port}",
        path=quote(parts.path or "/", safe=safe),
        query=quote(parts.query, safe=safe + "?"),
        fragment=quote(parts.fragment, safe=safe + "?"),
    ).geturl()
