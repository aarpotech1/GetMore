# Get More by AArpotech1

A space-themed download manager for **Linux and Windows**. Get More pulls files down with
parallel HTTP segments, shows live download meters and a speed chart, caps bandwidth, can resume
everything automatically, verifies finished files with SHA-256 receipts, uploads them to your
Arpotec server, and carries **Sub-Zero** (formerly Shadow Zip) inside it.

Built with Python's standard library and Tkinter — no third-party runtime dependencies.

## Features

- **Parallel segments** — downloads are split into up to 16 ranged HTTP segments, each written at
  its own offset in the target file. Servers that ignore `Range` fall back to a single stream.
- **Auto-resume** — progress is checkpointed to `<file>.gmore.json` every half second. Pausing,
  a dropped connection (5 automatic retries with backoff), or closing the app and reopening it all
  continue from the exact byte reached. The queue is saved and restored on launch.
- **Bandwidth cap** — one shared token scheduler across all segments; set KB/s in the toolbar
  (0 = unlimited).
- **Download meters** — per-download progress bar with percentage, bytes, speed, ETA and segment
  count; plus an overall progress bar and a live download speed chart in the toolbar area.
- **Clipboard link catcher** — copy a direct download link (a file or media URL) anywhere on the
  system and Get More offers it in a bar at the bottom of the window: **Add to queue** or
  **Ignore**, with a "Remember for this session" option to add or ignore every later copied link
  automatically. Links already queued or finished, and text Get More copies itself (such as
  SHA-256 digests), are skipped.
- **Built-in link browser** — scan any web page for links (with a "downloadable only" filter),
  pick what you want and queue it.
- **SHA-256 receipts** — when a file completes, Get More hashes it and writes
  `<file>.receipt.json` with the URL, size, SHA-256, ETag, segment count and completion time.
- **Arpotec upload** — every finished file can be uploaded to your Arpotec server (POST
  multipart/form-data, or PUT streaming to `<url>/<filename>`) with an optional Bearer token. The
  server's reply is folded into the file's receipt. Configure the server in **Settings**;
  auto-upload is a toggle.
- **Packet analyzer** — a live tab listing every connection Get More opens (method, URL, status,
  bytes, open/closed), the request and response headers, an event log, and a throughput graph.
  Exportable as JSON or text.
- **Sub-Zero (Shadow Zip)** — the bundled snapshot tool for LVM, Btrfs, ZFS volumes and plain
  partitions: it makes a read-only snapshot and compresses it with 7z or zip, with a per-file
  SHA-256 manifest and an archive receipt. Also carves new partitions. Runs from the
  **Shadow Zip** tab (dry run by default; 7z and root for real runs).
- **Modem support** — a Modem button (and `getmore --modem`) finds attached USB/serial and
  cellular modems, reads the maker, model and signal strength by AT commands or
  ModemManager, and shows the connection Get More is downloading over. Read-only:
  Get More never dials or changes modem settings.
- **WiFi support** — a WiFi button (and `getmore --wifi`) shows the wireless network Get More is
  connected to, its signal and the networks nearby (nmcli / iw on Linux, netsh on Windows).
  Read-only: Get More never joins or changes WiFi settings.
- **Storage device detection** — a Storage button (and `getmore --storage`) lists the disks,
  partitions and mounted volumes with their filesystem, total size and free space (lsblk on
  Linux, PowerShell/CIM or `disk_usage` on Windows). Read-only: nothing is mounted or formatted.
- **Auto-update with update links** — Get More checks GitHub Releases on startup (and from the
  **Updates** panel, which shows the latest-release, all-releases and repository links). When a
  newer build is published it downloads the right asset for your OS and installs it, replacing
  the running program and restarting it.

## Run from source

```sh
python -m getmore
```

Needs Python 3.10+ with Tkinter (`python3-tk` on Debian/Ubuntu). On Windows, the official python.org
installer includes it.

Install as a command:

```sh
pip install .
getmore
```

## Build a standalone program

```sh
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name GetMore run_getmore.py
```

The result is `dist/GetMore.exe` on Windows or `dist/GetMore` on Linux. The included GitHub
Actions workflow (`.github/workflows/build.yml`) runs the tests on Ubuntu and Windows, builds both
binaries, and — when you push a version tag such as `v1.0.1` — publishes them on the GitHub
Release for that tag, which is what auto-update reads.

## Arpotec server setup

Open **Settings** and fill in:

| Field | Example | Notes |
| --- | --- | --- |
| Arpotec upload URL | `https://arpotec.example/api/upload` | POST goes here as-is; PUT appends the filename |
| Arpotec API token | `...` | Sent as `Authorization: Bearer <token>` |
| Upload method | `POST` or `PUT` | POST = multipart field `file`, PUT = raw body |

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests spin up a local HTTP server (range support, no-range fallback, upload capture, link scan)
and cover segmented download + receipt, pause/resume, bandwidth limiting, the packet analyzer and
the vendored Sub-Zero CLI.

## Credits

Get More by AArpotech1. Sub-Zero (formerly Shadow Zip) is bundled under `getmore/shadow_zip/` from
the Sub-Zero project by the same author.
