#!/usr/bin/env python3
"""Local web server and tiny proxy for Sonar's public music metadata sources."""
from __future__ import annotations

import base64
import datetime
import hashlib
import html
import json
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor
import math
import os
import re
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent


def load_local_env() -> None:
    """Load optional local API credentials from .env without a third-party package."""
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_local_env()
# Only expose the local API on loopback by default; use SONAR_HOST=0.0.0.0 explicitly for remote previews.
HOST = os.environ.get("SONAR_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "4173"))
SPOTIFY_CLIENT_ID = os.environ.get("SONAR_SPOTIFY_CLIENT_ID", "").strip()
SPOTIFY_CLIENT_SECRET = os.environ.get("SONAR_SPOTIFY_CLIENT_SECRET", "").strip()
SPOTIFY_MARKET = os.environ.get("SONAR_SPOTIFY_MARKET", "US").strip().upper() or "US"
YOUTUBE_API_KEY = os.environ.get("SONAR_YOUTUBE_API_KEY", "").strip()
MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2/recording/"
ITUNES_SEARCH_BASE = "https://itunes.apple.com/search"
LISTENBRAINZ_BASE = "https://labs.api.listenbrainz.org/similar-recordings/json"
# An open ListenBrainz listener-session model. No API key is required.
SIMILARITY_ALGORITHM = "session_based_days_7500_session_300_contribution_5_threshold_15_limit_50_skip_30_top_n_listeners_1000"
USER_AGENT = "SonarMusicFinder/0.2 (local music discovery prototype)"
BUILD_ID_FILES = ("server.py", "index.html", "styles.css", "app.js", "verified_language_snapshot.json")


def calculate_build_id(root: Path = ROOT) -> str:
    """Fingerprint the backend and UI so an old local server cannot serve stale assets."""
    digest = hashlib.sha256()
    for filename in BUILD_ID_FILES:
        digest.update(filename.encode("utf-8"))
        digest.update(b"\0")
        digest.update((root / filename).read_bytes())
    return digest.hexdigest()[:12]


SERVER_BUILD_ID = calculate_build_id()
CACHE_TTL = 6 * 60 * 60
REMASTER_MARKER_RE = re.compile(r"\bre[\s-]?master[\w-]*\b", re.IGNORECASE)
VIBE_PROFILE_KEYS = ("energy", "rhythm", "timbre", "harmony")
VIBE_LYRIC_LANGUAGES = {"eng": "Английский", "rus": "Русский", "ukr": "Украинский", "spa": "Испанский", "fra": "Французский", "deu": "Немецкий", "ita": "Итальянский", "por": "Португальский", "jpn": "Японский", "kor": "Корейский"}
# Approximate genre centroids (0–100) are only a bridge from the requested profile
# to public Deezer genre charts; they are not measured audio features for tracks.
DEEZER_VIBE_GENRES = (
    {"id": 98, "name": "Classical", "profile": (28, 28, 8, 88)},
    {"id": 129, "name": "Jazz", "profile": (45, 45, 18, 88)},
    {"id": 466, "name": "Folk", "profile": (38, 42, 5, 48)},
    {"id": 84, "name": "Country", "profile": (53, 55, 8, 42)},
    {"id": 153, "name": "Blues", "profile": (42, 44, 18, 67)},
    {"id": 132, "name": "Pop", "profile": (56, 56, 45, 36)},
    {"id": 116, "name": "Rap/Hip Hop", "profile": (67, 78, 70, 44)},
    {"id": 122, "name": "Reggaeton", "profile": (82, 91, 72, 35)},
    {"id": 152, "name": "Rock", "profile": (78, 74, 34, 62)},
    {"id": 113, "name": "Dance", "profile": (83, 91, 86, 30)},
    {"id": 106, "name": "Electro", "profile": (74, 73, 96, 60)},
    {"id": 165, "name": "R&B", "profile": (54, 62, 43, 58)},
    {"id": 85, "name": "Alternative", "profile": (65, 63, 53, 72)},
    {"id": 464, "name": "Metal", "profile": (92, 83, 62, 76)},
    {"id": 169, "name": "Soul & Funk", "profile": (68, 75, 27, 61)},
    {"id": 144, "name": "Reggae", "profile": (48, 55, 22, 55)},
    {"id": 197, "name": "Latin", "profile": (72, 80, 48, 55)},
)

_cache: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_match_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
_itunes_match_cache: dict[tuple[str, str], tuple[float, dict[str, dict[str, Any]]]] = {}
_provider_match_cache: dict[tuple[str, str, str], tuple[float, dict[str, dict[str, Any]]]] = {}
_deezer_search_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
_deezer_genre_chart_cache: dict[int, tuple[float, list[dict[str, Any]]]] = {}
_listen_link_cache: dict[tuple[str, str, str], tuple[float, str]] = {}
_cache_lock = threading.Lock()
_musicbrainz_lock = threading.Lock()
_spotify_token_lock = threading.Lock()
_spotify_token_value = ""
_spotify_token_expiry = 0.0
_last_musicbrainz_request = 0.0
_vibe_jobs_lock = threading.Lock()
_vibe_jobs: dict[str, dict[str, Any]] = {}
VIBE_JOB_TTL = 600
VIBE_MAX_RUNNING_JOBS = 8


class ProviderError(Exception):
    pass


def user_facing_provider_error(error: ProviderError) -> str:
    message = str(error)
    lowered = message.casefold()
    if "musicbrainz" in lowered and ("timed out" in lowered or "timeout" in lowered):
        return "MusicBrainz не ответил вовремя. Список вариантов сохранён — нажми «Повторить» через несколько секунд или выбери другую запись."
    if "deezer genre chart" in lowered and ("timed out" in lowered or "timeout" in lowered):
        return "Жанровые чарты Deezer не ответили вовремя. Попробуй повторить поиск по звучанию через несколько секунд."
    if "deezer radio" in lowered and ("timed out" in lowered or "timeout" in lowered):
        return "Deezer Radio временно не ответил. Варианты сохранены — попробуй повторить выбор через несколько секунд."
    if "deezer" in lowered and ("timed out" in lowered or "timeout" in lowered):
        return "Deezer временно не ответил. Попробуй повторить онлайн-поиск через несколько секунд."
    return message


def fetch_json(url: str, *, service: str, timeout: int = 12, headers: dict[str, str] | None = None, max_attempts: int = 2) -> Any:
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                charset = response.headers.get_content_charset() or "utf-8"
                return json.loads(raw.decode(charset))
        except urllib.error.HTTPError as error:
            body = ""
            try:
                body = error.read(1200).decode("utf-8", "replace")
            except Exception:
                pass
            if service == "MusicBrainz" and error.code in (429, 503) and attempt + 1 < attempts:
                retry = error.headers.get("Retry-After", "1")
                try:
                    pause = max(1.0, min(4.0, float(retry)))
                except ValueError:
                    pause = 1.5 + attempt
                time.sleep(pause)
                continue
            if service == "ListenBrainz" and error.code in (429, 502, 503) and attempt + 1 < attempts:
                time.sleep(1.0)
                continue
            raise ProviderError(f"{service} ответил ошибкой {error.code}. {body[:240]}") from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            if attempt + 1 < attempts:
                time.sleep(0.7 + attempt * 0.5)
                continue
            raise ProviderError(f"Не удалось связаться с {service}: {error}") from error
    raise ProviderError(f"{service} временно недоступен.")


def musicbrainz_recording_query(query: str, limit: int, *, timeout: int = 5) -> list[dict[str, Any]]:
    global _last_musicbrainz_request
    # MusicBrainz asks clients to keep requests to roughly one per second.
    with _musicbrainz_lock:
        wait = 1.05 - (time.monotonic() - _last_musicbrainz_request)
        if wait > 0:
            time.sleep(wait)
        params = urllib.parse.urlencode({"query": query, "fmt": "json", "limit": str(limit)})
        try:
            data = fetch_json(f"{MUSICBRAINZ_BASE}?{params}", service="MusicBrainz", timeout=max(1, int(timeout)), max_attempts=1)
        finally:
            _last_musicbrainz_request = time.monotonic()
    if not isinstance(data, dict):
        return []
    rows = data.get("recordings", [])
    return rows if isinstance(rows, list) else []


def musicbrainz_search(track: str, artist: str = "", *, timeout: int = 5) -> list[dict[str, Any]]:
    query = f'recording:"{escape_lucene(track)}"'
    if artist.strip():
        query += f' AND artist:"{escape_lucene(artist)}"'
    return musicbrainz_recording_query(query, 100, timeout=timeout)


def itunes_search(track: str, artist: str = "") -> list[dict[str, Any]]:
    term = " ".join(part.strip() for part in (track, artist) if part.strip())
    params = urllib.parse.urlencode({
        "term": term,
        "entity": "song",
        "limit": "50",
        "country": "RU",
    })
    data = fetch_json(f"{ITUNES_SEARCH_BASE}?{params}", service="iTunes Search", timeout=6, max_attempts=1)
    if not isinstance(data, dict):
        return []
    rows = data.get("results", [])
    return rows if isinstance(rows, list) else []


def deezer_search(track: str, artist: str = "") -> list[dict[str, Any]]:
    """Search Deezer's public catalog, which needs no user API key."""
    key = (normalize(track), normalize(artist))
    now = time.time()
    with _cache_lock:
        cached = _deezer_search_cache.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return list(cached[1])
    query = " ".join(part.strip() for part in (track, artist) if part.strip())
    params = urllib.parse.urlencode({"q": query, "limit": "30"})
    data = fetch_json(f"https://api.deezer.com/search?{params}", service="Deezer", timeout=6, max_attempts=1)
    if not isinstance(data, dict):
        return []
    error = data.get("error")
    if isinstance(error, dict):
        raise ProviderError(f"Deezer вернул ошибку: {str(error.get('message') or error.get('type') or 'неизвестная ошибка')[:180]}")
    rows = data.get("data", [])
    results = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    with _cache_lock:
        _deezer_search_cache[key] = (time.time(), results)
    return list(results)


def deezer_genre_chart(genre_id: int) -> list[dict[str, Any]]:
    """Read a public Deezer genre chart; never substitute an artist-top endpoint."""
    if genre_id not in {genre["id"] for genre in DEEZER_VIBE_GENRES}:
        raise ProviderError("Неизвестный жанр для поиска по звучанию.")
    now = time.time()
    with _cache_lock:
        cached = _deezer_genre_chart_cache.get(genre_id)
        if cached and now - cached[0] < CACHE_TTL:
            return list(cached[1])
    try:
        data = fetch_json(f"https://api.deezer.com/chart/{genre_id}/tracks?limit=50", service="Deezer", timeout=7, max_attempts=1)
    except ProviderError as error:
        raise ProviderError(f"Deezer genre chart: {error}") from error
    if not isinstance(data, dict):
        return []
    error = data.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or error.get("type") or "неизвестная ошибка")[:180]
        raise ProviderError(f"Deezer genre chart вернул ошибку: {message}")
    rows = data.get("data", [])
    results = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    with _cache_lock:
        _deezer_genre_chart_cache[genre_id] = (time.time(), results)
    return list(results)


def validate_vibe_profile(profile: Any) -> dict[str, int]:
    if not isinstance(profile, dict):
        raise ValueError("Передай значения четырёх ползунков звукового профиля.")
    normalized: dict[str, int] = {}
    for key in VIBE_PROFILE_KEYS:
        value = profile.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Значения ползунков должны быть числами от 0 до 100.")
        try:
            numeric = float(value)
        except (OverflowError, TypeError, ValueError) as error:
            raise ValueError("Значения ползунков должны быть числами от 0 до 100.") from error
        if not math.isfinite(numeric) or not 0 <= numeric <= 100:
            raise ValueError("Значения ползунков должны быть числами от 0 до 100.")
        normalized[key] = int(round(numeric))
    return normalized


def rank_vibe_genres(profile: dict[str, int]) -> list[dict[str, Any]]:
    ranked = []
    for genre in DEEZER_VIBE_GENRES:
        distance = math.sqrt(sum((profile[key] - center) ** 2 for key, center in zip(VIBE_PROFILE_KEYS, genre["profile"])) / len(VIBE_PROFILE_KEYS))
        ranked.append({**genre, "fit": max(0.0, 1.0 - distance / 100)})
    ranked.sort(key=lambda genre: (-genre["fit"], genre["id"]))
    return ranked


def vibe_profile_summary(profile: dict[str, int]) -> str:
    def level(value: int, low: str, middle: str, high: str) -> str:
        return low if value < 35 else (high if value > 65 else middle)
    return " · ".join((
        f"Энергия: {level(profile['energy'], 'спокойная', 'средняя', 'энергичная')}",
        f"ритм: {level(profile['rhythm'], 'медленный', 'умеренный', 'быстрый')}",
        f"тембр: {level(profile['timbre'], 'акустический', 'смешанный', 'электронный')}",
        f"гармония: {level(profile['harmony'], 'простая', 'смешанная', 'сложная')}",
    ))


def validate_vibe_language(profile: Any) -> str:
    value = profile.get("language", "") if isinstance(profile, dict) else ""
    if not isinstance(value, str) or (value and value not in VIBE_LYRIC_LANGUAGES):
        raise ValueError("Выбери язык песни из списка.")
    return value


def musicbrainz_work_query(query: str, *, timeout: int = 10) -> list[dict[str, Any]]:
    """Use the same rate limit as all other MusicBrainz requests."""
    global _last_musicbrainz_request
    with _musicbrainz_lock:
        wait = 1.05 - (time.monotonic() - _last_musicbrainz_request)
        if wait > 0:
            time.sleep(wait)
        params = urllib.parse.urlencode({"query": query, "fmt": "json", "limit": "100"})
        try:
            data = fetch_json(f"https://musicbrainz.org/ws/2/work/?{params}", service="MusicBrainz", timeout=timeout, max_attempts=1)
        finally:
            _last_musicbrainz_request = time.monotonic()
    rows = data.get("works", []) if isinstance(data, dict) else []
    return rows if isinstance(rows, list) else []


def filter_vibe_tracks_by_language(candidates: list[dict[str, Any]], language: str) -> list[dict[str, Any]]:
    """Keep only Deezer tracks tied to a recording and work with explicit lyrics language.

    MusicBrainz work language is community metadata, not analysis of the audio. Exact
    title, credited artist, and close duration are required to link a Deezer track.
    """
    candidates = candidates[:8]
    if not candidates:
        return []
    clauses = [f'(recording:"{escape_lucene(item["title"][:120])}" AND artist:"{escape_lucene(item["artist"][:120])}")' for item in candidates]
    try:
        recordings = musicbrainz_recording_query(" OR ".join(clauses), 100, timeout=10)
    except ProviderError as error:
        if "503" not in str(error) and "429" not in str(error):
            raise
        recordings = musicbrainz_recording_query(" OR ".join(clauses), 100, timeout=10)
    by_id: dict[str, set[int]] = {}
    recording_dates: dict[str, str] = {}
    for recording in recordings:
        if not isinstance(recording, dict):
            continue
        mbid = str(recording.get("id") or "")
        if not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", mbid):
            continue
        date = str(recording.get("first-release-date") or "")[:10]
        if re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", date):
            recording_dates[mbid] = date
        credit = recording.get("artist-credit") or []
        artists = {normalize(artist_credit(recording))}
        if isinstance(credit, list):
            for entry in credit:
                if isinstance(entry, dict):
                    artists.add(normalize(str(entry.get("name") or (entry.get("artist") or {}).get("name") or "")))
        try:
            length = int(recording.get("length") or 0)
        except (TypeError, ValueError):
            continue
        for i, item in enumerate(candidates):
            if (normalize(str(recording.get("title") or "")) == normalize(item["title"])
                    and normalize(item["artist"]) in artists and length > 0 and item.get("duration_ms", 0) > 0
                    and abs(length - item["duration_ms"]) <= 4000):
                by_id.setdefault(mbid, set()).add(i)
    if not by_id:
        return []
    # Restrict to one or two candidate recordings per Deezer track to bound the query.
    selected_ids: list[str] = []
    counts: dict[int, int] = defaultdict(int)
    for mbid, indices in by_id.items():
        if any(counts[i] < 2 for i in indices):
            selected_ids.append(mbid)
            for i in indices:
                counts[i] += 1
    query = "(" + " OR ".join(f"rid:{mbid}" for mbid in selected_ids) + f") AND lang:{language}"
    try:
        works = musicbrainz_work_query(query)
    except ProviderError as error:
        if "503" not in str(error) and "429" not in str(error):
            raise
        works = musicbrainz_work_query(query)
    verified: dict[int, tuple[str, str]] = {}
    for work in works:
        if not isinstance(work, dict):
            continue
        languages = work.get("languages") or []
        if not isinstance(languages, list):
            languages = []
        if language not in languages and work.get("language") != language:
            continue
        for relation in work.get("relations") or []:
            if not isinstance(relation, dict) or relation.get("type") != "performance":
                continue
            if "instrumental" in (relation.get("attributes") or []):
                continue
            rec = relation.get("recording") or {}
            if isinstance(rec, dict):
                rec_id = str(rec.get("id") or "")
                for index in by_id.get(rec_id, set()):
                    verified[index] = (rec_id, str(work.get("id") or ""))
    checked_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return [{**item, "first_release_date": item.get("first_release_date") or recording_dates.get(verified[i][0], ""), "lyric_language": language, "language_source": "MusicBrainz work", "language_recording_mbid": verified[i][0], "language_work_mbid": verified[i][1], "language_checked_at": checked_at} for i, item in enumerate(candidates) if i in verified]


def language_playlist_candidates(language: str, genres: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """Find additional candidates, not proof of language, in public Deezer playlists."""
    language_terms = {"eng": "english", "rus": "russian", "ukr": "ukrainian", "spa": "spanish", "fra": "french", "deu": "german", "ita": "italian", "por": "portuguese", "jpn": "japanese", "kor": "korean"}
    for genre in genres[:2]:
        params = urllib.parse.urlencode({"q": f'{language_terms[language]} {genre["name"]}', "limit": "3"})
        try:
            payload = fetch_json(f"https://api.deezer.com/search/playlist?{params}", service="Deezer", timeout=6, max_attempts=1)
            playlists = payload.get("data", []) if isinstance(payload, dict) else []
            for playlist in playlists[:2] if isinstance(playlists, list) else []:
                playlist_id = str(playlist.get("id") or "") if isinstance(playlist, dict) else ""
                if not re.fullmatch(r"\d{1,24}", playlist_id):
                    continue
                data = fetch_json(f"https://api.deezer.com/playlist/{playlist_id}/tracks?limit=25", service="Deezer", timeout=6, max_attempts=1)
                rows = data.get("data", []) if isinstance(data, dict) else []
                found = []
                identities = set()
                for row in rows if isinstance(rows, list) else []:
                    if not isinstance(row, dict):
                        continue
                    album = row.get("album") if isinstance(row.get("album"), dict) else {}
                    if REMASTER_MARKER_RE.search(" ".join(str(x or "") for x in (row.get("title"), row.get("title_version"), album.get("title")))):
                        continue
                    item = deezer_match_option(row)
                    if item and (normalize(item["title"]), normalize(item["artist"])) not in identities:
                        identities.add((normalize(item["title"]), normalize(item["artist"])))
                        item["vibe_genre"] = genre["name"]
                        item["vibe_genres"] = [genre["name"]]
                        found.append(item)
                if found:
                    return found[:8], genre["name"]
        except ProviderError:
            continue
    return [], ""


def cached_language_candidates(language: str, ranked_genres: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """Use only the bundled, provenance-linked MusicBrainz snapshot when MB is down."""
    try:
        snapshot = json.loads((ROOT / "verified_language_snapshot.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], ""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("tracks"), list):
        return [], ""
    order = {genre["name"]: i for i, genre in enumerate(ranked_genres)}
    uuid_pattern = r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
    found = []
    for row in snapshot["tracks"]:
        if not isinstance(row, dict) or row.get("lyric_language") != language:
            continue
        if not re.fullmatch(uuid_pattern, str(row.get("language_work_mbid") or "")) or not re.fullmatch(uuid_pattern, str(row.get("language_recording_mbid") or "")):
            continue
        if not isinstance(row.get("title"), str) or not isinstance(row.get("artist"), str) or not re.fullmatch(r"\d{1,24}", str(row.get("deezer_id") or "")):
            continue
        genre = str(row.get("snapshot_genre") or "")
        found.append({**row, "vibe_genre": genre, "vibe_genres": [genre] if genre else [], "language_source": "MusicBrainz сохранённые данные"})
    found.sort(key=lambda row: order.get(row.get("snapshot_genre"), len(order)))
    return found[:30], str(snapshot.get("verified_as_of") or "") if found else ""


def do_vibe_search(raw_profile: Any) -> dict[str, Any]:
    """Approximate trackless discovery by ranking Deezer genre-chart candidates."""
    profile = validate_vibe_profile(raw_profile)
    language = validate_vibe_language(raw_profile)
    use_saved = raw_profile.get('use_saved', False)
    if not isinstance(use_saved, bool) or (use_saved and not language):
        raise ValueError('Для резервной подборки выбери язык песни.')
    ranked_genres = rank_vibe_genres(profile)
    selected_genres = ranked_genres[:4]

    def safe_chart(genre: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], ProviderError | None]:
        try:
            return genre, deezer_genre_chart(genre["id"]), None
        except ProviderError as error:
            return genre, [], error

    if use_saved:
        chart_results = []
    else:
        with ThreadPoolExecutor(max_workers=len(selected_genres)) as executor:
            chart_results = list(executor.map(safe_chart, selected_genres))

    errors = [error for _, _, error in chart_results if error]
    if errors and not any(rows for _, rows, _ in chart_results) and not use_saved:
        raise ProviderError(str(errors[0]))

    by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    for genre, rows, _ in chart_results:
        if not rows:
            continue
        fit = float(genre["fit"])
        for fallback_position, row in enumerate(rows, start=1):
            album_data = row.get("album") if isinstance(row.get("album"), dict) else {}
            version_text = " ".join((
                str(row.get("title") or ""), str(row.get("title_version") or ""),
                str(album_data.get("title") or ""),
            ))
            if REMASTER_MARKER_RE.search(version_text):
                continue
            option = deezer_match_option(row)
            if not option:
                continue
            identity = (normalize(option["title"]), normalize(option["artist"]))
            position_value = row.get("position") or fallback_position
            try:
                position = max(1, min(50, int(position_value)))
            except (TypeError, ValueError):
                position = fallback_position
            chart_strength = 1.0 - (position - 1) / 49
            profile_score = fit * 0.78 + chart_strength * 0.22
            prior = by_identity.get(identity)
            if prior:
                prior_genres = prior["vibe_genres"]
                if genre["name"] not in prior_genres:
                    prior_genres.append(genre["name"])
                if profile_score > prior["_profile_score"]:
                    prior["_profile_score"] = profile_score
                    prior["vibe_genre"] = genre["name"]
                continue
            option["vibe_genre"] = genre["name"]
            option["vibe_genres"] = [genre["name"]]
            option["_profile_score"] = profile_score
            option["sources"] = ["Deezer"]
            by_identity[identity] = option

    results = sorted(
        by_identity.values(),
        key=lambda item: (-item["_profile_score"], normalize(item["title"]), normalize(item["artist"])),
    )[:30]
    playlist_fallback = False
    playlist_genre = ""
    cache_fallback = False
    cache_verified_as_of = ""
    if language and use_saved:
        results, cache_verified_as_of = cached_language_candidates(language, ranked_genres)
        cache_fallback = True
    elif language:
        try:
            results = filter_vibe_tracks_by_language(results, language)
            if not results:
                candidates, playlist_genre = language_playlist_candidates(language, selected_genres)
                if candidates:
                    playlist_fallback = True
                    results = filter_vibe_tracks_by_language(candidates, language)
        except ProviderError as error:
            results, cache_verified_as_of = cached_language_candidates(language, ranked_genres)
            if not results:
                raise ProviderError("MusicBrainz сейчас недоступен, а сохранённых проверенных песен для этого языка нет. Попробуй позже или выбери «Любой язык».") from error
            cache_fallback = True
            playlist_fallback = False
            playlist_genre = ""
    for item in results:
        item.pop("_profile_score", None)

    available_genres = [genre["name"] for genre, rows, _ in chart_results if rows]
    profile_label = vibe_profile_summary(profile)
    return {
        "ok": True,
        "phase": "recommendations",
        "recommendation_mode": "vibe_search",
        "matched": {"title": "Профиль звучания", "artist": profile_label},
        "input": {"vibe_profile": profile, "language": language},
        "results": results,
        "providers": (["Deezer genre charts"] if available_genres and not cache_fallback else []) + (["Deezer public playlist"] if playlist_fallback else []) + (["MusicBrainz сохранённые данные"] if cache_fallback else (["MusicBrainz work lyrics language"] if language else [])),
        "vibe_genres": available_genres,
        "language_cache_fallback": cache_fallback,
        "language_cache_verified_as_of": cache_verified_as_of,
        "language_cache_reason": "requested" if use_saved else ("unavailable" if cache_fallback else ""),
        "language_playlist_fallback": playlist_fallback,
        "language_playlist_genre": playlist_genre,
        "lyric_language": language,
        "lyric_language_label": VIBE_LYRIC_LANGUAGES.get(language, ""),
        "provider_warnings": [str(error) for error in errors],
        "message": ("Для выбранного языка пока нет сохранённых записей. Попробуй проверку MusicBrainz или выбери другой язык." if use_saved else ("Среди проверенных треков не нашлось записей с выбранным языком текста в MusicBrainz. Попробуй другой язык, параметры или вариант «Любой язык»." if language else "По этим параметрам пока не удалось подобрать треки из жанровых чартов Deezer. Попробуй немного сдвинуть ползунки или повторить позже.")),
    }


def start_vibe_job(profile: Any) -> str:
    """Run slow catalogue checks off-request so preview proxies do not cut them off."""
    validate_vibe_profile(profile)
    language = validate_vibe_language(profile)
    use_saved = profile.get('use_saved', False)
    if not isinstance(use_saved, bool) or (use_saved and not language):
        raise ValueError('Для резервной подборки выбери язык песни.')
    now = time.time()
    with _vibe_jobs_lock:
        for job_id in list(_vibe_jobs):
            if now - _vibe_jobs[job_id]["created"] > VIBE_JOB_TTL:
                del _vibe_jobs[job_id]
        if sum(job["status"] == "pending" for job in _vibe_jobs.values()) >= VIBE_MAX_RUNNING_JOBS:
            raise ProviderError("Сейчас слишком много поисков. Подожди немного и попробуй ещё раз.")
        if len(_vibe_jobs) >= 128:
            oldest = min(_vibe_jobs, key=lambda key: _vibe_jobs[key]["created"])
            del _vibe_jobs[oldest]
        job_id = secrets.token_urlsafe(24)
        _vibe_jobs[job_id] = {"created": now, "status": "pending"}

    def worker() -> None:
        try:
            result = do_vibe_search(profile)
            outcome = {"status": "ready", "result": result}
        except ProviderError as error:
            outcome = {"status": "error", "error": user_facing_provider_error(error)}
        except Exception:
            outcome = {"status": "error", "error": "Не удалось выполнить поиск по звучанию. Попробуй ещё раз."}
        with _vibe_jobs_lock:
            if job_id in _vibe_jobs:
                _vibe_jobs[job_id].update(outcome)

    threading.Thread(target=worker, daemon=True).start()
    return job_id


def get_vibe_job(job_id: str) -> dict[str, Any] | None:
    with _vibe_jobs_lock:
        job = _vibe_jobs.get(job_id)
        if not job or time.time() - job["created"] > VIBE_JOB_TTL:
            _vibe_jobs.pop(job_id, None)
            return None
        return {key: value for key, value in job.items() if key != "created"}


def spotify_access_token() -> str:
    global _spotify_token_value, _spotify_token_expiry
    if not SPOTIFY_CLIENT_ID or not SPOTIFY_CLIENT_SECRET:
        raise ProviderError("Spotify не настроен: добавь Client ID и Client Secret в локальный .env.")
    now = time.time()
    with _spotify_token_lock:
        if _spotify_token_value and now < _spotify_token_expiry:
            return _spotify_token_value
        credentials = base64.b64encode(f"{SPOTIFY_CLIENT_ID}:{SPOTIFY_CLIENT_SECRET}".encode("utf-8")).decode("ascii")
        request = urllib.request.Request(
            "https://accounts.spotify.com/api/token",
            data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("ascii"),
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                data = json.loads(response.read().decode(response.headers.get_content_charset() or "utf-8"))
        except urllib.error.HTTPError as error:
            raise ProviderError(f"Spotify не принял настройки API (HTTP {error.code}). Проверь Client ID и Client Secret.") from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise ProviderError(f"Не удалось получить токен Spotify: {error}") from error
        token = str(data.get("access_token") or "") if isinstance(data, dict) else ""
        if not token:
            raise ProviderError("Spotify не вернул access token. Проверь настройки API.")
        try:
            expires_in = int(data.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600
        _spotify_token_value = token
        _spotify_token_expiry = time.time() + max(0, expires_in - 60)
        return token


def spotify_search(track: str, artist: str = "") -> list[dict[str, Any]]:
    query = f'track:"{track}"'
    if artist.strip():
        query += f' artist:"{artist}"'
    params = urllib.parse.urlencode({
        "q": query,
        "type": "track",
        "limit": "10",
        "market": SPOTIFY_MARKET,
    })
    data = fetch_json(
        f"https://api.spotify.com/v1/search?{params}",
        service="Spotify",
        headers={"Authorization": f"Bearer {spotify_access_token()}"},
        timeout=6,
        max_attempts=1,
    )
    tracks = data.get("tracks", {}) if isinstance(data, dict) else {}
    rows = tracks.get("items", []) if isinstance(tracks, dict) else []
    return rows if isinstance(rows, list) else []


def spotify_match_option(row: dict[str, Any]) -> dict[str, Any] | None:
    track_id = str(row.get("id") or "")
    title = str(row.get("name") or "").strip()
    artists = row.get("artists") or []
    artist = ", ".join(str(item.get("name") or "") for item in artists if isinstance(item, dict)).strip()
    if not re.fullmatch(r"[A-Za-z0-9]{10,64}", track_id) or not title or not artist:
        return None
    album = row.get("album") if isinstance(row.get("album"), dict) else {}
    images = album.get("images") or []
    artwork = next((str(image.get("url")) for image in images if isinstance(image, dict) and image.get("url")), "")
    external_ids = row.get("external_ids") or {}
    return {
        "mbid": "",
        "spotify_id": track_id,
        "title": title,
        "artist": artist,
        "release": str(album.get("name") or ""),
        "release_mbid": "",
        "artwork_url": artwork,
        "provider_url": str((row.get("external_urls") or {}).get("spotify") or f"https://open.spotify.com/track/{track_id}"),
        "isrc": str(external_ids.get("isrc") or "").upper(),
        "duration_ms": row.get("duration_ms"),
        "first_release_date": str(album.get("release_date") or "")[:10],
        "sources": ["Spotify"],
    }


def youtube_search(track: str, artist: str = "") -> list[dict[str, Any]]:
    if not YOUTUBE_API_KEY:
        raise ProviderError("YouTube Data API не настроен: добавь API key в локальный .env.")
    query = " ".join(part.strip() for part in (track, artist) if part.strip())
    params = urllib.parse.urlencode({
        "part": "snippet",
        "type": "video",
        "maxResults": "10",
        "q": query,
        "regionCode": "RU",
        "key": YOUTUBE_API_KEY,
    })
    data = fetch_json(f"https://www.googleapis.com/youtube/v3/search?{params}", service="YouTube Data API", timeout=6, max_attempts=1)
    rows = data.get("items", []) if isinstance(data, dict) else []
    return rows if isinstance(rows, list) else []


def youtube_match_option(row: dict[str, Any]) -> dict[str, Any] | None:
    video_data = row.get("id") if isinstance(row.get("id"), dict) else {}
    video_id = str(video_data.get("videoId") or "")
    snippet = row.get("snippet") if isinstance(row.get("snippet"), dict) else {}
    title = str(snippet.get("title") or "").strip()
    artist = str(snippet.get("channelTitle") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or not title:
        return None
    thumbnails = snippet.get("thumbnails") or {}
    artwork = ""
    if isinstance(thumbnails, dict):
        for size in ("maxres", "high", "medium", "default"):
            image = thumbnails.get(size)
            if isinstance(image, dict) and image.get("url"):
                artwork = str(image["url"])
                break
    return {
        "mbid": "",
        "youtube_id": video_id,
        "title": title,
        "artist": artist or "Канал YouTube",
        "release": "Видео на YouTube",
        "release_mbid": "",
        "artwork_url": artwork,
        "provider_url": f"https://www.youtube.com/watch?v={video_id}",
        "first_release_date": "",
        "sources": ["YouTube"],
    }


def musicbrainz_recordings_for_artist(artist_mbid: str) -> list[dict[str, Any]]:
    return musicbrainz_recording_query(f"arid:{artist_mbid}", 15)


def escape_lucene(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').strip()


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).casefold()
    return "".join(char for char in value if char.isalnum())


def text_match_relevance(query: str, candidate: str) -> float:
    """Return a conservative title-text match score between zero and one."""
    query_normalized = normalize(query)
    candidate_normalized = normalize(candidate)
    if not query_normalized or not candidate_normalized:
        return 0.0
    if query_normalized == candidate_normalized:
        return 1.0
    query_tokens = [normalize(token) for token in re.findall(r"\w+", query, flags=re.UNICODE)]
    candidate_tokens = [normalize(token) for token in re.findall(r"\w+", candidate, flags=re.UNICODE)]
    query_tokens = [token for token in query_tokens if token]
    candidate_tokens = [token for token in candidate_tokens if token]
    query_set = set(query_tokens)
    candidate_set = set(candidate_tokens)
    if query_set and query_set.issubset(candidate_set):
        # Preserve titles with common catalog suffixes; unrequested remaster markers are filtered separately.
        if query_normalized in candidate_normalized:
            return 0.97
        # Also allow catalog-added words between the original title words, but not a
        # reordered phrase that merely shares the same set of words.
        position = 0
        for token in candidate_tokens:
            if position < len(query_tokens) and token == query_tokens[position]:
                position += 1
        return 0.93 if position == len(query_tokens) else 0.69
    overlap = len(query_set & candidate_set)
    query_coverage = overlap / max(1, len(query_set))
    candidate_coverage = overlap / max(1, len(candidate_set))
    token_score = 0.78 * query_coverage + 0.22 * candidate_coverage
    fuzzy_score = SequenceMatcher(None, query_normalized, candidate_normalized, autojunk=False).ratio() * 0.88
    return max(token_score, fuzzy_score)


def match_option_relevance(track: str, artist: str, option: dict[str, Any]) -> float:
    """Score plausible results while excluding unrequested remastered editions."""
    candidate_title = str(option.get("title") or "")
    candidate_version_text = f"{candidate_title} {option.get('release') or ''}"
    if REMASTER_MARKER_RE.search(candidate_version_text) and not REMASTER_MARKER_RE.search(track):
        return 0.0
    title_score = text_match_relevance(track, candidate_title)
    option_artist = str(option.get("artist") or "")
    if artist.strip():
        artist_score = text_match_relevance(artist, option_artist)
        if title_score < 0.62 or artist_score < 0.52:
            return 0.0
        return 0.82 * title_score + 0.18 * artist_score
    query_token_count = len(re.findall(r"\w+", track, flags=re.UNICODE))
    if query_token_count >= 2 and title_score >= 0.25:
        # The user may have entered “title artist” in one field rather than splitting it.
        combined_score = text_match_relevance(track, f"{option.get('title') or ''} {option_artist}")
        return max(title_score, combined_score * 0.94)
    return title_score


def platform_search_url(platform: str, title: str, artist: str = "") -> str:
    query = " ".join(part.strip() for part in (title, artist) if part.strip())
    encoded = urllib.parse.quote(query, safe="")
    params = urllib.parse.urlencode({"term": query})
    urls = {
        "apple": f"https://music.apple.com/search?{params}",
        "spotify": f"https://open.spotify.com/search/{encoded}",
        "youtube": f"https://music.youtube.com/search?q={urllib.parse.quote_plus(query)}",
        "yandex": f"https://music.yandex.ru/search?text={urllib.parse.quote_plus(query)}",
        "deezer": f"https://www.deezer.com/search/{encoded}",
        "soundcloud": f"https://soundcloud.com/search/sounds?q={urllib.parse.quote_plus(query)}",
    }
    if platform not in urls:
        raise ProviderError("Неизвестная музыкальная площадка.")
    return urls[platform]


def _trusted_listen_url(platform: str, url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.casefold()
    if platform == "apple":
        return host == "music.apple.com"
    if platform == "spotify":
        return host == "open.spotify.com" and re.fullmatch(r"/track/[A-Za-z0-9]+", parsed.path) is not None
    if platform == "youtube":
        return host == "music.youtube.com" and parsed.path == "/watch" and bool(urllib.parse.parse_qs(parsed.query).get("v"))
    if platform == "deezer":
        return host in {"www.deezer.com", "deezer.com"} and re.fullmatch(r"/track/\d{1,24}", parsed.path) is not None
    return False


def resolve_listen_url(platform: str, title: str, artist: str = "") -> str:
    """Resolve a recommended track to a direct page when possible, else a safe provider search."""
    platform = platform.strip().lower()
    if platform not in {"apple", "spotify", "youtube", "yandex", "deezer", "soundcloud"}:
        raise ProviderError("Неизвестная музыкальная площадка.")
    title = title.strip()[:180]
    artist = artist.strip()[:180]
    if not title:
        raise ProviderError("Не удалось распознать название трека.")
    key = (platform, normalize(title), normalize(artist))
    now = time.time()
    with _cache_lock:
        cached = _listen_link_cache.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    target = platform_search_url(platform, title, artist)
    title_key = normalize(title)
    artist_key = normalize(artist)
    try:
        if platform == "apple":
            for row in itunes_search(title, artist):
                if not isinstance(row, dict):
                    continue
                if normalize(str(row.get("trackName") or "")) != title_key:
                    continue
                if artist_key and normalize(str(row.get("artistName") or "")) != artist_key:
                    continue
                candidate = str(row.get("trackViewUrl") or "")
                if _trusted_listen_url(platform, candidate):
                    target = candidate
                    break
        elif platform == "spotify" and SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET:
            for row in spotify_search(title, artist):
                if not isinstance(row, dict):
                    continue
                option = spotify_match_option(row)
                if not option or normalize(option["title"]) != title_key:
                    continue
                if artist_key and normalize(option["artist"]) != artist_key:
                    continue
                candidate = str(option.get("provider_url") or "")
                if _trusted_listen_url(platform, candidate):
                    target = candidate
                    break
        elif platform == "youtube" and YOUTUBE_API_KEY:
            for row in youtube_search(title, artist):
                option = youtube_match_option(row) if isinstance(row, dict) else None
                if not option:
                    continue
                snippet = row.get("snippet") if isinstance(row.get("snippet"), dict) else {}
                video_text = normalize(str(snippet.get("title") or "") + " " + str(snippet.get("channelTitle") or ""))
                if title_key not in video_text or (artist_key and artist_key not in video_text):
                    continue
                candidate = f"https://music.youtube.com/watch?v={option['youtube_id']}"
                if _trusted_listen_url(platform, candidate):
                    target = candidate
                    break
        elif platform == "deezer":
            for row in deezer_search(title, artist):
                option = deezer_match_option(row)
                if not option or normalize(option["title"]) != title_key:
                    continue
                if artist_key and normalize(option["artist"]) != artist_key:
                    continue
                candidate = str(option.get("provider_url") or "")
                if _trusted_listen_url(platform, candidate):
                    target = candidate
                    break
    except ProviderError:
        # If an optional catalog is unavailable, send the user to that platform's search page.
        pass

    with _cache_lock:
        _listen_link_cache[key] = (time.time(), target)
    return target


def artist_credit(recording: dict[str, Any]) -> str:
    credit = recording.get("artist-credit") or []
    parts: list[str] = []
    if isinstance(credit, list):
        for item in credit:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("name") or item.get("artist", {}).get("name") or ""))
                parts.append(str(item.get("joinphrase") or ""))
    return "".join(parts).strip() or "Неизвестный исполнитель"


def match_quality(recording: dict[str, Any], track: str, artist: str) -> float:
    title = str(recording.get("title") or "")
    credited_artist = artist_credit(recording)
    title_q, artist_q = normalize(track), normalize(artist)
    title_n, artist_n = normalize(title), normalize(credited_artist)
    try:
        quality = float(recording.get("score", 0))
    except (TypeError, ValueError):
        quality = 0.0
    if title_n == title_q:
        quality += 12
    elif title_q and (title_q in title_n or title_n in title_q):
        quality += 4
    if artist_n == artist_q:
        quality += 12
    elif artist_q and (artist_q in artist_n or artist_n in artist_q):
        quality += 5
    length = recording.get("length")
    if isinstance(length, (int, float)) and 120_000 <= length <= 600_000:
        quality += 1.5
    noisy = f"{recording.get('disambiguation', '')} {title}".casefold()
    requested = f"{track} {artist}".casefold()
    variant_patterns = (
        (r"\blive\b|\bconcert\b", r"\blive\b|\bconcert\b"),
        (r"\bdj[\s-]*mix\b", r"\bdj[\s-]*mix\b"),
        (r"\bk[aа]raoke\b", r"\bk[aа]raoke\b"),
        (r"\binstrumental\b", r"\binstrumental\b"),
        (r"\btribute\b|\bcover(?: version)?\b", r"\btribute\b|\bcover(?: version)?\b"),
        (r"\bmusic video\b|\bofficial video\b", r"\bmusic video\b|\bofficial video\b"),
        (r"\bre[\s-]?master[\w-]*\b", r"\bre[\s-]?master[\w-]*\b"),
        (r"\bremix(?:ed)?\b", r"\bremix(?:ed)?\b"),
        (r"\bacoustic\b|\bunplugged\b", r"\bacoustic\b|\bunplugged\b"),
    )
    for candidate_pattern, requested_pattern in variant_patterns:
        if re.search(candidate_pattern, noisy) and not re.search(requested_pattern, requested):
            quality -= 16
    return quality


def release_title(recording: dict[str, Any]) -> str:
    releases = recording.get("releases") or []
    for release in releases:
        if isinstance(release, dict) and release.get("title"):
            return str(release["title"])
    return str(recording.get("release-title") or "")


def recording_release_mbid(recording: dict[str, Any]) -> str:
    releases = recording.get("releases") or []
    if isinstance(releases, list):
        for release in releases:
            if isinstance(release, dict) and release.get("id"):
                return str(release["id"])
    return str(recording.get("caa_release_mbid") or recording.get("release_mbid") or "")


def pick_seed_recordings(rows: list[dict[str, Any]], track: str, artist: str) -> list[dict[str, Any]]:
    seen: set[str] = set()
    ranked = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        mbid = str(row["id"])
        if mbid in seen:
            continue
        seen.add(mbid)
        row = dict(row)
        row["_sonar_quality"] = match_quality(row, track, artist)
        ranked.append(row)
    ranked.sort(key=lambda row: row["_sonar_quality"], reverse=True)
    if not ranked:
        return []
    # Avoid diluting a precise title/artist match with the tail of MusicBrainz's broad search.
    best_quality = ranked[0]["_sonar_quality"]
    cutoff = max(best_quality - 28, best_quality * 0.68)
    focused = [row for row in ranked if row["_sonar_quality"] >= cutoff]
    # Keep enough strong recording IDs for ListenBrainz to find listener activity across editions.
    return focused[:50] or ranked[:1]


def similar_recordings(seeds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # A small set of close editions is enough for consensus and keeps this
    # external request quick; retries are deliberately skipped for this UI action.
    params: list[tuple[str, str]] = [("recording_mbids", str(seed["id"])) for seed in seeds[:5]]
    params.append(("algorithm", SIMILARITY_ALGORITHM))
    url = f"{LISTENBRAINZ_BASE}?{urllib.parse.urlencode(params)}"
    data = fetch_json(url, service="ListenBrainz", timeout=8, max_attempts=1)
    if isinstance(data, dict):
        # A few deployments may wrap the array, so tolerate either response shape.
        data = data.get("recordings", data.get("similar_recordings", []))
    return data if isinstance(data, list) else []


def seed_artist_ids(seeds: list[dict[str, Any]]) -> list[str]:
    ids: list[str] = []
    # Base artist neighbors on the best-matching recordings only, not distant search results.
    for seed in seeds[:6]:
        for item in seed.get("artist-credit") or []:
            if isinstance(item, dict):
                artist = item.get("artist") or {}
                artist_id = str(artist.get("id") or "")
                if artist_id and artist_id not in ids:
                    ids.append(artist_id)
    return ids[:8]


def similar_artists(artist_ids: list[str]) -> list[dict[str, Any]]:
    params: list[tuple[str, str]] = [("artist_mbids", artist_id) for artist_id in artist_ids]
    params.append(("algorithm", "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"))
    url = "https://labs.api.listenbrainz.org/similar-artists/json?" + urllib.parse.urlencode(params)
    data = fetch_json(url, service="ListenBrainz")
    if isinstance(data, dict):
        data = data.get("artists", data.get("similar_artists", []))
    return data if isinstance(data, list) else []


def build_artist_recommendations(artist_rows: list[dict[str, Any]], seed_ids: list[str], seed_recording_ids: set[str]) -> list[dict[str, Any]]:
    seed_artist_ids_set = set(seed_ids)
    eligible: list[dict[str, Any]] = []
    seen_artist_ids: set[str] = set()
    for row in artist_rows:
        if not isinstance(row, dict):
            continue
        mbid = str(row.get("artist_mbid") or "")
        if not mbid or mbid in seed_artist_ids_set or mbid in seen_artist_ids:
            continue
        seen_artist_ids.add(mbid)
        eligible.append(row)
    eligible.sort(key=lambda row: float(row.get("score") or 0), reverse=True)
    eligible = eligible[:3]
    if not eligible:
        return []

    max_artist_score = max(1.0, max(float(row.get("score") or 0) for row in eligible))
    all_tracks: dict[str, dict[str, Any]] = {}
    for artist_row in eligible:
        artist_mbid = str(artist_row.get("artist_mbid") or "")
        artist_name = str(artist_row.get("name") or "Исполнитель не указан")
        try:
            # Use MusicBrainz's arid field as a key-free fallback for artist track listings.
            tracks = musicbrainz_recordings_for_artist(artist_mbid)
        except ProviderError:
            continue
        artist_score = max(0.0, min(1.0, float(artist_row.get("score") or 0) / max_artist_score))
        seen_titles: set[str] = set()
        accepted = 0
        for track in tracks:
            if not isinstance(track, dict):
                continue
            recording_mbid = str(track.get("id") or "")
            title = str(track.get("title") or "")
            normalized_title = normalize(title)
            if not recording_mbid or not title or recording_mbid in seed_recording_ids or normalized_title in seen_titles:
                continue
            # arid filters by credited artist; this also avoids matches on a title alone.
            credit_ids = {
                str(item.get("artist", {}).get("id") or "")
                for item in (track.get("artist-credit") or [])
                if isinstance(item, dict)
            }
            if credit_ids and artist_mbid not in credit_ids:
                continue
            seen_titles.add(normalized_title)
            track_rank_signal = 1.0 / ((accepted + 1) ** 0.42)
            try:
                recording_score = max(0.0, min(1.0, float(track.get("score") or 0) / 100))
            except (TypeError, ValueError):
                recording_score = 0.5
            similarity = max(1, min(96, round((0.65 * artist_score + 0.25 * track_rank_signal + 0.10 * recording_score) * 100)))
            candidate = {
                "mbid": recording_mbid,
                "title": title,
                "artist": artist_credit(track),
                "release": release_title(track),
                "release_mbid": recording_release_mbid(track),
                "similarity": similarity,
                "source_count": 1,
                "via_artist": artist_name,
                "sources": ["MusicBrainz"],
                "musicbrainz_url": f"https://musicbrainz.org/recording/{recording_mbid}",
            }
            prior = all_tracks.get(recording_mbid)
            if not prior or similarity > prior["similarity"]:
                all_tracks[recording_mbid] = candidate
            accepted += 1
            if accepted >= 3:
                break
    ranked = sorted(all_tracks.values(), key=lambda item: item["similarity"], reverse=True)
    return ranked[:18]


def build_recommendations(
    rows: list[dict[str, Any]], seeds: list[dict[str, Any]], *, requested_track: str = ""
) -> list[dict[str, Any]]:
    """Rank track-level recommendations conservatively and collapse duplicate editions."""
    requested_remaster = bool(REMASTER_MARKER_RE.search(requested_track))
    seed_ids = {str(seed.get("id") or "") for seed in seeds if seed.get("id")}
    seed_identities = {
        (normalize(str(seed.get("title") or "")), normalize(artist_credit(seed)))
        for seed in seeds
        if seed.get("title") and artist_credit(seed) not in {"", "Неизвестный исполнитель"}
    }
    by_reference: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            continue
        reference = str(row.get("reference_mbid") or "")
        mbid = str(row.get("recording_mbid") or "")
        title = str(row.get("recording_name") or "").strip()
        artist = str(row.get("artist_credit_name") or "").strip()
        release = str(row.get("release_name") or "")
        if REMASTER_MARKER_RE.search(f"{title} {release}") and not requested_remaster:
            continue
        identity = (normalize(title), normalize(artist))
        if not mbid or reference not in seed_ids or mbid in seed_ids or not title or not artist:
            continue
        if identity in seed_identities:
            continue
        by_reference[reference].append(row)

    seed_weights = {
        str(seed.get("id")): max(0.4, 1.0 - index * 0.12)
        for index, seed in enumerate(seeds)
        if seed.get("id")
    }
    totals: dict[tuple[str, str], dict[str, Any]] = {}

    def raw_score(row: dict[str, Any]) -> float:
        try:
            return max(0.0, float(row.get("score") or 0))
        except (TypeError, ValueError):
            return 0.0

    for reference, reference_rows in by_reference.items():
        # Collapse remasters/editions of the same song before calculating ranks.
        reference_rows.sort(key=raw_score, reverse=True)
        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for row in reference_rows:
            identity = (
                normalize(str(row.get("recording_name") or "")),
                normalize(str(row.get("artist_credit_name") or "")),
            )
            if identity not in unique:
                unique[identity] = row
        focused = list(unique.values())[:30]
        if not focused:
            continue
        top_raw = max(1.0, max(raw_score(row) for row in focused))
        weight = seed_weights.get(reference, 0.4)
        for position, row in enumerate(focused):
            mbid = str(row.get("recording_mbid") or "")
            identity = (
                normalize(str(row.get("recording_name") or "")),
                normalize(str(row.get("artist_credit_name") or "")),
            )
            raw = raw_score(row)
            rank_signal = 1.0 / ((position + 1) ** 0.42)
            strength_signal = max(0.0, min(1.0, raw / top_raw))
            source_signal = 0.68 * strength_signal + 0.32 * rank_signal
            total = totals.setdefault(identity, {
                "weighted": 0.0,
                "weight": 0.0,
                "references": set(),
                "best_row": None,
                "best_signal": -1.0,
            })
            total["weighted"] += source_signal * weight
            total["weight"] += weight
            total["references"].add(reference)
            if source_signal > total["best_signal"]:
                total["best_signal"] = source_signal
                total["best_row"] = row

    ranked: list[dict[str, Any]] = []
    # Count only seeds that actually returned data; editions with no listener history
    # are missing evidence, not negative evidence against an otherwise good track.
    expected_references = max(1, len(by_reference))
    for (title_key, artist_key), total in totals.items():
        best_row = total["best_row"]
        if not best_row or not total["weight"]:
            continue
        average = total["weighted"] / total["weight"]
        reference_count = len(total["references"])
        coverage = min(1.0, reference_count / expected_references)
        # A single weak appearance is less convincing when several editions of the
        # selected recording were available as independent reference seeds.
        agreement_adjustment = 0.78 + 0.22 * coverage
        relevance = average * agreement_adjustment
        if relevance < 0.38:
            continue
        mbid = str(best_row.get("recording_mbid") or "")
        ranked.append({
            "mbid": mbid,
            "title": str(best_row.get("recording_name") or "Без названия"),
            "artist": str(best_row.get("artist_credit_name") or "Исполнитель не указан"),
            "release": str(best_row.get("release_name") or ""),
            "release_mbid": str(best_row.get("caa_release_mbid") or best_row.get("release_mbid") or ""),
            "similarity": max(1, min(99, round(relevance * 100))),
            "source_count": reference_count,
            "sources": ["ListenBrainz"],
            "musicbrainz_url": f"https://musicbrainz.org/recording/{mbid}",
            "identity": f"{title_key}:{artist_key}",
        })
    ranked.sort(key=lambda item: (-item["similarity"], -item["source_count"], item["title"].casefold()))
    for item in ranked:
        item.pop("identity", None)
    return ranked[:12]


def resolve_search_seeds(track: str, artist: str, *, timeout: int = 5) -> list[dict[str, Any]]:
    cache_key = (normalize(track), normalize(artist))
    now = time.time()
    with _cache_lock:
        cached = _match_cache.get(cache_key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    try:
        recordings = musicbrainz_search(track, artist, timeout=timeout)
    except ProviderError as error:
        message = str(error)
        if "MusicBrainz ответил ошибкой 503" in message or "MusicBrainz ответил ошибкой 429" in message:
            raise ProviderError("Музыкальный каталог сейчас перегружен. Подожди несколько секунд и попробуй ещё раз.") from error
        raise

    seeds = pick_seed_recordings(recordings, track, artist)
    if not seeds:
        raise ProviderError("Не нашёл эту комбинацию в MusicBrainz. Проверь название и исполнителя или попробуй оригинальное написание.")
    with _cache_lock:
        _match_cache[cache_key] = (time.time(), seeds)
    return seeds


def match_option(recording: dict[str, Any]) -> dict[str, Any]:
    return {
        "mbid": str(recording.get("id") or ""),
        "title": str(recording.get("title") or "Без названия"),
        "artist": artist_credit(recording),
        "release": release_title(recording),
        "release_mbid": recording_release_mbid(recording),
        "first_release_date": str(recording.get("first-release-date") or ""),
        "score": recording.get("score", 0),
        "sources": ["MusicBrainz"],
    }


def itunes_match_option(row: dict[str, Any]) -> dict[str, Any] | None:
    track_id = str(row.get("trackId") or "")
    title = str(row.get("trackName") or "").strip()
    artist = str(row.get("artistName") or "").strip()
    if not track_id.isdigit() or not title or not artist:
        return None
    return {
        "mbid": "",
        "itunes_id": track_id,
        "title": title,
        "artist": artist,
        "release": str(row.get("collectionName") or ""),
        "release_mbid": "",
        "artwork_url": str(row.get("artworkUrl100") or ""),
        "duration_ms": row.get("trackTimeMillis"),
        "isrc": str(row.get("isrc") or "").upper(),
        "first_release_date": str(row.get("releaseDate") or "")[:10],
        "sources": ["Apple Music"],
    }


def deezer_match_option(row: dict[str, Any]) -> dict[str, Any] | None:
    track_id = str(row.get("id") or "")
    title = str(row.get("title") or "").strip()
    artist_data = row.get("artist") if isinstance(row.get("artist"), dict) else {}
    artist = str(artist_data.get("name") or "").strip()
    if not re.fullmatch(r"\d{1,24}", track_id) or not title or not artist:
        return None
    album = row.get("album") if isinstance(row.get("album"), dict) else {}
    try:
        duration_ms = max(0, int(float(row.get("duration") or 0) * 1000))
    except (TypeError, ValueError):
        duration_ms = 0
    return {
        "mbid": "",
        "deezer_id": track_id,
        "deezer_artist_id": str(artist_data.get("id") or ""),
        "title": title,
        "artist": artist,
        "release": str(album.get("title") or ""),
        "release_mbid": "",
        "artwork_url": str(album.get("cover_medium") or album.get("cover") or ""),
        "provider_url": f"https://www.deezer.com/track/{track_id}",
        "duration_ms": duration_ms,
        "isrc": str(row.get("isrc") or "").upper(),
        "first_release_date": str(row.get("release_date") or album.get("release_date") or "")[:10],
        "sources": ["Deezer"],
    }


def deezer_artist_radio(artist_id: str) -> list[dict[str, Any]]:
    """Fetch Deezer's public artist-radio queue for a last-resort recommendation source."""
    if not re.fullmatch(r"\d{1,24}", str(artist_id)):
        raise ProviderError("Не удалось определить исполнителя для Deezer Radio.")
    url = f"https://api.deezer.com/artist/{artist_id}/radio?limit=50"
    data = fetch_json(url, service="Deezer", timeout=6, max_attempts=1)
    if not isinstance(data, dict):
        return []
    error = data.get("error")
    if isinstance(error, dict):
        raise ProviderError(f"Deezer Radio вернул ошибку: {str(error.get('message') or error.get('type') or 'неизвестная ошибка')[:180]}")
    rows = data.get("data", [])
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _resolve_deezer_radio_seed(selected_title: str, selected_artist: str, selected: dict[str, Any]) -> tuple[str, str, str]:
    artist_id = str(selected.get("deezer_artist_id") or "")
    deezer_id = str(selected.get("deezer_id") or "")
    if re.fullmatch(r"\d{1,24}", artist_id):
        valid_deezer_id = deezer_id if re.fullmatch(r"\d{1,24}", deezer_id) else ""
        return artist_id, valid_deezer_id, selected_artist

    if re.fullmatch(r"\d{1,24}", deezer_id):
        data = fetch_json(f"https://api.deezer.com/track/{deezer_id}", service="Deezer", timeout=5, max_attempts=1)
        if isinstance(data, dict) and not isinstance(data.get("error"), dict):
            seed_artist = data.get("artist") if isinstance(data.get("artist"), dict) else {}
            artist_id = str(seed_artist.get("id") or "")
            if re.fullmatch(r"\d{1,24}", artist_id):
                resolved_artist = str(seed_artist.get("name") or selected_artist).strip()
                return artist_id, deezer_id, resolved_artist

    best: tuple[float, str, str, str] | None = None
    for row in deezer_search(selected_title, selected_artist):
        option = deezer_match_option(row)
        if not option:
            continue
        relevance = match_option_relevance(selected_title, selected_artist, option)
        if relevance < 0.70:
            continue
        candidate_artist_id = str(option.get("deezer_artist_id") or "")
        candidate_deezer_id = str(option.get("deezer_id") or "")
        if not re.fullmatch(r"\d{1,24}", candidate_artist_id) or not re.fullmatch(r"\d{1,24}", candidate_deezer_id):
            continue
        if selected.get("isrc") and option.get("isrc") == str(selected["isrc"]).upper():
            relevance += 1.0
        try:
            selected_duration = int(selected.get("duration_ms") or 0)
            candidate_duration = int(option.get("duration_ms") or 0)
        except (TypeError, ValueError):
            selected_duration = candidate_duration = 0
        if selected_duration and candidate_duration:
            distance = abs(selected_duration - candidate_duration) / selected_duration
            relevance += max(0.0, 0.2 - distance)
        candidate_artist = str(option.get("artist") or "").strip()
        candidate = (relevance, candidate_artist_id, candidate_deezer_id, candidate_artist)
        if best is None or candidate[0] > best[0]:
            best = candidate
    if best:
        return best[1], best[2], best[3]
    raise ProviderError("Не удалось найти выбранный трек в каталоге Deezer для резервной подборки.")


def deezer_radio_fallback(track: str, artist: str, selected: dict[str, Any]) -> dict[str, Any]:
    """Return a clearly labeled Deezer Radio list when MusicBrainz cannot resolve a chosen version."""
    selected_title = str(selected.get("title") or track).strip()
    selected_artist = str(selected.get("artist") or artist).strip()
    artist_id, seed_deezer_id, resolved_artist = _resolve_deezer_radio_seed(selected_title, selected_artist, selected)
    radio_artist = resolved_artist or selected_artist or "Исполнитель не указан"
    radio_rows = deezer_artist_radio(artist_id)
    recommendations: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    selected_identity = (normalize(selected_title), normalize(radio_artist))
    explicitly_requested_remaster = bool(REMASTER_MARKER_RE.search(f"{track} {selected_title}"))
    for row in radio_rows:
        option = deezer_match_option(row)
        if not option:
            continue
        candidate_id = str(option.get("deezer_id") or "")
        title = str(option.get("title") or "").strip()
        candidate_artist = str(option.get("artist") or "").strip()
        release = str(option.get("release") or "")
        identity = (normalize(title), normalize(candidate_artist))
        if candidate_id == seed_deezer_id or not title or not candidate_artist or identity == selected_identity or identity in seen:
            continue
        if REMASTER_MARKER_RE.search(f"{title} {release}") and not explicitly_requested_remaster:
            continue
        if normalize(candidate_artist) == selected_identity[1] and text_match_relevance(selected_title, title) >= 0.92:
            continue
        seen.add(identity)
        recommendations.append({
            "mbid": "",
            "deezer_id": candidate_id,
            "title": title,
            "artist": candidate_artist,
            "release": release,
            "release_mbid": "",
            "artwork_url": str(option.get("artwork_url") or ""),
            "provider_url": str(option.get("provider_url") or ""),
            "similarity": None,
            "source_count": 1,
            "sources": ["Deezer Radio"],
        })
        if len(recommendations) >= 12:
            break
    if not recommendations:
        raise ProviderError("Deezer Radio не вернул подходящих треков для резервной подборки.")

    return {
        "ok": True,
        "input": {"track": track, "artist": artist},
        "matched": {
            "mbid": "",
            "title": selected_title,
            "artist": radio_artist,
            "release": str(selected.get("release") or ""),
            "release_mbid": "",
        },
        "results": recommendations,
        "message": "Прямые рекомендации для выбранной записи получить не удалось; показан резервный список Deezer Radio по исполнителю.",
        "recommendation_mode": "deezer_radio",
        "providers": ["Deezer Radio"],
    }


def cache_provider_matches(track: str, artist: str, provider: str, id_field: str, options: list[dict[str, Any]]) -> None:
    by_id = {str(item.get(id_field) or ""): item for item in options if item.get(id_field)}
    if not by_id:
        return
    key = (normalize(track), normalize(artist), provider)
    with _cache_lock:
        _provider_match_cache[key] = (time.time(), by_id)


def do_match_search(track: str, artist: str) -> dict[str, Any]:
    # Combine public catalog searches with optional authenticated provider APIs.
    # Deezer, Apple Music and MusicBrainz need no user-configured API credentials.
    def safe_search(search_function: Any) -> tuple[list[dict[str, Any]], ProviderError | None]:
        try:
            rows = search_function(track, artist)
            return rows if isinstance(rows, list) else [], None
        except ProviderError as error:
            return [], error

    # Start every configured catalog request together; a slow optional API must
    # not add its latency after the public catalogs have already finished.
    musicbrainz_skipped = len(normalize(track)) <= 3 and not artist.strip()
    spotify_configured = bool(SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET)
    youtube_configured = bool(YOUTUBE_API_KEY)
    workers = 2 + int(not musicbrainz_skipped) + int(spotify_configured) + int(youtube_configured)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        apple_future = executor.submit(safe_search, itunes_search)
        deezer_future = executor.submit(safe_search, deezer_search)
        musicbrainz_future = None if musicbrainz_skipped else executor.submit(safe_search, resolve_search_seeds)
        spotify_future = executor.submit(safe_search, spotify_search) if spotify_configured else None
        youtube_future = executor.submit(safe_search, youtube_search) if youtube_configured else None
        apple_rows, apple_error = apple_future.result()
        deezer_rows, deezer_error = deezer_future.result()
        seeds, musicbrainz_error = musicbrainz_future.result() if musicbrainz_future else ([], None)
        spotify_rows, spotify_error = spotify_future.result() if spotify_future else ([], None)
        youtube_rows, youtube_error = youtube_future.result() if youtube_future else ([], None)

    apple_matches: list[dict[str, Any]] = []
    seen_apple: set[str] = set()
    for row in apple_rows:
        if not isinstance(row, dict):
            continue
        option = itunes_match_option(row)
        if not option or option["itunes_id"] in seen_apple:
            continue
        seen_apple.add(option["itunes_id"])
        apple_matches.append(option)
        if len(apple_matches) >= 14:
            break

    cache_key = (normalize(track), normalize(artist))
    if apple_matches:
        with _cache_lock:
            _itunes_match_cache[cache_key] = (time.time(), {item["itunes_id"]: item for item in apple_matches})

    deezer_matches: list[dict[str, Any]] = []
    seen_deezer: set[str] = set()
    for row in deezer_rows:
        if not isinstance(row, dict):
            continue
        option = deezer_match_option(row)
        if not option or option["deezer_id"] in seen_deezer:
            continue
        seen_deezer.add(option["deezer_id"])
        deezer_matches.append(option)
        if len(deezer_matches) >= 20:
            break
    cache_provider_matches(track, artist, "deezer", "deezer_id", deezer_matches)

    musicbrainz_matches: list[dict[str, Any]] = []
    if musicbrainz_error is None:
        option_limit = 14 if not artist.strip() else 10
        musicbrainz_matches = [match_option(seed) for seed in seeds[:option_limit]]

    spotify_matches: list[dict[str, Any]] = []
    if spotify_configured:
        seen = set()
        for row in spotify_rows:
            if not isinstance(row, dict):
                continue
            option = spotify_match_option(row)
            if not option or option["spotify_id"] in seen:
                continue
            seen.add(option["spotify_id"])
            spotify_matches.append(option)
            if len(spotify_matches) >= 10:
                break
        cache_provider_matches(track, artist, "spotify", "spotify_id", spotify_matches)

    youtube_matches: list[dict[str, Any]] = []
    if youtube_configured:
        seen = set()
        for row in youtube_rows:
            if not isinstance(row, dict):
                continue
            option = youtube_match_option(row)
            if not option or option["youtube_id"] in seen:
                continue
            seen.add(option["youtube_id"])
            youtube_matches.append(option)
            if len(youtube_matches) >= 10:
                break
        cache_provider_matches(track, artist, "youtube", "youtube_id", youtube_matches)

    # Merge cross-catalog duplicates, but retain repeated editions within a source.
    matches: list[dict[str, Any]] = []
    by_identity: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    ordered_sources = deezer_matches + apple_matches + spotify_matches + youtube_matches + musicbrainz_matches
    for option in ordered_sources:
        option_sources = list(dict.fromkeys(option.get("sources") or []))
        key = (normalize(str(option.get("title") or "")), normalize(str(option.get("artist") or "")))
        candidates = by_identity.get(key, [])
        prior = next((candidate for candidate in candidates if not set(candidate.get("sources") or []).intersection(option_sources)), None)
        if prior is None:
            option = dict(option)
            option["sources"] = option_sources
            by_identity[key].append(option)
            matches.append(option)
            continue
        prior["sources"] = list(dict.fromkeys((prior.get("sources") or []) + option_sources))
        for field in ("mbid", "itunes_id", "deezer_id", "spotify_id", "youtube_id", "provider_url", "isrc", "duration_ms", "release_mbid", "artwork_url", "release", "first_release_date"):
            if not prior.get(field) and option.get(field):
                prior[field] = option[field]

    ranked_matches = []
    for index, option in enumerate(matches):
        relevance = match_option_relevance(track, artist, option)
        if relevance >= 0.70:
            ranked_matches.append((relevance, index, option))
    ranked_matches.sort(key=lambda item: (-item[0], item[1]))
    matches = [option for _, _, option in ranked_matches]

    providers: list[str] = []
    if apple_error is None:
        providers.append("Apple Music")
    if deezer_error is None:
        providers.append("Deezer")
    if spotify_configured and spotify_error is None:
        providers.append("Spotify")
    if youtube_configured and youtube_error is None:
        providers.append("YouTube")
    if not musicbrainz_skipped and (musicbrainz_error is None or "Не нашёл эту комбинацию в MusicBrainz" in str(musicbrainz_error)):
        providers.append("MusicBrainz")
    if any(item.get("release_mbid") for item in matches):
        providers.append("Cover Art Archive")

    unconfigured_sources = []
    if not spotify_configured:
        unconfigured_sources.append("Spotify")
    if not youtube_configured:
        unconfigured_sources.append("YouTube")
    provider_warnings = [
        str(error) for error in (apple_error, deezer_error, spotify_error, youtube_error, musicbrainz_error)
        if error and "Не нашёл эту комбинацию в MusicBrainz" not in str(error)
    ]

    no_match_message = "Не нашёл достаточно точных совпадений. Чтобы не показывать случайные треки, список оставлен пустым. Проверь название, добавь исполнителя или открой поиск кнопкой нужной площадки."
    if provider_warnings:
        no_match_message += " Некоторые источники сейчас недоступны."

    return {
        "ok": True,
        "phase": "select",
        "input": {"track": track, "artist": artist},
        "matches": matches[:48],
        "providers": providers,
        "unconfigured_sources": unconfigured_sources,
        "provider_warnings": provider_warnings,
        "message": no_match_message if not matches else "",
        "query_warning": (
            "Название очень короткое и может совпадать с разными песнями. Добавь исполнителя и выбери нужную запись для более точных рекомендаций."
            if len(normalize(track)) <= 3 and not artist.strip() else ""
        ),
    }


def _check_musicbrainz() -> str:
    rows = musicbrainz_recording_query('recording:"Never Gonna Give You Up" AND artist:"Rick Astley"', 1)
    return f"Каталог отвечает (тестовых совпадений: {len(rows)})."


def _check_listenbrainz() -> str:
    # A known MusicBrainz recording ID, so this checks ListenBrainz independently.
    recommendations = similar_recordings([{"id": "719cdb35-4c99-4276-91ae-ffda1defeb87"}])
    return f"ListenBrainz отвечает (тестовых рекомендаций: {len(recommendations)})."


def _check_deezer_api() -> str:
    matches = deezer_search("Never Gonna Give You Up", "Rick Astley")
    return f"Каталог отвечает (тестовых совпадений: {len(matches)})."


def _check_spotify_api() -> str:
    matches = spotify_search("Never Gonna Give You Up", "Rick Astley")
    return f"API поиска отвечает (тестовых совпадений: {len(matches)})."


def _check_youtube_api_key() -> str:
    if not YOUTUBE_API_KEY:
        raise ProviderError("YouTube API key не настроен.")
    # videos.list is a lightweight credential check (1 quota unit), unlike search.list.
    params = urllib.parse.urlencode({
        "part": "id",
        "id": "dQw4w9WgXcQ",
        "key": YOUTUBE_API_KEY,
    })
    data = fetch_json(f"https://www.googleapis.com/youtube/v3/videos?{params}", service="YouTube Data API")
    if not isinstance(data, dict):
        raise ProviderError("YouTube Data API вернул неожиданный ответ.")
    return "Ключ принят; YouTube Data API v3 отвечает (проверка без поиска видео)."


def _api_status_entry(name: str, check) -> dict[str, str]:
    try:
        message = check()
        return {"name": name, "status": "ok", "message": message}
    except Exception as error:
        message = str(error) or "Не удалось проверить соединение."
        # Never return configured credentials even if an upstream error echoes request data.
        for secret in (SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, YOUTUBE_API_KEY):
            if secret:
                message = message.replace(secret, "[скрыто]")
        return {"name": name, "status": "error", "message": message[:280]}


def do_api_status() -> dict[str, Any]:
    """Check public catalog reachability and validate optional credentials safely."""
    checks: list[tuple[str, Any]] = [
        ("Apple Music", lambda: f"Каталог отвечает (тестовых совпадений: {len(itunes_search('Never Gonna Give You Up', 'Rick Astley'))})."),
        ("MusicBrainz", _check_musicbrainz),
        ("ListenBrainz", _check_listenbrainz),
        ("Deezer", _check_deezer_api),
    ]
    entries: dict[str, dict[str, str]] = {}

    if SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET:
        checks.append(("Spotify", _check_spotify_api))
    elif SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET:
        entries["Spotify"] = {"name": "Spotify", "status": "incomplete", "message": "Настройки неполные: нужны Client ID и Client Secret в локальном .env."}
    else:
        entries["Spotify"] = {"name": "Spotify", "status": "unconfigured", "message": "Не настроен. Добавь Client ID и Client Secret в локальный .env."}

    if YOUTUBE_API_KEY:
        checks.append(("YouTube", _check_youtube_api_key))
    else:
        entries["YouTube"] = {"name": "YouTube", "status": "unconfigured", "message": "Не настроен. Добавь API key в локальный .env."}

    with ThreadPoolExecutor(max_workers=max(1, len(checks))) as pool:
        futures = [(name, pool.submit(_api_status_entry, name, check)) for name, check in checks]
        for name, future in futures:
            entries[name] = future.result()

    ordered = [entries[name] for name in ("Apple Music", "MusicBrainz", "ListenBrainz", "Deezer", "Spotify", "YouTube")]
    return {
        "ok": True,
        "sources": ordered,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def do_selected_catalog_search(track: str, artist: str, selected: dict[str, Any]) -> dict[str, Any]:
    selected_title = str(selected.get("title") or track).strip()
    selected_artist = str(selected.get("artist") or artist).strip()
    selected_isrc = str(selected.get("isrc") or "").upper()
    try:
        selected_duration_ms = int(selected.get("duration_ms") or 0)
    except (TypeError, ValueError):
        selected_duration_ms = 0

    def selected_seed_quality(seed: dict[str, Any]) -> float:
        quality = match_quality(seed, selected_title, selected_artist)
        try:
            recording_duration_ms = float(seed.get("length") or 0)
        except (TypeError, ValueError):
            recording_duration_ms = 0.0
        if selected_duration_ms > 0 and recording_duration_ms > 0:
            distance = abs(recording_duration_ms - selected_duration_ms) / selected_duration_ms
            quality += 25.0 if distance <= 0.02 else -min(40.0, distance * 200.0)
        return quality

    # Spotify/Apple may provide an ISRC; duration is a useful secondary bridge
    # when MusicBrainz has many studio/live/extended recordings with the same title.
    isrc_error: ProviderError | None = None
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", selected_isrc):
        try:
            isrc_rows = musicbrainz_recording_query(f"isrc:{selected_isrc}", 10, timeout=8)
            isrc_seeds = pick_seed_recordings(isrc_rows, selected_title, selected_artist)
        except ProviderError as error:
            isrc_seeds = []
            isrc_error = error
        if isrc_seeds:
            seed = isrc_seeds[0]
            return do_search_or_deezer_fallback(
                track,
                artist,
                selected,
                str(seed.get("id") or ""),
                resolved_track=str(seed.get("title") or selected_title),
                resolved_artist=artist_credit(seed),
                resolved_seeds=isrc_seeds,
            )

    # The initial variant search may already have resolved MusicBrainz records.
    # Reuse those results before issuing another network request for this selection.
    cache_key = (normalize(track), normalize(artist))
    with _cache_lock:
        cached_match = _match_cache.get(cache_key)
        cached_seeds = list(cached_match[1]) if cached_match and time.time() - cached_match[0] < CACHE_TTL else []
    if cached_seeds:
        best_seed = max(cached_seeds, key=selected_seed_quality)
        return do_search_or_deezer_fallback(
            track,
            artist,
            selected,
            str(best_seed.get("id") or ""),
            resolved_seeds=cached_seeds,
        )

    if isrc_error and ("timed out" in str(isrc_error).casefold() or "timeout" in str(isrc_error).casefold()):
        return deezer_radio_after_failure(track, artist, selected, isrc_error)

    # Storefront titles may append remaster/video labels. Try the selected exact
    # text first, then the user's query; use a slightly longer deadline because
    # the user has already chosen a specific version and recommendations depend on it.
    candidate_pairs = (
        (selected_title, selected_artist),
        (track.strip(), selected_artist),
        (selected_title, artist.strip()),
        (track.strip(), artist.strip()),
    )
    seen: set[tuple[str, str]] = set()
    last_error: ProviderError | None = None
    for candidate_title, candidate_artist in candidate_pairs:
        key = (normalize(candidate_title), normalize(candidate_artist))
        if not candidate_title or key in seen:
            continue
        seen.add(key)
        try:
            resolved_seeds = resolve_search_seeds(candidate_title, candidate_artist, timeout=8)
        except ProviderError as error:
            last_error = error
            if "Не нашёл эту комбинацию в MusicBrainz" not in str(error):
                return deezer_radio_after_failure(track, artist, selected, error)
            continue
        if not resolved_seeds:
            last_error = ProviderError("Не нашёл эту комбинацию в MusicBrainz.")
            continue
        best_seed = max(resolved_seeds, key=selected_seed_quality)
        return do_search_or_deezer_fallback(
            candidate_title,
            candidate_artist,
            selected,
            str(best_seed.get("id") or ""),
            resolved_seeds=resolved_seeds,
        )
    fallback_cause = last_error or ProviderError("Не удалось связать выбранную запись с MusicBrainz.")
    return deezer_radio_after_failure(track, artist, selected, fallback_cause)


def do_itunes_selection(track: str, artist: str, itunes_id: str) -> dict[str, Any]:
    cache_key = (normalize(track), normalize(artist))
    now = time.time()
    with _cache_lock:
        cached = _itunes_match_cache.get(cache_key)
        selected = cached[1].get(itunes_id) if cached and now - cached[0] < CACHE_TTL else None
    if not selected:
        do_match_search(track, artist)
        with _cache_lock:
            cached = _itunes_match_cache.get(cache_key)
            selected = cached[1].get(itunes_id) if cached and time.time() - cached[0] < CACHE_TTL else None
    if not selected:
        raise ProviderError("Выбранная версия устарела. Повтори поиск и выбери запись снова.")
    return do_selected_catalog_search(track, artist, selected)


def do_provider_selection(track: str, artist: str, provider: str, provider_id: str) -> dict[str, Any]:
    id_fields = {"spotify": "spotify_id", "youtube": "youtube_id", "deezer": "deezer_id"}
    id_field = id_fields.get(provider)
    if not id_field:
        raise ProviderError("Неизвестная музыкальная площадка. Повтори поиск вариантов.")
    cache_key = (normalize(track), normalize(artist), provider)
    now = time.time()
    with _cache_lock:
        cached = _provider_match_cache.get(cache_key)
        selected = cached[1].get(provider_id) if cached and now - cached[0] < CACHE_TTL else None
    if not selected:
        do_match_search(track, artist)
        with _cache_lock:
            cached = _provider_match_cache.get(cache_key)
            selected = cached[1].get(provider_id) if cached and time.time() - cached[0] < CACHE_TTL else None
    if not selected:
        raise ProviderError("Результат площадки устарел или API не настроен. Повтори поиск или проверь .env.")
    return do_selected_catalog_search(track, artist, selected)


def do_search(
    track: str,
    artist: str,
    selected_mbid: str,
    *,
    resolved_seeds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cache_key = (normalize(track), normalize(artist), selected_mbid.casefold())
    now = time.time()
    with _cache_lock:
        cached = _cache.get(cache_key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]

    all_seeds = list(resolved_seeds) if resolved_seeds is not None else resolve_search_seeds(track, artist)
    main_seed = next((seed for seed in all_seeds if str(seed.get("id") or "").casefold() == selected_mbid.casefold()), None)
    if not main_seed:
        raise ProviderError("Выбранная версия больше не найдена. Повтори поиск и выбери запись из списка.")

    # Stay tied to the exact selected recording. Keep at most four close editions
    # as corroborating seeds; broad artist-based suggestions stay out of the main list.
    title_key = normalize(str(main_seed.get("title") or ""))
    artist_key = normalize(artist_credit(main_seed))
    related_seeds = [
        seed for seed in all_seeds
        if normalize(str(seed.get("title") or "")) == title_key
        and normalize(artist_credit(seed)) == artist_key
        and str(seed.get("id") or "").casefold() != selected_mbid.casefold()
    ]
    try:
        main_duration = float(main_seed.get("length") or 0)
    except (TypeError, ValueError):
        main_duration = 0.0

    def seed_distance(seed: dict[str, Any]) -> float:
        try:
            candidate_duration = float(seed.get("length") or 0)
        except (TypeError, ValueError):
            candidate_duration = 0.0
        if main_duration > 0 and candidate_duration > 0:
            return abs(candidate_duration - main_duration) / main_duration
        return 10.0

    related_seeds.sort(key=lambda seed: (
        seed_distance(seed),
        -match_quality(seed, str(main_seed.get("title") or ""), artist_credit(main_seed)),
    ))
    if main_duration > 0:
        close_editions = [seed for seed in related_seeds if seed_distance(seed) <= 0.15]
        if close_editions:
            related_seeds = close_editions
    seeds = [main_seed] + related_seeds[:4]
    seeds = seeds or [main_seed]

    matched = match_option(main_seed)
    try:
        similar = similar_recordings(seeds)
    except ProviderError as error:
        raise ProviderError("Исходный трек найден, но сервис рекомендаций ListenBrainz сейчас недоступен. Попробуй ещё раз позже.") from error

    recommendations = build_recommendations(similar, seeds, requested_track=track)
    recommendation_mode = "track"
    message = ""
    if not recommendations:
        message = "По этой записи не нашлось достаточно сильных прямых рекомендаций. Чтобы сохранить точность, список не дополнялся треками только по похожему исполнителю. Попробуй другую версию исходного трека."
    elif len(recommendations) < 5:
        message = "Найдено мало прямых совпадений. Более общие рекомендации по похожим исполнителям не добавлялись, чтобы не снижать точность."

    response = {
        "ok": True,
        "input": {"track": track, "artist": artist},
        "matched": matched,
        "results": recommendations,
        "message": message,
        "recommendation_mode": recommendation_mode,
        "providers": ["MusicBrainz", "ListenBrainz", "Cover Art Archive"],
    }
    with _cache_lock:
        _cache[cache_key] = (time.time(), response)
    return response


def deezer_radio_after_failure(track: str, artist: str, selected: dict[str, Any], cause: ProviderError) -> dict[str, Any]:
    try:
        return deezer_radio_fallback(track, artist, selected)
    except ProviderError as fallback_error:
        cause_message = user_facing_provider_error(cause)
        fallback_message = user_facing_provider_error(fallback_error)
        raise ProviderError(f"{cause_message} Резервная подборка Deezer Radio тоже не сработала: {fallback_message}") from fallback_error


def do_search_or_deezer_fallback(
    track: str,
    artist: str,
    selected: dict[str, Any],
    selected_mbid: str,
    *,
    resolved_track: str | None = None,
    resolved_artist: str | None = None,
    resolved_seeds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    search_track = resolved_track or track
    search_artist = resolved_artist or artist
    try:
        result = do_search(search_track, search_artist, selected_mbid, resolved_seeds=resolved_seeds)
    except ProviderError as error:
        return deezer_radio_after_failure(track, artist, selected, error)
    if not isinstance(result, dict) or "results" not in result:
        return result
    if result.get("results"):
        return result
    cause = ProviderError(str(result.get("message") or "ListenBrainz не вернул прямых рекомендаций."))
    return deezer_radio_after_failure(track, artist, selected, cause)


def do_selected_recording_search(track: str, artist: str, selected_mbid: str) -> dict[str, Any]:
    selected = {"mbid": selected_mbid, "title": track, "artist": artist}
    resolved_seeds: list[dict[str, Any]] | None = None
    cache_key = (normalize(track), normalize(artist))
    with _cache_lock:
        cached_match = _match_cache.get(cache_key)
        cached_seeds = list(cached_match[1]) if cached_match and time.time() - cached_match[0] < CACHE_TTL else []
    selected_seed = next(
        (seed for seed in cached_seeds if str(seed.get("id") or "").casefold() == selected_mbid.casefold()),
        None,
    )
    if selected_seed:
        selected_artist = artist_credit(selected_seed)
        selected.update({
            "title": str(selected_seed.get("title") or track),
            "artist": selected_artist if selected_artist != "Неизвестный исполнитель" else artist,
            "release": release_title(selected_seed),
            "release_mbid": recording_release_mbid(selected_seed),
        })
        resolved_seeds = cached_seeds
    return do_search_or_deezer_fallback(
        track, artist, selected, selected_mbid, resolved_seeds=resolved_seeds
    )


class SonarHandler(SimpleHTTPRequestHandler):
    server_version = "SonarLocal/0.2"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def send_html(self, status: int, content: str) -> None:
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def render_search_fallback(
        self, track: str, artist: str, payload: dict[str, Any] | None = None, error: str = ""
    ) -> str:
        esc = lambda value: html.escape(str(value or ""), quote=True)
        content = ""
        if error:
            content = f'<div class="notice error" role="alert">{esc(error)}</div>'
        elif payload and payload.get("phase") == "select":
            matches = payload.get("matches") if isinstance(payload.get("matches"), list) else []
            cards = []
            for item in matches:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "Название неизвестно")
                item_artist = str(item.get("artist") or "Исполнитель не указан")
                details = " · ".join(part for part in (str(item.get("release") or ""), str(item.get("first_release_date") or "")[:4]) if part)
                sources = item.get("sources") if isinstance(item.get("sources"), list) else []
                selection = {"track": track, "artist": artist}
                mbid = str(item.get("mbid") or "")
                itunes_id = str(item.get("itunes_id") or "")
                spotify_id = str(item.get("spotify_id") or "")
                youtube_id = str(item.get("youtube_id") or "")
                deezer_id = str(item.get("deezer_id") or "")
                if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", mbid):
                    selection["recording_mbid"] = mbid
                elif itunes_id.isdigit():
                    selection["itunes_id"] = itunes_id
                elif deezer_id.isdigit():
                    selection.update({"provider": "deezer", "provider_id": deezer_id})
                elif re.fullmatch(r"[A-Za-z0-9]{10,64}", spotify_id):
                    selection.update({"provider": "spotify", "provider_id": spotify_id})
                elif re.fullmatch(r"[A-Za-z0-9_-]{11}", youtube_id):
                    selection.update({"provider": "youtube", "provider_id": youtube_id})
                else:
                    selection = {}
                choose = (
                    f'<a class="button" href="/?{esc(urllib.parse.urlencode(selection))}">Выбрать эту версию →</a>'
                    if selection else '<span class="muted">Нет доступного способа выбора</span>'
                )
                info = f'<p>{esc(item_artist)}{f" · {esc(details)}" if details else ""}</p>'
                source_text = " + ".join(str(source) for source in sources)
                cards.append(
                    f'<article class="card"><div><h2>{esc(title)}</h2>{info}'
                    f'<small>{esc(source_text)}</small></div>{choose}</article>'
                )
            providers = payload.get("providers") if isinstance(payload.get("providers"), list) else []
            warnings = payload.get("provider_warnings") if isinstance(payload.get("provider_warnings"), list) else []
            query_warning = str(payload.get("query_warning") or "")
            content = (
                f'<p class="muted">Найдено вариантов: {len(matches)}. Источники: {esc(", ".join(providers)) or "открытые каталоги"}.</p>'
                + (f'<p class="notice">{esc(query_warning)}</p>' if query_warning else "")
                + (f'<p class="notice">{esc(" ".join(str(warning) for warning in warnings))}</p>' if warnings else "")
                + ("".join(cards) if cards else f'<div class="notice">{esc(payload.get("message") or "Точных вариантов не найдено. Проверь название и добавь исполнителя.")}</div>')
            )
        elif payload:
            matched = payload.get("matched") if isinstance(payload.get("matched"), dict) else {}
            result_items = payload.get("results") if isinstance(payload.get("results"), list) else []
            cards = []
            for rank, item in enumerate(result_items, 1):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "Название неизвестно")
                item_artist = str(item.get("artist") or "Исполнитель не указан")
                release = str(item.get("release") or "")
                mbid = str(item.get("mbid") or "")
                link = (
                    f'<a href="https://musicbrainz.org/recording/{esc(mbid)}" target="_top" rel="noreferrer">MusicBrainz ↗</a>'
                    if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", mbid)
                    else ""
                )
                platform_links = "".join(
                    f'<a href="{esc(platform_search_url(platform, title, item_artist))}" target="_top" rel="noreferrer">{esc(label)} ↗</a>'
                    for platform, label in (
                        ("apple", "Apple Music"), ("spotify", "Spotify"), ("youtube", "YouTube Music"),
                        ("yandex", "Яндекс Музыка"), ("deezer", "Deezer"), ("soundcloud", "SoundCloud"),
                    )
                )
                cards.append(
                    f'<article class="card"><div><h2>{esc(title)}</h2><p>{esc(item_artist)}{f" · {esc(release)}" if release else ""}</p>'
                    f'<small>№{rank} в списке · {esc(", ".join(item.get("sources", [])) if isinstance(item.get("sources"), list) else "ListenBrainz")}</small>'
                    f'<nav class="links">{platform_links}{link}</nav></div></article>'
                )
            matched_title = str(matched.get("title") or track)
            matched_artist = str(matched.get("artist") or artist)
            message = str(payload.get("message") or "")
            content = (
                f'<p class="muted">Подборка для: <strong>{esc(matched_title)} — {esc(matched_artist)}</strong></p>'
                + (f'<p class="notice">{esc(message)}</p>' if message else "")
                + ("".join(cards) if cards else '<div class="notice">Похожих треков пока нет для этой записи.</div>')
            )

        return f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Сонар — онлайн-поиск</title><style>
:root{{color-scheme:dark;--bg:#10130f;--panel:#191d18;--line:#30372e;--text:#f2f3ed;--muted:#adb5a8;--accent:#c8f169}}
*{{box-sizing:border-box}}body{{margin:0;background:radial-gradient(ellipse at 85% 0,#29351d 0,transparent 42%),var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:920px;margin:auto;padding:32px 20px 80px}}header{{display:flex;justify-content:space-between;align-items:center;margin-bottom:42px}}.brand{{color:var(--accent);font-weight:800;font-size:25px;text-decoration:none}}.tag{{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.12em}}
h1{{font-size:clamp(32px,6vw,58px);line-height:1.04;margin:0 0 12px}}.lead{{color:var(--muted);margin:0 0 26px}}
form,.card,.notice{{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:20px;margin:14px 0}}.fields{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}label{{display:grid;gap:8px;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.09em}}
input{{width:100%;background:#10130f;border:1px solid var(--line);border-radius:10px;padding:13px;color:var(--text);font:inherit}}button,.button{{display:inline-block;border:0;border-radius:999px;background:var(--accent);color:#171b13;padding:12px 18px;font-weight:800;text-decoration:none;cursor:pointer;margin-top:16px}}
.card{{display:flex;justify-content:space-between;align-items:center;gap:18px}}.card h2{{font-size:19px;margin:0 0 4px}}.card p{{margin:0;color:var(--muted)}}small,.muted{{color:var(--muted)}}
.listen-form{{display:flex;align-items:center;gap:7px;flex:0 0 auto;margin:0;padding:8px}}.listen-form select{{background:#10130f;color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px}}.listen-form button{{margin:0;padding:9px 12px}}.notice{{border-color:#65512d}}.notice.error{{border-color:#904c48;color:#ffd8d3}}.links{{display:flex;gap:12px;flex-wrap:wrap;margin-top:10px}}a{{color:var(--accent)}}.back{{display:inline-block;margin:8px 0 22px}}@media(max-width:640px){{.fields{{grid-template-columns:1fr}}.card{{align-items:flex-start;flex-direction:column}}header{{margin-bottom:32px}}}}
</style></head><body><main><header><a class="brand" href="/">сонар.</a><span class="tag">Онлайн-поиск музыки</span></header>
<h1>Найди похожую музыку</h1><p class="lead">Поиск работает на сервере сайта и не требует установки приложения.</p>
<form action="/" method="get"><div class="fields"><label>Название трека<input name="track" required maxlength="180" value="{esc(track)}" placeholder="Например, Never Gonna Give You Up"></label>
<label>Исполнитель — необязательно<input name="artist" maxlength="180" value="{esc(artist)}" placeholder="Можно оставить пустым"></label></div><button type="submit">Найти варианты →</button></form>
<a class="back" href="/">← Новый поиск</a>{content}</main></body></html>'''

    def handle_site_search(self, query: str) -> None:
        params = urllib.parse.parse_qs(query)
        track = (params.get("track") or [""])[0].strip()
        artist = (params.get("artist") or [""])[0].strip()
        if not track:
            self.send_html(200, self.render_search_fallback(track, artist, error="Укажи название трека."))
            return
        if len(track) > 180 or len(artist) > 180:
            self.send_html(200, self.render_search_fallback(track, artist, error="Название и исполнитель должны быть короче 180 символов."))
            return
        selected_mbid = (params.get("recording_mbid") or [""])[0].strip()
        itunes_id = (params.get("itunes_id") or [""])[0].strip()
        provider = (params.get("provider") or [""])[0].strip().lower()
        provider_id = (params.get("provider_id") or [""])[0].strip()
        if selected_mbid and not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", selected_mbid):
            self.send_html(200, self.render_search_fallback(track, artist, error="Не удалось распознать выбранную запись. Повтори поиск вариантов."))
            return
        if itunes_id and not itunes_id.isdigit():
            self.send_html(200, self.render_search_fallback(track, artist, error="Не удалось распознать выбранный трек."))
            return
        if provider and provider not in {"spotify", "youtube", "deezer"}:
            self.send_html(200, self.render_search_fallback(track, artist, error="Неизвестная музыкальная площадка."))
            return
        if provider_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", provider_id):
            self.send_html(200, self.render_search_fallback(track, artist, error="Не удалось распознать выбранный трек."))
            return
        if bool(provider) != bool(provider_id) or sum(bool(value) for value in (selected_mbid, itunes_id, provider_id)) > 1:
            self.send_html(200, self.render_search_fallback(track, artist, error="Не удалось определить выбранную запись. Повтори поиск."))
            return
        try:
            if itunes_id:
                result = do_itunes_selection(track, artist, itunes_id)
            elif provider_id:
                result = do_provider_selection(track, artist, provider, provider_id)
            elif selected_mbid:
                result = do_selected_recording_search(track, artist, selected_mbid)
            else:
                result = do_match_search(track, artist)
            self.send_html(200, self.render_search_fallback(track, artist, payload=result))
        except ProviderError as error:
            self.send_html(200, self.render_search_fallback(track, artist, error=user_facing_provider_error(error)))
        except Exception as error:
            self.log_error("Website fallback search failed: %r", error)
            self.send_html(200, self.render_search_fallback(track, artist, error="Во время поиска произошла ошибка. Попробуй ещё раз."))

    def _is_secret_file_path(self, url_path: str) -> bool:
        decoded = urllib.parse.unquote(urllib.parse.urlsplit(url_path).path)
        for part in decoded.replace("\\", "/").split("/"):
            name = part.casefold()
            if name == ".env" or name == ".envrc" or (name.startswith(".env.") and name != ".env.example"):
                return True
        return False

    def _is_cross_site_api_request(self) -> bool:
        fetch_site = self.headers.get("Sec-Fetch-Site", "").strip().lower()
        has_app_marker = self.headers.get("X-Sonar-Client") == "sonar-ui-v1"
        # Accept same-origin/same-site contexts even if a preview proxy strips the app marker.
        # Other contexts must carry the non-simple marker (cross-origin browsers would need a
        # preflight, which this server deliberately does not allow).
        if fetch_site in {"same-origin", "same-site"}:
            return False
        return not has_app_marker

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in {"/api/search", "/api/status", "/api/vibe-search", "/api/vibe-search/status"} and self._is_cross_site_api_request():
            self.send_json(403, {"ok": False, "error": "Запросы к локальному API разрешены только из приложения Сонар."})
            return
        if parsed.path == "/go":
            params = urllib.parse.parse_qs(parsed.query)
            platform = (params.get("platform") or [""])[0]
            title = (params.get("title") or [""])[0].strip()
            artist = (params.get("artist") or [""])[0].strip()
            if not title or len(title) > 180 or len(artist) > 180:
                self.send_error(400, "Укажи название трека и исполнителя короче 180 символов.")
                return
            try:
                target = resolve_listen_url(platform, title, artist)
            except ProviderError as error:
                self.send_error(400, str(error))
                return
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            return
        if parsed.path == "/api/health":
            self.send_json(200, {"ok": True, "service": "sonar-local", "build": SERVER_BUILD_ID})
            return
        if parsed.path == "/api/status":
            self.send_json(200, do_api_status())
            return
        if parsed.path == "/api/vibe-search/status":
            params = urllib.parse.parse_qs(parsed.query)
            job_id = (params.get("id") or [""])[0]
            job = get_vibe_job(job_id) if re.fullmatch(r"[A-Za-z0-9_-]{20,64}", job_id) else None
            if not job:
                self.send_json(404, {"ok": False, "error": "Поиск истёк или сервер перезапущен. Запусти поиск ещё раз."})
            else:
                self.send_json(200, {"ok": True, **job})
            return
        if self._is_secret_file_path(self.path):
            self.send_error(404, "File not found")
            return
        if parsed.path == "/" and "track" in urllib.parse.parse_qs(parsed.query):
            self.handle_site_search(parsed.query)
            return
        if parsed.path != "/api/search":
            super().do_GET()
            return
        params = urllib.parse.parse_qs(parsed.query)
        track = (params.get("track") or [""])[0].strip()
        artist = (params.get("artist") or [""])[0].strip()
        if not track:
            self.send_json(400, {"ok": False, "error": "Укажи название трека. Имя исполнителя можно не вводить."})
            return
        if len(track) > 180 or len(artist) > 180:
            self.send_json(400, {"ok": False, "error": "Название и имя исполнителя должны быть короче 180 символов."})
            return
        selected_mbid = (params.get("recording_mbid") or [""])[0].strip()
        itunes_id = (params.get("itunes_id") or [""])[0].strip()
        provider = (params.get("provider") or [""])[0].strip().lower()
        provider_id = (params.get("provider_id") or [""])[0].strip()
        if selected_mbid and not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", selected_mbid):
            self.send_json(400, {"ok": False, "error": "Не удалось распознать выбранную запись. Повтори поиск вариантов."})
            return
        if itunes_id and not itunes_id.isdigit():
            self.send_json(400, {"ok": False, "error": "Не удалось распознать выбранный трек. Повтори поиск вариантов."})
            return
        if provider and provider not in {"spotify", "youtube", "deezer"}:
            self.send_json(400, {"ok": False, "error": "Эта площадка пока не подключена к поиску. Повтори поиск вариантов."})
            return
        if provider_id and not provider:
            self.send_json(400, {"ok": False, "error": "Не удалось определить площадку выбранного трека."})
            return
        if provider_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", provider_id):
            self.send_json(400, {"ok": False, "error": "Не удалось распознать выбранный трек. Повтори поиск вариантов."})
            return
        if bool(provider) != bool(provider_id):
            self.send_json(400, {"ok": False, "error": "Повтори выбор записи с площадки."})
            return
        if sum(bool(value) for value in (selected_mbid, itunes_id, provider_id)) > 1:
            self.send_json(400, {"ok": False, "error": "Выбери одну запись и повтори поиск."})
            return
        try:
            if itunes_id:
                result = do_itunes_selection(track, artist, itunes_id)
            elif provider_id:
                result = do_provider_selection(track, artist, provider, provider_id)
            elif selected_mbid:
                result = do_selected_recording_search(track, artist, selected_mbid)
            else:
                result = do_match_search(track, artist)
            self.send_json(200, result)
        except ProviderError as error:
            self.send_json(502, {"ok": False, "error": user_facing_provider_error(error)})
        except Exception as error:  # Keep the UI responsive and avoid leaking a traceback.
            self.log_error("Search failed: %r", error)
            self.send_json(500, {"ok": False, "error": "Во время поиска произошла ошибка. Попробуй ещё раз."})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in {"/api/vibe-search", "/api/vibe-search/start"}:
            self.send_error(404, "Unknown API endpoint")
            return
        if self._is_cross_site_api_request():
            self.send_json(403, {"ok": False, "error": "Запросы к локальному API разрешены только из приложения Сонар."})
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self.send_json(415, {"ok": False, "error": "Для поиска по звучанию нужен JSON-профиль ползунков."})
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except (TypeError, ValueError):
            content_length = 0
        if content_length < 1 or content_length > 4096:
            self.send_json(413 if content_length > 4096 else 400, {"ok": False, "error": "Проверь данные ползунков и повтори поиск."})
            return
        try:
            profile = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(400, {"ok": False, "error": "Не удалось прочитать звуковой профиль. Проверь ползунки и повтори поиск."})
            return
        try:
            if parsed.path == "/api/vibe-search/start":
                self.send_json(202, {"ok": True, "job_id": start_vibe_job(profile)})
            else:
                self.send_json(200, do_vibe_search(profile))
        except ValueError as error:
            self.send_json(400, {"ok": False, "error": str(error)})
        except ProviderError as error:
            self.send_json(502, {"ok": False, "error": user_facing_provider_error(error)})
        except Exception as error:  # Keep the UI responsive and avoid leaking a traceback.
            self.log_error("Vibe search failed: %r", error)
            self.send_json(500, {"ok": False, "error": "Не удалось выполнить поиск по профилю звучания. Попробуй ещё раз."})

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), SonarHandler)
    print(f"Сонар запущен: http://localhost:{PORT}", flush=True)
    print("Открой приложение в браузере и введи название трека и исполнителя.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
