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
import http.client
import ipaddress
import json
import math
import os
import re
import secrets
import signal
import sys
import socket
import ssl
import tempfile
import threading
import time
import traceback
import urllib.parse
import zlib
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
PUBLIC_DIR_RESOLVED = PUBLIC_DIR.resolve()
ROOMS_FILE = BASE_DIR / "rooms.json"


def _watermusic_env(name: str, default: str = "") -> str:
    # Keep existing deployments working while their environment is migrated.
    return os.environ.get(f"WATERMUSIC_{name}", os.environ.get(f"WATERWEB_{name}", default))


HOST = _watermusic_env("HOST", "127.0.0.1")
PORT = int(_watermusic_env("PORT", "8080"))
PUBLIC_URL = _watermusic_env("PUBLIC_URL", f"http://localhost:{PORT}").rstrip("/")
_public_url = urllib.parse.urlsplit(PUBLIC_URL)
PUBLIC_ORIGIN = f"{_public_url.scheme}://{_public_url.netloc}"
IS_HTTPS_PUBLIC = _public_url.scheme == "https"
BASE_PATH = _watermusic_env("BASE").rstrip("/")
YOUTUBE_API_KEY = _watermusic_env("YOUTUBE_API_KEY").strip()
TRUST_PROXY = _watermusic_env("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes", "on")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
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
ROOM_NAME_RE = re.compile(r"^[A-Za-z0-9]{1,40}$")
CONTROL_OR_BIDI_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
THUMB_HOST_RE = re.compile(r"^(?:i[0-9]?\.ytimg\.com|img\.youtube\.com)$")
ISO_DUR_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
YT_CLIENT_VER_RE = re.compile(r'"(2\.\d{8}\.\d{2}\.\d{2})"')
YT_REMIX_VER_RE = re.compile(r'"(1\.\d{8}\.\d{2}\.\d{2})"')
YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
})
YT_ALLOWED_HOSTS = frozenset({"www.youtube.com", "music.youtube.com", "youtube.googleapis.com"})
YT_SEARCH_FIELDS = (
    "contents.twoColumnSearchResultsRenderer.primaryContents.sectionListRenderer."
    "contents.itemSectionRenderer.contents.videoRenderer"
    "(videoId,title,ownerText,longBylineText,lengthText,thumbnail)"
)
YT_PLAYER_FIELDS = (
    "playabilityStatus(status,reason,desktopLegacyAgeGateReason),"
    "videoDetails(videoId,title,author,lengthSeconds,thumbnail,isLive),"
    "microformat.playerMicroformatRenderer(isFamilySafe,category)"
)
YT_REMIX_CLIENT_VER = "1.20261213.16.00"
YT_REMIX_PLAYER_FIELDS = "videoDetails(videoId,musicVideoType)"
MUSIC_VIDEO_TYPES = frozenset({
    "MUSIC_VIDEO_TYPE_OMV",
    "MUSIC_VIDEO_TYPE_ATV",
    "MUSIC_VIDEO_TYPE_UGC",
    "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC",
    "MUSIC_VIDEO_TYPE_PRIVATELY_OWNED_TRACK",
    "MUSIC_VIDEO_TYPE_ATC",
    "MUSIC_VIDEO_TYPE_AUDIO_TRACK",
    "MUSIC_VIDEO_TYPE_AUDIO",
    "MUSIC_VIDEO_TYPE_LIVE",
})
MAX_QUEUE = 300
MAX_JSON_BYTES = 16 * 1024
MAX_URL_LENGTH = 4096
MAX_PASSWORD_CHARS = 1024
MAX_PASSWORD_BYTES = 4096
MAX_ROOMS = max(1, int(_watermusic_env("MAX_ROOMS", "200")))
MAX_ROOM_CREATES_PER_MIN = max(1, int(_watermusic_env("MAX_ROOM_CREATES_PER_MIN", "20")))
MAX_GUEST_SESSIONS = 500
MAX_GUEST_IDENTITIES = 1000
MAX_ADMINS = 32
MAX_REPLACED_SESSIONS = 64
MAX_SSE_TOTAL = max(16, int(_watermusic_env("MAX_SSE_TOTAL", "200")))
MAX_SSE_PER_ROOM = max(4, int(_watermusic_env("MAX_SSE_PER_ROOM", "80")))
MAX_SSE_PER_GUEST = 8
MAX_HTTP_WORKERS = max(32, int(_watermusic_env("MAX_HTTP_WORKERS", "384")))
GUEST_STALE = 75          # seconds until a guest is no longer counted online
HOST_TIMEOUT = 300        # close the room if the big screen is gone this long
ROOM_TTL_AFTER_CLOSE = 300
ROOMS_FORMAT = b"WaterMusic encrypted rooms v1\n"
HOST_COOKIE = "__Host-wmh"
ADMIN_COOKIE = "__Host-wma"
GUEST_COOKIE = "__Host-wmg"
GUEST_ID_COOKIE = "__Host-wmid"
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


RATE_HITS: OrderedDict[str, list[float]] = OrderedDict()
RATE_INFLIGHT: dict[str, int] = {}
RATE_LOCK = threading.Lock()
RATE_WINDOW = 40.0
RATE_MAX_WINDOW = 60.0
MAX_RATE_KEYS = 4096
PASSWORD_WORK = threading.BoundedSemaphore(4)
SEARCH_WORK = threading.BoundedSemaphore(12)


def _prune_rate_locked(tag: str, cutoff: float) -> list[float]:
    hits = [t for t in RATE_HITS.get(tag, []) if t > cutoff]
    if hits:
        RATE_HITS[tag] = hits
        RATE_HITS.move_to_end(tag)
    else:
        RATE_HITS.pop(tag, None)
    return hits


def _evict_rate_locked(now: float) -> None:
    checked = 0
    while len(RATE_HITS) > MAX_RATE_KEYS and checked < len(RATE_HITS):
        oldest_key, _ = next(iter(RATE_HITS.items()))
        if RATE_INFLIGHT.get(oldest_key):
            RATE_HITS.move_to_end(oldest_key)
            checked += 1
            continue
        RATE_HITS.popitem(last=False)


def rate_acquire(tag: str, *, limit: int = 5, window: float = RATE_WINDOW) -> bool:
    """Atomically reserve an auth attempt slot to prevent concurrent TOCTOU bypass."""
    now = time.monotonic()
    cutoff = now - window
    with RATE_LOCK:
        hits = _prune_rate_locked(tag, cutoff)
        inflight = RATE_INFLIGHT.get(tag, 0)
        if len(hits) + inflight >= limit:
            return False
        RATE_INFLIGHT[tag] = inflight + 1
        return True


def rate_release(tag: str, *, failed: bool = False, window: float = RATE_WINDOW) -> None:
    now = time.monotonic()
    cutoff = now - window
    with RATE_LOCK:
        inflight = RATE_INFLIGHT.get(tag, 0) - 1
        if inflight > 0:
            RATE_INFLIGHT[tag] = inflight
        else:
            RATE_INFLIGHT.pop(tag, None)
        if failed:
            hits = _prune_rate_locked(tag, cutoff)
            hits.append(now)
            RATE_HITS[tag] = hits
            RATE_HITS.move_to_end(tag)
            _evict_rate_locked(now)


def rate_check_and_hit(tag: str, *, limit: int, window: float) -> bool:
    """Sliding-window rate limiter; returns True when allowed and records the hit."""
    now = time.monotonic()
    cutoff = now - window
    with RATE_LOCK:
        hits = _prune_rate_locked(tag, cutoff)
        if len(hits) >= limit:
            return False
        hits.append(now)
        RATE_HITS[tag] = hits
        RATE_HITS.move_to_end(tag)
        _evict_rate_locked(now)
        return True


def _prune_room_maps(room: dict, now: float) -> None:
    admins = {k: ts for k, ts in room["admins"].items() if now - ts < COOKIE_MAX_AGE}
    if len(admins) > MAX_ADMINS:
        admins = dict(sorted(admins.items(), key=lambda kv: kv[1], reverse=True)[:MAX_ADMINS])
    room["admins"] = admins

    sessions = {k: g for k, g in room["guest_sessions"].items() if now < g["expires_at"]}
    if len(sessions) > MAX_GUEST_SESSIONS:
        sessions = dict(sorted(sessions.items(), key=lambda kv: kv[1]["expires_at"], reverse=True)[:MAX_GUEST_SESSIONS])
    room["guest_sessions"] = sessions

    room["seen"] = {k: ts for k, ts in room["seen"].items() if now - ts < GUEST_STALE}

    replaced = {k: ts for k, ts in room["same_device_replaced"].items() if now - ts < HOST_TIMEOUT}
    if len(replaced) > MAX_REPLACED_SESSIONS:
        replaced = dict(sorted(replaced.items(), key=lambda kv: kv[1], reverse=True)[:MAX_REPLACED_SESSIONS])
    room["same_device_replaced"] = replaced

    identities = room.get("guest_identities")
    devices = room.get("guest_devices")
    if (isinstance(identities, dict) and len(identities) > MAX_GUEST_IDENTITIES) or (
        isinstance(devices, dict) and len(devices) > MAX_GUEST_IDENTITIES
    ):
        active_ids = {g.get("id") for g in room["guest_sessions"].values()}
        active_ids.update(item.get("by") for item in room["queue"])
        if room["now"]:
            active_ids.add(room["now"].get("by"))
        active_ids.discard(None)
        active_ids.discard("")
        if isinstance(identities, dict) and len(identities) > MAX_GUEST_IDENTITIES:
            room["guest_identities"] = {nick: gid for nick, gid in identities.items() if gid in active_ids}
        if isinstance(devices, dict) and len(devices) > MAX_GUEST_IDENTITIES:
            pruned_devices = {h: d for h, d in devices.items() if d.get("id") in active_ids}
            if len(pruned_devices) > MAX_GUEST_IDENTITIES:
                pruned_devices = dict(list(pruned_devices.items())[-MAX_GUEST_IDENTITIES:])
            room["guest_devices"] = pruned_devices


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
    return ROOM_NAME_RE.fullmatch(n) is not None


def new_room(key: str, password: dict) -> dict:
    return {
        "key": key,
        "room_id": secrets.token_urlsafe(12),   # รอบการเปิดห้อง (เปลี่ยนเฉพาะตอนปิดแล้วสร้างใหม่)
        "password": password,
        "host_token_hash": "",   # เก็บเฉพาะค่า hash — ตัวจริงออกให้ตอน claim เท่านั้น
        "host_session": "",     # public generation ID; never authorizes without the cookie
        "host_expires_at": 0.0,
        "host_seen": time.time(),
        "same_device_replaced": {},  # แท็บเก่าจากเครื่องเดิมที่ถูกยึดต่อ (ในหน่วยความจำเท่านั้น)
        "queue": [],
        "now": None,
        "playing": False,
        "pos": 0.0,
        "at": time.time(),
        "dur": 0.0,
        "playback_reported_id": "",
        "admins": {},
        "guest_invite": "",
        "guest_sessions": {},
        "guest_devices": {},     # device_token_hash -> {"id", "nickname", "room_id"}
        "guest_identities": {},  # nickname -> guest_id ของรอบนี้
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


def _claim_nickname_locked(room: dict, guest_id: str, new_nickname: str, old_nickname: str = "") -> bool:
    identities = room.setdefault("guest_identities", {})
    owner = identities.get(new_nickname)
    if owner and owner != guest_id:
        return False
    if old_nickname and old_nickname != new_nickname and identities.get(old_nickname) == guest_id:
        identities.pop(old_nickname, None)
    identities[new_nickname] = guest_id
    return True


def _update_guest_songs_nickname_locked(room: dict, guest_id: str, nickname: str) -> None:
    for item in room["queue"]:
        if item.get("by") == guest_id:
            item["nickname"] = nickname
    if room["now"] and room["now"].get("by") == guest_id:
        room["now"]["nickname"] = nickname


def guests_online(room: dict, now: float | None = None) -> int:
    ts_now = time.time() if now is None else now
    return sum(1 for ts in room["seen"].values() if ts_now - ts < GUEST_STALE)


def host_session_valid(room: dict, now: float | None = None) -> bool:
    ts_now = time.time() if now is None else now
    return bool(room["host_token_hash"]) and ts_now < room["host_expires_at"]


def host_active(room: dict, now: float | None = None) -> bool:
    ts_now = time.time() if now is None else now
    return host_session_valid(room, ts_now) and (ts_now - room["host_seen"]) < 45


def effective_playing(room: dict, now: float | None = None) -> bool:
    """The clock only runs while the big screen really is playing (and reporting)."""
    if not room["playing"] or not room["now"]:
        return False
    ts_now = time.time() if now is None else now
    if not host_active(room, ts_now):
        return False
    if room.get("playback_reported_id") != room["now"].get("id"):
        return False
    # the big screen reports every few seconds — if reports stop, freeze the clock
    return (ts_now - float(room.get("at") or 0)) < 14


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
    ts_now = time.time()
    viewer = guest["id"] if guest else ""
    queue = [decorated(i, viewer) for i in room["queue"]]
    return {
        "room": room["key"],
        "roomId": room.get("room_id", ""),
        "closed": room["closed"],
        "guests": guests_online(room, ts_now),
        "hostActive": host_active(room, ts_now),
        "nickname": guest["nickname"] if guest else "",
        "now": decorated(room["now"], viewer) if room["now"] else None,
        "queue": queue,
        "mine": queued_by(room, viewer),
        "playback": {
            "playing": effective_playing(room, ts_now),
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
            snap = {k: v for k, v in room.items() if k not in ("cond", "same_device_replaced")}
            snap["seen"] = {}
            snap["queue"] = [item.copy() for item in room["queue"]]
            snap["now"] = room["now"].copy() if room["now"] else None
            snap["admins"] = room["admins"].copy()
            snap["guest_sessions"] = {k: v.copy() for k, v in room["guest_sessions"].items()}
            snap["guest_devices"] = {k: v.copy() for k, v in room.get("guest_devices", {}).items()}
            snap["guest_identities"] = room.get("guest_identities", {}).copy()
            out[key] = snap
    return out


def save_rooms(*, required: bool = False):
    try:
        with SAVE_FILE_LOCK:
            snapshot = json.dumps(_dumpable(), allow_nan=False, separators=(",", ":")).encode("utf-8")
            encrypted = rooms_cipher().encrypt(snapshot)
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=ROOMS_FILE.parent, delete=False) as file:
                    temp = Path(file.name)
                    if os.name == "posix":
                        os.chmod(temp, 0o600)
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
        room.update({k: v for k, v in snap.items() if k not in ("cond", "same_device_replaced")})
        room["password"] = password
        room["seen"] = {}
        room["same_device_replaced"] = {}
        if not room.get("room_id"):
            room["room_id"] = secrets.token_urlsafe(12)
        if not isinstance(room.get("guest_devices"), dict):
            room["guest_devices"] = {}
        if not isinstance(room.get("guest_identities"), dict):
            room["guest_identities"] = {}
        if not room["guest_identities"]:
            # สร้างตารางตัวตนจากเซสชันเดิมสำหรับข้อมูลเก่าที่ยังไม่เคยเก็บไว้
            for guest in room["guest_sessions"].values():
                nick = guest.get("nickname")
                gid = guest.get("id")
                if nick and gid:
                    room["guest_identities"].setdefault(str(nick), gid)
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
# YouTube helpers (pooled TLS keep-alive + InnerTube JSON + bounded gzip)
# --------------------------------------------------------------------------- #

AGE_WORKERS = 24
AGE_POOL = ThreadPoolExecutor(max_workers=AGE_WORKERS, thread_name_prefix="youtube-age")
REMIX_POOL = ThreadPoolExecutor(max_workers=AGE_WORKERS, thread_name_prefix="youtube-remix")
OEMBED_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="youtube-oembed")
AGE_PENDING: dict[str, Future] = {}
AGE_CACHE: OrderedDict[str, tuple[bool | None, float]] = OrderedDict()
MUSIC_CACHE: OrderedDict[str, tuple[bool | None, float]] = OrderedDict()
PLAYABLE_CACHE: OrderedDict[str, tuple[bool | None, float]] = OrderedDict()
OEMBED_CACHE: OrderedDict[str, tuple[bool, float]] = OrderedDict()
OEMBED_CACHE_TTL = 300.0
PROBE_LOCK = threading.Lock()
AGE_LOCK = threading.Lock()
AGE_API_WORK = threading.BoundedSemaphore(4)

SEARCH_CACHE: OrderedDict[str, tuple[list[dict], float]] = OrderedDict()
SEARCH_PENDING: dict[str, tuple[threading.Event, list]] = {}
SEARCH_LOCK = threading.Lock()
SEARCH_CACHE_TTL = 120.0
SEARCH_CACHE_MAX = 256

_YT_SSL_CTX = ssl.create_default_context()
_YT_SSL_CTX.minimum_version = ssl.TLSVersion.TLSv1_2
_YT_POOL_LOCK = threading.Lock()
_YT_POOL: dict[str, list[tuple[http.client.HTTPSConnection, float]]] = {
    "www.youtube.com": [],
    "music.youtube.com": [],
    "youtube.googleapis.com": [],
}
_YT_POOL_MAX = {
    "www.youtube.com": 64,
    "music.youtube.com": 2,
    "youtube.googleapis.com": 6,
}
_YT_CONN_IDLE_TTL = 90.0

_YT_VER_LOCK = threading.Lock()
_YT_VER_DEFAULT = "2.20261222.00.00"
_YT_VER_CACHE: tuple[str, float] = (_YT_VER_DEFAULT, 0.0)
_YT_VER_REFRESHING = False
_YT_REMIX_VER_CACHE: tuple[str, float] = (YT_REMIX_CLIENT_VER, 0.0)
_YT_REMIX_VER_REFRESHING = False
_YT_VER_TTL = 6 * 3600.0
_YT_VER_FAIL_TTL = 60.0

_AGE_PHRASES = ("confirm your age", "verify your age", "age-restricted", "age restricted")


def _pool_acquire(host: str, timeout: float) -> http.client.HTTPSConnection:
    now = time.monotonic()
    stale: list[http.client.HTTPSConnection] = []
    chosen: http.client.HTTPSConnection | None = None
    with _YT_POOL_LOCK:
        bucket = _YT_POOL[host]
        while bucket:
            conn, used_at = bucket.pop()
            if now - used_at < _YT_CONN_IDLE_TTL and conn.sock is not None:
                chosen = conn
                break
            stale.append(conn)
    for conn in stale:
        try:
            conn.close()
        except OSError:
            pass
    if chosen is not None:
        chosen.timeout = timeout
        if chosen.sock is not None:
            try:
                chosen.sock.settimeout(timeout)
            except OSError:
                try:
                    chosen.close()
                except OSError:
                    pass
                chosen = None
    if chosen is None:
        chosen = http.client.HTTPSConnection(host, 443, timeout=timeout, context=_YT_SSL_CTX)
    return chosen


def _pool_release(host: str, conn: http.client.HTTPSConnection, reusable: bool) -> None:
    stale: list[http.client.HTTPSConnection] = []
    if reusable and conn.sock is not None:
        now = time.monotonic()
        with _YT_POOL_LOCK:
            bucket = _YT_POOL[host]
            while bucket and now - bucket[0][1] >= _YT_CONN_IDLE_TTL:
                stale.append(bucket.pop(0)[0])
            if len(bucket) < _YT_POOL_MAX[host]:
                bucket.append((conn, now))
                conn = None  # type: ignore[assignment]
    for old_conn in stale:
        try:
            old_conn.close()
        except OSError:
            pass
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass


def _read_bounded(resp: http.client.HTTPResponse, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = resp.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("YouTube response exceeded size limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _decompress_bounded(raw: bytes, encoding: str, max_bytes: int) -> bytes:
    if encoding == "gzip":
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = dec.decompress(raw, max_bytes + 1)
        if len(out) > max_bytes or dec.unconsumed_tail:
            raise ValueError("YouTube gzip response exceeded size limit")
        tail = dec.flush()
        if len(out) + len(tail) > max_bytes:
            raise ValueError("YouTube gzip response exceeded size limit")
        return out + tail
    if len(raw) > max_bytes:
        raise ValueError("YouTube response exceeded size limit")
    return raw


def _yt_request(
    host: str,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 6.0,
    max_wire_bytes: int = 2 * 1024 * 1024,
    max_decoded_bytes: int = 4 * 1024 * 1024,
) -> tuple[int, dict[str, str], bytes]:
    if host not in YT_ALLOWED_HOSTS:
        raise ValueError("disallowed YouTube host")
    req_headers = {
        "User-Agent": UA,
        "Accept-Encoding": "gzip",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "keep-alive",
    }
    if headers:
        req_headers.update(headers)
    if body is not None:
        req_headers["Content-Length"] = str(len(body))
    for attempt in range(2):
        conn = _pool_acquire(host, timeout)
        was_warm = conn.sock is not None
        reusable = False
        released = False
        try:
            if not was_warm:
                conn.connect()
                if conn.sock is not None:
                    try:
                        conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    except OSError:
                        pass
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            raw = _read_bounded(resp, max_wire_bytes)
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            reusable = (
                resp.version == 11
                and hdrs.get("connection", "").lower() != "close"
                and not resp.will_close
            )
            data = _decompress_bounded(raw, hdrs.get("content-encoding", "").lower().strip(), max_decoded_bytes)
            return resp.status, hdrs, data
        except (
            http.client.RemoteDisconnected,
            http.client.BadStatusLine,
            http.client.CannotSendRequest,
            http.client.ResponseNotReady,
            ConnectionResetError,
            BrokenPipeError,
            EOFError,
            ssl.SSLEOFError,
            ssl.SSLZeroReturnError,
        ):
            _pool_release(host, conn, False)
            released = True
            if was_warm and attempt == 0:
                continue
            raise
        except Exception:
            _pool_release(host, conn, False)
            released = True
            raise
        finally:
            if not released:
                _pool_release(host, conn, reusable)
    raise RuntimeError("YouTube request failed")


def _yt_client_version() -> str:
    global _YT_VER_CACHE, _YT_VER_REFRESHING
    now = time.monotonic()
    with _YT_VER_LOCK:
        ver, expires_at = _YT_VER_CACHE
        if expires_at > now or _YT_VER_REFRESHING:
            return ver
        _YT_VER_REFRESHING = True
    fetched = None
    try:
        status, _, data = _yt_request(
            "www.youtube.com", "GET", "/sw.js_data",
            timeout=3.0, max_wire_bytes=64 * 1024, max_decoded_bytes=128 * 1024,
        )
        if status == 200:
            m = YT_CLIENT_VER_RE.search(data.decode("utf-8", "replace"))
            if m:
                fetched = m.group(1)
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        with _YT_VER_LOCK:
            _YT_VER_REFRESHING = False
            if fetched:
                _YT_VER_CACHE = (fetched, time.monotonic() + _YT_VER_TTL)
            else:
                _YT_VER_CACHE = (_YT_VER_CACHE[0], time.monotonic() + _YT_VER_FAIL_TTL)
            result = _YT_VER_CACHE[0]
    return result


def _yt_remix_client_version() -> str:
    global _YT_REMIX_VER_CACHE, _YT_REMIX_VER_REFRESHING
    now = time.monotonic()
    with _YT_VER_LOCK:
        ver, expires_at = _YT_REMIX_VER_CACHE
        if expires_at > now or _YT_REMIX_VER_REFRESHING:
            return ver
        _YT_REMIX_VER_REFRESHING = True
    fetched = None
    try:
        status, _, data = _yt_request(
            "music.youtube.com", "GET", "/sw.js_data",
            timeout=3.0, max_wire_bytes=64 * 1024, max_decoded_bytes=128 * 1024,
        )
        if status == 200:
            m = YT_REMIX_VER_RE.search(data.decode("utf-8", "replace"))
            if m:
                fetched = m.group(1)
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        with _YT_VER_LOCK:
            _YT_REMIX_VER_REFRESHING = False
            if fetched:
                _YT_REMIX_VER_CACHE = (fetched, time.monotonic() + _YT_VER_TTL)
            else:
                _YT_REMIX_VER_CACHE = (_YT_REMIX_VER_CACHE[0], time.monotonic() + _YT_VER_FAIL_TTL)
            result = _YT_REMIX_VER_CACHE[0]
    return result


def _warm_socket(host: str, path: str) -> None:
    try:
        _yt_request(host, "GET", path, timeout=3.0, max_wire_bytes=4096, max_decoded_bytes=4096)
    except (OSError, HTTPException, ValueError):
        pass


def _warm_youtube() -> None:
    # Pre-warm both client versions and keep-alive TLS sockets so the first search/add avoids handshake latency.
    tasks = [
        AGE_POOL.submit(_yt_client_version),
        REMIX_POOL.submit(_yt_remix_client_version),
    ]
    for _ in range(3):
        tasks.append(OEMBED_POOL.submit(_warm_socket, "www.youtube.com", "/generate_204"))
    if YOUTUBE_API_KEY:
        tasks.append(OEMBED_POOL.submit(_warm_socket, "youtube.googleapis.com", "/generate_204"))
    wait(tasks, timeout=4.0)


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


def _iso_dur_secs(text: str):
    m = ISO_DUR_RE.fullmatch(text or "")
    if not m:
        return None
    hours, mins, secs = (int(g or 0) for g in m.groups())
    total = hours * 3600 + mins * 60 + secs
    return total if 0 < total <= 108000 else None


def _parse_search_videos(data: dict, limit: int) -> list:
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
                        if thumbs and isinstance(thumbs[-1], dict) and thumbs[-1].get("url")
                        else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    )
                    if thumb.startswith("//"):
                        thumb = "https:" + thumb
                    thumb = youtube_thumbnail(thumb, vid)
                    art = re.sub(r"/[^/]+$", "/hqdefault.jpg", thumb.split("?", 1)[0])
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


def _yt_search_fetch(query: str, limit: int = 12) -> list:
    ver = _yt_client_version()
    payload = json.dumps({
        "context": {"client": {"clientName": "WEB", "clientVersion": ver, "hl": "en"}},
        "query": query,
        "params": "EgIQAQ==",
    }, separators=(",", ":")).encode("utf-8")
    try:
        status, _, raw = _yt_request(
            "www.youtube.com",
            "POST",
            f"/youtubei/v1/search?prettyPrint=false&fields={YT_SEARCH_FIELDS}",
            headers={
                "Content-Type": "application/json",
                "X-YouTube-Client-Name": "1",
                "X-YouTube-Client-Version": ver,
            },
            body=payload,
            timeout=6.0,
            max_wire_bytes=1024 * 1024,
            max_decoded_bytes=2 * 1024 * 1024,
        )
        if status == 200:
            data = json.loads(raw)
            if isinstance(data, dict) and ("contents" in data or data == {}):
                return _parse_search_videos(data, limit)
    except (OSError, HTTPException, EOFError, ValueError, TypeError):
        pass

    # Fallback: gzipped HTML search results parsed without regex backtracking.
    path = "/results?search_query=" + urllib.parse.quote_plus(query) + "&sp=EgIQAQ%253D%253D"
    status, _, raw = _yt_request(
        "www.youtube.com",
        "GET",
        path,
        headers={"Cookie": "CONSENT=YES+1"},
        timeout=10.0,
        max_wire_bytes=2 * 1024 * 1024,
        max_decoded_bytes=4 * 1024 * 1024,
    )
    if status != 200:
        raise RuntimeError(f"YouTube search returned HTTP {status}")
    html = raw.decode("utf-8", "replace")
    _, marker, rest = html.partition("var ytInitialData = ")
    if not marker:
        raise RuntimeError("could not parse YouTube results")
    data, _ = json.JSONDecoder().raw_decode(rest.lstrip())
    if not isinstance(data, dict):
        raise RuntimeError("could not parse YouTube results")
    return _parse_search_videos(data, limit)


def yt_search(query: str, limit: int = 12) -> list:
    norm = " ".join((query or "").split()).casefold()
    if not norm:
        return []
    now = time.monotonic()
    with SEARCH_LOCK:
        entry = SEARCH_CACHE.get(norm)
        if entry and entry[1] > now:
            SEARCH_CACHE.move_to_end(norm)
            return [item.copy() for item in entry[0][:limit]]
        pending = SEARCH_PENDING.get(norm)
        if pending is None:
            event = threading.Event()
            box: list = [None, None]
            SEARCH_PENDING[norm] = (event, box)
            leader = True
        else:
            event, box = pending
            leader = False
    if not leader:
        event.wait(timeout=8.0)
        if box[0] is not None:
            return [item.copy() for item in box[0][:limit]]
        if box[1] is not None:
            raise box[1]
        raise RuntimeError("YouTube search timed out")
    try:
        results = _yt_search_fetch(query, limit=max(limit, 12))
        box[0] = results
        with SEARCH_LOCK:
            SEARCH_CACHE[norm] = (results, time.monotonic() + SEARCH_CACHE_TTL)
            SEARCH_CACHE.move_to_end(norm)
            while len(SEARCH_CACHE) > SEARCH_CACHE_MAX:
                SEARCH_CACHE.popitem(last=False)
        return [item.copy() for item in results[:limit]]
    except Exception as exc:
        box[1] = exc
        raise
    finally:
        with SEARCH_LOCK:
            SEARCH_PENDING.pop(norm, None)
        event.set()


def extract_video_id(url: str):
    url = (url or "").strip()
    if not url or len(url) > 2048:
        return None
    if VIDEO_ID_RE.fullmatch(url):
        return url
    candidate = url
    if "://" not in candidate:
        head = candidate.split("/", 1)[0].casefold()
        if head in YOUTUBE_HOSTS:
            candidate = "https://" + candidate
        else:
            return None
    try:
        parts = urllib.parse.urlsplit(candidate)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").casefold()
    if host not in YOUTUBE_HOSTS:
        return None
    segs = [s for s in parts.path.split("/") if s]
    if host == "youtu.be":
        return segs[0] if segs and VIDEO_ID_RE.fullmatch(segs[0]) else None
    if segs and segs[0] == "watch":
        vid = urllib.parse.parse_qs(parts.query).get("v", [""])[0]
        return vid if VIDEO_ID_RE.fullmatch(vid) else None
    if len(segs) >= 2 and segs[0] in ("shorts", "embed", "live", "v"):
        return segs[1] if VIDEO_ID_RE.fullmatch(segs[1]) else None
    return None


def _is_age_gated(playback: dict, is_family_safe) -> bool | None:
    status = playback.get("status")
    reason = _text(playback.get("reason")).casefold()
    if (
        status in ("AGE_CHECK_REQUIRED", "AGE_VERIFICATION_REQUIRED")
        or playback.get("desktopLegacyAgeGateReason")
        or any(phrase in reason for phrase in _AGE_PHRASES)
        or is_family_safe is False
    ):
        return True
    if status == "OK" or is_family_safe is True:
        return False
    return None


def _details_from_player_data(data: dict, video_id: str) -> dict:
    details = data.get("videoDetails") or {}
    if not isinstance(details, dict) or details.get("videoId", video_id) != video_id:
        return {}
    playback = data.get("playabilityStatus") or {}
    if not isinstance(playback, dict):
        return {}
    mf = (data.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    is_family_safe = mf.get("isFamilySafe") if isinstance(mf, dict) else None
    category = mf.get("category") if isinstance(mf, dict) else None
    is_music_cat = (
        category.strip().casefold() == "music"
        if isinstance(category, str) and category.strip()
        else None
    )
    age = _is_age_gated(playback, is_family_safe)
    thumbs = (details.get("thumbnail") or {}).get("thumbnails") or []
    try:
        secs = int(details.get("lengthSeconds") or 0)
    except (TypeError, ValueError):
        secs = 0
    thumb = thumbs[-1].get("url", "") if thumbs and isinstance(thumbs[-1], dict) else ""
    out = {
        "ageRestricted": age,
        "isMusicCategory": is_music_cat,
        "isLive": details.get("isLive") is True,
        "title": details.get("title", ""),
        "author": details.get("author", ""),
        "duration": None if secs <= 0 or secs > 108000 else secs,
        "thumb": thumb,
    }
    if age is None and playback.get("status") != "ERROR" and not out["title"]:
        return {}
    return out


def _player_details(video_id: str, *, timeout: float = 2.5) -> dict:
    ver = _yt_client_version()
    payload = json.dumps({
        "context": {"client": {"clientName": "WEB", "clientVersion": ver, "hl": "en"}},
        "videoId": video_id,
        "contentCheckOk": False,
        "racyCheckOk": False,
    }, separators=(",", ":")).encode("utf-8")
    status, _, raw = _yt_request(
        "www.youtube.com",
        "POST",
        f"/youtubei/v1/player?prettyPrint=false&fields={YT_PLAYER_FIELDS}",
        headers={
            "Content-Type": "application/json",
            "X-YouTube-Client-Name": "1",
            "X-YouTube-Client-Version": ver,
        },
        body=payload,
        timeout=timeout,
        max_wire_bytes=256 * 1024,
        max_decoded_bytes=512 * 1024,
    )
    if status != 200:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        return {}
    return _details_from_player_data(data, video_id)


def _watch_details_html(video_id: str, *, timeout: float = 6.0) -> dict:
    status, _, raw = _yt_request(
        "www.youtube.com",
        "GET",
        f"/watch?v={video_id}&hl=en",
        headers={"Cookie": "CONSENT=YES+1"},
        timeout=timeout,
        max_wire_bytes=1536 * 1024,
        max_decoded_bytes=3 * 1024 * 1024,
    )
    if status != 200:
        return {}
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
    return _details_from_player_data(data, video_id)


def _watch_details(video_id: str, *, timeout: float = 6.0) -> dict:
    try:
        details = _player_details(video_id, timeout=min(timeout, 3.0))
        if details and (details.get("ageRestricted") is not None or details.get("title")):
            return details
    except (OSError, HTTPException, EOFError, ValueError, AttributeError, TypeError):
        pass
    return _watch_details_html(video_id, timeout=timeout)


def _oembed_details(video_id: str, *, timeout: float = 3.0) -> dict:
    path = (
        "/oembed?format=json&url="
        + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe="")
    )
    status, _, raw = _yt_request(
        "www.youtube.com",
        "GET",
        path,
        timeout=timeout,
        max_wire_bytes=64 * 1024,
        max_decoded_bytes=64 * 1024,
    )
    if status != 200:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        return {}
    return {
        "title": data.get("title", ""),
        "author": data.get("author_name", ""),
        "thumb": data.get("thumbnail_url", ""),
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
        while len(AGE_CACHE) > 2048:
            AGE_CACHE.popitem(last=False)


def _cached_music_flags(video_ids: list[str]) -> dict[str, bool | None]:
    now = time.monotonic()
    with AGE_LOCK:
        return {
            vid: entry[0]
            for vid in video_ids
            if (entry := MUSIC_CACHE.get(vid)) and entry[1] > now
        }


def _store_music_flags(flags: dict[str, bool | None]) -> None:
    now = time.monotonic()
    with AGE_LOCK:
        for vid, is_music in flags.items():
            previous = MUSIC_CACHE.get(vid)
            if previous and previous[1] > now and is_music is None:
                continue
            MUSIC_CACHE[vid] = (is_music, now + (30 if is_music is None else 1800))
            MUSIC_CACHE.move_to_end(vid)
        while len(MUSIC_CACHE) > 2048:
            MUSIC_CACHE.popitem(last=False)


def _cached_playable(video_id: str) -> bool | None:
    now = time.monotonic()
    with PROBE_LOCK:
        entry = PLAYABLE_CACHE.get(video_id)
        if entry and entry[1] > now:
            PLAYABLE_CACHE.move_to_end(video_id)
            return entry[0]
        if entry:
            PLAYABLE_CACHE.pop(video_id, None)
        return None


def _store_playable(video_id: str, playable: bool | None, *, ttl: float | None = None) -> None:
    if playable is None:
        return
    cache_ttl = ttl if ttl is not None else (1800 if playable else 600)
    with PROBE_LOCK:
        PLAYABLE_CACHE[video_id] = (playable, time.monotonic() + cache_ttl)
        PLAYABLE_CACHE.move_to_end(video_id)
        while len(PLAYABLE_CACHE) > 2048:
            PLAYABLE_CACHE.popitem(last=False)


def _oembed_embeddable(video_id: str, *, timeout: float = 2.5) -> tuple[bool | None, float | None]:
    now = time.monotonic()
    with PROBE_LOCK:
        entry = OEMBED_CACHE.get(video_id)
        if entry and entry[1] > now:
            OEMBED_CACHE.move_to_end(video_id)
            return entry[0], None
        if entry:
            OEMBED_CACHE.pop(video_id, None)
    path = (
        "/oembed?format=json&url="
        + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe="")
    )
    try:
        status, _, _ = _yt_request(
            "www.youtube.com",
            "HEAD",
            path,
            timeout=timeout,
            max_wire_bytes=4096,
            max_decoded_bytes=4096,
        )
        if status == 405:
            status, _, _ = _yt_request(
                "www.youtube.com",
                "GET",
                path,
                timeout=timeout,
                max_wire_bytes=64 * 1024,
                max_decoded_bytes=64 * 1024,
            )
    except (OSError, HTTPException, EOFError, ValueError):
        return None, None
    if status == 404:
        return False, 3600.0
    if status in (401, 403):
        return False, 600.0
    if status == 200:
        with PROBE_LOCK:
            OEMBED_CACHE[video_id] = (True, time.monotonic() + OEMBED_CACHE_TTL)
            OEMBED_CACHE.move_to_end(video_id)
            while len(OEMBED_CACHE) > 2048:
                OEMBED_CACHE.popitem(last=False)
        return True, None
    return None, None


def check_video_playable(room: dict, video_id: str, *, oembed_future: Future | None = None) -> bool | None:
    cached = _cached_playable(video_id)
    if cached is not None:
        return cached
    if oembed_future is not None:
        try:
            oembed_res, oembed_ttl = oembed_future.result(timeout=2.5)
        except Exception:  # noqa: BLE001
            oembed_res, oembed_ttl = None, None
    else:
        oembed_res, oembed_ttl = _oembed_embeddable(video_id)
    if oembed_res is False:
        _store_playable(video_id, False, ttl=oembed_ttl)
        return False
    return None


def _api_age_ratings(video_ids: list[str]) -> dict[str, bool]:
    if not video_ids or not YOUTUBE_API_KEY or not AGE_API_WORK.acquire(blocking=False):
        return {}
    try:
        params = urllib.parse.urlencode({
            "part": "contentDetails,snippet,status",
            "id": ",".join(video_ids),
            "fields": (
                "items(id,snippet(title,channelTitle,categoryId,thumbnails(high(url),medium(url),default(url))),"
                "contentDetails(duration,contentRating(ytRating)),"
                "status(embeddable))"
            ),
        })
        status, _, raw = _yt_request(
            "youtube.googleapis.com",
            "GET",
            f"/youtube/v3/videos?{params}",
            headers={"X-Goog-Api-Key": YOUTUBE_API_KEY},
            timeout=1.5,
            max_wire_bytes=256 * 1024,
            max_decoded_bytes=512 * 1024,
        )
        if status != 200:
            return {}
        data = json.loads(raw)
        ratings: dict[str, bool] = {}
        allowed = set(video_ids)
        for item in data.get("items", []):
            vid = item.get("id")
            cd = item.get("contentDetails")
            if vid not in allowed or not isinstance(cd, dict):
                continue
            restricted = (cd.get("contentRating") or {}).get("ytRating") == "ytAgeRestricted"
            ratings[vid] = restricted
            st_info = item.get("status")
            if isinstance(st_info, dict) and st_info.get("embeddable") is False:
                _store_playable(vid, False)
            snippet = item.get("snippet")
            if not restricted and isinstance(snippet, dict) and snippet.get("title"):
                thumbs = snippet.get("thumbnails") or {}
                thumb = (
                    (thumbs.get("high") or {}).get("url")
                    or (thumbs.get("medium") or {}).get("url")
                    or (thumbs.get("default") or {}).get("url")
                    or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                )
                thumb = youtube_thumbnail(thumb, vid)
                meta_store(vid, {
                    "videoId": vid,
                    "title": snippet.get("title", ""),
                    "author": snippet.get("channelTitle", ""),
                    "duration": _iso_dur_secs(cd.get("duration", "")),
                    "thumb": thumb,
                    "art": re.sub(r"/[^/]+$", "/hqdefault.jpg", thumb.split("?", 1)[0]),
                })
        return ratings
    except (OSError, HTTPException, EOFError, ValueError, AttributeError, TypeError):
        return {}
    finally:
        AGE_API_WORK.release()


def _remix_music_type(video_id: str, *, timeout: float = 2.0) -> tuple[bool, str | None]:
    ver = _yt_remix_client_version()
    payload = json.dumps({
        "context": {"client": {"clientName": "WEB_REMIX", "clientVersion": ver, "hl": "en"}},
        "videoId": video_id,
    }, separators=(",", ":")).encode("utf-8")
    try:
        status, _, raw = _yt_request(
            "www.youtube.com",
            "POST",
            f"/youtubei/v1/player?prettyPrint=false&fields={YT_REMIX_PLAYER_FIELDS}",
            headers={
                "Content-Type": "application/json",
                "X-YouTube-Client-Name": "67",
                "X-YouTube-Client-Version": ver,
            },
            body=payload,
            timeout=timeout,
            max_wire_bytes=64 * 1024,
            max_decoded_bytes=128 * 1024,
        )
        if status != 200:
            return False, None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return False, None
        vd = data.get("videoDetails")
        if not isinstance(vd, dict) or vd.get("videoId") != video_id:
            return False, None
        mvt = vd.get("musicVideoType")
        return True, (mvt if isinstance(mvt, str) else None)
    except (OSError, HTTPException, EOFError, ValueError, TypeError):
        return False, None


def _resolve_is_music(
    remix_ok: bool, music_video_type: str | None, is_music_cat: bool | None, is_live: bool,
) -> bool | None:
    if music_video_type in MUSIC_VIDEO_TYPES:
        return True
    if music_video_type is not None:
        return False
    if is_music_cat is True and is_live:
        return True
    if remix_ok:
        return False
    return is_music_cat


def _probe_watch_age(video_id: str) -> None:
    remix_future = REMIX_POOL.submit(_remix_music_type, video_id, timeout=2.0)
    try:
        details = _player_details(video_id, timeout=2.0)
    except (OSError, HTTPException, EOFError, ValueError, AttributeError, TypeError):
        details = {}
    try:
        remix_ok, mvt = remix_future.result(timeout=2.0)
    except Exception:  # noqa: BLE001
        remix_ok, mvt = False, None
    # Only download the heavy /watch HTML fallback if both WEB player and WEB_REMIX failed.
    if not details and not remix_ok:
        try:
            details = _watch_details_html(video_id, timeout=2.0)
        except (OSError, HTTPException, EOFError, ValueError, AttributeError, TypeError):
            details = {}
    rating = details.pop("ageRestricted", None)
    is_music_cat = details.pop("isMusicCategory", None)
    is_live = details.pop("isLive", False) is True
    _store_age_ratings({video_id: rating})
    is_music = _resolve_is_music(remix_ok, mvt, is_music_cat, is_live)
    _store_music_flags({video_id: is_music})
    if details.get("title") and details.get("author") and not meta_cached(video_id):
        thumb = youtube_thumbnail(details.get("thumb"), video_id)
        details["thumb"] = thumb
        details["art"] = re.sub(r"/[^/]+$", "/hqdefault.jpg", thumb.split("?", 1)[0])
        meta_store(video_id, {"videoId": video_id, **details})


def _forget_age_probe(video_id: str) -> None:
    with AGE_LOCK:
        AGE_PENDING.pop(video_id, None)


def _queue_age_probe(video_id: str, max_pending: int, *, force: bool = False) -> Future | None:
    with AGE_LOCK:
        if video_id in AGE_PENDING:
            return AGE_PENDING[video_id]
        entry = AGE_CACHE.get(video_id)
        if (not force and entry and entry[1] > time.monotonic()) or len(AGE_PENDING) >= max_pending:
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
    if not missing:
        return cached
    checked = _api_age_ratings(missing)
    if checked:
        _store_age_ratings(checked)
    # Public InnerTube player metadata confirms age gates fast when the API has no answer.
    max_pending = AGE_WORKERS - reserved_slots
    pending = [
        task for vid in missing
        if vid not in checked and (task := _queue_age_probe(vid, max_pending))
    ]
    if pending:
        wait(pending, timeout=watch_wait)
    return _cached_age_ratings(video_ids)


def video_music_flags(
    video_ids: list[str], *, watch_wait: float, reserved_slots: int = 0,
) -> dict[str, bool | None]:
    cached = _cached_music_flags(video_ids)
    missing = [vid for vid in video_ids if vid not in cached]
    if not missing:
        return cached
    checked = _api_age_ratings(missing)
    if checked:
        _store_age_ratings(checked)
    max_pending = AGE_WORKERS - reserved_slots
    pending = [
        task for vid in missing
        if (task := _queue_age_probe(vid, max_pending, force=True))
    ]
    if pending:
        wait(pending, timeout=watch_wait)
    return _cached_music_flags(video_ids)


def link_item(video_id: str) -> dict:
    item = {
        "videoId": video_id,
        "title": "",
        "author": "",
        "duration": None,
        "thumb": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    }
    try:
        details = _watch_details(video_id, timeout=5.0)
        rating = details.pop("ageRestricted", None)
        details.pop("isMusicCategory", None)
        details.pop("isLive", None)
        if rating is not None:
            _store_age_ratings({video_id: rating})
        for key, value in details.items():
            if value and not item.get(key):
                item[key] = value
    except Exception:  # noqa: BLE001
        pass

    if not item["title"] or not item["author"]:
        try:
            oembed = _oembed_details(video_id, timeout=3.0)
            for key, value in oembed.items():
                if value and not item.get(key):
                    item[key] = value
        except Exception:  # noqa: BLE001
            pass

    if not item["title"]:
        item["title"] = f"YouTube video {video_id}"
    item["thumb"] = youtube_thumbnail(item["thumb"], video_id)
    item["art"] = re.sub(
        r"/[^/]+$", "/hqdefault.jpg", item["thumb"].split("?", 1)[0]
    )
    return item


# --------------------------------------------------------------------------- #
# Queue operations
# --------------------------------------------------------------------------- #


META_CACHE: OrderedDict[str, tuple[dict, float]] = OrderedDict()
META_CACHE_TTL = 3600.0
META_CACHE_MAX = 2048
META_LOCK = threading.Lock()
METADATA_JOBS = Queue(maxsize=MAX_QUEUE)


def meta_cached(vid: str):
    now = time.monotonic()
    with META_LOCK:
        entry = META_CACHE.get(vid)
        if entry and entry[1] > now:
            META_CACHE.move_to_end(vid)
            return entry[0]
        if entry:
            META_CACHE.pop(vid, None)
        return None


def meta_store(vid: str, info: dict) -> None:
    with META_LOCK:
        META_CACHE[vid] = (info, time.monotonic() + META_CACHE_TTL)
        META_CACHE.move_to_end(vid)
        while len(META_CACHE) > META_CACHE_MAX:
            META_CACHE.popitem(last=False)


def _clean_str(value, limit: int) -> str:
    s = CONTROL_OR_BIDI_RE.sub("", str(value or "")).strip()
    return s[:limit]


def _num_dur(value):
    try:
        n = int(float(value or 0))
    except (TypeError, ValueError, OverflowError):
        n = 0
    return n if 0 < n <= 86400 else None


def youtube_thumbnail(value, video_id: str) -> str:
    if isinstance(value, str) and len(value) <= 300 and "\\" not in value and not CONTROL_OR_BIDI_RE.search(value):
        try:
            url = urllib.parse.urlsplit(value)
            host = (url.hostname or "").casefold()
            if (
                url.scheme == "https"
                and url.username is None
                and url.password is None
                and url.port in (None, 443)
                and THUMB_HOST_RE.fullmatch(host)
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
    room["playback_reported_id"] = ""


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
        room["guest_devices"].clear()
        room["guest_identities"].clear()
        room["same_device_replaced"].clear()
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
        cutoff = time.monotonic() - RATE_MAX_WINDOW
        with RATE_LOCK:
            for key, hits in list(RATE_HITS.items()):
                if not hits or hits[-1] <= cutoff:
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
                            _prune_room_maps(room, now)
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
    "/loading.js": "loading.js",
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

_STATIC_CACHE: dict[str, tuple[int, int, bytes, bytes | None, str, str, str]] = {}
_STATIC_LOCK = threading.Lock()
_COMPRESSIBLE_EXTS = frozenset({".html", ".css", ".js", ".svg"})
_QR_CACHE: OrderedDict[str, bytes] = OrderedDict()
_INVITE_QR_CACHE: OrderedDict[tuple[str, str], str] = OrderedDict()
_QR_LOCK = threading.Lock()

SSE_LOCK = threading.Lock()
_SSE_TOTAL = 0
_SSE_ROOM_COUNTS: dict[str, int] = {}
_SSE_IDENT_COUNTS: dict[tuple[str, str], int] = {}


def _sse_acquire(room_name: str, ident_key: str, *, is_host: bool = False) -> bool:
    global _SSE_TOTAL
    with SSE_LOCK:
        room_cnt = _SSE_ROOM_COUNTS.get(room_name, 0)
        ident_cnt = _SSE_IDENT_COUNTS.get((room_name, ident_key), 0)
        extra = 2 if is_host else 0
        if (
            _SSE_TOTAL >= MAX_SSE_TOTAL + extra
            or room_cnt >= MAX_SSE_PER_ROOM + extra
            or ident_cnt >= MAX_SSE_PER_GUEST + extra
        ):
            return False
        _SSE_TOTAL += 1
        _SSE_ROOM_COUNTS[room_name] = room_cnt + 1
        _SSE_IDENT_COUNTS[(room_name, ident_key)] = ident_cnt + 1
        return True


def _sse_release(room_name: str, ident_key: str) -> None:
    global _SSE_TOTAL
    with SSE_LOCK:
        _SSE_TOTAL = max(0, _SSE_TOTAL - 1)
        room_cnt = _SSE_ROOM_COUNTS.get(room_name, 0) - 1
        if room_cnt > 0:
            _SSE_ROOM_COUNTS[room_name] = room_cnt
        else:
            _SSE_ROOM_COUNTS.pop(room_name, None)
        ident_cnt = _SSE_IDENT_COUNTS.get((room_name, ident_key), 0) - 1
        if ident_cnt > 0:
            _SSE_IDENT_COUNTS[(room_name, ident_key)] = ident_cnt
        else:
            _SSE_IDENT_COUNTS.pop((room_name, ident_key), None)


def _valid_ip(raw: str) -> str:
    try:
        return str(ipaddress.ip_address(raw.strip()))
    except ValueError:
        return ""


PAGE_CSP = "; ".join((
    "default-src 'self'",
    "style-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))
THUMBNAIL_SOURCES = "https://*.ytimg.com https://img.youtube.com"
_UPGRADE_CSP = "; upgrade-insecure-requests" if IS_HTTPS_PUBLIC else ""
GUEST_CSP = f"{PAGE_CSP}; frame-src 'none'; img-src 'self' {THUMBNAIL_SOURCES}{_UPGRADE_CSP}"
HOST_CSP = "; ".join((
    PAGE_CSP,
    "script-src 'self' https://www.youtube.com/iframe_api https://www.youtube.com/s/player/ https://s.ytimg.com/yts/jsbin/",
    f"img-src 'self' data: {THUMBNAIL_SOURCES}",
    "frame-src https://www.youtube.com",
    "connect-src 'self' https://www.youtube.com",
)) + _UPGRADE_CSP
API_CSP = "default-src 'none'; frame-ancestors 'none'"
SVG_CSP = "default-src 'none'; sandbox"
GUEST_PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
HOST_PERMISSIONS = (
    'autoplay=(self "https://www.youtube.com"), '
    'fullscreen=(self "https://www.youtube.com"), '
    "screen-wake-lock=(self), "
    "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
)


def reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}")


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, server_address, RequestHandlerClass, max_workers: int = MAX_HTTP_WORKERS):
        super().__init__(server_address, RequestHandlerClass)
        self._worker_slots = threading.BoundedSemaphore(max_workers)

    def process_request(self, request, client_address):
        if not self._worker_slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Length: 0\r\nConnection: close\r\n\r\n"
                )
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            t = threading.Thread(
                target=self._bounded_thread,
                args=(request, client_address),
                daemon=True,
            )
            t.start()
        except Exception:
            self._worker_slots.release()
            self.shutdown_request(request)

    def _bounded_thread(self, request, client_address):
        try:
            self.process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WaterMusic"
    timeout = 20
    disable_nagle_algorithm = True

    def log_message(self, fmt, *args):
        pass

    # ---- plumbing -------------------------------------------------------- #

    def _accepts_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def _client_ip(self) -> str:
        peer = self.client_address[0] if self.client_address else ""
        if TRUST_PROXY and peer in ("127.0.0.1", "::1"):
            xff = self.headers.get("X-Forwarded-For") or ""
            if xff:
                last = _valid_ip(xff.split(",")[-1])
                if last:
                    return last
            real = _valid_ip(self.headers.get("X-Real-IP") or "")
            if real:
                return real
        return peer

    def _is_loopback_dev_host(self, host: str | None) -> bool:
        port = self.server.server_port
        return (
            _public_url.scheme == "http"
            and _public_url.hostname in ("127.0.0.1", "localhost")
            and host in (f"127.0.0.1:{port}", f"localhost:{port}")
        )

    def _effective_origin(self) -> str:
        origins = self.headers.get_all("Origin", [])
        hosts = self.headers.get_all("Host", [])
        if (
            len(origins) == 1
            and len(hosts) == 1
            and self._is_loopback_dev_host(hosts[0])
            and origins[0] == f"http://{hosts[0]}"
        ):
            return origins[0]
        return PUBLIC_ORIGIN

    def _apply_security_headers(
        self,
        *,
        csp: str = "",
        referrer: str = "no-referrer",
        permissions: str = "",
        coop: bool = False,
    ) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", referrer)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        if coop:
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        if permissions:
            self.send_header("Permissions-Policy", permissions)
        if csp:
            self.send_header("Content-Security-Policy", csp)
        if IS_HTTPS_PUBLIC:
            self.send_header("Strict-Transport-Security", "max-age=31536000")

    def _send(
        self,
        status: int,
        body: bytes,
        ctype: str,
        *,
        csp: str = "",
        cache_control: str = "no-store",
        etag: str = "",
        gzip_body: bytes | None = None,
        referrer: str = "no-referrer",
        permissions: str = "",
        coop: bool = False,
        vary_encoding: bool = False,
    ) -> None:
        if etag and status == 200:
            inm = self.headers.get("If-None-Match") or ""
            if etag in (tag.strip() for tag in inm.split(",")):
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", cache_control)
                if vary_encoding:
                    self.send_header("Vary", "Accept-Encoding")
                self._apply_security_headers(csp=csp, referrer=referrer, permissions=permissions, coop=coop)
                self.end_headers()
                return
        use_gzip = gzip_body is not None and self._accepts_gzip()
        payload = gzip_body if use_gzip else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache_control)
        if etag:
            self.send_header("ETag", etag)
        if vary_encoding or use_gzip:
            self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self._apply_security_headers(csp=csp, referrer=referrer, permissions=permissions, coop=coop)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status: int, obj, cookies=(), *, allow_gzip: bool = False) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        use_gzip = allow_gzip and len(body) >= 1024 and self._accepts_gzip()
        payload = gzip.compress(body, compresslevel=1) if use_gzip else body
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if allow_gzip:
            self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self._apply_security_headers(csp=API_CSP)
        if self.close_connection:
            self.send_header("Connection", "close")
        for c in cookies or ():
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(payload)

    def _reject_post(self, status: int, error: str):
        # Do not interpret an unread or partially read body as another HTTP request.
        self.close_connection = True
        return self._json(status, {"error": error})

    def _redirect_loopback_to_localhost(self) -> bool:
        if _public_url.scheme != "http" or _public_url.hostname != "localhost":
            return False
        port = self.server.server_port
        if self.headers.get_all("Host", []) != [f"127.0.0.1:{port}"]:
            return False
        parsed = urllib.parse.urlsplit(self.path)
        target_path = parsed.path if parsed.path.startswith("/") and not parsed.path.startswith("//") else "/"
        target = f"http://localhost:{port}{target_path}" + (f"?{parsed.query}" if parsed.query else "")
        if CONTROL_OR_BIDI_RE.search(target):
            return False
        self.send_response(302)
        self.send_header("Location", target)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self._apply_security_headers(csp=API_CSP)
        self.end_headers()
        return True

    def _same_origin_post(self) -> bool:
        fetch_sites = self.headers.get_all("Sec-Fetch-Site", [])
        if len(fetch_sites) > 1 or (fetch_sites and fetch_sites[0] not in ("same-origin", "none")):
            return False
        origins = self.headers.get_all("Origin", [])
        if not origins or origins == [PUBLIC_ORIGIN]:
            return True
        hosts = self.headers.get_all("Host", [])
        return (
            len(hosts) == 1
            and self._is_loopback_dev_host(hosts[0])
            and origins == [f"http://{hosts[0]}"]
        )

    @staticmethod
    @lru_cache(maxsize=1024)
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
            and (session is None or (isinstance(session, str) and secrets.compare_digest(session, room["host_session"])))
            and secrets.compare_digest(self._cookie_key(room, HOST_COOKIE), room["host_token_hash"])
        )

    @staticmethod
    def _admin_valid(room: dict, key: str) -> bool:
        issued = room["admins"].get(key)
        return issued is not None and time.time() - issued < COOKIE_MAX_AGE

    def _is_host_replaced(self, room: dict, session: str | None) -> bool:
        return bool(
            session
            and session in room["same_device_replaced"]
            and host_session_valid(room)
            and secrets.compare_digest(self._cookie_key(room, HOST_COOKIE), room["host_token_hash"])
        )

    def _host_unauthorized(self, room: dict, session: str | None):
        if self._is_host_replaced(room, session):
            return self._json(401, {"error": "ถูกแทนที่ด้วยแท็บใหม่จากเครื่องเดิม", "code": "host_replaced"})
        return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})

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
            if len(self.path) > MAX_URL_LENGTH:
                return self._json(414, {"error": "ข้อมูลคำขอใหญ่เกินไป"})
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
                    guest, _ = self._room_participant(room, {})
                    srch_tag = f"srch|{room['key']}|{(guest or {}).get('id') or self._client_ip()}"
                if not rate_check_and_hit(srch_tag, limit=20, window=10.0):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                if not SEARCH_WORK.acquire(blocking=False):
                    return self._json(503, {"error": "ลองอีกครั้งในอีกสักครู่"})
                try:
                    term = query.get("q", "").strip()[:200]
                    results = yt_search(term, limit=20) if term else []
                    vids = [item["videoId"] for item in results]
                    music_flags = video_music_flags(vids, watch_wait=2.0, reserved_slots=4)
                    has_music_data = any(v is not None for v in music_flags.values())
                    filtered = []
                    for item in results:
                        vid = item["videoId"]
                        if _cached_playable(vid) is False:
                            continue
                        is_music = music_flags.get(vid)
                        if has_music_data:
                            if is_music is not True:
                                continue
                        elif is_music is False:
                            continue
                        meta_store(vid, item)
                        filtered.append(item)
                        if len(filtered) >= 12:
                            break
                    return self._json(200, {"results": filtered}, allow_gzip=True)
                finally:
                    SEARCH_WORK.release()

            if path == "/wm/room/info":
                # คืนเฉพาะ roomId ของรอบปัจจุบัน เพื่อให้หน้าแรก/หน้าเข้าห้องเติมหรือล้างชื่อเล่นเก่าได้ตรงรอบ
                if not rate_check_and_hit(f"info|{self._client_ip()}", limit=60, window=10.0):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                req_room = query.get("room", "")
                try:
                    room = get_or_die(req_room)
                except RoomClosed as exc:
                    return self._room_closed(str(exc), cookies=self._stale_device_cookies(room_name=req_room))
                except RoomNotFound:
                    return self._room_missing(cookies=self._stale_device_cookies(room_name=req_room))
                stale_cookies = ()
                with room["cond"]:
                    if room["closed"]:
                        stale = self._stale_device_cookies(room_name=req_room)
                        return self._room_closed(str(room["closed"]), cookies=stale)
                    info = {"room": room["key"], "roomId": room.get("room_id", "")}
                    stale_cookies = self._stale_device_cookies(room)
                return self._json(200, info, cookies=stale_cookies)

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
                    req_session = query.get("hostSession")
                    if not self._is_host(room, req_session):
                        return self._host_unauthorized(room, req_session)
                    room["host_seen"] = time.time()
                    state = {"ok": True, "cmdSeq": room["cmd_seq"], "hostSession": room["host_session"], "roomId": room.get("room_id", "")}
                return self._json(200, state)

            if path == "/wm/events":
                room = get_or_die(query.get("room", ""))
                role = query.get("role", "guest")
                req_host_session = query.get("hostSession", "")
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if role == "guest":
                        session_key = self._guest_key(room)
                        guest = self._guest_session(room, session_key)
                        if not guest:
                            return self._join_required(room.get("room_id", ""))
                        prev_seen = room["seen"].get(guest["id"])
                        touch_guest(room, guest["id"])
                        if not prev_seen or time.time() - prev_seen >= GUEST_STALE:
                            bump(room)
                    elif role == "host":
                        if not self._is_host(room, req_host_session):
                            return self._host_unauthorized(room, req_host_session)
                        session_key = room["host_token_hash"]
                        room["host_seen"] = time.time()
                    elif role == "admin":
                        session_key = self._cookie_key(room, ADMIN_COOKIE)
                        if not self._admin_valid(room, session_key):
                            return self._json(401, {"error": "โทเคนผู้ดูแลไม่ถูกต้อง"})
                    else:
                        return self._json(400, {"error": "ไม่รู้จักคำสั่งนี้"})
                if not _sse_acquire(room["key"], session_key, is_host=(role == "host")):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                try:
                    return self._sse(room, role, session_key, req_host_session)
                finally:
                    _sse_release(room["key"], session_key)

            if path in ("/", "/index.html") or path.startswith("/r/") or path.startswith("/host/"):
                if self._redirect_loopback_to_localhost():
                    return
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
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": "เกิดข้อผิดพลาด"})

    def do_POST(self):
        try:
            if len(self.path) > MAX_URL_LENGTH:
                return self._reject_post(414, "ข้อมูลคำขอใหญ่เกินไป")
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
                    guest, staff = self._room_participant(room, body)
                    if not room.get("accepting", True) and not staff:
                        return self._json(403, {"error": "ห้องปิดรับเพลงชั่วคราว"})
                    if len(room["queue"]) >= MAX_QUEUE:
                        return self._json(413, {"error": "คิวเต็มแล้ว"})
                    viewer = guest["id"] if guest else ""
                    limit = room["song_limit"]
                    if not staff and limit and queued_by(room, viewer) >= limit:
                        return self._json(409, {"error": "คุณมีเพลงรอในคิวถึงลิมิตแล้ว"})
                    add_tag = f"add|{room['key']}|{viewer or self._client_ip()}"
                if not rate_check_and_hit(add_tag, limit=20, window=10.0):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                if body.get("url"):
                    vid = extract_video_id(body["url"]) if isinstance(body["url"], str) else None
                    if not vid:
                        return self._json(400, {"error": "ไม่รู้จักลิงก์ YouTube นี้"})
                elif isinstance(body.get("videoId"), str) and VIDEO_ID_RE.fullmatch(body["videoId"]):
                    vid = body["videoId"]
                else:
                    return self._json(400, {"error": "ไม่มีเพลงให้เพิ่ม"})
                # Fast cache rejections before any network call.
                cached_age = _cached_age_ratings([vid]).get(vid)
                cached_music = _cached_music_flags([vid]).get(vid)
                cached_play = _cached_playable(vid)
                if cached_age is True:
                    return self._json(422, {
                        "error": "วิดีโอนี้จำกัดอายุ",
                        "code": "age_restricted",
                    })
                if cached_music is False:
                    return self._json(422, {
                        "error": "วิดีโอนี้ไม่ใช่วิดีโอเพลง",
                        "code": "not_music",
                    })
                if cached_play is False:
                    return self._json(422, {
                        "error": "ไม่สามารถเล่นวีดีโอได้",
                        "code": "unplayable",
                    })
                # Run oEmbed in parallel with age/music check when not yet cached.
                oembed_future = None
                if cached_play is None:
                    oembed_future = OEMBED_POOL.submit(_oembed_embeddable, vid, timeout=2.5)
                if cached_age is None:
                    if video_age_ratings([vid], watch_wait=2.5).get(vid) is True:
                        if oembed_future is not None:
                            oembed_future.cancel()
                        return self._json(422, {
                            "error": "วิดีโอนี้จำกัดอายุ",
                            "code": "age_restricted",
                        })
                    cached_music = _cached_music_flags([vid]).get(vid)
                    if cached_music is False:
                        if oembed_future is not None:
                            oembed_future.cancel()
                        return self._json(422, {
                            "error": "วิดีโอนี้ไม่ใช่วิดีโอเพลง",
                            "code": "not_music",
                        })
                if cached_music is None:
                    is_music = video_music_flags([vid], watch_wait=2.5).get(vid)
                    if _cached_age_ratings([vid]).get(vid) is True:
                        if oembed_future is not None:
                            oembed_future.cancel()
                        return self._json(422, {
                            "error": "วิดีโอนี้จำกัดอายุ",
                            "code": "age_restricted",
                        })
                    if is_music is False:
                        if oembed_future is not None:
                            oembed_future.cancel()
                        return self._json(422, {
                            "error": "วิดีโอนี้ไม่ใช่วิดีโอเพลง",
                            "code": "not_music",
                        })
                if check_video_playable(room, vid, oembed_future=oembed_future) is False:
                    return self._json(422, {
                        "error": "ไม่สามารถเล่นวีดีโอได้",
                        "code": "unplayable",
                    })
                # Never trust client-supplied titles/authors/thumbnails; fetch authentic metadata from YouTube.
                cached = meta_cached(vid)
                info = cached or {
                    "videoId": vid,
                    "title": f"YouTube video {vid}",
                    "author": "",
                    "duration": None,
                    "thumb": None,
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
                        room["playback_reported_id"] = ""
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

            if path == "/wm/host/reclaim":
                # เปิดจอใหญ่ซ้ำจากเครื่องเดิม: ยึดต่อทันทีโดยไม่ล้างคิว เพลง ผู้ดูแล ผู้ฟัง รหัส/QR และไม่นับเป็นรอบใหม่
                return self._reclaim_host(get_or_die(body.get("room", "")))

            if path == "/wm/host/invite":
                return self._host_invite(get_or_die(body.get("room", "")), body.get("hostSession") or "")

            if path == "/wm/host/play":
                # ข้ามเพลงเดิมมาเล่นเพลงที่เลือกจากคิวทันที (เฉพาะจอใหญ่หรือผู้ดูแล)
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    item_id = body.get("id", "")
                    idx = next((i for i, it in enumerate(room["queue"]) if it["id"] == item_id), None)
                    if idx is None:
                        return self._json(404, {"error": "ไม่พบเพลงนี้ในคิว"})
                    item = room["queue"].pop(idx)
                    room["play_guard_until"] = time.time() + 8
                    room["playback_revision"] += 1
                    room["now"] = item
                    room["playing"] = True
                    room["pos"] = 0.0
                    room["at"] = time.time()
                    room["dur"] = item.get("duration") or 0
                    room["playback_reported_id"] = ""
                    bump(room)
                    state = public_state(room, self._guest(room))
                return self._json(200, state)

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
                    req_session = body.get("hostSession") or ""
                    if not self._is_host(room, req_session):
                        return self._host_unauthorized(room, req_session)
                    room["host_seen"] = time.time()
                    self._update_playback(room, body)
                return self._json(200, "ok")

            if path == "/wm/host/accepting":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    on = bool(body.get("on", True))
                    if room["accepting"] != on:
                        room["accepting"] = on
                        bump(room)
                return self._json(200, "ok")

            if path == "/wm/host/song-limit":
                room = get_or_die(body.get("room", ""))
                changed = False
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    self._require_staff(room, body)
                    limit = body.get("limit")
                    if type(limit) is not int or not 0 <= limit < 2**53:
                        raise ValueError("ใส่จำนวนเต็มตั้งแต่ 0 ขึ้นไป")
                    if limit != room["song_limit"]:
                        room["song_limit"] = limit
                        changed = True
                        bump(room)
                    state = {"songLimit": limit, "seq": room["seq"]}
                if changed:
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
                    close_room(room, "host" if body.get("role") == "host" else "admin")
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

    def _room_closed(self, reason: str, cookies=()):
        return self._json(410, {"error": "ห้องนี้ถูกปิดแล้ว", "reason": reason}, cookies=cookies)

    def _join_required(self, room_id: str = "", cookies=()):
        body = {"error": "กรุณาเข้าห้องก่อน", "code": "join_required"}
        if room_id:
            body["roomId"] = room_id
        return self._json(401, body, cookies=cookies)

    def _room_missing(self, cookies=()):
        return self._json(404, {"error": "ไม่พบห้องชื่อนี้", "code": "room_missing"}, cookies=cookies)

    def _stale_device_cookies(self, room: dict | None = None, room_name: str = "") -> tuple[str, ...]:
        key = room["key"] if room else room_key(room_name)
        if not key or not valid_name(key):
            return ()
        raw_device = self._cookie_token(key, GUEST_ID_COOKIE)
        if not raw_device:
            return ()
        if room is not None and not room["closed"]:
            device = (room.get("guest_devices") or {}).get(_hash_token(raw_device))
            if device and device.get("room_id") == room.get("room_id", ""):
                return ()
        return (self._set_auth_cookie(key, "", GUEST_ID_COOKIE, max_age=0),)

    def _room_state(self, room: dict, host_session: str | None):
        cookies = ()
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            if host_session is not None and not self._is_host(room, host_session):
                return self._host_unauthorized(room, host_session)
            guest = self._guest(room)
            admin = self._is_admin(room)
            if not guest and not (admin or self._is_host(room)):
                return self._join_required(room.get("room_id", ""), cookies=self._stale_device_cookies(room))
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
            stale = self._stale_device_cookies(room)
            if stale:
                cookies = tuple(cookies) + stale
            state = public_state(room, guest)
            state["admin"] = admin
        return self._json(200, state, cookies=cookies, allow_gzip=True)

    def _reclaim_host(self, room: dict):
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            if not self._is_host(room, None):
                return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
            old_session = room["host_session"]
            new_session = secrets.token_urlsafe(12)
            if old_session:
                room["same_device_replaced"][old_session] = time.time()
            room["host_session"] = new_session
            room["host_seen"] = time.time()
            room["host_expires_at"] = room["host_seen"] + COOKIE_MAX_AGE
            bump(room)
            reply = {
                "ok": True,
                "room": room["key"],
                "cmdSeq": room["cmd_seq"],
                "hostSession": new_session,
                "roomId": room.get("room_id", ""),
            }
        schedule_save()
        return self._json(200, reply)

    def _claim_host(self, body: dict):
        key = room_key(body.get("room", ""))
        password = body.get("password")
        if not valid_name(key):
            raise ValueError("ชื่อห้องต้องใช้ตัวอักษรภาษาอังกฤษและตัวเลข 1-40 ตัวเท่านั้น")
        if not isinstance(password, str) or not password:
            raise ValueError("ต้องตั้งรหัสผ่าน")
        if len(password) > MAX_PASSWORD_CHARS or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            return self._json(400, {"error": "ข้อมูลคำขอใหญ่เกินไป"})
        rate_tag = f"pw|{key}"
        raw = secrets.token_urlsafe(32)
        session = secrets.token_urlsafe(12)
        same_device = False

        def assign(room: dict, keep_same_device: bool = False) -> dict:
            if keep_same_device:
                # เครื่องเดิมยึดต่อ: คงคุกกี้ ผู้ดูแล คิว เพลง รหัส/QR และ room_id ไว้ครบ
                old_session = room["host_session"]
                if old_session:
                    room["same_device_replaced"][old_session] = time.time()
                    _prune_room_maps(room, time.time())
                room["host_session"] = session
                room["host_seen"] = time.time()
                room["host_expires_at"] = room["host_seen"] + COOKIE_MAX_AGE
                bump(room)
                return {"room": key, "cmdSeq": room["cmd_seq"], "hostSession": session, "roomId": room.get("room_id", "")}
            room["admins"].clear()
            room["same_device_replaced"].clear()
            room["host_token_hash"] = _hash_token(raw)
            room["host_session"] = session
            room["host_seen"] = time.time()
            room["host_expires_at"] = room["host_seen"] + COOKIE_MAX_AGE
            bump(room)
            return {"room": key, "cmdSeq": room["cmd_seq"], "hostSession": session, "roomId": room.get("room_id", "")}

        while True:
            room = get_room(key)
            created = room is None or bool(room["closed"])
            if created:
                peer = self._client_ip()
                if not rate_check_and_hit("create|global", limit=MAX_ROOM_CREATES_PER_MIN, window=60.0):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                if peer and (TRUST_PROXY or peer not in ("127.0.0.1", "::1")):
                    if not rate_check_and_hit(f"create|{peer}", limit=10, window=60.0):
                        return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                with LOCK:
                    active_rooms = sum(1 for r in ROOMS.values() if not r["closed"])
                    if active_rooms >= MAX_ROOMS:
                        return self._json(503, {"error": "ลองอีกครั้งในอีกสักครู่"})
                pw_hash = _hash_password(password)
                candidate = new_room(key, pw_hash)
                with LOCK:
                    if ROOMS.get(key) is not room:
                        continue
                    active_rooms = sum(1 for r in ROOMS.values() if not r["closed"])
                    if active_rooms >= MAX_ROOMS:
                        return self._json(503, {"error": "ลองอีกครั้งในอีกสักครู่"})
                    if len(ROOMS) >= MAX_ROOMS + 100:
                        closed_items = sorted(
                            ((k, r.get("closed_at") or 0.0) for k, r in ROOMS.items() if r["closed"]),
                            key=lambda kv: kv[1],
                        )
                        for old_key, _ in closed_items[: max(1, len(ROOMS) - MAX_ROOMS)]:
                            ROOMS.pop(old_key, None)
                    reply = assign(candidate)
                    ROOMS[key] = candidate
                break
            if not rate_acquire(rate_tag):
                return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
            failed = False
            try:
                with room["cond"]:
                    if room["closed"]:
                        continue
                    saved_pw = room["password"]
                # Run expensive scrypt outside room["cond"] so live SSE/playback never stalls.
                ok = _verify_password(password, saved_pw)
                if not ok:
                    failed = True
                    return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
                with room["cond"]:
                    if room["closed"] or room["password"] != saved_pw:
                        continue
                    same_device = self._is_host(room, None)
                    if not same_device and host_active(room) and body.get("force") is not True:
                        return self._json(409, {"error": "ห้องนี้มีจอใหญ่อยู่แล้ว"})
                    reply = assign(room, keep_same_device=same_device)
                    break
            finally:
                rate_release(rate_tag, failed=failed)
        save_rooms()
        reply["created"] = created
        reply["joinUrl"] = f"{PUBLIC_URL}{BASE_PATH}/r/{urllib.parse.quote(key, safe='')}"
        cookies = () if same_device else [self._set_auth_cookie(key, raw, HOST_COOKIE)]
        return self._json(200, reply, cookies=cookies)

    def _login_admin(self, body: dict):
        room = get_or_die(body.get("room", ""))
        key = room["key"]
        rate_tag = f"pw|{key}"
        password = body.get("password")
        if not isinstance(password, str) or len(password) > MAX_PASSWORD_CHARS or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            if not rate_acquire(rate_tag):
                return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
            rate_release(rate_tag, failed=True)
            return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
        if not rate_acquire(rate_tag):
            return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
        failed = False
        try:
            with room["cond"]:
                if room["closed"]:
                    raise RoomClosed(room["closed"])
                saved_pw = room["password"]
            ok = _verify_password(password, saved_pw)
            if not ok:
                failed = True
                return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
            with room["cond"]:
                if room["closed"]:
                    raise RoomClosed(room["closed"])
                if room["password"] != saved_pw:
                    failed = True
                    return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
                raw = secrets.token_urlsafe(32)
                room["admins"].pop(self._cookie_key(room, ADMIN_COOKIE), None)
                room["admins"][_hash_token(raw)] = time.time()
                _prune_room_maps(room, time.time())
                bump(room)
        finally:
            rate_release(rate_tag, failed=failed)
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
                return self._json(200, {"nickname": guest["nickname"], "roomId": room.get("room_id", "")})

            nickname = guest_nickname(body)
            stored_invite = room["guest_invite"]
            pin = invite_pin(stored_invite)
            invite = body.get("invite", "")
            if invite:
                inv_tag = f"inv|{room['key']}|{self._client_ip()}"
                if not rate_acquire(inv_tag, limit=15, window=40.0):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                inv_ok = (
                    bool(pin)
                    and isinstance(invite, str)
                    and invite.isascii()
                    and secrets.compare_digest(invite, stored_invite)
                )
                rate_release(inv_tag, failed=not inv_ok)
                if not inv_ok:
                    return self._json(403, {"error": "คำเชิญไม่ถูกต้องหรือหมดอายุแล้ว", "code": "invalid_invite"})
            else:
                rate_tag = f"join|{_hash_token(stored_invite or room['key'])}"
                if not rate_acquire(rate_tag):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                failed = False
                try:
                    entered_pin = body.get("pin", "")
                    if (
                        not pin
                        or not isinstance(entered_pin, str)
                        or not re.fullmatch(r"[0-9]{6}", entered_pin)
                        or not secrets.compare_digest(entered_pin, pin)
                    ):
                        failed = True
                        return self._json(403, {"error": "รหัสเข้าห้องไม่ถูกต้อง"})
                finally:
                    rate_release(rate_tag, failed=failed)

            # เข้าซ้ำด้วยคุกกี้ตัวตนเดิมในรอบห้องเดิม: คืนตัวตนเดิม ใช้ชื่อเดิมหรือชื่อใหม่ก็ได้
            # ถ้าคนอื่น (คนละคุกกี้) พยายามใช้ชื่อที่มีเจ้าของแล้ว จะถูกปฏิเสธ
            devices = room.setdefault("guest_devices", {})
            room_id = room.get("room_id", "")
            raw_device = self._cookie_token(room["key"], GUEST_ID_COOKIE)
            device = devices.get(_hash_token(raw_device)) if raw_device else None
            if device and device.get("room_id") == room_id:
                guest_id = device["id"]
                old_nick = device.get("nickname", "")
                if not _claim_nickname_locked(room, guest_id, nickname, old_nick):
                    return self._json(409, {"error": "ชื่อเล่นนี้มีคนใช้แล้ว", "code": "nickname_taken"})
                device["nickname"] = nickname
                if nickname != old_nick:
                    _update_guest_songs_nickname_locked(room, guest_id, nickname)
                device_token = raw_device
            else:
                guest_id = secrets.token_urlsafe(12)
                if not _claim_nickname_locked(room, guest_id, nickname):
                    return self._json(409, {"error": "ชื่อเล่นนี้มีคนใช้แล้ว", "code": "nickname_taken"})
                device_token = secrets.token_urlsafe(32)
                devices[_hash_token(device_token)] = {
                    "id": guest_id,
                    "nickname": nickname,
                    "room_id": room_id,
                }

            now = time.time()
            token = secrets.token_urlsafe(32)
            guest = {
                "id": guest_id,
                "nickname": nickname,
                "expires_at": now + COOKIE_MAX_AGE,
            }
            room["guest_sessions"][_hash_token(token)] = guest
            touch_guest(room, guest["id"])
            _prune_room_maps(room, now)
            bump(room)
        save_rooms()
        cookies = [
            self._set_auth_cookie(room["key"], token, GUEST_COOKIE),
            self._set_auth_cookie(room["key"], device_token, GUEST_ID_COOKIE),
        ]
        return self._json(200, {"nickname": nickname, "roomId": room_id}, cookies=cookies)

    def _rename_guest(self, room: dict, body: dict):
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            guest = self._guest(room)
            if not guest:
                raise GuestJoinRequired
            old_nickname = guest["nickname"]
            nickname = guest_nickname(body)
            room_id = room.get("room_id", "")
            if nickname == old_nickname:
                return self._json(200, {"nickname": nickname, "roomId": room_id})
            if not rate_check_and_hit(f"nick|{room['key']}|{guest['id']}", limit=15, window=10.0):
                return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
            if not _claim_nickname_locked(room, guest["id"], nickname, old_nickname):
                return self._json(409, {"error": "ชื่อเล่นนี้มีคนใช้แล้ว", "code": "nickname_taken"})
            guest["nickname"] = nickname
            raw_device = self._cookie_token(room["key"], GUEST_ID_COOKIE)
            if raw_device:
                device = (room.get("guest_devices") or {}).get(_hash_token(raw_device))
                if device and device.get("id") == guest["id"] and device.get("room_id") == room_id:
                    device["nickname"] = nickname
            _update_guest_songs_nickname_locked(room, guest["id"], nickname)
            bump(room)
        save_rooms()
        return self._json(200, {"nickname": nickname, "roomId": room_id})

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
                return self._host_unauthorized(room, session)
            invite = room["guest_invite"]
            pin = invite_pin(invite)
            created = not pin
            if created:
                pin = f"{secrets.randbelow(1_000_000):06d}"
                invite = invite_cipher().encrypt(pin.encode("ascii")).decode("ascii")
                room["guest_invite"] = invite
        if created:
            save_rooms()
        base = self._effective_origin()
        cache_key = (invite, base)
        with _QR_LOCK:
            qr = _INVITE_QR_CACHE.get(cache_key)
            if qr is not None:
                _INVITE_QR_CACHE.move_to_end(cache_key)
        if qr is None:
            url = f"{base}{BASE_PATH}/r/{urllib.parse.quote(room['key'], safe='')}#invite={invite}"
            qr = base64.b64encode(self._qr_svg(url)).decode("ascii")
            with _QR_LOCK:
                _INVITE_QR_CACHE[cache_key] = qr
                _INVITE_QR_CACHE.move_to_end(cache_key)
                while len(_INVITE_QR_CACHE) > 256:
                    _INVITE_QR_CACHE.popitem(last=False)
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
            # A play request is not proof that the media actually started.
            # Wait for a position report from the player before advancing the public clock.
            room["playback_reported_id"] = ""
            if control:
                room["playback_revision"] = revision
        elif "pos" in body and room["playing"] and now_id:
            # Position samples without a play/pause command come from the active player.
            room["playback_reported_id"] = now_id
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
        file_path = (PUBLIC_DIR / filename).resolve()
        if not file_path.is_relative_to(PUBLIC_DIR_RESOLVED):
            return self._send(404, b"not found", "text/plain")
        try:
            st = file_path.stat()
        except OSError:
            return self._send(404, b"not found", "text/plain")
        if not file_path.is_file():
            return self._send(404, b"not found", "text/plain")
        with _STATIC_LOCK:
            cached = _STATIC_CACHE.get(filename)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            _, _, raw, gz, etag, ctype, cache_ctrl = cached
        else:
            raw = file_path.read_bytes()
            suffix = file_path.suffix.lower()
            ctype = CONTENT_TYPES.get(suffix, "application/octet-stream")
            gz = gzip.compress(raw, compresslevel=6) if suffix in _COMPRESSIBLE_EXTS and len(raw) >= 256 else None
            etag = f'"{hashlib.sha256(raw).hexdigest()[:20]}"'
            cache_ctrl = (
                "public, max-age=86400"
                if filename.startswith("guide/") or filename == "favicon.svg"
                else "no-cache"
            )
            with _STATIC_LOCK:
                _STATIC_CACHE[filename] = (st.st_mtime_ns, st.st_size, raw, gz, etag, ctype, cache_ctrl)
        csp = ""
        referrer = "no-referrer"
        permissions = ""
        coop = False
        if file_path.suffix.lower() == ".html":
            is_host_page = filename == "host.html"
            csp = HOST_CSP if is_host_page else GUEST_CSP
            referrer = "strict-origin-when-cross-origin" if is_host_page else "no-referrer"
            permissions = HOST_PERMISSIONS if is_host_page else GUEST_PERMISSIONS
            coop = True
        return self._send(
            200,
            raw,
            ctype,
            csp=csp,
            cache_control=cache_ctrl,
            etag=etag,
            gzip_body=gz,
            referrer=referrer,
            permissions=permissions,
            coop=coop,
            vary_encoding=(gz is not None),
        )

    @staticmethod
    def _qr_svg(data: str) -> bytes:
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=4)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        return img.to_string()

    def _is_allowed_qr_data(self, data: str) -> bool:
        if len(data) > 600 or CONTROL_OR_BIDI_RE.search(data):
            return False
        try:
            parts = urllib.parse.urlsplit(data)
        except ValueError:
            return False
        if parts.scheme not in ("http", "https") or parts.username is not None or parts.password is not None:
            return False
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin == PUBLIC_ORIGIN:
            return True
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and self._is_loopback_dev_host(hosts[0]) and origin == f"http://{hosts[0]}"

    def _qr(self, data: str):
        if not rate_check_and_hit(f"qr|{self._client_ip()}", limit=30, window=10.0):
            return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
        data = (data or "").strip() or PUBLIC_URL
        if not self._is_allowed_qr_data(data):
            return self._json(400, {"error": "ข้อมูลคำขอไม่ถูกต้อง"})
        with _QR_LOCK:
            svg = _QR_CACHE.get(data)
            if svg is not None:
                _QR_CACHE.move_to_end(data)
        if svg is None:
            svg = self._qr_svg(data)
            with _QR_LOCK:
                _QR_CACHE[data] = svg
                _QR_CACHE.move_to_end(data)
                while len(_QR_CACHE) > 128:
                    _QR_CACHE.popitem(last=False)
        return self._send(200, svg, "image/svg+xml", csp=SVG_CSP, cache_control="private, max-age=300")

    def _sse(self, room: dict, role: str, session_key: str, host_session: str = ""):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self._apply_security_headers(csp=API_CSP)
        self.end_headers()
        self.wfile.write(b"retry: 2000\n\n")
        self.wfile.flush()

        cond = room["cond"]
        last_seq = -1
        last_admin = False
        admin_key = self._cookie_key(room, ADMIN_COOKIE) if role == "guest" else ""
        try:
            while True:
                state_obj = None
                replaced = False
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
                            if host_session and not secrets.compare_digest(host_session, room["host_session"]):
                                if host_session in room["same_device_replaced"]:
                                    replaced = True
                                else:
                                    return
                            else:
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
                        if not replaced and (room["seq"] != last_seq or last_admin != admin):
                            last_seq = room["seq"]
                            last_admin = admin
                            state_obj = public_state(room, guest)
                            if guest:
                                state_obj["admin"] = admin
                if replaced:
                    # แท็บใหม่จากเครื่องเดิมยึดจอต่อแล้ว ให้แท็บเก่ากลับหน้าแรกเงียบ ๆ
                    self.wfile.write(b"event: replaced\ndata: {}\n\n")
                    self.wfile.flush()
                    return
                if closed:
                    self.wfile.write(
                        b"event: closed\ndata: "
                        + json.dumps({"reason": closed}, separators=(",", ":")).encode("utf-8")
                        + b"\n\n"
                    )
                    self.wfile.flush()
                    return
                if state_obj is not None:
                    payload = json.dumps(state_obj, separators=(",", ":")).encode("utf-8")
                    self.wfile.write(b"event: state\ndata: " + payload + b"\n\n")
                else:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            self.close_connection = True


def main():
    def stop(_signum, _frame):
        raise KeyboardInterrupt

    with BoundedThreadingHTTPServer((HOST, PORT), Handler) as server:
        invite_cipher()
        load_rooms()
        signal.signal(signal.SIGTERM, stop)
        threading.Thread(target=cleanup_worker, daemon=True).start()
        threading.Thread(target=_warm_youtube, daemon=True).start()
        for _ in range(4):
            threading.Thread(target=metadata_worker, daemon=True).start()
        print(f"[waterweb] open {PUBLIC_URL}  (listening on {HOST}:{PORT})")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            save_rooms(required=True)


if __name__ == "__main__":
    main()
