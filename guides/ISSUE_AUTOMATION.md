# 이슈 자동화: GitHub 이슈 → Hermes → PR

GitHub 이슈에 할 일을 적고 `hermes` 라벨을 붙이면, Hermes cron 작업 **`[HANA] ai-session-board 이슈 처리`**가 브랜치를 만들어 코드를 고치고, 테스트를 통과시킨 뒤 PR을 올립니다. **머지는 항상 사람이 합니다.**

```mermaid
flowchart LR
  I["이슈 작성<br/>(hermes 라벨)"] --> C["Hermes cron<br/>[HANA] … 이슈 처리<br/>(1시간마다)"]
  C -->|작성자·라벨 확인| W["작업 폴더 ~/asb-worker<br/>AGENTS.md + 스킬"]
  W --> B["hermes/issue-N 브랜치<br/>수정 · 테스트"]
  B --> P["PR 생성<br/>hermes:review"]
  P --> CI["GitHub Actions CI"]
  P --> R{"사람 검토"}
  R -->|머지| M[(main)]
  R -->|"/hermes 수정 요청 댓글"| C
  C -. "세션 기록" .-> D[대시보드]
```

## 1. 구성 요소

| 파일 | 역할 |
|---|---|
| `AGENTS.md` | 에이전트가 지킬 규칙 (main push·머지 금지, 수정 금지 경로, 코드 규칙). cron의 `--workdir`에서 자동으로 읽힘 |
| `hermes/skills/asb-issue-worker/SKILL.md` | 이슈 선택 → 작업 → PR → 라벨 변경까지의 절차 |
| `hermes/setup-cron.sh` | 작업 폴더 클론, 스킬 설치, cron 등록을 한 번에 처리 |
| `.github/ISSUE_TEMPLATE/hermes-task.yml` | "🤖 Hermes 작업 요청" 이슈 양식 (`hermes` 라벨 자동) |
| `.github/pull_request_template.md` | PR 체크리스트 |
| `.github/workflows/ci.yml` | PR마다 테스트 (Ubuntu·Windows, Python 3.10·3.12, 대시보드 JS 문법) |
| `.github/workflows/main-guard.yml` | Hermes 커밋이 PR 없이 main에 들어오면 실패 처리하고 경고 이슈 생성 |
| `tests/` | 단위·흐름 테스트 (표준 라이브러리 unittest) |

## 2. 라벨 흐름

| 라벨 | 의미 | 누가 붙이나 |
|---|---|---|
| `hermes` | 처리 대상 | 이슈 양식이 자동으로, 또는 직접 |
| `hermes:in-progress` | 작업 중 | Hermes |
| `hermes:review` | PR 생성, 검토 대기 | Hermes |
| `hermes:blocked` | 결정이 필요해서 멈춤. 답변 후 라벨을 떼면 다시 처리 | Hermes |

## 3. 설치 (Hermes가 도는 기기에서, 한 번만)

### 3-1. 에이전트용 GitHub 토큰

세션 기록용 토큰과 **따로** 발급합니다. GitHub → Settings → Developer settings → Fine-grained tokens → Generate new token에서:

| 항목 | 값 |
|---|---|
| Token name | `hermes-issue-worker` |
| Repository access | Only select repositories → `ai-session-board` |
| Contents | Read and write (브랜치 push) |
| Issues | Read and write (라벨, 댓글) |
| Pull requests | Read and write (PR 생성) |
| Metadata | Read-only (자동) |
| **Workflows** | **주지 않음** → 에이전트가 `.github/workflows`를 바꿀 수 없음 |

```bash
gh auth login --with-token <<< "github_pat_..."   # 붙여넣은 뒤 터미널 기록에 남지 않도록 주의
gh auth status
```

> 이 기기의 `gh`를 다른 레포 작업에도 쓰고 있다면, 이 토큰이 기존 로그인을 대체한다는 점에 유의하세요.

### 3-2. 설정과 등록

기록 클라이언트 폴더(`~/.ai-session-board`)의 `.env`에 아래 값을 확인합니다. 기본값이면 비워 둬도 됩니다.

```bash
ASB_CRON_PREFIX=[HANA]          # 작업 이름 앞 등록자 표시
ASB_CRON_SCHEDULE=every 1h      # 주기
ASB_CRON_DELIVER=local          # 텔레그램 연결 후 telegram 으로 바꾸면 결과 알림
ASB_ISSUE_AUTHORS=zerda217      # 작업 지시로 인정할 계정
ASB_WORKER_DIR=~/asb-worker     # 에이전트 전용 작업 폴더
```

```bash
cd ~/.ai-session-board && git pull
bash hermes/setup-cron.sh --dry-run   # 실행될 명령 미리 보기
bash hermes/setup-cron.sh             # 실제 등록
hermes cron list                      # "[HANA] ai-session-board 이슈 처리" 확인
```

`setup-cron.sh`가 하는 일:
1. `gh`가 레포에 쓰기 권한이 있는지 확인합니다.
2. `~/asb-worker`에 레포를 따로 클론하고, 커밋 작성자를 `Hermes [HANA]`로 설정합니다. 기록 클라이언트 폴더를 건드리지 않도록 분리합니다.
3. 스킬을 `~/.hermes/skills/asb-issue-worker/`에 복사합니다.
4. `hermes cron create`로 `[HANA] ai-session-board 이슈 처리` 작업을 등록합니다 (`--workdir ~/asb-worker`, `--skill asb-issue-worker`).

### 3-3. gateway 상시 실행 (중요)

Hermes cron은 **gateway가 켜져 있을 때만** 실행됩니다. 터미널에서 `hermes gateway`를 켰다가 닫으면 그때부터 cron이 멈춥니다.

```bash
bash hermes/setup-cron.sh --service   # 한 번만
bash hermes/setup-cron.sh --status    # 언제든 점검
```

- **WSL:** Windows 작업 스케줄러에 `[HANA] Hermes gateway 유지 (WSL)`를 등록합니다. Windows에 로그인하면 숨김 창으로 `~/.ai-session-board/bin/run-gateway.sh`가 실행되고, gateway를 켜 두면서 꺼지면 다시 띄웁니다. 이 스크립트가 도는 동안은 WSL도 꺼지지 않습니다. 등록 전에 확인 질문을 합니다.
- **Linux 서버:** `hermes gateway install`로 사용자 서비스를 등록합니다. 로그인하지 않아도 돌게 하려면 `sudo loginctl enable-linger <사용자>`를 실행합니다.
- 이미 gateway를 직접 켜 두었다면 새로 띄우지 않고 감시만 합니다. 같은 텔레그램 토큰으로 gateway가 두 개 뜨면 충돌하기 때문입니다.
- PC가 절전 모드이거나 꺼져 있으면 실행되지 않습니다. Hermes는 다시 켜졌을 때 놓친 실행을 한 번 따라잡습니다.
- 로그: `~/.ai-session-board/logs/gateway.log`

### 3-4. 바로 시험하기

1. GitHub 레포 → Issues → New issue → **🤖 Hermes 작업 요청**에서 간단한 작업을 씁니다.
   예: "README에 배지 추가", "대시보드 푸터 문구 수정"
2. `hermes cron run "[HANA] ai-session-board 이슈 처리"`로 즉시 실행합니다.
3. 이슈에 `🤖 [HANA·Hermes]` 댓글과 PR이 생기는지 확인합니다.

## 4. 평소 사용법

| 하고 싶은 것 | 방법 |
|---|---|
| 작업 맡기기 | 휴대폰 GitHub 앱에서 "🤖 Hermes 작업 요청" 이슈 작성 |
| PR 수정 요청 | PR에 `/hermes 버튼 색을 회색으로 바꿔줘`처럼 댓글 → 다음 실행 때 반영 |
| 막힌 작업 재개 | 이슈에 답변 댓글 → `hermes:blocked` 라벨 제거 |
| 완료 | PR 검토 후 직접 머지 → 이슈 자동 종료 (`Closes #N`) |
| 잠시 멈춤 | `hermes cron pause "[HANA] ai-session-board 이슈 처리"` / `resume` |
| 실행 기록 | `hermes cron runs`, `~/.hermes/cron/output/` |
| 설정 변경 반영 | `.env` 수정 후 `bash hermes/setup-cron.sh --recreate` |
| 제거 | `bash hermes/setup-cron.sh --uninstall` |

## 5. cron이 돌지 않을 때

| 증상 | 확인 | 해결 |
|---|---|---|
| 대시보드 "예약 작업"에 **⚠ 지연** | `bash hermes/setup-cron.sh --status` | gateway가 꺼져 있음 → `--service` |
| 예약 작업 패널에 Hermes 작업이 없음 | `python3 client/asb.py jobs` | `python3 client/asb.py jobs --sync`로 즉시 전송 |
| 실행은 되는데 이슈 반응이 없음 | `hermes cron runs`, `~/.hermes/cron/output/` | 오류 메시지 확인. `gh auth status`로 토큰 확인 |
| cron 세션이 "응답 없음"으로 남음 | `install --hermes`를 다시 했는지 | v1.4.0부터 `on_session_end`로 cron 세션 종료를 기록 |

## 6. 안전장치

공개 레포라 누구나 이슈와 댓글을 쓸 수 있습니다. 그래서 여러 겹으로 막습니다.

1. **작성자 필터:** `ASB_ISSUE_AUTHORS`가 쓴 이슈만 처리하고, 그 사람의 댓글만 지시로 봅니다. 이슈 양식은 누구나 `hermes` 라벨을 붙일 수 있게 하므로, 이 필터가 핵심입니다.
2. **토큰 권한 최소화:** 이 레포 하나에만 권한을 주고, Workflows 권한은 주지 않습니다.
3. **main 보호 대신 감시:** 개인 레포에서는 에이전트와 본인이 같은 계정이라 브랜치 보호로 구분해 막을 수 없습니다. 대신 `main-guard`가 작성자 이름에 `Hermes`가 들어간 커밋이 PR 없이 main에 들어오면 CI를 실패시키고 경고 이슈를 엽니다.
4. **사람이 머지:** 스킬과 AGENTS.md 모두 머지와 승인을 금지합니다. CI 통과 여부를 보고 직접 머지하세요.
5. **격리된 작업 폴더:** 에이전트는 `~/asb-worker`에서만 작업합니다. 실제 기록 클라이언트(`~/.ai-session-board`)는 사람이 `git pull`할 때만 바뀝니다.

## 7. 비용과 한계

- cron은 할 일이 없어도 매 실행마다 모델을 한 번 호출해 이슈 목록을 확인합니다. 할 일이 없으면 `[SILENT]`로 짧게 끝나지만 토큰이 조금 듭니다. 주기는 `ASB_CRON_SCHEDULE`로 조절하세요.
- 에이전트가 만든 코드는 테스트를 통과해도 틀릴 수 있습니다. PR 검토를 건너뛰지 마세요.
- 이 흐름은 Hermes 공식 문서의 cron(`--workdir`, `--skill`)과 GitHub 스킬을 기반으로 하지만, 실제 Hermes 환경에서의 동작은 처음 몇 번 실행하며 확인이 필요합니다.
