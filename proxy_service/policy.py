"""pywb's live loader calls this hook immediately before an upstream request."""

import socket
from urllib.parse import urlsplit

from .common import check_ip, target_url


def allow_live(url, _cdx):
    """Accept only public HTTP(S) destinations, including on subsequent loads."""
    try:
        parts = urlsplit(target_url(url))
        port = 443 if parts.scheme == "https" else 80
        answers = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
        for answer in answers:
            check_ip(answer[4][0])
        return bool(answers)
    except (OSError, ValueError):
        return False
