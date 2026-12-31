import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-webserver"))
from github_import import SyncError, fetch_zip
from server import Archive, INGRESS

OPTIONS = {"github_repository": "owner/repo", "github_asset": "website.zip",
           "github_token": "fake_test_token", "github_tag": "latest"}


def website(content):
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as z:
        z.writestr("index.html", "<html>" + content + "</html>")
        z.writestr("SHA256SUMS.txt", hashlib.sha256(
            ("<html>" + content + "</html>").encode()).hexdigest() + "  index.html\n")
    return result.getvalue()


def metadata(data, **updates):
    asset = {"name": "website.zip", "state": "uploaded", "id": 99,
             "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
    asset.update(updates)
    return io.BytesIO(json.dumps({"draft": False, "assets": [asset]}).encode())


class Opener:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def redirect(url):
    return HTTPError("https://api.github.com/asset", 302, "redirect",
                     {"Location": url}, io.BytesIO())


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.data = website("new")

    def test_direct(self):
        opener = Opener(metadata(self.data), io.BytesIO(self.data))
        self.assertEqual(fetch_zip(OPTIONS, 100000, opener), self.data)
        self.assertTrue(opener.requests[0].full_url.endswith("/releases/tags/latest"))
        self.assertTrue(opener.requests[1].full_url.endswith("/releases/assets/99"))
        self.assertEqual(opener.requests[1].get_header("Accept"), "application/octet-stream")

    def test_redirect_does_not_forward_token(self):
        opener = Opener(metadata(self.data),
                        redirect("https://release-assets.githubusercontent.com/file?signature=secret"),
                        io.BytesIO(self.data))
        self.assertEqual(fetch_zip(OPTIONS, 100000, opener), self.data)
        self.assertEqual(opener.requests[0].get_header("Authorization"), "Bearer fake_test_token")
        self.assertIsNone(opener.requests[2].get_header("Authorization"))

    def test_bad_redirects(self):
        for target in ("https://evil.example/asset", "http://release-assets.githubusercontent.com/x",
                       "https://release-assets.githubusercontent.com@evil.example/x",
                       "https://release-assets.githubusercontent.com:8443/x",
                       "https://api.github.com/asset"):
            opener = Opener(metadata(self.data), redirect(target))
            with self.subTest(target=target), self.assertRaises(SyncError):
                fetch_zip(OPTIONS, 100000, opener)
            self.assertEqual(len(opener.requests), 2)

    def test_oversize_metadata(self):
        opener = Opener(metadata(self.data, size=100001))
        with self.assertRaises(SyncError):
            fetch_zip(OPTIONS, 100000, opener)
        self.assertEqual(len(opener.requests), 1)

    def test_oversize_body(self):
        opener = Opener(metadata(self.data), io.BytesIO(self.data + b"bad"))
        with self.assertRaises(SyncError):
            fetch_zip(OPTIONS, 100000, opener)

    def test_truncated_body(self):
        opener = Opener(metadata(self.data), io.BytesIO(self.data[:-1]))
        with self.assertRaises(SyncError):
            fetch_zip(OPTIONS, 100000, opener)

    def test_digest_mismatch(self):
        opener = Opener(metadata(self.data), io.BytesIO(b"x" * len(self.data)))
        with self.assertRaises(SyncError):
            fetch_zip(OPTIONS, 100000, opener)

    def test_missing_asset_and_invalid_metadata(self):
        for stream in (metadata(self.data, name="other.zip"),
                       io.BytesIO(b"not json"),
                       io.BytesIO(b'{"draft":true,"assets":[]}')):
            with self.assertRaises(SyncError):
                fetch_zip(OPTIONS, 100000, Opener(stream))

    def test_no_digest_legacy(self):
        opener = Opener(metadata(self.data, digest=None), io.BytesIO(self.data))
        self.assertEqual(fetch_zip(OPTIONS, 100000, opener), self.data)

    def test_safe_errors(self):
        for err in (HTTPError("https://secret.example", 401, "fake_test_token", {}, io.BytesIO()),
                    URLError("fake_test_token")):
            with self.assertRaises(SyncError) as cm:
                fetch_zip(OPTIONS, 100000, Opener(err))
            self.assertNotIn("fake_test_token", str(cm.exception))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.archive = Archive(self.tmp.name, OPTIONS)
        self.old = website("old")
        self.new = website("new")
        self.archive.change(data=self.old)

    def request(self, path, method="POST", admin=True, csrf=True, ingress=True, body=b""):
        env = {"REQUEST_METHOD": method, "PATH_INFO": path,
               "REMOTE_ADDR": INGRESS if ingress else "127.0.0.1",
               "HTTP_X_REMOTE_USER_GROUPS": "system-admin" if admin else "system-users",
               "HTTP_X_REMOTE_USER_ID": "user",
               "HTTP_X_HA_WEBSERVER": self.archive.token if csrf else "",
               "CONTENT_TYPE": "application/zip", "CONTENT_LENGTH": str(len(body)),
               "wsgi.input": io.BytesIO(body)}
        status = []
        result = b"".join(self.archive(env, lambda code, headers: status.append(code)))
        return status[0], result

    def test_import_and_restore_and_restart(self):
        with patch("server.fetch_zip", return_value=self.new):
            self.assertEqual(self.request("/github-import")[0], "200 OK")
        self.assertEqual(self.archive.state["active"], 2)
        self.assertEqual(len(self.archive.state["versions"]), 2)
        self.assertEqual(Archive(self.tmp.name).state, self.archive.state)
        self.assertEqual(self.request("/restore/1")[0], "200 OK")
        self.assertEqual(self.archive.state["active"], 1)
        with patch("server.fetch_zip", return_value=self.new):
            self.assertEqual(self.request("/github-import")[0], "200 OK")
        self.assertEqual(len(self.archive.state["versions"]), 2)
        self.assertEqual(self.archive.state["active"], 2)

    def test_duplicate_no_write(self):
        previous = self.archive.manifest.read_bytes()
        with patch("server.fetch_zip", return_value=self.old), patch("server.atomic") as write:
            status, result = self.request("/github-import")
        self.assertEqual(status, "200 OK")
        self.assertIn(b"aktuell", result)
        write.assert_not_called()
        self.assertEqual(previous, self.archive.manifest.read_bytes())

    def test_failed_import_keeps_active(self):
        previous = self.archive.manifest.read_bytes()
        for data in (b"not a zip",):
            with patch("server.fetch_zip", return_value=data):
                self.assertEqual(self.request("/github-import")[0], "400 Bad Request")
        with patch("server.fetch_zip", side_effect=SyncError("failure")):
            self.assertEqual(self.request("/github-import")[0], "400 Bad Request")
        self.assertEqual(previous, self.archive.manifest.read_bytes())

    def test_invalid_archive_checksum(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("index.html", "<html>new</html>")
            archive.writestr("SHA256SUMS.txt", "invalid")
        with patch("server.fetch_zip", return_value=out.getvalue()):
            self.assertEqual(self.request("/github-import")[0], "400 Bad Request")
        self.assertEqual(self.archive.state["active"], 1)

    def test_access_controls(self):
        with patch("server.fetch_zip") as fetch:
            for kw in ({"admin": False}, {"csrf": False}, {"ingress": False}):
                self.assertEqual(self.request("/github-import", **kw)[0], "403 Forbidden")
            self.assertEqual(self.request("/github-import", method="GET")[0], "404 Not Found")
            fetch.assert_not_called()

    def test_reader_cannot_import(self):
        with patch("server.READER_ID", "user"), patch("server.fetch_zip") as fetch:
            self.assertEqual(self.request("/github-import")[0], "403 Forbidden")
            fetch.assert_not_called()

    def test_token_not_in_state(self):
        status, result = self.request("/state", method="GET")
        self.assertEqual(status, "200 OK")
        self.assertTrue(json.loads(result)["github_configured"])
        self.assertNotIn(b"fake_test_token", result)

    def test_new_zip_limit_and_rendered_limit(self):
        from server import LIMIT, DOCUMENT_LIMIT, render_document
        self.assertEqual(LIMIT, 64 * 1024 * 1024)
        self.assertEqual(DOCUMENT_LIMIT, 128 * 1024 * 1024)
        # A ZIP that exceeds the former 32 MiB limit still imports successfully.
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("index.html", "<html>new</html>")
            archive.writestr("asset.bin", bytes(33 * 1024 * 1024))
        self.assertEqual(self.request("/upload", body=out.getvalue())[0], "200 OK")
        with zipfile.ZipFile(io.BytesIO(self.new)) as archive:
            with patch("server.DOCUMENT_LIMIT", 1), self.assertRaisesRegex(SyncError, "128 MiB"):
                render_document(archive)

    def test_manual_upload_still_works(self):
        self.assertEqual(self.request("/upload", body=self.new)[0], "200 OK")
        self.assertEqual(self.archive.state["active"], 2)

    def test_concurrent_change_not_overwritten(self):
        def download(*_):
            self.archive.change(data=website("manual"))
            return self.new
        with patch("server.fetch_zip", side_effect=download):
            self.assertEqual(self.request("/github-import")[0], "400 Bad Request")
        self.assertEqual(len(self.archive.state["versions"]), 2)
        self.assertEqual(self.archive.state["active"], 2)

    def test_existing_archive_without_github_configuration(self):
        self.archive = Archive(self.tmp.name, {})
        status, body = self.request("/state", method="GET")
        self.assertEqual(status, "200 OK")
        self.assertFalse(json.loads(body)["github_configured"])
        self.assertEqual(self.request("/github-import")[0], "400 Bad Request")
        self.assertEqual(self.archive.state["active"], 1)


if __name__ == "__main__":
    unittest.main()
