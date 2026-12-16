# 구조

## 1. 전체 흐름

```mermaid
flowchart LR
  subgraph Devices["각 기기 (PC · 서버 · 노트북)"]
    CC[Claude Code] -- "SessionStart / SessionEnd hook" --> H[asb.py hook]
    HM[Hermes Agent] -- "shell hooks<br/>on_session_start / finalize / reset" --> HH[asb.py hermes-hook]
    HM -. "pre_llm_call / post_api_request / post_tool_call" .-> HH
    HH -- "시작·종료" --> Q
    HH -. "프롬프트·토큰·도구 누적" .-> EV[(state/id.events.jsonl)]
    EV -. "종료 시 집계" .-> F
    AG["기타 에이전트"] -- "asb.py run / start / end" --> Q
    H -- "이벤트 기록 후 즉시 반환" --> Q[(로컬 대기열<br/>~/.ai-session-board/queue)]
    Q --> F["asb.py flush<br/>(백그라운드)"]
    T[(transcript.jsonl)] -. "종료 시 사용량·흐름 파싱" .-> F
  end
  F -- "Contents API PUT<br/>= 커밋 1회" --> R[(GitHub 레포<br/>docs/data/sessions/YYYY-MM/id.json)]
  R -- push --> A["GitHub Actions<br/>build_index.py"]
  A -- "index.json + demo.json" --> P[GitHub Pages<br/>docs/index.html]
  P --> U((어디서든 브라우저))
```

## 2. 세션 생명주기

```mermaid
sequenceDiagram
  participant C as Claude Code
  participant H as asb.py hook
  participant Q as 대기열
  participant F as asb.py flush
  participant G as GitHub
  C->>H: SessionStart {session_id, cwd, transcript_path}
  H->>Q: start 이벤트 저장
  H-->>C: 즉시 종료 (출력 없음)
  H->>F: 백그라운드 실행
  F->>F: 비공개 판정 (환경변수 → 마커 → 경로 → 기본값)
  F->>G: PUT 세션 JSON (status=active)  ← 커밋 ①
  Note over C: 작업 진행 (커밋 없음)
  C->>H: SessionEnd {reason}
  H->>Q: end 이벤트 저장
  H->>F: 백그라운드 실행
  F->>F: transcript 파싱 → 흐름·도구·토큰(일자별)<br/>#비공개 태그 검사
  F->>G: PUT 세션 JSON (status=ended)  ← 커밋 ②
  G->>G: Actions → index.json 빌드 → Pages 배포
```

## 3. 컴포넌트

| 파일 | 실행 위치 | 역할 |
|---|---|---|
| `client/asb.py` | 각 기기 | `.env` 로딩, hook 처리, 대기열과 잠금, 비공개 판정, transcript 파싱, 마스킹, GitHub 커밋, hook 설치, 점검 |
| `scripts/build_index.py` | GitHub Actions / 로컬 | 세션 파일 집계 → `index.json`, 오래된 active를 `stale`로 처리, 예시 데이터 `demo.json` 생성 |
| `.github/workflows/pages.yml` | GitHub Actions | push마다, 그리고 매시간 빌드 후 Pages 배포 |
| `scripts/fetch_actions.py` | GitHub Actions | 이 레포 워크플로의 예약(schedule)과 최근 실행 결과 → `actions.json` (배포물에만) |
| `hermes/run-gateway.sh` | Hermes 기기 | gateway 상시 실행·재시작 (WSL은 Windows 작업 스케줄러가 로그온 시 실행) |
| `scripts/cleanup_sessions.py` + `.github/workflows/cleanup.yml` | GitHub Actions | **[HANA] 빈 세션 정리**: 매일 04:00(KST) 토큰 0·내용 없는 종료 세션 삭제 후 재배포 |
| `docs/index.html` | 브라우저 | 의존성 없는 단일 파일 대시보드. 1분마다 새로고침, 라이트·다크 모드, 모바일 대응 |

### asb.py 명령

| 명령 | 설명 |
|---|---|
| `install [--project]` | `~/.claude/settings.json`(또는 현재 폴더의 `.claude/settings.json`)에 hook 등록. 기존 파일은 백업하고 중복 등록은 방지 |
| `uninstall` | hook 제거 |
| `doctor` | `.env`, 토큰, 레포 권한, 브랜치, hook 설치, 대기열, 현재 폴더의 비공개 판정 점검 |
| `hook` | Claude Code가 호출. stdin JSON → 대기열 → 백그라운드 flush |
| `hermes-hook` | Hermes가 호출. 시작·종료·리셋은 대기열로, 프롬프트·토큰·도구는 `state/<id>.events.jsonl`에 한 줄씩 추가 |
| `install --hermes` / `uninstall --hermes` | `~/.hermes/config.yaml`에 hook 추가·제거 (주석 보존, 백업), 승인 목록 등록 |
| `flush` | 대기열 전송. 실패하면 그 자리에서 멈추고 다음에 재시도 (순서 보장) |
| `start` / `step` / `end` / `run` | hook이 없는 에이전트용 |
| `status` | 로컬 진행 중 세션과 대기열 |

## 4. 에이전트별 수집 방식

| | Claude Code | Hermes Agent |
|---|---|---|
| 시작 커밋 | `SessionStart` | `on_session_start`, `on_session_reset`(새 세션) |
| 종료 커밋 | `SessionEnd` | `on_session_finalize`, `on_session_reset`(이전 세션) |
| 작업 흐름 | 종료 시 transcript JSONL의 사용자 메시지 | `pre_llm_call`의 `user_message`를 로컬에 누적 |
| 토큰 | transcript의 `message.usage` (`message.id+requestId`로 중복 제거) | `post_api_request`의 `usage` (Anthropic·OpenAI 형식, 문자열 직렬화 모두 인식) |
| 도구 | transcript의 `tool_use` 블록 | `post_tool_call`의 `tool_name` |
| 사용자 구분 | 항상 본인 | `pre_llm_call`의 `platform`·`sender_id` → `ASB_OWNER_IDS`와 비교 |
| 설정 위치 | `~/.claude/settings.json` | `~/.hermes/config.yaml` + `shell-hooks-allowlist.json` |

Hermes의 `on_session_end`는 대화 턴마다 실행되어 세션 종료가 아니므로 쓰지 않습니다.

## 5. 데이터 스키마

### 세션 파일 `docs/data/sessions/2026-12/0c7853391c06.json`

```jsonc
{
  "schema": 1,
  "id": "0c7853391c06",          // sha256(agent:session_id) 앞 12자. 원본 세션 ID는 공개하지 않음
  "agent": "claude-code",
  "host": "home-pc",             // ASB_HOST_LABEL
  "status": "ended",             // active | ended  (빌드 시 오래된 active → stale)
  "private": false,
  "project": "pipeguard",        // git 루트 폴더명. 비공개면 null
  "title": "DAG 정적 검사 규칙 추가",  // 첫 프롬프트 요약. 비공개면 "비공개 세션"
  "flow": [                      // 프롬프트 타임라인 (마스킹·길이 제한 적용)
    {"t": "2026-12-03T08:12:43Z", "text": "DAG 정적 검사 규칙 추가"},
    {"t": "2026-12-03T08:23:43Z", "text": "테스트도 작성하고 PR 올려줘"}
  ],
  "tools": {"Bash": 12, "Edit": 5, "mcp:github": 1},
  "models": ["claude-opus-5-5"],    // 대시보드에서 "Claude · claude-opus-5-5"처럼 계열과 함께 표시
  "entry": "cli",                // 실행 경로: Claude Code는 CLAUDE_CODE_ENTRYPOINT(cli, claude-vscode 등),
                                 //   Hermes는 platform(cli, telegram, cron 등), CLI 래퍼는 run/manual
  "folder": "~/dev/pipeguard",   // 작업 폴더 (홈은 ~, 폴더 이름 단위 마스킹, 60자 제한). 비공개면 null
  "platforms": [],               // Hermes: ["cli"], ["telegram"] 등
  "user_kind": "owner",          // owner | other | mixed
  "other_users": 0,              // 다른 사용자 수
  "user_tags": [],               // 다른 사용자 6자리 HMAC 태그 (공개 세션일 때만)
  "started_at": "2026-12-03T08:10:02Z",
  "ended_at": "2026-12-03T08:41:50Z",
  "duration_sec": 1908,
  "end_reason": "prompt_input_exit",
  "usage": {"input": 1500, "output": 500, "cache_write": 5000, "cache_read": 45000, "total": 52000},
  "usage_by_day": {"2026-12-03": {"input": 1500, "output": 500, "cache_write": 5000, "cache_read": 45000, "total": 52000}},
  "client_version": "1.0.0"
}
```

### 예약 작업 파일 `docs/data/jobs/<환경>.json`

Hermes cron 목록의 공개용 요약입니다. 목록이나 결과가 바뀌었을 때만 커밋합니다.
```jsonc
{"source": "hermes", "host": "wsl-hermes", "synced_at": "…",
 "jobs": [{"id": "1a2b3c4d",          // 원본 job id 의 해시
           "name": "[HANA] ai-session-board 이슈 처리", "schedule": "every 1h",
           "enabled": true, "state": "active", "next_run_at": "…", "last_run_at": "…",
           "last_status": "ok", "failure_streak": 0, "last_error": null,
           "deliver": "telegram"}]}  // 채널 이름만, 대상 ID 제외
```

### 집계 파일 `index.json` (배포 결과물에만 존재)

| 키 | 내용 |
|---|---|
| `site` | 제목, 소유자, 설명, 시간대, 레포 URL |
| `daily` | `{날짜: {sessions, usage}}`. 전체 기간 |
| `projects` | `{프로젝트: {daily: {날짜: {sessions, total}}, usage, last_active}}`. 비공개는 `__private__`로 묶음 |
| `sessions` | 최근 `ASB_INDEX_DAYS`일 세션 목록 (최대 500개) |
| `hosts`, `agents`, `totals` | 필터와 요약용 |
| `jobs` | Hermes·GitHub Actions 예약 작업 + `health`(ok/waiting/failed/overdue/paused) |

"오늘"과 "최근 7일"은 브라우저에서 `site.timezone` 기준으로 계산합니다. 그래서 빌드 후 날짜가 바뀌어도 정확합니다.

## 6. 실패 처리

| 상황 | 동작 |
|---|---|
| 오프라인, GitHub 장애 | 이벤트가 대기열에 남고, 다음 hook이나 `asb.py flush` 때 순서대로 재전송 |
| flush 동시 실행 | 잠금 파일로 하나만 실행. 180초 넘은 잠금은 해제 |
| 같은 파일 sha 충돌 | 다시 읽고 최대 3회 재시도 |
| 강제 종료로 SessionEnd 누락 | `ASB_STALE_HOURS` 경과 후 "응답 없음"으로 표시 |
| 컨텍스트 압축(`compact`) | 같은 세션의 재시작으로 보고 커밋하지 않음 |
| 세션 재개(`resume`) | 같은 세션 ID면 기존 파일의 시작 시각을 유지하고 다시 active로 표시 |
| hook 내부 오류 | 로그(`~/.ai-session-board/logs/asb.log`)만 남기고 Claude Code·Hermes는 정상 진행 (항상 exit 0, 출력 없음) |
| Hermes 이벤트 동시 발생 | 누적 이벤트는 한 줄씩 append 하는 방식이라 파일 잠금 없이 안전 |

## 7. 보안 모델

- 토큰은 각 기기의 `.env`에만 있습니다 (권한 600, `.gitignore` 처리).
- 토큰은 **이 레포 하나**의 **Contents 쓰기** 권한만 가진 fine-grained PAT입니다. 유출되어도 피해 범위가 이 레포로 한정됩니다.
- Actions는 `contents: read`, `pages: write` 권한만 씁니다.
- 공개 데이터는 마스킹(토큰, 이메일, IP, 40자 이상 키 문자열, `password=` 패턴, 홈 경로)을 거칩니다.
