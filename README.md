# HA Webserver

Host a static website inside Home Assistant OS through Ingress. Administrators can upload ZIPs, preview and download versions, restore an older version, and permanently delete inactive versions to free space. One version is active at a time.

## Install

1. In Home Assistant open **Settings → Apps → App store → ⋮ → Repositories**.
2. Add `https://github.com/xxLeoxx93/ha-webserver`.
3. Install and start **HA Webserver**, then upload a website ZIP.

To publish an update, raise `version` in `ha-webserver/config.yaml`, add a `CHANGELOG.md` entry and push.

Ingress must provide authenticated user and group headers. Administrators manage the archive. Optionally set `reader_id` to a Home Assistant user ID to let that account open the active website. Only use trusted HTML and scripts. Include the app in HA backups to preserve its archive.

An install from this repository is a separate app from a local copy and starts with an empty archive. Back up the local app, download the versions you want to keep and upload them again before removing it.

## Import from GitHub Releases (optional)

In **Settings → Apps → HA Webserver → Configuration**, set the following
options, save and restart the app:

```yaml
github_repository: "OWNER/REPOSITORY"
github_tag: "latest"
github_asset: "website.zip"
github_token: "YOUR_READ_ONLY_TOKEN"
```

- `github_repository`: repository name in owner/repository format (not a URL).
- `github_tag`: exact release tag; defaults to the literal tag `latest`,
  not the most recently created release.
- `github_asset`: exact filename of an uploaded ZIP release asset. Use a
  prebuilt website ZIP, not the automatically generated source archive.
- `github_token`: fine-grained personal access token limited to that repository,
  with **Contents: Read-only** permission. Set it in the local app configuration,
  never in Git, a website ZIP or a URL. An expiring token is recommended.
  The token is stored in the app options, which are sensitive backup data.

Open the web UI as an administrator, choose **Versionen → Von GitHub aktualisieren**.
The app fetches the configured asset server-side, checks its size, GitHub's
SHA-256 digest when available, ZIP contents and bundled checksums if present.
It then uses the existing version archive. Identical active ZIPs are not
stored again. Failed downloads, invalid ZIPs or simultaneous archive changes
do not replace the active website. An older version can still be restored.
The app never sends the token to redirected download hosts or the website UI.
The ZIP remains available locally without GitHub or Internet access. The
import runs only on demand; the release must already have been built and published.
No additional Home Assistant privileges are required. Manual ZIP upload remains
available even without GitHub configuration.

Run the offline tests with `python -m unittest discover -s tests -v`.

## Website ZIP

Zip the contents of the build output directory. Put `index.html` at the root of the ZIP.

```text
website.zip
├── index.html
└── assets/
    ├── style.css
    ├── app.js
    └── logo.svg
```

Reference assets with quoted, relative paths.

```html
<link rel="stylesheet" href="assets/style.css">
<script defer src="assets/app.js"></script>
<img src="assets/logo.svg" alt="Logo">
```

Use one UTF-8 entry page with fragment links for navigation. Common local stylesheet, classic script and image references in the HTML are embedded for Ingress. Use inline data URLs for local CSS images and fonts. Bundle JavaScript into one classic script without module imports. Server-side code, separate HTML routes, external requests and JavaScript fetches are outside the supported format. An optional `SHA256SUMS.txt` must cover all ZIP files except itself.

Limits are 32 MiB for the ZIP, 200 MiB uncompressed, 64 MiB per file, 4,000 entries and 48 MiB of assets before embedding. Use standard stored or Deflate compression.

## Free up space

Open **Versions**, choose **Löschen** on an inactive version and confirm. Download a copy first if you need it later. The active version is protected and deleted version numbers are not reused.
