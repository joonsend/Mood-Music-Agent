import json
import os
import re
import unicodedata
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

BASE_DIR = Path(__file__).resolve().parent
HISTORY_FILE = BASE_DIR / "listening_history.json"

# 브라우저로 열거나 Playwright로 접속해도 되는 유튜브 호스트 목록
_ALLOWED_YT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}

# 유튜브 검색 결과를 "재생목록"만 보이도록 거르는 필터 값
_YT_PLAYLIST_FILTER = "EgIQAw%253D%253D"

# YouTube Music 검색이 응답하지 않을 때 기다리는 최대 시간(초)
_YTMUSIC_TIMEOUT_SEC = 10

# 앨범 종류별 가산점: 같은 제목이면 싱글보다 정규 앨범을 우선합니다.
_ALBUM_TYPE_BONUS = {"album": 2, "ep": 1}

# 검색 결과 페이지에서 list= 링크와, 그 링크가 속한 결과 카드의 텍스트를 모으는 스크립트
_COLLECT_PLAYLIST_LINKS_JS = """() => [...document.querySelectorAll('a[href*="list="]')].map(a => {
  const card = a.closest('yt-lockup-view-model, ytd-playlist-renderer, ytd-radio-renderer, ytd-video-renderer');
  return {
    href: a.getAttribute('href') || '',
    text: (a.innerText || '').trim(),
    cardText: card ? (card.innerText || '').trim().slice(0, 300) : ''
  };
})"""


class HistoryCorruptedError(Exception):
    """청취 기록 파일을 JSON으로 읽을 수 없을 때 발생합니다."""


def _safe_int(value, default: int = 0) -> int:
    """정수로 바꿀 수 없는 값이면 기본값을 돌려줍니다."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def is_safe_youtube_url(url: str) -> bool:
    """https 스킴의 유튜브 도메인 주소인지 확인합니다."""
    parsed = urlparse((url or "").strip())
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in _ALLOWED_YT_HOSTS


def _normalize_album_record(item: dict) -> dict:
    """키 이름이 제각각인 앨범 레코드를 표준 형태로 맞춥니다."""
    return {
        "id": item.get("id"),
        "band": item.get("band") or item.get("artist") or "아티스트 미상",
        "album_title": item.get("album_title") or item.get("title") or "앨범명 미상",
        "play_count": _safe_int(item.get("play_count", 0)),
        "mood_tags": list(item.get("mood_tags") or []),
        "tracks_preview": list(item.get("tracks_preview") or []),
        "playlist_url": item.get("playlist_url") or item.get("url") or "",
    }


def _normalize_youtube_playlist_url(raw_url: str) -> str:
    """list 파라미터가 있는 유튜브 주소를 표준 재생목록 주소로 바꿉니다.
    재생목록 주소가 아니면 빈 문자열을 돌려줍니다.
    """
    url = (raw_url or "").strip()
    if not url:
        return ""

    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if "youtube.com" not in host and "youtu.be" not in host:
        return ""

    query_params = parse_qs(parsed.query)
    list_ids = query_params.get("list", [])
    playlist_id = (list_ids[0] if list_ids else "").strip()

    if not playlist_id or not re.fullmatch(r"[A-Za-z0-9_-]{4,}", playlist_id):
        return ""

    return f"https://www.youtube.com/playlist?list={playlist_id}"


def _build_youtube_search_url(band: str, album_title: str) -> str:
    """밴드명과 앨범명으로 재생목록만 보이는 유튜브 검색 결과 주소를 만듭니다."""
    query = f"{band} {album_title} album".strip()
    return (
        f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
        f"&sp={_YT_PLAYLIST_FILTER}"
    )


def _compact(text: str) -> str:
    """비교용으로 악센트를 떼고(å→a) 소문자로 바꾼 뒤 공백·문장부호를 없앱니다."""
    folded = unicodedata.normalize("NFKD", text or "")
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", "", folded.lower())


def _search_ytmusic_albums(query: str) -> list[dict]:
    """YouTube Music에서 앨범만 검색합니다. 라이브러리가 없거나 실패하면 빈 목록을 돌려줍니다."""
    try:
        from ytmusicapi import YTMusic
    except ImportError:
        return []

    def _run() -> list[dict]:
        return YTMusic().search(query, filter="albums", limit=10) or []

    # ytmusicapi에는 요청 시간 제한이 없어서, 별도 스레드로 실행하고 일정 시간만 기다립니다.
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        return executor.submit(_run).result(timeout=_YTMUSIC_TIMEOUT_SEC)
    except FutureTimeoutError:
        return []
    except Exception:
        return []
    finally:
        executor.shutdown(wait=False)


def _find_album_playlist_ytmusic(band: str, album_title: str) -> dict | None:
    """YouTube Music에서 밴드명과 앨범명이 맞는 공식 앨범 재생목록을 찾습니다.
    아티스트가 다르거나 제목이 맞지 않는 결과는 고르지 않으며, 못 찾으면 None을 돌려줍니다.
    """
    band_key = _compact(band)
    album_key = _compact(album_title)
    if not album_key:
        return None

    best: dict | None = None
    best_score = -1
    for item in _search_ytmusic_albums(f"{band} {album_title}".strip()):
        playlist_id = item.get("playlistId")
        if not playlist_id:
            continue

        artist_names = [a.get("name", "") for a in item.get("artists") or []]
        artist_key = _compact(" ".join(artist_names))
        if band_key and band_key not in artist_key and artist_key not in band_key:
            continue

        title_key = _compact(item.get("title", ""))
        if not title_key:
            continue
        if title_key == album_key:
            score = 3
        elif album_key in title_key or title_key in album_key:
            score = 1
        else:
            continue
        score += _ALBUM_TYPE_BONUS.get(str(item.get("type", "")).lower(), 0)

        if score > best_score:
            best_score = score
            best = {
                "playlist_url": f"https://www.youtube.com/playlist?list={playlist_id}",
                "title": item.get("title", ""),
                "artists": artist_names,
                "type": item.get("type", ""),
                "year": item.get("year", ""),
            }

    return best


def _extract_playlist_url(href: str, base_url: str) -> str:
    """페이지 안의 링크를 절대 주소로 바꾼 뒤 재생목록 주소만 골라냅니다."""
    if not href:
        return ""
    full_url = urljoin(base_url, href)
    return _normalize_youtube_playlist_url(full_url)


def _load_history_strict() -> list[dict]:
    """청취 기록을 읽습니다. 파일이 손상되었으면 HistoryCorruptedError를 발생시킵니다."""
    if not HISTORY_FILE.exists():
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise HistoryCorruptedError(str(e)) from e
    if not isinstance(raw_data, list):
        raise HistoryCorruptedError("최상위 구조가 리스트가 아닙니다.")
    return [_normalize_album_record(row) for row in raw_data if isinstance(row, dict)]


def _save_history(history: list[dict]) -> None:
    """임시 파일에 먼저 쓴 뒤 교체해서, 저장 중 중단되어도 원본이 깨지지 않게 합니다."""
    tmp_path = HISTORY_FILE.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, HISTORY_FILE)


def get_listening_history() -> list[dict]:
    """사용자가 자주 듣는 밴드 앨범 목록을 조회합니다. 파일이 손상되었으면 빈 목록을 돌려줍니다."""
    try:
        return _load_history_strict()
    except HistoryCorruptedError:
        return []


def select_album_by_mood(moods: list[str], band_name: str = "", limit: int = 3) -> dict:
    """분위기 태그(moods), 밴드명(band_name), 재생 횟수를 기준으로 어울리는 앨범을 골라 줍니다."""
    albums = get_listening_history()
    normalized_moods = [str(m).strip().lower() for m in (moods or []) if str(m).strip()]
    target_band = str(band_name or "").strip().lower()

    scored_albums: list[dict] = []
    for album in albums:
        tags = [str(t).lower() for t in album.get("mood_tags", [])]
        band_lower = album.get("band", "").lower()

        band_match = 1 if (target_band and target_band in band_lower) else 0
        mood_match_count = sum(
            1 for m in normalized_moods if any(m in tag or tag in m for tag in tags)
        )
        scored_albums.append({
            **album,
            "band_match": band_match,
            "match_count": mood_match_count,
        })

    # 밴드 일치 > 분위기 일치 개수 > 재생 횟수 순으로 정렬
    scored_albums.sort(
        key=lambda x: (x["band_match"], x["match_count"], x.get("play_count", 0)),
        reverse=True,
    )

    safe_limit = max(1, min(_safe_int(limit, 3) or 3, len(scored_albums))) if scored_albums else 0
    selected = scored_albums[:safe_limit]

    return {
        "requested_moods": moods or [],
        "requested_band": band_name or "",
        "selected_count": len(selected),
        "recommended_albums": selected,
    }


def open_album_playlist_in_browser(
    band: str = "",
    album_title: str = "",
    playlist_url: str = "",
) -> dict:
    """선택한 앨범의 유튜브 재생목록(또는 검색 결과) 주소를 브라우저로 엽니다.
    비어 있는 정보는 청취 기록에서 찾아 채우며, https 유튜브 주소만 엽니다.
    """
    history = get_listening_history()
    matched_album = None

    target_url = (playlist_url or "").strip()
    target_album = (album_title or "").strip().lower()
    target_band = (band or "").strip().lower()

    if target_url:
        matched_album = next((a for a in history if a.get("playlist_url") == target_url), None)
    if not matched_album and target_album:
        matched_album = next(
            (a for a in history if target_album in a.get("album_title", "").lower()),
            None,
        )
    if not matched_album and target_band:
        matched_album = next(
            (a for a in history if target_band in a.get("band", "").lower()),
            None,
        )

    known_band = (band or "").strip() or (matched_album.get("band", "") if matched_album else "")
    known_album = (album_title or "").strip() or (matched_album.get("album_title", "") if matched_album else "")
    final_band = known_band or "밴드"
    final_album = known_album or "앨범"
    final_url = target_url or (matched_album.get("playlist_url", "") if matched_album else "")

    if not final_url:
        return {
            "status": "error",
            "band": final_band,
            "album_title": final_album,
            "message": "재생목록 URL이 비어 있어 브라우저를 열 수 없습니다.",
        }

    if not is_safe_youtube_url(final_url):
        return {
            "status": "error",
            "band": final_band,
            "album_title": final_album,
            "message": "허용되지 않은 URL이라 열지 않았습니다. (https 유튜브 주소만 허용)",
        }

    try:
        opened = webbrowser.open(final_url)
        played = record_album_play(playlist_url=final_url, band=known_band, album_title=known_album)
        return {
            "status": "opened" if opened else "requested",
            "band": final_band,
            "album_title": final_album,
            "playlist_url": final_url,
            "play_count": played.get("play_count") if played else None,
        }
    except Exception as e:
        return {
            "status": "error",
            "band": final_band,
            "album_title": final_album,
            "playlist_url": final_url,
            "error": str(e),
        }


def add_album_to_history(
    band: str,
    album_title: str,
    mood_tags: list[str] | None = None,
    tracks_preview: list[str] | None = None,
    playlist_url: str = "",
) -> dict:
    """새 밴드 앨범을 청취 기록에 추가하거나, 이미 있으면 정보를 갱신합니다.
    재생 횟수는 실제로 재생할 때만 올라가므로, 새 앨범은 0회로 시작하고 기존 앨범은 횟수를 유지합니다.
    playlist_url이 없으면 YouTube Music에서 공식 앨범 재생목록을 자동으로 찾아 저장하고,
    그래도 못 찾으면 유튜브 검색 결과 주소를 대신 저장합니다.
    결과의 playlist_url_valid가 true이면 album.playlist_url이 바로 재생되는 앨범 재생목록입니다.
    """
    clean_band = (band or "").strip()
    clean_album = (album_title or "").strip()
    raw_url = (playlist_url or "").strip()

    if not clean_band or not clean_album:
        return {
            "status": "error",
            "message": "밴드명(band)과 앨범명(album_title)은 필수입니다.",
        }

    normalized_url = _normalize_youtube_playlist_url(raw_url)
    fallback_url = _build_youtube_search_url(clean_band, clean_album)

    url_warning = ""
    if raw_url and not normalized_url:
        url_warning = "입력한 링크는 재생목록 링크(list=)가 아니어서 사용하지 않았습니다."

    normalized_tags = [
        str(t).strip()
        for t in (mood_tags or [])
        if str(t).strip()
    ] or ["기분전환"]

    normalized_tracks = [
        str(tr).strip()
        for tr in (tracks_preview or [])
        if str(tr).strip()
    ]

    # 손상된 파일을 빈 목록으로 보고 저장하면 기존 기록이 지워지므로, 이 경우 저장을 중단합니다.
    try:
        history = _load_history_strict()
    except HistoryCorruptedError as e:
        return {
            "status": "error",
            "message": f"기록 파일이 손상되어 저장을 중단했습니다: {e}",
        }

    existing_idx = next(
        (
            i
            for i, row in enumerate(history)
            if row.get("band", "").strip().lower() == clean_band.lower()
            and row.get("album_title", "").strip().lower() == clean_album.lower()
        ),
        None,
    )

    existing_url = history[existing_idx].get("playlist_url", "") if existing_idx is not None else ""
    existing_has_playlist = bool(_normalize_youtube_playlist_url(existing_url))

    # 사용자가 준 재생목록 > YouTube Music 공식 앨범 > 기존 재생목록 > 검색 결과 주소 순으로 사용
    playlist_source = "user" if normalized_url else ""
    ytmusic_match = None
    if not normalized_url and not existing_has_playlist:
        ytmusic_match = _find_album_playlist_ytmusic(clean_band, clean_album)
        if ytmusic_match:
            normalized_url = ytmusic_match["playlist_url"]
            playlist_source = "ytmusic"

    if normalized_url:
        final_url = normalized_url
    elif existing_has_playlist:
        final_url = existing_url
        playlist_source = "existing"
    else:
        final_url = fallback_url
        playlist_source = "search_fallback"

    if existing_idx is not None:
        target = history[existing_idx]
        merged_tags = list(dict.fromkeys(target.get("mood_tags", []) + normalized_tags))
        merged_tracks = normalized_tracks or target.get("tracks_preview", [])

        updated_record = {
            **target,
            "band": clean_band,
            "album_title": clean_album,
            "play_count": _safe_int(target.get("play_count", 0)),
            "mood_tags": merged_tags,
            "tracks_preview": merged_tracks,
            "playlist_url": final_url,
        }
        history[existing_idx] = _normalize_album_record(updated_record)
        action = "updated"
        saved_item = history[existing_idx]
    else:
        next_id = max([_safe_int(r.get("id")) for r in history] + [0]) + 1
        new_record = _normalize_album_record(
            {
                "id": next_id,
                "band": clean_band,
                "album_title": clean_album,
                "play_count": 0,
                "mood_tags": normalized_tags,
                "tracks_preview": normalized_tracks,
                "playlist_url": final_url,
            }
        )
        history.append(new_record)
        action = "added"
        saved_item = history[-1]

    _save_history(history)

    return {
        "status": "success",
        "action": action,
        "playlist_url_valid": playlist_source != "search_fallback",
        "playlist_source": playlist_source,
        "fallback_search_url_used": playlist_source == "search_fallback",
        "ytmusic_match": ytmusic_match,
        "warning": url_warning,
        "total_albums": len(history),
        "album": saved_item,
    }


def _find_albums(history: list[dict], band: str, album_title: str) -> list[int]:
    """청취 기록에서 밴드명·앨범명에 맞는 항목의 위치 목록을 돌려줍니다.
    앨범명이 정확히 같은 항목이 있으면 그것만, 없으면 앨범명 일부가 겹치는 항목을 돌려줍니다.
    """
    band_key = _compact(band)
    album_key = _compact(album_title)

    def band_ok(row: dict) -> bool:
        if not band_key:
            return True
        row_band = _compact(row.get("band", ""))
        return band_key in row_band or row_band in band_key

    if not album_key:
        return [i for i, row in enumerate(history) if band_key and band_ok(row)]

    exact = [
        i for i, row in enumerate(history)
        if band_ok(row) and _compact(row.get("album_title", "")) == album_key
    ]
    if exact:
        return exact

    return [
        i for i, row in enumerate(history)
        if band_ok(row)
        and (album_key in _compact(row.get("album_title", "")) or _compact(row.get("album_title", "")) in album_key)
        and _compact(row.get("album_title", ""))
    ]


def record_album_play(
    playlist_url: str = "",
    band: str = "",
    album_title: str = "",
    album_id=None,
) -> dict | None:
    """재생한 앨범의 재생 횟수를 1 올리고 갱신된 앨범을 돌려줍니다.
    album_id, 재생목록 주소, 밴드명·앨범명 순으로 앨범을 찾으며,
    한 개로 특정하지 못하면(기록에 없는 앨범 등) 아무것도 바꾸지 않고 None을 돌려줍니다.
    """
    try:
        history = _load_history_strict()
    except HistoryCorruptedError:
        return None

    idx = None
    if album_id is not None:
        same_id = [i for i, a in enumerate(history) if a.get("id") == album_id]
        if len(same_id) == 1:
            idx = same_id[0]

    raw_url = (playlist_url or "").strip()
    if idx is None and raw_url:
        target_pl = _normalize_youtube_playlist_url(raw_url)
        same_url = [
            i for i, a in enumerate(history)
            if a.get("playlist_url", "").strip() == raw_url
            or (target_pl and _normalize_youtube_playlist_url(a.get("playlist_url", "")) == target_pl)
        ]
        if len(same_url) == 1:
            idx = same_url[0]

    if idx is None and (album_title or "").strip():
        found = _find_albums(history, band, album_title)
        if len(found) == 1:
            idx = found[0]

    if idx is None:
        return None

    history[idx] = _normalize_album_record(
        {**history[idx], "play_count": _safe_int(history[idx].get("play_count")) + 1}
    )
    _save_history(history)
    return history[idx]


def update_album_playlist_url(band: str = "", album_title: str = "", playlist_url: str = "") -> dict:
    """청취 기록에 이미 있는 앨범의 재생목록 링크를 사용자가 준 링크로 바꿉니다.
    앨범명은 일부만 써도 되고(예: "RUSH!"), 밴드명은 악센트 없이 써도 됩니다(예: "Maneskin").
    맞는 앨범이 여러 개면 바꾸지 않고 candidates로 후보를 돌려줍니다.
    """
    new_url = _normalize_youtube_playlist_url(playlist_url)
    if not new_url:
        return {
            "status": "error",
            "message": "재생목록 링크가 아닙니다. 'list='가 들어 있는 유튜브 재생목록 링크를 입력해 주세요.",
        }

    if not (band or "").strip() and not (album_title or "").strip():
        return {
            "status": "error",
            "message": "링크를 바꿀 앨범의 밴드명 또는 앨범명이 필요합니다.",
        }

    try:
        history = _load_history_strict()
    except HistoryCorruptedError as e:
        return {
            "status": "error",
            "message": f"기록 파일이 손상되어 저장을 중단했습니다: {e}",
        }

    matches = _find_albums(history, band, album_title)
    if not matches:
        return {
            "status": "error",
            "message": "기록에서 해당 앨범을 찾지 못했습니다.",
            "available_albums": [f"{a['band']} - {a['album_title']}" for a in history],
        }
    if len(matches) > 1:
        return {
            "status": "error",
            "message": "해당하는 앨범이 여러 개입니다. 어느 앨범인지 더 정확히 알려 주세요.",
            "candidates": [f"{history[i]['band']} - {history[i]['album_title']}" for i in matches],
        }

    idx = matches[0]
    previous_url = history[idx].get("playlist_url", "")
    history[idx] = _normalize_album_record({**history[idx], "playlist_url": new_url})
    _save_history(history)

    return {
        "status": "success",
        "album": history[idx],
        "previous_url": previous_url,
        "playlist_url": new_url,
    }


def resolve_album_playlist_from_search(
    band: str = "",
    album_title: str = "",
    search_url: str = "",
    update_history: bool = True,
) -> dict:
    """밴드 앨범의 재생목록(playlist?list=...) 주소를 찾습니다.
    먼저 YouTube Music에서 공식 앨범 재생목록을 찾고, 없으면 유튜브 검색 결과 페이지에 접속해 찾습니다.
    찾은 주소는 update_history가 True이면 청취 기록에도 저장합니다.
    """
    clean_band = (band or "").strip()
    clean_album = (album_title or "").strip()
    target_search_url = (search_url or "").strip()

    if not target_search_url:
        history = get_listening_history()
        matched = None
        if clean_album:
            # 앨범명이 있으면 앨범명으로만 찾아서, 같은 밴드의 다른 앨범 주소가 섞이지 않게 합니다.
            matched = next(
                (
                    a for a in history
                    if clean_album.lower() in a.get("album_title", "").lower()
                    and (not clean_band or clean_band.lower() in a.get("band", "").lower())
                ),
                None,
            )
        elif clean_band:
            matched = next(
                (a for a in history if clean_band.lower() in a.get("band", "").lower()),
                None,
            )

        if matched and matched.get("playlist_url"):
            target_search_url = matched["playlist_url"]
            clean_band = clean_band or matched.get("band", "")
            clean_album = clean_album or matched.get("album_title", "")
        elif clean_band and clean_album:
            target_search_url = _build_youtube_search_url(clean_band, clean_album)
        else:
            return {
                "status": "error",
                "message": "검색할 search_url 또는 band/album_title 정보가 필요합니다.",
            }

    if not is_safe_youtube_url(target_search_url):
        return {
            "status": "error",
            "search_url": target_search_url,
            "resolved_playlist_url": "",
            "message": "유튜브 https 주소만 탐색할 수 있습니다.",
        }

    # 이미 재생목록 주소라면 페이지에 접속하지 않고 바로 돌려줍니다.
    direct_pl = _normalize_youtube_playlist_url(target_search_url)
    if direct_pl:
        if update_history and clean_band and clean_album:
            add_album_to_history(
                band=clean_band,
                album_title=clean_album,
                playlist_url=direct_pl,
            )
        return {
            "status": "success",
            "search_url": target_search_url,
            "resolved_playlist_url": direct_pl,
            "source": "direct",
            "candidates": [{"title": f"{clean_band} - {clean_album}", "playlist_url": direct_pl, "score": 10}],
        }

    # 1순위: YouTube Music에서 공식 앨범 재생목록 찾기 (빠르고 정확함)
    if clean_band and clean_album:
        ytmusic_match = _find_album_playlist_ytmusic(clean_band, clean_album)
        if ytmusic_match:
            if update_history:
                add_album_to_history(
                    band=clean_band,
                    album_title=clean_album,
                    playlist_url=ytmusic_match["playlist_url"],
                )
            return {
                "status": "success",
                "search_url": target_search_url,
                "resolved_playlist_url": ytmusic_match["playlist_url"],
                "source": "ytmusic",
                "candidates": [{**ytmusic_match, "score": 10}],
            }

    # 2순위: Playwright로 유튜브 검색 페이지에서 재생목록 링크 찾기
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {
            "status": "playwright_not_installed",
            "search_url": target_search_url,
            "resolved_playlist_url": "",
            "source": "",
            "message": "YouTube Music에서 앨범을 찾지 못했고, Playwright가 설치되어 있지 않아 검색 페이지 탐색도 건너뛰었습니다. (pip install playwright && playwright install chromium)",
        }

    found_candidates: list[dict] = []
    keywords = [k.lower() for k in [clean_band, clean_album] if k]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(locale="ko-KR")
            page.goto(target_search_url, wait_until="domcontentloaded", timeout=20000)
            # 검색 결과가 JavaScript로 그려질 시간을 잠시 기다립니다.
            page.wait_for_timeout(2000)

            # 링크 텍스트는 "동영상 11개"처럼 짧은 경우가 많아서, 링크가 속한 카드 전체의 텍스트(제목·채널명)도 함께 가져옵니다.
            links = page.evaluate(_COLLECT_PLAYLIST_LINKS_JS)
            for link in links:
                href = link.get("href") or ""
                card_text = link.get("cardText") or ""
                text = (card_text or link.get("text") or "").strip()

                pl_url = _extract_playlist_url(href, target_search_url)
                if not pl_url:
                    continue

                # 카드 텍스트와 주소에 밴드명·앨범명이 많이 들어 있을수록 높은 점수
                haystack = f"{text} {href}".lower()
                score = sum(1 for kw in keywords if kw in haystack)
                if "album" in haystack or "playlist" in haystack:
                    score += 1
                # OLAK5uy_로 시작하는 ID는 유튜브가 자동으로 만든 공식 앨범 재생목록입니다.
                if "list=olak5uy_" in pl_url.lower():
                    score += 2

                if not any(c["playlist_url"] == pl_url for c in found_candidates):
                    card_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                    # 카드 첫 줄은 "동영상 11개" 같은 개수 표시라서, 둘째 줄(재생목록 제목)을 이름으로 씁니다.
                    title = card_lines[1] if len(card_lines) > 1 else (card_lines[0] if card_lines else "")
                    found_candidates.append({
                        "title": title[:80] or "앨범 재생목록",
                        "playlist_url": pl_url,
                        "score": score,
                    })

            browser.close()
    except Exception as e:
        return {
            "status": "error",
            "search_url": target_search_url,
            "resolved_playlist_url": "",
            "message": f"검색 페이지 접속 및 링크 탐색 중 오류: {e}",
        }

    found_candidates.sort(key=lambda x: x["score"], reverse=True)
    best_url = found_candidates[0]["playlist_url"] if found_candidates else ""

    if best_url and update_history and clean_band and clean_album:
        add_album_to_history(
            band=clean_band,
            album_title=clean_album,
            playlist_url=best_url,
        )

    return {
        "status": "success" if best_url else "not_found",
        "search_url": target_search_url,
        "resolved_playlist_url": best_url,
        "source": "playwright" if best_url else "",
        "candidates": found_candidates[:5],
    }
