import json
import re
import urllib.parse
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

BASE_DIR = Path(__file__).resolve().parent
HISTORY_FILE = BASE_DIR / "listening_history.json"


def _normalize_album_record(item: dict) -> dict:
    """다양한 키 이름을 가진 앨범 레코드를 일관된 형태로 정규화합니다."""
    return {
        "id": item.get("id"),
        "band": item.get("band") or item.get("artist") or "아티스트 미상",
        "album_title": item.get("album_title") or item.get("title") or "앨범명 미상",
        "play_count": int(item.get("play_count", 0) or 0),
        "mood_tags": list(item.get("mood_tags") or []),
        "tracks_preview": list(item.get("tracks_preview") or []),
        "playlist_url": item.get("playlist_url") or item.get("url") or "",
    }


def _normalize_youtube_playlist_url(raw_url: str) -> str:
    """유효한 유튜브 재생목록(playlist?list=...) URL인지 검증하고 정규화합니다.
    유효한 재생목록 URL이 아니면 빈 문자열("")을 반환합니다.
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
    """재생목록 URL이 없을 때 유튜브 검색 결과 페이지 링크를 자동 생성합니다."""
    query = f"{band} {album_title} playlist".strip()
    return f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"


def _extract_playlist_url(href: str, base_url: str) -> str:
    """링크에서 playlist?list=... 형태를 추출해 정규화합니다."""
    if not href:
        return ""
    full_url = urljoin(base_url, href)
    return _normalize_youtube_playlist_url(full_url)


def get_listening_history() -> list[dict]:
    """사용자가 평소 자주 듣는 밴드 앨범 플레이리스트 이력을 조회합니다."""
    if not HISTORY_FILE.exists():
        return []
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        raw_data = json.load(f)
    if not isinstance(raw_data, list):
        return []
    return [_normalize_album_record(row) for row in raw_data if isinstance(row, dict)]


def select_album_by_mood(moods: list[str], band_name: str = "", limit: int = 3) -> dict:
    """요청된 분위기 태그(moods), 밴드명(band_name), 재생 횟수(play_count)를 기준으로 밴드 앨범을 선별합니다."""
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

    scored_albums.sort(
        key=lambda x: (x["band_match"], x["match_count"], x.get("play_count", 0)),
        reverse=True,
    )

    safe_limit = max(1, min(int(limit or 3), len(scored_albums))) if scored_albums else 0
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
    """선별된 밴드 앨범의 기존 유튜브 재생목록 또는 검색 URL을 브라우저에서 엽니다.
    URL이나 앨범 정보가 일부 비어 있으면 listening_history.json에서 보완합니다.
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

    final_band = (band or "").strip() or (matched_album.get("band") if matched_album else "밴드")
    final_album = (album_title or "").strip() or (matched_album.get("album_title") if matched_album else "앨범")
    final_url = target_url or (matched_album.get("playlist_url", "") if matched_album else "")

    if not final_url:
        return {
            "status": "error",
            "band": final_band,
            "album_title": final_album,
            "message": "재생목록 URL이 비어 있어 브라우저를 열 수 없습니다.",
        }

    try:
        opened = webbrowser.open(final_url)
        return {
            "status": "opened" if opened else "requested",
            "band": final_band,
            "album_title": final_album,
            "playlist_url": final_url,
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
    play_count: int = 1,
) -> dict:
    """새 밴드 앨범을 listening_history.json에 추가(또는 기존 항목 갱신)하고 저장합니다.
    유효한 playlist?list=... URL이 없으면 유튜브 검색 결과 URL을 자동 생성해 넣습니다.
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
    used_fallback = not bool(normalized_url)
    resolved_url = normalized_url or fallback_url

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

    history = get_listening_history()
    existing_idx = next(
        (
            i
            for i, row in enumerate(history)
            if row.get("band", "").strip().lower() == clean_band.lower()
            and row.get("album_title", "").strip().lower() == clean_album.lower()
        ),
        None,
    )

    if existing_idx is not None:
        target = history[existing_idx]
        merged_tags = list(dict.fromkeys(target.get("mood_tags", []) + normalized_tags))
        merged_tracks = normalized_tracks or target.get("tracks_preview", [])

        if normalized_url:
            final_url = normalized_url
        elif target.get("playlist_url"):
            final_url = target.get("playlist_url")
        else:
            final_url = fallback_url

        updated_record = {
            **target,
            "band": clean_band,
            "album_title": clean_album,
            "play_count": max(int(target.get("play_count", 0) or 0), int(play_count or 1)),
            "mood_tags": merged_tags,
            "tracks_preview": merged_tracks,
            "playlist_url": final_url,
        }
        history[existing_idx] = _normalize_album_record(updated_record)
        action = "updated"
        saved_item = history[existing_idx]
    else:
        next_id = max([int(r.get("id") or 0) for r in history] + [0]) + 1
        new_record = _normalize_album_record(
            {
                "id": next_id,
                "band": clean_band,
                "album_title": clean_album,
                "play_count": int(play_count or 1),
                "mood_tags": normalized_tags,
                "tracks_preview": normalized_tracks,
                "playlist_url": resolved_url,
            }
        )
        history.append(new_record)
        action = "added"
        saved_item = history[-1]

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    return {
        "status": "success",
        "action": action,
        "playlist_url_valid": bool(normalized_url),
        "fallback_search_url_used": used_fallback and not bool(normalized_url),
        "total_albums": len(history),
        "album": saved_item,
    }


def resolve_album_playlist_from_search(
    band: str = "",
    album_title: str = "",
    search_url: str = "",
    update_history: bool = True,
) -> dict:
    """검색 결과 URL 페이지에 접속해 페이지 내 앨범/재생목록(playlist?list=...) 링크를 찾습니다.
    찾은 재생목록 URL이 있으면 listening_history.json에도 반영합니다.
    """
    clean_band = (band or "").strip()
    clean_album = (album_title or "").strip()
    target_search_url = (search_url or "").strip()

    if not target_search_url:
        history = get_listening_history()
        matched = next(
            (
                a for a in history
                if (clean_album and clean_album.lower() in a.get("album_title", "").lower())
                or (clean_band and clean_band.lower() in a.get("band", "").lower())
            ),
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

    # 이미 playlist?list=... URL인 경우 바로 반환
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
            "candidates": [{"title": f"{clean_band} - {clean_album}", "playlist_url": direct_pl, "score": 10}],
        }

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {
            "status": "playwright_not_installed",
            "search_url": target_search_url,
            "resolved_playlist_url": "",
            "message": "Playwright가 설치되어 있지 않습니다. (pip install playwright && playwright install chromium)",
        }

    found_candidates: list[dict] = []
    keywords = [k.lower() for k in [clean_band, clean_album] if k]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(target_search_url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(2000)

            anchors = page.locator("a[href]").all()
            for loc in anchors:
                try:
                    href = loc.get_attribute("href") or ""
                    text = (loc.inner_text() or "").strip()
                except Exception:
                    continue

                pl_url = _extract_playlist_url(href, target_search_url)
                if not pl_url:
                    continue

                haystack = f"{text} {href}".lower()
                score = sum(1 for kw in keywords if kw in haystack)
                if "album" in haystack or "playlist" in haystack:
                    score += 1

                if not any(c["playlist_url"] == pl_url for c in found_candidates):
                    found_candidates.append({
                        "title": text[:80] or "앨범 재생목록",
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
        "candidates": found_candidates[:5],
    }