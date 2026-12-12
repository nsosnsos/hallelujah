"""Main application tests; pywb and gevent are not installed here."""

import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from proxy_service.common import launch_signer, target_url
from proxy_service.policy import allow_live
from .test_base import BaseTestCase


class TargetTests(unittest.TestCase):
    """Check input validation and the live loader policy."""

    def test_invalid_urls(self):
        """Reject unsupported schemes, authorities and local destinations."""
        for url in ("file:///tmp/file", "ftp://example.com", "javascript:alert(1)", "http://localhost/",
                    "http://127.0.0.1/", "http://10.0.0.2/", "http://service.local/", "http://[::1]/",
                    "https://user:pass@example.com/", "http://example.com:8080/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                target_url(url)

    def test_dns_policy(self):
        """All resolved addresses must be public."""
        public = (2, 1, 6, "", ("93.184.216.34", 443))
        private = (2, 1, 6, "", ("127.0.0.1", 443))
        for answers, expected in (([public], True), ([public, private], False), ([], False)):
            with patch("proxy_service.policy.socket.getaddrinfo", return_value=answers):
                self.assertEqual(allow_live("https://example.com/", {}), expected)


class ProxyTests(BaseTestCase):
    """Test browser launch behavior independently of pywb."""

    def setUp(self):
        super().setUp()
        self.app.config.update(PROXY_ORIGIN="https://browser.example", PROXY_SIGNING_KEY="a" * 32)
        self.client = self.app.test_client()

    def test_login_required(self):
        """The form requires a main-site login."""
        self.assertIn(self.client.get("/proxy").status_code, (302, 401))

    def test_unconfigured_service(self):
        """Missing configuration affects only the proxy page."""
        self.app.config.update(LOGIN_DISABLED=True, PROXY_ORIGIN="")
        self.assertEqual(self.client.get("/proxy").status_code, 503)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_invalid_input_is_not_redirected(self):
        """Display an address error instead of redirecting home."""
        self.app.config.update(LOGIN_DISABLED=True)
        response = self.client.get("/proxy", query_string={"url": "ftp://example.com/"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"public HTTP", response.data)

    def test_prefixed_form_and_handoff(self):
        """Preserve the application prefix and the target's URL components."""
        self.app.config.update(LOGIN_DISABLED=True)
        page = self.client.get("/proxy", headers={"X-Forwarded-Prefix": "/app"})
        self.assertIn(b'action="/app/proxy"', page.data)
        response = self.client.post("/proxy", data={"url": " example.com/中文/a%2Fb?q=a+b&q=%2B#news "})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.cache_control.no_store)
        launch = BeautifulSoup(response.data, "html.parser").form
        self.assertEqual(launch["action"], "https://browser.example/launch")
        target = launch_signer(self.app.config["PROXY_SIGNING_KEY"]).loads(launch.input["value"])
        self.assertEqual(target, "https://example.com/%E4%B8%AD%E6%96%87/a%2Fb?q=a+b&q=%2B#news")
