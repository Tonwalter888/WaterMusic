"""Multilingual synchronized lyrics lookup for WaterMusic."""

import json
import math
import re
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import wait

_RUNTIME = None

# Recording matches are safe to reuse for the same YouTube video, but this
# cache stays local and bounded because catalog metadata can be corrected.
_ISRC_CACHE_LOCK = threading.Lock()
_ISRC_CACHE = {}
_ISRC_CACHE_LIMIT = 100
_ISRC_HIT_TTL = 6 * 60 * 60
_ISRC_MISS_TTL = 5 * 60

def configure(runtime):
    """Bind this service to the active server module and its shared state."""
    global _RUNTIME
    _RUNTIME = runtime

def runtime():
    if _RUNTIME is None:
        raise RuntimeError("service has not been configured by server.py")
    return _RUNTIME

def _lyrics_http(url: str, timeout: float = 2.5, headers=None) -> str:
    request_headers = {"User-Agent": runtime().LYRICS_UA, "Accept": "application/json, application/xml, text/plain, */*"}
    request_headers.update(headers or {})
    req = urllib.request.Request(url, headers=request_headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read(1_500_000).decode("utf-8", "replace")


def _lyrics_time(value) -> float | None:
    if value is None:
        return None
    value = str(value).strip()
    try:
        if value.endswith("ms"):
            return float(value[:-2]) / 1000
        if value.endswith("s"):
            return float(value[:-1])
        parts = value.split(":")
        if len(parts) == 3:
            return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return float(parts[0]) * 60 + float(parts[1])
        return float(value)
    except (TypeError, ValueError):
        return None


def _lyrics_duration_matches(item: dict, duration) -> bool:
    delta = _lyrics_duration_delta(item, duration)
    if delta is None:
        return True
    return delta <= _lyrics_duration_tolerance(duration)


def _lyrics_duration_tolerance(duration) -> float:
    try:
        expected = float(duration or 0)
    except (TypeError, ValueError):
        expected = 0
    return max(45, expected * 0.25)


def _lyrics_duration_delta(item: dict, duration):
    try:
        expected = float(duration or 0)
    except (TypeError, ValueError):
        expected = 0
    if expected <= 0:
        return None
    raw = item.get("duration") or item.get("duration_secs") or item.get("totalDuration")
    actual = _lyrics_time(raw)
    if actual is None:
        return None
    if actual > 10000:
        actual /= 1000
    return abs(actual - expected)


_LRC_STAMP = re.compile(r"\[(\d{1,3}):(\d{2}(?:[.:]\d{1,3})?)\]")
_WORD_LRC_STAMP = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_LRC_OFFSET = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]", re.I | re.M)
_LRC_SECTION = re.compile(
    r"^\[(?:pre[- ]?chorus|post[- ]?chorus|chorus|verse|bridge|intro|outro|hook|refrain|"
    r"instrumental)(?:\s*\d+)?\]\s*", re.I)


def _lyrics_lrc(value: str) -> list[dict]:
    """รองรับ [mm:ss:xx], แท็ก offset และแท็กเวลารายคำ <mm:ss.xx>"""
    value = value or ""
    found = _LRC_OFFSET.search(value)
    offset = int(found.group(1)) / 1000 if found else 0.0
    rows = []
    for raw in value.splitlines():
        stamps = list(_LRC_STAMP.finditer(raw))
        if not stamps:
            continue
        text = _WORD_LRC_STAMP.sub("", _LRC_STAMP.sub("", raw))
        text = _LRC_SECTION.sub("", re.sub(r"\s+", " ", text).strip()).strip()
        if not text:
            continue
        for m in stamps:
            seconds = int(m.group(1)) * 60 + float(m.group(2).replace(":", "."))
            rows.append({"time": max(0.0, seconds - offset), "text": text})
    rows.sort(key=lambda row: row["time"])
    return rows


def _lyrics_ttml(value: str) -> list[dict]:
    try:
        root = ET.fromstring(value)
    except (ET.ParseError, ValueError, TypeError):
        return []
    rows = []
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1].lower() != "p":
            continue
        at = _lyrics_time(node.attrib.get("begin") or node.attrib.get("start"))
        text = "".join(node.itertext()).replace("\n", " ").strip()
        text = re.sub(r"\s+", " ", text)
        if at is not None and text:
            rows.append({"time": at, "text": text})
    rows.sort(key=lambda row: row["time"])
    return rows


def _lyrics_plain(value: str) -> list[dict]:
    return [{"time": None, "text": line.strip()} for line in (value or "").splitlines() if line.strip()]


def _lyrics_kpoe(data: dict, duration_hint=0) -> list[dict]:
    lyrics = data.get("lyrics") if isinstance(data, dict) else None
    if not isinstance(lyrics, list):
        return []
    rows = []
    metadata = data.get("metadata") or {}
    duration = _lyrics_time(metadata.get("totalDuration")) if isinstance(metadata, dict) else None
    duration = duration or float(duration_hint or 0)
    raw_times = []
    for line in lyrics:
        if not isinstance(line, dict) or line.get("time") is None:
            continue
        try:
            raw_times.append(float(line["time"]))
        except (TypeError, ValueError):
            pass
    # LyricsPlus KPOE stores times in milliseconds; a few mirrors expose seconds instead.
    millis = bool(raw_times and (max(raw_times) > duration + 10 if duration else max(raw_times) > 10000))
    for line in lyrics:
        if not isinstance(line, dict):
            continue
        raw_time = line.get("time", line.get("startTime"))
        at = _lyrics_time(raw_time)
        if at is not None and millis:
            at /= 1000
        text = line.get("text") or ""
        if not text:
            syllables = line.get("syllabus") or line.get("syllables") or []
            if isinstance(syllables, list):
                text = "".join(str(part.get("text") or "") for part in syllables if isinstance(part, dict))
        text = re.sub(r"\s+", " ", str(text)).strip()
        if text:
            rows.append({"time": at, "text": text})
    rows.sort(key=lambda row: row["time"] if row["time"] is not None else float("inf"))
    return rows


def _lyrics_result(lines, source: str, source_url: str, *, synced=True, quality=1, match="metadata", duration=None, submitter="", submitter_url=""):
    if not lines:
        return None
    return {"lines": lines, "source": source, "sourceUrl": source_url,
            "synced": bool(synced and any(line.get("time") is not None for line in lines)),
            "quality": quality, "match": match, "duration": _lyrics_time(duration),
            "submitter": submitter or "", "submitterUrl": submitter_url or ""}


def _lyrics_artist_parts(value: str) -> list[str]:
    """Return primary and alternate catalog spellings from a video credit."""
    value = re.sub(
        r"(?i)\s*[\[(（]\s*(?:prod(?:uced)?\.?\s*(?:by\s*)?|production\s+by\s*|arranged\s+by\s*)[^\])）]*[\])）]",
        " ", value,
    )
    value = re.sub(r"(?i)\b(?:feat(?:uring)?|ft)\.?\s*", " feat ", value)
    parts = re.split(r"(?i)\s+(?:feat|ft|featuring|x|×|&|with)\s+|\s*[|｜]\s*|\s*×\s*", value)
    names = []
    for part in parts:
        aliases = re.findall(r"[\[(（]([^\])）]+)[\])）]", part)
        primary = re.sub(r"[\[(（][^\])）]*[\])）]", " ", part)
        for name in [primary, *aliases]:
            name = re.sub(r"\s+", " ", name).strip(" -|｜,")
            if name and name not in names:
                names.append(name)
    return names


def _lyrics_clean_metadata(value: str) -> str:
    return re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", str(value or ""))


def _lyrics_strip_video_labels(value: str) -> str:
    """Remove karaoke and performance labels that are not part of the song title."""
    value = re.sub(
        r"(?i)^\s*(?:karaoke(?:\s+(?:version|track|instrumental))?|instrumental|"
        r"backing[\s-]*track|sing[\s-]*along|minus[\s-]*one|คาราโอเกะ|カラオケ|노래방)"
        r"\s*[-|｜:：–—]+\s*",
        "", value,
    )
    marker = re.compile(
        r"(?i)(?:^|[\s|｜:：–—-])(?:"
        r"karaoke(?:\s+(?:version|track|instrumental))?|instrumental(?:\s+version)?|"
        r"backing[\s-]*track|sing[\s-]*along|minus[\s-]*one|no[\s-]*vocals|"
        r"without[\s-]*vocals|vocals?[\s-]*removed|คาราโอเกะ|ร้องตาม|"
        r"ไม่มีเสียงร้อง|ดนตรี|カラオケ|伴奏|노래방)"
        r"(?=\s|$|[-|｜:：–—])"
    )
    found = marker.search(value)
    if found:
        value = value[:found.start()]
    return re.sub(r"\s+", " ", value).strip(" \t-–—|｜:：")


def _lyrics_channel_is_brand(value: str) -> bool:
    channel = re.sub(
        r"(?i)\s*(?:-\s*)?(?:official\s+(?:channel|artist)|topic)\s*$", "", str(value or "")
    ).strip()
    return bool(re.search(
        r"(?i)\b(?:official|records?|music|entertainment|grammy|label|channel|topic|studio|vevo|joox|"
        r"karaoke|sing\s+king)\b|oke\s+online"
        r"|จีเอ็มเอ็ม|แกรมมี่|บ็อกซ์|ยีนแล็บ|จีนี|what\s+the\s+duck|loveis|spicydisc|smallroom",
        channel,
    ))


def _lyrics_credit_first(left: str, right: str, channel: str) -> bool:
    """Recognize artist-first credits even when the channel is a label."""
    if re.search(r"(?i)\s+(?:feat(?:uring)?|ft)\.?\s*\S|\s+[x×&]\s+", left):
        return True
    # Some label-uploaded videos put the performer and Thai title before a
    # pipe-separated English title alias, e.g. "WANYAi แว่นใหญ่ เจ็บจนพอ | Enough".
    # The label itself is not a performer credit, so recognize known artist prefixes.
    if _lyrics_channel_is_brand(channel) and re.search(r"^[A-Za-z0-9][A-Za-z0-9 '\-]*$", right):
        left_key = _lyrics_match_key(left)
        if any(left_key.startswith(_lyrics_match_key(prefix))
               for prefix in ("WANYAi แว่นใหญ่", "WANYAi")):
            return True
    channel_key = _lyrics_match_key(channel)
    left_key, right_key = _lyrics_match_key(left), _lyrics_match_key(right)
    return bool(channel_key and left_key and (channel_key in left_key or left_key in channel_key)
                and not (right_key and (channel_key in right_key or right_key in channel_key)))


def _lyrics_metadata(track: dict) -> tuple[str, str]:
    """Extract the song and primary artist from common video credits."""
    title = _lyrics_clean_metadata(track.get("title")).strip()
    channel = _lyrics_clean_metadata(track.get("author")).strip()
    title = re.sub(r"(?i)^\s*(?:\[?autoplay\]?\s*[:|\-]?\s*)?mix\s*:\s*|^\s*\[?autoplay\]?\s*[:|\-]\s*", "", title)
    # Collaboration notes are sometimes embedded in Thai video titles rather
    # than written as a separate artist credit. Keep them out of the song name.
    title = re.sub(
        r"\s*[\[(（【]\s*(?:ร่วมกับ|feat(?:uring)?\.?|ft\.?)\s*[^\])）】]+[\])）】]",
        "", title, flags=re.I,
    )
    # Video packaging can use Japanese corner quotes as well as Latin brackets.
    packaging = r"(?i)official\s*(?:music\s*)?(?:video|audio|mv)|lyrics?|เนื้อเพลง|เนื้อร้อง|karaoke|visuali[sz]er|live\s+session|special\s+version|^(?:hd|4k|joox\b.*(?:season|100\s*[x×]\s*100).*)$"
    def strip_packaging(match):
        content = match.group(1).strip()
        return " " if re.search(packaging, content) else match.group(0)
    title = re.sub(r"[\[(（【「『]([^\])）】」』]*)[\])）】」』]", strip_packaging, title)
    title = _lyrics_strip_video_labels(title)
    title = re.sub(r"(?i)\s*[-|｜–—:]*\s*(?:official\s*(?:music\s*)?(?:video|audio|mv)|lyrics?(?:\s+video)?|เนื้อเพลง|เนื้อร้อง|karaoke|special\s+version)\s*[|｜]?\s*$", "", title)
    title = re.sub(r"\s+", " ", title).strip(" \t-–—|｜")
    channel = re.sub(r"(?i)\s*(?:-\s*)?(?:official\s+(?:channel|artist)|topic)\s*$", "", channel).strip()
    credit = channel
    parts = re.split(r"\s+[-–—|｜]\s+", title, maxsplit=1)
    if len(parts) == 2:
        left, right = (part.strip(" \t|｜") for part in parts)
        if _lyrics_credit_first(left, right, channel):
            if _lyrics_channel_is_brand(channel) and re.search(r"^[A-Za-z0-9][A-Za-z0-9 '\-]*$", right):
                artist_prefix = next((prefix for prefix in ("WANYAi แว่นใหญ่", "WANYAi")
                                      if _lyrics_match_key(left).startswith(_lyrics_match_key(prefix))), "")
                if artist_prefix:
                    song_title = left[len(artist_prefix):].strip()
                    title = f"{song_title} ({right})" if song_title else right
                    credit = "WANYAi" if _lyrics_match_key(artist_prefix) in {
                        "wanyai", "wanyaiแว่นใหญ่"
                    } else artist_prefix
                else:
                    credit, title = left, right
            else:
                credit, title = left, right
        else:
            title, credit = left, right
    else:
        leading = re.match(r"(?i)^\s*(เอเชียเซเว่น|asia\s*0?7)\s+(.+?)\s*$", title)
        if leading:
            credit, title = leading.group(1), leading.group(2)
        else:
            # A feature credit may be attached to an otherwise unseparated title.
            feature = re.split(r"(?i)\s+(?:feat(?:uring)?|ft)\.?\s*", title, maxsplit=1)
            if len(feature) == 2:
                title = feature[0]
    artists = _lyrics_artist_parts(credit)
    artist = artists[0] if artists else ""
    if _lyrics_match_key(artist) in {"wanyai", "wanyaiแว่นใหญ่"}:
        artist = "WANYAi"
    if _lyrics_match_key(artist) in {"เอเชียเซเว่น", "asia7", "asia07"}:
        artist = "ASIA7"
    return title.strip(), artist


def _lyrics_query_variants(track: dict) -> list[str]:
    title, artist = _lyrics_metadata(track)
    raw = _lyrics_clean_metadata(track.get("title"))
    # Extract alternative spellings and collaborators from the original credit.
    split = re.split(r"\s+[-–—|｜]\s+", raw, maxsplit=1)
    channel = _lyrics_clean_metadata(track.get("author")).strip()
    credit = (split[0] if _lyrics_credit_first(split[0], split[1], channel) else split[1]) if len(split) == 2 else channel
    if len(split) == 2 and _lyrics_channel_is_brand(channel) and re.search(
        r"^[A-Za-z0-9][A-Za-z0-9 '\-]*$", split[1].strip()
    ):
        artist_prefix = next((prefix for prefix in ("WANYAi แว่นใหญ่", "WANYAi")
                              if _lyrics_match_key(split[0]).startswith(_lyrics_match_key(prefix))), "")
        if artist_prefix:
            credit = "WANYAi"
    credit = re.sub(r"[\[(（【「『](?:[^)\]）】」』]*(?:official|joox|lyrics|เนื้อเพลง)[^)\]）】」』]*)[\])）】」』]", " ", credit, flags=re.I)
    aliases = _lyrics_artist_parts(credit)
    if channel and not _lyrics_channel_is_brand(channel):
        aliases.extend(_lyrics_artist_parts(channel))
    collaborators = []
    for name in re.findall(
        r"[\[(（【]\s*(?:ร่วมกับ|feat(?:uring)?\.?|ft\.?)\s*([^\])）】]+)[\])）】]",
        raw, flags=re.I,
    ):
        collaborators.extend(_lyrics_artist_parts(name))

    # Thai spellings in YouTube titles often differ from the Latin artist names
    # used by lyric catalogs. Include a few established spellings as fallbacks.
    known_search_aliases = {
        "ลิปตา": ("Lipta",),
        "เมอร์": ("Mirrr",),
        "มิรร": ("Mirrr",),
        "ป๊อบปองกูล": ("Pop Pongkool",),
        "ดาเอ็นโดรฟิน": ("Da Endorphine",),
        "ทิลลี่เบิร์ด": ("Tilly Birds",),
        "ไมยราพ": ("MAIYARAP",),
        "ส้มมารี": ("Zom Marie",),
    }
    artist_search_aliases = list(aliases)
    if artist:
        artist_search_aliases.extend(known_search_aliases.get(_lyrics_match_key(artist), ()))
    collaborator_search_aliases = list(collaborators)
    for collaborator in collaborators:
        collaborator_search_aliases.extend(
            known_search_aliases.get(_lyrics_match_key(collaborator), ())
        )
    # English title aliases appear both in parentheses and after a pipe.
    title_alias = (
        re.fullmatch(r"(.+?)\s*[（(]([A-Za-z0-9][A-Za-z0-9 '\-]*)[)）]", title)
        or re.fullmatch(r"(.+?)\s*[|｜]\s*([A-Za-z0-9][A-Za-z0-9 '\-]*)", title)
    )
    base_title = title_alias.group(1).strip() if title_alias else title
    credited_artists = _lyrics_credit_artists(track)
    credit_query = " ".join(credited_artists)
    featured_artists = [name for name in credited_artists if not _lyrics_artist_matches(artist, name)]
    values = [
        f"{title} {artist}" if artist else title,
        f"{base_title} {credit_query}" if credit_query else base_title,
    ]
    if title_alias:
        values.append(f"{title_alias.group(2)} {credit_query}".strip())
    values.extend(f"{base_title} {name}" for name in featured_artists)
    values.append(f"{base_title} {artist}" if artist else base_title)
    # Search the clean song title with its embedded collaborators before
    # falling back to title-only queries; otherwise the first few provider
    # searches can all be near-duplicates of the same incorrect title.
    primary_aliases = [
        alias for alias in artist_search_aliases
        if _lyrics_artist_matches(artist, alias)
        and _lyrics_match_key(alias) != _lyrics_match_key(artist)
    ]
    featured_aliases = [
        alias for alias in [*collaborator_search_aliases, *aliases]
        if alias and not _lyrics_artist_matches(artist, alias)
    ]
    for alias in primary_aliases:
        values.append(f"{base_title} {alias}")
    for alias in featured_aliases:
        values.append(f"{base_title} {artist} {alias}".strip())
    for alias in featured_aliases:
        values.append(f"{base_title} {alias}")
    if base_title != title:
        values.append(f"{base_title} {artist}" if artist else base_title)
    if base_title != title:
        values.append(base_title)
    if title_alias:
        values.extend([f"{title_alias.group(2)} {artist}".strip(), title])
    else:
        values.append(base_title)
    for alias in aliases:
        if _lyrics_match_key(alias) != _lyrics_match_key(artist):
            values.append(f"{base_title} {alias}")
            if base_title != title:
                values.append(f"{title} {alias}")
    values.append(f"{artist} {title}" if artist else title)
    variants = []
    for value in values:
        value = re.sub(r"\s+", " ", value).strip()
        if value and value not in variants:
            variants.append(value)
    return variants


def _lyrics_match_key(value) -> str:
    """เก็บตัวอักษรและตัวเลขทุกภาษา (ญี่ปุ่น เกาหลี จีน ฯลฯ) และตัดเครื่องหมายเน้นเสียงละติน"""
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = re.sub(r"[\u0300-\u036f]", "", text)
    text = unicodedata.normalize("NFC", text)
    # หมวด L/M/N: ต้องเก็บ M ไว้ ไม่งั้นสระและวรรณยุกต์ไทยหาย
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in "LMN")


def _lyrics_title_keys(value) -> set[str]:
    """Normalize full titles and explicit bilingual/alternate-title spellings."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    if not value:
        return set()
    keys = {_lyrics_match_key(value)}
    for segment in re.split(r"\s*[|｜]\s*", value):
        base = re.sub(r"[\[(（【「『][^\])）】」』]*[\])）】」』]", " ", segment)
        keys.add(_lyrics_match_key(base))
        keys.update(_lyrics_match_key(alias) for alias in
                    re.findall(r"[\[(（【「『]([^\])）】」』]+)[\])）】」』]", segment))
    return {key for key in keys if key}


def _lyrics_title_matches(expected: str, actual: str) -> bool:
    """Require a full title or explicit alias match; avoid substring false positives."""
    return bool(_lyrics_title_keys(expected) & _lyrics_title_keys(actual))


def _lyrics_artist_matches(expected: str, actual: str) -> bool:
    """Compare artist names across common Thai and Latin catalog spellings."""
    expected_key = _lyrics_match_key(expected)
    if not expected_key or not str(actual or "").strip():
        return False
    equivalents = (
        {"ลิปตา", "lipta"},
        {"เมอร์", "มิรร", "mirrr"},
        {"ป๊อบปองกูล", "poppongkool"},
        {"ดาเอ็นโดรฟิน", "daendorphine"},
        {"ทิลลี่เบิร์ด", "tillybirds"},
        {"ไมยราพ", "maiyarap"},
        {"ส้มมารี", "zommarie"},
        {"wanyai", "แว่นใหญ่", "wanyaiแว่นใหญ่"},
        {"เอเชียเซเว่น", "asia7", "asia07"},
    )
    expected_keys = {expected_key}
    for group in equivalents:
        if expected_key in group:
            expected_keys.update(group)
    actual_names = [str(actual or ""), *_lyrics_artist_parts(str(actual or ""))]
    actual_names.extend(re.split(r"\s*[,;/]\s*", str(actual or "")))
    actual_keys = {_lyrics_match_key(name) for name in actual_names}
    return bool(expected_keys & actual_keys)


def _lyrics_credit_artists(track: dict) -> list[str]:
    """Collect the primary and featured performers from a video title/credit."""
    raw = _lyrics_clean_metadata(track.get("title"))
    channel = _lyrics_clean_metadata(track.get("author")).strip()
    parts = re.split(r"\s+[-–—|｜]\s+", raw, maxsplit=1)
    credit = channel
    if len(parts) == 2:
        left, right = (part.strip() for part in parts)
        credit = left if _lyrics_credit_first(left, right, channel) else right
        if _lyrics_channel_is_brand(channel) and re.search(r"^[A-Za-z0-9][A-Za-z0-9 '\-]*$", right):
            artist_prefix = next((prefix for prefix in ("WANYAi แว่นใหญ่", "WANYAi")
                                  if _lyrics_match_key(left).startswith(_lyrics_match_key(prefix))), "")
            if artist_prefix:
                credit = "WANYAi"
    credit = re.sub(
        r"[\[(（【「『](?:[^)\]）】」』]*(?:official|joox|lyrics|เนื้อเพลง)[^)\]）】」』]*)[\])）】」』]",
        " ", credit, flags=re.I,
    )
    names = _lyrics_artist_parts(credit)
    channel_name = re.sub(
        r"(?i)\s*(?:-\s*)?(?:official\s+(?:channel|artist)|topic)\s*$", "", channel
    ).strip()
    if channel_name and not _lyrics_channel_is_brand(channel_name):
        names.extend(_lyrics_artist_parts(channel_name))
    for collaborator in re.findall(
        r"[\[(（【]\s*(?:ร่วมกับ|feat(?:uring)?\.?|ft\.?)\s*([^)\]）】]+)[\])）】]",
        raw, flags=re.I,
    ):
        names.extend(_lyrics_artist_parts(collaborator))
    known = {
        "ลิปตา": "Lipta", "เมอร์": "Mirrr", "มิรร": "Mirrr",
        "ป๊อบปองกูล": "Pop Pongkool", "ดาเอ็นโดรฟิน": "Da Endorphine",
        "ทิลลี่เบิร์ด": "Tilly Birds", "ไมยราพ": "MAIYARAP",
        "ส้มมารี": "Zom Marie", "wanyai": "WANYAi", "wanyaiแว่นใหญ่": "WANYAi",
    }
    output, seen = [], set()
    for name in names:
        candidate = known.get(_lyrics_match_key(name), name)
        key = _lyrics_match_key(candidate)
        if key and key not in seen:
            seen.add(key)
            output.append(candidate)
    primary = _lyrics_metadata(track)[1]
    if primary and not any(_lyrics_artist_matches(primary, name) for name in output):
        output.insert(0, primary)
    return output


def _lyrics_artist_matches_track(track: dict, actual: str) -> bool:
    return any(_lyrics_artist_matches(name, actual) for name in _lyrics_credit_artists(track))


def _lyrics_normalize_isrc(value) -> str:
    value = re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()
    return value if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", value) else ""


def _lyrics_safe_document_url(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("https://"):
        return ""
    try:
        parsed = urllib.parse.urlparse(value)
        if (parsed.hostname not in {"lrc.red", "lyrics-storage.binimum.org"}
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            return ""
    except ValueError:
        return ""
    return value


def _lyrics_identify_isrc(track: dict) -> dict | None:
    """Resolve a recording through BiniLyrics before querying ISRC-aware sources."""
    supplied = _lyrics_normalize_isrc(track.get("_lyrics_isrc") or track.get("isrc"))
    if supplied:
        return {
            "isrc": supplied,
            "lyricsUrl": _lyrics_safe_document_url(track.get("_lyrics_lyrics_url") or track.get("lyricsUrl")),
        }
    if track.get("_lyrics_isrc_resolved"):
        return None

    cache_key = str(track.get("videoId") or _lyrics_cache_key(track))
    now = time.time()
    with _ISRC_CACHE_LOCK:
        cached = _ISRC_CACHE.get(cache_key)
        if cached and now - cached[0] < (_ISRC_HIT_TTL if cached[1] else _ISRC_MISS_TTL):
            return dict(cached[1]) if cached[1] else None

    queries = _lyrics_query_variants(track)
    if not queries:
        return None
    try:
        data = json.loads(_lyrics_http(
            "https://lyrics-api.binimum.org/getLyrics?" + urllib.parse.urlencode({"q": queries[0]}),
            timeout=2.5,
        ))
    except Exception:
        return None

    results = data.get("results") if isinstance(data, dict) else None
    title, _artist = _lyrics_metadata(track)
    ranked = []
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict):
            continue
        isrc = _lyrics_normalize_isrc(item.get("isrc"))
        item_title = str(item.get("track_name") or "")
        item_artist = str(item.get("artist_name") or "")
        if not isrc or not _lyrics_title_matches(title, item_title):
            continue
        artist_match = _lyrics_artist_matches_track(track, item_artist)
        delta = _lyrics_duration_delta(item, track.get("duration"))
        # A miss is preferable to resolving a nearby recording with different lyrics.
        if not artist_match and (delta is None or delta > 3):
            continue
        if delta is not None and delta > 3:
            continue
        url = _lyrics_safe_document_url(item.get("lyricsUrl") or "")
        ranked.append((artist_match, -(delta or 0), {"isrc": isrc, "lyricsUrl": url}))

    identity = max(ranked, key=lambda row: (row[0], row[1]), default=(False, 0, None))[2]
    with _ISRC_CACHE_LOCK:
        if len(_ISRC_CACHE) >= _ISRC_CACHE_LIMIT:
            oldest = min(_ISRC_CACHE, key=lambda key: _ISRC_CACHE[key][0])
            _ISRC_CACHE.pop(oldest, None)
        _ISRC_CACHE[cache_key] = (now, dict(identity) if identity else None)
    return dict(identity) if identity else None


def _lyrics_unison(track: dict):
    video_id = track.get("videoId", "")
    base = "https://unison.betterlyrics.org/lyrics?"
    try:
        data = json.loads(_lyrics_http(base + urllib.parse.urlencode({"v": video_id})))
    except urllib.error.HTTPError as exc:
        # Unison returns HTTP 404 when a video has no direct entry. Continue
        # with its documented song + artist lookup instead of stopping here.
        if exc.code != 404:
            raise
        data = {}
    video_match = bool(data.get("success"))
    if not data.get("success"):
        title, artist = _lyrics_metadata(track)
        if title and artist:
            params = {"song": title, "artist": artist}
            if track.get("album"):
                params["album"] = track["album"]
            if track.get("duration"):
                params["duration"] = str(int(track["duration"]))
            data = json.loads(_lyrics_http(base + urllib.parse.urlencode(params)))
    if not data.get("success"):
        return None
    payload = data.get("data") or {}
    value = payload.get("lyrics") or ""
    fmt = (payload.get("format") or "").lower()
    lines = _lyrics_ttml(value) if fmt == "ttml" else _lyrics_lrc(value) if fmt == "lrc" else _lyrics_plain(value)
    matched_video_id = payload.get("videoId") or payload.get("video_id") or video_id
    href = "https://unison.betterlyrics.org/song/" + urllib.parse.quote(str(matched_video_id), safe="")
    submitter = payload.get("submitter") or payload.get("submittedBy") or payload.get("contributor") or ""
    submitter_url = payload.get("submitterUrl") or payload.get("contributorUrl") or payload.get("curatorUrl") or ""
    if isinstance(submitter, dict):
        key_id = submitter.get("keyId") or ""
        submitter_url = submitter_url or submitter.get("url") or submitter.get("profileUrl")
        submitter_url = submitter_url or ("https://unison.betterlyrics.org/curator/" + urllib.parse.quote(str(key_id), safe="") if key_id else "")
        submitter = submitter.get("displayName") or submitter.get("name") or submitter.get("username") or ""
    sync_type = (payload.get("syncType") or "").lower()
    quality = 4 if fmt == "ttml" and sync_type == "richsync" else 3 if fmt == "ttml" else 2 if fmt == "lrc" else 1
    return _lyrics_result(lines, "Unison", href, synced=fmt in ("ttml", "lrc"), quality=quality,
                          match="video" if video_match else "metadata",
                          duration=payload.get("duration") or payload.get("trackDuration"),
                          submitter=submitter, submitter_url=submitter_url)


def _lyrics_betterlyrics(track: dict):
    title, artist = _lyrics_metadata(track)
    params = {"s": title, "a": artist, "al": track.get("album", ""),
              "d": str(int(track.get("duration") or 0)), "v": track.get("videoId", "")}
    data = json.loads(_lyrics_http("https://api.betterlyrics.org/getLyrics?" + urllib.parse.urlencode(params)))
    value = data.get("ttml") or data.get("lyrics") or ""
    lines = _lyrics_ttml(value)
    quality = 4 if lines else 2
    lines = lines or _lyrics_lrc(value)
    return _lyrics_result(lines, "BetterLyrics", "https://betterlyrics.org/", synced=True, quality=quality, match="metadata")


def _lyrics_lrc_red(track: dict):
    title, artist = _lyrics_metadata(track)
    identity = _lyrics_identify_isrc(track)
    if identity:
        isrc = identity["isrc"]
        href = "https://lrc.red/s/" + urllib.parse.quote(isrc, safe="")
        try:
            raw = _lyrics_http(href + ".ttml", timeout=4.0)
            lines = _lyrics_ttml(raw) or _lyrics_lrc(raw)
            if lines:
                return _lyrics_result(lines, "lrc.red", href, synced=True, quality=3,
                                      match="isrc", duration=track.get("duration"))
        except Exception:
            pass
    all_hits = []

    # The metadata match endpoint is more reliable than a free-text search when
    # YouTube's title and channel name are reasonably clean.
    if title and artist:
        params = {"title": title, "artist": artist}
        if track.get("duration"):
            params["duration"] = str(int(track["duration"]))
        try:
            data = json.loads(_lyrics_http("https://lrc.red/match.json?" + urllib.parse.urlencode(params)))
            all_hits.extend(data.get("hits") or [] if isinstance(data, dict) else [])
        except Exception:
            pass

    # Search using both the cleaned title/artist and title alone. A lot of
    # YouTube uploads put the label or channel in the author field.
    for query in _lyrics_query_variants(track)[:3]:
        try:
            data = json.loads(_lyrics_http("https://lrc.red/search.json?" + urllib.parse.urlencode({"q": query, "in": "title,artist"})))
        except Exception:
            continue
        hits = data if isinstance(data, list) else data.get("results") or data.get("hits") or data.get("data") or []
        if isinstance(hits, dict):
            hits = hits.get("results") or hits.get("hits") or []
        if isinstance(hits, list):
            all_hits.extend(hits)

    wanted = _lyrics_match_key(title + artist)
    ranked = []
    seen_isrc = set()
    for hit in all_hits:
        if not isinstance(hit, dict):
            continue
        duration_fit = _lyrics_duration_matches(hit, track.get("duration"))
        isrc = hit.get("isrc") or hit.get("ISRC")
        if not isrc:
            continue
        hit_title = str(hit.get("title") or "")
        hit_artist = str(hit.get("artist") or hit.get("artists") or "")
        title_match = _lyrics_title_matches(title, hit_title)
        artist_match = _lyrics_artist_matches_track(track, hit_artist)
        if not title_match:
            continue
        delta = _lyrics_duration_delta(hit, track.get("duration"))
        if not artist_match and (delta is None or delta > 3):
            continue
        if delta is not None and delta > (_lyrics_duration_tolerance(track.get("duration")) if artist_match else 3):
            continue
        if isrc in seen_isrc:
            continue
        seen_isrc.add(isrc)
        actual = _lyrics_match_key(hit_title + hit_artist)
        score = (2 if title_match else 0) + (1 if artist_match else 0)
        if wanted and actual and (actual in wanted or wanted in actual):
            score += 2
        if score <= 0:
            continue
        ranked.append((score, duration_fit, hit, isrc))
    if not ranked:
        return None
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for _, _, hit, isrc in ranked[:5]:
        href = "https://lrc.red/s/" + urllib.parse.quote(str(isrc), safe="")
        try:
            raw = _lyrics_http(href + ".ttml")
            lines = _lyrics_ttml(raw) or _lyrics_lrc(raw)
            if lines:
                return _lyrics_result(lines, "lrc.red", href, synced=True, quality=3 if raw.lstrip().startswith("<") else 2,
                                      duration=hit.get("duration"))
        except Exception:
            continue
    return None


def _lyrics_binimum(track: dict):
    """Fallback through BiniLyrics' metadata index and its TTML storage URL."""
    identity = _lyrics_identify_isrc(track)
    if identity:
        isrc = identity["isrc"]
        urls = [identity.get("lyricsUrl")]
        urls.extend((
            "https://lyrics-storage.binimum.org/" + urllib.parse.quote(isrc, safe="") + ".ttml",
            "https://lrc.red/s/" + urllib.parse.quote(isrc, safe="") + ".ttml",
        ))
        for url in dict.fromkeys(_lyrics_safe_document_url(value) for value in urls if value):
            if not url:
                continue
            try:
                raw = _lyrics_http(url, timeout=4.0)
            except Exception:
                continue
            ttml_lines = _lyrics_ttml(raw)
            lines = ttml_lines or _lyrics_lrc(raw)
            if lines:
                return _lyrics_result(lines, "BiniLyrics", url, synced=True,
                                      quality=4 if ttml_lines else 3,
                                      match="isrc", duration=track.get("duration"))

    queries = _lyrics_query_variants(track)
    if not queries:
        return None
    results = []
    for query in queries[:3]:
        try:
            data = json.loads(_lyrics_http(
                "https://lyrics-api.binimum.org/getLyrics?" + urllib.parse.urlencode({"q": query}),
                timeout=4.0,
            ))
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            results.extend(data["results"])
    if not results:
        return None

    target_title, target_artist = _lyrics_metadata(track)
    target = _lyrics_match_key(target_title + target_artist)
    ranked = []
    seen = set()
    for item in results:
        if not isinstance(item, dict):
            continue
        duration_fit = _lyrics_duration_matches(item, track.get("duration"))
        isrc = str(item.get("isrc") or item.get("id") or "")
        if not isrc:
            continue
        item_title = str(item.get("track_name") or "")
        item_artist = str(item.get("artist_name") or "")
        title_match = _lyrics_title_matches(target_title, item_title)
        artist_match = _lyrics_artist_matches_track(track, item_artist)
        if not title_match:
            continue
        delta = _lyrics_duration_delta(item, track.get("duration"))
        if not artist_match and (delta is None or delta > 3):
            continue
        if delta is not None and delta > (_lyrics_duration_tolerance(track.get("duration")) if artist_match else 3):
            continue
        if isrc in seen:
            continue
        actual = _lyrics_match_key(item_title + item_artist)
        score = (2 if title_match else 0) + (1 if artist_match else 0)
        if target and actual and (actual in target or target in actual):
            score += 2
        if score <= 0:
            continue
        seen.add(isrc)
        ranked.append((score, duration_fit, item, isrc))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)

    for _, _, item, isrc in ranked[:4]:
        urls = [item.get("lyricsUrl")]
        # Some index entries omit lyricsUrl even though the ISRC file exists.
        urls.append("https://lyrics-storage.binimum.org/" + urllib.parse.quote(isrc, safe="") + ".ttml")
        for url in urls:
            if not isinstance(url, str) or urllib.parse.urlparse(url).hostname not in ("lrc.red", "lyrics-storage.binimum.org"):
                continue
            try:
                raw = _lyrics_http(url, timeout=4.0)
            except Exception:
                continue
            lines = _lyrics_ttml(raw) or _lyrics_lrc(raw)
            if lines:
                timing = str(item.get("timing_type") or "").lower()
                quality = 4 if timing == "word" else 3
                return _lyrics_result(lines, "BiniLyrics", url, synced=True, quality=quality,
                                      duration=item.get("duration"))
    return None


def _lyrics_lyricsplus(track: dict):
    title, artist = _lyrics_metadata(track)
    params = {"title": title, "artist": artist,
              "duration": str(int(track.get("duration") or 0))}
    isrc = _lyrics_normalize_isrc(track.get("_lyrics_isrc") or track.get("isrc"))
    if isrc:
        params["isrc"] = isrc
    raw = _lyrics_http("https://lyricsplus.binimum.org/v2/lyrics/get?" + urllib.parse.urlencode(params),
                       headers={"X-Client-Package": "WaterMusic <https://github.com/Tonwalter888/WaterMusic>"})
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = {"lyrics": raw}
    lines = _lyrics_kpoe(data, track.get("duration"))
    if lines:
        synced = (data.get("type") or "").lower() != "plain"
        quality = 4 if (data.get("type") or "").lower() == "word" else 3 if synced else 1
        metadata = data.get("metadata") or {}
        return _lyrics_result(lines, "LyricsPlus", "https://lyricsplus.binimum.org/", synced=synced,
                              quality=quality, duration=metadata.get("totalDuration") if isinstance(metadata, dict) else None)
    value = data.get("ttml") or data.get("syncedLyrics") or data.get("lyrics") or ""
    fmt = (data.get("format") or "").lower()
    lines = _lyrics_ttml(value) or _lyrics_lrc(value) or _lyrics_plain(value)
    quality = 4 if _lyrics_ttml(value) else 2 if _lyrics_lrc(value) else 1
    metadata = data.get("metadata") or {}
    return _lyrics_result(lines, "LyricsPlus", "https://lyricsplus.binimum.org/", synced=fmt != "plain",
                          quality=quality, duration=metadata.get("totalDuration") if isinstance(metadata, dict) else None)


def _lyrics_lrclib(track: dict):
    title, artist = _lyrics_metadata(track)
    params = {"track_name": title, "artist_name": artist}
    duration = int(track.get("duration") or 0)
    if duration:
        params["duration"] = str(duration)
    base = "https://lrclib.net/api/"
    headers = {"User-Agent": "WaterMusic/1.0 (https://github.com/Tonwalter888/WaterMusic)"}
    candidates = []
    exact_candidate = None
    try:
        exact = json.loads(_lyrics_http(base + "get?" + urllib.parse.urlencode(params), headers=headers))
        if isinstance(exact, dict):
            exact_candidate = exact
            candidates.append((exact, "exact"))
    except Exception:
        pass
    if not exact_candidate or not exact_candidate.get("syncedLyrics"):
        for query in _lyrics_query_variants(track)[:3]:
            try:
                search = json.loads(_lyrics_http(base + "search?" + urllib.parse.urlencode({"q": query}), headers=headers))
            except Exception:
                continue
            if isinstance(search, list):
                candidates.extend((item, "metadata") for item in search[:5] if isinstance(item, dict))
    ranked = []
    for item, match_type in candidates:
        if not isinstance(item, dict):
            continue
        duration_fit = _lyrics_duration_matches(item, duration)
        item_title = str(item.get("trackName") or item.get("track_name") or item.get("name") or "")
        item_artist = str(item.get("artistName") or item.get("artist_name") or item.get("artist") or "")
        title_match = _lyrics_title_matches(title, item_title)
        artist_match = _lyrics_artist_matches_track(track, item_artist)
        if not title_match:
            continue
        delta = _lyrics_duration_delta(item, duration)
        if not artist_match and (delta is None or delta > 3):
            continue
        if delta is not None and delta > (_lyrics_duration_tolerance(duration) if artist_match else 3):
            continue
        score = 0
        if title_match:
            score += 2
        if artist_match:
            score += 1
        if match_type == "exact":
            score += 2
        if score:
            delta = _lyrics_duration_delta(item, duration)
            ranked.append((score, duration_fit, item, match_type, delta))
    ranked.sort(key=lambda row: (
        row[0], row[3] == "exact", row[1],
        -row[4] if row[4] is not None else float("-inf"),
    ), reverse=True)
    best = None
    best_match = "metadata"
    best_duration = None
    for _, _, item, match_type, _delta in ranked:
        if not isinstance(item, dict):
            continue
        lyrics = item.get("syncedLyrics") or ""
        lines = _lyrics_lrc(lyrics)
        if lines:
            best = lines
            best_match = match_type
            best_duration = item.get("duration")
            break
    if best:
        return _lyrics_result(best, "LRCLIB", "https://lrclib.net/", synced=True, quality=2,
                              match=best_match, duration=best_duration)
    return None


def _lyrics_youtube_music(track: dict):
    try:
        from ytmusicapi import YTMusic
        client = YTMusic()
        watch = client.get_watch_playlist(videoId=track.get("videoId", ""), limit=1) or {}
        lyrics_info = watch.get("lyrics") or {}
        browse_id = lyrics_info.get("browseId") if isinstance(lyrics_info, dict) else lyrics_info
        if not browse_id:
            return None
        result = client.get_lyrics(browse_id, timestamps=True) or {}
        value = result.get("lyrics") or result.get("timedLyrics") or ""
        lines = []
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    text = item.get("text") or ""
                    at = item.get("start_time", item.get("startTime", item.get("time")))
                else:
                    text = getattr(item, "text", "")
                    at = getattr(item, "start_time", getattr(item, "startTime", getattr(item, "time", None)))
                try:
                    at = float(at) / 1000 if at is not None else None
                except (TypeError, ValueError):
                    at = None
                if at is not None and text:
                    lines.append({"time": at, "text": str(text).strip()})
            lines.sort(key=lambda row: row["time"])
        elif isinstance(value, str):
            lines = _lyrics_lrc(value)
        synced = bool(lines)
        if not lines:
            lines = _lyrics_plain(value if isinstance(value, str) else "")
        return _lyrics_result(lines, "YouTube Music", "https://music.youtube.com/watch?v=" + urllib.parse.quote(track.get("videoId", "")),
                              synced=synced, quality=2 if synced else 1, match="video")
    except Exception:
        return None


def _lyrics_liriqo_candidates(track: dict, *, full=False):
    """Fetch LiriQo results, optionally waiting for its full provider set."""
    title, artist = _lyrics_metadata(track)
    params = {
        "v": track.get("videoId", ""),
        "title": title,
        "artist": artist,
    }
    if full:
        params["full"] = "1"
    if track.get("duration"):
        params["duration"] = str(int(track["duration"]))
    url = "https://api.liriqo-alfarrizi.my.id/v1/lyrics?" + urllib.parse.urlencode(params)
    headers = {
        "User-Agent": "WaterMusic/1.0 (+https://github.com/Tonwalter888/WaterMusic)",
        "X-Client-ID": "watermusic-lyrics-integration",
    }
    data = json.loads(_lyrics_http(url, timeout=12.0 if full else 7.0, headers=headers))
    tracks = data.get("tracks") if isinstance(data, dict) else None
    primary = data.get("primary") if isinstance(data, dict) else None
    candidates = ([primary] if isinstance(primary, dict) else [])
    if isinstance(tracks, list):
        candidates.extend(item for item in tracks if isinstance(item, dict) and item is not primary)

    source_names = {
        "apple_music_liriqo": "Apple Music",
        "unison_community": "Unison",
        "netease": "NetEase",
        "petitlyrics": "PetitLyrics",
        "kugou_legato": "KuGou",
        "kuwo": "Kuwo",
        "migu": "Migu",
        "qq_portato": "QQ Music",
        "lrclib": "LRCLIB",
        "ytm_line": "YouTube Music",
    }
    metadata = data.get("metadata") if isinstance(data, dict) else {}
    if not isinstance(metadata, dict):
        metadata = {}
    results = []
    for item in candidates:
        timed = item.get("timed") or []
        if not isinstance(timed, list):
            continue
        lines = []
        for row in timed:
            if not isinstance(row, dict):
                continue
            raw_at = row.get("start", row.get("startTimeMs", row.get("time")))
            try:
                at = _lyrics_time(raw_at) if isinstance(raw_at, str) and ":" in raw_at else float(raw_at) / 1000
            except (TypeError, ValueError):
                continue
            text = str(row.get("text") or "")
            if not text and isinstance(row.get("words"), list):
                text = "".join(str(word.get("text") or "") for word in row["words"] if isinstance(word, dict))
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                lines.append({"time": at, "text": text})
        if not lines:
            continue
        lines.sort(key=lambda line: line["time"])
        provider = str(item.get("upstreamProvider") or item.get("lyricsSource") or item.get("provider") or "")
        provider_name = source_names.get(provider, provider.replace("_", " ").strip().title())
        source = f"{provider_name} via LiriQo" if provider_name else "LiriQo"
        source_url = item.get("sourceUrl") or "https://github.com/AlFarrizi-Studio/LiriQo"
        if not str(source_url).startswith("https://"):
            source_url = "https://github.com/AlFarrizi-Studio/LiriQo"
        sync_level = str(item.get("syncLevel") or "").lower()
        quality = 4 if sync_level == "word" else 3 if sync_level == "line" else 2
        result = _lyrics_result(
            lines, source, source_url, synced=True, quality=quality,
            match="metadata", duration=item.get("duration") or (metadata or {}).get("duration"),
        )
        if result:
            provider_key = re.sub(r"[^a-z0-9]+", "_", provider.lower()).strip("_") or "unknown"
            result["sourceKey"] = "liriqo:" + provider_key
            results.append(result)
    return results


def _lyrics_liriqo(track: dict):
    candidates = _lyrics_liriqo_candidates(track)
    return max(candidates, key=lambda item: _lyrics_rank(item, track), default=None)


def _lyrics_liriqo_full(track: dict):
    return _lyrics_liriqo_candidates(track, full=True)


def _lyrics_lrclib_wide(track):
    """ค้น LRCLIB แบบกว้าง: ช่วยเคสที่ชื่อศิลปินสะกดต่างกัน (ไทย/อังกฤษ)"""
    title, artist = _lyrics_metadata(track)
    if not title:
        return None
    base = re.sub(r"\s*[\[(（][^\])）]*[\])）]", "", title).strip() or title
    names = [base, *[p.strip() for p in re.split(r"[|｜/]", base) if p.strip()]]
    names += re.findall(r"[\[(（]([^\])）]+)[\])）]", title)
    searches = [{"track_name": base, "artist_name": artist}] if artist else []
    searches += [{"track_name": n} for n in dict.fromkeys(names)]
    wanted = {_lyrics_match_key(n) for n in names} - {""}
    duration = track.get("duration") or 0
    best = None
    for params in searches[:4]:
        try:
            url = "https://lrclib.net/api/search?" + urllib.parse.urlencode(params)
            hits = json.loads(_lyrics_http(url, timeout=3.5))
        except Exception:
            continue
        for hit in hits if isinstance(hits, list) else []:
            if not isinstance(hit, dict) or _lyrics_match_key(hit.get("trackName")) not in wanted:
                continue
            artist_ok = _lyrics_artist_matches_track(track, hit.get("artistName") or "")
            delta = _lyrics_duration_delta(hit, duration)
            # ศิลปินไม่ตรง ต้องยาวเกือบเท่ากันเท่านั้น กันได้เนื้อเพลงคนละเพลง
            if not artist_ok and (delta is None or delta > 3):
                continue
            if delta is not None and delta > (45 if artist_ok else 3):
                continue
            lines = _lyrics_lrc(hit.get("syncedLyrics") or "")
            score = (artist_ok, -(delta if delta is not None else 999), len(lines))
            if lines and (best is None or score > best[0]):
                best = (score, lines, hit)
        if best and best[0][0]:
            break
    if not best:
        return None
    return _lyrics_result(best[1], "LRCLIB (ค้นกว้าง)", "https://lrclib.net/",
                                 quality=2 if best[0][0] else 1,
                                 duration=best[2].get("duration"))


LYRICS_PROVIDERS = (
    (_lyrics_unison, "unison"),
    (_lyrics_youtube_music, "youtube_music"),
    (_lyrics_betterlyrics, "betterlyrics"),
    (_lyrics_binimum, "binimum"),
    (_lyrics_lyricsplus, "lyricsplus"),
    (_lyrics_lrclib, "lrclib"),
    (_lyrics_lrc_red, "lrc_red"),
    (_lyrics_liriqo, "liriqo"),
    (_lyrics_lrclib_wide, "lrclib_wide"),
)


def _lyrics_cache_key(track: dict) -> str:
    return track.get("videoId", "") + "|" + str(track.get("title", "")) + "|" + str(track.get("author", ""))


def _lyrics_candidates_cache_key(track: dict, *, full=False) -> str:
    key = _lyrics_cache_key(track)
    return key + ("|full" if full else "")


def _lyrics_rank(item, track):
    """ให้ความถูกเพลงมาก่อนจำนวนบรรทัด"""
    expected = _lyrics_time(track.get("duration")) or 0
    delta = _lyrics_duration_delta({"duration": item.get("duration")}, expected)
    if delta is None:
        fit = 1  # ไม่รู้ความยาว: ไม่ให้คะแนนและไม่หักคะแนน
    else:
        fit = 2 if delta <= _lyrics_duration_tolerance(expected) else 0
    lines = item.get("lines") or []
    times = [r["time"] for r in lines
             if isinstance(r.get("time"), (int, float)) and math.isfinite(r["time"])]
    covered = bool(times and (not expected or max(times) >= expected * 0.5))
    return (
        bool(item.get("synced")), item.get("match") == "video", item.get("match") == "isrc", fit, covered,
        item.get("match") == "exact", item.get("quality", 1), min(len(lines), 250),
        -delta if delta is not None else float("-inf"),
    )


def _usable_lyrics(candidate):
    return bool(candidate and candidate.get("lines") and candidate.get("synced"))


def _rank_unique_lyrics_candidates(candidates: list[dict], track: dict) -> list[dict]:
    candidates.sort(key=lambda item: _lyrics_rank(item, track), reverse=True)
    unique = []
    seen = set()
    for candidate in candidates:
        identity = candidate.get("sourceKey") or candidate.get("source")
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(candidate)
    return unique


def _finish_lyrics_provider(cache_key: str, lookup_id: str, track: dict,
                            source_key: str, provider, future) -> None:
    new_candidates = []
    failed = False
    try:
        result = future.result()
        provider_candidates = result if isinstance(result, list) else [result]
        for candidate in provider_candidates:
            if not _usable_lyrics(candidate):
                continue
            candidate = dict(candidate)
            candidate.setdefault("sourceKey", source_key)
            new_candidates.append(candidate)
    except Exception as exc:
        failed = True
        print(f"[lyrics-options] {provider.__name__} failed: {type(exc).__name__}")

    with runtime().LYRICS_CACHE_LOCK:
        cached = runtime().LYRICS_CANDIDATES_CACHE.get(cache_key)
        if not cached or len(cached) < 7 or cached[6] != lookup_id:
            return
        candidates = list(cached[1])
        seen = {item.get("sourceKey") or item.get("source") for item in candidates}
        candidates.extend(candidate for candidate in new_candidates
                          if (candidate.get("sourceKey") or candidate.get("source")) not in seen)
        candidates = _rank_unique_lyrics_candidates(candidates, track)
        failed_sources = cached[3] + int(failed)
        outstanding = max(0, cached[5] - 1)
        runtime().LYRICS_CANDIDATES_CACHE[cache_key] = (
            time.time(), candidates, outstanding == 0, failed_sources,
            cached[4], outstanding, lookup_id,
        )
        if new_candidates:
            # A previous fast miss must not hide a result returned by a slow provider.
            runtime().LYRICS_CACHE.pop(_lyrics_cache_key(track), None)


def find_lyrics_candidates(track: dict, *, full=False):
    """Find alternate synchronized lyric sources on demand for the host picker."""
    video_id = track.get("videoId", "")
    if not runtime().VIDEO_ID_RE.fullmatch(video_id or ""):
        return []
    cache_key = _lyrics_candidates_cache_key(track, full=full)
    now = time.time()
    with runtime().LYRICS_CACHE_LOCK:
        cached = runtime().LYRICS_CANDIDATES_CACHE.get(cache_key)
        cached_complete = len(cached) > 2 and cached[2] if cached else False
        cached_ttl = runtime().LYRICS_CANDIDATES_CACHE_TTL if cached_complete else 60
        if cached and now - cached[0] < cached_ttl:
            return cached[1]

    identity = _lyrics_identify_isrc(track)
    provider_track = dict(track)
    provider_track["_lyrics_isrc_resolved"] = True
    if identity:
        provider_track["_lyrics_isrc"] = identity["isrc"]
        provider_track["_lyrics_lyrics_url"] = identity.get("lyricsUrl") or ""

    providers = tuple(
        (_lyrics_liriqo_full if full and source_key == "liriqo" else provider, source_key)
        for provider, source_key in LYRICS_PROVIDERS
    )
    futures = {
        runtime().LYRICS_CANDIDATES_POOL.submit(provider, provider_track): (provider, source_key)
        for provider, source_key in providers
    }
    done, pending = wait(futures, timeout=5.5)
    candidates = []
    failed_sources = 0
    for future in done:
        provider, source_key = futures[future]
        try:
            result = future.result()
            provider_candidates = result if isinstance(result, list) else [result]
            for candidate in provider_candidates:
                if not _usable_lyrics(candidate):
                    continue
                candidate = dict(candidate)
                candidate.setdefault("sourceKey", source_key)
                candidates.append(candidate)
        except Exception as exc:
            failed_sources += 1
            print(f"[lyrics-options] {provider.__name__} failed: {type(exc).__name__}")
    unique = _rank_unique_lyrics_candidates(candidates, track)
    lookup_id = secrets.token_hex(8)

    with runtime().LYRICS_CACHE_LOCK:
        if len(runtime().LYRICS_CANDIDATES_CACHE) > 100:
            for key, value in list(runtime().LYRICS_CANDIDATES_CACHE.items()):
                if now - value[0] >= runtime().LYRICS_CANDIDATES_CACHE_TTL:
                    runtime().LYRICS_CANDIDATES_CACHE.pop(key, None)
            if len(runtime().LYRICS_CANDIDATES_CACHE) > 100:
                runtime().LYRICS_CANDIDATES_CACHE.clear()
        runtime().LYRICS_CANDIDATES_CACHE[cache_key] = (
            now, unique, not pending, failed_sources, len(futures), len(pending), lookup_id,
        )
    # Keep slow providers alive and merge their results into the same lookup.
    # The host can retry briefly and pick up a result without restarting every source.
    for future in pending:
        provider, source_key = futures[future]
        def on_done(completed, key=cache_key, run_id=lookup_id, item=dict(provider_track),
                    source=source_key, fn=provider):
            _finish_lyrics_provider(key, run_id, item, source, fn, completed)
        future.add_done_callback(on_done)
    return unique


def find_lyrics(track: dict):
    video_id = track.get("videoId", "")
    if not runtime().VIDEO_ID_RE.fullmatch(video_id or ""):
        return None
    cache_key = _lyrics_cache_key(track)
    now = time.time()
    with runtime().LYRICS_CACHE_LOCK:
        cached = runtime().LYRICS_CACHE.get(cache_key)
        ttl = runtime().LYRICS_CACHE_TTL if cached and cached[1] else runtime().LYRICS_MISS_CACHE_TTL
        if cached and now - cached[0] < ttl:
            return cached[1]

    # Query sources concurrently and rank every result returned in the short
    # lookup window. This prevents the first qualifying source from winning
    # simply because it appears earlier in a serial provider list.
    candidates = find_lyrics_candidates(track)
    result = candidates[0] if candidates else None
    with runtime().LYRICS_CACHE_LOCK:
        # A provider may have finished just after find_lyrics_candidates returned.
        latest = runtime().LYRICS_CANDIDATES_CACHE.get(cache_key)
        if not result and latest and latest[1]:
            result = latest[1][0]
        if len(runtime().LYRICS_CACHE) > 200:
            for key, value in list(runtime().LYRICS_CACHE.items()):
                ttl = runtime().LYRICS_CACHE_TTL if value[1] else runtime().LYRICS_MISS_CACHE_TTL
                if now - value[0] >= ttl:
                    runtime().LYRICS_CACHE.pop(key, None)
            if len(runtime().LYRICS_CACHE) > 200:
                runtime().LYRICS_CACHE.clear()
        runtime().LYRICS_CACHE[cache_key] = (now, result)
    return result
