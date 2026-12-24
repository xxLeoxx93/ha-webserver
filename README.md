# HA Webserver

Host a static website inside Home Assistant OS through Ingress. Administrators can upload ZIPs, preview and download versions, restore an older version, and permanently delete inactive versions to free space. One version is active at a time.

## Install

1. Copy the `ha-webserver` directory containing `config.yaml` and `Dockerfile` into the Home Assistant local apps folder (`/addons` in many installations).
2. In **Settings → Apps → App store**, check for updates. Install and start **HA Webserver** under local apps.
3. Open it through Home Assistant and upload a website ZIP. Enable the sidebar entry if desired.

Ingress must provide authenticated user and group headers. Administrators manage the archive. Optionally set `reader_id` to a Home Assistant user ID to let that account open the active website. Only use trusted HTML and scripts. Include the app in HA backups to preserve its archive.

The generic app has a new slug and starts with its own archive. To retain data in an existing local installation, back up the existing app and keep its existing slug when updating its files. The archive format and data path are compatible. Set the reader option before relying on an existing reader's access.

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
