import asyncio
import configparser
import datetime
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(os.environ.get("COMICARR_BASE_DIR", r"C:\ProgramData\Mylar3"))
BIN_DIR = BASE_DIR / "bin"
DATA_DIR = Path(os.environ.get("COMICARR_DATA_DIR", str(BASE_DIR / "data")))
LOGS_DIR = DATA_DIR / "logs"
BACKUP_DIR = DATA_DIR / "backup"
CACHE_DIR = DATA_DIR / "cache"
COVER_CACHE_DIR = DATA_DIR / "comicarr_covers"
CONFIG_INI = DATA_DIR / "config.ini"
MYLAR_DB = DATA_DIR / "mylar.db"
EXTRA_CFG = DATA_DIR / "comicarr_extra.json"
PROWLARR_CFG = Path(os.environ.get("PROWLARR_CONFIG_XML", r"C:\ProgramData\Prowlarr\config.xml"))
STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_COMICS_DIR = os.environ.get("COMICARR_COMICS_DIR", str(Path.home() / "Comics"))
DEFAULT_DOWNLOADS_DIR = os.environ.get("COMICARR_DOWNLOADS_DIR", str(Path.home() / "Downloads" / "comicarr"))
DEFAULT_DDL_DIR = os.environ.get("COMICARR_DDL_DIR", str(Path.home() / "Downloads" / "comicarr-ddl"))

MYLAR_ENGINE_URL = os.environ.get("MYLAR_ENGINE_URL", "http://127.0.0.1:8091")

COVER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Comicarr", version="0.0.1-beta")


COMIC_EXTS = {".cbz", ".cbr", ".cb7", ".pdf"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
IMPORTED_TORRENTS_FILE = DATA_DIR / "comicarr_imported.json"
MIN_TORRENT_SEEDS = 4  # Never allow 0-3 seed torrents through!
_torrent_comic_map: Dict[str, str] = {}  # hash_lower -> comic_id
_imported_torrents: set = set()  # hashes already imported to the Comics library
_importing_hashes: set = set()  # hashes currently importing in background thread
_importing_comic_ids: set = set()  # comicIds currently importing in background thread
_last_snatched_ts: Dict[str, float] = {}  # comic_id -> monotonic timestamp of latest snatch (45s grace period)
_stalled_first_seen: Dict[str, float] = {}  # hash_lower -> monotonic timestamp when first seen stuck at 0%
_gc_cache: Dict[str, tuple[float, Any]] = {}  # key -> (expires_at, data)
_ddl_semaphore: Optional[asyncio.Semaphore] = None
_importer_task: Optional[asyncio.Task] = None

STALLED_TORRENT_TIMEOUT_SEC = 180  # 3 minutes at 0% with 0 real peers -> auto-blocklist & fallback!


def _load_imported_torrents() -> None:
    try:
        if IMPORTED_TORRENTS_FILE.exists():
            data = json.loads(IMPORTED_TORRENTS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                _imported_torrents.update(str(h).lower() for h in data if h)
    except Exception:
        pass


def _save_imported_torrents() -> None:
    try:
        IMPORTED_TORRENTS_FILE.write_text(json.dumps(sorted(_imported_torrents), indent=2), encoding="utf-8")
    except Exception:
        pass


_load_imported_torrents()


def _effective_min_seeds(cp: Optional[configparser.ConfigParser] = None) -> int:
    c = cp or read_mylar_config()
    try:
        return max(MIN_TORRENT_SEEDS, c.getint("Torrents", "minseeds", fallback=MIN_TORRENT_SEEDS))
    except Exception:
        return MIN_TORRENT_SEEDS


def _reset_snatched_for_comic(comic_id: str) -> int:
    """Reset any orphaned Snatched issues/annuals back to Wanted (Monitored)."""
    if not comic_id:
        return 0
    cnt = db_execute(
        "UPDATE issues SET Status = 'Wanted' WHERE ComicID = ? AND lower(COALESCE(Status,'')) = 'snatched'",
        (str(comic_id),),
    )
    try:
        db_execute(
            "UPDATE annuals SET Status = 'Wanted' WHERE ComicID = ? AND lower(COALESCE(Status,'')) = 'snatched'",
            (str(comic_id),),
        )
    except Exception:
        pass
    return cnt


def _get_ddl_semaphore() -> asyncio.Semaphore:
    global _ddl_semaphore
    if _ddl_semaphore is None:
        _ddl_semaphore = asyncio.Semaphore(2)
    return _ddl_semaphore


def _cache_get(key: str) -> Any:
    entry = _gc_cache.get(key)
    if entry and entry[0] > time.time():
        return entry[1]
    return None


def _cache_set(key: str, val: Any, ttl: int = 600) -> None:
    if len(_gc_cache) > 250:
        now = time.time()
        for k in [k for k, v in _gc_cache.items() if v[0] <= now]:
            _gc_cache.pop(k, None)
    _gc_cache[key] = (time.time() + ttl, val)


def _get_blocklisted_hashes() -> set:
    rows = db_query("SELECT ID FROM failed WHERE ID IS NOT NULL")
    return {str(r["ID"]).strip().lower() for r in rows if r.get("ID")}


def _add_to_blocklist(item_hash: str, title: str, comic_id: Optional[str] = None, provider: str = "Prowlarr", reason: str = "Stalled (0 peers)") -> None:
    h = (item_hash or "").strip().lower()
    if not h:
        return
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cname = title
    if comic_id:
        cr = db_query("SELECT ComicName FROM comics WHERE ComicID = ?", (comic_id,))
        if cr:
            cname = cr[0]["ComicName"]
    try:
        db_execute(
            "INSERT INTO failed (ID, Status, ComicID, IssueID, Provider, ComicName, Issue_Number, NZBName, DateFailed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (h, reason, comic_id or "", "", provider, cname, "", title, now_str),
        )
    except Exception:
        pass


def _get_series_context(comic_id: str) -> Dict[str, Any]:
    """Return complete volume/year/date-span/issue-count context for accurate matching."""
    rows = db_query(
        "SELECT ComicID, ComicName, ComicYear, ComicVersion, Total, Type, Description, ComicLocation FROM comics WHERE ComicID = ?",
        (comic_id,),
    )
    if not rows:
        return {}
    r = rows[0]
    series_name = r["ComicName"] or ""
    year_str = str(r.get("ComicYear") or "").strip()
    year_int = int(year_str) if year_str.isdigit() else None
    total = int(r.get("Total") or 0)

    # Determine volume number (from ComicVersion OR by ordering same-title comics in DB by ComicYear)
    vol_num = None
    cv_ver = str(r.get("ComicVersion") or "").strip()
    vm = re.search(r"(\d+)", cv_ver)
    if vm:
        vol_num = int(vm.group(1))
    else:
        same_title = db_query("SELECT ComicID, ComicYear FROM comics WHERE lower(ComicName) = lower(?) ORDER BY CAST(ComicYear AS INTEGER) ASC", (series_name,))
        if len(same_title) > 1:
            for idx, st in enumerate(same_title, 1):
                if str(st["ComicID"]) == str(comic_id):
                    vol_num = idx
                    break

    # Issue date span (for checking year compatibility accurately)
    span = db_query("SELECT MIN(ReleaseDate) as mn, MAX(ReleaseDate) as mx FROM issues WHERE ComicID = ? AND ReleaseDate IS NOT NULL AND ReleaseDate != ''", (comic_id,))
    end_year = year_int
    if span and span[0].get("mx"):
        ym = re.match(r"(\d{4})", str(span[0]["mx"]))
        if ym:
            end_year = max(end_year or 0, int(ym.group(1)))

    return {
        "comicId": str(comic_id),
        "title": series_name,
        "year": year_int,
        "yearStr": year_str,
        "endYear": end_year,
        "volume": vol_num,
        "total": total,
        "bookType": r.get("Type") or "Print",
        "description": r.get("Description") or "",
        "path": r.get("ComicLocation") or "",
    }


def _parse_collects_for_series(
    text: str,
    series_name: str,
    series_year: Optional[int] = None,
    series_volume: Optional[int] = None,
    total_issues: int = 0,
    series_end_year: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Strictly parse 'Collects ...' / 'COLLECTING: ...' clauses from a GetComics page or ComicInfo.xml.
    Returns {'issues': set[int], 'matched': bool, 'wrongVolume': bool, 'summary': str}.
    """
    result = {"issues": set(), "matched": False, "wrongVolume": False, "summary": ""}
    if not text:
        return result

    t = html.unescape(text)
    # Find Collects / Collecting sentences, stopping before site boilerplate
    blocks = re.findall(
        r"collect(?:s|ing)\s*:?\s*([^\n]{4,280}?)(?=(?:(?<!\bVol)(?<!\bNo)\.(?:\s|$)|Free\s+\w+\s+Comics|Language\s*:|Year\s*:|Size\s*:|Download\s+Now|\n|$))",
        t,
        re.I,
    )
    if not blocks:
        return result

    result["summary"] = blocks[0].strip()[:180]
    req_key = _canonical_series_key(series_name)
    req_compact = req_key.replace(" ", "")

    for block in blocks:
        # Split multi-title lists like "X-Men: First Class (2006) 1-8, X-Men: First Class Special (2007) 1, X-Men: First Class (2007) 1-3"
        clauses = re.split(r"(?:,\s*|;\s*|\s+and\s+|\s+&\s+)", block, flags=re.I)
        for clause in clauses:
            c = clause.strip()
            if not c or len(c) < 3:
                continue

            # Extract explicit year "(2006)" or "(2007)" in this clause
            c_years = _extract_years(c)
            # Extract explicit Volume number "Volume 2" / "Vol. 2" / "v2" in this clause
            c_vol_m = re.search(r"\b(?:volume|vol\.?|v)\s*0*(\d{1,2})\b", c, re.I)
            c_vol = int(c_vol_m.group(1)) if c_vol_m else None

            # Extract the series title part of this clause (everything before year/volume/#/issue range)
            c_head = re.split(r"(?:\(\s*(?:19|20)\d{2}|\b(?:volume|vol\.?|v)\s*\d|\s#\d|\s\d{1,4}\s*[-–]\s*\d|\s+\d{1,4}\s*$)", c, maxsplit=1, flags=re.I)[0].strip()
            c_head = re.sub(r"[\s\-–—:]+$", "", c_head)
            c_key = _canonical_series_key(c_head)

            if not c_key:
                continue
            # Must be an EXACT canonical match for our series (rejects 'x men first class special', 'x men first class finals', 'giant size x men first class')
            if c_key != req_key and c_key.replace(" ", "") != req_compact:
                continue

            # Extract issue numbers from the remainder of this clause (after removing year & volume tokens!)
            c_rem = c[len(c_head):]
            c_rem = re.sub(r"\(\s*(?:19|20)\d{2}(?:\s*[-–]\s*(?:19|20)\d{2})?\s*\)", " ", c_rem)
            c_rem = re.sub(r"\b(?:volume|vol\.?|v)\s*0*\d{1,2}\b", " ", c_rem, flags=re.I)

            c_nums = set()
            for rm in re.finditer(r"#?0*(\d{1,4})\s*[-–]\s*#?0*(\d{1,4})\b", c_rem):
                lo, hi = int(rm.group(1)), int(rm.group(2))
                if 0 < lo <= hi and (hi - lo) <= 1500:
                    c_nums.update(range(lo, hi + 1))
            for sm in re.finditer(r"(?:#|issue\s*|no\.?\s*|^|\s)0*(\d{1,4})(?:\s|,|$)", c_rem, re.I):
                n = int(sm.group(1))
                if 0 < n <= 2000 and not any(n in range(lo, hi + 1) for lo, hi in [(int(x.group(1)), int(x.group(2))) for x in re.finditer(r"(\d+)\s*[-–]\s*(\d+)", c_rem)]):
                    c_nums.add(n)

            # Volume / Year disambiguation checks!
            if series_year and c_years:
                if series_year not in c_years:
                    result["wrongVolume"] = True
                    continue
            if series_volume is not None and c_vol is not None:
                if c_vol != series_volume:
                    result["wrongVolume"] = True
                    continue
            # Also if clause says "Volume 2" and our series has NO explicit ComicVersion but is an older 2006 miniseries while release is 2008+, guard via issue bounds too
            if total_issues > 0 and c_nums and max(c_nums) > total_issues:
                # e.g., Collects #11-16 CANNOT belong to an 8-issue series!
                result["wrongVolume"] = True
                continue

            if c_nums:
                result["issues"].update(c_nums)
                result["matched"] = True

    return result


def _safe_folder_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "", html.unescape(name or "")).strip().rstrip(".")


def _ensure_series_folder(comic_id: str) -> Optional[Path]:
    rows = db_query("SELECT ComicName, ComicYear, ComicLocation, ComicImage FROM comics WHERE ComicID = ?", (comic_id,))
    if not rows:
        return None
    r = rows[0]
    loc = (r.get("ComicLocation") or "").strip()
    if not loc or loc.lower() == "none":
        cp = read_mylar_config()
        dest_root = cp.get("General", "destination_dir", fallback=DEFAULT_COMICS_DIR).strip()
        year = (r.get("ComicYear") or "").strip()
        folder = _safe_folder_name(f"{r['ComicName']} ({year})" if year else r["ComicName"])
        loc = str(Path(dest_root) / folder)
        db_execute("UPDATE comics SET ComicLocation = ? WHERE ComicID = ?", (loc, comic_id))
    p = Path(loc)
    p.mkdir(parents=True, exist_ok=True)
    # Ensure cover.jpg exists in series folder for Jellyfin
    cov_dest = p / "cover.jpg"
    if not cov_dest.exists():
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(comic_id))
        for cand in [
            Path(r.get("ComicImage") or "") if r.get("ComicImage") else None,
            CACHE_DIR / f"{comic_id}.jpg",
            COVER_CACHE_DIR / f"{safe_id}.jpg",
        ]:
            if cand and cand.is_file() and cand.stat().st_size > 500:
                try:
                    shutil.copy2(str(cand), str(cov_dest))
                except Exception:
                    pass
                break
    return p


def _list_series_files(loc: Optional[str]) -> List[Dict[str, Any]]:
    if not loc or not os.path.isdir(loc):
        return []
    files = []
    for root, _, fns in os.walk(loc):
        for fn in sorted(fns):
            p = Path(root) / fn
            if p.suffix.lower() in COMIC_EXTS:
                try:
                    sz = p.stat().st_size
                except OSError:
                    sz = 0
                files.append(
                    {
                        "name": fn,
                        "path": str(p),
                        "size": sz,
                        "format": p.suffix.lstrip(".").upper(),
                    }
                )
    return files


def _match_series_for_filename(filename: str) -> Optional[str]:
    comics = db_query("SELECT ComicID, ComicName, ComicYear FROM comics")
    if not comics:
        return None
    fn_years = _extract_years(filename)
    candidates = []
    for c in comics:
        if _series_matches_title(c["ComicName"], filename):
            score = len(_normalize_words(c["ComicName"])) * 10
            cy = int(c["ComicYear"]) if str(c.get("ComicYear") or "").isdigit() else None
            if cy and fn_years:
                if cy in fn_years:
                    score += 30
                elif any(0 <= (y - cy) <= 2 for y in fn_years):
                    score += 15
                elif max(fn_years) < cy:
                    score -= 20
            candidates.append((score, str(c["ComicID"])))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def _parse_issue_numbers_from_text(text: str) -> set:
    """Extract issue numbers from strings like 'Collects X-Men #1-5', '#1-4', 'Issues 6-10', '001-016'."""
    nums = set()
    if not text:
        return nums
    t = re.sub(r"\b(19|20)\d{2}\b", " ", html.unescape(text))
    # Explicit ranges like #1-5, #1–4, 001-016, issues 6-10
    for m in re.finditer(r"(?:#|issues?\s*|no\.?\s*|\()?\s*0*(\d{1,4})\s*[-–]\s*#?0*(\d{1,4})\b", t, re.I):
        lo, hi = int(m.group(1)), int(m.group(2))
        if 0 < lo <= hi and (hi - lo) <= 300:
            nums.update(range(lo, hi + 1))
    # Standalone #N mentions inside a Collects clause
    for m in re.finditer(r"#0*(\d{1,4})\b(?!\s*[-–]\s*\d)", t):
        n = int(m.group(1))
        if 0 < n <= 2000:
            nums.add(n)
    return nums


def _read_cbz_comicinfo_summary(fp: Path) -> Dict[str, str]:
    out = {"number": "", "summary": "", "series": ""}
    if fp.suffix.lower() != ".cbz" or not fp.is_file():
        return out
    try:
        with zipfile.ZipFile(fp, "r") as zf:
            xml_name = next((n for n in zf.namelist() if n.lower().endswith("comicinfo.xml")), None)
            if not xml_name:
                return out
            root = ET.fromstring(zf.read(xml_name))
            out["number"] = (root.findtext("Number") or "").strip()
            out["summary"] = (root.findtext("Summary") or "").strip()
            out["series"] = (root.findtext("Series") or "").strip()
    except Exception:
        pass
    return out


def _read_series_file_map(series_dir: Path) -> Dict[str, List[int]]:
    mf = series_dir / ".comicarr_map.json"
    if mf.exists():
        try:
            return json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _write_series_file_map(series_dir: Path, data: Dict[str, List[int]]) -> None:
    try:
        (series_dir / ".comicarr_map.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _detect_covered_issue_numbers(
    fp: Path,
    series_name: str,
    series_desc: str = "",
    extra_hint_text: str = "",
    saved_map: Optional[Dict[str, List[int]]] = None,
    series_year: Optional[int] = None,
    series_volume: Optional[int] = None,
    total_issues: int = 0,
    max_issue_num: int = 0,
) -> set:
    nums = set()
    fname = fp.name

    # 1. Explicit persisted mapping (from GetComics "Collects ..." or user manual map)
    if saved_map and fname in saved_map:
        nums.update(int(x) for x in saved_map[fname] if str(x).isdigit())
        if nums:
            return nums

    # 2. Extra hint text (e.g., GetComics post page "Collects X-Men: First Class Volume 2 #1-5")
    if extra_hint_text:
        parsed = _parse_collects_for_series(
            extra_hint_text,
            series_name=series_name,
            series_year=series_year,
            series_volume=series_volume,
            total_issues=total_issues,
        )
        if parsed["issues"]:
            nums.update(parsed["issues"])
        elif parsed["wrongVolume"]:
            # Explicitly belongs to a different volume/year — do NOT guess issue numbers!
            return set()

    # 3. Fast filename parsing first for obvious single-issue files (avoids opening/unzipping 500+ CBZs on bulk pack import)
    max_bound = max(total_issues, max_issue_num) if max_issue_num else total_issues
    is_explicit_tpb = bool(re.search(r"\b(tpb|trade\s+paperback|omnibus|compendium|collection|hardcover|hc|gn|graphic\s+novel)\b", fname, re.I))
    is_annual = bool(re.search(r"\bannual\b", fname, re.I))
    fn_no_year = re.sub(r"\b(19|20)\d{2}\b", " ", fname)

    if not nums and not is_explicit_tpb and not is_annual:
        # Check explicit issue range in filename (e.g. "001-016" or "(1-5)")
        for m in re.finditer(r"(?<!\d)0*(\d{1,4})\s*[-–]\s*0*(\d{1,4})(?!\d)", fn_no_year):
            prefix = fn_no_year[max(0, m.start() - 8) : m.start()].lower()
            if re.search(r"\b(?:vol\.?|volume|v)\s*$", prefix):
                continue
            lo, hi = int(m.group(1)), int(m.group(2))
            if 0 < lo <= hi and (hi - lo) <= 1500 and (max_bound == 0 or hi <= max_bound):
                nums.update(range(lo, hi + 1))

        # Single-issue filename number (handles "Uncanny X-Men v1 114.cbr" while never misparsing TPBs like "v01 - Mutant Mayhem")
        if not nums:
            t_no_vol = re.sub(r"\b(vol\.?|volume|v|book|tpb)\s*\d+\b", " ", fn_no_year, flags=re.I)
            m = re.search(r"(?:#|issue\s*|no\.?\s*|\s)0*(\d{1,4})(?:\s|\(|\[|\.|$)", t_no_vol, re.I)
            if m:
                n = int(m.group(1))
                if max_bound == 0 or n <= max_bound:
                    nums.add(n)

    # 4. ComicInfo.xml inside .cbz (for TPBs/collections or whenever filename parsing didn't find a match)
    if not nums:
        ci = _read_cbz_comicinfo_summary(fp)
        if ci["summary"]:
            parsed_ci = _parse_collects_for_series(
                ci["summary"],
                series_name=series_name,
                series_year=series_year,
                series_volume=series_volume,
                total_issues=total_issues,
            )
            if parsed_ci["issues"]:
                nums.update(parsed_ci["issues"])
            elif parsed_ci["wrongVolume"]:
                return set()
        if not nums and ci["number"].isdigit():
            if not ci["series"] or _series_matches_title(series_name, ci["series"]):
                nums.add(int(ci["number"]))

    # 5. Explicit issue range in TPB filename (e.g. "TPB (1-5)")
    if not nums:
        for m in re.finditer(r"(?<!\d)0*(\d{1,4})\s*[-–]\s*0*(\d{1,4})(?!\d)", fn_no_year):
            prefix = fn_no_year[max(0, m.start() - 8) : m.start()].lower()
            if re.search(r"\b(?:vol\.?|volume|v)\s*$", prefix):
                continue
            lo, hi = int(m.group(1)), int(m.group(2))
            if 0 < lo <= hi and (hi - lo) <= 1500 and (max_bound == 0 or hi <= max_bound):
                nums.update(range(lo, hi + 1))

    # 6. Match TPB subtitle against Collected Editions in ComicVine description (e.g., "Mutant Mayhem (#1-5)")
    if series_desc and not nums:
        fn_low = re.sub(r"[^a-z0-9]+", " ", fname.lower())
        for m in re.finditer(r"([^\n(]{4,80})\(\s*#?(\d{1,4})\s*[-–]\s*#?(\d{1,4})\s*\)", series_desc):
            ed_title = m.group(1).strip()
            sub = re.split(r"[-:]", ed_title)[-1].strip()
            sub_words = _normalize_words(sub)
            if sub_words and all(re.search(rf"\b{re.escape(w)}\b", fn_low) for w in sub_words):
                lo, hi = int(m.group(2)), int(m.group(3))
                if 0 < lo <= hi and (hi - lo) <= 200 and (max_bound == 0 or hi <= max_bound):
                    nums.update(range(lo, hi + 1))

    return nums


def _sync_imported_files_to_db(
    comic_id: str,
    imported_paths: List[Path],
    extra_hint_text: str = "",
    explicit_issue_ids: Optional[List[str]] = None,
) -> int:
    """Update Mylar3 issues & comics.Have in ONE fast batched transaction (safe for 500+ file packs)."""
    if not comic_id or not imported_paths:
        return 0
    ctx = _get_series_context(comic_id)
    series_name = ctx.get("title", "")
    series_desc = ctx.get("description", "")
    series_year = ctx.get("year")
    series_volume = ctx.get("volume")
    total_issues = ctx.get("total", 0)
    series_dir = Path(ctx["path"]) if ctx.get("path") else imported_paths[0].parent
    saved_map = _read_series_file_map(series_dir)
    map_dirty = False

    issues = db_query("SELECT IssueID, Issue_Number, Status FROM issues WHERE ComicID = ?", (comic_id,))
    num_to_issue_ids: Dict[int, List[str]] = {}
    for iss in issues:
        s = str(iss["Issue_Number"]).strip()
        if s.isdigit():
            num_to_issue_ids.setdefault(int(s), []).append(str(iss["IssueID"]))
    max_issue_num = max(num_to_issue_ids.keys(), default=total_issues)

    # Also build map for annuals (e.g. "Uncanny X-Men Annual 01.cbr")
    annuals = db_query("SELECT IssueID, Issue_Number FROM annuals WHERE ComicID = ?", (comic_id,))
    annual_num_to_ids: Dict[int, List[str]] = {}
    for ann in annuals:
        s = str(ann["Issue_Number"]).strip()
        if s.isdigit():
            annual_num_to_ids.setdefault(int(s), []).append(str(ann["IssueID"]))

    issue_updates: List[tuple] = []
    annual_updates: List[tuple] = []

    for fp in imported_paths:
        if not fp.exists():
            continue
        try:
            fsize = fp.stat().st_size
        except OSError:
            continue
        fname = fp.name

        # Annual file matching
        if annual_num_to_ids and re.search(r"\bannual\b", fname, re.I):
            am = re.search(r"\bannual\s*#?0*(\d{1,3})\b", fname, re.I)
            if am:
                anum = int(am.group(1))
                for aid in annual_num_to_ids.get(anum, []):
                    annual_updates.append((fname, str(fsize), aid))
                continue

        covered_nums = _detect_covered_issue_numbers(
            fp,
            series_name=series_name,
            series_desc=series_desc,
            extra_hint_text=extra_hint_text,
            saved_map=saved_map,
            series_year=series_year,
            series_volume=series_volume,
            total_issues=total_issues,
            max_issue_num=max_issue_num,
        )
        # Only persist multi-issue TPB/collection mappings into .comicarr_map.json (keeps file tiny & list_series instant)
        if len(covered_nums) > 1 and fname not in saved_map:
            saved_map[fname] = sorted(covered_nums)
            map_dirty = True

        matched_any = False
        for n in covered_nums:
            for iid in num_to_issue_ids.get(n, []):
                issue_updates.append((fname, str(fsize), iid))
                matched_any = True

        # Only apply explicit_issue_ids if this file is NOT a TPB/volume belonging to another volume
        is_tpb = bool(re.search(r"\b(tpb|vol\.?\s*\d+|v0*\d+|omnibus|compendium|collection)\b", fname, re.I))
        if not matched_any and explicit_issue_ids and not is_tpb:
            for iid in explicit_issue_ids:
                issue_updates.append((fname, str(fsize), str(iid)))
                matched_any = True

        if not matched_any and len(issues) == 1:
            issue_updates.append((fname, str(fsize), str(issues[0]["IssueID"])))

    if map_dirty:
        _write_series_file_map(series_dir, saved_map)

    marked = len(issue_updates) + len(annual_updates)
    if issue_updates or annual_updates:
        conn = sqlite3.connect(str(MYLAR_DB), timeout=30.0)
        try:
            with conn:
                if issue_updates:
                    conn.executemany(
                        "UPDATE issues SET Status = 'Downloaded', Location = ?, ComicSize = ? WHERE IssueID = ?",
                        issue_updates,
                    )
                if annual_updates:
                    conn.executemany(
                        "UPDATE annuals SET Status = 'Downloaded', Location = ?, ComicSize = ? WHERE IssueID = ?",
                        annual_updates,
                    )
                have_row = conn.execute(
                    "SELECT COUNT(*) FROM issues WHERE ComicID = ? AND lower(Status) IN ('downloaded','archived')",
                    (comic_id,),
                ).fetchone()
                if have_row:
                    conn.execute("UPDATE comics SET Have = ? WHERE ComicID = ?", (int(have_row[0]), comic_id))
        finally:
            conn.close()
    return marked


def sync_series_disk_files(comic_id: str) -> int:
    """Scan a series folder on disk and sync all comic files into Mylar3 DB."""
    p = _ensure_series_folder(comic_id)
    if not p:
        return 0
    files = [Path(f["path"]) for f in _list_series_files(str(p))]
    if not files:
        return 0
    return _sync_imported_files_to_db(comic_id, files)


async def _notify_jellyfin_if_enabled():
    extra = read_extra_config()
    if not extra.get("jellyfin_enabled") or not extra.get("jellyfin_apikey"):
        return
    url = (extra.get("jellyfin_url") or "http://localhost:8096").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            await client.post(f"{url}/Library/Refresh", headers={"X-Emby-Token": extra["jellyfin_apikey"]})
    except Exception:
        pass


def _zip_member_matches_series_volume(member_path: str, ctx: Dict[str, Any]) -> bool:
    """When extracting a multi-volume zip pack (e.g. Vol 1 + Vol 2), keep only files matching target series/volume/year."""
    if not ctx:
        return True
    p = member_path.replace("\\", "/")
    fname = Path(p).name
    # Reject obvious spinoffs inside packs unless the series itself is that spinoff
    if not _series_matches_title(ctx["title"], fname, allow_tpb_subtitle=False):
        # Allow if parent folder matches and filename is short like "01.cbr" or "Issue 01.cbz"
        parent = Path(p).parent.name
        if not (parent and _series_matches_title(ctx["title"], parent, allow_tpb_subtitle=False) and re.search(r"\d", fname)):
            return False

    series_year = ctx.get("year")
    end_year = ctx.get("endYear") or series_year
    series_vol = ctx.get("volume")

    # Check explicit volume marker in member path/folder (e.g., "Vol 1", "v2", "Volume 02")
    vols_in_path = [int(m.group(1)) for m in re.finditer(r"\b(?:vol\.?|volume|v)\s*0*(\d{1,2})\b", p, re.I)]
    if series_vol is not None and vols_in_path:
        if series_vol not in vols_in_path:
            return False

    # Check explicit issue year in filename/folder (e.g., "(2006)" vs "(2007)" / "(2008)")
    fn_years = _extract_years(fname)
    if series_year and fn_years:
        # Single issue published in 2006 cannot belong to a 2007 series; issue published in 2008 cannot belong to a 2006-2007 series
        if max(fn_years) < series_year:
            return False
        if end_year and min(fn_years) > (end_year + 1):
            return False

    return True


def _safe_copy_or_move(src: Path, dst: Path, move_files: bool) -> None:
    """Atomic copy/move using a temp file so Comicarr never leaves half-copied comics on disk."""
    if move_files:
        try:
            shutil.move(str(src), str(dst))
            return
        except Exception:
            pass
    tmp = dst.with_name(dst.name + ".importing")
    try:
        shutil.copy2(str(src), str(tmp))
        os.replace(str(tmp), str(dst))
        if move_files:
            src.unlink(missing_ok=True)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _import_comic_path_sync(
    src_path: Path,
    comic_id: Optional[str] = None,
    move_files: bool = False,
    extra_hint_text: str = "",
    explicit_issue_ids: Optional[List[str]] = None,
) -> tuple[Optional[str], List[Path], Dict[str, List[Path]]]:
    """
    Synchronous worker implementation (runs in asyncio.to_thread so Uvicorn HTTP stays 100% responsive!).
    Copies for torrents (keeps seeding), moves for DDL. Extracts .zip packs and routes split runs cleanly.
    """
    if not src_path.exists():
        return None, [], {}

    comic_files: List[Path] = []
    zip_packs: List[Path] = []
    if src_path.is_file():
        ext = src_path.suffix.lower()
        if ext in COMIC_EXTS:
            comic_files.append(src_path)
        elif ext == ".zip":
            zip_packs.append(src_path)
    else:
        for root, _, fns in os.walk(src_path):
            for fn in sorted(fns):
                p = Path(root) / fn
                ext = p.suffix.lower()
                if ext in COMIC_EXTS:
                    comic_files.append(p)
                elif ext == ".zip":
                    zip_packs.append(p)

    if not comic_files and not zip_packs:
        return None, [], {}

    cid = comic_id or _match_series_for_filename(src_path.name) or _match_series_for_filename((comic_files or zip_packs)[0].name)

    if cid and extra_hint_text:
        cur_ctx = _get_series_context(cid)
        if cur_ctx:
            cur_parsed = _parse_collects_for_series(
                extra_hint_text,
                series_name=cur_ctx["title"],
                series_year=cur_ctx["year"],
                series_volume=cur_ctx["volume"],
                total_issues=cur_ctx["total"],
            )
            if cur_parsed["wrongVolume"] and not cur_parsed["issues"]:
                same_comics = db_query("SELECT ComicID FROM comics WHERE lower(ComicName) = lower(?)", (cur_ctx["title"],))
                for sc in same_comics:
                    scid = str(sc["ComicID"])
                    if scid == str(cid):
                        continue
                    alt_ctx = _get_series_context(scid)
                    alt_parsed = _parse_collects_for_series(
                        extra_hint_text,
                        series_name=alt_ctx["title"],
                        series_year=alt_ctx["year"],
                        series_volume=alt_ctx["volume"],
                        total_issues=alt_ctx["total"],
                    )
                    if alt_parsed["issues"]:
                        cid = scid
                        explicit_issue_ids = None
                        break

    ctx = _get_series_context(cid) if cid else {}
    if cid:
        dest_dir = _ensure_series_folder(cid)
    else:
        cp = read_mylar_config()
        dest_root = Path(cp.get("General", "destination_dir", fallback=DEFAULT_COMICS_DIR).strip())
        folder_name = _safe_folder_name(src_path.stem if src_path.is_file() else src_path.name)
        dest_dir = dest_root / (folder_name or "Imported Comics")
        dest_dir.mkdir(parents=True, exist_ok=True)

    imported: List[Path] = []
    extra_synced_cids: Dict[str, List[Path]] = {}

    same_title_ctxs = []
    if ctx:
        for sc in db_query("SELECT ComicID FROM comics WHERE lower(ComicName) = lower(?)", (ctx["title"],)):
            same_title_ctxs.append(_get_series_context(str(sc["ComicID"])))

    for zp in zip_packs:
        try:
            with zipfile.ZipFile(zp, "r") as zf:
                members = [m for m in zf.namelist() if not m.endswith("/")]
                nested_comics = [m for m in members if Path(m).suffix.lower() in COMIC_EXTS]
                image_pages = [m for m in members if Path(m).suffix.lower() in IMAGE_EXTS]
                if nested_comics:
                    matched_for_target = [m for m in nested_comics if _zip_member_matches_series_volume(m, ctx)] if ctx else nested_comics
                    chosen_members = matched_for_target if matched_for_target else nested_comics

                    for m in nested_comics:
                        out_name = _safe_folder_name(Path(m).name)
                        if not out_name:
                            continue
                        if m in chosen_members:
                            target = dest_dir / out_name
                            info = zf.getinfo(m)
                            if not (target.exists() and target.stat().st_size >= info.file_size):
                                tmp_t = target.with_name(target.name + ".importing")
                                with zf.open(m) as zsrc, open(tmp_t, "wb") as zout:
                                    shutil.copyfileobj(zsrc, zout)
                                os.replace(str(tmp_t), str(target))
                            imported.append(target)
                        else:
                            for alt_c in same_title_ctxs:
                                if alt_c["comicId"] != str(cid) and _zip_member_matches_series_volume(m, alt_c):
                                    alt_dir = _ensure_series_folder(alt_c["comicId"])
                                    if alt_dir:
                                        alt_t = alt_dir / out_name
                                        info = zf.getinfo(m)
                                        if not (alt_t.exists() and alt_t.stat().st_size >= info.file_size):
                                            tmp_t = alt_t.with_name(alt_t.name + ".importing")
                                            with zf.open(m) as zsrc, open(tmp_t, "wb") as zout:
                                                shutil.copyfileobj(zsrc, zout)
                                            os.replace(str(tmp_t), str(alt_t))
                                        extra_synced_cids.setdefault(alt_c["comicId"], []).append(alt_t)
                                    break
                    if move_files:
                        zp.unlink(missing_ok=True)
                elif image_pages:
                    target = dest_dir / (zp.stem + ".cbz")
                    if not (target.exists() and target.stat().st_size >= zp.stat().st_size):
                        _safe_copy_or_move(zp, target, move_files)
                    elif move_files:
                        zp.unlink(missing_ok=True)
                    imported.append(target)
        except Exception:
            pass

    target_issue_nums = set()
    sibling_series: List[tuple[str, Path, set]] = []
    if cid and ctx:
        for r in db_query("SELECT Issue_Number FROM issues WHERE ComicID = ?", (cid,)):
            s = str(r["Issue_Number"]).strip()
            if s.isdigit():
                target_issue_nums.add(int(s))
        cur_words = set(_normalize_words(ctx["title"]))
        if cur_words:
            for sc in db_query("SELECT ComicID, ComicName FROM comics WHERE ComicID != ?", (cid,)):
                scid = str(sc["ComicID"])
                s_words = set(_normalize_words(sc["ComicName"] or ""))
                if s_words and (s_words == cur_words or s_words.issubset(cur_words) or cur_words.issubset(s_words)):
                    alt_nums = {
                        int(str(ir["Issue_Number"]).strip())
                        for ir in db_query("SELECT Issue_Number FROM issues WHERE ComicID = ?", (scid,))
                        if str(ir["Issue_Number"]).strip().isdigit()
                    }
                    alt_dir = _ensure_series_folder(scid) if alt_nums else None
                    if alt_dir and alt_nums:
                        sibling_series.append((scid, alt_dir, alt_nums))

    for cf in comic_files:
        chosen_cid = cid
        chosen_dir = dest_dir
        if target_issue_nums and sibling_series and not re.search(r"\b(annual|tpb|omnibus|compendium)\b", cf.name, re.I):
            fn_clean = re.sub(r"\b(19|20)\d{2}\b", " ", cf.name)
            fn_clean = re.sub(r"\b(vol\.?|volume|v|book)\s*\d+\b", " ", fn_clean, flags=re.I)
            nm = re.search(r"(?:#|issue\s*|no\.?\s*|\s)0*(\d{1,4})(?:\s|\(|\[|\.|$)", fn_clean, re.I)
            if nm:
                f_num = int(nm.group(1))
                if f_num not in target_issue_nums:
                    for alt_cid, alt_dir, alt_nums in sibling_series:
                        if f_num in alt_nums:
                            chosen_cid = alt_cid
                            chosen_dir = alt_dir
                            break

        target = chosen_dir / cf.name
        try:
            if target.exists() and target.stat().st_size >= cf.stat().st_size:
                if move_files and cf.resolve() != target.resolve():
                    cf.unlink(missing_ok=True)
                if chosen_cid == cid:
                    imported.append(target)
                else:
                    extra_synced_cids.setdefault(chosen_cid, []).append(target)
                continue
            _safe_copy_or_move(cf, target, move_files)
            if chosen_cid == cid:
                imported.append(target)
            else:
                extra_synced_cids.setdefault(chosen_cid, []).append(target)
        except Exception:
            pass

    if cid and imported:
        _sync_imported_files_to_db(cid, imported, extra_hint_text=extra_hint_text, explicit_issue_ids=explicit_issue_ids)
    for alt_cid, alt_paths in extra_synced_cids.items():
        _sync_imported_files_to_db(alt_cid, alt_paths)

    return cid, imported, extra_synced_cids


async def import_comic_path_to_library(
    src_path: Path,
    comic_id: Optional[str] = None,
    move_files: bool = False,
    extra_hint_text: str = "",
    explicit_issue_ids: Optional[List[str]] = None,
) -> List[Path]:
    """Non-blocking wrapper: executes heavy file copy/zip/DB sync on a worker thread so Comicarr never freezes."""
    cid, imported, extra_synced_cids = await asyncio.to_thread(
        _import_comic_path_sync,
        src_path,
        comic_id,
        move_files,
        extra_hint_text,
        explicit_issue_ids,
    )
    # Notify Mylar3 engine lightly after batched DB sync (only if <= 50 files; for 500-file packs our batched DB sync already updated Mylar3's exact DB tables!)
    if cid and imported and len(imported) <= 50:
        try:
            await mylar_api("recheckFiles", id=cid)
            await asyncio.to_thread(_sync_imported_files_to_db, cid, imported, extra_hint_text, explicit_issue_ids)
        except Exception:
            pass
    for alt_cid, alt_paths in extra_synced_cids.items():
        if len(alt_paths) <= 50:
            try:
                await mylar_api("recheckFiles", id=alt_cid)
                await asyncio.to_thread(_sync_imported_files_to_db, alt_cid, alt_paths)
            except Exception:
                pass
    if imported or extra_synced_cids:
        await _notify_jellyfin_if_enabled()
    return imported


async def _import_torrent_bg(torrent_hash: str, src_path: Path, cid: Optional[str]) -> None:
    h = torrent_hash.lower()
    _importing_hashes.add(h)
    if cid:
        _importing_comic_ids.add(str(cid))
    try:
        imp = await import_comic_path_to_library(src_path, comic_id=cid, move_files=False)
        if imp or not src_path.exists():
            _imported_torrents.add(h)
            _save_imported_torrents()
            # Any remaining Snatched issues for this series that were NOT in the torrent return to Monitored
            if cid:
                _reset_snatched_for_comic(cid)
    except Exception:
        pass
    finally:
        _importing_hashes.discard(h)
        if cid:
            _importing_comic_ids.discard(str(cid))


async def _blocklist_dead_torrent_and_retry(torrent_hash: str, title: str, comic_id: Optional[str] = None, auto_retry: bool = True) -> Dict[str, Any]:
    h = (torrent_hash or "").strip().lower()
    if not comic_id and h:
        comic_id = _torrent_comic_map.get(h)
        if not comic_id:
            srows = db_query("SELECT ComicID FROM snatched WHERE lower(Hash) = ? LIMIT 1", (h,))
            if srows:
                comic_id = str(srows[0]["ComicID"])

    _add_to_blocklist(h, title, comic_id=comic_id, provider="qBittorrent", reason="Stalled / No Peers (0%)")
    _stalled_first_seen.pop(h, None)

    # Delete from qBittorrent
    try:
        client, host = await qb_client_session()
        try:
            await client.post(f"{host}/api/v2/torrents/delete", data={"hashes": h, "deleteFiles": "true"})
        finally:
            await client.aclose()
    except Exception:
        pass

    # Reset snatched issues linked to this series/hash back to Wanted (Monitored)
    if comic_id:
        _reset_snatched_for_comic(comic_id)
        if auto_retry:
            try:
                retry_res = await smart_search_series(comic_id)
                return {"success": True, "blocklisted": title, "retry": retry_res}
            except Exception as e:
                return {"success": True, "blocklisted": title, "retryError": str(e)}
    return {"success": True, "blocklisted": title}


async def scan_and_import_completed_downloads() -> int:
    """
    1. Copies completed qBittorrent 'mylar' torrents to the Comics library in a non-blocking worker thread (keeps seeding).
    2. Watchdog: auto-blocklists torrents stuck at 0% (metaDL/stalledDL with 0 peers) for >3 min & triggers fallback!
    3. Orphaned-Snatched Cleanup: if a torrent was deleted in Comicarr or qBittorrent, resets its Snatched issues back to Monitored!
    4. Moves any completed leftover comic files from mylar-ddl to the Comics library.
    """
    total_imported = 0
    cp = read_mylar_config()

    label = cp.get("qBittorrent", "qbittorrent_label", fallback="mylar").strip() or "mylar"
    stalled_to_kill: List[tuple[str, str, Optional[str]]] = []
    now_mono = time.monotonic()
    qb_reachable = False
    all_qb_hashes: set = set()
    active_mylar_hashes: set = set()

    try:
        client, host = await qb_client_session()
        try:
            r_all = await client.get(f"{host}/api/v2/torrents/info")
            if r_all.status_code == 200:
                qb_reachable = True
                for t in r_all.json():
                    h = (t.get("hash") or "").lower()
                    if not h:
                        continue
                    all_qb_hashes.add(h)
                    if (t.get("category") or "").strip().lower() != label.lower():
                        continue
                    active_mylar_hashes.add(h)
                    prog = float(t.get("progress") or 0)
                    state_low = (t.get("state") or "").lower()
                    dlspeed = int(t.get("dlspeed") or 0)
                    seeds = int(t.get("num_seeds") or 0)

                    # 1. Completed torrent -> spawn non-blocking worker-thread import to Comics library
                    if prog >= 0.999 and h not in _imported_torrents and h not in _importing_hashes:
                        _stalled_first_seen.pop(h, None)
                        cpath = t.get("content_path") or os.path.join(t.get("save_path", ""), t.get("name", ""))
                        if cpath and os.path.exists(cpath):
                            cid = _torrent_comic_map.get(h)
                            if not cid:
                                srows = db_query("SELECT ComicID FROM snatched WHERE lower(Hash) = ? LIMIT 1", (h,))
                                if srows:
                                    cid = str(srows[0]["ComicID"])
                            asyncio.create_task(_import_torrent_bg(h, Path(cpath), cid))
                            total_imported += 1
                    # 2. Dead / Stalled torrent watchdog (stuck at 0% with 0 real peers & 0 speed)
                    elif prog == 0.0 and dlspeed == 0 and seeds == 0 and state_low in ("metadl", "stalleddl"):
                        first = _stalled_first_seen.setdefault(h, now_mono)
                        if (now_mono - first) >= STALLED_TORRENT_TIMEOUT_SEC:
                            stalled_to_kill.append((h, t.get("name") or h, _torrent_comic_map.get(h)))
                    else:
                        _stalled_first_seen.pop(h, None)

                for stale_h in list(_stalled_first_seen.keys()):
                    if stale_h not in active_mylar_hashes:
                        _stalled_first_seen.pop(stale_h, None)
        finally:
            await client.aclose()
    except Exception:
        pass

    # 3. Orphaned-Snatched Cleanup: if qBittorrent is reachable and a series has Snatched issues with NO active torrent or DDL job, reset to Monitored!
    if qb_reachable:
        try:
            active_cids = set(_importing_comic_ids)
            for h in all_qb_hashes:
                if h in _torrent_comic_map:
                    active_cids.add(str(_torrent_comic_map[h]))
            if all_qb_hashes:
                q_m = ",".join("?" for _ in all_qb_hashes)
                for sr in db_query(f"SELECT DISTINCT ComicID FROM snatched WHERE lower(Hash) IN ({q_m})", tuple(all_qb_hashes)):
                    if sr.get("ComicID"):
                        active_cids.add(str(sr["ComicID"]))
            for job in _active_ddl_jobs.values():
                if job.get("comicId"):
                    active_cids.add(str(job["comicId"]))

            snatched_cids = db_query("SELECT DISTINCT ComicID FROM issues WHERE lower(COALESCE(Status,'')) = 'snatched'")
            for row in snatched_cids:
                scid = str(row["ComicID"])
                if scid in active_cids:
                    continue
                if (now_mono - _last_snatched_ts.get(scid, 0.0)) < 45.0:
                    continue
                _reset_snatched_for_comic(scid)
        except Exception:
            pass

    for h, title, cid in stalled_to_kill:
        try:
            await _blocklist_dead_torrent_and_retry(h, title, comic_id=cid, auto_retry=True)
        except Exception:
            pass

    # 3. Completed leftover files in mylar-ddl (never touch .part files!)
    ddl_dir = Path(cp.get("DDL", "ddl_location", fallback=DEFAULT_DDL_DIR).strip())
    if ddl_dir.is_dir() and not _active_ddl_jobs:
        now = time.time()
        for f in list(ddl_dir.iterdir()):
            if f.is_file() and (f.suffix.lower() in COMIC_EXTS or f.suffix.lower() == ".zip"):
                try:
                    if (now - f.stat().st_mtime) > 5 and f.stat().st_size > 10000:
                        imp = await import_comic_path_to_library(f, comic_id=None, move_files=True)
                        total_imported += len(imp)
                except Exception:
                    pass

    return total_imported


async def _background_import_loop():
    while True:
        try:
            await scan_and_import_completed_downloads()
        except Exception:
            pass
        await asyncio.sleep(15)


@app.on_event("startup")
async def _start_background_tasks():
    global _importer_task
    if _importer_task is None or _importer_task.done():
        _importer_task = asyncio.create_task(_background_import_loop())


# ---------------------------------------------------------------------------
# Helpers: Config, DB, Mylar3 Engine, qBittorrent, Prowlarr, Jellyfin
# ---------------------------------------------------------------------------

def read_mylar_config() -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    if CONFIG_INI.exists():
        cp.read(CONFIG_INI, encoding="utf-8")
    return cp


def write_mylar_config(cp: configparser.ConfigParser) -> None:
    with open(CONFIG_INI, "w", encoding="utf-8") as f:
        cp.write(f)


def get_mylar_apikey() -> str:
    cp = read_mylar_config()
    return cp.get("API", "api_key", fallback="").strip()


def read_extra_config() -> Dict[str, Any]:
    defaults = {
        "jellyfin_enabled": False,
        "jellyfin_url": "http://localhost:8096",
        "jellyfin_apikey": "",
        "jellyfin_notify_on_import": True,
        "root_folders": [DEFAULT_COMICS_DIR],
        "default_monitor": "all",
        "default_search_on_add": True,
        "default_language": "english",
    }
    if EXTRA_CFG.exists():
        try:
            data = json.loads(EXTRA_CFG.read_text(encoding="utf-8"))
            defaults.update(data)
        except Exception:
            pass
    return defaults


def write_extra_config(data: Dict[str, Any]) -> None:
    EXTRA_CFG.write_text(json.dumps(data, indent=2), encoding="utf-8")


def db_execute(sql: str, params: tuple = ()) -> int:
    if not MYLAR_DB.exists():
        return 0
    con = sqlite3.connect(str(MYLAR_DB), timeout=15)
    try:
        cur = con.execute(sql, params)
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def db_query(sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    if not MYLAR_DB.exists():
        return []
    con = sqlite3.connect(f"file:{MYLAR_DB}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []
    finally:
        con.close()


async def mylar_api(cmd: str, **params: Any) -> Any:
    apikey = get_mylar_apikey()
    q = {"apikey": apikey, "cmd": cmd}
    for k, v in params.items():
        if v is not None:
            q[k] = v
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(f"{MYLAR_ENGINE_URL}/api", params=q)
        r.raise_for_status()
        try:
            return r.json()
        except Exception:
            return {"raw": r.text}


def get_prowlarr_info() -> Dict[str, str]:
    if not PROWLARR_CFG.exists():
        return {}
    try:
        root = ET.parse(PROWLARR_CFG).getroot()
        port = (root.findtext("Port") or "9696").strip()
        key = (root.findtext("ApiKey") or "").strip()
        return {"url": f"http://localhost:{port}", "apikey": key}
    except Exception:
        return {}


async def qb_client_session() -> tuple[httpx.AsyncClient, str]:
    cp = read_mylar_config()
    host = cp.get("qBittorrent", "qbittorrent_host", fallback="http://localhost:8080").strip().rstrip("/")
    user = cp.get("qBittorrent", "qbittorrent_username", fallback="").strip()
    pwd = cp.get("qBittorrent", "qbittorrent_password", fallback="").strip()
    client = httpx.AsyncClient(timeout=12.0)
    r = await client.post(f"{host}/api/v2/auth/login", data={"username": user, "password": pwd})
    if r.status_code != 204 and r.text.strip() != "Ok.":
        await client.aclose()
        raise RuntimeError(f"qBittorrent auth failed: HTTP {r.status_code} {r.text}")
    return client, host


def folder_size_bytes(path_str: Optional[str]) -> int:
    if not path_str or not os.path.isdir(path_str):
        return 0
    total = 0
    try:
        for root, _, files in os.walk(path_str):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except Exception:
        pass
    return total


def format_cover_proxy(comic_id: str, raw_url: Optional[str]) -> str:
    if comic_id:
        return f"/api/v1/cover/{urllib.parse.quote(str(comic_id))}"
    return raw_url or ""


# ---------------------------------------------------------------------------
# Transparent Mylar3 /api proxy (preserves Prowlarr Mylar3 integration!)
# ---------------------------------------------------------------------------

@app.api_route("/api", methods=["GET", "POST"])
async def proxy_mylar_api(request: Request):
    params = dict(request.query_params)
    body = await request.body()
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.request(
            request.method,
            f"{MYLAR_ENGINE_URL}/api",
            params=params,
            content=body if body else None,
            headers={k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length")},
        )
    return Response(
        content=r.content,
        status_code=r.status_code,
        media_type=r.headers.get("content-type", "application/json"),
    )


# ---------------------------------------------------------------------------
# Cover Art Proxy & Cache
# ---------------------------------------------------------------------------

@app.get("/api/v1/cover/{comic_id}")
async def get_cover(comic_id: str, url: Optional[str] = None):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", comic_id)
    cached = COVER_CACHE_DIR / f"{safe_id}.jpg"

    # 1. Check Mylar3's own cache directory first
    for candidate in [
        CACHE_DIR / f"{comic_id}.jpg",
        CACHE_DIR / f"{comic_id}.png",
        cached,
    ]:
        if candidate.exists() and candidate.stat().st_size > 500:
            media = "image/png" if candidate.suffix.lower() == ".png" else "image/jpeg"
            return FileResponse(candidate, media_type=media)

    # 2. Check DB for ComicImage / ComicImageURL
    img_url = url
    if not img_url:
        rows = db_query("SELECT ComicImage, ComicImageURL, ComicLocation FROM comics WHERE ComicID = ?", (comic_id,))
        if rows:
            row = rows[0]
            # Local cover.jpg in series folder
            loc = row.get("ComicLocation")
            if loc:
                local_cov = Path(loc) / "cover.jpg"
                if local_cov.exists() and local_cov.stat().st_size > 500:
                    return FileResponse(local_cov, media_type="image/jpeg")
            if row.get("ComicImage") and os.path.isfile(row["ComicImage"]):
                return FileResponse(row["ComicImage"], media_type="image/jpeg")
            img_url = row.get("ComicImageURL")

    if img_url and img_url.startswith("http"):
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                r = await client.get(img_url, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and len(r.content) > 500:
                    cached.write_bytes(r.content)
                    return Response(content=r.content, media_type=r.headers.get("content-type", "image/jpeg"))
        except Exception:
            pass

    # Fallback SVG placeholder
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="450" viewBox="0 0 300 450">'
        '<rect width="300" height="450" fill="#2a2a2a"/>'
        '<rect x="18" y="18" width="264" height="414" rx="6" fill="none" stroke="#444" stroke-width="2"/>'
        '<text x="150" y="215" fill="#777" font-family="Segoe UI,sans-serif" font-size="24" text-anchor="middle">COMIC</text>'
        '<text x="150" y="248" fill="#555" font-family="Segoe UI,sans-serif" font-size="14" text-anchor="middle">No Cover Available</text>'
        "</svg>"
    )
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/api/v1/image-proxy")
async def image_proxy(url: str):
    if not url.startswith("http"):
        raise HTTPException(400, "Invalid URL")
    h = hashlib.md5(url.encode("utf-8")).hexdigest()
    cached = COVER_CACHE_DIR / f"url_{h}.img"
    if cached.exists() and cached.stat().st_size > 200:
        return FileResponse(cached, media_type="image/jpeg")
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            r = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and len(r.content) > 200:
                cached.write_bytes(r.content)
                return Response(content=r.content, media_type=r.headers.get("content-type", "image/jpeg"))
    except Exception:
        pass
    raise HTTPException(404, "Image not found")


# ---------------------------------------------------------------------------
# Series (Comics Library) Endpoints
# ---------------------------------------------------------------------------

def enrich_series_row(row: Dict[str, Any], issue_stats: Dict[str, Dict[str, int]]) -> Dict[str, Any]:
    cid = str(row.get("ComicID", ""))
    st = issue_stats.get(cid, {})
    total = st.get("total") or int(row.get("Total") or 0)
    downloaded = st.get("downloaded") or int(row.get("Have") or 0)
    wanted = st.get("wanted", 0)
    snatched = st.get("snatched", 0)
    status = row.get("Status") or "Active"
    monitored = status.lower() not in ("paused", "ended-paused")
    published = row.get("ComicPublished") or ""
    continuing = "present" in published.lower() or status.lower() == "active"
    loc = row.get("ComicLocation") or ""
    disk_files = _list_series_files(loc)
    disk_size = sum(f["size"] for f in disk_files)
    return {
        "id": cid,
        "title": row.get("ComicName") or "Unknown",
        "sortTitle": row.get("ComicSortName") or row.get("ComicName") or "",
        "year": row.get("ComicYear") or "",
        "publisher": row.get("ComicPublisher") or "Unknown",
        "imprint": row.get("PublisherImprint") or "",
        "status": status,
        "monitored": monitored,
        "continuing": continuing,
        "published": published,
        "bookType": row.get("Type") or "Print",
        "path": loc,
        "dateAdded": row.get("DateAdded") or "",
        "lastUpdated": row.get("LastUpdated") or "",
        "latestIssue": row.get("LatestIssue") or "",
        "latestDate": row.get("LatestDate") or "",
        "description": row.get("Description") or "",
        "detailUrl": row.get("DetailURL") or "",
        "coverUrl": format_cover_proxy(cid, row.get("ComicImageURL")),
        "have": downloaded,
        "total": total,
        "wanted": wanted,
        "snatched": snatched,
        "filesCount": len(disk_files),
        "sizeOnDisk": disk_size if disk_files else int(st.get("size_bytes") or 0),
        "importing": bool(status.lower() == "loading" or cid in _pending_add_jobs),
        "pendingMessage": _pending_add_jobs.get(cid, {}).get("phase", ""),
    }


def _reapply_saved_map_if_needed(comic_id: str, loc: Optional[str]) -> None:
    """Protect .comicarr_map.json TPB/DDL issue mappings from being wiped by Mylar3 refreshComic/recheckFiles."""
    if not loc or not os.path.isdir(loc):
        return
    series_dir = Path(loc)
    saved_map = _read_series_file_map(series_dir)
    if not saved_map:
        return
    changed = False
    for fname, nums in saved_map.items():
        fp = series_dir / fname
        if not fp.is_file() or not nums:
            continue
        fsize = str(fp.stat().st_size)
        num_strs = [str(n) for n in nums]
        q_marks = ",".join("?" for _ in num_strs)
        # Only update rows that Mylar3 reverted back to non-Downloaded
        updated = db_execute(
            f"UPDATE issues SET Status = 'Downloaded', Location = ?, ComicSize = ? WHERE ComicID = ? AND Issue_Number IN ({q_marks}) AND lower(COALESCE(Status,'')) NOT IN ('downloaded','archived')",
            tuple([fname, fsize, comic_id] + num_strs),
        )
        if updated > 0:
            changed = True
    if changed:
        have_rows = db_query(
            "SELECT COUNT(*) as c FROM issues WHERE ComicID = ? AND lower(Status) IN ('downloaded','archived')",
            (comic_id,),
        )
        if have_rows:
            db_execute("UPDATE comics SET Have = ? WHERE ComicID = ?", (int(have_rows[0]["c"]), comic_id))


@app.get("/api/v1/series")
async def list_series():
    rows = db_query("SELECT * FROM comics ORDER BY ComicSortName COLLATE NOCASE ASC")
    for r in rows:
        _reapply_saved_map_if_needed(str(r["ComicID"]), r.get("ComicLocation"))
    # Aggregate issue stats in one fast query
    stat_rows = db_query(
        """
        SELECT ComicID,
               COUNT(*) as total,
               SUM(CASE WHEN lower(Status) IN ('downloaded','archived') THEN 1 ELSE 0 END) as downloaded,
               SUM(CASE WHEN lower(Status) = 'wanted' THEN 1 ELSE 0 END) as wanted,
               SUM(CASE WHEN lower(Status) = 'snatched' THEN 1 ELSE 0 END) as snatched,
               SUM(COALESCE(CAST(ComicSize AS INTEGER), 0)) as size_bytes
        FROM issues
        GROUP BY ComicID
        """
    )
    stats_map = {str(r["ComicID"]): r for r in stat_rows}
    return [enrich_series_row(r, stats_map) for r in rows]


@app.get("/api/v1/series/{comic_id}")
async def get_series_detail(comic_id: str):
    rows = db_query("SELECT * FROM comics WHERE ComicID = ?", (comic_id,))
    if not rows:
        raise HTTPException(404, "Comic series not found")
    _reapply_saved_map_if_needed(comic_id, rows[0].get("ComicLocation"))
    issues = db_query(
        """
        SELECT * FROM issues
        WHERE ComicID = ?
        ORDER BY CAST(Int_IssueNumber AS REAL) DESC, Issue_Number DESC
        """,
        (comic_id,),
    )
    annuals = db_query(
        "SELECT * FROM annuals WHERE ComicID = ? ORDER BY CAST(Int_IssueNumber AS REAL) DESC",
        (comic_id,),
    )

    total = len(issues)
    downloaded = sum(1 for i in issues if (i.get("Status") or "").lower() in ("downloaded", "archived"))
    wanted = sum(1 for i in issues if (i.get("Status") or "").lower() == "wanted")
    snatched = sum(1 for i in issues if (i.get("Status") or "").lower() == "snatched")
    # Avoid double-counting TPB file size across multiple mapped issues
    unique_locs = {}
    for i in issues:
        loc_key = i.get("Location") or str(i.get("IssueID"))
        if loc_key not in unique_locs:
            unique_locs[loc_key] = int(i.get("ComicSize") or 0)
    size_bytes = sum(unique_locs.values())

    series = enrich_series_row(
        rows[0],
        {
            comic_id: {
                "total": total,
                "downloaded": downloaded,
                "wanted": wanted,
                "snatched": snatched,
                "size_bytes": size_bytes,
            }
        },
    )

    def fmt_issue(i: Dict[str, Any], is_annual: bool = False) -> Dict[str, Any]:
        loc = i.get("Location") or ""
        ext = Path(loc).suffix.lstrip(".").upper() if loc else ""
        return {
            "id": str(i.get("IssueID", "")),
            "comicId": comic_id,
            "comicName": i.get("ComicName") or series["title"],
            "issueNumber": str(i.get("Issue_Number") or ""),
            "title": i.get("IssueName") or f"Issue #{i.get('Issue_Number')}",
            "releaseDate": i.get("ReleaseDate") or i.get("IssueDate") or "",
            "digitalDate": i.get("DigitalDate") or "",
            "status": i.get("Status") or "Skipped",
            "monitored": (i.get("Status") or "").lower() in ("wanted", "snatched", "downloaded"),
            "location": loc,
            "format": ext,
            "size": int(i.get("ComicSize") or 0),
            "isAnnual": is_annual,
        }

    series["issues"] = [fmt_issue(i, False) for i in issues]
    series["annuals"] = [fmt_issue(a, True) for a in annuals]
    series["filesOnDisk"] = _list_series_files(series.get("path"))
    return series


# ---------------------------------------------------------------------------
# Title + Year Splitting & Language Detection
# ---------------------------------------------------------------------------

FOREIGN_PUBLISHER_LANG = {
    # Japanese
    "shueisha": "japanese", "kodansha": "japanese", "shogakukan": "japanese", "kadokawa": "japanese",
    "hakusensha": "japanese", "akita shoten": "japanese", "square enix": "japanese", "ascii media works": "japanese",
    "ichijinsha": "japanese", "futabasha": "japanese", "enterbrain": "japanese", "gentosha": "japanese",
    "houbunsha": "japanese", "media factory": "japanese", "shinchosha": "japanese", "takeshobo": "japanese",
    "shonengahosha": "japanese", "nihon bungeisha": "japanese", "coamix": "japanese", "tokuma shoten": "japanese",
    "mag garden": "japanese", "libre": "japanese", "ohzora": "japanese", "fujimi shobo": "japanese",
    # French
    "urban comics": "french", "panini france": "french", "panini comics france": "french", "glénat": "french",
    "glenat": "french", "dargaud": "french", "dupuis": "french", "casterman": "french", "delcourt": "french",
    "soleil": "french", "le lombard": "french", "kana": "french", "pika": "french", "ki-oon": "french",
    "kurokawa": "french", "semic france": "french", "futuropolis": "french", "ankama": "french",
    "bamboo": "french", "fluide glacial": "french", "éditions lug": "french", "editions lug": "french",
    "hachette collections": "french", "vents d'ouest": "french", "akata": "french",
    # Spanish
    "ecc ediciones": "spanish", "panini españa": "spanish", "panini comics españa": "spanish",
    "norma editorial": "spanish", "planeta deagostini": "spanish", "planeta cómic": "spanish",
    "planeta comic": "spanish", "editorial televisa": "spanish", "editorial vid": "spanish",
    "editorial novaro": "spanish", "epucol": "spanish", "editorial perfil": "spanish",
    "ediciones zinco": "spanish", "comics forum": "spanish", "editorial forum": "spanish",
    "salvat": "spanish", "ovni press": "spanish", "editorial ivrea": "spanish", "kamite": "spanish",
    "smash": "spanish", "bruguera": "spanish", "vértice": "spanish", "ediciones b": "spanish",
    # German
    "panini deutschland": "german", "panini comics deutschland": "german", "panini verlag": "german",
    "panini verlags": "german", "carlsen": "german", "egmont": "german", "ehapa": "german",
    "splitter": "german", "cross cult": "german", "dino comics": "german", "condor": "german",
    "bastei": "german", "bastei verlag": "german", "tokyopop germany": "german", "kazé deutschland": "german",
    # Italian
    "panini comics italia": "italian", "panini italia": "italian", "glenat italia": "italian",
    "glénat italia": "italian", "sergio bonelli": "italian", "star comics": "italian",
    "rw lion": "italian", "magic press": "italian", "bao publishing": "italian",
    "j-pop": "italian", "play press": "italian", "editoriale corno": "italian", "mondadori": "italian",
    # Portuguese
    "panini brasil": "portuguese", "panini comics brasil": "portuguese", "editora abril": "portuguese",
    "editora mythos": "portuguese", "mythos editora": "portuguese", "editora jbc": "portuguese",
    "newpop": "portuguese", "pipoca & nanquim": "portuguese", "ebal": "portuguese", "rge": "portuguese",
    # Russian
    "bubble comics": "russian", "xl media": "russian", "азбука": "russian", "комильфо": "russian",
    # Korean / Chinese
    "daiwon": "korean", "haksan": "korean", "seoul cultural": "korean",
    "tong li": "chinese", "jade dynasty": "chinese", "jonesky": "chinese",
}

ENGLISH_PUBLISHERS = {
    "marvel", "dc comics", "image", "dark horse comics", "idw publishing", "boom! studios", "dynamite entertainment",
    "valiant", "vertigo", "wildstorm", "archie comics", "oni press", "titan comics", "viz media", "yen press",
    "seven seas entertainment", "kodansha comics", "kodansha usa", "vertical", "avatar press", "aftershock comics",
    "vault comics", "awa studios", "mad cave studios", "ghost machine", "2000 ad", "rebellion", "fantagraphics",
    "drawn & quarterly", "first second", "scholastic", "top cow", "skybound", "icon", "max", "dc black label",
    "milestone", "crossgen", "malibu", "acclaim", "zenescope entertainment", "aspen ml", "humanoids", "europe comics",
    "tokyopop", "dark horse manga", "denpa", "j-novel club", "sublime", "square enix manga", "titan books",
    "panini uk", "panini comics uk", "marvel uk", "fleetway", "ipc",
    "harvey comics", "charlton", "gold key", "dell", "fawcett", "ec comics", "atlas", "timely",
}

LANG_TAG_PATTERNS = [
    ("french", re.compile(r"(?:[\[\(\s\-](?:fr|fre|french|français|francais|vf|vff)[\]\)\s\-]|(?:^|\s)tome\s*\d+\b|\bintégrale\b|\bédition\s+française\b|language\s*:\s*french)", re.I)),
    ("spanish", re.compile(r"(?:[\[\(\s\-](?:es|esp|spa|spanish|español|espanol|castellano|latino)[\]\)\s\-]|\bedición\b|\btraducido\b|\bcómic\b|language\s*:\s*spanish)", re.I)),
    ("german", re.compile(r"(?:[\[\(\s\-](?:de|ger|german|deutsch)[\]\)\s\-]|\bsonderband\b|\bdeutsch(?:e|er|es)?\b|language\s*:\s*german)", re.I)),
    ("italian", re.compile(r"(?:[\[\(\s\-](?:it|ita|italian|italiano)[\]\)\s\-]|\bedizione\b|language\s*:\s*italian)", re.I)),
    ("portuguese", re.compile(r"(?:[\[\(\s\-](?:pt|pt-br|por|portuguese|português|portugues|brasileiro)[\]\)\s\-]|language\s*:\s*portuguese)", re.I)),
    ("russian", re.compile(r"(?:[\[\(\s\-](?:ru|rus|russian)[\]\)\s\-]|language\s*:\s*russian)", re.I)),
    ("japanese", re.compile(r"(?:[\[\(\s\-](?:jp|jpn|japanese|raw|raws)[\]\)\s\-]|language\s*:\s*japanese)", re.I)),
    ("korean", re.compile(r"(?:[\[\(\s\-](?:kr|kor|korean)[\]\)\s\-]|language\s*:\s*korean)", re.I)),
    ("chinese", re.compile(r"(?:[\[\(\s\-](?:cn|chn|zh|chinese)[\]\)\s\-]|language\s*:\s*chinese)", re.I)),
]


def _split_query_and_year(term: str) -> tuple[str, Optional[int]]:
    """
    Extract an explicit publication year from a user query like 'X-Men First Class 2007' or 'Batman (2016)',
    without stripping title-integral years like 'Spider-Man 2099' or '2000 AD' or standalone '1984'.
    """
    raw = (term or "").strip()
    if not raw:
        return "", None

    # 1. Parenthesized year anywhere: "Batman (2016)" or "(2006) X-Men First Class"
    m_paren = re.search(r"\(\s*(19[3-9]\d|20[0-3]\d)\s*\)", raw)
    if m_paren:
        yr = int(m_paren.group(1))
        rest = (raw[: m_paren.start()] + " " + raw[m_paren.end() :]).strip()
        rest = re.sub(r"\s+", " ", rest)
        if rest:
            return rest, yr

    # 2. Trailing 4-digit year: "X-Men First Class 2007" (1930-2030, so 2099 is preserved!)
    m_end = re.search(r"\s+(19[3-9]\d|20[0-3]\d)$", raw)
    if m_end:
        yr = int(m_end.group(1))
        rest = raw[: m_end.start()].strip()
        # Keep titles like "2001: A Space Odyssey" or "Batman 1989" only if meaningful rest exists
        if rest and not re.match(r"^(ad|bc)$", rest, re.I):
            return rest, yr

    # 3. Leading 4-digit year: "2007 X-Men First Class" (skip "2000 AD")
    m_start = re.match(r"^(19[3-9]\d|20[0-3]\d)\s+(.+)$", raw)
    if m_start:
        yr = int(m_start.group(1))
        rest = m_start.group(2).strip()
        if rest and not re.match(r"^(ad|bc)\b", rest, re.I):
            return rest, yr

    return raw, None


def _detect_comic_language(title: str, publisher: str = "", description: str = "") -> str:
    """Detect the language of a comic volume or release. Defaults to 'english' for unmarked Latin English items."""
    t = html.unescape(title or "")
    pub = html.unescape(publisher or "").strip().lower()
    desc = html.unescape(description or "")

    # 1. Explicit English publisher whitelist (except when title explicitly has a non-English script/tag)
    # First check non-Latin scripts in title
    if re.search(r"[\u3040-\u30ff]", t):
        return "japanese"
    if re.search(r"[\uac00-\ud7af]", t):
        return "korean"
    if re.search(r"[\u0400-\u04ff]", t):
        return "russian"
    if re.search(r"[\u4e00-\u9fff]", t):
        return "japanese" if pub in FOREIGN_PUBLISHER_LANG and FOREIGN_PUBLISHER_LANG[pub] == "japanese" else "chinese"

    # 2. Explicit "Language : English" or explicit foreign tags in title / description
    if re.search(r"language\s*:\s*english", t + " " + desc, re.I):
        return "english"
    padded_title = f" {t} "
    for lang, pat in LANG_TAG_PATTERNS:
        if pat.search(padded_title):
            return lang

    # 3. Publisher check (exact match, regional suffixes first, then foreign publisher substrings)
    if pub:
        if pub in ENGLISH_PUBLISHERS:
            return "english"
        if pub in FOREIGN_PUBLISHER_LANG:
            return FOREIGN_PUBLISHER_LANG[pub]
        # Regional/language-specific publisher words win over international parent brands (e.g. "Glenat Italia" -> italian, "Panini Verlag" -> german)
        if re.search(r"\b(italia|edizioni|editoriale)\b", pub):
            return "italian"
        if re.search(r"\b(verlag|verlags|deutschland|germany|gmbh)\b", pub):
            return "german"
        if re.search(r"\b(españa|espana|spain|ediciones|editorial|mexico|méxico|argentina|colombia)\b", pub):
            return "spanish"
        if re.search(r"\b(brasil|brazil|editora|portugal)\b", pub):
            return "portuguese"
        if re.search(r"\b(france|éditions|française)\b|^editions\b", pub):
            return "french"
        if re.search(r"\b(polska|poland)\b", pub):
            return "polish"
        if re.search(r"\b(türkiye|turkiye|turkey)\b", pub):
            return "turkish"
        if re.search(r"\b(nederland|dutch)\b", pub):
            return "dutch"
        for fk, flang in FOREIGN_PUBLISHER_LANG.items():
            if fk in pub:
                # Careful: "Kodansha Comics" / "Kodansha USA" are English!
                if fk == "kodansha" and any(e in pub for e in ("comics", "usa")):
                    return "english"
                if fk == "square enix" and "manga" in pub:
                    return "english"
                return flang

    # 4. Description language hints (e.g. Spanish/French/German/Italian ComicVine blurbs)
    if desc:
        if re.search(r"[\u3040-\u30ff]", desc):
            return "japanese"
        if re.search(r"[\u0400-\u04ff]", desc):
            return "russian"
        if re.search(r"[\uac00-\ud7af]", desc):
            return "korean"
        if re.search(r"\b(edición\s+española|publicado\s+por|en\s+español|tomo\s+recopilatorio)\b", desc, re.I):
            return "spanish"
        if re.search(r"\b(publié\s+par|édition\s+française|en\s+français|tome\s+\d+)\b", desc, re.I):
            return "french"
        if re.search(r"\b(deutsche\s+ausgabe|erschienen\s+bei|auf\s+deutsch)\b", desc, re.I):
            return "german"
        if re.search(r"\b(edizione\s+italiana|pubblicato\s+da|in\s+italiano)\b", desc, re.I):
            return "italian"
        if re.search(r"\b(publicado\s+pela|edição\s+brasileira|em\s+português)\b", desc, re.I):
            return "portuguese"

    return "english"


def _matches_language_filter(detected_lang: str, wanted_lang: str) -> bool:
    wl = (wanted_lang or "english").strip().lower()
    if wl in ("all", "any", ""):
        return True
    return detected_lang.lower() == wl


# ---------------------------------------------------------------------------
# Lookup & Add Comic (Sonarr-style!)
# ---------------------------------------------------------------------------

@app.get("/api/v1/lookup")
async def lookup_comics(
    term: str = Query(..., min_length=1),
    language: str = Query(default="english"),
):
    """
    Search ComicVine for comic volumes with:
      1. Smart title + year extraction ('X-Men First Class 2007' -> puts 2007 exact match #1!)
      2. Dual ComicVine query (/search + /volumes/?filter=name:...) so exact year editions are NEVER missed
      3. Language filtering (defaults to English)
    """
    existing_ids = {str(r["ComicID"]) for r in db_query("SELECT ComicID FROM comics")}
    cp = read_mylar_config()
    cv_key = cp.get("CV", "comicvine_api", fallback="").strip()
    search_title, target_year = _split_query_and_year(term)
    results: List[Dict[str, Any]] = []
    seen_ids = set()

    def _add_cv_item(item: Dict[str, Any]):
        cid = str(item.get("id", ""))
        if not cid or cid in seen_ids:
            return
        seen_ids.add(cid)
        title = item.get("name") or ""
        pub = (item.get("publisher") or {}).get("name") or "Unknown"
        deck = item.get("deck") or ""
        if not deck and item.get("description"):
            deck = BeautifulSoup(item["description"], "html.parser").get_text(" ", strip=True)[:320]
        lang = _detect_comic_language(title, pub, deck)
        img = (item.get("image") or {}).get("medium_url") or (item.get("image") or {}).get("small_url") or ""
        results.append(
            {
                "id": cid,
                "title": title,
                "year": str(item.get("start_year") or ""),
                "publisher": pub,
                "issues": int(item.get("count_of_issues") or 0),
                "description": deck,
                "url": item.get("site_detail_url") or "",
                "coverUrl": f"/api/v1/image-proxy?url={urllib.parse.quote(img, safe='')}" if img else "",
                "language": lang,
                "inLibrary": cid in existing_ids,
            }
        )

    if cv_key and cv_key.lower() != "none":
        cv_headers = {"User-Agent": "Comicarr/1.0 (Mylar3)"}
        fields = "id,name,start_year,publisher,count_of_issues,image,deck,description,site_detail_url"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                tasks = [
                    client.get(
                        "https://comicvine.gamespot.com/api/search/",
                        params={
                            "api_key": cv_key,
                            "format": "json",
                            "resources": "volume",
                            "query": search_title,
                            "limit": 40,
                            "field_list": fields,
                        },
                        headers=cv_headers,
                    ),
                    # Exact volume name filter guarantees every year/run of that title (e.g. 2006, 2007, 2016) is returned!
                    client.get(
                        "https://comicvine.gamespot.com/api/volumes/",
                        params={
                            "api_key": cv_key,
                            "format": "json",
                            "filter": f"name:{search_title}",
                            "limit": 100,
                            "field_list": fields,
                        },
                        headers=cv_headers,
                    ),
                ]
                if target_year is not None:
                    # Also search with year included so modern runs of mega-franchises (e.g. "Batman 2011", "Batman 2025") are always fetched
                    tasks.append(
                        client.get(
                            "https://comicvine.gamespot.com/api/search/",
                            params={
                                "api_key": cv_key,
                                "format": "json",
                                "resources": "volume",
                                "query": f"{search_title} {target_year}",
                                "limit": 25,
                                "field_list": fields,
                            },
                            headers=cv_headers,
                        )
                    )
                    if target_year >= 2000:
                        tasks.append(
                            client.get(
                                "https://comicvine.gamespot.com/api/volumes/",
                                params={
                                    "api_key": cv_key,
                                    "format": "json",
                                    "filter": f"name:{search_title}",
                                    "sort": "start_year:desc",
                                    "limit": 100,
                                    "field_list": fields,
                                },
                                headers=cv_headers,
                            )
                        )
                resps = await asyncio.gather(*tasks, return_exceptions=True)
                for resp in resps:
                    if isinstance(resp, httpx.Response) and resp.status_code == 200:
                        for item in resp.json().get("results", []):
                            _add_cv_item(item)
        except Exception:
            pass

    if not results:
        raw = await mylar_api("findComic", name=search_title)
        if isinstance(raw, list):
            for item in raw[:40]:
                cid = str(item.get("comicid", ""))
                if not cid or cid in seen_ids:
                    continue
                seen_ids.add(cid)
                title = item.get("name") or ""
                pub = item.get("publisher") or "Unknown"
                deck = item.get("deck") or ""
                img = item.get("comicimage") or item.get("comicthumb") or ""
                results.append(
                    {
                        "id": cid,
                        "title": title,
                        "year": str(item.get("comicyear") or ""),
                        "publisher": pub,
                        "issues": int(item.get("issues") or 0),
                        "description": deck,
                        "url": item.get("url") or "",
                        "coverUrl": f"/api/v1/image-proxy?url={urllib.parse.quote(img, safe='')}" if img else "",
                        "language": _detect_comic_language(title, pub, deck),
                        "inLibrary": cid in existing_ids,
                    }
                )

    # Apply language filter
    filtered = [r for r in results if _matches_language_filter(r["language"], language)]

    # Smart Year-First + Exact-Title Ranking!
    req_key = _canonical_series_key(search_title)
    req_compact = req_key.replace(" ", "")

    def _lookup_rank(r: Dict[str, Any]) -> tuple:
        r_key = _canonical_series_key(r["title"])
        r_compact = r_key.replace(" ", "")
        exact_title = (r_key == req_key or r_compact == req_compact)
        starts_title = r_key.startswith(req_key + " ") or r_compact.startswith(req_compact)
        has_all_words = all(w in r_key for w in _normalize_words(search_title))
        yr_str = str(r.get("year") or "").strip()
        r_yr = int(yr_str) if yr_str.isdigit() else None
        exact_year = (target_year is not None and r_yr == target_year)
        yr_dist = abs(r_yr - target_year) if (target_year is not None and r_yr is not None) else 999
        is_major_pub = (r.get("publisher") or "").strip().lower() in ENGLISH_PUBLISHERS
        issues_cnt = int(r.get("issues") or 0)

        if target_year is not None:
            # When user typed a year (e.g. "X-Men First Class 2007"), put Exact Title + Exact Year ALWAYS #1!
            tier = (
                0 if (exact_title and exact_year) else
                1 if (starts_title and exact_year) else
                2 if (has_all_words and exact_year) else
                3 if exact_title else
                4 if exact_year else
                5 if starts_title else
                6
            )
            return (tier, yr_dist, 0 if is_major_pub else 1, -issues_cnt)
        else:
            tier = 0 if exact_title else (1 if starts_title else (2 if has_all_words else 3))
            return (tier, 0 if is_major_pub else 1, -issues_cnt)

    filtered.sort(key=_lookup_rank)
    return filtered[:40]


class AddSeriesRequest(BaseModel):
    comicId: str
    monitor: str = "all"  # all | future | first | latest | none
    monitorAll: Optional[bool] = None
    bookType: str = "Print"  # Print | TPB | GN | One-Shot | HC
    searchOnAdd: bool = True
    rootFolder: Optional[str] = None


_pending_add_jobs: Dict[str, Dict[str, Any]] = {}


def _db_update_issue_ids_status(issue_ids: List[str], status: str, exclude_done: bool = True) -> int:
    """Chunked SQLite status update so 500-1500+ issue runs never hit SQLite variable limits."""
    total_updated = 0
    if not issue_ids:
        return 0
    extra = " AND lower(COALESCE(Status, '')) NOT IN ('downloaded', 'archived', 'snatched')" if exclude_done else ""
    for i in range(0, len(issue_ids), 400):
        chunk = issue_ids[i : i + 400]
        q_marks = ",".join("?" for _ in chunk)
        total_updated += db_execute(
            f"UPDATE issues SET Status = ? WHERE IssueID IN ({q_marks}){extra}",
            tuple([status] + chunk),
        )
    return total_updated


async def _wait_for_series_import(comic_id: str, max_seconds: float = 12.0) -> bool:
    """
    Wait until Mylar3's background addComictoDB + updateissuedata finishes populating a series.
    Counts both issues + annuals against comics.Total and waits for Status != 'Loading'.
    """
    deadline = time.monotonic() + max_seconds
    prev_count = -1
    stable_ticks = 0
    while time.monotonic() < deadline:
        c_rows = db_query("SELECT ComicID, Status, Total, LastUpdated FROM comics WHERE ComicID = ?", (comic_id,))
        i_cnt_rows = db_query("SELECT COUNT(*) as c FROM issues WHERE ComicID = ?", (comic_id,))
        a_cnt_rows = db_query("SELECT COUNT(*) as c FROM annuals WHERE ComicID = ?", (comic_id,))
        cur_issues = int(i_cnt_rows[0]["c"]) if i_cnt_rows else 0
        cur_annuals = int(a_cnt_rows[0]["c"]) if a_cnt_rows else 0
        cur_total = cur_issues + cur_annuals

        if c_rows:
            expected_total = int(c_rows[0].get("Total") or 0)
            status_low = (c_rows[0].get("Status") or "").strip().lower()
            is_loading = status_low in ("", "loading")
            if not is_loading and cur_issues > 0:
                if expected_total > 0 and cur_total >= expected_total:
                    # Brief settle so Mylar3's trailing forceRescan doesn't race our status update
                    await asyncio.sleep(0.5)
                    return True
                if cur_total == prev_count:
                    stable_ticks += 1
                    if stable_ticks >= 3:
                        return True
                else:
                    stable_ticks = 0
            else:
                stable_ticks = 0
            prev_count = cur_total
        await asyncio.sleep(0.5)
    return False


async def _apply_series_monitor_mode(comic_id: str, monitor_mode: str, book_type: str = "Print") -> tuple[int, int]:
    """Ensure folder exists, apply book type, and atomically apply Sonarr-style monitor mode to all issues."""
    _ensure_series_folder(comic_id)

    if book_type and book_type != "Print":
        try:
            await mylar_api("changeBookType", id=comic_id, booktype=book_type)
        except Exception:
            pass

    issues = db_query(
        "SELECT IssueID, Issue_Number, Status, ReleaseDate, Int_IssueNumber FROM issues WHERE ComicID = ? ORDER BY CAST(Int_IssueNumber AS REAL) ASC",
        (comic_id,),
    )
    if not issues:
        return 0, 0

    wanted_ids: List[str] = []
    skipped_ids: List[str] = []
    today_str = datetime.date.today().isoformat()

    if monitor_mode == "all":
        db_execute(
            "UPDATE issues SET Status = 'Wanted' WHERE ComicID = ? AND lower(COALESCE(Status, '')) NOT IN ('downloaded', 'archived', 'snatched')",
            (comic_id,),
        )
        db_execute(
            "UPDATE annuals SET Status = 'Wanted' WHERE ComicID = ? AND lower(COALESCE(Status, '')) NOT IN ('downloaded', 'archived', 'snatched')",
            (comic_id,),
        )
        wanted_ids = [
            str(i["IssueID"])
            for i in issues
            if (i.get("Status") or "").lower() not in ("downloaded", "archived", "snatched")
        ]
    elif monitor_mode == "none":
        try:
            await mylar_api("pauseComic", id=comic_id)
        except Exception:
            pass
        db_execute(
            "UPDATE issues SET Status = 'Skipped' WHERE ComicID = ? AND lower(COALESCE(Status, '')) = 'wanted'",
            (comic_id,),
        )
        db_execute(
            "UPDATE annuals SET Status = 'Skipped' WHERE ComicID = ? AND lower(COALESCE(Status, '')) = 'wanted'",
            (comic_id,),
        )
    else:
        for idx, iss in enumerate(issues):
            iid = str(iss["IssueID"])
            st = (iss.get("Status") or "").lower()
            if st in ("downloaded", "archived", "snatched"):
                continue
            rel = (iss.get("ReleaseDate") or "")[:10]
            want = False
            if monitor_mode == "future":
                want = bool(rel and rel >= today_str)
            elif monitor_mode == "first":
                want = idx == 0
            elif monitor_mode == "latest":
                want = idx == len(issues) - 1

            if want:
                wanted_ids.append(iid)
            else:
                skipped_ids.append(iid)

        if wanted_ids:
            _db_update_issue_ids_status(wanted_ids, "Wanted", exclude_done=True)
        if skipped_ids:
            _db_update_issue_ids_status(skipped_ids, "Skipped", exclude_done=True)

    return len(issues), len(wanted_ids)


async def _finalize_added_series_bg(comic_id: str, monitor_mode: str, book_type: str, search_on_add: bool):
    """
    Guaranteed background post-add finalizer for large series (100-1000+ issues) whose ComicVine import
    takes longer than the initial 12s HTTP wait. Never drops Monitor All or Search on Add!
    """
    try:
        _pending_add_jobs[comic_id] = {
            "phase": "Importing all issues from ComicVine...",
            "monitorMode": monitor_mode,
            "searchOnAdd": search_on_add,
            "startedAt": time.time(),
        }
        finished = await _wait_for_series_import(comic_id, max_seconds=300.0)
        if not finished:
            # Even if still partially loading after 5 min, apply monitor mode to whatever issues exist
            pass

        _pending_add_jobs[comic_id]["phase"] = "Applying monitor settings..."
        total_found, monitored_cnt = await _apply_series_monitor_mode(comic_id, monitor_mode, book_type)

        # Guard against Mylar3's trailing rescan briefly flipping any issue back right after import
        await asyncio.sleep(1.5)
        if monitor_mode == "all":
            db_execute(
                "UPDATE issues SET Status = 'Wanted' WHERE ComicID = ? AND lower(COALESCE(Status, '')) NOT IN ('downloaded', 'archived', 'snatched')",
                (comic_id,),
            )

        if search_on_add and monitored_cnt > 0:
            _pending_add_jobs[comic_id]["phase"] = f"Searching for {monitored_cnt} monitored issues..."
            try:
                await smart_search_series(comic_id)
            except Exception:
                pass
    except Exception:
        pass
    finally:
        _pending_add_jobs.pop(comic_id, None)


@app.post("/api/v1/series")
async def add_series(req: AddSeriesRequest):
    if req.rootFolder:
        os.makedirs(req.rootFolder, exist_ok=True)

    monitor_mode = "all" if req.monitorAll is True else req.monitor

    res = await mylar_api("addComic", id=req.comicId)
    if isinstance(res, dict) and res.get("success") is False:
        raise HTTPException(400, res.get("error", {}).get("message", "Failed to add comic"))

    # Fast initial wait (up to 12s) so small/medium series complete immediately in one step
    finished = await _wait_for_series_import(req.comicId, max_seconds=12.0)

    if finished:
        issues_found, monitored_cnt = await _apply_series_monitor_mode(req.comicId, monitor_mode, req.bookType)
        return {
            "success": True,
            "comicId": req.comicId,
            "importing": False,
            "issuesFound": issues_found,
            "monitoredCount": monitored_cnt,
            "searchOnAdd": bool(req.searchOnAdd and monitored_cnt > 0),
        }

    # Large series (e.g. 140-500+ issues) is still importing from ComicVine in Mylar3:
    # Hand off to our guaranteed background finalizer so Monitor All & Search on Add NEVER get dropped!
    _pending_add_jobs[req.comicId] = {
        "phase": "Importing all issues from ComicVine...",
        "monitorMode": monitor_mode,
        "searchOnAdd": bool(req.searchOnAdd),
        "startedAt": time.time(),
    }
    asyncio.create_task(
        _finalize_added_series_bg(req.comicId, monitor_mode, req.bookType, bool(req.searchOnAdd))
    )
    return {
        "success": True,
        "comicId": req.comicId,
        "importing": True,
        "issuesFound": 0,
        "monitoredCount": 0,
        "searchOnAdd": False,
        "autoSearchQueued": bool(req.searchOnAdd and monitor_mode != "none"),
        "monitorMode": monitor_mode,
    }


VIDEO_JUNK_RE = re.compile(
    r"\b(2160p|1080p|720p|480p|bluray|bdrip|web-dl|webrip|hdrip|dvdrip|remux|x264|x265|h\.?264|h\.?265|hevc|av1|ddp5\.1|dts-hd|atmos|ac3|mp3|flac|audiobook|m4b|fitgirl|dodi|repack|codex|elamigos|ps4|ps5|xbox|nsp|xci|switch|pc\s*game|dlc|dlcs|apk|macos|linux)\b",
    re.I,
)
PACK_HINT_RE = re.compile(
    r"(\b(complete|collection|mega\s*pack|pack|omnibus|compendium|tpb|vol\.?\s*\d+|v\d+\s*\+\s*v\d+|finals|set|run|anthology|epic\s+collection)\b|\d{1,3}\s*[-–]\s*\d{1,3})",
    re.I,
)
COMIC_POSITIVE_RE = re.compile(
    r"\b(cbz|cbr|cb7|comic|comics|digital|tpb|omnibus|compendium|oneshot|one-shot|issue|issues|danke|empire|minutemen|zone-empire|getcomics|marvel|dc\s*comics|image\s*comics|dark\s*horse|idw|boom|valiant|vertigo|manga|epic\s*collection)\b",
    re.I,
)


RELEASE_SPLIT_RE = re.compile(
    r"""
    (?:\s*[\(\[\{]) |                                            # (2007), (Digital), [Comic], {Pack}
    (?:\s+(?:vol\.?|volume|v0*\d+|book|part|tpb|gn|hc|omnibus|compendium|epic\s+collection|complete(?:\s+(?:series|collection|run|set))?|deluxe(?:\s+edition)?|absolute(?:\s+edition)?|collector'?s?\s+edition|collected\s+edition|mega\s*pack|pack|anthology|issue|issues|no\.?|ch\.?|chapter)\b) |
    (?:\s+\#\s*\d+) |                                            # #001, #1-5
    (?:\s+\d{1,4}\s*[-–]\s*\d{1,4}\b) |                          # 001-016, 1-8
    (?:\s+0*\d{1,4}(?:\s|$|\.(?:cbz|cbr|cb7|pdf))) |             # trailing issue number like "Invincible 115" or "Saga 016"
    (?:\s+(?:19|20)\d{2}\b) |                                    # bare year like "Batman 2016"
    (?:\.(?:cbz|cbr|cb7|pdf|zip|rar)\b)                          # file extension
    """,
    re.I | re.X,
)


def _canonical_series_key(text: str) -> str:
    """Normalize a comic series title to a canonical comparison string (strips punctuation & leading 'the')."""
    t = html.unescape(text or "").lower()
    t = t.replace("&", " and ")
    t = re.sub(r"['’`]", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    t = re.sub(r"^the\s+", "", t).strip()
    return t


def _extract_release_series_title(release_title: str) -> str:
    """
    Extract ONLY the comic series name from a release title by stripping issue numbers,
    volume/edition/pack markers, parentheticals, years, and file extensions.
    Example:
      'X-Men - First Class Finals (2019) (Digital).cbz' -> 'x men first class finals'
      'X-Men - First Class Vol. 1 - Mutant Mayhem (TPB) (2008)' -> 'x men first class'
      'X-Men First Class Issue 11' -> 'x men first class'
      'Uncanny X-Men - First Class (001-008) (2009)' -> 'uncanny x men first class'
      'The Invincible Iron Man Omnibus Vol. 4 (2026)' -> 'invincible iron man'
      'Invincible 115 (2014) (Digital) cbr' -> 'invincible'
    """
    t = html.unescape(release_title or "").strip()
    # Replace underscores with spaces first (e.g. Giant-Size_X-Men_-_First_Class_001)
    t = t.replace("_", " ")
    # Remove file extension
    t = re.sub(r"\.(cbz|cbr|cb7|pdf|zip|rar)$", "", t, flags=re.I).strip()
    # Strip site/scanner prefixes like "www.UIndex.org - "
    t = re.sub(r"^(?:www\.)?[a-z0-9-]+\.[a-z]{2,5}\s*[-–|:]\s*", "", t, flags=re.I).strip()

    m = RELEASE_SPLIT_RE.search(t)
    head = t[: m.start()].strip() if m else t
    # Trim trailing separators (-, –, —, :, +)
    head = re.sub(r"[\s\-–—:+/|]+$", "", head).strip()
    return _canonical_series_key(head)


def _normalize_words(text: str) -> List[str]:
    clean = _canonical_series_key(text)
    stop = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "by", "at"}
    words = [w for w in clean.split() if len(w) >= 2 and w not in stop]
    return words or clean.split()


def _series_matches_title(series_title: str, release_title: str, allow_tpb_subtitle: bool = False, known_subtitles: Optional[List[str]] = None) -> bool:
    """
    STRICT Servarr-grade comic series matcher.
    Rejects spinoffs, different prefixes ('Uncanny', 'Giant-Size', 'Ultimate', 'Amazing'),
    and different suffixes ('Finals', 'Special', 'Beyond', 'Who Laughs', 'Iron Man', 'Red Sonja').
    """
    req_key = _canonical_series_key(series_title)
    if not req_key:
        return False

    rel_series = _extract_release_series_title(release_title)
    if not rel_series:
        return False

    # 1. Exact canonical match (also allow joined hyphen forms like 'spiderman' == 'spider man', 'xmen' == 'x men')
    if rel_series == req_key or rel_series.replace(" ", "") == req_key.replace(" ", ""):
        return True

    # 2. Optional: if release is explicitly a TPB/HC/GN with a dash/colon subtitle AFTER the exact series name,
    # e.g. "X-Men – First Class – Tomorrow's Brightest (TPB) (2007)", ONLY allow if:
    #   - allow_tpb_subtitle=True AND the release explicitly has (TPB)/(HC)/(GN) or known collected-edition subtitle
    #   - AND the extra tail is NOT a known spinoff/different-series keyword!
    if allow_tpb_subtitle:
        is_collected = bool(re.search(r"\b(tpb|hardcover|hc|gn|graphic\s+novel|omnibus|compendium|trade\s+paperback)\b", release_title, re.I))
        if is_collected and rel_series.startswith(req_key + " "):
            tail = rel_series[len(req_key):].strip()
            # Reject spinoff/separate-series suffixes even on TPBs!
            spinoff_words = {
                "finals", "final", "special", "annual", "annuals", "universe", "beyond", "returns",
                "reborn", "unlimited", "adventures", "chronicles", "origins", "origin", "legacy",
                "forever", "forever", "2099", "noir", "zombies", "vs", "versus", "team", "corps",
                "family", "inc", "incorporated", "presents", "spotlight", "giant", "size", "uncanny",
                "astonishing", "ultimate", "amazing", "spectacular", "superior", "sensational",
                "iron", "man", "red", "sonja", "who", "laughs", "white", "knight", "earth", "one",
                "dark", "detective", "legends", "legend", "battle", "beast", "guarding", "globe",
            }
            tail_words = set(tail.split())
            if known_subtitles:
                if any(_canonical_series_key(sub) == tail or tail in _canonical_series_key(sub) for sub in known_subtitles if sub):
                    return True
            # Reject if tail contains spinoff indicators or has no dash/colon separator in the original title
            if tail_words & spinoff_words:
                return False
            # Require an explicit subtitle separator ("–", "—", " - ", ":") right after the series name in the original title
            orig = re.sub(r"['’`]", "", html.unescape(release_title or "").replace("_", " "))
            if re.search(r"(?:\s+[-–—]\s+|:\s+)" + re.escape(tail.split()[0]), orig, re.I):
                return True

    return False


def _extract_known_subtitles(series_desc: str) -> List[str]:
    subs = []
    if not series_desc:
        return subs
    for m in re.finditer(r"([^\n(]{4,80})\(\s*#?\d{1,4}\s*[-–]\s*#?\d{1,4}\s*\)", series_desc):
        parts = re.split(r"[-–—:]", m.group(1))
        if len(parts) >= 2:
            s = parts[-1].strip()
            if s:
                subs.append(s)
    return subs


def _extract_issue_number_match(release_title: str, issue_num: str) -> bool:
    if not issue_num:
        return False
    t = html.unescape(release_title or "")
    # Remove years like (2007) and ranges like 001-016 before checking single issue number
    t_no_year = re.sub(r"\b(19|20)\d{2}\b", " ", t)
    num_str = str(issue_num).strip().lstrip("#")
    if num_str.isdigit():
        n = int(num_str)
        # Match #11, Issue 11, 011, 0011, or standalone " 11 " not part of a range
        pats = [
            rf"(?:#|issue\s*|no\.?\s*)0*{n}\b(?!\s*[-–]\s*\d)",
            rf"(?<![\d\-–])0*{n}(?![\d\-–])",
        ]
        # Avoid matching "Vol 1" or "v1" as issue #1
        t_no_vol = re.sub(r"\b(vol\.?|volume|v|book|tpb)\s*\d+\b", " ", t_no_year, flags=re.I)
        return any(re.search(p, t_no_vol, re.I) for p in pats)
    return bool(re.search(rf"\b{re.escape(num_str)}\b", t_no_year, re.I))


def _extract_range_covers_issue(release_title: str, issue_num: str) -> bool:
    if not issue_num or not str(issue_num).strip().isdigit():
        return False
    n = int(str(issue_num).strip())
    t = re.sub(r"\b(19|20)\d{2}\b", " ", html.unescape(release_title or ""))
    for m in re.finditer(r"(?<!\d)(\d{1,4})\s*[-–]\s*(\d{1,4})(?!\d)", t):
        prefix = t[max(0, m.start() - 8) : m.start()].lower()
        if re.search(r"\b(?:vol\.?|volume|v)\s*$", prefix):
            continue
        lo, hi = int(m.group(1)), int(m.group(2))
        if 0 < lo <= n <= hi and (hi - lo) <= 1500:
            return True
    return False


def _is_ignored_release(title: str) -> bool:
    t = html.unescape(title or "").lower()
    if VIDEO_JUNK_RE.search(t) and not re.search(r"\b(cbz|cbr|comic|comics)\b", t):
        return True
    cp = read_mylar_config()
    raw_ign = cp.get("General", "ignore_search_words", fallback='[".exe", ".iso", "pdf-xpost", "pdf", "ebook"]')
    try:
        words = json.loads(raw_ign)
    except Exception:
        words = [".exe", ".iso", "pdf"]
    for w in words:
        w = str(w).strip().lower()
        if not w:
            continue
        if w.startswith("."):
            if w in t:
                return True
        elif re.search(rf"\b{re.escape(w)}\b", t):
            return True
    return False


async def send_torrent_to_qbittorrent(
    link: str,
    title: str,
    comic_id: Optional[str] = None,
    comic_name: Optional[str] = None,
    issue_ids: Optional[List[str]] = None,
    issue_label: str = "Pack",
    provider: str = "Prowlarr",
    size_bytes: int = 0,
) -> Dict[str, Any]:
    if not link:
        raise RuntimeError("No magnet or torrent link provided")
    cp = read_mylar_config()
    label = cp.get("qBittorrent", "qbittorrent_label", fallback="mylar").strip() or "mylar"
    savepath = cp.get("qBittorrent", "qbittorrent_folder", fallback=DEFAULT_DOWNLOADS_DIR).strip()
    os.makedirs(savepath, exist_ok=True)

    # Resolve Prowlarr /download redirects cleanly into either a magnet: URI or .torrent bytes
    magnet_uri = None
    torrent_bytes = None
    cur_url = link
    if cur_url.startswith("magnet:"):
        magnet_uri = cur_url
    else:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as dl:
            for _ in range(5):
                dr = await dl.get(cur_url)
                loc = dr.headers.get("location", "")
                if loc.startswith("magnet:"):
                    magnet_uri = loc
                    break
                if dr.status_code in (301, 302, 303, 307, 308) and loc:
                    cur_url = urllib.parse.urljoin(cur_url, loc)
                    continue
                if dr.status_code == 200 and dr.content:
                    torrent_bytes = dr.content
                    break
                raise RuntimeError(f"Failed to resolve torrent link (HTTP {dr.status_code})")

    if not magnet_uri and not torrent_bytes:
        raise RuntimeError("Could not obtain magnet link or .torrent file from indexer")

    # Extract infohash if magnet to avoid duplicate adds
    info_hash = None
    if magnet_uri:
        hm = re.search(r"btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", magnet_uri)
        if hm:
            info_hash = hm.group(1).lower()

    client, host = await qb_client_session()
    try:
        # Check if already present in qBittorrent
        existing = await client.get(f"{host}/api/v2/torrents/info")
        if existing.status_code == 200:
            for t in existing.json():
                if info_hash and (t.get("hash") or "").lower() == info_hash:
                    return {"success": True, "alreadyExists": True, "hash": info_hash, "title": title}
                if (t.get("name") or "").strip().lower() == title.strip().lower():
                    return {"success": True, "alreadyExists": True, "hash": t.get("hash"), "title": title}

        if magnet_uri:
            r = await client.post(
                f"{host}/api/v2/torrents/add",
                data={"urls": magnet_uri, "category": label, "savepath": savepath},
            )
        else:
            r = await client.post(
                f"{host}/api/v2/torrents/add",
                data={"category": label, "savepath": savepath},
                files={"torrents": ("comic.torrent", torrent_bytes, "application/x-bittorrent")},
            )
        if r.status_code >= 400:
            raise RuntimeError(f"qBittorrent rejected torrent: HTTP {r.status_code} {r.text}")
        body = (r.text or "").strip()
        if body.startswith("{"):
            try:
                j = json.loads(body)
                if j.get("success_count", 1) == 0 and j.get("pending_count", 0) == 0 and j.get("failure_count", 0) > 0:
                    raise RuntimeError(f"qBittorrent failed to add torrent: {body}")
                if not info_hash and j.get("added_torrent_ids"):
                    info_hash = str(j["added_torrent_ids"][0]).lower()
            except json.JSONDecodeError:
                pass
        elif body.lower().startswith("fails"):
            raise RuntimeError(f"qBittorrent rejected torrent: {body}")
    finally:
        await client.aclose()

    if info_hash and comic_id:
        _torrent_comic_map[info_hash.lower()] = str(comic_id)
    if comic_id:
        _last_snatched_ts[str(comic_id)] = time.monotonic()

    # Update DB: mark matched issues as Snatched and record in History (snatched table)
    if issue_ids:
        _db_update_issue_ids_status(issue_ids, "Snatched", exclude_done=True)
    if comic_id:
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        size_str = f"{round(size_bytes / (1024*1024), 1)} MB" if size_bytes else ""
        try:
            db_execute(
                """
                INSERT INTO snatched (IssueID, ComicName, Issue_Number, Size, DateAdded, Status, FolderName, ComicID, Provider, Hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (issue_ids[0] if issue_ids else comic_id),
                    comic_name or title,
                    issue_label,
                    size_str,
                    now_str,
                    "Snatched",
                    title,
                    comic_id,
                    provider,
                    info_hash or "",
                ),
            )
        except Exception:
            pass

    return {"success": True, "alreadyExists": False, "hash": info_hash, "title": title}


def _extract_volume_or_collection_num(text: str) -> Optional[int]:
    t = html.unescape(text or "")
    # Match Vol. 2, Volume 2, v02, Collection 2, Book 2, Part 2 (ignore years like 2008)
    m = re.search(r"\b(?:vol\.?|volume|collection|book|part|v)\s*0*(\d{1,3})\b(?!\s*[-–+]\s*\d)", t, re.I)
    if m:
        return int(m.group(1))
    return None


def _extract_years(text: str) -> List[int]:
    return [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", html.unescape(text or ""))]


def _already_downloaded_title(comic_id: Optional[str], title: str) -> bool:
    if not comic_id:
        return False
    norm = re.sub(r"[^a-z0-9]+", "", html.unescape(title or "").lower())
    if not norm:
        return False
    rows = db_query("SELECT FolderName FROM snatched WHERE ComicID = ?", (comic_id,))
    for r in rows:
        fn = re.sub(r"[^a-z0-9]+", "", (r.get("FolderName") or "").lower())
        if fn and (norm[:28] in fn or fn[:28] in norm):
            return True
    crows = db_query("SELECT ComicLocation FROM comics WHERE ComicID = ?", (comic_id,))
    if crows and crows[0].get("ComicLocation") and os.path.isdir(crows[0]["ComicLocation"]):
        for f in os.listdir(crows[0]["ComicLocation"]):
            fn = re.sub(r"[^a-z0-9]+", "", f.lower())
            if fn and (norm[:28] in fn or fn[:28] in norm):
                return True
    return False


def _pick_accurate_getcomics_match(
    gc_results: List[Dict[str, Any]],
    series_name: str,
    series_year: Optional[str] = None,
    issue_num: Optional[str] = None,
    total_issues: Optional[int] = None,
    comic_id: Optional[str] = None,
    book_type: str = "Print",
) -> Optional[Dict[str, Any]]:
    """
    Strictly match a GetComics release to the exact requested series/volume/collection/issue.
    Fails closed (returns None) rather than downloading the wrong volume or collection.
    """
    req_vol = _extract_volume_or_collection_num(series_name)
    base_series = re.sub(r"\b(?:vol\.?|volume|collection|book|part|tpb|gn|hc)\s*\d*\b", " ", series_name, flags=re.I).strip() or series_name
    req_year = int(series_year) if series_year and str(series_year).isdigit() else None
    scored = []

    for g in gc_results:
        title = g.get("title") or ""
        if not _series_matches_title(base_series, title, allow_tpb_subtitle=False) or _is_ignored_release(title):
            continue
        if _already_downloaded_title(comic_id, title):
            continue

        cand_vol = _extract_volume_or_collection_num(title)
        cand_years = _extract_years(title)

        # STRICT RULE 1: If the requested title specifies a Vol/Collection/Book number (e.g. Collection 2),
        # reject any candidate with a DIFFERENT Vol/Collection/Book number (e.g. Vol. 1)!
        if req_vol is not None:
            if cand_vol != req_vol:
                continue

        # STRICT RULE 2: If a series year is known, reject releases clearly from an earlier run
        # OR way too far in the future unless it explicitly says Complete/Omnibus/Compendium/Epic Collection
        if req_year is not None and cand_years:
            if max(cand_years) < req_year:
                continue
            is_later_reprint = bool(re.search(r"\b(complete|omnibus|compendium|epic\s+collection)\b", title, re.I))
            if min(cand_years) > (req_year + 4) and not is_later_reprint:
                continue

        score = 0
        if issue_num is not None:
            # Single-issue search: MUST explicitly match the exact issue # OR an explicit numeric issue range covering it!
            exact_iss = _extract_issue_number_match(title, issue_num)
            range_cov = _extract_range_covers_issue(title, issue_num)
            is_complete = bool(re.search(r"\b(complete\s+(series|collection|run|set)|omnibus|compendium)\b", title, re.I))
            # Never match a single TPB volume (e.g. Vol. 1) as Issue #2!
            if not exact_iss and not range_cov and not (is_complete and req_year in cand_years):
                continue
            if exact_iss:
                score += 100
            elif range_cov:
                score += 60
            elif is_complete:
                score += 40
            if req_year and req_year in cand_years:
                score += 20
        else:
            # Series-level search:
            # If the series is a multi-issue Print run, ONLY auto-grab an explicit full-run/complete pack,
            # an explicit issue range matching the run, or if the series itself is a TPB/GN/One-Shot/Collection.
            is_tpb_series = book_type.lower() in ("tpb", "gn", "hc", "one-shot") or req_vol is not None or (total_issues or 0) <= 1
            is_full_pack = bool(re.search(r"\b(complete\s+(series|collection|run|set)|full\s+run|omnibus|compendium)\b", title, re.I))
            has_range = bool(re.search(r"(?<!\d)0*1\s*[-–]\s*0*(\d{1,4})(?!\d)", re.sub(r"\b(19|20)\d{2}\b", " ", title)))
            is_single_vol_tpb = bool(re.search(r"\b(vol\.?\s*\d+|v0*\d+|tpb)\b", title, re.I)) and not is_full_pack and not has_range

            if not is_tpb_series and is_single_vol_tpb:
                # Don't blindly grab random Vol. 1 TPB when searching a 16-issue series — let user pick in Interactive Search!
                continue
            if not is_tpb_series and not is_full_pack and not has_range:
                continue

            if is_full_pack:
                score += 80
            if has_range:
                score += 75
                if total_issues and _extract_range_covers_issue(title, str(total_issues)):
                    score += 30
            if is_tpb_series:
                score += 50
            if req_year and req_year in cand_years:
                score += 25
            elif req_year and any(abs(y - req_year) <= 1 for y in cand_years):
                score += 10

        scored.append((score, g))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


GC_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Referer": "https://getcomics.org/",
}


async def _gc_get_text(url: str, params: Optional[Dict[str, Any]] = None, cache_ttl: int = 600) -> str:
    cache_key = f"gc:{url}|{sorted((params or {}).items())}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                r = await client.get(url, params=params, headers=GC_UA)
                if r.status_code == 200:
                    _cache_set(cache_key, r.text, ttl=cache_ttl)
                    return r.text
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(0.8 * (attempt + 1))
                    continue
                return ""
        except Exception:
            if attempt < 2:
                await asyncio.sleep(0.7 * (attempt + 1))
    return ""


async def _inspect_getcomics_post(page_url: str) -> Dict[str, Any]:
    """Fetch & parse a GetComics post page (cached 10 min) for Collects text + download mirrors."""
    html_txt = await _gc_get_text(page_url, cache_ttl=600)
    if not html_txt:
        return {"text": "", "magnet": None, "directLinks": [], "pixeldrainLinks": []}
    soup = BeautifulSoup(html_txt, "html.parser")
    content = soup.select_one(".post-contents, .entry-content, article")
    text = content.get_text(" ", strip=True) if content else ""

    mag_a = soup.select_one('a[href^="magnet:"]')
    magnet = mag_a.get("href") if mag_a else None

    direct_links: List[str] = []
    pixeldrain_links: List[str] = []
    seen = set()
    for a in soup.select("a[title='DOWNLOAD NOW'], a.aio-red, a.aio-blue, .aio-button-center a, a[href*='getcomics.org/dls/'], a[href*='getcomics.org/dlds/']"):
        txt = (a.get_text(" ", strip=True) + " " + (a.get("title") or "")).lower()
        href = (a.get("href") or "").strip()
        if not href.startswith("http") or href in seen:
            continue
        if any(k in txt for k in ("download now", "main server", "direct", "mirror download")):
            seen.add(href)
            direct_links.append(href)
        elif "pixeldrain" in txt or "pixeldrain.com" in href:
            seen.add(href)
            pixeldrain_links.append(href)

    # Fallback: any /dls/ link not tagged as mega/mediafire/terabox/zippyshare
    if not direct_links:
        for a in soup.select("a[href*='getcomics.org/dls/'], a[href*='getcomics.org/dlds/']"):
            txt = (a.get_text(" ", strip=True) + " " + (a.get("title") or "")).lower()
            href = (a.get("href") or "").strip()
            if href not in seen and not any(k in txt for k in ("mega", "mediafire", "terabox", "zippyshare", "ufile", "read online")):
                seen.add(href)
                direct_links.append(href)

    return {
        "text": text,
        "magnet": magnet,
        "directLinks": direct_links,
        "pixeldrainLinks": pixeldrain_links,
    }


def _search_friendly_title(name: str) -> str:
    """Clean punctuation and strip leading 'The ' so Prowlarr/GetComics match releases like 'Uncanny X-Men' for 'The Uncanny X-Men'."""
    s = re.sub(r"[:/\\]+", " ", html.unescape(name or "")).strip()
    s = re.sub(r"\s+", " ", s)
    no_the = re.sub(r"^the\s+", "", s, flags=re.I).strip()
    return no_the if no_the else s


def _torrent_year_compatible(title: str, series_year: Optional[int], end_year: Optional[int] = None) -> bool:
    if not series_year:
        return True
    years = _extract_years(title)
    if not years:
        return True
    if max(years) < series_year:
        return False
    is_full_reprint = bool(re.search(r"\b(complete(?:\s+(?:series|collection|run|set))?|full\s+run|mega\s*pack)\b", title, re.I))
    # Never let a single late numbered volume (e.g. "Epic Collection v21 (2022)" or "Omnibus Vol. 6 (2026)") bypass the era filter!
    upper = (end_year or series_year) + 4
    if min(years) > upper and not is_full_reprint:
        return False
    return True


async def _find_verified_getcomics_set_cover(
    ctx: Dict[str, Any],
    missing_nums: set,
    max_downloads: int = 3,
) -> tuple[List[Dict[str, Any]], int]:
    """
    Inspect GetComics candidate posts across Pages 1-3 and pick the optimal verified set:
      Tier 1: Original single-issue runs / complete original issue packs (e.g. 'Vol. 1 + 2 (2006-2008)' or '#1-16')
      Tier 2: Original-era TPBs (within 0-3 yrs of series run, e.g. 2008-2009 Vol. 1/2/3 covering 16/16)
      Tier 3: Later reprints (5+ yrs after run, e.g. 2022 Road Trips) ONLY for issues not covered by Tier 1/2!
    """
    series_name = ctx["title"]
    clean_name = _search_friendly_title(series_name)
    series_year = ctx.get("year")
    end_year = ctx.get("endYear") or series_year
    series_vol = ctx.get("volume")
    total_issues = ctx.get("total", 0)
    comic_id = ctx.get("comicId")
    known_subs = _extract_known_subtitles(ctx.get("description") or "")

    gc_tasks = [search_getcomics(clean_name, max_pages=3)]
    if series_year:
        gc_tasks.append(search_getcomics(f"{clean_name} {series_year}", max_pages=2))
    gc_batches = await asyncio.gather(*gc_tasks)
    gc_raw = []
    seen_gc = set()
    for batch in gc_batches:
        for item in batch:
            u = item.get("downloadUrl") or item.get("guid")
            if u and u not in seen_gc:
                seen_gc.add(u)
                gc_raw.append(item)
    candidates = []
    for g in gc_raw:
        title = g.get("title") or ""
        if _is_ignored_release(title) or _already_downloaded_title(comic_id, title):
            continue
        if _series_matches_title(series_name, title, allow_tpb_subtitle=False) or _series_matches_title(series_name, title, allow_tpb_subtitle=True, known_subtitles=known_subs):
            candidates.append(g)

    if not candidates:
        return [], 0

    def _cand_pre_rank(g: Dict[str, Any]) -> tuple:
        t = g.get("title") or ""
        is_tpb = bool(re.search(r"\b(tpb|hardcover|hc|gn|omnibus|compendium)\b", t, re.I))
        yrs = _extract_years(t)
        yr_dist = min((abs(y - (series_year or y)) for y in yrs), default=5)
        is_reprint = bool(series_year and yrs and min(yrs) > ((end_year or series_year) + 4))
        return (1 if is_reprint else 0, 1 if is_tpb else 0, yr_dist)

    # Prioritize inspecting non-TPB single-issue packs & original-era editions FIRST!
    candidates.sort(key=_cand_pre_rank)

    verified = []
    for g in candidates[:18]:
        info = await _inspect_getcomics_post(g["downloadUrl"])
        if not info["directLinks"] and not info["pixeldrainLinks"] and not info["magnet"]:
            continue
        title = g["title"]
        post_text = info["text"]
        is_tpb_release = bool(re.search(r"\b(tpb|hardcover|hc|gn|trade\s+paperback)\b", title, re.I))

        parsed = _parse_collects_for_series(
            post_text,
            series_name=series_name,
            series_year=series_year,
            series_volume=series_vol,
            total_issues=total_issues,
            series_end_year=end_year,
        )
        covered = set(parsed["issues"])

        if parsed["wrongVolume"] and not covered:
            continue

        # Recognize original single-issue packs (NOT TPBs!) like:
        # "X-Men – First Class Vol. 1 + 2 (2006-2008)" or "Batman #1-50 (2016-2018)"
        if not covered and _series_matches_title(series_name, title, allow_tpb_subtitle=False):
            t_years = _extract_years(title)
            year_span_matches = False
            if series_year and t_years:
                y_lo, y_hi = min(t_years), max(t_years)
                if y_lo <= series_year <= y_hi:
                    year_span_matches = True
                elif len(t_years) == 1 and abs(t_years[0] - series_year) <= 1:
                    year_span_matches = True
            elif not series_year:
                year_span_matches = True

            if year_span_matches or _torrent_year_compatible(title, series_year, end_year):
                t_no_yr = re.sub(r"\b(19|20)\d{2}\b", " ", title)
                # Explicit issue range in title (e.g. #1-16, 001-016)
                for rm in re.finditer(r"(?:#|issues?\s*)?0*(\d{1,4})\s*[-–]\s*#?0*(\d{1,4})(?!\d)", t_no_yr, re.I):
                    # Avoid mistaking "Vol. 1 - 2" for issues 1-2
                    prefix = t_no_yr[max(0, rm.start() - 8) : rm.start()].lower()
                    if re.search(r"\b(?:vol\.?|volume|v)\s*$", prefix):
                        continue
                    lo, hi = int(rm.group(1)), int(rm.group(2))
                    if 0 < lo <= hi and (hi - lo) <= 1500 and (total_issues == 0 or hi <= max(total_issues, max(missing_nums, default=0))):
                        covered.update(range(lo, hi + 1))

                # Multi-volume single-issue pack like "Vol. 1 + 2 (2006-2008)" (non-TPB!)
                if not covered and not is_tpb_release and year_span_matches:
                    vol_pack = re.search(r"\b(?:vol\.?|volume|v)\s*0*(\d{1,2})\s*(?:\+|&|-|–|to)\s*(?:vol\.?|v)?\s*0*(\d{1,2})\b", t_no_yr, re.I)
                    if vol_pack:
                        v_lo, v_hi = int(vol_pack.group(1)), int(vol_pack.group(2))
                        if series_vol is None or (v_lo <= series_vol <= v_hi):
                            covered.update(missing_nums)
                    elif re.search(r"\b(complete|full\s+run|issues)\b", title, re.I):
                        covered.update(missing_nums)

                # Single issue in title
                if not covered and not is_tpb_release:
                    for mn in missing_nums:
                        if _extract_issue_number_match(title, str(mn)):
                            covered.add(mn)

        useful = covered & missing_nums
        if not useful:
            continue

        title_years = _extract_years(title)
        is_later_reprint = bool(series_year and title_years and min(title_years) > ((end_year or series_year) + 4))
        # Tier: 0 = original single issues / issue pack, 1 = original-era TPB, 2 = later reprint TPB
        if not is_tpb_release and not is_later_reprint:
            tier = 0
        elif not is_later_reprint:
            tier = 1
        else:
            tier = 2

        verified.append({
            **g,
            "tier": tier,
            "coveredIssues": sorted(covered),
            "usefulIssues": useful,
            "postInfo": info,
        })
        await asyncio.sleep(0.1)

    # Tier-aware greedy set-cover: exhaust Tier 0 (originals) -> Tier 1 (original-era TPBs) -> Tier 2 (reprints)!
    selected = []
    remaining = set(missing_nums)
    for tier_target in (0, 1, 2):
        pool = [v for v in verified if v["tier"] == tier_target]
        while remaining and pool and len(selected) < max_downloads:
            pool.sort(key=lambda x: (len(x["usefulIssues"] & remaining), -len(x["coveredIssues"])), reverse=True)
            best = pool.pop(0)
            newly_covered = best["usefulIssues"] & remaining
            if not newly_covered:
                break
            selected.append(best)
            remaining -= newly_covered
        if not remaining or len(selected) >= max_downloads:
            break

    return selected, len(candidates)


async def smart_search_series(comic_id: str) -> Dict[str, Any]:
    ctx = _get_series_context(comic_id)
    if not ctx:
        raise HTTPException(404, "Series not found")
    series_name = ctx["title"]
    series_year = ctx["year"]
    end_year = ctx["endYear"]
    clean_name = _search_friendly_title(series_name)

    monitored_issues = db_query(
        "SELECT IssueID, Issue_Number FROM issues WHERE ComicID = ? AND lower(Status) = 'wanted' ORDER BY CAST(Int_IssueNumber AS REAL) ASC",
        (comic_id,),
    )
    if not monitored_issues:
        return {"success": True, "grabbed": 0, "message": "No monitored missing issues to search."}

    missing_num_to_id = {}
    for i in monitored_issues:
        s = str(i["Issue_Number"]).strip()
        if s.isdigit():
            missing_num_to_id[int(s)] = str(i["IssueID"])
    missing_nums = set(missing_num_to_id.keys())

    cp = read_mylar_config()
    min_seeds = _effective_min_seeds(cp)  # Always at least 4 seeds (never allow 0-3 seed torrents!)
    pref_lang = read_extra_config().get("default_language", "english")
    blocklisted = _get_blocklisted_hashes()

    releases = await search_prowlarr(clean_name, year=series_year)
    matched = [
        r for r in releases
        if _series_matches_title(series_name, r["title"], allow_tpb_subtitle=False)
        and _torrent_year_compatible(r["title"], series_year, end_year)
        and _matches_language_filter(_detect_comic_language(r["title"]), pref_lang)
        and not _is_ignored_release(r["title"])
        and (r.get("infoHash") or "").lower() not in blocklisted
    ]
    healthy_torrents = [r for r in matched if (r.get("seeders") or 0) >= min_seeds]
    unseeded_cnt = len([r for r in matched if (r.get("seeders") or 0) < min_seeds])

    grabbed = []
    already_in_qb = []
    covered_nums = set()

    # PRIORITY 1: Healthy Prowlarr torrents (seeders >= 4) -> qBittorrent!
    if len(monitored_issues) > 1 and healthy_torrents:
        def _pack_coverage(r: Dict[str, Any]) -> set:
            t = r["title"]
            # Check explicit issue range first (e.g. "001 - 544", "#1-16")
            rng_nums = {n for n in missing_nums if _extract_range_covers_issue(t, str(n))}
            if len(rng_nums) >= 2:
                return rng_nums
            # Reject single numbered TPB/Epic/Omnibus volumes (e.g. "Epic Collection v21", "Vol. 5") from pretending to be the full run
            is_single_vol = bool(re.search(r"\b(?:epic\s+collection|tpb|omnibus|vol\.?\s*\d+|v0*\d+)\b", t, re.I)) and not re.search(r"\b(v0*\d+\s*[\-+&]\s*v?0*\d+|vol\.?\s*\d+\s*[\-+&]\s*\d+|complete\s+(?:series|collection|run|set)|full\s+run|mega\s*pack)\b", t, re.I)
            if not is_single_vol and re.search(r"\b(complete(?:\s+(?:series|collection|run|set))?|full\s+run|mega\s*pack|v0*\d+\s*[\-+&]\s*v?0*\d+|vol\.?\s*\d+\s*[\-+&]\s*\d+)\b", t, re.I):
                return set(missing_nums)
            return set()

        pack_candidates = [(r, _pack_coverage(r)) for r in healthy_torrents]
        pack_candidates = [(r, cov) for r, cov in pack_candidates if cov]
        pack_candidates.sort(key=lambda x: (len(x[1]), x[0].get("seeders") or 0, x[0].get("size") or 0), reverse=True)
        if pack_candidates:
            best_pack, pack_nums = pack_candidates[0]
            link = best_pack.get("magnetUrl") or best_pack.get("downloadUrl")
            pack_iids = [missing_num_to_id[n] for n in sorted(pack_nums) if n in missing_num_to_id]
            res = await send_torrent_to_qbittorrent(
                link=link,
                title=best_pack["title"],
                comic_id=comic_id,
                comic_name=series_name,
                issue_ids=pack_iids,
                issue_label="Pack",
                provider=best_pack.get("indexer", "Prowlarr"),
                size_bytes=best_pack.get("size") or 0,
            )
            if res.get("alreadyExists"):
                already_in_qb.append(best_pack["title"])
            else:
                grabbed.append(f"{best_pack['title']} ({best_pack.get('seeders')} seeds -> qBittorrent)")
            covered_nums.update(pack_nums)

    for n in sorted(missing_nums - covered_nums):
        iid = missing_num_to_id[n]
        candidates = [r for r in healthy_torrents if _extract_issue_number_match(r["title"], str(n))]
        if candidates:
            candidates.sort(key=lambda r: (r.get("seeders") or 0, r.get("size") or 0), reverse=True)
            best = candidates[0]
            link = best.get("magnetUrl") or best.get("downloadUrl")
            res = await send_torrent_to_qbittorrent(
                link=link,
                title=best["title"],
                comic_id=comic_id,
                comic_name=series_name,
                issue_ids=[iid],
                issue_label=str(n),
                provider=best.get("indexer", "Prowlarr"),
                size_bytes=best.get("size") or 0,
            )
            if res.get("alreadyExists"):
                already_in_qb.append(best["title"])
            else:
                grabbed.append(f"{best['title']} ({best.get('seeders')} seeds -> qBittorrent)")
            covered_nums.add(n)

    # PRIORITY 2: Verified GetComics set-cover (inspects real Collects clauses + exact volume/year!)
    still_missing = missing_nums - covered_nums
    gc_related = 0
    if still_missing and cp.getboolean("DDL", "enable_getcomics", fallback=True):
        try:
            selected_gc, gc_related = await _find_verified_getcomics_set_cover(ctx, still_missing, max_downloads=3)
            ddl_dir = Path(cp.get("DDL", "ddl_location", fallback=DEFAULT_DDL_DIR).strip())
            ddl_dir.mkdir(parents=True, exist_ok=True)
            for gc_item in selected_gc:
                if any(j.get("pageUrl") == gc_item["downloadUrl"] for j in _active_ddl_jobs.values()):
                    already_in_qb.append(gc_item["title"])
                    covered_nums.update(gc_item["usefulIssues"])
                    continue
                matched_iids = [missing_num_to_id[n] for n in sorted(gc_item["usefulIssues"]) if n in missing_num_to_id]
                asyncio.create_task(
                    _download_getcomics_ddl(
                        gc_item["downloadUrl"],
                        gc_item["title"],
                        ddl_dir,
                        comic_id=comic_id,
                        comic_name=series_name,
                        issue_ids=matched_iids,
                    )
                )
                lo, hi = min(gc_item["usefulIssues"]), max(gc_item["usefulIssues"])
                span_lbl = f"#{lo}" if lo == hi else f"#{lo}-{hi}"
                grabbed.append(f"{gc_item['title']} ({span_lbl} via GetComics)")
                covered_nums.update(gc_item["usefulIssues"])
        except Exception:
            pass

    if grabbed:
        msg = f"Started {len(grabbed)} verified download(s): " + "; ".join(grabbed[:2])
        if len(grabbed) > 2:
            msg += f" (+{len(grabbed)-2} more)"
    elif already_in_qb:
        msg = f"Already downloading: {already_in_qb[0]}"
    elif gc_related > 0:
        msg = f"No exact auto-match for '{series_name}' ({series_year or '?'}) — {gc_related} GetComics volume(s) & {unseeded_cnt} low-seed (<{min_seeds}) torrent(s) skipped. Open Interactive Search to choose."
    elif unseeded_cnt > 0:
        msg = f"No torrents with {min_seeds}+ seeds found for '{series_name}' ({unseeded_cnt} low-seed skipped — open Interactive Search)."
    else:
        msg = f"No matching releases found for '{series_name}' ({series_year or '?'})."

    return {"success": True, "grabbed": len(grabbed), "alreadyInQueue": len(already_in_qb), "unseeded": unseeded_cnt, "message": msg}


async def smart_search_issue(issue_id: str) -> Dict[str, Any]:
    rows = db_query("SELECT IssueID, ComicID, Issue_Number FROM issues WHERE IssueID = ?", (issue_id,))
    if not rows:
        raise HTTPException(404, "Issue not found")
    comic_id = str(rows[0]["ComicID"])
    inum_str = str(rows[0]["Issue_Number"]).strip()
    ctx = _get_series_context(comic_id)
    if not ctx:
        raise HTTPException(404, "Series not found")
    series_name = ctx["title"]
    series_year = ctx["year"]
    end_year = ctx["endYear"]
    clean_name = _search_friendly_title(series_name)

    db_execute("UPDATE issues SET Status = 'Wanted' WHERE IssueID = ?", (issue_id,))
    cp = read_mylar_config()
    min_seeds = _effective_min_seeds(cp)  # Always at least 4 seeds!
    blocklisted = _get_blocklisted_hashes()

    # Search both exact issue query AND series query on Prowlarr
    res_issue, res_series = await asyncio.gather(
        search_prowlarr(f"{clean_name} {inum_str}", year=series_year),
        search_prowlarr(clean_name, year=series_year),
    )
    seen_guids = set()
    all_rel = []
    for item in res_issue + res_series:
        g = item.get("infoHash") or item.get("guid") or item.get("title")
        if g not in seen_guids:
            seen_guids.add(g)
            all_rel.append(item)

    matched = [
        r for r in all_rel
        if _series_matches_title(series_name, r["title"], allow_tpb_subtitle=False)
        and _torrent_year_compatible(r["title"], series_year, end_year)
        and _matches_language_filter(_detect_comic_language(r["title"]), read_extra_config().get("default_language", "english"))
        and not _is_ignored_release(r["title"])
        and (r.get("infoHash") or "").lower() not in blocklisted
    ]
    exact = [r for r in matched if _extract_issue_number_match(r["title"], inum_str)]
    packs = [r for r in matched if _extract_range_covers_issue(r["title"], inum_str) or PACK_HINT_RE.search(r["title"])]

    healthy_exact = sorted([r for r in exact if (r.get("seeders") or 0) >= min_seeds], key=lambda r: (r.get("seeders") or 0), reverse=True)
    healthy_packs = sorted([r for r in packs if (r.get("seeders") or 0) >= min_seeds], key=lambda r: (r.get("seeders") or 0), reverse=True)

    # Priority 1: Healthy torrent (>= 4 seeds) -> qBittorrent
    chosen = healthy_exact[0] if healthy_exact else (healthy_packs[0] if healthy_packs else None)
    if chosen:
        link = chosen.get("magnetUrl") or chosen.get("downloadUrl")
        res = await send_torrent_to_qbittorrent(
            link=link,
            title=chosen["title"],
            comic_id=comic_id,
            comic_name=series_name,
            issue_ids=[issue_id],
            issue_label=inum_str,
            provider=chosen.get("indexer", "Prowlarr"),
            size_bytes=chosen.get("size") or 0,
        )
        if res.get("alreadyExists"):
            return {"success": True, "grabbed": 0, "alreadyInQueue": 1, "message": f"Already in qBittorrent: {chosen['title']}"}
        return {"success": True, "grabbed": 1, "message": f"Sent '{chosen['title']}' ({chosen.get('seeders')} seeds) to qBittorrent!"}

    # Priority 2: Verified GetComics release whose Collects metadata explicitly covers this exact issue & volume!
    gc_related = 0
    if inum_str.isdigit() and cp.getboolean("DDL", "enable_getcomics", fallback=True):
        try:
            selected_gc, gc_related = await _find_verified_getcomics_set_cover(ctx, {int(inum_str)}, max_downloads=1)
            if selected_gc:
                best_gc = selected_gc[0]
                ddl_dir = Path(cp.get("DDL", "ddl_location", fallback=DEFAULT_DDL_DIR).strip())
                ddl_dir.mkdir(parents=True, exist_ok=True)
                asyncio.create_task(
                    _download_getcomics_ddl(
                        best_gc["downloadUrl"],
                        best_gc["title"],
                        ddl_dir,
                        comic_id=comic_id,
                        comic_name=series_name,
                        issue_ids=[issue_id],
                    )
                )
                return {
                    "success": True,
                    "grabbed": 1,
                    "message": f"Started verified GetComics download covering #{inum_str}: '{best_gc['title']}' (track in Activity -> Queue)",
                }
        except Exception:
            pass

    unseeded = len(exact) + len(packs)
    if gc_related > 0:
        msg = f"No exact auto-match for {series_name} ({series_year or '?'}) #{inum_str} — {gc_related} GetComics post(s) found & {unseeded} low-seed (<{min_seeds}) torrent(s) skipped. Open Interactive Search to choose."
    elif unseeded > 0:
        msg = f"No torrent with {min_seeds}+ seeds found for {series_name} #{inum_str} ({unseeded} low-seed skipped — open Interactive Search)."
    else:
        msg = f"No matching torrent or GetComics release found for {series_name} #{inum_str}."
    return {"success": True, "grabbed": 0, "message": msg}


class UpdateSeriesRequest(BaseModel):
    monitored: Optional[bool] = None
    bookType: Optional[str] = None


@app.put("/api/v1/series/{comic_id}")
async def update_series(comic_id: str, req: UpdateSeriesRequest):
    if req.monitored is True:
        await mylar_api("resumeComic", id=comic_id)
    elif req.monitored is False:
        await mylar_api("pauseComic", id=comic_id)
    if req.bookType:
        await mylar_api("changeBookType", id=comic_id, booktype=req.bookType)
    return {"success": True}


@app.delete("/api/v1/series/{comic_id}")
async def delete_series(comic_id: str, deleteFiles: bool = False):
    row = db_query("SELECT ComicLocation FROM comics WHERE ComicID = ?", (comic_id,))
    loc = row[0]["ComicLocation"] if row else None
    res = await mylar_api("delComic", id=comic_id)
    if deleteFiles and loc and os.path.isdir(loc):
        # Safety check: only delete inside Comics library
        if "comics" in loc.lower():
            shutil.rmtree(loc, ignore_errors=True)
    return {"success": True, "mylar": res}


@app.post("/api/v1/series/{comic_id}/refresh")
async def refresh_series(comic_id: str):
    return await mylar_api("refreshComic", id=comic_id)


@app.post("/api/v1/series/{comic_id}/rescan")
async def rescan_series(comic_id: str):
    try:
        await mylar_api("recheckFiles", id=comic_id)
    except Exception:
        pass
    marked = await asyncio.to_thread(sync_series_disk_files, comic_id)
    return {"success": True, "markedIssues": marked}


class MapFileRequest(BaseModel):
    filename: str
    issuesSpec: str  # e.g. "1-5", "1,2,3", or "all"


@app.post("/api/v1/series/{comic_id}/map-file")
async def map_file_to_issues(comic_id: str, req: MapFileRequest):
    p = _ensure_series_folder(comic_id)
    if not p:
        raise HTTPException(404, "Series not found")
    fp = p / req.filename
    if not fp.is_file():
        raise HTTPException(404, "File not found in series folder")

    all_issues = db_query("SELECT IssueID, Issue_Number FROM issues WHERE ComicID = ?", (comic_id,))
    nums = set()
    spec = req.issuesSpec.strip().lower()
    if spec == "all":
        for i in all_issues:
            if str(i["Issue_Number"]).strip().isdigit():
                nums.add(int(str(i["Issue_Number"]).strip()))
    else:
        for part in re.split(r"[,;\s]+", spec):
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                if a.isdigit() and b.isdigit():
                    nums.update(range(int(a), int(b) + 1))
            elif part.isdigit():
                nums.add(int(part))

    if not nums:
        raise HTTPException(400, "Specify issue numbers like '1-5', '1,2,3', or 'all'")

    saved_map = _read_series_file_map(p)
    saved_map[req.filename] = sorted(nums)
    _write_series_file_map(p, saved_map)
    marked = _sync_imported_files_to_db(comic_id, [fp])
    return {"success": True, "marked": marked, "issues": sorted(nums)}


@app.delete("/api/v1/series/{comic_id}/file")
async def delete_series_file(comic_id: str, filename: str = Query(...)):
    p = _ensure_series_folder(comic_id)
    if not p:
        raise HTTPException(404, "Series not found")
    target = (p / filename).resolve()
    if p.resolve() not in target.parents or not target.is_file():
        raise HTTPException(404, "File not found")
    target.unlink(missing_ok=True)
    # Remove from map & reset any issues linked to that filename back to Wanted
    saved_map = _read_series_file_map(p)
    if filename in saved_map:
        saved_map.pop(filename, None)
        _write_series_file_map(p, saved_map)
    db_execute("UPDATE issues SET Status = 'Wanted', Location = NULL, ComicSize = NULL WHERE ComicID = ? AND Location = ?", (comic_id, filename))
    have_rows = db_query("SELECT COUNT(*) as c FROM issues WHERE ComicID = ? AND lower(Status) IN ('downloaded','archived')", (comic_id,))
    if have_rows:
        db_execute("UPDATE comics SET Have = ? WHERE ComicID = ?", (int(have_rows[0]["c"]), comic_id))
    return {"success": True}


@app.post("/api/v1/series/{comic_id}/search")
async def search_series_monitored(comic_id: str):
    return await smart_search_series(comic_id)


# ---------------------------------------------------------------------------
# Issue Actions (Monitor toggle, Auto Search)
# ---------------------------------------------------------------------------

class IssueMonitorRequest(BaseModel):
    issueIds: List[str]
    status: str  # Wanted | Skipped | Ignored | Downloaded | Monitored | Unmonitored
    comicId: Optional[str] = None


@app.post("/api/v1/issues/status")
async def set_issues_status(req: IssueMonitorRequest):
    # Map friendly 'Monitored'/'Unmonitored' to Mylar3 internal 'Wanted'/'Skipped'
    st_map = {
        "monitored": "Wanted",
        "wanted": "Wanted",
        "unmonitored": "Skipped",
        "skipped": "Skipped",
        "ignored": "Ignored",
        "downloaded": "Downloaded",
    }
    target = st_map.get(req.status.lower(), req.status)

    if req.comicId and not req.issueIds:
        # Bulk series-wide status update
        if target == "Wanted":
            try:
                await mylar_api("changeStatus", id=req.comicId, status_from="Skipped", status_to="Wanted")
            except Exception:
                pass
            updated = db_execute(
                "UPDATE issues SET Status = 'Wanted' WHERE ComicID = ? AND lower(COALESCE(Status, '')) NOT IN ('downloaded', 'archived', 'snatched')",
                (req.comicId,),
            )
            return {"success": True, "updated": updated}
        elif target == "Skipped":
            try:
                await mylar_api("changeStatus", id=req.comicId, status_from="Wanted", status_to="Skipped")
            except Exception:
                pass
            updated = db_execute(
                "UPDATE issues SET Status = 'Skipped' WHERE ComicID = ? AND lower(COALESCE(Status, '')) = 'wanted'",
                (req.comicId,),
            )
            return {"success": True, "updated": updated}

    if not req.issueIds:
        return {"success": True, "updated": 0}

    q_marks = ",".join("?" for _ in req.issueIds)
    updated = db_execute(f"UPDATE issues SET Status = ? WHERE IssueID IN ({q_marks})", tuple([target] + req.issueIds))
    return {"success": True, "updated": updated}


@app.post("/api/v1/issues/{issue_id}/search")
async def auto_search_issue(issue_id: str):
    return await smart_search_issue(issue_id)


# ---------------------------------------------------------------------------
# Live Interactive Search (Prowlarr + GetComics) & One-Click Grab!
# ---------------------------------------------------------------------------

def detect_comic_format(title: str) -> str:
    t = title.lower()
    if "cbz" in t:
        return "CBZ"
    if "cbr" in t:
        return "CBR"
    if "tpb" in t or "trade" in t or "vol" in t or "complete" in t or "pack" in t:
        return "Pack / TPB"
    if "pdf" in t:
        return "PDF"
    return "Digital"


async def search_getcomics(query: str, max_pages: int = 3) -> List[Dict[str, Any]]:
    async def _fetch_pages(q: str) -> List[Dict[str, Any]]:
        out = []
        seen_urls = set()
        for page in range(1, max_pages + 1):
            url = "https://getcomics.org/" if page == 1 else f"https://getcomics.org/page/{page}/"
            html_txt = await _gc_get_text(url, params={"s": q}, cache_ttl=300)
            if not html_txt:
                break
            soup = BeautifulSoup(html_txt, "html.parser")
            arts = soup.select("article")
            if not arts:
                break
            page_added = 0
            for art in arts:
                a = art.select_one("h1 a, h2 a, .post-title a")
                if not a:
                    continue
                title = html.unescape(a.get_text(" ", strip=True))
                href = a.get("href") or ""
                if not href.startswith("http") or href in seen_urls:
                    continue
                seen_urls.add(href)
                page_added += 1
                ex_text = art.get_text(" ", strip=True)
                size_m = re.search(r"Size\s*:\s*([0-9.]+\s*[KMGT]?B)", ex_text, re.I)
                size_str = size_m.group(1) if size_m else ""
                size_bytes = _parse_size_to_bytes(size_str)
                excerpt_el = art.select_one(".post-excerpt, p")
                desc = html.unescape(excerpt_el.get_text(" ", strip=True))[:180] if excerpt_el else ""
                time_el = art.select_one("time")
                pub_date = time_el.get("datetime") if time_el else ""
                out.append(
                    {
                        "guid": f"gc:{href}",
                        "title": title,
                        "description": desc,
                        "indexer": "GetComics (DDL)",
                        "protocol": "ddl",
                        "size": size_bytes,
                        "sizeLabel": size_str or "Direct",
                        "seeders": None,
                        "leechers": None,
                        "publishDate": pub_date,
                        "downloadUrl": href,
                        "magnetUrl": None,
                        "infoUrl": href,
                        "format": detect_comic_format(title),
                    }
                )
            if len(arts) < 10 or page_added == 0:
                break
        return out

    results = await _fetch_pages(query)
    if not results:
        broader = re.sub(r"\s+#?\d+\s*$", "", query).strip()
        if broader and broader != query:
            results = await _fetch_pages(broader)
    return results


def _parse_size_to_bytes(s: str) -> int:
    if not s:
        return 0
    m = re.match(r"([0-9.]+)\s*([KMGT]?)B", s.strip(), re.I)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}.get(unit, 1)
    return int(val * mult)


async def search_prowlarr(query: str, year: Optional[int] = None) -> List[Dict[str, Any]]:
    p = get_prowlarr_info()
    if not p:
        return []

    clean_q = _search_friendly_title(query)
    hdr = {"X-Api-Key": p["apikey"]}

    async def _run_q(params: Dict[str, Any]) -> List[Dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.get(f"{p['url']}/api/v1/search", params=params, headers=hdr)
                if r.status_code == 200:
                    return r.json()
        except Exception:
            pass
        return []

    queries = [
        {"query": clean_q, "categories": [7030, 7020, 7000], "type": "search"},
        {"query": f"{clean_q} cbz", "type": "search"},
        {"query": f"{clean_q} comic", "type": "search"},
        {"query": f"{clean_q} cbr", "type": "search"},
    ]
    if year and str(year) not in clean_q:
        queries.append({"query": f"{clean_q} {year}", "categories": [7030, 7020, 7000], "type": "search"})

    batches = await asyncio.gather(*[_run_q(q) for q in queries])

    seen = set()
    results = []
    for batch in batches:
        for item in batch[:60]:
            title = html.unescape(item.get("title") or "").strip()
            if not title:
                continue
            if VIDEO_JUNK_RE.search(title) and not COMIC_POSITIVE_RE.search(title):
                continue
            ih = (item.get("infoHash") or "").lower()
            dedup_key = ih or (item.get("guid") or "") or f"{title.lower()}|{item.get('size', 0)}"
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            results.append(
                {
                    "guid": item.get("guid") or item.get("downloadUrl") or item.get("magnetUrl") or dedup_key,
                    "infoHash": ih,
                    "title": title,
                    "indexer": f"{item.get('indexer', 'Prowlarr')} (Prowlarr)",
                    "protocol": item.get("protocol") or "torrent",
                    "size": int(item.get("size") or 0),
                    "sizeLabel": None,
                    "seeders": item.get("seeders"),
                    "leechers": item.get("leechers"),
                    "publishDate": item.get("publishDate") or "",
                    "downloadUrl": item.get("downloadUrl") or "",
                    "magnetUrl": item.get("magnetUrl") or "",
                    "infoUrl": item.get("infoUrl") or "",
                    "format": detect_comic_format(title),
                }
            )

    results.sort(key=lambda x: (x.get("seeders") or 0, x.get("size") or 0), reverse=True)
    return results[:120]


@app.get("/api/v1/release")
async def interactive_search(
    query: str = Query(..., min_length=1),
    comicId: Optional[str] = None,
    language: str = Query(default="english"),
):
    ctx = _get_series_context(comicId) if comicId else {}
    q_title, q_year = _split_query_and_year(query)
    target_series = ctx.get("title") or re.sub(r"\s+#?\d+\s*$", "", q_title).strip()
    series_year = q_year or ctx.get("year")
    end_year = ctx.get("endYear") if (ctx and not q_year) else series_year
    known_subs = _extract_known_subtitles(ctx.get("description") or "")
    blocklisted = _get_blocklisted_hashes()

    friendly_q = _search_friendly_title(q_title)
    gc_calls = [search_getcomics(friendly_q)]
    if series_year:
        gc_calls.append(search_getcomics(f"{friendly_q} {series_year}", max_pages=2))

    prowlarr_res, *gc_batches = await asyncio.gather(
        search_prowlarr(friendly_q, year=series_year),
        *gc_calls,
    )
    gc_res = []
    seen_gc = set()
    for b in gc_batches:
        for item in b:
            u = item.get("downloadUrl") or item.get("guid")
            if u and u not in seen_gc:
                seen_gc.add(u)
                gc_res.append(item)
    combined = gc_res + prowlarr_res

    min_seeds = _effective_min_seeds()
    filtered = []
    for r in combined:
        lang = _detect_comic_language(r["title"], description=r.get("description") or "")
        r["language"] = lang
        if not _matches_language_filter(lang, language):
            continue

        if _series_matches_title(target_series, r["title"], allow_tpb_subtitle=False):
            r["matchType"] = "exact"
        elif _series_matches_title(target_series, r["title"], allow_tpb_subtitle=True, known_subtitles=known_subs):
            r["matchType"] = "tpb"
        else:
            r["matchType"] = "other"

        r_years = _extract_years(r["title"])
        r["exactYearMatch"] = bool(series_year and r_years and (series_year in r_years or (min(r_years) <= series_year <= max(r_years))))
        r["yearWarning"] = bool(series_year and not _torrent_year_compatible(r["title"], series_year, end_year))
        r["blocklisted"] = bool((r.get("infoHash") or "").lower() in blocklisted)
        r["lowSeeds"] = bool(r.get("protocol") == "torrent" and (r.get("seeders") or 0) < min_seeds)
        filtered.append(r)

    rank_map = {"exact": 0, "tpb": 1, "other": 2}
    filtered.sort(
        key=lambda x: (
            rank_map.get(x.get("matchType", "other"), 2),
            0 if x.get("exactYearMatch") else (2 if x.get("yearWarning") else 1),
            1 if x.get("blocklisted") else 0,
            0 if (x.get("protocol") == "torrent" and not x.get("lowSeeds")) else (1 if x.get("protocol") == "ddl" else 2),
            -(x.get("seeders") or 0),
        )
    )
    exact_cnt = sum(1 for x in filtered if x["matchType"] in ("exact", "tpb") and not x.get("lowSeeds"))
    return {
        "query": query,
        "targetSeries": target_series,
        "seriesYear": series_year,
        "language": language,
        "minSeeds": min_seeds,
        "total": len(filtered),
        "exactCount": exact_cnt,
        "releases": filtered,
    }


class GrabReleaseRequest(BaseModel):
    protocol: str  # torrent | ddl
    title: str
    downloadUrl: Optional[str] = None
    magnetUrl: Optional[str] = None
    infoUrl: Optional[str] = None
    issueId: Optional[str] = None
    comicId: Optional[str] = None
    seeders: Optional[int] = None


@app.post("/api/v1/release/grab")
async def grab_release(req: GrabReleaseRequest):
    if req.protocol == "torrent" and req.seeders is not None and req.seeders < _effective_min_seeds():
        raise HTTPException(400, f"Blocked low-seed torrent ({req.seeders} seeds — minimum required is {_effective_min_seeds()}).")
    comic_id = req.comicId or None
    comic_name = None
    issue_label = "Pack"
    if req.issueId:
        irows = db_query("SELECT ComicID, ComicName, Issue_Number FROM issues WHERE IssueID = ?", (req.issueId,))
        if irows:
            comic_id = str(irows[0]["ComicID"])
            comic_name = irows[0]["ComicName"]
            issue_label = str(irows[0]["Issue_Number"])
    if comic_id and not comic_name:
        crows = db_query("SELECT ComicName FROM comics WHERE ComicID = ?", (comic_id,))
        if crows:
            comic_name = crows[0]["ComicName"]

    if req.protocol == "torrent":
        link = req.magnetUrl or req.downloadUrl
        if not link:
            raise HTTPException(400, "No magnet or torrent download URL provided")
        try:
            res = await send_torrent_to_qbittorrent(
                link=link,
                title=req.title,
                comic_id=comic_id,
                comic_name=comic_name,
                issue_ids=[req.issueId] if req.issueId else None,
                issue_label=issue_label,
                provider="Prowlarr (Interactive)",
            )
            if res.get("alreadyExists"):
                return {"success": True, "message": f"Already in qBittorrent: '{req.title}'"}
            return {"success": True, "message": f"Sent '{req.title}' to qBittorrent!"}
        except Exception as e:
            raise HTTPException(502, str(e))

    elif req.protocol == "ddl":
        page_url = req.downloadUrl or req.infoUrl
        if not page_url:
            raise HTTPException(400, "No GetComics URL provided")
        # Prevent duplicate concurrent DDL downloads for the exact same page URL
        if any(j.get("pageUrl") == page_url for j in _active_ddl_jobs.values()):
            return {"success": True, "message": f"Already downloading '{req.title}' (check Activity -> Queue)"}
        cp = read_mylar_config()
        ddl_dir = Path(cp.get("DDL", "ddl_location", fallback=DEFAULT_DDL_DIR).strip())
        ddl_dir.mkdir(parents=True, exist_ok=True)
        asyncio.create_task(
            _download_getcomics_ddl(
                page_url,
                req.title,
                ddl_dir,
                comic_id=comic_id,
                comic_name=comic_name,
                issue_ids=[req.issueId] if req.issueId else None,
            )
        )
        return {"success": True, "message": f"Started GetComics download for '{req.title}' (auto-imports to your Comics library)"}

    raise HTTPException(400, f"Unsupported protocol: {req.protocol}")


_active_ddl_jobs: Dict[str, Dict[str, Any]] = {}
_cancelled_ddl_jobs: set = set()


async def _download_getcomics_ddl(
    page_url: str,
    title: str,
    ddl_dir: Path,
    comic_id: Optional[str] = None,
    comic_name: Optional[str] = None,
    issue_ids: Optional[List[str]] = None,
):
    job_id = hashlib.md5(f"{page_url}{time.time()}".encode()).hexdigest()[:12]
    job = {
        "id": job_id,
        "comicId": comic_id,
        "pageUrl": page_url,
        "title": title,
        "protocol": "ddl",
        "indexer": "GetComics (DDL)",
        "status": "Queued...",
        "progress": 0.0,
        "size": 0,
        "downloaded": 0,
        "speed": 0,
        "eta": None,
    }
    _active_ddl_jobs[job_id] = job
    part_path = None
    dest = None
    try:
        async with _get_ddl_semaphore():
            if job_id in _cancelled_ddl_jobs:
                return
            job["status"] = "Resolving link..."
            info = await _inspect_getcomics_post(page_url)
            if job_id in _cancelled_ddl_jobs:
                return
            post_hint_text = info["text"]

            if info["magnet"]:
                job["status"] = "Sending to qBittorrent..."
                await send_torrent_to_qbittorrent(
                    link=info["magnet"],
                    title=title,
                    comic_id=comic_id,
                    comic_name=comic_name,
                    issue_ids=issue_ids,
                    provider="GetComics (Torrent)",
                )
                job["status"] = "Sent to qBittorrent"
                job["progress"] = 100.0
                return

            # Build ordered mirror list: Main Server (DOWNLOAD NOW) -> Pixeldrain direct API!
            mirror_urls: List[tuple[str, str]] = [("Main", u) for u in info["directLinks"]]
            for pu in info["pixeldrainLinks"]:
                mirror_urls.append(("Pixeldrain", pu))

            if not mirror_urls:
                job["status"] = "No direct link (open GetComics post)"
                return

            safe_name = re.sub(r'[<>:"/\\|?*]', "_", title).strip()[:120]
            downloaded = 0
            filename = f"{safe_name}.cbz"
            success_dl = False
            last_err = "Download failed"

            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                for m_label, m_url in mirror_urls:
                    if job_id in _cancelled_ddl_jobs:
                        return
                    try:
                        dl_url = m_url
                        if m_label == "Pixeldrain":
                            # Resolve GetComics /dls/ redirect to pixeldrain.com/u/<ID> -> /api/file/<ID>?download
                            pr = await client.get(m_url, headers=GC_UA)
                            pm = re.search(r"pixeldrain\.com/u/([A-Za-z0-9_-]+)", str(pr.url))
                            if not pm:
                                continue
                            dl_url = f"https://pixeldrain.com/api/file/{pm.group(1)}?download"

                        job["status"] = f"Downloading ({m_label})"
                        async with client.stream("GET", dl_url, headers=GC_UA, timeout=600.0) as stream:
                            if stream.status_code >= 400:
                                last_err = f"{m_label} HTTP {stream.status_code}"
                                continue
                            ctype = (stream.headers.get("content-type") or "").lower()
                            if "text/html" in ctype:
                                last_err = f"{m_label} returned HTML"
                                continue
                            total = int(stream.headers.get("content-length") or 0)
                            cd = stream.headers.get("content-disposition", "")
                            fn_m = re.search(r'filename="?([^";]+)"?', cd)
                            url_name = urllib.parse.unquote(Path(urllib.parse.urlparse(str(stream.url)).path).name)
                            if fn_m:
                                filename = fn_m.group(1).strip()
                            elif url_name and "." in url_name:
                                filename = url_name
                            else:
                                filename = f"{safe_name}.cbz"
                            filename = re.sub(r'[<>:"/\\|?*]', "_", filename).strip()
                            if not Path(filename).suffix:
                                filename += ".cbz"

                            dest = ddl_dir / filename
                            part_path = ddl_dir / f"{filename}.{job_id}.part"
                            job["size"] = total
                            downloaded = 0
                            t0 = time.time()
                            with open(part_path, "wb") as f:
                                async for chunk in stream.aiter_bytes(chunk_size=65536):
                                    if job_id in _cancelled_ddl_jobs:
                                        break
                                    f.write(chunk)
                                    downloaded += len(chunk)
                                    dt = max(0.1, time.time() - t0)
                                    job["downloaded"] = downloaded
                                    job["speed"] = int(downloaded / dt)
                                    if total > 0:
                                        job["progress"] = round(downloaded * 100.0 / total, 1)

                        if job_id in _cancelled_ddl_jobs:
                            if part_path and part_path.exists():
                                part_path.unlink(missing_ok=True)
                            return
                        if total > 0 and downloaded < total:
                            if part_path and part_path.exists():
                                part_path.unlink(missing_ok=True)
                            last_err = f"{m_label} truncated ({downloaded}/{total})"
                            continue
                        if downloaded < 10000:
                            if part_path and part_path.exists():
                                part_path.unlink(missing_ok=True)
                            last_err = f"{m_label} file too small"
                            continue

                        success_dl = True
                        break
                    except Exception as me:
                        if part_path and part_path.exists():
                            part_path.unlink(missing_ok=True)
                        last_err = f"{m_label}: {str(me)[:60]}"
                        continue

            if not success_dl or not part_path or not dest:
                job["status"] = f"Failed: {last_err}"
                return

            shutil.move(str(part_path), str(dest))
            part_path = None

            job["status"] = "Importing to Comics library..."
            job["progress"] = 100.0

            imported = await import_comic_path_to_library(
                dest,
                comic_id=comic_id,
                move_files=True,
                extra_hint_text=post_hint_text,
                explicit_issue_ids=issue_ids,
            )
            final_name = imported[0].name if imported else filename

            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            size_str = f"{round(downloaded / (1024*1024), 1)} MB" if downloaded else ""
            try:
                db_execute(
                    "INSERT INTO snatched (IssueID, ComicName, Issue_Number, Size, DateAdded, Status, FolderName, ComicID, Provider, Hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ((issue_ids[0] if issue_ids else (comic_id or job_id)), comic_name or title, "DDL", size_str, now_str, "Downloaded", final_name, comic_id or "", "GetComics (DDL)", ""),
                )
            except Exception:
                pass

            job["status"] = "Imported to Comics Library"
    except Exception as e:
        if part_path and part_path.exists():
            part_path.unlink(missing_ok=True)
        job["status"] = f"Error: {str(e)[:80]}"
    finally:
        if job_id in _cancelled_ddl_jobs:
            _cancelled_ddl_jobs.discard(job_id)
            _active_ddl_jobs.pop(job_id, None)
        else:
            await asyncio.sleep(45)
            _active_ddl_jobs.pop(job_id, None)


# ---------------------------------------------------------------------------
# Calendar, Activity (Queue / History / Blocklist), Wanted (Missing / Cutoff)
# ---------------------------------------------------------------------------

@app.get("/api/v1/calendar")
async def get_calendar():
    # Combine Mylar3's weekly pull-list + upcoming/recent issues from library
    weekly = db_query("SELECT * FROM weekly ORDER BY SHIPDATE DESC, PUBLISHER ASC, COMIC ASC LIMIT 400")
    issues = db_query(
        """
        SELECT i.IssueID, i.ComicID, i.ComicName, i.IssueName, i.Issue_Number,
               i.ReleaseDate, i.IssueDate, i.Status, c.ComicPublisher
        FROM issues i
        JOIN comics c ON c.ComicID = i.ComicID
        WHERE COALESCE(i.ReleaseDate, i.IssueDate, '') != ''
        ORDER BY COALESCE(i.ReleaseDate, i.IssueDate) DESC
        LIMIT 300
        """
    )
    events = []
    seen = set()
    for i in issues:
        dt = (i.get("ReleaseDate") or i.get("IssueDate") or "")[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", dt):
            continue
        key = (str(i["ComicID"]), str(i["Issue_Number"]), dt)
        seen.add(key)
        events.append(
            {
                "date": dt,
                "title": i.get("ComicName") or "",
                "issueNumber": str(i.get("Issue_Number") or ""),
                "issueTitle": i.get("IssueName") or "",
                "publisher": i.get("ComicPublisher") or "",
                "status": i.get("Status") or "Skipped",
                "comicId": str(i.get("ComicID") or ""),
                "issueId": str(i.get("IssueID") or ""),
                "inLibrary": True,
            }
        )
    for w in weekly:
        dt = (w.get("SHIPDATE") or "")[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", dt):
            continue
        cid = str(w.get("ComicID") or "")
        iss = str(w.get("ISSUE") or "")
        if cid and (cid, iss, dt) in seen:
            continue
        events.append(
            {
                "date": dt,
                "title": w.get("COMIC") or "",
                "issueNumber": iss,
                "issueTitle": "",
                "publisher": w.get("PUBLISHER") or "",
                "status": w.get("STATUS") or "Pull-List",
                "comicId": cid,
                "issueId": str(w.get("IssueID") or ""),
                "inLibrary": bool(cid and cid != "None"),
            }
        )
    return events


@app.get("/api/v1/queue")
async def get_queue():
    items = list(_active_ddl_jobs.values())
    cp = read_mylar_config()
    label = cp.get("qBittorrent", "qbittorrent_label", fallback="mylar").strip() or "mylar"
    try:
        client, host = await qb_client_session()
        try:
            r = await client.get(f"{host}/api/v2/torrents/info", params={"category": label})
            if r.status_code == 200:
                for t in r.json():
                    items.append(
                        {
                            "id": t.get("hash"),
                            "title": t.get("name"),
                            "protocol": "torrent",
                            "indexer": "qBittorrent",
                            "status": t.get("state"),
                            "progress": round(float(t.get("progress") or 0) * 100.0, 1),
                            "size": int(t.get("size") or 0),
                            "downloaded": int(t.get("completed") or 0),
                            "speed": int(t.get("dlspeed") or 0),
                            "eta": t.get("eta") if (t.get("eta") or 0) < 8640000 else None,
                            "seeds": t.get("num_seeds", 0),
                            "category": t.get("category", label),
                        }
                    )
        finally:
            await client.aclose()
    except Exception:
        pass
    return items


@app.delete("/api/v1/queue/{item_id}")
async def delete_queue_item(item_id: str, deleteFiles: bool = False):
    if item_id in _active_ddl_jobs:
        job = _active_ddl_jobs.pop(item_id, None)
        _cancelled_ddl_jobs.add(item_id)
        if job and job.get("comicId"):
            _reset_snatched_for_comic(str(job["comicId"]))
        return {"success": True}

    h = item_id.strip().lower()
    cid = _torrent_comic_map.pop(h, None)
    _stalled_first_seen.pop(h, None)
    if not cid:
        srows = db_query("SELECT ComicID FROM snatched WHERE lower(Hash) = ? ORDER BY rowid DESC LIMIT 1", (h,))
        if srows and srows[0].get("ComicID"):
            cid = str(srows[0]["ComicID"])

    client, host = await qb_client_session()
    try:
        r = await client.post(
            f"{host}/api/v2/torrents/delete",
            data={"hashes": item_id, "deleteFiles": "true" if deleteFiles else "false"},
        )
        r.raise_for_status()
        # Reset Snatched issues for this series back to Monitored if no other active torrent remains for it
        if cid:
            still_active = any(v == cid for v in _torrent_comic_map.values())
            if not still_active:
                _reset_snatched_for_comic(cid)
        return {"success": True}
    finally:
        await client.aclose()


@app.post("/api/v1/queue/{item_id}/blocklist-retry")
async def blocklist_and_retry_queue_item(item_id: str, title: str = Query(default="")):
    res = await _blocklist_dead_torrent_and_retry(item_id, title or item_id, auto_retry=True)
    return res


@app.post("/api/v1/queue/{item_id}/{action}")
async def queue_item_action(item_id: str, action: str):
    if action not in ("stop", "start", "pause", "resume"):
        raise HTTPException(400, "Invalid action")
    qb_action = "stop" if action in ("stop", "pause") else "start"
    client, host = await qb_client_session()
    try:
        r = await client.post(f"{host}/api/v2/torrents/{qb_action}", data={"hashes": item_id})
        if r.status_code == 404:
            # Fallback for older qBittorrent API
            old = "pause" if qb_action == "stop" else "resume"
            r = await client.post(f"{host}/api/v2/torrents/{old}", data={"hashes": item_id})
        return {"success": r.status_code < 400}
    finally:
        await client.aclose()


@app.get("/api/v1/history")
async def get_history():
    rows = db_query("SELECT * FROM snatched ORDER BY DateAdded DESC LIMIT 250")
    return [
        {
            "id": r.get("IssueID"),
            "comicId": r.get("ComicID"),
            "comicName": r.get("ComicName"),
            "issueNumber": r.get("Issue_Number"),
            "status": r.get("Status"),
            "provider": r.get("Provider") or "Unknown",
            "date": r.get("DateAdded") or "",
            "size": r.get("Size") or "",
            "folderName": r.get("FolderName") or "",
        }
        for r in rows
    ]


@app.get("/api/v1/blocklist")
async def get_blocklist():
    rows = db_query("SELECT * FROM failed ORDER BY DateFailed DESC LIMIT 200")
    return rows


@app.delete("/api/v1/blocklist")
async def clear_blocklist():
    db_execute("DELETE FROM failed")
    return {"success": True}


@app.get("/api/v1/wanted/missing")
async def get_wanted_missing():
    rows = db_query(
        """
        SELECT i.IssueID, i.ComicID, i.ComicName, i.IssueName, i.Issue_Number,
               i.ReleaseDate, i.IssueDate, i.Status, c.ComicYear, c.ComicPublisher
        FROM issues i
        JOIN comics c ON c.ComicID = i.ComicID
        WHERE lower(i.Status) = 'wanted'
        ORDER BY COALESCE(i.ReleaseDate, i.IssueDate, '') DESC, i.ComicName ASC
        """
    )
    return [
        {
            "id": str(r["IssueID"]),
            "comicId": str(r["ComicID"]),
            "comicName": r["ComicName"],
            "year": r.get("ComicYear") or "",
            "publisher": r.get("ComicPublisher") or "",
            "issueNumber": str(r.get("Issue_Number") or ""),
            "title": r.get("IssueName") or f"Issue #{r.get('Issue_Number')}",
            "releaseDate": r.get("ReleaseDate") or r.get("IssueDate") or "",
            "status": r.get("Status") or "Wanted",
        }
        for r in rows
    ]


@app.get("/api/v1/wanted/cutoff")
async def get_wanted_cutoff():
    # Show downloaded issues that are not CBZ (e.g. CBR/PDF) so user can upgrade/convert
    rows = db_query(
        """
        SELECT i.IssueID, i.ComicID, i.ComicName, i.IssueName, i.Issue_Number,
               i.ReleaseDate, i.Status, i.Location, i.ComicSize
        FROM issues i
        WHERE lower(i.Status) IN ('downloaded', 'archived')
          AND i.Location IS NOT NULL
          AND lower(i.Location) NOT LIKE '%.cbz'
        ORDER BY i.ComicName ASC
        """
    )
    return [
        {
            "id": str(r["IssueID"]),
            "comicId": str(r["ComicID"]),
            "comicName": r["ComicName"],
            "issueNumber": str(r.get("Issue_Number") or ""),
            "title": r.get("IssueName") or f"Issue #{r.get('Issue_Number')}",
            "releaseDate": r.get("ReleaseDate") or "",
            "location": r.get("Location") or "",
            "format": Path(r.get("Location") or "").suffix.lstrip(".").upper() or "UNKNOWN",
            "size": int(r.get("ComicSize") or 0),
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Settings (Media Management, Profiles, Indexers, Download Clients, Connect, Metadata, General)
# ---------------------------------------------------------------------------

def parse_extra_torznabs(raw: str) -> List[Dict[str, Any]]:
    if not raw or raw.strip() == "" or raw.strip().lower() == "none":
        return []
    parts = [p.strip() for p in raw.split(",")]
    providers = []
    # Mylar3 stores groups of 7 values: name, host, verify, apikey, category, enabled, id
    for i in range(0, len(parts) - 6, 7):
        providers.append(
            {
                "name": parts[i],
                "host": parts[i + 1],
                "verify": parts[i + 2] == "1",
                "categories": parts[i + 4],
                "enabled": parts[i + 5] == "1",
                "id": parts[i + 6],
            }
        )
    return providers


@app.get("/api/v1/settings")
async def get_settings():
    cp = read_mylar_config()
    extra = read_extra_config()
    dest = cp.get("General", "destination_dir", fallback=DEFAULT_COMICS_DIR)
    root_folders = extra.get("root_folders") or [dest]
    if dest and dest not in root_folders:
        root_folders.insert(0, dest)

    rf_info = []
    for rf in root_folders:
        free = 0
        try:
            free = shutil.disk_usage(rf if os.path.exists(rf) else Path(rf).drive + "\\").free
        except Exception:
            pass
        rf_info.append({"path": rf, "freeSpace": free, "accessible": os.path.isdir(rf)})

    prowlarr = get_prowlarr_info()
    torznabs = parse_extra_torznabs(cp.get("Torznab", "extra_torznabs", fallback=""))

    return {
        "mediaManagement": {
            "destinationDir": dest,
            "rootFolders": rf_info,
            "folderFormat": cp.get("General", "folder_format", fallback="$Series ($Year)"),
            "fileFormat": cp.get("General", "file_format", fallback="$Series $Annual $Issue ($Year)"),
            "createFolders": cp.getboolean("General", "create_folders", fallback=True),
            "renameFiles": cp.getboolean("General", "rename_files", fallback=True),
            "moveFiles": cp.getboolean("General", "move_files", fallback=True),
            "postProcessing": cp.getboolean("PostProcess", "post_processing", fallback=True),
            "fileOpts": cp.get("PostProcess", "file_opts", fallback="copy"),
            "enableCheckFolder": cp.getboolean("PostProcess", "enable_check_folder", fallback=True),
            "checkFolder": cp.get("PostProcess", "check_folder", fallback=DEFAULT_DOWNLOADS_DIR),
            "downloadScanInterval": cp.getint("Scheduler", "download_scan_interval", fallback=5),
            "autowantAll": cp.getboolean("General", "autowant_all", fallback=False),
            "autowantUpcoming": cp.getboolean("General", "autowant_upcoming", fallback=True),
            "annualsOn": cp.getboolean("General", "annuals_on", fallback=True),
        },
        "profiles": {
            "ddlPreferUpscaled": cp.getboolean("DDL", "ddl_prefer_upscaled", fallback=True),
            "packPriority": cp.getboolean("DDL", "pack_priority", fallback=False),
            "minSeeds": _effective_min_seeds(cp),
            "ignoreSearchWords": cp.get("General", "ignore_search_words", fallback='[".exe", ".iso", "pdf-xpost", "pdf", "ebook"]'),
            "useMinSize": cp.getboolean("General", "use_minsize", fallback=False),
            "minSize": cp.get("General", "minsize", fallback=""),
            "useMaxSize": cp.getboolean("General", "use_maxsize", fallback=False),
            "maxSize": cp.get("General", "maxsize", fallback=""),
            "failedDownloadHandling": cp.getboolean("General", "failed_download_handling", fallback=True),
        },
        "indexers": {
            "prowlarrConnected": bool(prowlarr),
            "prowlarrUrl": prowlarr.get("url", "http://localhost:9696"),
            "enableTorznab": cp.getboolean("Torznab", "enable_torznab", fallback=True),
            "torznabs": torznabs,
            "enableDdl": cp.getboolean("DDL", "enable_ddl", fallback=True),
            "enableGetcomics": cp.getboolean("DDL", "enable_getcomics", fallback=True),
            "enableRss": cp.getboolean("General", "enable_rss", fallback=True),
            "rssInterval": cp.getint("Scheduler", "rss_checkinterval", fallback=20),
            "searchInterval": cp.getint("Scheduler", "search_interval", fallback=1440),
        },
        "downloadClients": {
            "enableTorrents": cp.getboolean("Torrents", "enable_torrents", fallback=True),
            "qbittorrentHost": cp.get("qBittorrent", "qbittorrent_host", fallback="http://localhost:8080"),
            "qbittorrentUsername": cp.get("qBittorrent", "qbittorrent_username", fallback=""),
            "qbittorrentPasswordSet": bool(cp.get("qBittorrent", "qbittorrent_password", fallback="").strip()),
            "qbittorrentLabel": cp.get("qBittorrent", "qbittorrent_label", fallback="mylar"),
            "qbittorrentFolder": cp.get("qBittorrent", "qbittorrent_folder", fallback=DEFAULT_DOWNLOADS_DIR),
            "qbittorrentLoadAction": cp.get("qBittorrent", "qbittorrent_loadaction", fallback="default"),
            "ddlLocation": cp.get("DDL", "ddl_location", fallback=DEFAULT_DDL_DIR),
        },
        "connect": {
            "jellyfinEnabled": extra.get("jellyfin_enabled", False),
            "jellyfinUrl": extra.get("jellyfin_url", "http://localhost:8096"),
            "jellyfinApiKeySet": bool(extra.get("jellyfin_apikey")),
            "discordEnabled": cp.getboolean("DISCORD", "discord_enabled", fallback=False),
            "discordWebhook": cp.get("DISCORD", "discord_webhook_url", fallback=""),
            "telegramEnabled": cp.getboolean("TELEGRAM", "telegram_enabled", fallback=False),
            "pushoverEnabled": cp.getboolean("PUSHOVER", "pushover_enabled", fallback=False),
            "gotifyEnabled": cp.getboolean("GOTIFY", "gotify_enabled", fallback=False),
        },
        "metadata": {
            "comicvineKeySet": bool(cp.get("CV", "comicvine_api", fallback="").strip() not in ("", "None")),
            "enableMeta": cp.getboolean("Metatagging", "enable_meta", fallback=True),
            "ctTagCr": cp.getboolean("Metatagging", "ct_tag_cr", fallback=True),
            "cbr2cbzOnly": cp.getboolean("Metatagging", "cbr2cbz_only", fallback=False),
            "unrarCmd": cp.get("Metatagging", "unrar_cmd", fallback=""),
            "comicCoverLocal": cp.getboolean("General", "comic_cover_local", fallback=True),
            "seriesMetadataLocal": cp.getboolean("General", "series_metadata_local", fallback=True),
        },
        "general": {
            "port": 8090,
            "enginePort": cp.getint("Interface", "http_port", fallback=8091),
            "apiKey": cp.get("API", "api_key", fallback=""),
            "logLevel": cp.getint("Logs", "log_level", fallback=1),
            "backupOnStart": cp.getboolean("General", "backup_on_start", fallback=False),
            "classicUiUrl": "http://localhost:8091",
        },
    }


@app.put("/api/v1/settings/{section}")
async def update_settings(section: str, payload: Dict[str, Any]):
    cp = read_mylar_config()
    extra = read_extra_config()

    def setv(sec: str, key: str, val: Any):
        if not cp.has_section(sec):
            cp.add_section(sec)
        cp.set(sec, key, str(val))

    if section == "mediaManagement":
        if "destinationDir" in payload:
            os.makedirs(payload["destinationDir"], exist_ok=True)
            setv("General", "destination_dir", payload["destinationDir"])
        if "folderFormat" in payload:
            setv("General", "folder_format", payload["folderFormat"])
        if "fileFormat" in payload:
            setv("General", "file_format", payload["fileFormat"])
        for k, sec, ck in [
            ("createFolders", "General", "create_folders"),
            ("renameFiles", "General", "rename_files"),
            ("moveFiles", "General", "move_files"),
            ("postProcessing", "PostProcess", "post_processing"),
            ("fileOpts", "PostProcess", "file_opts"),
            ("enableCheckFolder", "PostProcess", "enable_check_folder"),
            ("checkFolder", "PostProcess", "check_folder"),
            ("downloadScanInterval", "Scheduler", "download_scan_interval"),
            ("autowantAll", "General", "autowant_all"),
            ("autowantUpcoming", "General", "autowant_upcoming"),
            ("annualsOn", "General", "annuals_on"),
        ]:
            if k in payload:
                setv(sec, ck, payload[k])

    elif section == "profiles":
        for k, sec, ck in [
            ("ddlPreferUpscaled", "DDL", "ddl_prefer_upscaled"),
            ("packPriority", "DDL", "pack_priority"),
            ("minSeeds", "Torrents", "minseeds"),
            ("ignoreSearchWords", "General", "ignore_search_words"),
            ("useMinSize", "General", "use_minsize"),
            ("minSize", "General", "minsize"),
            ("useMaxSize", "General", "use_maxsize"),
            ("maxSize", "General", "maxsize"),
            ("failedDownloadHandling", "General", "failed_download_handling"),
        ]:
            if k in payload:
                setv(sec, ck, payload[k])

    elif section == "indexers":
        for k, sec, ck in [
            ("enableTorznab", "Torznab", "enable_torznab"),
            ("enableDdl", "DDL", "enable_ddl"),
            ("enableGetcomics", "DDL", "enable_getcomics"),
            ("enableRss", "General", "enable_rss"),
            ("rssInterval", "Scheduler", "rss_checkinterval"),
            ("searchInterval", "Scheduler", "search_interval"),
        ]:
            if k in payload:
                setv(sec, ck, payload[k])

    elif section == "downloadClients":
        for k, sec, ck in [
            ("enableTorrents", "Torrents", "enable_torrents"),
            ("qbittorrentHost", "qBittorrent", "qbittorrent_host"),
            ("qbittorrentUsername", "qBittorrent", "qbittorrent_username"),
            ("qbittorrentLabel", "qBittorrent", "qbittorrent_label"),
            ("qbittorrentFolder", "qBittorrent", "qbittorrent_folder"),
            ("qbittorrentLoadAction", "qBittorrent", "qbittorrent_loadaction"),
            ("ddlLocation", "DDL", "ddl_location"),
        ]:
            if k in payload:
                setv(sec, ck, payload[k])
        if payload.get("qbittorrentPassword"):
            setv("qBittorrent", "qbittorrent_password", payload["qbittorrentPassword"])

    elif section == "connect":
        if "jellyfinEnabled" in payload:
            extra["jellyfin_enabled"] = bool(payload["jellyfinEnabled"])
        if "jellyfinUrl" in payload:
            extra["jellyfin_url"] = payload["jellyfinUrl"].strip().rstrip("/")
        if payload.get("jellyfinApiKey"):
            extra["jellyfin_apikey"] = payload["jellyfinApiKey"].strip()
        if "discordEnabled" in payload:
            setv("DISCORD", "discord_enabled", bool(payload["discordEnabled"]))
        if "discordWebhook" in payload:
            setv("DISCORD", "discord_webhook_url", payload["discordWebhook"])
        write_extra_config(extra)

    elif section == "metadata":
        if payload.get("comicvineApi"):
            setv("CV", "comicvine_api", payload["comicvineApi"].strip())
        for k, sec, ck in [
            ("enableMeta", "Metatagging", "enable_meta"),
            ("ctTagCr", "Metatagging", "ct_tag_cr"),
            ("cbr2cbzOnly", "Metatagging", "cbr2cbz_only"),
            ("unrarCmd", "Metatagging", "unrar_cmd"),
            ("comicCoverLocal", "General", "comic_cover_local"),
            ("seriesMetadataLocal", "General", "series_metadata_local"),
        ]:
            if k in payload:
                setv(sec, ck, payload[k])

    elif section == "general":
        if "logLevel" in payload:
            setv("Logs", "log_level", int(payload["logLevel"]))
        if "backupOnStart" in payload:
            setv("General", "backup_on_start", bool(payload["backupOnStart"]))

    write_mylar_config(cp)
    return {"success": True, "message": "Settings saved (restart Mylar3 engine under System -> Tasks to apply core changes immediately)."}


@app.post("/api/v1/settings/test/qbittorrent")
async def test_qbittorrent():
    try:
        client, host = await qb_client_session()
        try:
            ver = (await client.get(f"{host}/api/v2/app/version")).text.strip()
            return {"success": True, "message": f"Connected to qBittorrent {ver} at {host}"}
        finally:
            await client.aclose()
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/v1/settings/sync/prowlarr")
async def sync_prowlarr():
    p = get_prowlarr_info()
    if not p:
        raise HTTPException(400, "Prowlarr config not found")
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(
            f"{p['url']}/api/v1/command",
            headers={"X-Api-Key": p["apikey"]},
            json={"name": "ApplicationIndexerSync"},
        )
        if r.status_code >= 400:
            raise HTTPException(502, f"Prowlarr sync failed: {r.text}")
    return {"success": True, "message": "Triggered Prowlarr indexer sync to Comicarr/Mylar3"}


@app.post("/api/v1/settings/test/jellyfin")
async def test_jellyfin(payload: Optional[Dict[str, Any]] = None):
    extra = read_extra_config()
    url = ((payload or {}).get("jellyfinUrl") or extra.get("jellyfin_url") or "http://localhost:8096").rstrip("/")
    key = (payload or {}).get("jellyfinApiKey") or extra.get("jellyfin_apikey") or ""
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.get(f"{url}/System/Info/Public")
        if r.status_code != 200:
            raise HTTPException(400, f"Jellyfin unreachable at {url}")
        info = r.json()
        if key:
            r2 = await client.post(f"{url}/Library/Refresh", headers={"X-Emby-Token": key})
            if r2.status_code >= 400:
                raise HTTPException(400, f"Jellyfin reachable ({info.get('Version')}), but API key rejected (HTTP {r2.status_code})")
            return {"success": True, "message": f"Connected to Jellyfin {info.get('Version')} & triggered library scan!"}
        return {"success": True, "message": f"Jellyfin {info.get('Version')} ({info.get('ServerName')}) is online! Add a Jellyfin API key to auto-trigger scans."}


# ---------------------------------------------------------------------------
# System: Status, Disk Space, Tasks, Backups, Logs
# ---------------------------------------------------------------------------

@app.get("/api/v1/system/status")
async def system_status():
    cp = read_mylar_config()
    health = []

    # 1. Mylar3 Engine
    engine_ok = False
    try:
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as client:
            r = await client.get(f"{MYLAR_ENGINE_URL}/")
            engine_ok = r.status_code < 400
    except Exception:
        pass
    if not engine_ok:
        health.append({"type": "error", "source": "Mylar3 Engine", "message": "Background Mylar3 engine on port 8091 is not responding."})

    # 2. ComicVine API Key
    cv = cp.get("CV", "comicvine_api", fallback="").strip()
    if not cv or cv.lower() == "none":
        health.append({"type": "error", "source": "ComicVine", "message": "No ComicVine API key configured. Go to Settings -> Metadata to add your free key."})

    # 3. qBittorrent
    qb_ver = None
    try:
        client, host = await qb_client_session()
        try:
            qb_ver = (await client.get(f"{host}/api/v2/app/version")).text.strip()
        finally:
            await client.aclose()
    except Exception as e:
        health.append({"type": "warning", "source": "qBittorrent", "message": f"Unable to connect to qBittorrent: {e}"})

    # 4. Prowlarr
    p = get_prowlarr_info()
    prowlarr_ok = False
    if p:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{p['url']}/api/v1/system/status", headers={"X-Api-Key": p["apikey"]})
                prowlarr_ok = r.status_code == 200
        except Exception:
            pass
    if not prowlarr_ok:
        health.append({"type": "warning", "source": "Prowlarr", "message": "Prowlarr on port 9696 is unreachable."})

    # 5. Comics Folder
    dest = cp.get("General", "destination_dir", fallback=DEFAULT_COMICS_DIR)
    if not os.path.isdir(dest):
        health.append({"type": "error", "source": "Root Folder", "message": f"Comics root folder missing: {dest}"})

    # Disk space across Windows drives
    disks = []
    for drv in ["C:\\", "D:\\", "E:\\", "F:\\"]:
        if os.path.exists(drv):
            try:
                u = shutil.disk_usage(drv)
                label = "Comics Library" if dest.upper().startswith(drv[0]) else ("Media" if drv.startswith("D") else "System")
                disks.append({"path": drv, "label": label, "freeSpace": u.free, "totalSpace": u.total})
            except Exception:
                pass

    counts = db_query(
        """
        SELECT (SELECT COUNT(*) FROM comics) as seriesCount,
               (SELECT COUNT(*) FROM issues) as issueCount,
               (SELECT COUNT(*) FROM issues WHERE lower(Status) IN ('downloaded','archived')) as downloadedCount,
               (SELECT COUNT(*) FROM issues WHERE lower(Status) = 'wanted') as wantedCount
        """
    )

    return {
        "appName": "Comicarr",
        "version": "0.0.1-beta (Mylar3 Engine)",
        "engineOnline": engine_ok,
        "qbittorrentVersion": qb_ver,
        "prowlarrOnline": prowlarr_ok,
        "pythonVersion": f"{os.sys.version_info.major}.{os.sys.version_info.minor}.{os.sys.version_info.micro}",
        "dataDir": str(DATA_DIR),
        "comicsDir": dest,
        "health": health,
        "disks": disks,
        "stats": counts[0] if counts else {},
    }


@app.get("/api/v1/system/tasks")
async def get_tasks():
    cp = read_mylar_config()
    return [
        {"id": "forceSearch", "name": "Search All Monitored Issues", "interval": f"{cp.getint('Scheduler', 'search_interval', fallback=1440)} min", "description": "Triggers Mylar3 to search Prowlarr & GetComics for all monitored missing issues."},
        {"id": "forceProcess", "name": "Post-Process Downloads Folder", "interval": f"{cp.getint('Scheduler', 'download_scan_interval', fallback=5)} min", "description": "Scans qBittorrent 'mylar' folder, tags ComicInfo.xml, renames and copies to Comics library."},
        {"id": "prowlarrSync", "name": "Sync Prowlarr Indexers", "interval": "On Demand", "description": "Pulls latest Torznab comic indexers from Prowlarr."},
        {"id": "jellyfinScan", "name": "Refresh Jellyfin Library", "interval": "On Demand", "description": "Triggers a Jellyfin library scan (requires Jellyfin API key in Settings -> Connect)."},
        {"id": "backupNow", "name": "Backup Database & Config", "interval": "Manual", "description": "Creates a timestamped ZIP backup of mylar.db and config.ini."},
        {"id": "restartEngine", "name": "Restart Mylar3 Engine", "interval": "Manual", "description": "Cleanly restarts the background Mylar3 engine to apply config changes."},
    ]


@app.post("/api/v1/system/tasks/{task_id}/run")
async def run_task(task_id: str):
    if task_id == "forceSearch":
        cids = [str(r["ComicID"]) for r in db_query("SELECT DISTINCT ComicID FROM issues WHERE lower(Status) = 'wanted'")]
        total_grabbed = 0
        for cid in cids:
            try:
                res = await smart_search_series(cid)
                total_grabbed += res.get("grabbed", 0)
            except Exception:
                pass
        return {"success": True, "message": f"Searched {len(cids)} monitored series — sent {total_grabbed} torrent(s) to qBittorrent."}
    elif task_id == "forceProcess":
        imp_cnt = await scan_and_import_completed_downloads()
        synced = 0
        for c in db_query("SELECT ComicID FROM comics"):
            synced += await asyncio.to_thread(sync_series_disk_files, str(c["ComicID"]))
        cp = read_mylar_config()
        folder = cp.get("PostProcess", "check_folder", fallback=DEFAULT_DOWNLOADS_DIR)
        try:
            await mylar_api("forceProcess", nzb_folder=folder)
        except Exception:
            pass
        return {"success": True, "message": f"Import & library scan complete — imported {imp_cnt} file(s), synced {synced} downloaded issue(s)."}
    elif task_id == "prowlarrSync":
        return await sync_prowlarr()
    elif task_id == "jellyfinScan":
        return await test_jellyfin()
    elif task_id == "backupNow":
        return await create_backup()
    elif task_id == "restartEngine":
        try:
            await mylar_api("restart")
        except Exception:
            pass
        return {"success": True, "message": "Mylar3 engine restart initiated."}
    raise HTTPException(404, f"Unknown task: {task_id}")


@app.get("/api/v1/system/backups")
async def list_backups():
    items = []
    if BACKUP_DIR.exists():
        for f in sorted(BACKUP_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if f.is_file():
                st = f.stat()
                items.append(
                    {
                        "name": f.name,
                        "size": st.st_size,
                        "time": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
    return items


@app.post("/api/v1/system/backups")
async def create_backup():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    zpath = BACKUP_DIR / f"comicarr_backup_{ts}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in [MYLAR_DB, CONFIG_INI, EXTRA_CFG]:
            if p.exists():
                zf.write(p, arcname=p.name)
    return {"success": True, "message": f"Created backup {zpath.name}", "name": zpath.name}


@app.get("/api/v1/system/logs")
async def get_logs(level: str = "ALL", limit: int = 200):
    log_file = LOGS_DIR / "mylar.log"
    if not log_file.exists():
        return []
    lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    entries = []
    pat = re.compile(r"^(\d{2}-[A-Za-z]{3}-\d{4}\s+\d{2}:\d{2}:\d{2})\s+-\s+(\w+)\s+::\s+([^:]+)\s*:\s*([^:]+)\s*:\s*(.*)$")
    for line in reversed(lines[-800:]):
        m = pat.match(line)
        if m:
            lvl = m.group(2).upper()
            if level != "ALL" and lvl != level.upper():
                continue
            entries.append(
                {
                    "time": m.group(1),
                    "level": lvl,
                    "logger": m.group(3).strip(),
                    "message": m.group(5).strip(),
                }
            )
            if len(entries) >= limit:
                break
    return entries


@app.delete("/api/v1/system/logs")
async def clear_logs():
    await mylar_api("clearLogs")
    return {"success": True}


# ---------------------------------------------------------------------------
# Serve Servarr SPA Static Files
# ---------------------------------------------------------------------------

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def serve_spa():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/{full_path:path}")
async def catch_all_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(404, "API endpoint not found")
    candidate = STATIC_DIR / full_path
    if candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(STATIC_DIR / "index.html")
