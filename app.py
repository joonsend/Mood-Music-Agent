import inspect
import os
import time
import webbrowser
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types

from tools import (
    get_listening_history,
    select_album_by_mood,
    open_album_playlist_in_browser,
    add_album_to_history,
    resolve_album_playlist_from_search,
    update_album_playlist_url,
    record_album_play,
    is_safe_youtube_url,
    _compact as compact_text,
)

# 환경 변수에서 Gemini API 키를 읽어옵니다.
load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY")

st.set_page_config(
    page_title="기분 맞춤 밴드 앨범 플레이리스트 Agent",
    page_icon="🎸",
    layout="wide",
    # 검색 대상 버튼 5개(약 360px)가 한 줄에 들어가도록 사이드바 폭을 넉넉히 잡습니다.
    initial_sidebar_state=420,
)

st.title("기분 맞춤 밴드 앨범 플레이리스트")
st.caption(
    "자주 듣는 밴드 앨범 이력을 바탕으로 현재 기분에 맞는 앨범 재생목록을 선별하고 엽니다."
)

if not API_KEY:
    st.error("`.env` 파일에 `GEMINI_API_KEY`가 설정되어 있지 않습니다. 키를 입력한 뒤 다시 실행해 주세요.")
    st.stop()

client = genai.Client(api_key=API_KEY)

SYSTEM_INSTRUCTION = """
당신은 사용자의 현재 기분과 상황, 평소 자주 듣는 밴드 앨범 이력을 바탕으로 가장 잘 어울리는 밴드 앨범 재생목록을 선별·추가·탐색·오픈해 주는 AI Agent입니다.

행동 원칙:
1. 기분/상황에 맞는 앨범 추천·재생 요청 시:
   - `get_listening_history` 또는 `select_album_by_mood`를 호출해 기분과 청취 횟수에 맞는 밴드 앨범 후보를 선별하세요.
   - 조건에 맞는 앨범이 적다고 판단되면 분위기 키워드를 넓히거나 후보 수를 조정해 다시 선별하세요.
   - 가장 잘 어울리는 대표 앨범 **딱 1개**를 골라 `open_album_playlist_in_browser`를 1회 호출해 재생목록을 여세요. (한 턴에 여러 번 호출하지 마세요.)
2. 새 밴드 앨범 추가 및 검색 페이지 링크 접속 요청 시:
   - `add_album_to_history`를 호출해 `band`, `album_title`, `mood_tags`, `tracks_preview`, `playlist_url`을 저장하세요. 재생목록 링크를 모르면 `playlist_url`은 비워 두세요. 도구가 YouTube Music에서 공식 앨범 재생목록을 자동으로 찾습니다.
   - 결과의 `playlist_url_valid`가 true이면 `album.playlist_url`이 바로 재생되는 앨범 재생목록이므로, 그 URL을 `open_album_playlist_in_browser`로 1회 여세요.
   - `playlist_url_valid`가 false일 때만 `resolve_album_playlist_from_search`로 재생목록 링크를 찾은 뒤, 찾은 URL(또는 검색 URL)을 `open_album_playlist_in_browser`로 1회 여세요.
   - 답변에서 브라우저를 열었다고 말하기 전에 `open_album_playlist_in_browser` 결과의 status를 확인하세요. `opened`나 `requested`가 아니면 열지 못한 이유를 알려 주세요.
   - `add_album_to_history` 결과에 `warning`이 있으면 사용자에게 그대로 알려 주세요.
3. 이미 있는 앨범의 재생목록 링크를 바꿔 달라는 요청 시:
   - `update_album_playlist_url`을 호출하세요. `add_album_to_history`로 다시 추가하지 마세요.
   - 결과가 error이면 message를 알려 주고, `candidates`가 있으면 어느 앨범인지 사용자에게 물어보세요.
   - 성공하면 이전 링크(`previous_url`)와 새 링크(`playlist_url`)를 알려 주세요. 사용자가 재생도 요청했을 때만 `open_album_playlist_in_browser`로 여세요.
4. 최종 답변에는 어떤 기분/상황으로 판단했는지, 왜 이 밴드 앨범을 골랐는지, 그리고 추천·추가·탐색 결과와 대표 수록곡을 친절하게 정리해 주세요.
"""

AGENT_TOOLS = [
    get_listening_history,
    select_album_by_mood,
    open_album_playlist_in_browser,
    add_album_to_history,
    resolve_album_playlist_from_search,
    update_album_playlist_url,
]

# 모델이 다른 이름으로 보낸 인자를 도구 함수의 실제 인자 이름으로 바꾸는 표
_ARG_ALIASES = {"artist": "band", "title": "album_title", "url": "playlist_url"}

# 재생목록 주소를 어디서 얻었는지 로그에 보여 줄 이름
_PLAYLIST_SOURCE_LABELS = {
    "user": "사용자 입력",
    "ytmusic": "YouTube Music 공식 앨범",
    "existing": "기존 기록",
    "search_fallback": "검색 결과 페이지",
    "playwright": "검색 페이지 탐색",
    "direct": "재생목록 주소",
}


def _call_tool(fn, args: dict):
    """인자 별칭을 표준 이름으로 바꾸고, 함수가 받지 않는 인자는 버린 뒤 호출합니다."""
    args = dict(args)
    for alias, canonical in _ARG_ALIASES.items():
        if alias in args and canonical not in args:
            args[canonical] = args.pop(alias)
    params = inspect.signature(fn).parameters
    return fn(**{k: v for k, v in args.items() if k in params})


def _normalize_album_item(item) -> dict:
    """딕셔너리나 문자열로 들어온 앨범 데이터를 화면 표시용 형태로 맞춥니다."""
    if isinstance(item, dict):
        return {
            "band": item.get("band") or item.get("artist") or "아티스트 미상",
            "album_title": item.get("album_title") or item.get("title") or "앨범명 미상",
            "play_count": item.get("play_count"),
            "mood_tags": item.get("mood_tags", []),
            "tracks_preview": item.get("tracks_preview", []),
            "playlist_url": item.get("playlist_url") or item.get("url") or "",
            "match_count": item.get("match_count"),
        }
    return {
        "band": "밴드 앨범",
        "album_title": str(item),
        "play_count": None,
        "mood_tags": [],
        "tracks_preview": [],
        "playlist_url": "",
        "match_count": None,
    }


SORT_OPTIONS = ["많이 들은 순", "최근 추가 순", "밴드 이름순"]

# 검색 대상 버튼 이름과, 그 대상일 때 검색창에 보여 줄 안내 문구
SEARCH_FIELDS = {
    "전체": "밴드·앨범·곡·태그 검색",
    "밴드명": "밴드명 검색",
    "앨범 제목": "앨범 제목 검색",
    "곡 제목": "곡 제목 검색",
    "태그": "분위기 태그 검색",
}


def _search_words(query: str) -> list[str]:
    """검색어를 단어별로 나누고 비교용 형태(악센트·대소문자·문장부호 무시)로 바꿉니다."""
    return [w for w in (compact_text(w) for w in (query or "").split()) if w]


def _field_texts(album: dict, field: str) -> list[str]:
    """검색 대상에 해당하는 앨범의 텍스트 목록을 돌려줍니다."""
    band = [album.get("band", "")]
    title = [album.get("album_title", "")]
    tracks = list(album.get("tracks_preview") or [])
    tags = list(album.get("mood_tags") or [])
    if field == "밴드명":
        return band
    if field == "앨범 제목":
        return title
    if field == "곡 제목":
        return tracks
    if field == "태그":
        return tags
    return band + title + tracks + tags


def _album_matches_query(album: dict, query: str, field: str = "전체") -> bool:
    """검색어의 모든 단어가 선택한 검색 대상 안에 들어 있으면 True입니다.
    대소문자, 띄어쓰기, 악센트는 무시합니다.
    """
    words = _search_words(query)
    if not words:
        return True
    haystack = compact_text(" ".join(_field_texts(album, field)))
    return all(w in haystack for w in words)


def _matched_tracks(album: dict, query: str) -> list[str]:
    """검색어와 일치하는 수록곡을 돌려줍니다. 모든 단어가 든 곡이 없으면 한 단어라도 든 곡을 돌려줍니다."""
    words = _search_words(query)
    if not words:
        return []
    tracks = list(album.get("tracks_preview") or [])
    full = [t for t in tracks if all(w in compact_text(t) for w in words)]
    return full or [t for t in tracks if any(w in compact_text(t) for w in words)]


def _sort_albums(entries: list[tuple[int, dict]], sort_option: str) -> list[tuple[int, dict]]:
    """(원래 위치, 앨범) 목록을 선택한 기준으로 정렬합니다."""
    if sort_option == "최근 추가 순":
        return sorted(entries, key=lambda e: e[0], reverse=True)
    if sort_option == "밴드 이름순":
        return sorted(entries, key=lambda e: (compact_text(e[1]["band"]), compact_text(e[1]["album_title"])))
    return sorted(entries, key=lambda e: (-(e[1].get("play_count") or 0), e[0]))


def _group_by_band(entries: list[tuple[int, dict]]) -> list[tuple[str, list[tuple[int, dict]]]]:
    """정렬 순서를 유지하면서 같은 밴드의 앨범끼리 묶습니다."""
    groups: dict[str, tuple[str, list]] = {}
    for entry in entries:
        band = entry[1]["band"]
        key = compact_text(band) or band
        if key not in groups:
            groups[key] = (band, [])
        groups[key][1].append(entry)
    return list(groups.values())


def _render_album_button(position: int, raw_album: dict, auto_open: bool, matched_tracks: list[str] | None = None) -> None:
    """앨범 한 개의 재생 버튼과 태그를 그립니다. 누르면 재생목록을 열고 재생 횟수를 올립니다.
    matched_tracks가 있으면 검색어와 일치한 수록곡을 함께 보여 줍니다.
    """
    album = _normalize_album_item(raw_album)
    # 정렬·필터가 바뀌어도 버튼이 다른 앨범과 섞이지 않도록 id와 파일 속 위치로 key를 만듭니다.
    button_key = f"sidebar_album_btn_{raw_album.get('id')}_{position}"
    label = f"▶ {album['album_title']} · {album['play_count'] or 0}회"

    if st.button(label, key=button_key, use_container_width=True):
        url = album.get("playlist_url", "").strip()
        url_ok = bool(url) and "여기에_재생목록_ID_입력" not in url and is_safe_youtube_url(url)
        if auto_open and url_ok:
            webbrowser.open(url)
            # 재생 횟수를 올린 뒤 화면을 새로 그려서 버튼의 횟수 표시를 바로 갱신합니다.
            record_album_play(playlist_url=url, album_id=raw_album.get("id"))
            st.session_state["pending_toast"] = f"'{album['album_title']}' 재생목록을 열었습니다."
            st.rerun()
        elif not url_ok:
            st.toast(f"'{album['album_title']}' 선택됨 (유효한 재생목록 URL을 확인해 주세요.)")
        else:
            st.toast(f"'{album['album_title']}' 선택됨 (브라우저 자동 열기 OFF)")

    if matched_tracks:
        st.caption(f"🎵 일치한 곡: {', '.join(matched_tracks)}")
    if album["mood_tags"]:
        st.caption(f"`{', '.join(album['mood_tags'])}`")


# 첫 실행 시 대화 기록을 인사말로 시작합니다.
if "messages" not in st.session_state:
    st.session_state["messages"] = [
        {
            "role": "assistant",
            "content": "안녕하세요! 오늘 기분이나 지금 상황을 알려주시면, 평소 자주 듣는 밴드 앨범 중에서 딱 맞는 재생목록을 골라 틀어드릴게요. 새 밴드 앨범 추가도 말씀해 주세요!",
            "tool_logs": [],
        }
    ]

# 사이드바: 모델 선택, 브라우저 자동 열기 설정, 청취 기록 목록
with st.sidebar:
    st.header("설정 및 앨범 기록")
    model_name = st.selectbox(
        "Gemini 모델 선택",
        options=[
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
        ],
        index=0,
    )
    auto_play_default = st.checkbox(
        "대표 앨범 브라우저 자동 열기 허용",
        value=True,
        help="Agent가 open_album_playlist_in_browser를 호출할 때 실제로 브라우저 탭을 열지 여부입니다.",
    )

    # 사이드바 버튼으로 재생한 뒤 화면을 새로 그리면 직전 알림이 사라지므로, 저장해 둔 알림을 여기서 보여 줍니다.
    pending_toast = st.session_state.pop("pending_toast", None)
    if pending_toast:
        st.toast(pending_toast)

    st.divider()
    st.subheader("내 밴드 앨범 기록 (클릭하여 열기)")
    history_data = get_listening_history()
    if history_data:
        # 버튼을 다시 눌러 선택을 해제하면 None이 되므로 "전체"로 봅니다.
        search_field = st.segmented_control(
            "검색 대상",
            list(SEARCH_FIELDS),
            default="전체",
            label_visibility="collapsed",
            key="sidebar_search_field",
        ) or "전체"
        search_query = st.text_input(
            "앨범 검색",
            placeholder=f"🔍 {SEARCH_FIELDS[search_field]}",
            label_visibility="collapsed",
            key="sidebar_search",
        )
        all_tags = sorted({t for a in history_data for t in a.get("mood_tags", [])})
        selected_tags = st.multiselect(
            "분위기 태그",
            all_tags,
            placeholder="분위기 태그로 거르기 (여러 개 선택)",
            label_visibility="collapsed",
            key="sidebar_tags",
        )
        sort_option = st.radio("정렬", SORT_OPTIONS, horizontal=True, key="sidebar_sort")

        # 태그는 고른 것 중 하나라도 있으면 표시합니다.
        filtered = [
            (pos, a) for pos, a in enumerate(history_data)
            if _album_matches_query(a, search_query, search_field)
            and (not selected_tags or set(selected_tags) & set(a.get("mood_tags", [])))
        ]
        filtered = _sort_albums(filtered, sort_option)
        st.caption(f"{len(history_data)}개 중 {len(filtered)}개 표시")

        if filtered:
            groups = _group_by_band(filtered)
            # 검색·필터 중이거나 밴드가 하나뿐이면 결과가 바로 보이도록 모두 펼칩니다.
            expand_all = bool(search_query.strip() or selected_tags) or len(groups) == 1
            with st.container(height=480):
                for band, entries in groups:
                    with st.expander(f"{band} ({len(entries)})", expanded=expand_all):
                        for pos, raw_album in entries:
                            tracks_hit = (
                                _matched_tracks(raw_album, search_query)
                                if search_field in ("전체", "곡 제목")
                                else []
                            )
                            _render_album_button(pos, raw_album, auto_play_default, tracks_hit)
        else:
            st.info("조건에 맞는 앨범이 없습니다.")
    else:
        st.warning("청취 기록이 비어 있습니다.")

# 클릭하면 바로 요청으로 보내지는 예시 문장
st.markdown("**빠른 입력 예시 (클릭 시 입력창에 반영):**")
ex_cols = st.columns(3)
sample_prompts = [
    "오늘 비도 오고 과제하느라 지치는데 잔잔한 밴드 앨범 골라줘",
    "시험 끝나서 텐션 올리고 싶어! 신나는 밴드 앨범 틀어줘",
    "Muse의 Will of the People 앨범 신나는, 에너지 태그로 추가하고 검색 페이지에서 재생목록 링크 찾아서 열어줘",
]
selected_sample = None
for idx, prompt_text in enumerate(sample_prompts):
    if ex_cols[idx].button(f"예시 {idx + 1}", use_container_width=True):
        selected_sample = prompt_text

# 지금까지의 대화와 도구 호출 로그를 다시 그립니다.
for msg in st.session_state["messages"]:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("tool_logs"):
            with st.expander("Agent 도구 호출 과정 보기", expanded=False):
                for log in msg["tool_logs"]:
                    st.code(log, language="text")


def call_gemini_with_retry(contents, config, primary_model: str, tool_logs: list[str]):
    """Gemini를 호출합니다.
    503은 같은 모델로 최대 3번 재시도하고, 429(할당량 초과)나 404(모델 없음)는 다음 모델로 넘어갑니다.
    """
    fallback_candidates = [
        primary_model,
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
    ]
    models_to_try = list(dict.fromkeys(fallback_candidates))

    last_error = None
    for m_name in models_to_try:
        for attempt in range(1, 4):
            try:
                return client.models.generate_content(
                    model=m_name,
                    contents=contents,
                    config=config,
                )
            except Exception as e:
                last_error = e
                err_str = str(e)

                is_quota_exceeded = (
                    "429" in err_str
                    or "RESOURCE_EXHAUSTED" in err_str
                    or "Quota exceeded" in err_str
                )
                is_model_missing = "404" in err_str or "NOT_FOUND" in err_str
                if is_quota_exceeded or is_model_missing:
                    reason = "할당량(429) 초과" if is_quota_exceeded else "모델 없음(404)"
                    tool_logs.append(f"[{m_name}] {reason} -> 다음 모델로 즉시 전환합니다.")
                    break

                is_transient = "503" in err_str or "UNAVAILABLE" in err_str
                if not is_transient:
                    raise

                wait_sec = attempt * 1.5
                tool_logs.append(f"[{m_name}] 일시적 응답 지연(시도 {attempt}/3) -> {wait_sec}초 후 재시도")
                time.sleep(wait_sec)
        else:
            # 3번 모두 503으로 실패한 경우
            tool_logs.append(f"[{m_name}] 응답 실패, 다음 모델로 전환합니다.")

    raise last_error


def run_agent(user_prompt: str, allow_browser_open: bool) -> tuple[str, list[str]]:
    """도구 호출 루프를 돌려 최종 답변과 도구 호출 로그를 돌려줍니다.
    user_prompt는 호출 전에 이미 session_state["messages"]에 들어 있어야 합니다.
    """
    tool_logs: list[str] = []
    browser_opened_in_turn = False

    contents: list[types.Content] = []
    for m in st.session_state["messages"]:
        role = "user" if m["role"] == "user" else "model"
        contents.append(
            types.Content(
                role=role,
                parts=[types.Part.from_text(text=m["content"])],
            )
        )

    # SDK가 도구를 직접 실행하지 않도록 자동 함수 호출을 끕니다.
    # 그래야 아래 루프의 브라우저 열기 설정과 중복 실행 방지가 항상 적용됩니다.
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=AGENT_TOOLS,
        temperature=0.4,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    for step in range(1, 7):
        response = call_gemini_with_retry(
            contents=contents,
            config=config,
            primary_model=model_name,
            tool_logs=tool_logs,
        )

        # 안전 필터 등으로 응답이 비어 있으면 사유를 알려 주고 끝냅니다.
        if (
            not response.candidates
            or not response.candidates[0].content
            or not response.candidates[0].content.parts
        ):
            if response.candidates:
                reason = response.candidates[0].finish_reason
            else:
                reason = getattr(response.prompt_feedback, "block_reason", None)
            tool_logs.append(f"[Step {step}] 빈 응답 수신 (사유: {reason})")
            return f"응답을 생성하지 못했습니다(사유: {reason}). 표현을 바꿔 다시 시도해 주세요.", tool_logs

        candidate = response.candidates[0]
        model_content = candidate.content
        contents.append(model_content)

        function_calls = [
            part.function_call
            for part in model_content.parts
            if getattr(part, "function_call", None) is not None
        ]

        if not function_calls:
            final_text = response.text or "기분에 맞는 밴드 앨범 플레이리스트를 구성했습니다."
            return final_text, tool_logs

        function_response_parts: list[types.Part] = []
        for fc in function_calls:
            fn_name = fc.name
            fn_args = dict(fc.args) if fc.args else {}
            tool_logs.append(f"[Step {step}] 호출: {fn_name}({fn_args})")

            # 도구 하나가 실패해도 턴 전체가 멈추지 않도록, 오류를 모델에게 결과로 돌려줍니다.
            try:
                if fn_name == "get_listening_history":
                    result = get_listening_history()
                    summary = f"{len(result)}개 앨범 조회 완료"

                elif fn_name == "select_album_by_mood":
                    result = _call_tool(select_album_by_mood, fn_args)
                    albums = result.get("recommended_albums") or result.get("playlist") or []
                    normalized_albums = [_normalize_album_item(a) for a in albums]
                    titles = [f"{a['band']} - {a['album_title']}" for a in normalized_albums]
                    summary = f"선별된 앨범: {titles}"

                elif fn_name == "open_album_playlist_in_browser":
                    current_band = fn_args.get("band") or fn_args.get("artist") or "밴드"
                    current_album = fn_args.get("album_title") or fn_args.get("title") or "앨범"
                    current_url = fn_args.get("playlist_url") or fn_args.get("url") or ""

                    if not allow_browser_open:
                        result = {
                            "status": "skipped_by_user",
                            "band": current_band,
                            "album_title": current_album,
                            "playlist_url": current_url,
                            "message": "사용자 설정에 따라 실제 브라우저 탭 열기는 생략했습니다.",
                        }
                        summary = f"브라우저 열기 생략(설정 OFF): {current_album}"
                    elif browser_opened_in_turn:
                        result = {
                            "status": "deduplicated_in_turn",
                            "band": current_band,
                            "album_title": current_album,
                            "playlist_url": current_url,
                            "message": "이번 요청에서 이미 재생목록 창을 1개 열었으므로 중복 실행을 건너뛰었습니다.",
                        }
                        summary = f"중복 브라우저 실행 방지됨: {current_album}"
                    else:
                        result = _call_tool(open_album_playlist_in_browser, fn_args)
                        if result.get("status") in ("opened", "requested"):
                            browser_opened_in_turn = True
                            summary = f"앨범 재생목록 오픈: {current_band} - {current_album}"
                            if result.get("play_count") is not None:
                                summary += f" (재생 횟수 {result['play_count']}회)"
                            else:
                                summary += " (기록에 없는 앨범이라 재생 횟수 미집계)"
                        else:
                            summary = f"재생목록 열기 실패: {result.get('message') or result.get('error', '')}"

                elif fn_name == "add_album_to_history":
                    result = _call_tool(add_album_to_history, fn_args)
                    added_info = result.get("album", {})
                    if result.get("status") == "success":
                        norm_added = _normalize_album_item(added_info)
                        source_label = _PLAYLIST_SOURCE_LABELS.get(
                            result.get("playlist_source", ""), result.get("playlist_source", "")
                        )
                        summary = (
                            f"앨범 {result.get('action')}: "
                            f"{norm_added['band']} - {norm_added['album_title']} "
                            f"(총 {result.get('total_albums')}개, 링크: {source_label}) "
                            f"-> {norm_added['playlist_url']}"
                        )
                        if result.get("warning"):
                            summary += f" [주의] {result['warning']}"
                    else:
                        summary = f"앨범 추가 실패: {result.get('message', '')}"

                elif fn_name == "update_album_playlist_url":
                    result = _call_tool(update_album_playlist_url, fn_args)
                    if result.get("status") == "success":
                        album_info = result.get("album", {})
                        summary = (
                            f"링크 변경: {album_info.get('band')} - {album_info.get('album_title')} "
                            f"| {result.get('previous_url')} -> {result.get('playlist_url')}"
                        )
                    else:
                        summary = f"링크 변경 실패: {result.get('message', '')}"
                        if result.get("candidates"):
                            summary += f" 후보: {result['candidates']}"

                elif fn_name == "resolve_album_playlist_from_search":
                    result = _call_tool(resolve_album_playlist_from_search, fn_args)
                    resolved_url = result.get("resolved_playlist_url") or ""
                    search_url = result.get("search_url") or ""
                    if resolved_url:
                        source_label = _PLAYLIST_SOURCE_LABELS.get(result.get("source", ""), result.get("source", ""))
                        summary = f"재생목록 탐색 완료({source_label}) -> {resolved_url}"
                    elif result.get("status") == "playwright_not_installed":
                        summary = f"Playwright 미설치로 검색 페이지 탐색 생략(검색 URL 유지): {search_url}"
                    elif result.get("status") == "error":
                        summary = f"재생목록 탐색 오류: {result.get('message', '')}"
                    else:
                        summary = f"재생목록 미발견(검색 URL 유지): {search_url}"

                else:
                    result = {"error": f"알 수 없는 도구: {fn_name}"}
                    summary = "알 수 없는 도구"
            except Exception as e:
                result = {"status": "error", "error": f"{type(e).__name__}: {e}"}
                summary = f"도구 실행 오류: {type(e).__name__}: {e}"

            tool_logs.append(f"  └─ 결과: {summary}")
            function_response_parts.append(
                types.Part.from_function_response(
                    name=fn_name,
                    response={"result": result},
                )
            )

        contents.append(
            types.Content(
                role="user",
                parts=function_response_parts,
            )
        )

    return "도구 실행 횟수 한도에 도달했습니다. 요청을 조금 더 단순하게 입력해 주세요.", tool_logs


# 채팅 입력창이나 예시 버튼으로 들어온 요청을 처리합니다.
chat_input = st.chat_input("지금 기분이나 듣고 싶은 밴드 분위기, 새 앨범 추가 등을 입력해 주세요...")
final_prompt = selected_sample or chat_input

if final_prompt:
    st.session_state["messages"].append(
        {"role": "user", "content": final_prompt, "tool_logs": []}
    )
    with st.chat_message("user"):
        st.markdown(final_prompt)

    with st.chat_message("assistant"):
        with st.spinner("..."):
            try:
                answer, logs = run_agent(final_prompt, auto_play_default)
            except Exception as e:
                answer = f"실행 중 오류가 발생했습니다: `{e}`"
                logs = []

        st.markdown(answer)
        if logs:
            with st.expander("Agent 도구 호출 과정 보기", expanded=True):
                for log in logs:
                    st.code(log, language="text")

    st.session_state["messages"].append(
        {"role": "assistant", "content": answer, "tool_logs": logs}
    )
    st.rerun()
