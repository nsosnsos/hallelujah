"""Integration checks in the dedicated pywb environment, with a local fixture upstream."""

import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import urllib3
from gevent.pywsgi import WSGIServer
from pywb.warcserver.resource.responseloader import LiveWebLoader
from werkzeug.test import Client
from werkzeug.wrappers import Response

from .app import ReplayService

ORIGIN = "https://browser.example"


def fixture(environ, start_response):
    """Serve deterministic HTML and CSS without contacting an external website."""
    if environ["PATH_INFO"] == "/style.css":
        response = Response("body { color: green; }", content_type="text/css")
    else:
        response = Response(
            '<html><head><link rel="stylesheet" href="/style.css"></head>'
            '<body><h1 id="news">Fixture</h1><a href="/next">Next</a></body></html>',
            content_type="text/html",
        )
    return response(environ, start_response)


class ReplayTests(unittest.TestCase):
    """Exercise the real pywb frontend and internal WarcServer."""

    @classmethod
    def setUpClass(cls):
        cls.app = ReplayService("a" * 32, ORIGIN)
        cls.addClassCleanup(cls.app.resources.close)

    def setUp(self):
        self.client = Client(self.app)

    def launch(self, target):
        """Submit the handoff form normally rendered by Flask."""
        ticket = self.app.launch.dumps(target)
        return self.client.post("/launch", data={"ticket": ticket}, base_url=ORIGIN)

    def test_auth_and_methods(self):
        """Require a valid launch and limit replay to read-only methods."""
        self.assertEqual(self.client.get("/static/wombat.js", base_url=ORIGIN).status_code, 403)
        self.assertEqual(self.client.post("/launch", base_url=ORIGIN).status_code, 403)
        self.launch("https://example.com/")
        self.assertEqual(self.client.post("/live/https://example.com/", base_url=ORIGIN).status_code, 405)
        self.assertEqual(self.client.get("/static/wombat.js", base_url=ORIGIN).status_code, 200)

    def test_limits(self):
        """Report size and timeout errors before committing a successful response."""
        self.launch("https://example.com/")
        with patch("proxy_service.app.MAX_BYTES", 64):
            self.assertEqual(self.client.get("/static/wombat.js", base_url=ORIGIN).status_code, 502)
        with patch("proxy_service.app.bounded_response", side_effect=TimeoutError):
            self.assertEqual(self.client.get("/static/wombat.js", base_url=ORIGIN).status_code, 504)

    def test_rewrite_and_raw_uri(self):
        """Check URL fidelity at the live loader and HTML rewriting on the return path."""
        server = WSGIServer(("127.0.0.1", 0), fixture, log=None)
        server.start()
        self.addCleanup(server.stop)
        captured = []

        def upstream(method, url, _data, headers, *_args):
            captured.append((url, headers))
            url = f"http://127.0.0.1:{server.server_port}/"
            return urllib3.PoolManager().request(method, url, preload_content=False)

        target = "https://93.184.216.34/%E4%B8%AD/a%2Fb?q=a+b&q=%2B"
        launch = self.launch(target + "#news")
        self.assertEqual(launch.status_code, 303)
        self.assertEqual(launch.location, "/live/" + target + "#news")
        uri = urlsplit(launch.location)._replace(fragment="").geturl()
        with patch.object(LiveWebLoader, "_do_request", side_effect=upstream):
            response = self.client.get(uri, base_url=ORIGIN, environ_overrides={"REQUEST_URI": uri})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Fixture", response.data)
        self.assertIn(b"/live/", response.data)
        self.assertEqual(captured[0][0], target)
        self.assertNotIn("cookie", {name.lower() for name in captured[0][1]})
