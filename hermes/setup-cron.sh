#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# ai-session-board 이슈 자동 처리용 Hermes cron 설정
#
#   bash hermes/setup-cron.sh             # 설치 (작업 폴더 클론 + 스킬 설치 + cron 등록)
#   bash hermes/setup-cron.sh --dry-run   # 실행할 명령만 출력
#   bash hermes/setup-cron.sh --recreate  # 기존 cron 을 지우고 다시 등록 (설정 변경 시)
#   bash hermes/setup-cron.sh --uninstall # cron 과 스킬 제거 (작업 폴더는 남김)
#   bash hermes/setup-cron.sh --service   # gateway 상시 실행 등록 (WSL: Windows 로그온 시 자동 시작)
#   bash hermes/setup-cron.sh --status    # gateway·cron 상태 점검
#
# 설정은 레포 루트의 .env 에서 읽는다 (ASB_CRON_*, ASB_ISSUE_*, ASB_WORKER_*).
# cron 작업 이름은 "<ASB_CRON_PREFIX> ai-session-board 이슈 처리" 이며, 접두어 기본값은 [HANA].
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-install}"
DRY=0
[ "$MODE" = "--dry-run" ] && DRY=1

# .env 의 ASB_* 값을 안전하게 불러온다 (asb.py 와 같은 파서 사용)
eval "$(python3 - "$ROOT" <<'PY'
import shlex, sys, pathlib
sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "client"))
import asb
f = pathlib.Path(sys.argv[1]) / ".env"
env = asb._parse_env_file(f) if f.is_file() else {}
for k, v in env.items():
    if k.startswith(("ASB_", "HERMES_")):
        print(f"export {k}={shlex.quote(v)}")
PY
)"

PREFIX="${ASB_CRON_PREFIX:-[HANA]}"
JOB_NAME="${PREFIX} ai-session-board 이슈 처리"
REPO="${ASB_ISSUE_REPO:-${ASB_REPO:-}}"
OWNER="${REPO%%/*}"
LABEL="${ASB_ISSUE_LABEL:-hermes}"
AUTHORS="${ASB_ISSUE_AUTHORS:-$OWNER}"
SCHEDULE="${ASB_CRON_SCHEDULE:-every 1h}"
DELIVER="${ASB_CRON_DELIVER:-local}"
MODEL="${ASB_CRON_MODEL:-}"
WORKDIR="${ASB_WORKER_DIR:-$HOME/asb-worker}"
WORKDIR="${WORKDIR/#\~/$HOME}"
GIT_NAME="${ASB_WORKER_GIT_NAME:-Hermes ${PREFIX}}"
GIT_EMAIL="${ASB_WORKER_GIT_EMAIL:-${OWNER}@users.noreply.github.com}"
HERMES_DIR="${HERMES_HOME:-$HOME/.hermes}"
SKILL_SRC="$ROOT/hermes/skills/asb-issue-worker"
SKILL_DST="$HERMES_DIR/skills/asb-issue-worker"

say()  { printf '%s\n' "$*"; }
run()  {
  if [ "$DRY" = 1 ]; then
    printf '  $'; for a in "$@"; do case "$a" in *[[:space:]]*) printf ' "%s"' "$a" ;; *) printf ' %s' "$a" ;; esac; done; printf '\n'
  else "$@"; fi
}
fail() { say "✗ $*"; exit 1; }

[ -n "$REPO" ] || fail ".env 에 ASB_REPO (또는 ASB_ISSUE_REPO) 가 필요합니다."
command -v hermes >/dev/null || fail "hermes 명령을 찾을 수 없습니다."

job_exists() { hermes cron list 2>/dev/null | grep -Fq "$JOB_NAME"; }
gateway_running() { pgrep -u "$(id -u)" -f "hermes[^ ]* gateway( |$)" >/dev/null 2>&1; }
is_wsl() { grep -qi microsoft /proc/version 2>/dev/null; }

check_status() {
  say "▶ 상태 점검"
  if gateway_running; then say "✓ Hermes gateway 실행 중"; else
    say "✗ Hermes gateway 가 꺼져 있습니다 → cron 이 실행되지 않습니다"
    say "  해결: bash hermes/setup-cron.sh --service"
  fi
  job_exists && say "✓ cron 등록됨: $JOB_NAME" || say "✗ cron 미등록: $JOB_NAME → bash hermes/setup-cron.sh"
  say ""
  hermes cron status 2>/dev/null | sed 's/^/  /' | head -20 || true
}

install_service() {
  BIN_DIR="${ASB_HOME:-$HOME/.ai-session-board}"; BIN_DIR="${BIN_DIR/#\~/$HOME}/bin"
  run mkdir -p "$BIN_DIR"
  run cp "$ROOT/hermes/run-gateway.sh" "$BIN_DIR/run-gateway.sh"
  run chmod +x "$BIN_DIR/run-gateway.sh"
  if is_wsl; then
    DISTRO="${WSL_DISTRO_NAME:-Ubuntu}"
    TASK="${PREFIX} Hermes gateway 유지 (WSL)"
    say "▶ WSL 감지: Windows 작업 스케줄러에 '$TASK' 를 등록합니다"
    say "  Windows 로그온 시 숨김 창으로 $BIN_DIR/run-gateway.sh 를 실행해 gateway 를 켜 두고 WSL 이 꺼지지 않게 합니다."
    command -v powershell.exe >/dev/null || fail "powershell.exe 를 찾을 수 없습니다 (WSL interop 확인)."
    WIN_TMP="$(wslpath "$(powershell.exe -NoProfile -Command '[IO.Path]::GetTempPath()' | tr -d '\r')")"
    PS1="$WIN_TMP/asb-register-gateway.ps1"
    { printf '\xEF\xBB\xBF'; cat <<PS
\$name = '$TASK'
\$arg = '--headless wsl.exe -d "$DISTRO" -u $(id -un) -- bash $BIN_DIR/run-gateway.sh'
\$action = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument \$arg
\$trigger = New-ScheduledTaskTrigger -AtLogOn -User \$env:USERNAME
\$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName \$name -Action \$action -Trigger \$trigger -Settings \$settings -Description 'ai-session-board: Hermes cron 을 위한 gateway 상시 실행' -Force | Out-Null
Start-ScheduledTask -TaskName \$name
Write-Output "registered: \$name"
PS
    } > "$PS1"
    if [ "$DRY" = 1 ]; then say "  (dry-run) 생성될 스크립트: $PS1"; cat "$PS1" | sed 's/^/    /'; return; fi
    read -r -p "  Windows 작업 스케줄러에 등록할까요? [y/N] " yn
    [ "${yn:-N}" = "y" ] || [ "${yn:-N}" = "Y" ] || { say "  취소했습니다. 직접 실행: powershell.exe -ExecutionPolicy Bypass -File \"$(wslpath -w "$PS1")\""; return; }
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$PS1")"
    say "  제거: powershell.exe -Command \"Unregister-ScheduledTask -TaskName '$TASK' -Confirm:\\\$false\""
  else
    say "▶ Linux: hermes gateway install 로 사용자 서비스를 등록합니다"
    run hermes gateway install
    say "  로그인하지 않아도 돌게 하려면: sudo loginctl enable-linger $(id -un)"
  fi
  sleep 3
  check_status
}

if [ "$MODE" = "--status" ]; then check_status; exit 0; fi
if [ "$MODE" = "--service" ]; then install_service; exit 0; fi

if [ "$MODE" = "--uninstall" ]; then
  job_exists && run hermes cron remove "$JOB_NAME" || say "• cron 작업 없음: $JOB_NAME"
  [ -d "$SKILL_DST" ] && run rm -r "$SKILL_DST"
  say "✓ 제거 완료 (작업 폴더 $WORKDIR 는 남겨 두었습니다)"
  exit 0
fi

say "▶ 설정"
say "  작업 이름 : $JOB_NAME"
say "  레포      : $REPO   라벨: $LABEL   허용 작성자: $AUTHORS"
say "  주기      : $SCHEDULE   알림: $DELIVER${MODEL:+   모델: $MODEL}"
say "  작업 폴더 : $WORKDIR   커밋 작성자: $GIT_NAME <$GIT_EMAIL>"
say ""

# 1) 필수 도구와 GitHub 권한
for c in git gh python3; do command -v "$c" >/dev/null || fail "$c 가 필요합니다."; done
if [ "$DRY" = 0 ]; then
  push=$(gh api "repos/$REPO" --jq .permissions.push 2>/dev/null || echo false)
  [ "$push" = "true" ] || fail "gh 가 $REPO 에 쓰기 권한이 없습니다. guides/ISSUE_AUTOMATION.md 의 '토큰 준비'를 먼저 하세요."
  say "✓ gh 권한 확인 ($REPO 쓰기 가능)"
fi

# 2) 에이전트 전용 작업 폴더 (기록 클라이언트 폴더와 분리)
if [ ! -d "$WORKDIR/.git" ]; then
  run gh repo clone "$REPO" "$WORKDIR"
fi
run git -C "$WORKDIR" config user.name "$GIT_NAME"
run git -C "$WORKDIR" config user.email "$GIT_EMAIL"
run gh auth setup-git
say "✓ 작업 폴더 준비: $WORKDIR"

# 3) 스킬 설치 (다시 실행하면 최신 내용으로 덮어씀)
run mkdir -p "$SKILL_DST"
run cp "$SKILL_SRC/SKILL.md" "$SKILL_DST/SKILL.md"
say "✓ 스킬 설치: $SKILL_DST"

# 4) cron 등록
PROMPT="${JOB_NAME} 작업입니다. asb-issue-worker 스킬의 절차를 그대로 따르세요.
- REPO: ${REPO}
- LABEL: ${LABEL}
- AUTHORS: ${AUTHORS}
- WORKDIR: ${WORKDIR} (AGENTS.md 규칙이 최우선)
한 번 실행에 작업 하나만 합니다. 할 일이 없으면 [SILENT] 만 답하세요.
결과는 한국어 3줄 이내: 이슈 번호와 제목, 한 일, PR 링크 또는 막힌 이유."

if job_exists; then
  if [ "$MODE" = "--recreate" ]; then
    run hermes cron remove "$JOB_NAME"
  else
    say "• 이미 등록됨: $JOB_NAME  (설정을 바꾸려면 --recreate)"
    say "  확인: hermes cron list"
    exit 0
  fi
fi

args=(cron create "$SCHEDULE" "$PROMPT" --name "$JOB_NAME" --skill asb-issue-worker --workdir "$WORKDIR" --deliver "$DELIVER")
[ -n "$MODEL" ] && args+=(--model "$MODEL")
run hermes "${args[@]}"
say "✓ cron 등록: $JOB_NAME ($SCHEDULE)"
say ""
say ""
check_status
say "다음 단계"
say "  1. gateway 상시 실행 (한 번만):  bash hermes/setup-cron.sh --service"
say "  2. 바로 한 번 실행해 보기:  hermes cron run \"$JOB_NAME\""
say "  3. 실행 기록:  hermes cron runs   /   일시정지:  hermes cron pause \"$JOB_NAME\""
