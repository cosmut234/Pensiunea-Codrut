import hashlib
import unittest
from unittest.mock import MagicMock, patch

import requests

from gazda import seo


def response(status, data=b""):
    value = requests.Response()
    value.status_code = status
    value._content = data
    value._content_consumed = True
    return value


class PublicVerification(unittest.TestCase):
    def setUp(self):
        self.content = b"<html>Approved</html>"
        self.expected = hashlib.sha256(self.content).hexdigest()
        self.session = MagicMock()
        self.session.__enter__.return_value = self.session
        patcher = patch("gazda.seo.requests.Session", return_value=self.session)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exact_live_version_and_key_location(self):
        for code in (200, 202):
            self.session.get.side_effect = [response(200, self.content), response(200, b"example-key\n")]
            self.session.post.return_value = response(code)
            self.assertEqual(seo.submit("nou.html", self.expected), "accepted")
            self.session.post.assert_called_with("https://api.indexnow.org/indexnow", json={
                "host": "pensiuneacodrut.com", "key": "example-key",
                "keyLocation": "https://pensiuneacodrut.com/indexnow.txt",
                "urlList": ["https://pensiuneacodrut.com/nou"]}, timeout=(3, 10), allow_redirects=False)
        self.assertEqual(seo.url("index.html"), "https://pensiuneacodrut.com/")

    def test_stale_page_redirect_missing_page_timeout_and_invalid_key(self):
        for failure in (response(200, b"old"), response(302), response(404), requests.Timeout()):
            self.session.get.side_effect = [failure]
            self.assertEqual(seo.submit("index.html", self.expected), "deploy")
        self.session.get.side_effect = [response(200, self.content), response(200, b"<html>error</html>")]
        self.assertEqual(seo.submit("index.html", self.expected), "key")
        self.session.post.assert_not_called()

    def test_invalid_names_and_refusals(self):
        for name in ("../index.html", "//evil.invalid", "gdpr.html", "file.js", "vedere-x.html"):
            with self.assertRaises(ValueError):
                seo.submit(name, self.expected)
        self.session.get.assert_not_called()
        for code, result in [(403, "refused"), (429, "indexnow"), (503, "indexnow")]:
            self.session.get.side_effect = [response(200, self.content), response(200, b"example-key")]
            self.session.post.return_value = response(code)
            self.assertEqual(seo.submit("nou.html", self.expected), result)
