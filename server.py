#!/usr/bin/env python3
"""WaterMusic — "Music Shooter"-style party jukebox.

Guests join with a nickname and a room PIN or encrypted QR invitation. A YouTube
link adds a song; text searches YouTube. The big screen plays the previews
(youtube preview player, left) with the queue always live on the right.
An admin password gives remote control from any device.

Live updates over Server-Sent Events.
"""

import base64
import gzip
import hashlib
import json
import math
import os
import re
import secrets
import signal
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait
from functools import lru_cache
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Full, Queue

import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet, InvalidToken

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
ROOMS_FILE = BASE_DIR / "rooms.json"


def _watermusic_env(name: str, default: str = "") -> str:
    # Keep existing deployments working while their environment is migrated.
    return os.environ.get(f"WATERMUSIC_{name}", os.environ.get(f"WATERWEB_{name}", default))


HOST = _watermusic_env("HOST", "127.0.0.1")
PORT = int(_watermusic_env("PORT", "8080"))
PUBLIC_URL = _watermusic_env("PUBLIC_URL", f"http://localhost:{PORT}").rstrip("/")
_public_url = urllib.parse.urlsplit(PUBLIC_URL)
PUBLIC_ORIGIN = f"{_public_url.scheme}://{_public_url.netloc}"
BASE_PATH = _watermusic_env("BASE").rstrip("/")
YOUTUBE_API_KEY = _watermusic_env("YOUTUBE_API_KEY").strip()

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
LYRICS_CACHE = {}
LYRICS_CANDIDATES_CACHE = {}
LYRICS_CACHE_LOCK = threading.Lock()
LYRICS_CANDIDATES_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="lyrics-options")
LYRICS_CACHE_TTL = 6 * 60 * 60
LYRICS_CANDIDATES_CACHE_TTL = 30 * 60
LYRICS_MISS_CACHE_TTL = 2 * 60
LYRICS_UA = "WaterMusic/1.0 (https://github.com/Tonwalter888/WaterMusic)"

import lyrics_service as _lyrics_service
_lyrics_service.configure(sys.modules[__name__])
for _lyrics_name in dir(_lyrics_service):
    if _lyrics_name.startswith("_lyrics") or _lyrics_name in ("find_lyrics", "find_lyrics_candidates", "LYRICS_PROVIDERS"):
        globals()[_lyrics_name] = getattr(_lyrics_service, _lyrics_name)
del _lyrics_name

# อักขระที่ทำให้ลิงก์/QR พัง เวลาใส่ใน URL
NAME_BAD_RE = re.compile(r'[/\\?#%&=+:;@$^*"<>|{}\[\]`]')
MAX_QUEUE = 300
MAX_JSON_BYTES = 16 * 1024
GUEST_STALE = 75          # seconds until a guest is no longer counted online
HOST_TIMEOUT = 300        # close the room if the big screen is gone this long
ROOM_TTL_AFTER_CLOSE = 300
ROOMS_FORMAT = b"WaterMusic encrypted rooms v1\n"
HOST_COOKIE = "__Host-wmh"
ADMIN_COOKIE = "__Host-wma"
GUEST_COOKIE = "__Host-wmg"
LEGACY_GUEST_COOKIE = "wmg"
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{22,64}")
COOKIE_MAX_AGE = 14 * 86400

# ---------------- ความปลอดภัย: hash + กันเดาสุ่ม ----------------

def _hash_token(token: str) -> str:
    return hashlib.sha256(("wm.tok." + (token or "")).encode("utf-8")).hexdigest()


def _hash_password(password: str, salt: bytes | None = None) -> dict:
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, maxmem=2 ** 25)
    return {"salt": salt.hex(), "hash": key.hex()}


def _verify_password(password: str, saved) -> bool:
    try:
        if isinstance(saved, dict) and saved.get("salt") and saved.get("hash"):
            return secrets.compare_digest(_hash_password(password, bytes.fromhex(saved["salt"]))["hash"], saved["hash"])
    except (TypeError, ValueError):
        return False
    return False


def _sync_directory(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _load_cipher(suffix: str, create: bool = True) -> Fernet:
    state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "watermusic"
    key_file = state_dir / f"{_hash_token(str(BASE_DIR))[:16]}{suffix}"
    try:
        key = key_file.read_bytes()
    except FileNotFoundError:
        if not create:
            raise
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Publish a complete key atomically, without replacing another process's key.
        with tempfile.NamedTemporaryFile(dir=state_dir) as temp:
            temp.write(Fernet.generate_key())
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, key_file)
            except FileExistsError:
                pass
        _sync_directory(state_dir)
        key = key_file.read_bytes()
    # Windows uses ACLs for file access and Python's st_mode does not expose
    # Unix group/other permission bits there. Keep the strict mode-bit check
    # on POSIX, and let the Windows filesystem ACL enforce access on Windows.
    if os.name != "nt" and key_file.stat().st_mode & 0o077:
        raise PermissionError(f"WaterMusic key permissions must be private: {key_file}")
    return Fernet(key)


@lru_cache(maxsize=1)
def invite_cipher() -> Fernet:
    return _load_cipher(".key")


@lru_cache(maxsize=1)
def rooms_cipher() -> Fernet:
    try:
        with ROOMS_FILE.open("rb") as file:
            encrypted = file.read(len(ROOMS_FORMAT)) == ROOMS_FORMAT
    except FileNotFoundError:
        encrypted = False
    return _load_cipher(".rooms.key", create=not encrypted)


def invite_pin(invite: str) -> str:
    if not invite:
        return ""
    try:
        return invite_cipher().decrypt(invite.encode("ascii")).decode("ascii")
    except (InvalidToken, UnicodeError):
        return ""


def guest_nickname(body: dict) -> str:
    raw = body.get("nickname")
    nickname = _clean_str(raw, 25) if isinstance(raw, str) else ""
    if not 1 <= len(nickname) <= 24:
        raise ValueError("ใส่ชื่อเล่น 1–24 ตัวอักษร")
    return nickname


RATE_HITS: dict = {}
RATE_LOCK = threading.Lock()
RATE_WINDOW = 40.0
PASSWORD_WORK = threading.BoundedSemaphore(4)
SEARCH_WORK = threading.BoundedSemaphore(8)


def rate_limited(tag: str) -> bool:
    cutoff = time.monotonic() - RATE_WINDOW
    with RATE_LOCK:
        hits = [t for t in RATE_HITS.get(tag, []) if t > cutoff]
        if hits:
            RATE_HITS[tag] = hits
        else:
            RATE_HITS.pop(tag, None)
        return len(hits) >= 5


def rate_fail(tag: str) -> None:
    with RATE_LOCK:
        RATE_HITS.setdefault(tag, []).append(time.monotonic())


# --------------------------------------------------------------------------- #
# Rooms
# --------------------------------------------------------------------------- #

ROOMS = {}
LOCK = threading.Lock()


def room_key(name: str) -> str:
    # case-sensitive: เก็บชื่อตามที่พิมพ์ (ตัดเฉพาะช่องว่างหน้า-หลัง)
    return name.strip()[:40] if isinstance(name, str) else ""


def valid_name(name: str) -> bool:
    n = (name or "").strip()
    if not 1 <= len(n) <= 40:
        return False
    if NAME_BAD_RE.search(n):
        return False
    if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in n):
        return False
    if n.strip(".") == "":   # ".", ".." ฯลฯ
        return False
    return True


def new_room(key: str, password: dict) -> dict:
    return {
        "key": key,
        "password": password,
        "host_token_hash": "",   # เก็บเฉพาะค่า hash — ตัวจริงออกให้ตอน claim เท่านั้น
        "host_session": "",     # public generation ID; never authorizes without the cookie
        "host_expires_at": 0.0,
        "host_seen": time.time(),
        "queue": [],
        "now": None,
        "playing": False,
        "pos": 0.0,
        "at": time.time(),
        "dur": 0.0,
        "admins": {},
        "guest_invite": "",
        "guest_sessions": {},
        "seen": {},          # clientId -> last seen
        "seq": 0,
        "cmd_seq": 0,
        "cmd": None,
        "play_guard_until": 0.0,
        "playback_revision": 0,
        "last_skip": None,
        "accepting": True,
        "song_limit": 0,
        "fullscreen": False,
        "cond": threading.Condition(),
        "created_at": time.time(),
        "closed": None,
        "closed_at": None,
    }


def get_room(key: str):
    with LOCK:
        return ROOMS.get(room_key(key))


def get_or_die(key: str):
    room = get_room(key)
    if not room:
        raise RoomNotFound
    if room["closed"]:
        raise RoomClosed(room["closed"])
    return room


class RoomClosed(Exception):
    pass


class RoomNotFound(Exception):
    pass


class GuestJoinRequired(Exception):
    pass


class StaffRequired(Exception):
    pass


SAVE_TIMER = None
SAVE_LK = threading.Lock()
SAVE_FILE_LOCK = threading.Lock()


def schedule_save() -> None:
    """หน่วงการเขียนไฟล์ (อย่างน้อย ~5 วิ/ครั้ง) — เร็วขึ้นทุกคำสั่ง ข้อมูลยังปลอดภัย"""
    global SAVE_TIMER
    with SAVE_LK:
        if SAVE_TIMER is None:
            SAVE_TIMER = threading.Timer(5.0, _flush_save)
            SAVE_TIMER.daemon = True
            SAVE_TIMER.start()


def _flush_save() -> None:
    global SAVE_TIMER
    with SAVE_LK:
        SAVE_TIMER = None
    save_rooms()


def bump(room: dict) -> None:
    with room["cond"]:
        room["seq"] += 1
        room["cond"].notify_all()
    schedule_save()


def touch_guest(room: dict, client_id: str) -> None:
    if client_id:
        room["seen"][client_id] = time.time()


def guests_online(room: dict) -> int:
    now = time.time()
    return sum(1 for ts in room["seen"].values() if now - ts < GUEST_STALE)


def host_session_valid(room: dict) -> bool:
    return bool(room["host_token_hash"]) and time.time() < room["host_expires_at"]


def host_active(room: dict) -> bool:
    return host_session_valid(room) and (time.time() - room["host_seen"]) < 45


def effective_playing(room: dict) -> bool:
    """The clock only runs while the big screen really is playing (and reporting)."""
    if not room["playing"] or not room["now"]:
        return False
    if not host_active(room):
        return False
    # the big screen reports every few seconds — if reports stop, freeze the clock
    return (time.time() - float(room.get("at") or 0)) < 14


def decorated(item: dict, viewer: str) -> dict:
    return {
        "id": item["id"],
        "videoId": item["videoId"],
        "title": item["title"],
        "author": item["author"],
        "thumb": item["thumb"],
        "art": item.get("art") or item["thumb"],
        "duration": item["duration"],
        "nickname": item.get("nickname", ""),
        "mine": bool(viewer) and item.get("by") == viewer,
    }


def queued_by(room: dict, viewer: str) -> int:
    return sum(1 for item in room["queue"] if item.get("by") == viewer)


def public_state(room: dict, guest: dict | None = None) -> dict:
    viewer = guest["id"] if guest else ""
    queue = [decorated(i, viewer) for i in room["queue"]]
    return {
        "room": room["key"],
        "closed": room["closed"],
        "guests": guests_online(room),
        "hostActive": host_active(room),
        "nickname": guest["nickname"] if guest else "",
        "now": decorated(room["now"], viewer) if room["now"] else None,
        "queue": queue,
        "mine": queued_by(room, viewer),
        "playback": {
            "playing": effective_playing(room),
            "requestedPlaying": room["playing"],
            "revision": room["playback_revision"],
            "pos": room["pos"],
            "at": room["at"],
            "dur": room["dur"] or (room["now"] or {}).get("duration") or 0,
        },
        "cmd": {"action": room["cmd"], "seq": room["cmd_seq"]},
        "lastSkip": room.get("last_skip"),
        "accepting": room.get("accepting", True),
        "songLimit": room["song_limit"],
        "fullscreen": bool(room.get("fullscreen", False)),
        "seq": room["seq"],
    }


# ---- persistence (cheap: rooms survive a service restart) ------------------ #

def _dumpable():
    out = {}
    with LOCK:
        rooms = list(ROOMS.items())
    for key, room in rooms:
        with room["cond"]:
            snap = {k: v for k, v in room.items() if k != "cond"}
            snap["seen"] = {}
            snap["queue"] = [item.copy() for item in room["queue"]]
            snap["now"] = room["now"].copy() if room["now"] else None
            snap["admins"] = room["admins"].copy()
            snap["guest_sessions"] = {k: v.copy() for k, v in room["guest_sessions"].items()}
            out[key] = snap
    return out


def save_rooms(*, required: bool = False):
    try:
        with SAVE_FILE_LOCK:
            snapshot = json.dumps(_dumpable(), allow_nan=False).encode("utf-8")
            encrypted = rooms_cipher().encrypt(snapshot)
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=ROOMS_FILE.parent, delete=False) as file:
                    temp = Path(file.name)
                    file.write(ROOMS_FORMAT + encrypted)
                    file.flush()
                    os.fsync(file.fileno())
                temp.replace(ROOMS_FILE)
                _sync_directory(ROOMS_FILE.parent)
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        if required:
            raise
        traceback.print_exc()


def load_rooms():
    try:
        raw = ROOMS_FILE.read_bytes()
    except FileNotFoundError:
        return
    encrypted = raw.startswith(ROOMS_FORMAT)
    try:
        data = json.loads(rooms_cipher().decrypt(raw[len(ROOMS_FORMAT):]) if encrypted else raw)
        if not isinstance(data, dict):
            raise ValueError("expected a room map")
    except (InvalidToken, OSError, ValueError):
        raise RuntimeError(f"Unable to read room state at {ROOMS_FILE}; the file was left untouched.") from None
    migrated_at = time.time()
    for key, snap in data.items():
        password = snap.get("password", "")
        if isinstance(password, str):
            password = _hash_password(password)
        room = new_room(snap["key"], password)
        room.update({k: v for k, v in snap.items() if k not in ("cond",)})
        room["password"] = password
        room["seen"] = {}
        room.pop("host_token", None)
        if not encrypted:
            # Staff sign in again. Keep guest ownership and give the Host time to return.
            room["host_token_hash"] = ""
            room["host_session"] = ""
            room["host_expires_at"] = 0.0
            room["host_seen"] = migrated_at
            room["admins"] = {}
            for guest in room["guest_sessions"].values():
                guest["expires_at"] = migrated_at + COOKIE_MAX_AGE
                guest["legacy_cookie"] = True
        for item in room["queue"] + ([room["now"]] if room["now"] else []):
            item["thumb"] = youtube_thumbnail(item.get("thumb"), item["videoId"])
            item["art"] = youtube_thumbnail(item.get("art") or item["thumb"], item["videoId"])
        if room["closed"]:
            room["closed_at"] = room.get("closed_at") or time.time()
        ROOMS[key] = room
    if not encrypted:
        save_rooms(required=True)


# --------------------------------------------------------------------------- #
# YouTube helpers
# --------------------------------------------------------------------------- #

AGE_WORKERS = 14
AGE_POOL = ThreadPoolExecutor(max_workers=AGE_WORKERS, thread_name_prefix="youtube-age")
AGE_PENDING: dict[str, Future] = {}
AGE_CACHE: OrderedDict[str, tuple[bool | None, float]] = OrderedDict()
AGE_LOCK = threading.Lock()
AGE_API_WORK = threading.BoundedSemaphore(4)


def _text(node) -> str:
    if not node:
        return ""
    if isinstance(node, str):
        return node
    if "simpleText" in node:
        return node["simpleText"]
    if "runs" in node:
        return "".join(r.get("text", "") for r in node["runs"])
    return ""


def _dur_secs(text: str):
    text = (text or "").strip()
    if not text:
        return None
    parts = text.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    secs = 0
    for n in nums:
        secs = secs * 60 + n
    return secs or None


def yt_search(query: str, limit: int = 12) -> list:
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Cookie": "CONSENT=YES+1"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        html = resp.read().decode("utf-8", "replace")
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html)
    if not m:
        raise RuntimeError("could not parse YouTube results")
    data = json.loads(m.group(1))

    found, seen = [], set()

    def walk(node):
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            vr = node.get("videoRenderer")
            if isinstance(vr, dict):
                vid = vr.get("videoId")
                if isinstance(vid, str) and VIDEO_ID_RE.fullmatch(vid) and vid not in seen:
                    seen.add(vid)
                    thumbs = (vr.get("thumbnail") or {}).get("thumbnails") or []
                    thumb = (
                        thumbs[-1]["url"]
                        if thumbs
                        else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    )
                    if thumb.startswith("//"):
                        thumb = "https:" + thumb
                    thumb = youtube_thumbnail(thumb, vid)
                    art = re.sub(r"/[^/]+$", "/hqdefault.jpg", thumb)
                    found.append(
                        {
                            "videoId": vid,
                            "title": _text(vr.get("title")),
                            "author": _text(vr.get("ownerText"))
                            or _text(vr.get("longBylineText")),
                            "album": "",
                            "duration": _dur_secs(_text(vr.get("lengthText"))),
                            "art": art,
                            "thumb": thumb,
                        }
                    )
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found


def extract_video_id(url: str):
    url = (url or "").strip()
    if VIDEO_ID_RE.match(url):
        return url
    patterns = [
        r"(?:youtube\.com/watch\?(?:[^&\s]*&)*v=)([A-Za-z0-9_-]{11})",
        r"(?:youtu\.be/)([A-Za-z0-9_-]{11})",
        r"(?:youtube\.com/shorts/)([A-Za-z0-9_-]{11})",
        r"(?:youtube\.com/embed/)([A-Za-z0-9_-]{11})",
        r"(?:youtube\.com/live/)([A-Za-z0-9_-]{11})",
        r"(?:music\.youtube\.com/watch\?(?:[^&\s]*&)*v=)([A-Za-z0-9_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def _watch_details(video_id: str, *, timeout: float = 12) -> dict:
    url = f"https://www.youtube.com/watch?v={video_id}&hl=en"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip",
            "Cookie": "CONSENT=YES+1",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.headers.get("Content-Encoding") == "gzip":
            with gzip.GzipFile(fileobj=resp) as stream:
                raw = stream.read(2 * 1024 * 1024)
        else:
            raw = resp.read(2 * 1024 * 1024)
    html = raw.decode("utf-8", "replace")
    head = html.partition("</head>")[0]
    if re.search(r"""<meta\s+property=["']og:restrictions:age["']\s+content=["']18\+?["']""", head):
        return {"ageRestricted": True}
    _, marker, payload = html.partition("var ytInitialPlayerResponse = ")
    if not marker:
        return {}
    data, _ = json.JSONDecoder().raw_decode(payload.lstrip())
    if not isinstance(data, dict):
        return {}
    details = data.get("videoDetails") or {}
    if details.get("videoId", video_id) != video_id:
        return {}
    playback = data.get("playabilityStatus") or {}
    status = playback.get("status")
    reason = _text(playback.get("reason")).casefold()
    if (
        status in ("AGE_CHECK_REQUIRED", "AGE_VERIFICATION_REQUIRED")
        or playback.get("desktopLegacyAgeGateReason")
        or any(phrase in reason for phrase in ("confirm your age", "verify your age", "age-restricted", "age restricted"))
    ):
        return {"ageRestricted": True}
    thumbs = (details.get("thumbnail") or {}).get("thumbnails") or []
    secs = int(details.get("lengthSeconds") or 0)
    return {
        "ageRestricted": False if status == "OK" else None,
        "title": details.get("title", ""),
        "author": details.get("author", ""),
        "duration": None if secs == 0 or secs > 108000 else secs,
        "thumb": thumbs[-1].get("url", "") if thumbs else "",
    }


def _cached_age_ratings(video_ids: list[str]) -> dict[str, bool | None]:
    now = time.monotonic()
    with AGE_LOCK:
        return {
            vid: entry[0]
            for vid in video_ids
            if (entry := AGE_CACHE.get(vid)) and entry[1] > now
        }


def _store_age_ratings(ratings: dict[str, bool | None]) -> None:
    now = time.monotonic()
    with AGE_LOCK:
        for vid, rating in ratings.items():
            previous = AGE_CACHE.get(vid)
            if previous and previous[1] > now and (rating is None or previous[0] is True):
                continue
            AGE_CACHE[vid] = (rating, now + (30 if rating is None else 1800))
            AGE_CACHE.move_to_end(vid)
        while len(AGE_CACHE) > 1024:
            AGE_CACHE.popitem(last=False)


def _api_age_ratings(video_ids: list[str]) -> dict[str, bool]:
    if not video_ids or not YOUTUBE_API_KEY or not AGE_API_WORK.acquire(blocking=False):
        return {}
    try:
        params = urllib.parse.urlencode({
            "part": "contentDetails",
            "id": ",".join(video_ids),
            "fields": "items(id,contentDetails(duration,contentRating(ytRating)))",
        })
        req = urllib.request.Request(f"https://youtube.googleapis.com/youtube/v3/videos?{params}")
        req.add_unredirected_header("X-Goog-Api-Key", YOUTUBE_API_KEY)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read(64 * 1024))
        return {
            item["id"]: (item["contentDetails"].get("contentRating") or {}).get("ytRating") == "ytAgeRestricted"
            for item in data.get("items", [])
            if item.get("id") in video_ids and isinstance(item.get("contentDetails"), dict)
        }
    except (OSError, HTTPException, ValueError, AttributeError, TypeError):
        return {}
    finally:
        AGE_API_WORK.release()


def _probe_watch_age(video_id: str) -> None:
    try:
        details = _watch_details(video_id, timeout=2)
    except (OSError, HTTPException, EOFError, ValueError, AttributeError, TypeError):
        details = {}
    rating = details.pop("ageRestricted", None)
    _store_age_ratings({video_id: rating})
    if rating is False and details.get("title") and details.get("author") and not meta_cached(video_id):
        meta_store(video_id, {"videoId": video_id, **details})


def _forget_age_probe(video_id: str) -> None:
    with AGE_LOCK:
        AGE_PENDING.pop(video_id, None)


def _queue_age_probe(video_id: str, max_pending: int) -> Future | None:
    with AGE_LOCK:
        if video_id in AGE_PENDING:
            return AGE_PENDING[video_id]
        entry = AGE_CACHE.get(video_id)
        if (entry and entry[1] > time.monotonic()) or len(AGE_PENDING) >= max_pending:
            return None
        task = AGE_POOL.submit(_probe_watch_age, video_id)
        AGE_PENDING[video_id] = task
    task.add_done_callback(lambda _: _forget_age_probe(video_id))
    return task


def video_age_ratings(
    video_ids: list[str], *, watch_wait: float, reserved_slots: int = 0,
) -> dict[str, bool | None]:
    cached = _cached_age_ratings(video_ids)
    missing = [vid for vid in video_ids if vid not in cached]
    checked = _api_age_ratings(missing)
    _store_age_ratings(checked)
    # Public watch pages can confirm age gates when the API has no answer.
    max_pending = AGE_WORKERS - reserved_slots
    pending = [
        task for vid in missing
        if vid not in checked and (task := _queue_age_probe(vid, max_pending))
    ]
    if pending:
        wait(pending, timeout=watch_wait)
    return _cached_age_ratings(video_ids)


def link_item(video_id: str) -> dict:
    item = {
        "videoId": video_id,
        "title": "",
        "author": "",
        "duration": None,
        "thumb": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    }
    try:
        url = (
            "https://www.youtube.com/oembed?format=json&url="
            + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe="")
        )
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        item["title"] = data.get("title", "")
        item["author"] = data.get("author_name", "")
        if data.get("thumbnail_url"):
            item["thumb"] = data["thumbnail_url"]
    except Exception:  # noqa: BLE001
        pass

    if not item["title"] or not item["author"] or item["duration"] is None:
        try:
            details = _watch_details(video_id)
            rating = details.pop("ageRestricted", None)
            if rating is not None:
                _store_age_ratings({video_id: rating})
            for key, value in details.items():
                if value and not item.get(key):
                    item[key] = value
        except Exception:  # noqa: BLE001
            pass

    if not item["title"]:
        item["title"] = f"YouTube video {video_id}"
    item["thumb"] = youtube_thumbnail(item["thumb"], video_id)
    item["art"] = re.sub(
        r"/[^/]+$", "/hqdefault.jpg", item["thumb"].split("?")[0]
    )
    return item


# --------------------------------------------------------------------------- #
# Queue operations
# --------------------------------------------------------------------------- #


META_CACHE: dict = {}
META_LOCK = threading.Lock()
METADATA_JOBS = Queue(maxsize=MAX_QUEUE)


def meta_cached(vid: str):
    with META_LOCK:
        return META_CACHE.get(vid)


def meta_store(vid: str, info: dict) -> None:
    with META_LOCK:
        if len(META_CACHE) > 512:
            META_CACHE.clear()
        META_CACHE[vid] = info


def _clean_str(value, limit: int) -> str:
    s = "".join(ch for ch in str(value or "") if ch >= " " or ch == " ").strip()
    return s[:limit]


def _num_dur(value):
    try:
        n = int(float(value or 0))
    except (TypeError, ValueError, OverflowError):
        n = 0
    return n if 0 < n <= 86400 else None


def youtube_thumbnail(value, video_id: str) -> str:
    if isinstance(value, str) and len(value) <= 300:
        try:
            url = urllib.parse.urlsplit(value)
            host = url.hostname or ""
            if (
                url.scheme == "https"
                and url.username is None
                and url.port in (None, 443)
                and (host.endswith(".ytimg.com") or host == "img.youtube.com")
            ):
                return value
        except ValueError:
            pass
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def metadata_worker() -> None:
    while True:
        room, item = METADATA_JOBS.get()
        try:
            with room["cond"]:
                if room["now"] is not item and item not in room["queue"]:
                    continue
            vid = item["videoId"]
            info = meta_cached(vid) or link_item(vid)
            meta_store(vid, info)
            with room["cond"]:
                if room["now"] is not item and item not in room["queue"]:
                    continue
                item["title"] = info.get("title") or item["title"]
                item["author"] = info.get("author") or item["author"]
                item["thumb"] = info.get("thumb") or item["thumb"]
                item["art"] = info.get("art") or item["thumb"]
                if info.get("duration"):
                    item["duration"] = info["duration"]
                    if room["now"] is item:
                        room["dur"] = info["duration"]
                bump(room)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        finally:
            METADATA_JOBS.task_done()


def make_item(info: dict, guest: dict | None) -> dict:
    thumb = youtube_thumbnail(info.get("thumb"), info["videoId"])
    return {
        "id": secrets.token_urlsafe(6),
        "videoId": info["videoId"],
        "title": info["title"],
        "author": info.get("author", ""),
        "thumb": thumb,
        "art": youtube_thumbnail(info.get("art") or thumb, info["videoId"]),
        "duration": info.get("duration"),
        "by": guest["id"] if guest else "",
        "nickname": guest["nickname"] if guest else "",
        "at": time.time(),
    }


def advance(room: dict) -> None:
    room["play_guard_until"] = time.time() + 8
    if room["queue"]:
        room["now"] = room["queue"].pop(0)
        room["playing"] = True
        room["dur"] = room["now"].get("duration") or 0
    else:
        room["now"] = None
        room["playing"] = False
        room["dur"] = 0
    room["pos"] = 0.0
    room["at"] = time.time()


def close_room(room: dict, reason: str) -> str:
    with room["cond"]:
        if room["closed"]:
            return room["closed"]
        room["closed"] = reason
        room["closed_at"] = time.time()
        room["playing"] = False
        room["now"] = None
        room["queue"] = []
        room["guest_invite"] = ""
        room["guest_sessions"].clear()
        room["host_token_hash"] = ""
        room["host_session"] = ""
        room["host_expires_at"] = 0.0
        room["admins"].clear()
        room["seen"].clear()
        bump(room)
    return reason


def cleanup_worker():
    while True:
        time.sleep(20)
        now = time.time()
        cutoff = time.monotonic() - RATE_WINDOW
        with RATE_LOCK:
            for key, hits in list(RATE_HITS.items()):
                if hits[-1] <= cutoff:
                    del RATE_HITS[key]
        with LOCK:
            rooms = list(ROOMS.items())
        for key, room in rooms:
            try:
                if room["closed"]:
                    if room["closed_at"] and now - room["closed_at"] > ROOM_TTL_AFTER_CLOSE:
                        with LOCK:
                            if ROOMS.get(key) is room:
                                ROOMS.pop(key)
                        save_rooms()
                else:
                    with room["cond"]:
                        expired = room["host_seen"] and now - room["host_seen"] > HOST_TIMEOUT
                        if expired:
                            close_room(room, "timeout")
                        else:
                            room["admins"] = {
                                k: ts for k, ts in room["admins"].items() if now - ts < COOKIE_MAX_AGE
                            }
                            room["guest_sessions"] = {
                                k: guest for k, guest in room["guest_sessions"].items() if now < guest["expires_at"]
                            }
                            room["seen"] = {
                                k: ts for k, ts in room["seen"].items() if now - ts < GUEST_STALE
                            }
                    if expired:
                        save_rooms()
            except Exception:  # noqa: BLE001
                traceback.print_exc()


# --------------------------------------------------------------------------- #
# HTTP server
# --------------------------------------------------------------------------- #

STATIC = {
    "/": "index.html",
    "/index.html": "index.html",
    "/style.css": "style.css",
    "/landing.js": "landing.js",
    "/i18n.js": "i18n.js",
    "/guest.js": "guest.js",
    "/host.js": "host.js",
    "/song-limit.js": "song-limit.js",
    "/favicon.svg": "favicon.svg",
}

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}

PAGE_CSP = "; ".join((
    "default-src 'self'",
    "style-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))
THUMBNAIL_SOURCES = "https://*.ytimg.com https://img.youtube.com"
GUEST_CSP = f"{PAGE_CSP}; frame-src 'none'; img-src 'self' {THUMBNAIL_SOURCES}"
HOST_CSP = "; ".join((
    PAGE_CSP,
    "script-src 'self' https://www.youtube.com/iframe_api https://www.youtube.com/s/player/ https://s.ytimg.com/yts/jsbin/",
    f"img-src 'self' data: {THUMBNAIL_SOURCES}",
    "frame-src https://www.youtube.com",
    "connect-src 'self' https://www.youtube.com",
))


def reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WaterMusic"
    timeout = 20

    def log_message(self, fmt, *args):
        pass

    # ---- plumbing -------------------------------------------------------- #

    def _send(self, status: int, body: bytes, ctype: str, *, csp: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj, cookies=()) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        for c in cookies or ():
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(body)

    def _reject_post(self, status: int, error: str):
        # Do not interpret an unread or partially read body as another HTTP request.
        self.close_connection = True
        return self._json(status, {"error": error})

    def _same_origin_post(self) -> bool:
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return False
        origins = self.headers.get_all("Origin", [])
        if not origins or origins == [PUBLIC_ORIGIN]:
            return True
        # Standalone loopback development, with no proxy needed.
        host = self.headers.get("Host")
        port = self.server.server_port
        return (
            _public_url.scheme == "http"
            and _public_url.hostname in ("127.0.0.1", "localhost")
            and host in (f"127.0.0.1:{port}", f"localhost:{port}")
            and origins == [f"http://{host}"]
        )

    @staticmethod
    def _cookie_name(room_key_name: str, prefix: str) -> str:
        return prefix + "_" + hashlib.sha256(room_key_name.encode("utf-8")).hexdigest()[:12]

    def _cookie_token(self, room_key_name: str, prefix: str) -> str:
        name = self._cookie_name(room_key_name, prefix)
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name and TOKEN_RE.fullmatch(v):
                return v
        return ""

    def _cookie_key(self, room: dict, prefix: str) -> str:
        token = self._cookie_token(room["key"], prefix)
        return _hash_token(token) if token else ""

    def _is_host(self, room: dict, session: str | None = None) -> bool:
        return bool(
            host_session_valid(room)
            and (session is None or session == room["host_session"])
            and secrets.compare_digest(self._cookie_key(room, HOST_COOKIE), room["host_token_hash"])
        )

    @staticmethod
    def _admin_valid(room: dict, key: str) -> bool:
        issued = room["admins"].get(key)
        return issued is not None and time.time() - issued < COOKIE_MAX_AGE

    def _is_admin(self, room: dict) -> bool:
        return self._admin_valid(room, self._cookie_key(room, ADMIN_COOKIE))

    def _require_staff(self, room: dict, body: dict) -> None:
        role = body.get("role")
        if role == "host" and self._is_host(room, body.get("hostSession") or ""):
            return
        if role == "admin" and self._is_admin(room):
            return
        raise StaffRequired

    def _guest_key(self, room: dict) -> str:
        key = self._cookie_key(room, GUEST_COOKIE)
        if key:
            return key
        legacy = self._cookie_key(room, LEGACY_GUEST_COOKIE)
        guest = room["guest_sessions"].get(legacy)
        return legacy if guest and guest.get("legacy_cookie") else ""

    @staticmethod
    def _guest_session(room: dict, key: str) -> dict | None:
        guest = room["guest_sessions"].get(key)
        return guest if guest and time.time() < guest["expires_at"] else None

    def _guest(self, room: dict) -> dict | None:
        return self._guest_session(room, self._guest_key(room))

    def _room_participant(self, room: dict, body: dict) -> tuple[dict | None, bool]:
        if room["closed"]:
            raise RoomClosed(room["closed"])
        guest = self._guest(room)
        if body.get("role", "guest") != "guest":
            self._require_staff(room, body)
            return guest, True
        if not guest:
            raise GuestJoinRequired
        return guest, False

    @classmethod
    def _set_auth_cookie(cls, room_key_name: str, raw: str, prefix: str, max_age: int = COOKIE_MAX_AGE) -> str:
        name = cls._cookie_name(room_key_name, prefix)
        return (
            f"{name}={raw}; Path=/; Max-Age={max_age}; "
            "HttpOnly; Secure; SameSite=Strict"
        )

    # ---- GET ------------------------------------------------------------- #

    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = dict(urllib.parse.parse_qsl(parsed.query))

            if path == "/wm/health":
                return self._json(200, {"ok": True, "rooms": len(ROOMS)})
            if path == "/wm/qr.svg":
                return self._qr(query.get("data", ""))
            if path == "/wm/search":
                room = get_or_die(query.get("room", ""))
                with room["cond"]:
                    self._room_participant(room, {})
                if not SEARCH_WORK.acquire(blocking=False):
                    return self._json(503, {"error": "ลองอีกครั้งในอีกสักครู่"})
                try:
                    term = query.get("q", "").strip()[:200]
                    results = yt_search(term) if term else []
                    ratings = video_age_ratings(
                        [item["videoId"] for item in results], watch_wait=1.2, reserved_slots=2,
                    )
                    results = [item for item in results if ratings.get(item["videoId"]) is not True]
                    for item in results:
                        meta_store(item["videoId"], item)
                    return self._json(200, {"results": results})
                finally:
                    SEARCH_WORK.release()

            if path == "/wm/room":
                return self._room_state(get_or_die(query.get("room", "")), query.get("hostSession"))

            if path == "/wm/lyrics":
                room = get_room(query.get("room", ""))
                if not room:
                    return self._json(404, {"error": "ไม่พบห้อง"})
                if room["closed"]:
                    return self._json(410, {"error": "ห้องปิดแล้ว", "reason": room["closed"]})
                if not self._is_host(room, query.get("hostSession", "")):
                    return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                with room["cond"]:
                    current = dict(room["now"] or {})
                if not current.get("videoId"):
                    return self._json(200, {"lines": [], "source": "", "synced": False,
                                            "lookup": {"reason": "missing_video", "queries": []}})
                if query.get("sources") == "1":
                    candidates = find_lyrics_candidates(current, full=True)
                    cache_key = _lyrics_candidates_cache_key(current, full=True)
                    with LYRICS_CACHE_LOCK:
                        state = LYRICS_CANDIDATES_CACHE.get(cache_key)
                    complete = bool(state and len(state) > 2 and state[2])
                    pending = state[5] if state and len(state) > 5 else 0
                    return self._json(200, {"candidates": candidates,
                                            "lookup": {"complete": complete, "pending": pending}})
                result = find_lyrics(current)
                if result:
                    return self._json(200, result)
                cache_key = _lyrics_cache_key(current)
                with LYRICS_CACHE_LOCK:
                    state = LYRICS_CANDIDATES_CACHE.get(cache_key)
                failed = state[3] if state and len(state) > 3 else 0
                total = state[4] if state and len(state) > 4 else len(LYRICS_PROVIDERS)
                complete = bool(state and len(state) > 2 and state[2])
                reason = "all_sources_failed" if total and failed >= total else (
                    "sources_timed_out" if state and not complete else
                    "some_sources_failed" if failed else "no_synced_match")
                title, artist = _lyrics_metadata(current)
                return self._json(200, {"lines": [], "source": "", "synced": False,
                                        "lookup": {"reason": reason, "title": title, "artist": artist,
                                                   "queries": _lyrics_query_variants(current)[:3],
                                                   "pending": state[5] if state and len(state) > 5 else 0}})

            if path == "/wm/admin/check":
                room = get_room(query.get("room", ""))
                if room:
                    with room["cond"]:
                        if room["closed"]:
                            raise RoomClosed(room["closed"])
                        if self._is_admin(room):
                            return self._json(200, {"ok": True})
                return self._json(401, {"error": "โทเคนผู้ดูแลไม่ถูกต้อง"})

            if path == "/wm/host/check":
                room = get_or_die(query.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if not self._is_host(room, query.get("hostSession")):
                        return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                    room["host_seen"] = time.time()
                    state = {"ok": True, "cmdSeq": room["cmd_seq"], "hostSession": room["host_session"]}
                return self._json(200, state)

            if path == "/wm/events":
                room = get_or_die(query.get("room", ""))
                role = query.get("role", "guest")
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if role == "guest":
                        session_key = self._guest_key(room)
                        guest = self._guest_session(room, session_key)
                        if not guest:
                            raise GuestJoinRequired
                        touch_guest(room, guest["id"])
                        bump(room)
                    elif role == "host":
                        if not self._is_host(room, query.get("hostSession", "")):
                            return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                        session_key = room["host_token_hash"]
                        room["host_seen"] = time.time()
                    elif role == "admin":
                        session_key = self._cookie_key(room, ADMIN_COOKIE)
                        if not self._admin_valid(room, session_key):
                            return self._json(401, {"error": "โทเคนผู้ดูแลไม่ถูกต้อง"})
                    else:
                        return self._json(400, {"error": "ไม่รู้จักคำสั่งนี้"})
                return self._sse(room, role, session_key)

            if path.startswith("/r/"):
                return self._static("guest.html")
            if path.startswith("/host/"):
                return self._static("host.html")
            if path.startswith("/guide/"):
                name = path[len("/guide/") :]
                if re.fullmatch(r"[A-Za-z0-9._-]+", name or ""):
                    return self._static("guide/" + name)
                return self._send(404, b"not found", "text/plain")
            if path in STATIC:
                return self._static(STATIC[path])

            return self._json(404, {"error": "not found"})
        except RoomClosed as exc:
            return self._room_closed(str(exc))
        except GuestJoinRequired:
            return self._join_required()
        except RoomNotFound:
            return self._room_missing()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": "เกิดข้อผิดพลาด"})

    def do_POST(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            if not self._same_origin_post():
                return self._reject_post(403, "ไม่อนุญาตคำขอจากเว็บไซต์อื่น")
            if len(self.headers.get_all("Content-Type", [])) != 1 or self.headers.get_content_type() != "application/json":
                return self._reject_post(415, "กรุณาส่งข้อมูลแบบ JSON")
            lengths = self.headers.get_all("Content-Length", [])
            if (
                self.headers.get_all("Transfer-Encoding")
                or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,9}", lengths[0])
            ):
                return self._reject_post(400, "ข้อมูลคำขอไม่ถูกต้อง")
            length = int(lengths[0])
            if length > MAX_JSON_BYTES:
                return self._reject_post(413, "ข้อมูลคำขอใหญ่เกินไป")
            try:
                payload = self.rfile.read(length)
                if len(payload) != length:
                    raise ValueError("incomplete body")
                body = json.loads(payload.decode("utf-8"), parse_constant=reject_json_constant) if payload else {}
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
            except (ValueError, RecursionError, TimeoutError):
                return self._reject_post(400, "ข้อมูลคำขอไม่ถูกต้อง")
            if path == "/wm/guest/join":
                return self._join_guest(get_or_die(body.get("room", "")), body)
            if path == "/wm/guest/nickname":
                return self._rename_guest(get_or_die(body.get("room", "")), body)
            if path == "/wm/guest/leave":
                return self._leave_guest(room_key(body.get("room", "")))

            if path == "/wm/add":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    _, staff = self._room_participant(room, body)
                if not room.get("accepting", True) and not staff:
                    return self._json(403, {"error": "ห้องปิดรับเพลงชั่วคราว"})
                if body.get("url"):
                    vid = extract_video_id(body["url"]) if isinstance(body["url"], str) else None
                    if not vid:
                        return self._json(400, {"error": "ไม่รู้จักลิงก์ YouTube นี้"})
                elif isinstance(body.get("videoId"), str) and VIDEO_ID_RE.fullmatch(body["videoId"]):
                    vid = body["videoId"]
                else:
                    return self._json(400, {"error": "ไม่มีเพลงให้เพิ่ม"})
                if video_age_ratings([vid], watch_wait=2).get(vid) is True:
                    return self._json(422, {
                        "error": "ไม่สามารถเพิ่มวิดีโอนี้ได้ เนื่องจากถูกจำกัดอายุ",
                        "code": "age_restricted",
                    })
                # Search and metadata workers populate this cache with YouTube data.
                cached = meta_cached(vid)
                info = cached or {
                    "videoId": vid,
                    "title": _clean_str(body.get("title"), 200) or f"YouTube video {vid}",
                    "author": _clean_str(body.get("author"), 100),
                    "duration": _num_dur(body.get("duration")),
                    "thumb": body.get("thumb"),
                }
                with room["cond"]:
                    # A guest may have left while the request was processing.
                    guest, staff = self._room_participant(room, body)
                    if not room.get("accepting", True) and not staff:
                        return self._json(403, {"error": "ห้องปิดรับเพลงชั่วคราว"})
                    if len(room["queue"]) >= MAX_QUEUE:
                        return self._json(413, {"error": "คิวเต็มแล้ว"})
                    viewer = guest["id"] if guest else ""
                    limit = room["song_limit"]
                    if not staff and limit and queued_by(room, viewer) >= limit:
                        return self._json(409, {"error": "คุณมีเพลงรอในคิวถึงลิมิตแล้ว"})
                    touch_guest(room, viewer)
                    item = make_item(info, guest)
                    pos = 0
                    if room["now"] is None and host_active(room) and not room["queue"]:
                        room["now"] = item
                        room["playing"] = True
                        room["pos"] = 0.0
                        room["at"] = time.time()
                        room["dur"] = item.get("duration") or 0
                    else:
                        room["queue"].append(item)
                        pos = len(room["queue"])
                    state_item = decorated(item, viewer)
                    bump(room)
                if not cached:
                    try:
                        METADATA_JOBS.put_nowait((room, item))
                    except Full:
                        pass
                return self._json(200, {"item": state_item, "pos": pos})

            if path == "/wm/remove":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    guest, staff = self._room_participant(room, body)
                    item_id = body.get("id", "")
                    idx = next((i for i, it in enumerate(room["queue"]) if it["id"] == item_id), None)
                    if idx is None:
                        return self._json(404, {"error": "ไม่พบเพลงนี้ในคิว"})
                    item = room["queue"][idx]
                    if not staff and guest["id"] != item.get("by"):
                        return self._json(403, {"error": "ลบได้เฉพาะเพลงของตัวเองเท่านั้น"})
                    room["queue"].pop(idx)
                    bump(room)
                    state = public_state(room, guest)
                return self._json(200, state)

            if path == "/wm/skip":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    guest, staff = self._room_participant(room, body)
                    now = room["now"]
                    if not now:
                        return self._json(400, {"error": "ยังไม่มีเพลงกำลังเล่นอยู่"})
                    if body.get("id") and body.get("id") != now["id"]:
                        return self._json(409, {"error": "เพลงนั้นไม่ได้กำลังเล่น"})
                    if not staff and guest["id"] != now.get("by"):
                        return self._json(
                            403, {"error": "ข้ามได้เฉพาะเจ้าของเพลง จอใหญ่ หรือผู้ดูแลเท่านั้น"}
                        )
                    advance(room)
                    bump(room)
                    state = public_state(room, guest)
                return self._json(200, state)

            if path in ("/wm/host/claim", "/wm/admin/login"):
                if not PASSWORD_WORK.acquire(blocking=False):
                    return self._json(503, {"error": "ลองอีกครั้งในอีกสักครู่"})
                try:
                    return self._claim_host(body) if path == "/wm/host/claim" else self._login_admin(body)
                finally:
                    PASSWORD_WORK.release()

            if path == "/wm/host/invite":
                return self._host_invite(get_or_die(body.get("room", "")), body.get("hostSession") or "")

            if path == "/wm/host/move":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    queue = room["queue"]
                    idx = next((i for i, it in enumerate(queue) if it["id"] == body.get("id")), None)
                    if idx is None:
                        return self._json(404, {"error": "ไม่พบเพลงนี้ในคิว"})
                    to = idx - 1 if body.get("to") == "up" else idx + 1
                    to = max(0, min(len(queue) - 1, to))
                    queue.insert(to, queue.pop(idx))
                    bump(room)
                return self._json(200, "ok")

            if path == "/wm/host/clear":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    room["queue"].clear()
                    bump(room)
                return self._json(200, "ok")

            if path == "/wm/host/pos":
                room = get_room(body.get("room", ""))
                if not room:
                    return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if not self._is_host(room, body.get("hostSession") or ""):
                        return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                    room["host_seen"] = time.time()
                    self._update_playback(room, body)
                return self._json(200, "ok")

            if path == "/wm/host/accepting":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    room["accepting"] = bool(body.get("on", True))
                    bump(room)
                return self._json(200, "ok")

            if path == "/wm/host/song-limit":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    limit = body.get("limit")
                    if type(limit) is not int or not 0 <= limit < 2**53:
                        raise ValueError("ใส่จำนวนเต็มตั้งแต่ 0 ขึ้นไป")
                    if limit != room["song_limit"]:
                        room["song_limit"] = limit
                        bump(room)
                    state = {"songLimit": limit, "seq": room["seq"]}
                save_rooms()
                return self._json(200, state)

            if path == "/wm/host/cmd":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    action = body.get("action", "")
                    if action not in ("toggle", "restart", "volup", "voldown", "fullscreen"):
                        return self._json(400, {"error": "ไม่รู้จักคำสั่งนี้"})
                    room["cmd"] = action
                    room["cmd_seq"] += 1
                    bump(room)
                return self._json(200, "ok")

            if path == "/wm/admin/logout":
                return self._logout_admin(room_key(body.get("room", "")))

            if path == "/wm/admin/close":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    close_room(room, "admin")
                save_rooms()
                return self._json(200, "ok")

            return self._json(404, {"error": "not found"})
        except RoomClosed as exc:
            return self._room_closed(str(exc))
        except GuestJoinRequired:
            return self._join_required()
        except StaffRequired:
            return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น", "code": "staff_required"})
        except RoomNotFound:
            return self._room_missing()
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": "เกิดข้อผิดพลาด"})

    # ---- helpers --------------------------------------------------------- #

    def _room_closed(self, reason: str):
        return self._json(410, {"error": "ห้องนี้ถูกปิดแล้ว", "reason": reason})

    def _join_required(self):
        return self._json(401, {"error": "กรุณาเข้าห้องก่อน", "code": "join_required"})

    def _room_missing(self):
        return self._json(404, {"error": "ไม่พบห้องชื่อนี้", "code": "room_missing"})

    def _room_state(self, room: dict, host_session: str | None):
        cookies = ()
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            if host_session is not None and not self._is_host(room, host_session):
                return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
            guest = self._guest(room)
            admin = self._is_admin(room)
            if not guest and not (admin or self._is_host(room)):
                raise GuestJoinRequired
            if guest:
                touch_guest(room, guest["id"])
                if guest.get("legacy_cookie"):
                    key = room["key"]
                    if self._cookie_token(key, GUEST_COOKIE):
                        # Confirm delivery before disabling the old cookie, so a retry keeps ownership.
                        guest.pop("legacy_cookie")
                        schedule_save()
                    else:
                        raw = self._cookie_token(key, LEGACY_GUEST_COOKIE)
                        lifetime = max(1, math.ceil(guest["expires_at"] - time.time()))
                        cookies = (
                            self._set_auth_cookie(key, raw, GUEST_COOKIE, max_age=lifetime),
                            self._set_auth_cookie(key, "", LEGACY_GUEST_COOKIE, max_age=0),
                        )
            state = public_state(room, guest)
            state["admin"] = admin
        return self._json(200, state, cookies=cookies)

    def _claim_host(self, body: dict):
        key = room_key(body.get("room", ""))
        password = body.get("password")
        if not valid_name(key):
            raise ValueError(
                "ชื่อห้องใช้ได้ 1-40 ตัวอักษร ห้ามมีอักขระพัง URL เช่น / ? # % & = + : ; \" < > | และห้ามเป็นจุดล้วน"
            )
        if not isinstance(password, str) or not password:
            raise ValueError("ต้องตั้งรหัสผ่าน")
        rate_tag = f"pw|{key}"
        raw = secrets.token_urlsafe(32)
        session = secrets.token_urlsafe(12)

        def assign(room: dict) -> dict:
            room["admins"].clear()
            room["host_token_hash"] = _hash_token(raw)
            room["host_session"] = session
            room["host_seen"] = time.time()
            room["host_expires_at"] = room["host_seen"] + COOKIE_MAX_AGE
            bump(room)
            return {"room": key, "cmdSeq": room["cmd_seq"], "hostSession": session}

        while True:
            room = get_room(key)
            created = room is None or bool(room["closed"])
            if created:
                candidate = new_room(key, _hash_password(password))
                with LOCK:
                    if ROOMS.get(key) is not room:
                        continue
                    reply = assign(candidate)
                    ROOMS[key] = candidate
                break
            with room["cond"]:
                if room["closed"]:
                    continue
                if rate_limited(rate_tag):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                if not _verify_password(password, room["password"]):
                    rate_fail(rate_tag)
                    return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
                if host_active(room) and body.get("force") is not True:
                    return self._json(409, {"error": "ห้องนี้มีจอใหญ่อยู่แล้ว"})
                reply = assign(room)
                break
        save_rooms()
        reply["created"] = created
        reply["joinUrl"] = f"{PUBLIC_URL}{BASE_PATH}/r/{urllib.parse.quote(key, safe='')}"
        return self._json(200, reply, cookies=[self._set_auth_cookie(key, raw, HOST_COOKIE)])

    def _login_admin(self, body: dict):
        room = get_or_die(body.get("room", ""))
        key = room["key"]
        rate_tag = f"pw|{key}"
        password = body.get("password")
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            if rate_limited(rate_tag):
                return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
            if not isinstance(password, str) or not _verify_password(password, room["password"]):
                rate_fail(rate_tag)
                return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
            raw = secrets.token_urlsafe(32)
            room["admins"].pop(self._cookie_key(room, ADMIN_COOKIE), None)
            room["admins"][_hash_token(raw)] = time.time()
            bump(room)
        save_rooms()
        return self._json(200, {"ok": True}, cookies=[self._set_auth_cookie(key, raw, ADMIN_COOKIE)])

    def _logout_admin(self, key: str):
        if not valid_name(key):
            raise RoomNotFound
        room = get_room(key)
        revoked = False
        if room:
            with room["cond"]:
                revoked = room["admins"].pop(self._cookie_key(room, ADMIN_COOKIE), None) is not None
                if revoked:
                    bump(room)
        if revoked:
            save_rooms()
        return self._json(200, "ok", cookies=[self._set_auth_cookie(key, "", ADMIN_COOKIE, max_age=0)])

    def _join_guest(self, room: dict, body: dict):
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            guest = self._guest(room)
            if guest:
                return self._json(200, {"nickname": guest["nickname"]})

            nickname = guest_nickname(body)
            stored_invite = room["guest_invite"]
            pin = invite_pin(stored_invite)
            invite = body.get("invite", "")
            if invite:
                if (
                    not pin
                    or not isinstance(invite, str)
                    or not invite.isascii()
                    or not secrets.compare_digest(invite, stored_invite)
                ):
                    return self._json(403, {"error": "คำเชิญไม่ถูกต้องหรือหมดอายุแล้ว", "code": "invalid_invite"})
            else:
                rate_tag = f"join|{_hash_token(stored_invite or room['key'])}"
                if rate_limited(rate_tag):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                entered_pin = body.get("pin", "")
                if (
                    not pin
                    or not isinstance(entered_pin, str)
                    or not re.fullmatch(r"[0-9]{6}", entered_pin)
                    or not secrets.compare_digest(entered_pin, pin)
                ):
                    rate_fail(rate_tag)
                    return self._json(403, {"error": "รหัสเข้าห้องไม่ถูกต้อง"})

            token = secrets.token_urlsafe(32)
            guest = {
                "id": secrets.token_urlsafe(12),
                "nickname": nickname,
                "expires_at": time.time() + COOKIE_MAX_AGE,
            }
            room["guest_sessions"][_hash_token(token)] = guest
            touch_guest(room, guest["id"])
            bump(room)
        save_rooms()
        return self._json(200, {"nickname": nickname}, cookies=[self._set_auth_cookie(room["key"], token, GUEST_COOKIE)])

    def _rename_guest(self, room: dict, body: dict):
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            guest = self._guest(room)
            if not guest:
                raise GuestJoinRequired
            nickname = guest_nickname(body)
            guest["nickname"] = nickname
            for item in room["queue"]:
                if item.get("by") == guest["id"]:
                    item["nickname"] = nickname
            if room["now"] and room["now"].get("by") == guest["id"]:
                room["now"]["nickname"] = nickname
            bump(room)
        save_rooms()
        return self._json(200, {"nickname": nickname})

    def _leave_guest(self, key: str):
        if not valid_name(key):
            raise RoomNotFound
        room = get_room(key)
        guest = None
        admin_revoked = False
        if room:
            with room["cond"]:
                guest = room["guest_sessions"].pop(self._guest_key(room), None)
                admin_revoked = room["admins"].pop(self._cookie_key(room, ADMIN_COOKIE), None) is not None
                if guest:
                    room["seen"].pop(guest["id"], None)
                if guest or admin_revoked:
                    bump(room)
        if guest or admin_revoked:
            save_rooms()
        cookies = [
            self._set_auth_cookie(key, "", prefix, max_age=0)
            for prefix in (GUEST_COOKIE, LEGACY_GUEST_COOKIE, ADMIN_COOKIE)
        ]
        return self._json(200, "ok", cookies=cookies)

    def _host_invite(self, room: dict, session: str):
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            if not self._is_host(room, session):
                return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
            invite = room["guest_invite"]
            pin = invite_pin(invite)
            created = not pin
            if created:
                pin = f"{secrets.randbelow(1_000_000):06d}"
                invite = invite_cipher().encrypt(pin.encode("ascii")).decode("ascii")
                room["guest_invite"] = invite
        if created:
            save_rooms()
        base = self.headers.get("Origin") or PUBLIC_ORIGIN
        url = f"{base}{BASE_PATH}/r/{urllib.parse.quote(room['key'], safe='')}#invite={invite}"
        qr = base64.b64encode(self._qr_svg(url)).decode("ascii")
        return self._json(200, {"pin": pin, "qr": qr})

    def _update_playback(self, room: dict, body: dict):
        now_id = (room["now"] or {}).get("id")
        sequenced = "revision" in body
        control = sequenced and "playing" in body
        revision = body.get("revision")
        if sequenced:
            if type(revision) is not int or revision < 0 or not body.get("id"):
                raise ValueError("ข้อมูลการเล่นไม่ถูกต้อง")
            if body["id"] != now_id:
                return  # A seek, pause, or end report arrived after the room moved on.
            current_revision = room["playback_revision"]
            if control and revision <= current_revision:
                return  # Late or repeated command.
            if not control and revision != current_revision:
                return  # Position sample from before a command, or before it arrived.

        try:
            position = float(body.get("pos") or 0)
            duration = float(body.get("dur") or 0)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("ข้อมูลการเล่นไม่ถูกต้อง") from None
        if not math.isfinite(position) or not math.isfinite(duration) or duration < 0:
            raise ValueError("ข้อมูลการเล่นไม่ถูกต้อง")

        snapshot = (room["playing"], room["fullscreen"], room.get("dur"), room.get("last_skip"), now_id)
        seek_jump = False
        if "pos" in body:
            incoming = max(0.0, position)
            expected = float(room.get("pos") or 0) + (
                (time.time() - float(room.get("at") or 0)) if room.get("playing") else 0.0
            )
            seek_jump = abs(incoming - expected) > 2.5
            room["pos"] = incoming
            room["at"] = time.time()
        if duration:
            room["dur"] = duration
        if "fullscreen" in body:
            room["fullscreen"] = bool(body["fullscreen"])
        if "playing" in body:
            playing = bool(body["playing"])
            # Older Host clients report transient pauses while the next video loads.
            guard = (
                not control
                and not playing
                and time.time() < float(room.get("play_guard_until") or 0)
                and position < 3
            )
            if not guard:
                room["playing"] = playing
            if control:
                room["playback_revision"] = revision
        if body.get("error") and room["now"]:
            room["last_skip"] = {"at": time.time()}
        if body.get("ended") and room["now"]:
            advance(room)
        current = (
            room["playing"],
            room["fullscreen"],
            room.get("dur"),
            room.get("last_skip"),
            (room["now"] or {}).get("id"),
        )
        if control or seek_jump or current != snapshot:
            bump(room)
        else:
            schedule_save()

    def _static(self, filename: str):
        file_path = PUBLIC_DIR / filename
        if not file_path.is_file():
            return self._send(404, b"not found", "text/plain")
        csp = ""
        if file_path.suffix == ".html":
            csp = HOST_CSP if filename == "host.html" else GUEST_CSP
        ctype = CONTENT_TYPES.get(file_path.suffix, "application/octet-stream")
        return self._send(200, file_path.read_bytes(), ctype, csp=csp)

    @staticmethod
    def _qr_svg(data: str) -> bytes:
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=4)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        return img.to_string()

    def _qr(self, data: str):
        data = (data or "").strip()[:600] or PUBLIC_URL
        return self._send(200, self._qr_svg(data), "image/svg+xml")

    def _sse(self, room: dict, role: str, session_key: str):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.wfile.write(b"retry: 2000\n\n")
        self.wfile.flush()

        cond = room["cond"]
        last_seq = -1
        last_admin = False
        admin_key = self._cookie_key(room, ADMIN_COOKIE) if role == "guest" else ""
        try:
            while True:
                payload = None
                with cond:
                    if not room["closed"] and room["seq"] == last_seq:
                        cond.wait(timeout=15)
                    closed = room["closed"]
                    if not closed:
                        guest = None
                        admin = False
                        if role == "host":
                            if not host_session_valid(room) or not secrets.compare_digest(session_key, room["host_token_hash"]):
                                return
                            room["host_seen"] = time.time()
                        elif role == "admin":
                            if not self._admin_valid(room, session_key):
                                return
                        else:
                            guest = self._guest_session(room, session_key)
                            if not guest:
                                return
                            touch_guest(room, guest["id"])
                            admin = self._admin_valid(room, admin_key)
                        if room["seq"] != last_seq or last_admin != admin:
                            last_seq = room["seq"]
                            last_admin = admin
                            state = public_state(room, guest)
                            if guest:
                                state["admin"] = admin
                            payload = json.dumps(state)
                if closed:
                    self.wfile.write(
                        b"event: closed\ndata: "
                        + json.dumps({"reason": closed}).encode()
                        + b"\n\n"
                    )
                    self.wfile.flush()
                    return
                if payload:
                    self.wfile.write(b"event: state\ndata: " + payload.encode("utf-8") + b"\n\n")
                else:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.close_connection = True


def main():
    def stop(_signum, _frame):
        raise KeyboardInterrupt

    with ThreadingHTTPServer((HOST, PORT), Handler) as server:
        invite_cipher()
        load_rooms()
        signal.signal(signal.SIGTERM, stop)
        threading.Thread(target=cleanup_worker, daemon=True).start()
        for _ in range(4):
            threading.Thread(target=metadata_worker, daemon=True).start()
        print(f"[waterweb] listening on http://{HOST}:{PORT}  (public: {PUBLIC_URL})")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            save_rooms(required=True)


if __name__ == "__main__":
    main()
