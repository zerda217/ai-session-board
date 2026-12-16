# 설치 가이드: 토큰 발급부터 기기 등록까지

전체 순서는 다음과 같습니다.

1. 레포 만들기 (1회)
2. GitHub Pages 켜기 (1회)
3. 사이트 설정을 Repository Variables에 등록 (1회, 선택)
4. 토큰 발급 (1회, 모든 기기 공용 또는 기기별)
5. 기기마다 클라이언트 설치와 `.env` 작성, Claude Code hook 등록
6. Hermes Agent hook 등록 (Hermes를 쓰는 기기만)

> GitHub 화면의 메뉴 이름은 시기에 따라 조금 바뀔 수 있습니다. 아래 경로가 안 보이면 같은 이름의 항목을 찾으세요.

---

## 1. 레포 만들기

**방법 A: 템플릿/포크 (권장)**
1. 원본 레포 페이지에서 **Use this template → Create a new repository**를 누릅니다 (또는 **Fork**).
2. 이름은 `ai-session-board`, 공개 범위는 **Public**으로 합니다 (이력서용 공개 대시보드).

**방법 B: 직접 업로드**
1. GitHub에서 **New repository** → `ai-session-board` → Public → Create를 누릅니다.
2. 이 폴더의 파일을 push합니다.
   ```bash
   cd ai-session-board
   git init && git add . && git commit -m "init ai-session-board"
   git branch -M main
   git remote add origin https://github.com/<your-id>/ai-session-board.git
   git push -u origin main
   ```

> 무료 계정에서 Private 레포로 Pages를 쓰려면 유료 플랜이 필요합니다. 그래서 이 프로젝트는 공개 레포를 전제로 하고, 대신 비공개 세션 기능으로 민감한 내용을 가립니다.

## 2. GitHub Pages 켜기

1. 레포 → **Settings** → 왼쪽 **Pages**로 갑니다.
2. **Build and deployment → Source**에서 **GitHub Actions**를 선택합니다.
3. **Actions** 탭 → **Build & Deploy Dashboard** → **Run workflow**로 첫 배포를 실행합니다.
4. 완료되면 `https://<your-id>.github.io/ai-session-board/`에서 예시 데이터 화면이 보입니다.

## 3. 사이트 설정 (선택)

GitHub Actions는 `.env`를 읽을 수 없습니다. 그래서 사이트 표시 설정은 **같은 이름으로** 레포 변수에 넣습니다.

레포 → **Settings** → **Secrets and variables** → **Actions** → **Variables** 탭 → **New repository variable**

| Name | 예시 값 | 설명 |
|---|---|---|
| `ASB_SITE_TITLE` | `zerda217 · AI Session Board` | 페이지 제목 |
| `ASB_SITE_OWNER` | `zerda217` | 우측 상단 표시 이름 |
| `ASB_SITE_DESCRIPTION` | `데이터 엔지니어의 AI 에이전트 운용 기록` | 부제 |
| `ASB_TIMEZONE` | `Asia/Seoul` | "오늘" 기준 시간대 |
| `ASB_STALE_HOURS` | `12` | 종료 기록 없는 세션을 "응답 없음"으로 바꿀 시간 |
| `ASB_INDEX_DAYS` | `30` | 목록에 보일 기간 |

등록하지 않으면 기본값이 쓰입니다. 여기에는 **토큰을 넣지 않습니다** (Actions에 토큰이 필요 없습니다).

## 4. 토큰 발급 (Fine-grained Personal Access Token)

토큰은 각 기기가 레포에 세션 파일을 커밋할 때 씁니다. **이 레포 하나에만**, **Contents 쓰기**만 허용합니다.

1. GitHub 오른쪽 위 프로필 사진 → **Settings**
2. 왼쪽 맨 아래 **Developer settings**
3. **Personal access tokens** → **Fine-grained tokens** → **Generate new token**
4. 다음과 같이 입력합니다.

   | 항목 | 값 |
   |---|---|
   | Token name | `ai-session-board-home-pc` (기기별로 만들면 분실 시 해당 기기만 폐기 가능) |
   | Expiration | 90일 ~ 1년 (만료되면 같은 절차로 재발급) |
   | Resource owner | 본인 계정 |
   | Repository access | **Only select repositories** → `ai-session-board` |
   | Permissions → Repository permissions | **Contents: Read and write** (Metadata: Read-only는 자동 포함) |

   나머지 권한은 모두 **No access**로 둡니다.
5. **Generate token**을 누르고 `github_pat_...`로 시작하는 값을 **바로 복사**합니다. 이 화면을 벗어나면 다시 볼 수 없습니다.

> **토큰은 어디에도 커밋하지 마세요.** 레포, 이슈, 채팅에 붙여넣지 말고, 아래 `.env`에만 저장합니다.
> 유출이 의심되면 같은 화면에서 **Delete**한 뒤 새로 발급합니다.

## 5. 기기마다 설치

### 5-1. 클라이언트 받기

**Linux / macOS**
```bash
git clone https://github.com/<your-id>/ai-session-board.git ~/.ai-session-board
cd ~/.ai-session-board
```

**Windows (PowerShell)**
```powershell
git clone https://github.com/<your-id>/ai-session-board.git $HOME\.ai-session-board
cd $HOME\.ai-session-board
```

git이 없으면 레포 페이지에서 **Code → Download ZIP**으로 받아 같은 위치에 풉니다. 기기에 필요한 파일은 `client/asb.py`와 `.env` 두 개뿐입니다.

Python 3.10 이상이 필요합니다. 추가 패키지는 필요 없습니다.

> **Windows 주의**
> - 명령은 `python3`이 아니라 **`python`**(또는 `py`)으로 실행하세요. Windows의 `python3`은 Microsoft Store 바로가기라서, 실행하면 `Python`이라는 글자만 출력하고 **아무것도 하지 않습니다.**
> - PowerShell에서는 `~`가 집 폴더로 바뀌지 않습니다. `$HOME\.ai-session-board`나 `C:\dev\ai-session-board`처럼 전체 경로를 쓰세요.
> - `chmod`는 없으므로 건너뜁니다. `.env`는 본인 사용자 폴더 아래에 두면 됩니다.
> - 확인: `python --version`이 `Python 3.x.x`를 출력해야 합니다.

### 5-2. `.env` 만들기

```bash
# Linux / macOS
cp .env.example .env
chmod 600 .env          # 본인만 읽을 수 있게
nano .env               # 또는 원하는 편집기
```
```powershell
# Windows (PowerShell)
Copy-Item .env.example .env
notepad .env
```

`.env`를 찾는 순서는 다음과 같고, 처음 찾은 파일을 씁니다.
1. 환경 변수 `ASB_ENV_FILE`이 가리키는 파일
2. `client/asb.py`와 같은 폴더의 `.env`
3. 레포 루트의 `.env` ← **권장 위치** (`~/.ai-session-board/.env`)
4. `~/.ai-session-board/.env`

**기기별로 바꿀 값**

| 키 | 집 PC | 데비안 서버 | 회사 PC |
|---|---|---|---|
| `ASB_GITHUB_TOKEN` | 발급한 토큰 | 발급한 토큰 | 발급한 토큰 |
| `ASB_REPO` | `zerda217/ai-session-board` | 같음 | 같음 |
| `ASB_HOST_LABEL` | `home-pc` | `debian-server` | `work-pc` |
| `ASB_DEFAULT_VISIBILITY` | `public` | `public` | **`private`** |
| `ASB_PRIVATE_PATHS` | (비움) | (비움) | (비움, 공개할 폴더에 `.asb-public`) |
| `ASB_COMMIT_EMAIL` | GitHub 계정 이메일 | 같음 | 같음 |

> 회사 업무가 섞이는 기기는 `ASB_DEFAULT_VISIBILITY=private`로 두는 것이 안전합니다. 자세한 내용은 [PRIVACY.md](PRIVACY.md)에 있습니다.

`ASB_COMMIT_EMAIL`에 GitHub 계정에 등록된 이메일(또는 `<id>@users.noreply.github.com`)을 넣으면, 세션 커밋이 프로필 잔디에 반영됩니다.

### 5-3. 점검

```bash
python3 client/asb.py doctor      # Windows: python client\asb.py doctor
```

정상이면 다음과 같이 나옵니다.
```
✓ .env 파일 — /home/me/.ai-session-board/.env
✓ GitHub 토큰 — github_pat_…ab12
✓ 레포 — zerda217/ai-session-board
✓ 레포 접근 — zerda217/ai-session-board (public)
✓ 쓰기 권한 — OK
✓ 브랜치 — main
✗ Claude Code hooks — 미설치 → python3 asb.py install
```

| 오류 | 원인과 해결 |
|---|---|
| `GitHub API 401 Bad credentials` | 토큰 오타 또는 만료 → 재발급 |
| `GitHub API 404 Not Found` | `ASB_REPO` 오타, 또는 토큰의 Repository access에 이 레포가 없음 |
| `GitHub API 403 Resource not accessible` | Contents 권한이 Read-only → Read and write로 수정 |
| `쓰기 권한 ✗` | 위와 같음 |

### 5-4. Claude Code hooks 등록

```bash
python3 client/asb.py install     # Windows: python client\asb.py install
```

- `~/.claude/settings.json`에 `SessionStart`와 `SessionEnd` hook이 추가됩니다. 기존 파일은 `settings.json.bak-날짜`로 백업됩니다.
- 여러 번 실행해도 중복 등록되지 않습니다.
- 등록 후 **새로 시작하는** Claude Code 세션부터 자동 기록됩니다 (CLI, IDE 확장, 데스크톱 앱의 Code 모두 같은 설정을 씁니다).
- 특정 프로젝트에만 적용하려면 해당 폴더에서 `install --project`를 실행합니다.
- 제거: `python3 client/asb.py uninstall`

등록되는 내용 (참고):
```json
{
  "hooks": {
    "SessionStart": [{ "hooks": [{ "type": "command", "command": "\"/usr/bin/python3\" \"/home/me/.ai-session-board/client/asb.py\" hook", "timeout": 10 }] }],
    "SessionEnd":   [{ "hooks": [{ "type": "command", "command": "\"/usr/bin/python3\" \"/home/me/.ai-session-board/client/asb.py\" hook", "timeout": 10 }] }]
  }
}
```

### 5-5. 확인

1. `claude`를 실행했다가 종료합니다.
2. GitHub 레포 **Commits**에 `🟢 session start ·` 와 `⏹ session end ·` 커밋 두 개가 생깁니다.
3. 1~2분 뒤 대시보드에 세션이 나타납니다.

안 나타나면 다음을 확인합니다.
```bash
python3 client/asb.py status          # 대기열에 남아 있는지
tail -n 20 ~/.ai-session-board/logs/asb.log
python3 client/asb.py flush           # 수동 재전송 (오류 메시지 출력)
```

## 6. Hermes Agent 연결 (자동 등록)

Hermes에는 Claude Code처럼 세션 이벤트마다 스크립트를 실행하는 **shell hooks**가 있습니다. 한 번 등록하면 CLI, gateway(텔레그램 등), cron 세션이 모두 자동으로 기록됩니다.

### 6-1. 설치 (Hermes가 도는 Linux/WSL에서)

WSL은 Windows와 별도 환경이므로 **WSL 안에 따로** 설치합니다. 데비안 서버도 같은 방법입니다.

```bash
git clone https://github.com/<your-id>/ai-session-board.git ~/.ai-session-board
cd ~/.ai-session-board
cp .env.example .env && chmod 600 .env
nano .env                                 # 토큰, ASB_REPO, ASB_HOST_LABEL=wsl-hermes 등
python3 client/asb.py doctor
python3 client/asb.py install --hermes    # ~/.hermes/config.yaml 에 hook 등록
hermes hooks list                         # 등록 확인
```

`install --hermes`는 다음 작업을 합니다.
- `~/.hermes/config.yaml`을 `config.yaml.bak-날짜`로 백업합니다.
- 기존 주석과 다른 hook은 그대로 두고, `hooks:` 아래에 6개 이벤트를 추가합니다. 다시 실행해도 중복되지 않습니다.
- `~/.hermes/shell-hooks-allowlist.json`에 승인을 등록합니다. Hermes는 처음 보는 hook을 `hermes chat`에서만 물어보고, gateway·cron에서는 승인이 없으면 hook을 건너뜁니다. 그래서 미리 등록해 둡니다. 직접 승인하고 싶으면 `--no-approve`를 붙이세요.
- 프로필을 쓰면 `--hermes-home ~/.hermes/profiles/<이름>`, 또는 `HERMES_HOME` 환경 변수로 지정합니다.
- 제거: `python3 client/asb.py uninstall --hermes`

### 6-2. 등록되는 이벤트

| Hermes 이벤트 | 하는 일 | 커밋 |
|---|---|---|
| `on_session_start` | 세션 시작 기록 (진행 중 표시) | ✅ |
| `on_session_end` | 대화 턴 종료. **예약 작업(cron) 세션일 때만** 종료로 기록 | ✅ (cron만) |
| `pre_llm_call` | 사용자 메시지를 작업 흐름에 추가 | 로컬만 |
| `post_api_request` | API 응답의 토큰 사용량(`usage`)과 모델 누적 | 로컬만 |
| `post_tool_call` | 도구 사용 횟수 누적 | 로컬만 |
| `on_session_finalize` | 누적한 흐름·토큰·도구를 담아 종료 기록 | ✅ |
| `on_session_reset` | `/new`·`/reset` 때 이전 세션 종료 + 새 세션 시작 | ✅ |

`on_session_end`는 대화 턴마다 실행되는 이벤트라 일반 세션에서는 무시합니다. cron은 실행 한 번이 세션 하나여서 이 이벤트로 종료를 기록합니다. 커밋은 세션 시작과 종료에만 생깁니다.

> v1.4.0으로 업데이트한 뒤에는 `install --hermes`를 **다시 실행**해야 `on_session_end`가 등록됩니다.

토큰 사용량은 Anthropic 형식(`input_tokens`, `cache_read_input_tokens` 등)과 OpenAI·OpenRouter 형식(`prompt_tokens`, `completion_tokens`, `cached_tokens`)을 모두 인식합니다. 로컬 모델처럼 provider가 `usage`를 주지 않으면 0으로 기록됩니다.

### 6-3. 다른 사람이 내 Hermes를 쓸 때

텔레그램 봇처럼 다른 사람도 내 Hermes에 메시지를 보낼 수 있다면, 누가 보낸 세션인지 구분해서 기록합니다.

| 상황 | 대시보드 표시 | 메시지 내용 |
|---|---|---|
| 로컬 터미널(`hermes` CLI) | 본인 | 공개 (기본 설정대로) |
| 메신저 + `ASB_OWNER_IDS`에 있는 ID | 본인 · `telegram` | 공개 (기본 설정대로) |
| 메신저 + 그 외 ID | **👥 다른 사용자** · "다른 사용자 세션" | **기록 안 함** (`ASB_OTHERS_VISIBILITY=private`) |
| 본인과 다른 사람이 섞인 그룹 대화 | 👥 본인 + 다른 사용자 N명 | 기록 안 함 |

**본인 ID 등록 방법**
1. 텔레그램 등 메신저로 내 Hermes 봇에 메시지를 한 번 보냅니다.
2. Hermes가 도는 기기에서 발신자 목록을 확인합니다.
   ```bash
   python3 client/asb.py status --senders
   #  telegram   12345678                 다른 사용자  마지막 2026-12-04T13:58:10Z
   ```
3. 내 ID를 `.env`에 추가합니다: `ASB_OWNER_IDS=telegram:12345678`

**참고**
- 다른 사용자의 원본 ID는 대시보드에 올라가지 않습니다. 다른 사용자 세션을 공개(`ASB_OTHERS_VISIBILITY=public`)로 바꾸면, 사람을 구분할 수 있도록 기기별 비밀 salt로 만든 6자리 태그(`#a1b2c3`)만 표시합니다.
- 토큰 사용량은 다른 사용자 세션도 오늘·7일 합계에 포함됩니다. 프로젝트 표에서는 "🔒 비공개 세션"으로 묶입니다.
- 같은 리눅스 계정으로 SSH 접속해 `hermes` CLI를 실행하면 본인과 구분할 수 없습니다. 서버를 함께 쓰는 사람에게는 별도 계정을 주는 것을 권장합니다. 그 계정에는 hook을 설치하지 않는 한 기록되지 않습니다.

### 6-4. 확인

> 실행해도 시작 기록 없이 빈 종료만 생기면 `~/.ai-session-board/logs/hermes-payloads.jsonl`을 확인하세요. Hermes가 보낸 이벤트의 형태(본문 제외)가 기록되어 있습니다.

1. `hermes`를 실행하고 메시지 하나를 보낸 뒤 종료합니다 (`/exit` 또는 Ctrl+D).
2. 레포에 `🟢 session start · wsl-hermes · …`와 `⏹ session end · …` 커밋이 생깁니다.
3. 안 생기면 `hermes hooks doctor`, `python3 client/asb.py status`, `tail ~/.ai-session-board/logs/asb.log`를 확인합니다.

### 6-5. 이슈로 개발 맡기기

Hermes가 GitHub 이슈를 처리해 PR을 올리게 하려면 [ISSUE_AUTOMATION.md](ISSUE_AUTOMATION.md)를 따르세요.

## 7. hook이 없는 에이전트 연결

Hermes 외에 hook을 지원하지 않는 에이전트나 스크립트, cron 작업은 CLI로 감쌉니다.

```bash
python3 ~/.ai-session-board/client/asb.py run \
  --agent my-agent --project shorts-automation --title "오늘의 숏츠 3편" \
  -- <실행 명령>
```
감싼 프로세스 안에서는 `ASB_SESSION_ID`, `ASB_AGENT` 환경 변수를 쓸 수 있습니다. 진행 단계는 `asb.py step "단계 설명"`으로 남깁니다. 커밋은 되지 않고 종료 커밋에 포함됩니다.

토큰 사용량을 아는 경우에는 종료할 때 직접 넘깁니다.
```bash
python3 asb.py end --agent my-agent --session-id $SID --input-tokens 12000 --output-tokens 3400 --model qwen3-32b
```

## 8. 업데이트

```bash
cd ~/.ai-session-board && git pull     # .env 는 git 이 관리하지 않으므로 그대로 유지됨
python3 client/asb.py doctor
```

포크한 레포를 원본의 최신 코드로 맞추려면 GitHub 레포 페이지의 **Sync fork**를 씁니다.

## 9. 예약 작업 패널

대시보드의 **예약 작업** 패널은 두 종류의 예약 실행을 한곳에 보여 줍니다.

| 출처 | 수집 방법 | 표시 |
|---|---|---|
| Hermes cron | `~/.hermes/cron/jobs.json`을 읽어 `docs/data/jobs/<환경>.json`으로 전송. 목록이나 실행 결과가 **바뀌었을 때만** Hermes 세션 시작·종료와 함께 커밋 | 이름, 주기, 알림 채널, 다음·마지막 실행, 오류 |
| GitHub Actions | 배포 때마다 이 레포 워크플로의 `schedule`과 최근 실행 결과를 조회 (커밋 없음) | 이름, 주기(한국 시간), 다음·마지막 실행 |

상태 표시: ✓ 정상 / ◷ 대기 / ✕ 실패 / ⚠ 지연(예정 시각이 15분 넘게 지났는데 실행 안 됨) / ⏸ 일시정지

- 프롬프트 본문, 작업 원본 ID, 알림 대상 ID(텔레그램 채팅 번호 등)는 올라가지 않습니다.
- 바로 반영: `python3 client/asb.py jobs --sync`
- 끄기: `.env`에 `ASB_SHOW_JOBS=false`

## 10. 빈 세션 자동 정리

GitHub Actions 작업 **`[HANA] 빈 세션 정리`**가 매일 새벽 4시(한국 시간)에 실행됩니다. 토큰 사용량이 0이고 제목, 작업 흐름, 도구 기록이 모두 없는 종료 세션을 삭제하고 대시보드를 다시 배포합니다.

- 진행 중 세션, 제목이 있는 세션, 비공개 세션은 지우지 않습니다.
- 수동 실행: 레포 → Actions → **[HANA] 빈 세션 정리** → Run workflow. "미리 보기만"을 체크하면 삭제 없이 대상만 보여 줍니다.
- 로컬에서 미리 보기: `python3 scripts/cleanup_sessions.py` (삭제하려면 `--apply`)
- 삭제된 파일도 git 기록에는 남습니다.

## 11. 자주 묻는 질문

**Q. 진행 중 세션의 토큰이 "–"로 나와요.**
시작과 종료에만 커밋하기 때문입니다. 종료 커밋에서 transcript를 읽어 일자별로 집계합니다.

**Q. 대시보드 반영이 느려요.**
커밋 후 Actions 빌드와 Pages 배포에 보통 1~2분 걸립니다. 페이지는 1분마다 자동으로 새로고침됩니다.

**Q. 컴퓨터를 강제 종료했어요.**
종료 hook이 실행되지 않아 "응답 없음"으로 표시됩니다. 다음 세션 hook이 실행될 때 남은 대기열이 함께 전송됩니다.

**Q. claude.ai 웹이나 모바일 앱 대화도 기록되나요?**
아니요. 외부 hook을 붙일 수 없어 자동 기록이 불가능합니다. Claude Code, Hermes Agent, 그리고 CLI로 감싼 에이전트만 기록됩니다.
