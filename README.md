# Comicarr

> **Status:** `v0.0.1-beta` (Early Beta Prerelease)

**Comicarr** is a modern, Servarr-style comic book management suite modeled after **Sonarr**, **Radarr**, and **Lidarr** — built on top of the **Mylar3** engine and designed to integrate seamlessly into a native **Windows 11 `*arr` + Jellyfin** media stack (**Prowlarr**, **qBittorrent**, and **Jellyfin**).

---

## Why Comicarr?

Mylar3 has a mature comic metadata and tracking backend, but its interface and torrent/DDL workflows differ significantly from modern `*arr` apps. Comicarr wraps Mylar3 in a fast **FastAPI + Vanilla JS** dark Servarr UI (`:8090`) while keeping Mylar3's full engine (`:8091`) and Prowlarr API compatibility completely intact.

---

## Key Features

### Servarr-Style Interface & Navigation
- **Familiar `*arr` layout:** Comics (Posters, Overview, Table), Calendar, Activity (Queue, History, Blocklist), Wanted (Monitored Missing / Cutoff), Settings, and System (Status, Tasks, Backup, Logs).
- **Consistent `*arr` terminology:** Uses **Monitored** / **Unmonitored** and **Downloaded** consistently across series cards, issue tables, and bulk actions.
- **Series Hero & Library Files View:** Displays cover art, disk usage, downloaded files on disk, manual **Link Issues** mapping for TPBs/collections, and per-file deletion.
- **Unified Windows 11 System Tray Launcher (`comicarr_tray.pyw`):** Runs and auto-supervises both the Mylar3 engine (`127.0.0.1:8091`) and Comicarr Web UI (`0.0.0.0:8090`) with one-click tray controls.

### Accurate Search, Matching & Language Filtering
- **Title + Year Priority Ranking:** Searching `Example Series 2007`, `Sample Run 2016`, or `Series Name 2099 2014` extracts the publication year (without breaking title-integral numbers like `Series Name 2099` or `2000 Anthology`) and ranks the exact title + exact year run **#1**.
- **Language Selector (Default: English):** Built into both **Add New Comic** and **Interactive Search** with automatic detection of foreign publishers, regional imprints, release tags (`[FR]`, `[ESP]`, `[RAW]`, etc.), and non-Latin scripts.
- **Strict Series & Volume Matching:** Rejects spinoffs, wrong volumes, and unrelated reprints (e.g., blocks single late volumes like `Collected Edition v21` from hijacking full-series searches).
- **Background Import Finalizer for Large Runs:** Adding 150–1,000+ issue series never times out before applying **Monitor All** and **Search on Add**; the UI shows live import progress and triggers monitoring/search automatically once ComicVine import completes.

### Reliable Downloads & Automatic Library Imports
- **Prowlarr + qBittorrent Integration:** Searches your Prowlarr comic indexers (with leading `"The "` stripped for better matches on classic runs) and sends verified magnets/torrents directly to qBittorrent (`mylar` category).
- **Strict Seeder Gate (`>= 4` seeds):** Automatically blocks dead or low-seed torrents (`0–3` seeds) in both automatic and Interactive Search.
- **Verified DDL Fallback:** Parses collection metadata across multi-page direct-download searches with 3-tier edition priority (Original Single Issues/Packs → Original-Era TPBs → Later Reprints), atomic `.part` downloads, and automatic mirror fallback.
- **Non-Blocking Multi-Gigabyte Importer:** Runs file copying, `.zip` pack extraction, and batched SQLite updates on background worker threads so the web UI stays responsive during multi-GB imports.
- **Smart Sibling-Series Routing:** Automatically splits combined runs into matching library folders (for example, `#001–141` → `Original Series (1963)` and `#142–544` → `Continuation Series (1981)`).
- **Stalled Torrent Watchdog & Orphaned `Snatched` Cleanup:** Automatically blocklists torrents stuck at `0%` with `0` peers after 3 minutes and retries the next source; deleting any torrent in Comicarr or qBittorrent automatically resets linked `Snatched` issues back to **Monitored**.
- **Jellyfin Notifications:** Optional automatic Jellyfin library scan triggered right after comics are imported.

---

## Architecture

```text
Browser / Servarr UI (http://localhost:8090)
        │
        ▼
Comicarr FastAPI Server (server.py :8090)
  ├── Proxies /api  ──► Mylar3 Engine (127.0.0.1:8091)  ◄── Prowlarr Sync
  ├── ComicVine API ──► Series & Volume Lookup (Title + Year + Language)
  ├── Prowlarr API  ──► Torrent Indexer Search (min 4 seeds)
  ├── DDL Fallback  ──► Collection Metadata Parser & Mirror Downloader
  ├── qBittorrent   ──► Torrent Grab, Queue Monitor & Stalled Watchdog
  └── Worker Thread ──► Atomic Import, ZIP Extract, Batched DB Sync & Jellyfin Refresh
```

---

## Prerequisites

- **OS:** Windows 11 (or Windows 10)
- **Python:** 3.11 or 3.12
- **Mylar3:** Installed at `C:\ProgramData\Mylar3\bin` with data directory at `C:\ProgramData\Mylar3\data` (overridable via environment variables)
- **qBittorrent:** Web UI enabled (default `http://localhost:8080`)
- **Prowlarr:** Running locally (default `http://localhost:9696`) with your configured comic-capable indexers
- **ComicVine API Key:** Free key from [comicvine.gamespot.com/api](https://comicvine.gamespot.com/api/) configured in **Settings → Metadata**
- **Jellyfin (Optional):** Comics library pointed at your configured Comics root folder

---

## Installation (Windows)

1. **Install Mylar3** into `C:\ProgramData\Mylar3\bin` and create an isolated virtual environment:
   ```powershell
   git clone https://github.com/mylar3/mylar3.git C:\ProgramData\Mylar3\bin
   python -m venv C:\ProgramData\Mylar3\venv
   C:\ProgramData\Mylar3\venv\Scripts\pip install -r C:\ProgramData\Mylar3\bin\requirements.txt
   ```

2. **Clone Comicarr** into `C:\ProgramData\Mylar3\comicarr` and install its dependencies:
   ```powershell
   git clone https://github.com/lukegoblin/comicarr.git C:\ProgramData\Mylar3\comicarr
   C:\ProgramData\Mylar3\venv\Scripts\pip install -r C:\ProgramData\Mylar3\comicarr\requirements.txt
   ```

3. **Launch via the System Tray app** (starts both Mylar3 on `:8091` and Comicarr on `:8090`):
   ```powershell
   Start-Process "C:\ProgramData\Mylar3\venv\Scripts\pythonw.exe" "C:\ProgramData\Mylar3\comicarr\comicarr_tray.pyw"
   ```
   Pass `/nobrowser` if adding to Windows Startup (`shell:startup`).

   Or run the FastAPI server directly for development:
   ```powershell
   cd C:\ProgramData\Mylar3\comicarr
   C:\ProgramData\Mylar3\venv\Scripts\python.exe -m uvicorn server:app --host 0.0.0.0 --port 8090 --reload
   ```

4. **Open Comicarr:** Navigate to **http://localhost:8090** and configure your root folder, ComicVine API key, qBittorrent credentials, and Jellyfin connection under **Settings**.

---

## Environment Variables

All paths and ports default to standard Windows Mylar3 locations and can be overridden:

| Variable | Default | Description |
| --- | --- | --- |
| `COMICARR_BASE_DIR` | `C:\ProgramData\Mylar3` | Root Mylar3 installation directory |
| `COMICARR_DATA_DIR` | `<BASE_DIR>\data` | Directory containing `mylar.db`, `config.ini`, and logs |
| `COMICARR_COMICS_DIR` | `~/Comics` | Fallback Comics root folder when not set in `config.ini` |
| `COMICARR_DOWNLOADS_DIR` | `~/Downloads/comicarr` | Fallback qBittorrent download folder |
| `COMICARR_DDL_DIR` | `~/Downloads/comicarr-ddl` | Fallback DDL staging folder |
| `PROWLARR_CONFIG_XML` | `C:\ProgramData\Prowlarr\config.xml` | Prowlarr config file for automatic API key discovery |
| `MYLAR_ENGINE_URL` | `http://127.0.0.1:8091` | Internal Mylar3 engine URL |
| `COMICARR_PORT` | `8090` | Web UI port (used by `comicarr_tray.pyw`) |
| `COMICARR_ENGINE_PORT` | `8091` | Mylar3 engine port (used by `comicarr_tray.pyw`) |

---

## Project Structure

```text
comicarr/
├── server.py            # FastAPI backend, smart matcher, Prowlarr/DDL/qBittorrent/Jellyfin integrations
├── comicarr_tray.pyw    # Windows system tray launcher & process supervisor
├── comicarr.ico         # Windows tray & shortcut icon
├── requirements.txt     # Python dependencies
└── static/
    ├── index.html       # Single-page app shell
    ├── app.js           # Servarr-style SPA frontend
    ├── styles.css       # Dark Servarr theme stylesheet
    └── logo.svg         # Comicarr vector logo
```

---

## Beta Notice (`v0.0.1-beta`)

This is an initial beta prerelease built and tested on native **Windows 11**. Expect rough edges, evolving APIs, and breaking changes before `v1.0.0`. Always keep backups of your `mylar.db` and `config.ini` (available directly under **System → Backup**).

---

## Credits & License

- Powered by the [Mylar3](https://github.com/mylar3/mylar3) comic engine.
- UI inspired by the [Servarr](https://wiki.servarr.com/) suite (Sonarr, Radarr, Lidarr, Prowlarr).
- Released under the [MIT License](LICENSE).
