#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Hermes gateway 상시 실행 (cron 예약 작업이 돌려면 gateway 가 켜져 있어야 함)
#
# - 이미 gateway 가 떠 있으면 (수동 실행, systemd 서비스 등) 새로 띄우지 않고 감시만 한다.
#   같은 텔레그램 봇 토큰으로 gateway 가 두 개 뜨면 409 충돌이 나기 때문.
# - gateway 가 꺼지면 10초 뒤 다시 띄운다.
# - WSL 에서는 이 스크립트가 살아 있는 동안 배포판이 꺼지지 않는다.
#   (setup-cron.sh --service 가 Windows 로그온 시 자동 실행되도록 등록)
# 로그: ~/.ai-session-board/logs/gateway.log
# ---------------------------------------------------------------------------
set -u

LOG_DIR="${ASB_HOME:-$HOME/.ai-session-board}"
LOG_DIR="${LOG_DIR/#\~/$HOME}/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/gateway.log"
log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; }

# hermes 명령 찾기 (conda 환경에 설치된 경우 포함)
if ! command -v hermes >/dev/null 2>&1; then
  for base in "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/miniforge3" "$HOME/mambaforge"; do
    if [ -f "$base/etc/profile.d/conda.sh" ]; then
      # shellcheck disable=SC1091
      . "$base/etc/profile.d/conda.sh"
      conda activate "${ASB_HERMES_CONDA_ENV:-hermes}" 2>/dev/null && break
    fi
  done
fi
if ! command -v hermes >/dev/null 2>&1; then
  log "hermes 명령을 찾지 못했습니다 (ASB_HERMES_CONDA_ENV 확인)"
  exit 1
fi

gateway_running() { pgrep -u "$(id -u)" -f "hermes[^ ]* gateway( |$)" >/dev/null 2>&1; }

log "시작: $(command -v hermes)"
while true; do
  if gateway_running; then
    sleep 60
    continue
  fi
  log "gateway 실행"
  hermes gateway >> "$LOG" 2>&1
  log "gateway 종료 (코드 $?), 10초 후 재시작"
  sleep 10
done
