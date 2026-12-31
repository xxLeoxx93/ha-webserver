"""Download an immutable ZIP asset from a configured GitHub release."""
import hashlib
import http.client
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://api.github.com"
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
               "github-releases.githubusercontent.com"}
TIMEOUT = 15
DEADLINE = 90
META_LIMIT = 1024 * 1024


class SyncError(Exception):
    """Only user-safe messages; never include credentials or untrusted text."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configured(options):
    return all(isinstance(options.get(k), str) and options[k].strip()
               for k in ("github_repository", "github_asset", "github_token"))


def read_limited(response, limit, deadline):
    data = bytearray()
    while True:
        if time.monotonic() > deadline:
            raise SyncError("GitHub-Download hat zu lange gedauert.")
        chunk = response.read(min(65536, limit + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
        if len(data) > limit:
            raise SyncError("GitHub-Datei überschreitet das Größenlimit.")


def fetch_zip(options, limit, opener=None):
    if not configured(options):
        raise SyncError("GitHub bitte zuerst in der App-Konfiguration einrichten.")
    repo = options["github_repository"].strip()
    tag = options.get("github_tag") or "latest"
    asset_name = options["github_asset"].strip()
    token = options["github_token"].strip()
    if (not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo)
            or repo.split("/")[1] in (".", "..")
            or not isinstance(tag, str) or not tag or len(tag) > 250
            or not re.fullmatch(r"[A-Za-z0-9_.-]+\.zip", asset_name, re.I)
            or not re.fullmatch(r"[A-Za-z0-9_]+", token)):
        raise SyncError("GitHub-Konfiguration ungültig. Repository, Tag, ZIP-Name und Token prüfen.")

    opener = opener or build_opener(NoRedirect())
    deadline = time.monotonic() + DEADLINE
    common = {"User-Agent": "HA-Webserver", "Accept-Encoding": "identity"}
    headers = {**common, "Authorization": "Bearer " + token,
               "X-GitHub-Api-Version": "2022-11-28",
               "Accept": "application/vnd.github+json"}

    def get(url, request_headers):
        if time.monotonic() > deadline:
            raise SyncError("GitHub-Download hat zu lange gedauert.")
        return opener.open(Request(url, headers=request_headers), timeout=TIMEOUT)

    try:
        # The configured tag is literal, including the commonly used tag 'latest'.
        with get(f"{API}/repos/{repo}/releases/tags/{quote(tag, safe='')}", headers) as response:
            release = json.loads(read_limited(response, META_LIMIT, deadline))
        if not isinstance(release, dict) or release.get("draft") is not False:
            raise SyncError("GitHub-Release ist nicht veröffentlicht.")
        assets = release.get("assets")
        if not isinstance(assets, list):
            raise SyncError("GitHub-Release enthält keine gültige Dateiliste.")
        matches = [a for a in assets if isinstance(a, dict) and a.get("name") == asset_name
                   and a.get("state") == "uploaded"]
        if len(matches) != 1:
            raise SyncError("ZIP-Datei im konfigurierten GitHub-Release nicht gefunden.")
        asset = matches[0]
        size, asset_id = asset.get("size"), asset.get("id")
        if type(size) is not int or not 0 < size <= limit:
            raise SyncError(f"GitHub-ZIP ist leer oder überschreitet das Limit ({limit / (1024*1024):g} MiB).")
        if type(asset_id) is not int or asset_id <= 0:
            raise SyncError("GitHub-Datei-ID ungültig.")
        digest = asset.get("digest")
        if digest is not None and (not isinstance(digest, str)
                                   or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
            raise SyncError("GitHub-Prüfsumme ungültig.")
        # Never use an asset URL from the API response, and never forward the
        # Authorization header to a signed storage URL.
        try:
            response = get(f"{API}/repos/{repo}/releases/assets/{asset_id}",
                           {**headers, "Accept": "application/octet-stream"})
        except HTTPError as exc:
            if exc.code != 302:
                raise
            with exc:
                url = exc.headers.get("Location", "")
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.hostname not in ASSET_HOSTS
                    or parsed.username or parsed.password or parsed.port not in (None, 443)):
                raise SyncError("GitHub lieferte eine nicht erlaubte Download-Adresse.")
            response = get(url, common)
        with response:
            data = read_limited(response, size, deadline)
        if len(data) != size:
            raise SyncError("GitHub-ZIP wurde nicht vollständig geladen.")
        if digest and "sha256:" + hashlib.sha256(data).hexdigest() != digest:
            raise SyncError("GitHub-Prüfsumme stimmt nicht mit der ZIP-Datei überein.")
        return data
    except HTTPError as exc:
        with exc:
            if exc.code == 401:
                raise SyncError("GitHub-Token ungültig oder abgelaufen.") from None
            if exc.code in (403, 429):
                raise SyncError("GitHub-Zugriff verweigert oder API-Limit erreicht.") from None
            if exc.code == 404:
                raise SyncError("GitHub-Release nicht gefunden. Repository, Tag und Token-Rechte prüfen.") from None
        raise SyncError("GitHub konnte den Download nicht bereitstellen.") from None
    except (URLError, OSError, http.client.HTTPException):
        raise SyncError("GitHub ist nicht erreichbar oder der Download wurde unterbrochen.") from None
    except (ValueError, TypeError):
        raise SyncError("GitHub lieferte eine ungültige Antwort.") from None
