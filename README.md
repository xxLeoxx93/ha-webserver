# HA Webserver

Host a Git Markdown project or a static website inside Home Assistant OS through Ingress. Administrators can upload ZIPs, preview and download versions, restore an older version, and permanently delete inactive versions to free space. One version is active at a time.

## Install

1. In Home Assistant open **Settings → Apps → App store → ⋮ → Repositories**.
2. Add `https://github.com/xxLeoxx93/ha-webserver`.
3. Install and start **HA Webserver**, then configure Git Markdown or upload a website ZIP.

To publish an update, raise `version` in `ha-webserver/config.yaml`, add a `CHANGELOG.md` entry and push.

Ingress must provide authenticated user and group headers. Administrators manage the archive. Optionally set `reader_id` to a Home Assistant user ID to let that account open the active website. Only use trusted HTML and scripts. Include the app in HA backups to preserve its archive.

An install from this repository is a separate app from a local copy and starts with an empty archive. Back up the local app, download the versions you want to keep and upload them again before removing it.

## Git Markdown (opt-in, version 1.4.0)

This mode hosts a Markdown project with an approved Python renderer. It does
not infer a theme for arbitrary repositories. The public app has no project
templates, credentials or site content. It follows one private GitHub branch
and needs only read access to that repository's contents.

1. Back up the app including its archive. Keep the existing app slug,
   reader ID and ZIPs. Update in place and verify the existing ZIP first.
2. Review the renderer, including every frontend input and dependency.
   Calculate `sha256sum build.py` from the exact reviewed bytes. Only
   approve code you trust to run with the app's filesystem permissions.
3. Set the following options in the app configuration. Enter the fine-grained
   read-only token in the password field `github_token` on the server.
   Protect backups containing the token and full source snapshots.

```yaml
git_markdown: true
github_repository: "OWNER/REPOSITORY"
git_branch: "main"
git_interval: 5
renderer_sha256: "REPLACE_WITH_REVIEWED_SHA256"
```

Saving and restarting starts synchronization immediately. The interval is
in minutes (1–1440). Git mode takes precedence over release import. Press
**Versionen → Jetzt synchronisieren** for an immediate check. Reopen
**Versionen** for the latest UTC-based time displayed in your local timezone,
current commit and errors. Reload an open page to see updates.

The server resolves the exact branch ref, then downloads the commit's
source tarball only on change. It never uses release assets in this mode.
After validation it atomically switches the archive manifest. It keeps
the compressed sources locally and caches the rendered active document
only in RAM. On restart the app renders from the local verified snapshot,
even when GitHub is unavailable. Each distinct version consumes local
storage. Monitor free space and remove unneeded inactive versions manually.
The admin UI does not serve raw Git sources.

**Rollback.** Restore an archived ZIP or Git version. A restore or ZIP upload
during Git mode pauses polling across restarts until a successful manual
sync. To return to ZIP mode, restore the ZIP and disable `git_markdown`.
Before downgrading the app, restore a compatible backup. Previously approved
snapshots retain their recorded renderer approval for offline recovery.
Changing the configured digest applies to new downloads, not existing versions.

### Renderer contract

The project root must contain a reviewed `build.py`. Only its exact
administrator-approved SHA-256 may run. The app extracts regular files
into a new temporary directory and runs `python -I -S -B build.py --ingress`
there with an empty environment, no stdin and no third-party packages.
This isolates imports, not operating system permissions. Never approve
unreviewed scripts. The renderer must treat all content as untrusted data,
validate links, media and structure, escape markup, and pin any JS, CSS,
templates and other executable inputs **inside the approved code**.
Do not import or execute project code or shell commands from content.
A renderer change requires a new review and manual digest update.
If synchronization reports a missing or changed renderer, the admin UI shows
the exact Git commit and received SHA-256. Review that commit's renderer and
frontend dependencies first. Then copy the verified digest into
`renderer_sha256` under Settings → Apps → HA Webserver → Configuration.
Save, restart, and synchronize again. The active version is retained until
validation succeeds. Displaying a digest does not approve any code.
Markdown-only changes need just a push.

On validation failure exit nonzero. On success write only self-contained
UTF-8 HTML beginning with `<!doctype html>` to stdout. Scripts and styles
use data URLs within the existing sandbox. Limits are 45 seconds, 128 MiB
HTML, 64 MiB compressed sources, 200 MiB expanded tar including metadata,
4,000 entries and 64 MiB per file. Git LFS and submodules are not resolved.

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

Limits are 64 MiB for the ZIP, 200 MiB uncompressed, 64 MiB per file, 4,000 entries, 96 MiB of assets before embedding and 128 MiB for the final HTML. Larger documents require more RAM on the server and in the browser. Use standard stored or Deflate compression.

## Free up space

Open **Versions**, choose **Löschen** on an inactive version and confirm. Download a copy first if you need it later. The active version is protected and deleted version numbers are not reused.
