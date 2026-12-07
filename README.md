# AI Session Board

> 서버·PC·노트북 등 여러 환경에서 실행하는 AI 에이전트 세션을 **GitHub 하나로 모아**,
> 지금 무엇을 하고 있는지, 오늘과 이번 주에 얼마나 썼는지를 어디서든 확인하는 대시보드.

[![CI](https://github.com/zerda217/ai-session-board/actions/workflows/ci.yml/badge.svg)](https://github.com/zerda217/ai-session-board/actions/workflows/ci.yml)

![dashboard](guides/images/dashboard.png)

- **자동 등록**: Claude Code hooks와 Hermes Agent shell hooks로 모든 세션이 시작·종료 시 자동으로 기록됩니다.
- **커밋 두 번**: 세션 시작에 한 번, 종료에 한 번만 커밋합니다. 서버나 DB가 필요 없습니다.
- **비공개 세션**: 경로, 마커 파일, 환경 변수, 프롬프트 태그(`#비공개`)로 지정합니다. 내용은 숨기고 사용량만 집계합니다.
- **사용량**: 오늘과 최근 7일의 토큰, 프로젝트별 사용량, 세션별 입력·출력·캐시 내역을 보여줍니다.
- **작업 흐름**: 세션마다 프롬프트 요약 타임라인과 사용한 도구 통계를 남깁니다. 토큰, 이메일, IP는 자동으로 가립니다.
- **설정**: 모든 설정을 `.env`에 둡니다. 포크해서 `.env`만 채우면 바로 쓸 수 있습니다.
- **의존성 없음**: Python 3.10+ 표준 라이브러리만 사용하고, `pip install`이 필요 없습니다.

## 빠른 시작 (5분)

```bash
# 0) GitHub에서 이 레포를 Fork 하거나 "Use this template" → 공개 레포 생성
# 1) 레포 Settings → Pages → Source: "GitHub Actions"

# 2) 기록할 기기마다:
git clone https://github.com/<your-id>/ai-session-board.git ~/.ai-session-board
cd ~/.ai-session-board
cp .env.example .env          # 토큰·레포·기기 이름 입력 (guides/SETUP.md 참고)
chmod 600 .env
python3 client/asb.py doctor  # 연결 점검
python3 client/asb.py install # Claude Code hooks 등록 → 이후 모든 세션 자동 기록
```

> Windows는 `python3` 대신 `python`, `cp` 대신 `Copy-Item`을 쓰고 `chmod`는 건너뜁니다. ([SETUP.md](guides/SETUP.md#5-1-클라이언트-받기))

대시보드 주소는 `https://<your-id>.github.io/ai-session-board/` 입니다.
데이터가 쌓이기 전에는 예시 데이터가 보이고, `?demo=1`을 붙이면 언제든 예시를 볼 수 있습니다.

## Hermes Agent

```bash
python3 client/asb.py install --hermes   # ~/.hermes/config.yaml 에 hook 6개 등록 (백업·중복 방지·승인 포함)
hermes hooks list
```
세션 시작과 종료에만 커밋하고, 대화 중의 사용자 메시지, 토큰 사용량, 도구 사용은 로컬에 모았다가 종료 커밋에 함께 올립니다. CLI뿐 아니라 gateway(텔레그램 등)와 cron 세션도 기록됩니다. ([SETUP.md](guides/SETUP.md#6-hermes-agent-연결-자동-등록))

## 이슈로 유지보수 (Hermes)

이슈에 할 일을 적고 `hermes` 라벨을 붙이면, Hermes cron 작업 **`[HANA] ai-session-board 이슈 처리`**가 브랜치·테스트·PR까지 처리합니다. 머지는 사람이 합니다.

```bash
bash hermes/setup-cron.sh    # 작업 폴더 클론 + 스킬 설치 + cron 등록
```
규칙은 [AGENTS.md](AGENTS.md), 운영 방법은 [guides/ISSUE_AUTOMATION.md](guides/ISSUE_AUTOMATION.md)에 있습니다.

## 그 밖의 에이전트

```bash
# hook이 없는 에이전트는 명령 전체를 하나의 세션으로 감싸서 기록
python3 client/asb.py run --agent my-agent --project my-project --title "작업 제목" -- <실행 명령>
```

## 문서

| 문서 | 내용 |
|---|---|
| [guides/PLANNING.md](guides/PLANNING.md) | 기획: 문제 정의, 목표, 요구사항, 설계 결정과 이유 |
| [guides/ARCHITECTURE.md](guides/ARCHITECTURE.md) | 구조: 데이터 흐름, 컴포넌트, 데이터 스키마, 실패 처리 |
| [guides/SETUP.md](guides/SETUP.md) | 설치: 토큰 발급, 저장 위치, 기기별 설정, 문제 해결 |
| [guides/PRIVACY.md](guides/PRIVACY.md) | 비공개 세션 규칙과 공개 레포 운영 시 주의점 |
| [guides/ISSUE_AUTOMATION.md](guides/ISSUE_AUTOMATION.md) | 이슈 → Hermes → PR 자동화 설치와 운영 |
| [AGENTS.md](AGENTS.md) | 이 레포에서 일하는 AI 에이전트 규칙 |

## 레포 구조

```
ai-session-board/
├── client/asb.py              # 각 기기에서 실행: hook 처리, 대기열, GitHub 커밋
├── scripts/build_index.py     # 세션 JSON → index.json 집계 (Actions에서 실행)
├── docs/                      # GitHub Pages로 배포되는 대시보드
│   ├── index.html
│   └── data/sessions/YYYY-MM/<id>.json   # 세션 기록 (커밋되는 데이터)
├── tests/                     # unittest (CI에서 Ubuntu·Windows로 실행)
├── hermes/                    # 이슈 처리 스킬 + cron 설정 스크립트
├── AGENTS.md                  # 에이전트 작업 규칙
├── .github/
│   ├── workflows/             # pages(배포) · ci(테스트) · main-guard(감시) · cleanup([HANA] 빈 세션 정리)
│   └── ISSUE_TEMPLATE/        # 🤖 Hermes 작업 요청 · 🐞 버그 제보
├── guides/                    # 기획·구조·설치 문서
└── .env.example               # 모든 설정값 템플릿
```

## 라이선스

MIT
