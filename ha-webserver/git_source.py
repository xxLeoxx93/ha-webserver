"""Read an exact GitHub branch and its immutable source snapshot."""
import gzip
import io
import json
import re
import tarfile
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import build_opener, Request

from github_import import API, DEADLINE, META_LIMIT, NoRedirect, SyncError, TIMEOUT, read_limited

MB = 1024 * 1024
SOURCE_LIMIT = 64 * MB
DOCUMENT_LIMIT = 128 * MB


class RendererApprovalRequired(SyncError):
    def __init__(self, digest, missing):
        reason = ("Die Freigabe für build.py fehlt oder ist ungültig." if missing else
                  "Der Renderer (build.py) wurde geändert.")
        super().__init__(
            reason + " Die bisherige Website bleibt aktiv.\n"
            "1. Prüfe den Renderer und seine Frontend-Dateien im neuen Git-Stand. "
            "Nur vertrauenswürdigen Code freigeben.\n"
            "2. Home Assistant → Einstellungen → Apps → HA Webserver → Konfiguration: "
            "Trage nach der Prüfung bei renderer_sha256 diese Prüfsumme ein:\n"
            + digest + "\n"
            "3. Speichern, App neu starten und unter Versionen erneut synchronisieren."
        )


def fetch_source(settings, current=None, opener=None):
    repo = settings.get("github_repository", "")
    branch = settings.get("git_branch", "main")
    token = settings.get("github_token", "")
    if (not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repo)
            or repo.split("/")[1] in (".", "..")
            or not re.fullmatch(r"[a-zA-Z0-9_]+", token)
            or not branch or len(branch) > 250 or ".." in branch
            or any(not part or part.startswith(".") for part in branch.split("/"))):
        raise SyncError("Repository, Branch und Token prüfen.")
    opener = opener or build_opener(NoRedirect())
    deadline = time.monotonic() + DEADLINE
    common = {"User-Agent": "HA-Webserver", "Accept-Encoding": "identity"}
    headers = dict(common, Authorization="Bearer " + token, Accept="application/vnd.github+json")
    base = f"{API}/repos/{repo}"
    with opener.open(Request(base + "/git/ref/heads/" + quote(branch), headers=headers),
                     timeout=TIMEOUT) as response:
        ref = json.loads(read_limited(response, META_LIMIT, deadline))
    commit = ref["object"]["sha"]
    if (ref["ref"] != "refs/heads/" + branch or ref["object"]["type"] != "commit"
            or not re.fullmatch("[0-9a-f]{40}", commit)):
        raise SyncError("Ungültige Git-Referenz.")
    if commit == current:
        return commit, None
    try:
        response = opener.open(Request(base + "/tarball/" + commit, headers=headers), timeout=TIMEOUT)
    except HTTPError as exc:
        with exc:
            url = exc.headers.get("Location", "")
            if exc.code != 302 or urlsplit(url).netloc != "codeload.github.com" or not url.startswith("https://"):
                raise SyncError("GitHub-Quellarchiv nicht verfügbar.") from None
        response = opener.open(Request(url, headers=common), timeout=TIMEOUT)
    with response:
        return commit, read_limited(response, SOURCE_LIMIT, deadline)


def unpack(data, root):
    # Bound expanded bytes before tar parsing, including metadata and padding.
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        raw = stream.read(200 * MB + 1)
    if len(raw) > 200 * MB:
        raise ValueError
    prefix = None
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for i, member in enumerate(archive):
            parts = member.name.split("/")
            prefix = prefix or parts[0]
            if (i >= 4000 or parts[0] != prefix or "\\" in member.name
                    or any(p in ("", ".", "..") for p in parts)
                    or member.size > 64 * MB or member.sparse is not None):
                raise ValueError
            if member.isdir():
                continue
            if not member.isfile() or len(parts) < 2:
                raise ValueError
            dest = root.joinpath(*parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as out:
                out.write(archive.extractfile(member).read())


def render_source(data, approved):
    """Only an explicitly approved renderer and frontend may handle source data."""
    import hashlib
    from pathlib import Path
    import subprocess
    import sys
    import tempfile

    try:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            unpack(data, root)
            code = root / "build.py"
            digest = hashlib.sha256(code.read_bytes()).hexdigest()
            if digest != approved:
                raise RendererApprovalRequired(
                    digest, not isinstance(approved, str) or not re.fullmatch("[a-f0-9]{64}", approved))
            # No repository imports, site customizations, inherited credentials or shell.
            # The approved program is trusted code, not an OS sandbox.
            doc = subprocess.run([sys.executable, "-I", "-S", "-B", str(code), "--ingress"],
                                 cwd=root, env={}, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=45, check=True).stdout
            if len(doc) > DOCUMENT_LIMIT:
                raise SyncError("Die gerenderte Website überschreitet 128 MiB. Bilder verkleinern; die bisherige Website bleibt aktiv.")
            if not doc.lower().startswith(b"<!doctype html"):
                raise ValueError
            doc.decode("utf-8")
            return doc
    except SyncError:
        raise
    except Exception:
        raise SyncError("Quellen oder Darstellung ungültig. Renderer-Prüfung lokal ausführen.") from None
