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
)

# 1. 환경 변수 및 Gemini 클라이언트 초기화
load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY")

st.set_page_config(
    page_title="기분 맞춤 밴드 앨범 플레이리스트 Agent",
    page_icon="🎸",
    layout="wide",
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
   - `add_album_to_history`를 호출해 `band`, `album_title`, `mood_tags`, `tracks_preview`, `playlist_url`을 저장하세요.
   - 검색 결과 URL 페이지에서 앨범/재생목록 링크를 찾아 접속해야 하면 `resolve_album_playlist_from_search`로 재생목록 링크를 찾은 뒤, 찾은 URL(또는 검색 URL)을 `open_album_playlist_in_browser`로 1회 여세요.
3. 최종 답변에는 어떤 기분/상황으로 판단했는지, 왜 이 밴드 앨범을 골랐는지, 그리고 추천·추가·탐색 결과와 대표 수록곡을 친절하게 정리해 주세요.
"""

AGENT_TOOLS = [
    get_listening_history,
    select_album_by_mood,
    open_album_playlist_in_browser,
    add_album_to_history,
    resolve_album_playlist_from_search,
]


def _normalize_album_item(item) -> dict:
    """딕셔너리 또는 문자열 형태의 앨범 데이터를 정규화합니다."""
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


# 세션 상태 선제 초기화
if "messages" not in st.session_state:
    st.session_state["messages"] = [
        {
            "role": "assistant",
            "content": "안녕하세요! 오늘 기분이나 지금 상황을 알려주시면, 평소 자주 듣는 밴드 앨범 중에서 딱 맞는 재생목록을 골라 틀어드릴게요. 새 밴드 앨범 추가도 말씀해 주세요!",
            "tool_logs": [],
        }
    ]

# 2. 사이드바: 설정 및 밴드 앨범 청취 기록 미리보기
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

    st.divider()
    st.subheader("내 밴드 앨범 기록 (클릭하여 열기)")
    history_data = get_listening_history()
    if history_data:
        for idx, raw_album in enumerate(history_data):
            album = _normalize_album_item(raw_album)
            tags_str = ", ".join(album["mood_tags"])
            btn_label = f"▶ {album['band']} — {album['album_title']}"

            if st.button(btn_label, key=f"sidebar_album_btn_{idx}", use_container_width=True):
                url = album.get("playlist_url", "").strip()
                if auto_play_default and url and "여기에_재생목록_ID_입력" not in url:
                    webbrowser.open(url)
                    st.toast(f"'{album['album_title']}' 재생목록을 열었습니다.")
                elif not url or "여기에_재생목록_ID_입력" in url:
                    st.toast(f"'{album['album_title']}' 선택됨 (유효한 재생목록 URL을 확인해 주세요.)")
                else:
                    st.toast(f"'{album['album_title']}' 선택됨 (브라우저 자동 열기 OFF)")

            if tags_str:
                st.caption(f"`{tags_str}`")
    else:
        st.warning("청취 기록이 비어 있습니다.")

# 빠른 시연용 예시 버튼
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

# 기존 대화 렌더링
for msg in st.session_state["messages"]:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("tool_logs"):
            with st.expander("Agent 도구 호출 과정 보기", expanded=False):
                for log in msg["tool_logs"]:
                    st.code(log, language="text")


def call_gemini_with_retry(contents, config, primary_model: str, tool_logs: list[str]):
    """503 등 일시적 오류 시 재시도하고, 429 할당량 초과나 반복 실패 시 다음 모델로 전환합니다."""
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
                if is_quota_exceeded:
                    tool_logs.append(f"[{m_name}] 할당량(429) 초과 -> 다음 모델로 즉시 전환합니다.")
                    break

                is_transient = "503" in err_str or "UNAVAILABLE" in err_str
                if not is_transient:
                    raise

                wait_sec = attempt * 1.5
                tool_logs.append(f"[{m_name}] 일시적 응답 지연(시도 {attempt}/3) -> {wait_sec}초 후 재시도")
                time.sleep(wait_sec)
        else:
            tool_logs.append(f"[{m_name}] 응답 실패, 다음 모델로 전환합니다.")

    raise last_error


def run_agent(user_prompt: str, allow_browser_open: bool) -> tuple[str, list[str]]:
    """Gemini Tool Calling 루프를 실행하여 최종 응답과 도구 호출 로그를 반환합니다."""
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
    contents.append(
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=user_prompt)],
        )
    )

    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=AGENT_TOOLS,
        temperature=0.4,
    )

    for step in range(1, 7):
        response = call_gemini_with_retry(
            contents=contents,
            config=config,
            primary_model=model_name,
            tool_logs=tool_logs,
        )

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

            if fn_name == "get_listening_history":
                result = get_listening_history()
                summary = f"{len(result)}개 앨범 조회 완료"

            elif fn_name == "select_album_by_mood":
                result = select_album_by_mood(**fn_args)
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
                    result = open_album_playlist_in_browser(**fn_args)
                    browser_opened_in_turn = True
                    summary = f"앨범 재생목록 오픈: {current_band} - {current_album}"

            elif fn_name == "add_album_to_history":
                result = add_album_to_history(**fn_args)
                added_info = result.get("album", {})
                if result.get("status") == "success":
                    norm_added = _normalize_album_item(added_info)
                    summary = (
                        f"앨범 {result.get('action')}: "
                        f"{norm_added['band']} - {norm_added['album_title']} "
                        f"(총 {result.get('total_albums')}개)"
                    )
                else:
                    summary = f"앨범 추가 실패: {result.get('message', '')}"

            elif fn_name == "resolve_album_playlist_from_search":
                result = resolve_album_playlist_from_search(**fn_args)
                resolved_url = result.get("resolved_playlist_url") or ""
                search_url = result.get("search_url") or ""
                summary = (
                    f"재생목록 탐색 완료 -> {resolved_url}"
                    if resolved_url
                    else f"재생목록 미발견(검색 URL 유지): {search_url}"
                )

            else:
                result = {"error": f"알 수 없는 도구: {fn_name}"}
                summary = "알 수 없는 도구"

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


# 사용자 입력 처리 (채팅 입력창 또는 예시 버튼)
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