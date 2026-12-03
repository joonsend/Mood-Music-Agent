# 🎸 Mood Music Agent — 기분 맞춤 밴드 앨범 플레이리스트

지금 기분이나 상황을 채팅으로 말하면, 평소 자주 듣는 밴드 앨범 기록 중에서 가장 잘 어울리는 앨범을 골라 유튜브 재생목록을 열어 주는 AI 에이전트입니다.
새 앨범을 채팅으로 추가하면 **YouTube Music의 공식 앨범 재생목록 링크를 자동으로 찾아** 저장하고, 재생할 때마다 재생 횟수를 기록해 다음 추천에 반영합니다.

![메인 화면](docs/images/01_main.png)

---

## 목차
1. [주요 기능](#-주요-기능)
2. [사용 기술](#-사용-기술)
3. [실행 방법](#-실행-방법)
4. [시스템 처리 흐름도](#-시스템-처리-흐름도)
5. [프로젝트 소스코드 구성](#-프로젝트-소스코드-구성)
6. [실행 결과](#-실행-결과)
7. [안전장치와 예외 처리](#-안전장치와-예외-처리)
8. [알려진 제한 사항](#-알려진-제한-사항)

---

## ✨ 주요 기능

| 기능 | 설명 |
|---|---|
| **기분 맞춤 앨범 추천** | "비 오고 지치는데 잔잔한 앨범"처럼 말하면, 분위기 태그·밴드명·재생 횟수로 후보를 고르고 대표 앨범 **1개**의 재생목록을 엽니다. |
| **채팅으로 앨범 추가** | 밴드명과 앨범명만 말하면 YouTube Music에서 **공식 앨범 재생목록**(`OLAK5uy_...`)을 찾아 저장합니다. 못 찾으면 Playwright로 유튜브 검색 페이지를 탐색합니다. |
| **재생목록 링크 변경** | "RUSH 앨범 링크를 https://...list=... 로 바꿔줘"처럼 말하면 기존 앨범의 링크만 바꿉니다. 이름을 줄이거나 악센트 없이 써도 찾습니다(Maneskin → Måneskin). |
| **재생 횟수 집계** | 사이드바 버튼이나 채팅으로 실제로 재생할 때만 1씩 올라가며, "많이 들은 순" 정렬과 추천 우선순위에 쓰입니다. |
| **사이드바 앨범 기록** | 검색 대상(전체·밴드명·앨범 제목·곡 제목·태그) 선택 검색, 분위기 태그 필터, 정렬 3종, 밴드별 묶음, 스크롤 목록을 제공합니다. |
| **도구 호출 과정 공개** | 답변마다 "Agent 도구 호출 과정 보기"에서 어떤 도구를 어떤 인자로 불렀고 결과가 어땠는지 확인할 수 있습니다. |

---

## 🛠 사용 기술

| 구분 | 기술 | 용도 |
|---|---|---|
| 언어 | Python 3.11 | 전체 구현 |
| UI | [Streamlit](https://streamlit.io/) 1.68 | 채팅 화면, 사이드바 앨범 기록 |
| LLM | [Google Gemini](https://ai.google.dev/) (`google-genai` 3.6) | 의도 파악, **Function Calling**으로 도구 선택·호출 |
| 음악 검색 | [ytmusicapi](https://github.com/sigma67/ytmusicapi) 1.12 | YouTube Music에서 공식 앨범 재생목록 찾기 |
| 웹 탐색 | [Playwright](https://playwright.dev/python/) 1.65 (Chromium) | YouTube Music에서 못 찾을 때 유튜브 검색 페이지에서 재생목록 링크 탐색 |
| 설정 | python-dotenv | `.env`의 API 키 읽기 |
| 저장소 | JSON 파일 (`listening_history.json`) | 앨범 기록 저장 (임시 파일 후 교체 방식의 안전한 저장) |

---

## 🚀 실행 방법

### 1. 준비물
- Python 3.11 이상
- Gemini API 키 ([Google AI Studio](https://aistudio.google.com/apikey)에서 발급)

### 2. 설치
```powershell
git clone https://github.com/joonsend/Mood-Music-Agent.git
cd Mood-Music-Agent
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
```
> macOS/Linux에서는 가상환경 활성화를 `source venv/bin/activate`로 합니다.

### 3. API 키 설정
프로젝트 폴더에 `.env` 파일을 만들고 키를 넣습니다. (`.env`는 `.gitignore`에 포함되어 커밋되지 않습니다.)
```
GEMINI_API_KEY=여기에_발급받은_키
```

### 4. 실행
```powershell
streamlit run app.py
```
브라우저에서 http://localhost:8501 이 열립니다.

### 5. 사용 예시
| 하고 싶은 일 | 채팅 입력 예 |
|---|---|
| 기분에 맞는 앨범 듣기 | `오늘 비도 오고 과제하느라 지치는데 잔잔한 밴드 앨범 골라줘` |
| 새 앨범 추가 후 재생 | `Foo Fighters의 The Colour and the Shape 앨범 신나는, 에너지 태그로 추가하고 재생목록 열어줘` |
| 재생목록 링크 바꾸기 | `Maneskin RUSH 앨범 링크를 https://www.youtube.com/playlist?list=... 로 바꿔줘` |

사이드바의 **"대표 앨범 브라우저 자동 열기 허용"** 을 끄면 재생목록 탭을 실제로 열지 않고 링크만 안내합니다.

---

## 🔄 시스템 처리 흐름도

### 전체 구조
```mermaid
flowchart LR
    U([사용자]) -->|채팅 입력| UI[Streamlit 화면<br/>app.py]
    U -->|사이드바 버튼 클릭| UI
    UI -->|대화 + 도구 목록| G[Gemini<br/>Function Calling]
    G -->|호출할 도구와 인자| UI
    UI -->|도구 실행| T[도구 모음<br/>tools.py]
    T <-->|읽기 / 안전한 저장| DB[(listening_history.json)]
    T -->|앨범 검색| YM[YouTube Music<br/>ytmusicapi]
    T -->|검색 페이지 탐색| PW[Playwright<br/>Chromium]
    T -->|재생목록 열기| BR[기본 웹 브라우저<br/>YouTube]
    UI -->|도구 결과| G
    G -->|최종 답변| UI
```

### 에이전트 실행 루프 (`run_agent`)
```mermaid
flowchart TD
    A[사용자 메시지 입력] --> B[대화 기록 + 시스템 지시문 + 도구 목록으로<br/>Gemini 호출]
    B --> C{응답 확인}
    C -->|오류 503| R[같은 모델로 최대 3회 재시도]
    C -->|오류 429 / 404| N[다음 모델로 전환]
    R --> B
    N --> B
    C -->|응답 차단·빈 응답| X[차단 사유 안내 후 종료]
    C -->|도구 호출 요청| D[인자 이름 정리 후 도구 실행<br/>실패해도 오류를 결과로 반환]
    D --> E[도구 결과를 대화에 추가]
    E -->|최대 6단계| B
    C -->|텍스트 답변| F[답변 + 도구 호출 로그 표시]
```

### 앨범 추가 시 재생목록 링크를 찾는 순서
```mermaid
flowchart TD
    S[add_album_to_history 호출] --> A{사용자가 준<br/>재생목록 링크가 있나?}
    A -->|예| OK[그 링크 저장<br/>출처: 사용자 입력]
    A -->|아니오 / 재생목록이 아님| B{기존 기록에<br/>재생목록이 있나?}
    B -->|예| KEEP[기존 링크 유지]
    B -->|아니오| C[YouTube Music 앨범 검색<br/>아티스트·제목 일치, 정규 앨범 우선]
    C -->|찾음| YM[공식 앨범 재생목록 저장<br/>OLAK5uy_...]
    C -->|못 찾음| P[재생목록만 보이는<br/>유튜브 검색 주소 저장]
    P --> Q[필요하면 resolve_album_playlist_from_search가<br/>Playwright로 검색 페이지 탐색]
```

---

## 📁 프로젝트 소스코드 구성

```
Mood-Music-Agent/
├── app.py                  # Streamlit 화면과 Gemini 에이전트 실행 루프
├── tools.py                # 에이전트가 호출하는 도구와 기록 파일 처리
├── listening_history.json  # 밴드 앨범 청취 기록 (데이터)
├── requirements.txt        # 의존성 목록 (버전 고정)
├── docs/images/            # README용 실행 화면 캡처
└── .env                    # GEMINI_API_KEY (직접 생성, 커밋 제외)
```

### `app.py` — 화면과 에이전트
| 구성 요소 | 역할 |
|---|---|
| `SYSTEM_INSTRUCTION` | 에이전트의 행동 원칙 (추천 시 1개만 열기, 링크 변경은 전용 도구 사용, 열지 못했으면 열었다고 말하지 않기 등) |
| `run_agent()` | Gemini 호출 → 도구 실행 → 결과 전달을 최대 6단계 반복하는 수동 Function Calling 루프. 브라우저 열기 설정과 "한 턴에 1개만 열기"를 여기서 강제합니다. |
| `call_gemini_with_retry()` | 503은 재시도, 429(할당량)·404(모델 없음)는 다음 모델로 전환 |
| `_call_tool()` | 모델이 보낸 인자 별칭(`artist`→`band` 등)을 정리하고 모르는 인자는 버린 뒤 도구 호출 |
| 사이드바 (`_album_matches_query`, `_sort_albums`, `_group_by_band`, `_render_album_button`) | 검색 대상 선택 검색, 태그 필터, 정렬, 밴드별 묶음, 재생 버튼 |

### `tools.py` — 도구 (Gemini에 공개되는 함수)
| 도구 | 역할 |
|---|---|
| `get_listening_history()` | 전체 앨범 기록 조회 |
| `select_album_by_mood(moods, band_name, limit)` | 밴드 일치 > 분위기 태그 일치 수 > 재생 횟수 순으로 후보 선별 |
| `open_album_playlist_in_browser(band, album_title, playlist_url)` | https 유튜브 주소만 브라우저로 열고 재생 횟수 +1 |
| `add_album_to_history(band, album_title, mood_tags, tracks_preview, playlist_url)` | 앨범 추가/갱신, 링크가 없으면 YouTube Music에서 자동 탐색 |
| `update_album_playlist_url(band, album_title, playlist_url)` | 기존 앨범의 재생목록 링크 변경 (후보가 여러 개면 변경하지 않고 되묻기) |
| `resolve_album_playlist_from_search(band, album_title, search_url)` | YouTube Music → Playwright 순으로 재생목록 링크 탐색 |

내부 함수: `record_album_play()`(재생 횟수 집계), `_find_album_playlist_ytmusic()`(공식 앨범 찾기), `_load_history_strict()` / `_save_history()`(손상 감지·안전 저장), `is_safe_youtube_url()`(주소 검증), `_compact()`(악센트·대소문자·문장부호 무시 비교) 등

### `listening_history.json` — 데이터 형식
```json
{
  "id": 4,
  "band": "Gorillaz",
  "album_title": "The Now Now",
  "play_count": 0,
  "mood_tags": ["잔잔한", "차분한", "새벽", "감성적인", "휴식"],
  "tracks_preview": ["Humility", "Tranz", "Souk Eye"],
  "playlist_url": "https://www.youtube.com/watch?v=...&list=OLAK5uy_..."
}
```

---

## 📸 실행 결과

### 1) 기분 맞춤 앨범 추천
> 입력: `오늘 비도 오고 과제하느라 지치는데 잔잔한 밴드 앨범 골라줘`

`select_album_by_mood`로 잔잔한 앨범 후보를 고른 뒤, 대표 앨범 Gorillaz 《The Now Now》 하나만 `open_album_playlist_in_browser`로 엽니다. (캡처 시에는 자동 열기를 꺼서 링크만 안내된 상태입니다.)

![기분 맞춤 추천](docs/images/02_recommend.png)

### 2) 채팅으로 새 앨범 추가 → 공식 앨범 재생목록 자동 연결
> 입력: `Foo Fighters의 The Colour and the Shape 앨범 신나는, 에너지 태그로 추가하고 재생목록 열어줘`

`add_album_to_history`가 YouTube Music에서 공식 앨범 재생목록을 찾아 저장하고(로그의 `링크: YouTube Music 공식 앨범`), 그 링크를 바로 엽니다.

![앨범 추가](docs/images/03_add_album.png)

### 3) 사이드바 — 곡 제목으로 검색
"곡 제목"을 선택하고 `humility`를 검색하면 해당 곡이 들어 있는 앨범만 보이고, 일치한 곡이 함께 표시됩니다.

<img src="docs/images/04_sidebar_search.png" alt="사이드바 곡 제목 검색" width="360">

---

## 🛡 안전장치와 예외 처리

- **브라우저 열기 통제**: Gemini SDK의 자동 함수 호출을 끄고 앱이 직접 도구를 실행하므로, "자동 열기 OFF" 설정과 "한 턴에 1개만 열기"가 항상 적용됩니다.
- **주소 검증**: `https://` 유튜브 도메인(`youtube.com`, `music.youtube.com`, `youtu.be` 등)만 열거나 탐색합니다. 로컬 파일 경로나 다른 사이트 주소는 거부합니다.
- **기록 파일 보호**: 임시 파일에 쓴 뒤 교체해서 저장 중 중단되어도 원본이 깨지지 않습니다. 파일이 손상되면 조회는 빈 목록으로 넘어가고, 저장은 중단해 기존 기록을 덮어쓰지 않습니다.
- **잘못된 링크 안내**: 재생목록이 아닌 링크(예: 단일 영상)는 사용하지 않고 이유를 알려 줍니다.
- **모델 오류 대응**: 일시 오류 재시도, 할당량 초과·모델 없음 시 다른 모델로 전환, 응답 차단 시 사유 안내.

---

## ⚠ 알려진 제한 사항

- `webbrowser`와 Playwright는 **앱을 실행한 컴퓨터**에서 동작합니다. 로컬 실행용이며, 서버에 배포하면 사용자 화면에서는 탭이 열리지 않습니다.
- `ytmusicapi`는 비공식 라이브러리라 YouTube 구조가 바뀌면 동작하지 않을 수 있습니다. 이때는 Playwright 탐색 → 검색 결과 주소 순으로 자동 대체됩니다.
- Playwright로 찾은 링크는 공식 앨범이 아닌 사용자가 만든 "Full Album" 재생목록일 수 있습니다.
- 사이드바 폭은 처음 420px로 열리며, 사용자가 직접 조절한 폭은 브라우저에 저장되어 우선 적용됩니다.
