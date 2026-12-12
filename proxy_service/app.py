"""Dedicated, root-mounted read-only pywb service."""

import logging
import os
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

from gevent import Timeout
from gevent.pool import Pool
from gevent.pywsgi import WSGIServer
from itsdangerous import BadData, URLSafeTimedSerializer
from pywb.apps.frontendapp import FrontEndApp
from pywb.utils.geventserver import RequestURIWSGIHandler
from werkzeug.exceptions import HTTPException
from werkzeug.wrappers import Request, Response

from .common import launch_signer, proxy_origin

COOKIE = "__Host-replay"
SESSION_SECONDS = 600
MAX_BYTES = 8 * 1024 * 1024
REPLAY_SECONDS = 20
LOG = logging.getLogger("replay")


def bounded_response(app, environ):
    """Finish a bounded response before committing headers so errors have real status codes."""
    response = Response.from_app(app, environ)
    with response:
        body = bytearray()
        for chunk in response.iter_encoded():
            if len(body) + len(chunk) > MAX_BYTES:
                return Response("Page exceeds the read-only browser limit.", 502)
            body.extend(chunk)
        headers = response.headers.copy()
        headers.pop("Set-Cookie", None)
        headers.pop("Content-Length", None)
        return Response(bytes(body), response.status, headers)


class ReplayService:
    """Authenticate launches before dispatching read-only replay requests."""

    def __init__(self, key, origin):
        if len(key) < 32 or not proxy_origin(origin):
            raise ValueError("Configure PROXY_ORIGIN and a dedicated PROXY_SIGNING_KEY of at least 32 characters")
        self.host = urlsplit(origin).netloc
        self.launch = launch_signer(key)
        self.session = URLSafeTimedSerializer(key, salt="proxy-session-v1")
        self.replay = FrontEndApp(config_file=str(Path(__file__).with_name("config.yaml")))
        # The internal server's default request log includes the complete target URL.
        self.resources = ExitStack()
        self.replay.warcserver_server.server.log = self.resources.enter_context(open(os.devnull, "w", encoding="utf8"))
        self.resources.callback(self.replay.warcserver_server.stop)

    def open_page(self, request):
        """Exchange a short-lived launch ticket for a host-only replay cookie."""
        request.max_content_length = 32768
        target = self.launch.loads(request.form.get("ticket", ""), max_age=30)
        response = Response(status=303, headers={"Location": "/live/" + target})
        response.set_cookie(
            COOKIE, self.session.dumps("read-only"), max_age=SESSION_SECONDS, secure=True,
            httponly=True, samesite="Lax",
        )
        return response

    def dispatch(self, request):
        """Pass only authenticated browsing traffic to pywb."""
        if request.host != self.host:
            return Response("Unknown replay site.", 400)
        if request.path == "/launch" and request.method == "POST":
            return self.open_page(request)
        if request.method not in ("GET", "HEAD"):
            return Response("Read-only browsing.", 405, headers={"Allow": "GET, HEAD"})
        self.session.loads(request.cookies.get(COOKIE, ""), max_age=SESSION_SECONDS)
        if not request.path.startswith(("/live/", "/static/")):
            return Response("Unknown page.", 404)

        # Keep the server's raw REQUEST_URI and WSGI PATH_INFO intact.
        environ = request.environ.copy()
        for name in ("HTTP_COOKIE", "HTTP_AUTHORIZATION", "HTTP_PROXY_AUTHORIZATION", "HTTP_REFERER"):
            environ.pop(name, None)
        environ["wsgi.url_scheme"] = "https"
        return bounded_response(self.replay, environ)

    @Request.application
    def __call__(self, request):
        start = time.monotonic()
        try:
            with Timeout(REPLAY_SECONDS, TimeoutError):
                response = self.dispatch(request)
        except BadData:
            response = Response("Access expired. Reopen the page from the main site.", 403)
        except TimeoutError:
            response = Response("Browsing timed out. Try again.", 504)
        except HTTPException as exc:
            response = Response(exc.name, exc.code)
        except (OSError, ValueError, RuntimeError) as exc:
            LOG.error("Replay failed: %s", type(exc).__name__)
            response = Response("Unable to load page.", 502)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.add("Content-Security-Policy", "form-action 'none'; frame-ancestors 'self'")
        LOG.info("status=%s duration_ms=%.0f", response.status_code, (time.monotonic() - start) * 1000)
        return response


def main():
    """Serve behind the HTTPS gateway on a bounded gevent pool."""
    logging.basicConfig(level=logging.ERROR)
    LOG.setLevel(logging.INFO)
    service = ReplayService(os.environ["PROXY_SIGNING_KEY"], os.environ["PROXY_ORIGIN"])
    server = WSGIServer(
        ("127.0.0.1", 6601), service, handler_class=RequestURIWSGIHandler, spawn=Pool(24), log=None,
    )
    try:
        server.serve_forever()
    finally:
        service.resources.close()


if __name__ == "__main__":
    main()
