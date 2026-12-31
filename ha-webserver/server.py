"""Private HA Ingress app. Source snapshots and ZIPs are immutable, the manifest is the commit point."""
import hashlib
import io
import json
import mimetypes
import os
import re
import secrets
import stat
import threading
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

from git_source import DOCUMENT_LIMIT, RendererApprovalRequired, fetch_source, render_source
from github_import import SyncError, configured, fetch_zip

HERE = Path(__file__).parent
MB = 1024 * 1024
LIMIT = 64 * MB
OPTIONS = Path("/data/options.json")
SETTINGS = json.loads(OPTIONS.read_bytes()) if OPTIONS.exists() else {}
READER_ID = SETTINGS.get("reader_id", "")
INGRESS = "172.30.32.2"
REQUIRED = {"index.html"}
BAD = (ValueError, KeyError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error)
 

def validate(path):
    with zipfile.ZipFile(path) as archive:
        hashes = {}
        total = 0
        if len(archive.filelist) > 4000:
            raise ValueError
        for item in archive.infolist():
            name = item.filename
            total += item.file_size
            if (total > 200 * MB or item.file_size > 64 * MB or
                    name != item.orig_filename or name in hashes or
                    "\\" in name or any(p in ("", ".", "..") or p.startswith(".")
                    for p in name.removesuffix("/").split("/")) or
                    stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1 or
                    item.compress_type not in (0, 8)):
                raise ValueError
            if item.is_dir():
                continue
            digest = hashlib.sha256()
            with archive.open(item) as stream:
                while chunk := stream.read(MB):
                    digest.update(chunk)
            hashes[name] = digest.hexdigest()
        if not REQUIRED.issubset(hashes) or any(not archive.getinfo(n).file_size for n in REQUIRED):
            raise ValueError
        if "SHA256SUMS.txt" in hashes:
            hashes.pop("SHA256SUMS.txt")
            expected = {digest + "  " + name for name, digest in hashes.items()}
            if set(archive.read("SHA256SUMS.txt").decode().splitlines()) != expected:
                raise ValueError



def render_document(archive):
    # A sandboxed frame has an opaque origin. Its subrequests may lack
    # the Ingress session cookie. Bundle resources into the authenticated response.
    import base64
    doc = archive.read("index.html").decode("utf-8")
    budget = 96 * MB

    def embed(match):
        nonlocal budget
        attr, name = match.groups()
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if name.endswith(".js"):
            mime = "text/javascript"
        elif name.endswith(".css"):
            mime = "text/css"
        elif attr == "href" and "rel=" not in doc[max(0, match.start()-48):match.start()]:
            mime = "application/octet-stream"
        size = archive.getinfo(name).file_size
        budget -= size
        if budget < 0:
            raise SyncError("Die eingebetteten ZIP-Dateien überschreiten 96 MiB. Bilder verkleinern.")
        payload = base64.b64encode(archive.read(name)).decode("ascii")
        download = ""
        if mime == "application/octet-stream":
            download = ' download="' + name.split("/")[-1] + '"'
        return f'{attr}="data:{mime};base64,{payload}"{download}'
    pattern = r"""(?i)(?<![\w-])(src|data-img|href)\s*=\s*["'](?:\./)?([\w./-]+\.(?:js|css|svg|png|jpe?g|gif|webp|avif|ico|pdf|csv|md))["']"""
    result = re.sub(pattern, embed, doc).encode("utf-8")
    if len(result) > DOCUMENT_LIMIT:
        raise SyncError("Die gerenderte Website überschreitet 128 MiB. Bilder verkleinern.")
    return result


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    try:
        with tmp.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


class Archive:
    def __init__(self, folder, settings=None):
        self.root = Path(folder)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest = self.root / "versions.json"
        self.lock = threading.Lock()
        self.sync_lock = threading.Lock()
        self.settings = SETTINGS if settings is None else settings
        self.markdown = self.settings.get("git_markdown", False)
        self.last_error = ""
        self.cache = (None, None)
        self.render_lock = threading.Lock()
        self.token = secrets.token_hex(24)
        self.state = (json.loads(self.manifest.read_bytes()) if self.manifest.exists()
                      else {"active": None, "versions": []})

    def file(self, digest):
        return self.root / (digest + ".zip")

    def source(self, item):
        return self.root / (item["sha"] + ".tar.gz")

    def document(self, item, verify=False):
        if "commit" not in item:
            with zipfile.ZipFile(self.file(item["sha"])) as archive:
                return render_document(archive)
        with self.render_lock:
            digest = item["sha"]
            if not verify and self.cache[0] == digest:
                return self.cache[1]
            data = self.source(item).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            doc = render_source(data, item["renderer"])
            if self.state["active"] == item["id"]:
                self.cache = (digest, doc)
            return doc

    def change(self, data=None, number=None, expected_state=None):
        with self.lock:
            if expected_state is not None and self.state is not expected_state:
                raise SyncError("Archiv wurde zwischenzeitlich geändert. Bitte erneut versuchen.")
            versions = self.state["versions"]
            if data is not None:
                digest = hashlib.sha256(data).hexdigest()
                validate(io.BytesIO(data))
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    render_document(archive)
                entry = next((v for v in versions if v["sha"] == digest), None)
                if (entry is not None and self.state["active"] == entry["id"]
                        and self.file(digest).exists()
                        and hashlib.sha256(self.file(digest).read_bytes()).hexdigest() == digest):
                    return False
                if entry is None:
                    next_id = self.state.get("next_id", max((v["id"] for v in versions), default=0)+1)
                    entry = dict(id=next_id, sha=digest, size=len(data),
                                 date=datetime.now(timezone.utc).isoformat())
                    versions = [entry, *versions]
                atomic(self.file(digest), data)
            else:
                entry = next((v for v in versions if v["id"] == number), None)
                if entry is None:
                    raise ValueError
                if "commit" in entry:
                    self.document(entry, verify=True)
                else:
                    path = self.file(entry["sha"])
                    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha"]:
                        raise ValueError
                    validate(path)
                    self.document(entry)
            new = dict(self.state, active=entry["id"], versions=versions, next_id=max(
                self.state.get("next_id", 1), max(v["id"] for v in versions)+1))
            if self.markdown:
                new["paused"] = True
            atomic(self.manifest, json.dumps(new).encode())
            self.state = new
            return True

    def sync_markdown(self, previous):
        versions = previous["versions"]
        active = next((v for v in versions if v["id"] == previous["active"]), {})
        current = active.get("commit")
        if current and (not self.source(active).exists() or
                        hashlib.sha256(self.source(active).read_bytes()).hexdigest() != active["sha"]):
            current = None
        commit, data = fetch_source(self.settings, current)
        new = dict(previous, paused=False)
        if data is not None:
            renderer = self.settings.get("renderer_sha256", "")
            try:
                doc = render_source(data, renderer)
            except RendererApprovalRequired as exc:
                raise SyncError("Git-Commit " + commit + "\n" + str(exc)) from None
            digest = hashlib.sha256(data).hexdigest()
            entry = next((v for v in versions if v.get("commit") == commit
                          and v["sha"] == digest), None)
            if entry is None:
                number = previous.get("next_id", max((v["id"] for v in versions), default=0)+1)
                entry = dict(id=number, commit=commit, renderer=renderer, sha=digest,
                             size=len(data), date=datetime.now(timezone.utc).isoformat())
                new.update(versions=[entry, *versions], next_id=number+1)
            new["active"] = entry["id"]
        new["last_sync"] = datetime.now(timezone.utc).isoformat()
        with self.lock:
            if self.state is not previous:
                raise SyncError("Archiv wurde zwischenzeitlich geändert.")
            if data is not None:
                atomic(self.source(entry), data)
            atomic(self.manifest, json.dumps(new).encode())
            self.state = new
            if data is not None:
                self.cache = (digest, doc)
        return data is not None

    def poll(self, stop):
        while not stop.is_set():
            try:
                self.sync_github(automatic=True)
            except SyncError:
                pass  # Status is visible in the admin UI. Retry next interval.
            stop.wait(60 * max(1, min(1440, int(self.settings.get("git_interval", 5)))))

    def sync_github(self, automatic=False):
        if not self.sync_lock.acquire(blocking=False):
            raise SyncError("Ein GitHub-Import läuft bereits.")
        try:
            previous = self.state
            if self.markdown:
                if automatic and previous.get("paused"):
                    return False
                try:
                    changed = self.sync_markdown(previous)
                except Exception as exc:
                    self.last_error = str(exc) if isinstance(exc, SyncError) else (
                        "Git-Abgleich fehlgeschlagen. Zugang, Quellen und Speicherplatz prüfen.")
                    raise SyncError(self.last_error) from None
                self.last_error = ""
                return changed
            data = fetch_zip(self.settings, LIMIT)
            return self.change(data=data, expected_state=previous)
        finally:
            self.sync_lock.release()

    def delete(self, number):
        with self.lock:
            state = self.state
            versions = state["versions"]
            entry = next((v for v in versions if v["id"] == number), None)
            if entry is None or state["active"] == number:
                raise ValueError("Nur inaktive Versionen können gelöscht werden.")
            new = dict(state, versions=[v for v in versions if v["id"] != number],
                       next_id=state.get("next_id", max(v["id"] for v in versions)+1))
            atomic(self.manifest, json.dumps(new).encode())
            self.state = new
            if not any(v["sha"] == entry["sha"] for v in new["versions"]):
                (self.source(entry) if "commit" in entry else self.file(entry["sha"])).unlink(missing_ok=True)

    def __call__(self, env, start):
        method = env["REQUEST_METHOD"]
        path = env["PATH_INFO"].encode("latin1").decode("utf8", "replace")
        def send(body, mime="text/plain; charset=utf-8", code="200 OK", doc=False, extra=()):
            if isinstance(body, str):
                body = body.encode()
            policy = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                      "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; ")
            policy += ("sandbox allow-scripts allow-modals allow-downloads allow-popups" if doc else
                       "frame-src 'self'; connect-src 'self'; frame-ancestors 'self'")
            if doc:
                policy = policy.replace("script-src 'self'", "script-src data:").replace(
                    "style-src 'self'", "style-src data:")
            start(code, [("Content-Type", mime), ("Content-Length", str(len(body))),
                         ("Cache-Control", "private, no-store"), ("Referrer-Policy", "no-referrer"),
                         ("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", policy),
                         *extra])
            return [] if method == "HEAD" else [body]

        if env.get("REMOTE_ADDR") != INGRESS:
            return send("Nur über Home Assistant verfügbar.", code="403 Forbidden")
        groups = env.get("HTTP_X_REMOTE_USER_GROUPS", "").split(",")
        uid = env.get("HTTP_X_REMOTE_USER_ID", "")
        if READER_ID and uid == READER_ID:
            # Serve only the active, self-contained document. No management routes.
            if method not in ("GET", "HEAD") or path != "/":
                return send("Nur Lesezugriff.", code="403 Forbidden")
            state = self.state
            item = next((v for v in state["versions"] if v["id"] == state["active"]), None)
            if not item:
                return send("Noch keine Dokumentation verfügbar.")
            try:
                return send(self.document(item), "text/html; charset=utf-8", doc=True)
            except (OSError, SyncError, *BAD):
                return send("Dokumentation nicht verfügbar.", code="503 Service Unavailable")
        if "system-admin" not in {g.strip() for g in groups}:
            return send("Kein Zugriff.", code="403 Forbidden")
        if method == "POST":
            if env.get("HTTP_X_HA_WEBSERVER") != self.token:
                return send("Bitte App neu öffnen.", code="403 Forbidden")
            try:
                if path == "/upload" and env.get("CONTENT_TYPE") == "application/zip":
                    length = int(env.get("CONTENT_LENGTH") or "0")
                    if not 0 < length <= LIMIT:
                        return send("Bitte ein ZIP bis 64 MiB wählen.", code="413 Payload Too Large")
                    data = env["wsgi.input"].read(length)
                    if len(data) != length:
                        raise ValueError
                    self.change(data=data)
                elif path == "/github-import":
                    changed = self.sync_github()
                    return send("GitHub-Version aktiviert." if changed else "Website ist bereits aktuell.")
                elif match := re.fullmatch(r"/restore/([1-9][0-9]{0,8})", path):
                    self.change(number=int(match[1]))
                elif match := re.fullmatch(r"/delete/([1-9][0-9]{0,8})", path):
                    if int(match[1]) == self.state["active"]:
                        return send("Die aktive Version ist geschützt.", code="409 Conflict")
                    self.delete(int(match[1]))
                else:
                    raise ValueError
            except SyncError as exc:
                return send(str(exc), code="400 Bad Request")
            except BAD:
                return send("Prüfung fehlgeschlagen. Bitte ein gültiges Website-ZIP mit index.html verwenden.",
                            code="400 Bad Request")
            except OSError:
                return send("Datei nicht verfügbar. Speicherplatz und App-Protokoll prüfen.",
                            code="500 Internal Server Error")
            return send("OK")
        if method not in ("GET", "HEAD"):
            return send("Methode nicht erlaubt", code="405 Method Not Allowed")
        if path in ("/", "/ui.css", "/ui.js"):
            target = HERE / (path[1:] or "index.html")
            return send(target.read_bytes(), mimetypes.guess_type(target.name)[0]+"; charset=utf-8")
        state = self.state
        if path == "/state":
            return send(json.dumps(dict(**state, token=self.token, github_configured=self.markdown or configured(self.settings),
                                        markdown=self.markdown, last_error=self.last_error)), "application/json")
        match = re.fullmatch(r"/v/([1-9][0-9]{0,8})/(.*)", path)
        if match:
            number, name = match.groups()
            item = next((v for v in state["versions"] if v["id"] == int(number)), None)
            if item:
                source = self.file(item["sha"])
                try:
                    if "commit" in item:
                        if name in ("", "index.html"):
                            return send(self.document(item), "text/html; charset=utf-8", doc=True)
                        return send("Nicht gefunden", code="404 Not Found")
                    if name == "export.zip":
                        return send(source.read_bytes(), "application/zip", extra=[
                            ("Content-Disposition", f'attachment; filename="website-v{number}.zip"')])
                    name = name or "index.html"
                    if (name in REQUIRED or name == "PFLEGE.md" or
                            name.startswith(("medien/", "nachweise/"))):
                        with zipfile.ZipFile(source) as archive:
                            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                            if mime.startswith("text/"):
                                mime += "; charset=utf-8"
                            extra = [("Content-Disposition", "attachment")] if mime == "application/pdf" else []
                            body = render_document(archive) if name == "index.html" else archive.read(name)
                            return send(body, mime, doc=True, extra=extra)
                except (OSError, SyncError, *BAD):
                    return send("Datei fehlt oder ist beschädigt.", code="404 Not Found")
        return send("Nicht gefunden", code="404 Not Found")


if __name__ == "__main__":
    from waitress import serve
    os.umask(0o077)
    app = Archive("/data/archive")
    if app.markdown:
        threading.Thread(target=app.poll, args=(threading.Event(),), daemon=True).start()
    serve(app, host="0.0.0.0", port=8099,
          threads=3, max_request_body_size=LIMIT+1, expose_tracebacks=False)
