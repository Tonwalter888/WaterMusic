#!/usr/bin/env python3
"""WaterMusic — "Music Shooter"-style party jukebox.

Guests join with a nickname and a room PIN or encrypted QR invitation. A YouTube
link queues instantly; text searches YouTube. The big screen plays the previews
(youtube preview player, left) with the queue always live on the right.
An admin password gives remote control from any device.

Live updates over Server-Sent Events.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet, InvalidToken

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
ROOMS_FILE = BASE_DIR / "rooms.json"

HOST = os.environ.get("WATERWEB_HOST", "127.0.0.1")
PORT = int(os.environ.get("WATERWEB_PORT", "8080"))
PUBLIC_URL = os.environ.get(
    "WATERWEB_PUBLIC_URL", "https://waterserver.freeddns.org"
).rstrip("/")
BASE_PATH = (os.environ.get("WATERWEB_BASE") or "").rstrip("/")   # โดเมนเพลงเปิดที่ root ไม่ต้องมี /music

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
# อักขระที่ทำให้ลิงก์/QR พัง เวลาใส่ใน URL
NAME_BAD_RE = re.compile(r'[/\\?#%&=+:;@$^*"<>|{}\[\]`]')
MAX_QUEUE = 300
GUEST_STALE = 75          # seconds until a guest is no longer counted online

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
            salt = bytes.fromhex(saved["salt"])
            key = hashlib.scrypt((password or "").encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, maxmem=2 ** 25)
            return secrets.compare_digest(key.hex(), saved["hash"])
        if isinstance(saved, str) and saved:
            # ห้องเก่าที่ยังเก็บรหัสแบบเดิม (เคลื่อนย้ายอัตโนมัติ)
            return secrets.compare_digest(saved, password or "")
    except Exception:  # noqa: BLE001
        return False
    return False


@lru_cache(maxsize=1)
def invite_cipher() -> Fernet:
    state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "watermusic"
    key_file = state_dir / f"{_hash_token(str(BASE_DIR))[:16]}.key"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not key_file.exists():
        # Publish a complete key atomically, without replacing another process's key.
        with tempfile.NamedTemporaryFile(dir=state_dir) as temp:
            temp.write(Fernet.generate_key())
            temp.flush()
            try:
                os.link(temp.name, key_file)
            except FileExistsError:
                pass
    return Fernet(key_file.read_bytes())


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


def rate_limited(tag: str, limit: int = 5, window: float = 40.0) -> bool:
    now = time.time()
    with RATE_LOCK:
        hits = [t for t in RATE_HITS.get(tag, []) if now - t < window]
        RATE_HITS[tag] = hits
        return len(hits) >= limit


def rate_fail(tag: str) -> None:
    with RATE_LOCK:
        RATE_HITS.setdefault(tag, []).append(time.time())
        if len(RATE_HITS) > 4096:
            RATE_HITS.clear()
HOST_TIMEOUT = 300        # close the room if the big screen is gone this long
ROOM_TTL_AFTER_CLOSE = 300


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
    if any(ord(c) < 32 or ord(c) == 127 for c in n):
        return False
    if n.strip(".") == "":   # ".", ".." ฯลฯ
        return False
    return True


def new_room(key: str, password: str) -> dict:
    return {
        "key": key,
        "password": password,
        "host_token_hash": "",   # เก็บเฉพาะค่า hash — ตัวจริงออกให้ตอน claim เท่านั้น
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
        raise LookupError("ไม่พบห้องชื่อนี้")
    if room["closed"]:
        raise RoomClosed(room["closed"])
    return room


class RoomClosed(Exception):
    pass


class GuestJoinRequired(Exception):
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


def host_active(room: dict) -> bool:
    return bool(room.get("host_token_hash")) and (time.time() - room["host_seen"]) < 45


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


def save_rooms():
    try:
        with SAVE_FILE_LOCK:
            tmp = ROOMS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_dumpable()), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(ROOMS_FILE)
    except Exception:  # noqa: BLE001
        pass


def load_rooms():
    try:
        data = json.loads(ROOMS_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    for key, snap in data.items():
        room = new_room(snap["key"], snap.get("password", ""))
        room.update({k: v for k, v in snap.items() if k not in ("cond",)})
        room["cond"] = threading.Condition()
        room["seen"] = {}
        # อัปเกรดข้อมูลเก่า: โทเคนดิบ -> hash
        if snap.get("host_token") and not room.get("host_token_hash"):
            room["host_token_hash"] = _hash_token(snap["host_token"])
        room.pop("host_token", None)
        # อัปเกรดรหัสผ่านห้องเก่า (plain) เป็น hash ทันทีที่โหลด
        if isinstance(room.get("password"), str):
            room["password"] = _hash_password(room["password"])
        adm = room.get("admins") or {}
        if adm and any(len(k) != 64 for k in adm):
            room["admins"] = {_hash_token(k): v for k, v in adm.items()}
        if room["closed"]:
            room["closed_at"] = room.get("closed_at") or time.time()
        ROOMS[key] = room


# --------------------------------------------------------------------------- #
# YouTube helpers
# --------------------------------------------------------------------------- #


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
                if vid and vid not in seen:
                    seen.add(vid)
                    thumbs = (vr.get("thumbnail") or {}).get("thumbnails") or []
                    thumb = (
                        thumbs[-1]["url"]
                        if thumbs
                        else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    )
                    if thumb.startswith("//"):
                        thumb = "https:" + thumb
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


def _watch_details(video_id: str) -> dict:
    url = f"https://www.youtube.com/watch?v={video_id}"
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Cookie": "CONSENT=YES+1"}
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        html = resp.read().decode("utf-8", "replace")
    marker = "var ytInitialPlayerResponse = "
    idx = html.find(marker)
    if idx < 0:
        return {}
    start = html.index("{", idx)
    data, _ = json.JSONDecoder().raw_decode(html[start:])
    details = data.get("videoDetails") or {}
    thumbs = (details.get("thumbnail") or {}).get("thumbnails") or []
    secs = int(details.get("lengthSeconds") or 0)
    return {
        "title": details.get("title", ""),
        "author": details.get("author", ""),
        "duration": None if secs == 0 or secs > 108000 else secs,
        "thumb": thumbs[-1]["url"] if thumbs else "",
    }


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
            for key, value in _watch_details(video_id).items():
                if value and not item.get(key):
                    item[key] = value
        except Exception:  # noqa: BLE001
            pass

    if not item["title"]:
        item["title"] = f"YouTube video {video_id}"
    item["art"] = re.sub(
        r"/[^/]+$", "/hqdefault.jpg", item["thumb"].split("?")[0]
    )
    return item


# --------------------------------------------------------------------------- #
# Queue operations
# --------------------------------------------------------------------------- #


META_CACHE: dict = {}
META_LOCK = threading.Lock()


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
    except (TypeError, ValueError):
        n = 0
    return n if 0 < n <= 86400 else None


def enrich_item(room: dict, item: dict) -> None:
    """ดึงชื่อ/ปกจริงแบบเบื้องหลัง แล้วเด้งอัปเดตให้ทุกจอ (ไม่ขวางคิว)"""
    def work():
        try:
            vid = item["videoId"]
            info = meta_cached(vid) or link_item(vid)
            meta_store(vid, info)
            item["title"] = info.get("title") or item["title"]
            item["author"] = info.get("author") or item["author"]
            item["thumb"] = info.get("thumb") or item["thumb"]
            item["art"] = info.get("art") or item.get("art") or item["thumb"]
            if info.get("duration"):
                item["duration"] = info["duration"]
                if room.get("now") is item:
                    room["dur"] = info["duration"]
            bump(room)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=work, daemon=True).start()


def make_item(info: dict, guest: dict | None) -> dict:
    return {
        "id": secrets.token_urlsafe(6),
        "videoId": info["videoId"],
        "title": info["title"],
        "author": info.get("author", ""),
        "thumb": info.get("thumb") or f"https://i.ytimg.com/vi/{info['videoId']}/hqdefault.jpg",
        "art": info.get("art") or info.get("thumb"),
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
        room["seen"].clear()
        bump(room)
    save_rooms()
    return reason


def cleanup_worker():
    while True:
        time.sleep(20)
        now = time.time()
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
                elif room.get("host_token_hash") and room["host_seen"] and now - room["host_seen"] > HOST_TIMEOUT:
                    close_room(room, "timeout")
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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WaterMusic"

    def log_message(self, fmt, *args):
        pass

    # ---- plumbing -------------------------------------------------------- #

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj, cookies=()) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for c in cookies or ():
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8", "replace") or "{}")

    @staticmethod
    def _cookie_name(room_key_name: str, prefix: str) -> str:
        return prefix + "_" + hashlib.sha256(room_key_name.encode("utf-8")).hexdigest()[:12]

    def _cookie_token(self, room: dict, prefix: str = "wmt") -> str:
        name = self._cookie_name(room["key"], prefix)
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name and v:
                return urllib.parse.unquote(v)
        return ""

    def _token(self, room: dict, explicit: str = "") -> str:
        return explicit or self._cookie_token(room)

    def _is_host(self, room: dict, token: str = "") -> bool:
        token = self._token(room, token)
        return bool(token) and secrets.compare_digest(
            _hash_token(token), room.get("host_token_hash") or ""
        )

    def _is_admin(self, room: dict, token: str = "") -> bool:
        token = self._token(room, token)
        return bool(token) and _hash_token(token) in (room.get("admins") or {})

    def _is_staff(self, room: dict, token: str = "") -> bool:
        return self._is_host(room, token) or self._is_admin(room, token)

    def _guest_key(self, room: dict) -> str:
        token = self._cookie_token(room, "wmg")
        return _hash_token(token) if token else ""

    def _guest(self, room: dict) -> dict | None:
        return room["guest_sessions"].get(self._guest_key(room))

    def _room_participant(self, room: dict, token: str | None) -> tuple[dict | None, bool]:
        if room["closed"]:
            raise RoomClosed(room["closed"])
        guest = self._guest(room)
        # A blank token on the guest page means the caller is acting as a listener.
        staff = token != "" and self._is_staff(room, token or "")
        if not guest and not staff:
            raise GuestJoinRequired
        return guest, staff

    @classmethod
    def _set_auth_cookie(cls, room_key_name: str, raw: str, prefix: str = "wmt", max_age: int = 1209600) -> str:
        name = cls._cookie_name(room_key_name, prefix)
        return (
            f"{name}={urllib.parse.quote(raw)}; Path=/; Max-Age={max_age}; "
            "HttpOnly; Secure; SameSite=Lax"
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
                return self._json(200, {"results": yt_search(query.get("q", ""))})

            if path == "/wm/room":
                room = get_room(query.get("room", ""))
                if not room:
                    return self._json(404, {"error": "ไม่พบห้องชื่อนี้"})
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    guest = self._guest(room)
                    staff_token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                    if not guest and not self._is_staff(room, staff_token):
                        raise GuestJoinRequired
                    if guest:
                        touch_guest(room, guest["id"])
                    state = public_state(room, guest)
                return self._json(200, state)

            if path == "/wm/admin/check":
                room = get_room(query.get("room", ""))
                token = query.get("token", "")
                if room and room["closed"]:
                    return self._room_closed(room["closed"])
                if not room or not self._is_admin(room, token):
                    return self._json(401, {"error": "โทเคนผู้ดูแลไม่ถูกต้อง"})
                return self._json(200, {"ok": True})

            if path == "/wm/host/check":
                room = get_room(query.get("room", ""))
                if not room:
                    return self._json(404, {"error": "ไม่พบห้องชื่อนี้"})
                if room["closed"]:
                    return self._room_closed(room["closed"])
                if not self._is_host(room, query.get("token", "")):
                    return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                room["host_seen"] = time.time()
                return self._json(200, {"ok": True, "cmdSeq": room["cmd_seq"]})

            m = re.match(r"^/wm/events$", path)
            if m:
                room = get_room(query.get("room", ""))
                if not room:
                    return self._json(404, {"error": "ไม่พบห้องชื่อนี้"})
                token = query.get("token", "")
                role = query.get("role", "guest")
                guest_key = ""
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if role == "guest":
                        guest_key = self._guest_key(room)
                        guest = room["guest_sessions"].get(guest_key)
                        if not guest:
                            raise GuestJoinRequired
                        touch_guest(room, guest["id"])
                        bump(room)
                    elif role == "host":
                        if not self._is_host(room, token):
                            return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                        room["host_seen"] = time.time()
                    elif role == "admin":
                        if not self._is_admin(room, token):
                            return self._json(401, {"error": "โทเคนผู้ดูแลไม่ถูกต้อง"})
                    else:
                        return self._json(400, {"error": "ไม่รู้จักคำสั่งนี้"})
                return self._sse(room, role == "host", guest_key)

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
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": str(exc)})

    def do_POST(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if (
                (path.startswith("/wm/guest/") or path in (
                    "/wm/add", "/wm/remove", "/wm/skip", "/wm/host/song-limit"
                ))
                and self.headers.get_content_type() != "application/json"
            ):
                return self._json(415, {"error": "กรุณาส่งข้อมูลแบบ JSON"})
            body = self._read_json()
            if path == "/wm/guest/join":
                return self._join_guest(get_or_die(body.get("room", "")), body)
            if path == "/wm/guest/nickname":
                return self._rename_guest(get_or_die(body.get("room", "")), body)
            if path == "/wm/guest/leave":
                return self._leave_guest(room_key(body.get("room", "")))

            if path == "/wm/add":
                room = get_or_die(body.get("room", ""))
                token = body.get("token")
                _, staff = self._room_participant(room, token)
                if not room.get("accepting", True) and not staff:
                    return self._json(403, {"error": "ห้องปิดรับเพลงชั่วคราว"})
                info = None
                vid = None
                if body.get("url"):
                    vid = extract_video_id(body["url"])
                    if not vid:
                        return self._json(400, {"error": "ไม่รู้จักลิงก์ YouTube นี้"})
                elif body.get("videoId") and VIDEO_ID_RE.match(body["videoId"]):
                    vid = body["videoId"]
                else:
                    return self._json(400, {"error": "ไม่มีเพลงให้เพิ่ม"})
                # ข้อมูลที่หน้าเว็บส่งมา (ผลค้นหา) หรือคิวที่เคยเจอ = ใช้เลย ไม่ต้องรอเน็ต
                cached = meta_cached(vid)
                if not cached and body.get("title"):
                    cached = {
                        "videoId": vid,
                        "title": _clean_str(body.get("title"), 200),
                        "author": _clean_str(body.get("author"), 100),
                        "duration": _num_dur(body.get("duration")),
                        "thumb": _clean_str(body.get("thumb"), 300),
                    }
                if cached:
                    info = dict(cached)
                    if info.get("title"):
                        meta_store(vid, info)
                else:
                    # ตอบทันทีด้วยข้อมูลพื้นฐาน แล้วค่อยเติมชื่อจริงเบื้องหลัง
                    info = {
                        "videoId": vid,
                        "title": "YouTube video " + vid,
                        "author": "",
                        "duration": _num_dur(body.get("duration")),
                        "thumb": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    }
                with room["cond"]:
                    # A guest may have left while the request was processing.
                    guest, staff = self._room_participant(room, token)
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
                    bump(room)
                if not cached:
                    enrich_item(room, item)   # เติมชื่อ/ปกจริงเบื้องหลัง ไม่ขวางการตอบ
                return self._json(200, {"item": decorated(item, viewer), "pos": pos})

            if path == "/wm/remove":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    guest, staff = self._room_participant(room, body.get("token"))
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
                    guest, staff = self._room_participant(room, body.get("token"))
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

            if path == "/wm/host/claim":
                key = room_key(body.get("room", ""))
                password = body.get("password", "")
                if not valid_name(key):
                    return self._json(
                        400,
                        {
                            "error": "ชื่อห้องใช้ได้ 1-40 ตัวอักษร ห้ามมีอักขระพัง URL เช่น / ? # % & = + : ; \" < > | และห้ามเป็นจุดล้วน"
                        },
                    )
                if not password:
                    return self._json(400, {"error": "ต้องตั้งรหัสผ่าน"})
                rl_tag = f"pw|{key}"   # คิดรวมทั้งระบบ (ไม่แยกราย IP — เหมาะกับเน็ตที่ใช้ IP ร่วมกัน)
                if rate_limited(rl_tag):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                room = get_room(key)
                created = False
                if room is not None and room["closed"]:
                    # a closed (collapsed) room must never block its key —
                    # drop it so a brand-new room can use the same name
                    with LOCK:
                        ROOMS.pop(key, None)
                    save_rooms()
                    room = None
                if not room:
                    room = new_room(key, _hash_password(password))
                    with LOCK:
                        ROOMS[key] = room
                    created = True
                elif not _verify_password(password, room["password"]):
                    rate_fail(rl_tag)
                    return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
                elif host_active(room) and not body.get("force"):
                    return self._json(409, {"error": "ห้องนี้มีจอใหญ่อยู่แล้ว"})
                room["admins"] = {}   # โทเคนผู้ดูแลชุดเก่าหมดอายุแบบเงียบ ไม่ต้องแจ้งใคร
                host_raw = secrets.token_urlsafe(16)
                room["host_token_hash"] = _hash_token(host_raw)
                room["host_seen"] = time.time()
                bump(room)
                return self._json(
                    200,
                    {
                        "room": room["key"],
                        "token": host_raw,
                        "created": created,
                        "cmdSeq": room["cmd_seq"],
                        "joinUrl": f"{PUBLIC_URL}{BASE_PATH}/r/{urllib.parse.quote(room['key'], safe='')}",
                    },
                    cookies=[self._set_auth_cookie(room["key"], host_raw)],
                )

            if path == "/wm/host/invite":
                return self._host_invite(get_or_die(body.get("room", "")), body.get("token", ""))

            if path == "/wm/host/move":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if not self._is_staff(room, body.get("token", "")):
                        return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น"})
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
                    if not self._is_staff(room, body.get("token", "")):
                        return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น"})
                    room["queue"].clear()
                    bump(room)
                return self._json(200, "ok")

            if path == "/wm/host/pos":
                room = get_room(body.get("room", ""))
                if not room:
                    return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                with room["cond"]:
                    if not self._is_host(room, body.get("token", "")):
                        return self._json(401, {"error": "ไม่ใช่จอใหญ่ของห้องนี้"})
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    room["host_seen"] = time.time()
                    self._update_playback(room, body)
                return self._json(200, "ok")

            if path == "/wm/host/accepting":
                room = get_or_die(body.get("room", ""))
                if not self._is_staff(room, body.get("token", "")):
                    return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น"})
                room["accepting"] = bool(body.get("on", True))
                bump(room)
                return self._json(200, "ok")

            if path == "/wm/host/song-limit":
                room = get_or_die(body.get("room", ""))
                with room["cond"]:
                    if room["closed"]:
                        raise RoomClosed(room["closed"])
                    if not self._is_staff(room, body.get("token", "")):
                        return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น"})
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
                if not self._is_staff(room, body.get("token", "")):
                    return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น"})
                action = body.get("action", "")
                if action not in ("toggle", "restart", "volup", "voldown", "fullscreen"):
                    return self._json(400, {"error": "ไม่รู้จักคำสั่งนี้"})
                room["cmd"] = action
                room["cmd_seq"] += 1
                bump(room)
                return self._json(200, "ok")

            if path == "/wm/admin/login":
                room = get_or_die(body.get("room", ""))
                rl_tag = f"pw|{room['key']}"   # ชุดเดียวกับการเปิดห้อง นับรวมกัน
                if rate_limited(rl_tag):
                    return self._json(429, {"error": "ลองอีกครั้งในอีกสักครู่"})
                if not _verify_password(body.get("password", ""), room["password"]):
                    rate_fail(rl_tag)
                    return self._json(403, {"error": "รหัสห้องไม่ถูกต้อง"})
                token = secrets.token_urlsafe(16)
                room["admins"][_hash_token(token)] = time.time()
                return self._json(
                    200,
                    {"token": token},
                    cookies=[self._set_auth_cookie(room["key"], token)],
                )

            if path == "/wm/admin/close":
                room = get_room(body.get("room", ""))
                if not room:
                    return self._json(404, {"error": "ไม่พบห้องชื่อนี้"})
                if not self._is_staff(room, body.get("token", "")):
                    return self._json(403, {"error": "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น"})
                reason = close_room(room, "admin")
                if reason != "admin":
                    return self._room_closed(reason)
                return self._json(200, "ok")

            return self._json(404, {"error": "not found"})
        except RoomClosed as exc:
            return self._room_closed(str(exc))
        except GuestJoinRequired:
            return self._join_required()
        except LookupError as exc:
            return self._json(404, {"error": str(exc)})
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": str(exc)})

    # ---- helpers --------------------------------------------------------- #

    def _room_closed(self, reason: str):
        return self._json(410, {"error": "ห้องนี้ถูกปิดแล้ว", "reason": reason})

    def _join_required(self):
        return self._json(401, {"error": "กรุณาเข้าห้องก่อน", "code": "join_required"})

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

            token = secrets.token_urlsafe(24)
            guest = {"id": secrets.token_urlsafe(12), "nickname": nickname}
            room["guest_sessions"][_hash_token(token)] = guest
            touch_guest(room, guest["id"])
            bump(room)
        save_rooms()
        return self._json(200, {"nickname": nickname}, cookies=[self._set_auth_cookie(room["key"], token, "wmg")])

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
            bump(room)
        save_rooms()
        return self._json(200, {"nickname": nickname})

    def _leave_guest(self, key: str):
        room = get_room(key)
        guest = None
        if room:
            with room["cond"]:
                guest = room["guest_sessions"].pop(self._guest_key(room), None)
                if guest:
                    room["seen"].pop(guest["id"], None)
                    bump(room)
        if guest:
            save_rooms()
        return self._json(200, "ok", cookies=[self._set_auth_cookie(key, "", "wmg", max_age=0)])

    def _host_invite(self, room: dict, token: str):
        with room["cond"]:
            if room["closed"]:
                raise RoomClosed(room["closed"])
            if not self._is_host(room, token):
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
        origin = self.headers.get("Origin", "")
        base = origin if origin.startswith(("http://", "https://")) else PUBLIC_URL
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

        snapshot = (room["playing"], room["fullscreen"], room.get("dur"), room.get("last_skip"), now_id)
        seek_jump = False
        if "pos" in body:
            incoming = max(0.0, float(body.get("pos") or 0))
            expected = float(room.get("pos") or 0) + (
                (time.time() - float(room.get("at") or 0)) if room.get("playing") else 0.0
            )
            seek_jump = abs(incoming - expected) > 2.5
            room["pos"] = incoming
            room["at"] = time.time()
        if body.get("dur"):
            room["dur"] = float(body["dur"])
        if "fullscreen" in body:
            room["fullscreen"] = bool(body["fullscreen"])
        if "playing" in body:
            playing = bool(body["playing"])
            # Older Host clients report transient pauses while the next video loads.
            guard = (
                not control
                and not playing
                and time.time() < float(room.get("play_guard_until") or 0)
                and float(body.get("pos") or 0) < 3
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
        return self._send(200, file_path.read_bytes(), CONTENT_TYPES.get(file_path.suffix, "application/octet-stream"))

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

    def _sse(self, room: dict, is_host: bool = False, guest_key: str = ""):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.wfile.write(b"retry: 2000\n\n")
        self.wfile.flush()

        cond = room["cond"]
        last_seq = -1
        try:
            while True:
                payload = None
                with cond:
                    if is_host:
                        room["host_seen"] = time.time()
                    guest = room["guest_sessions"].get(guest_key)
                    if guest:
                        touch_guest(room, guest["id"])
                    if not room["closed"] and room["seq"] == last_seq:
                        cond.wait(timeout=15)
                    closed = room["closed"]
                    guest = room["guest_sessions"].get(guest_key)
                    if not closed and guest_key and not guest:
                        return
                    if not closed and room["seq"] != last_seq:
                        last_seq = room["seq"]
                        payload = json.dumps(public_state(room, guest))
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
    invite_cipher()
    load_rooms()
    threading.Thread(target=cleanup_worker, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"[waterweb] listening on http://{HOST}:{PORT}  (public: {PUBLIC_URL})")
    server.serve_forever()


if __name__ == "__main__":
    main()
