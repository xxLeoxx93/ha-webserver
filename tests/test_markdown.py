import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from unittest.mock import patch, Mock

from test_github_import import OPTIONS, Opener, redirect, website
from git_source import fetch_source, render_source
from server import Archive, INGRESS, SyncError

CODE = b'from pathlib import Path\nprint("<!doctype html>"+Path("page.md").read_text())'
PIN = hashlib.sha256(CODE).hexdigest()
CONFIG = dict(OPTIONS, git_markdown=True, renderer_sha256=PIN)
SHA = "a"*40


def snapshot(text=b"page", code=CODE, name="page.md"):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for path, data in [("build.py", code), (name, text)]:
            info = tarfile.TarInfo("repo-head/" + path)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


class Markdown(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Archive(tmp.name, CONFIG)
        self.app.change(data=website("old"))

    def sync(self, commit=SHA, text=b"first"):
        with patch("server.fetch_source", return_value=(commit, snapshot(text))):
            self.app.sync_github()

    def request(self, path="/", method="GET", user="reader"):
        env = dict(PATH_INFO=path, REQUEST_METHOD=method, REMOTE_ADDR=INGRESS,
                   HTTP_X_REMOTE_USER_ID=user, HTTP_X_REMOTE_USER_GROUPS="system-admin",
                   HTTP_X_HA_WEBSERVER=self.app.token)
        response = Mock()
        with patch("server.READER_ID", "reader"):
            body = b"".join(self.app(env, response))
        return response.call_args.args[0], body

    def test_ref_and_redirect(self):
        ref = json.dumps(dict(ref="refs/heads/topic/docs", object=dict(type="commit", sha=SHA))).encode()
        opener = Opener(io.BytesIO(ref), redirect("https://codeload.github.com/download"), io.BytesIO(b"data"))
        cfg = dict(CONFIG, git_branch="topic/docs")
        self.assertEqual(fetch_source(cfg, opener=opener), (SHA, b"data"))
        self.assertTrue(opener.requests[1].full_url.endswith("/tarball/"+SHA))
        self.assertFalse(opener.requests[2].has_header("Authorization"))
        self.assertEqual(fetch_source(cfg, SHA, Opener(io.BytesIO(ref))), (SHA, None))
        with self.assertRaises(SyncError):
            fetch_source(cfg, opener=Opener(io.BytesIO(ref), redirect("https://example.org")))

    def test_pin_and_path(self):
        for data in (snapshot(code=b'print("unexpected")'), snapshot(name="../page.md")):
            with patch("subprocess.run") as run, self.assertRaises(SyncError):
                render_source(data, PIN)
            run.assert_not_called()

    def test_renderer_approval_guidance_keeps_active_and_reports_received_hash(self):
        changed = CODE + b"\n# reviewed change"
        digest = hashlib.sha256(changed).hexdigest()
        self.sync()
        previous = self.app.manifest.read_bytes()
        for pin in (PIN, "", None):
            self.app.settings = dict(CONFIG, renderer_sha256=pin)
            with patch("server.fetch_source", return_value=("b"*40, snapshot(code=changed))), \
                    patch("subprocess.run") as run:
                status, body = self.request("/github-import", "POST", user="admin")
                self.assertEqual(status, "400 Bad Request")
                run.assert_not_called()
            self.assertIn(digest.encode(), body)
            self.assertIn(b"renderer_sha256", body)
            self.assertIn(b"Git-Commit " + b"b"*40, body)
            self.assertIn(b"Konfiguration", body)
            self.assertEqual(previous, self.app.manifest.read_bytes())
            self.assertEqual(json.loads(self.request("/state", user="admin")[1])["last_error"],
                             body.decode())
            self.assertIn(b"first", self.request()[1])
        self.app.settings = dict(CONFIG, renderer_sha256=digest)
        with patch("server.fetch_source", return_value=("b"*40, snapshot(b"new", code=changed))):
            self.assertEqual(self.request("/github-import", "POST", user="admin")[0], "200 OK")
        self.assertIn(b"new", self.request()[1])
        self.assertFalse(self.app.last_error)

    def test_rendered_size_limit_is_reported(self):
        self.assertEqual(__import__("git_source").DOCUMENT_LIMIT, 128 * 1024 * 1024)
        with patch("git_source.DOCUMENT_LIMIT", 15), self.assertRaisesRegex(SyncError, "128 MiB"):
            render_source(snapshot(b"too long"), PIN)

    def test_update_restart_outage_and_restore(self):
        self.sync()
        self.sync("b"*40, b"second")
        self.app = Archive(self.app.root, CONFIG)
        previous = self.app.manifest.read_bytes()
        for failure in (OSError("fake_test_token"), (SHA, b"broken")):
            with patch("server.fetch_source", side_effect=[failure]), self.assertRaises(SyncError):
                self.app.sync_github()
            self.assertEqual(previous, self.app.manifest.read_bytes())
            self.assertIn(b"second", self.request()[1])
            self.assertNotIn(b"fake_test_token", self.request("/state", user="admin")[1])
        self.assertEqual(self.request("/state")[0], "403 Forbidden")
        self.assertEqual(self.request("/github-import","POST")[0], "403 Forbidden")
        self.assertEqual(self.request("/v/2/export.zip", user="admin")[0], "404 Not Found")
        self.assertIn(b"first", self.request("/v/2/", user="admin")[1])
        self.app.change(number=2)
        with patch("server.fetch_source") as fetch:
            self.app.sync_github(automatic=True)
            fetch.assert_not_called()
        self.assertIn(b"first", self.request()[1])
        self.app.change(number=1)
        self.assertIn(b"old", self.request()[1])
        self.assertTrue(self.app.state["paused"])

    def test_poll_and_no_change(self):
        self.sync()
        stop = Mock()
        stop.is_set.side_effect = [False, False, True]
        with patch("server.fetch_source", side_effect=[OSError(), (SHA, None)]) as fetch:
            self.app.poll(stop)
        stop.wait.assert_called_with(300)
        fetch.assert_called_with(CONFIG, SHA)
        self.assertEqual(len(self.app.state["versions"]), 2)
        self.assertFalse(self.app.last_error)

    def test_manifest_failure_and_race(self):
        self.sync()
        original = self.app.manifest.read_bytes()
        with patch("server.atomic", side_effect=[None, OSError()]), self.assertRaises(SyncError):
            self.sync("b"*40, b"second")
        self.assertEqual(original, self.app.manifest.read_bytes())
        self.assertIn(b"first", self.request()[1])

        def race(*args):
            self.app.change(number=1)
            return "b"*40, snapshot()
        with patch("server.fetch_source", side_effect=race), self.assertRaises(SyncError):
            self.app.sync_github()
        self.assertEqual(self.app.state["active"], 1)
