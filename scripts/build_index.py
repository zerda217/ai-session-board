#!/usr/bin/env python3
"""
세션 레코드(docs/data/sessions/**/*.json)를 모아 대시보드용 docs/data/index.json 을 만든다.
GitHub Actions 에서 매 push 마다 실행되며, 로컬에서도 실행할 수 있다.

  python3 scripts/build_index.py            # index.json 생성
  python3 scripts/build_index.py --demo     # demo.json (예시 데이터) 도 함께 생성

설정은 환경 변수 → 레포 루트의 .env 순서로 읽는다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USAGE_KEYS = ("input", "output", "cache_write", "cache_read")
PRIVATE_KEY = "__private__"


def load_dotenv() -> dict[str, str]:
    f = ROOT / ".env"
    out: dict[str, str] = {}
    if not f.is_file():
        return out
    for raw in f.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.removeprefix("export ").split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        else:
            v = re.split(r"\s+#", v, maxsplit=1)[0].strip()
        out[k.strip()] = v
    return out


DOTENV = load_dotenv()


def cfg(key: str, default: str = "") -> str:
    return os.environ.get(key) or DOTENV.get(key) or default


def tz():
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(cfg("ASB_TIMEZONE", "Asia/Seoul"))
    except Exception:
        return dt.timezone(dt.timedelta(hours=9))


def parse_ts(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def empty_usage():
    return {k: 0 for k in USAGE_KEYS} | {"total": 0}


def add_usage(u, o):
    for k in USAGE_KEYS:
        u[k] += int(o.get(k, 0) or 0)
    u["total"] = sum(u[k] for k in USAGE_KEYS)


def site_info() -> dict:
    repo = cfg("GITHUB_REPOSITORY") or cfg("ASB_REPO")
    return {
        "title": cfg("ASB_SITE_TITLE", "AI Session Board"),
        "owner": cfg("ASB_SITE_OWNER", repo.split("/")[0] if repo else ""),
        "description": cfg("ASB_SITE_DESCRIPTION", "서버·PC·노트북에서 실행한 AI 세션을 한 화면에서"),
        "timezone": cfg("ASB_TIMEZONE", "Asia/Seoul"),
        "stale_hours": int(cfg("ASB_STALE_HOURS", "12")),
        "repo_url": f"https://github.com/{repo}" if repo else "",
    }


def build(sessions: list[dict], now: dt.datetime) -> dict:
    site = site_info()
    zone = tz()
    stale_after = dt.timedelta(hours=site["stale_hours"])
    index_days = int(cfg("ASB_INDEX_DAYS", "30"))
    cutoff = now - dt.timedelta(days=index_days)

    daily: dict[str, dict] = {}
    projects: dict[str, dict] = {}
    hosts: set[str] = set()
    agents: set[str] = set()
    totals = {"sessions": 0, "usage": empty_usage()}
    listed = []

    for s in sessions:
        started = parse_ts(s.get("started_at"))
        if not started:
            continue
        if s.get("status") == "active" and now - started > stale_after:
            s["status"] = "stale"  # 종료 hook 이 오지 않은 세션 (강제 종료 등)
        start_day = started.astimezone(zone).strftime("%Y-%m-%d")
        pkey = PRIVATE_KEY if s.get("private") else (s.get("project") or "unknown")
        proj = projects.setdefault(pkey, {"daily": {}, "sessions": 0, "last_active": None, "usage": empty_usage()})

        totals["sessions"] += 1
        proj["sessions"] += 1
        d = daily.setdefault(start_day, {"sessions": 0, "usage": empty_usage()})
        d["sessions"] += 1
        pd = proj["daily"].setdefault(start_day, {"sessions": 0, "total": 0})
        pd["sessions"] += 1

        by_day = s.get("usage_by_day") or {}
        if not by_day and (s.get("usage") or {}).get("total"):
            by_day = {start_day: s["usage"]}
        for day, u in by_day.items():
            add_usage(daily.setdefault(day, {"sessions": 0, "usage": empty_usage()})["usage"], u)
            add_usage(totals["usage"], u)
            add_usage(proj["usage"], u)
            proj["daily"].setdefault(day, {"sessions": 0, "total": 0})["total"] += sum(int(u.get(k, 0) or 0) for k in USAGE_KEYS)

        last = s.get("ended_at") or s.get("started_at")
        if not proj["last_active"] or last > proj["last_active"]:
            proj["last_active"] = last
        if s.get("host"):
            hosts.add(s["host"])
        agents.add(s.get("agent") or "agent")
        if started >= cutoff or s.get("status") == "active":
            listed.append(s)

    listed.sort(key=lambda s: s.get("started_at") or "", reverse=True)
    return {
        "schema": 1,
        "generated_at": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "site": site,
        "totals": totals,
        "daily": dict(sorted(daily.items())),
        "projects": projects,
        "hosts": sorted(hosts),
        "agents": sorted(agents),
        "sessions": listed[:500],
    }


def load_sessions(data_dir: Path) -> list[dict]:
    out = []
    for f in sorted(data_dir.rglob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"skip {f}: {e}")
            continue
        if isinstance(doc, dict) and doc.get("id") and doc.get("started_at"):
            out.append(doc)
    return out


def demo_sessions(now: dt.datetime) -> list[dict]:
    """포크한 사람이 데이터 없이도 화면을 확인할 수 있는 예시 데이터."""
    rnd = random.Random(42)
    zone = tz()
    projects = {
        "llm-eval-gate": ["평가 셋 YAML 스키마 정리", "회귀 테스트 실패 케이스 분석", "PR 코멘트 봇 연결", "점수 리포트 마크다운 출력"],
        "pipeguard": ["Airflow DAG 정적 검사 규칙 추가", "Slack 알림 포맷 정리", "테스트 커버리지 올리기"],
        "shorts-automation": ["ComfyUI 워크플로 파라미터 정리", "자막 타이밍 보정", "업로드 스케줄러 점검", "썸네일 프롬프트 개선"],
        "ai-session-board": ["대시보드 레이아웃 작업", "hook 설치 스크립트 테스트"],
    }
    hosts = [("home-pc", "claude-code"), ("debian-server", "hermes"), ("macbook", "claude-code")]
    folders = {"llm-eval-gate": "~/dev/llm-eval-gate", "pipeguard": "~/dev/pipeguard",
               "shorts-automation": "~/shorts-automation", "ai-session-board": "~/dev/ai-session-board"}
    models = {"claude-code": ["claude-opus-5-5", "claude-sonnet-5-5"], "hermes": ["claude-sonnet-5", "qwen3-32b"]}
    entries = {"claude-code": ["cli", "claude-vscode", "claude-desktop"], "hermes": ["cli", "telegram", "cron"]}
    tools = ["Bash", "Read", "Edit", "Write", "Grep", "WebSearch", "Glob"]
    out = []
    for i in range(46):
        day_offset = rnd.choice([0, 0, 0, 1, 1, 2, 3, 4, 5, 6, 8, 11, 15])
        start_local = (now.astimezone(zone) - dt.timedelta(days=day_offset)).replace(
            hour=rnd.randint(9, 23), minute=rnd.randint(0, 59), second=0, microsecond=0
        )
        if start_local > now:
            start_local -= dt.timedelta(hours=10)
        dur = rnd.randint(6, 140) * 60
        private = rnd.random() < 0.15
        host, agent = rnd.choice(hosts)
        other = agent == "hermes" and rnd.random() < 0.35  # 텔레그램 봇으로 들어온 다른 사용자 세션
        private = private or other
        project = rnd.choice(list(projects))
        steps = rnd.sample(projects[project], k=min(len(projects[project]), rnd.randint(2, 4)))
        inp, outp = rnd.randint(8, 90) * 1000, rnd.randint(3, 40) * 1000
        cw, cr = rnd.randint(20, 200) * 1000, rnd.randint(300, 3000) * 1000
        usage = {"input": inp, "output": outp, "cache_write": cw, "cache_read": cr, "total": inp + outp + cw + cr}
        active = i < 2
        start_utc = start_local.astimezone(dt.timezone.utc)
        if active:
            start_utc = now - dt.timedelta(minutes=rnd.randint(5, 50))
        end_utc = start_utc + dt.timedelta(seconds=dur)
        fmt = lambda d: d.isoformat(timespec="seconds").replace("+00:00", "Z")  # noqa: E731
        day = start_utc.astimezone(zone).strftime("%Y-%m-%d")
        out.append({
            "schema": 1,
            "id": f"demo{i:08d}",
            "agent": agent,
            "host": host,
            "status": "active" if active else "ended",
            "private": private,
            "project": None if private else project,
            "title": ("다른 사용자 세션" if other else "비공개 세션") if private else steps[0],
            "platforms": ["telegram"] if other else ([] if agent == "claude-code" else ["cli"]),
            "user_kind": "other" if other else "owner",
            "other_users": 1 if other else 0,
            "user_tags": [],
            "flow": [] if private else [
                {"t": fmt(start_utc + dt.timedelta(minutes=7 * k)), "text": t} for k, t in enumerate(steps)
            ],
            "tools": {} if private else {t: rnd.randint(1, 30) for t in rnd.sample(tools, 4)},
            "models": [rnd.choice(models[agent])],
            "entry": "telegram" if other else rnd.choice(entries[agent]),
            "folder": None if private else folders[project],
            "started_at": fmt(start_utc),
            "ended_at": None if active else fmt(end_utc),
            "duration_sec": None if active else dur,
            "end_reason": None if active else "prompt_input_exit",
            "usage": usage if not active else empty_usage(),
            "usage_by_day": {day: usage} if not active else {},
        })
    for j in range(5):  # 토큰 0으로 끝난 세션 (한 줄 표시 예시)
        t = now - dt.timedelta(hours=3, minutes=7 * j)
        fmt = lambda d: d.isoformat(timespec="seconds").replace("+00:00", "Z")  # noqa: E731
        out.append({"schema": 1, "id": f"demo-empty{j}", "agent": "hermes", "host": "debian-server",
                    "status": "ended", "private": False, "project": "hermes", "folder": "~/.hermes/hermes-agent",
                    "entry": "cli", "title": None, "flow": [], "tools": {}, "models": [],
                    "started_at": fmt(t), "ended_at": fmt(t), "duration_sec": 0, "end_reason": "finalize",
                    "usage": empty_usage(), "usage_by_day": {}})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=cfg("ASB_DATA_DIR", "docs/data/sessions"))
    ap.add_argument("--out", default="docs/data/index.json")
    ap.add_argument("--demo", action="store_true", help="docs/data/demo.json 도 생성")
    a = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc)
    data_dir = ROOT / a.data_dir
    sessions = load_sessions(data_dir) if data_dir.exists() else []
    idx = build(sessions, now)
    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(idx, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"index.json: sessions={idx['totals']['sessions']} listed={len(idx['sessions'])} tokens={idx['totals']['usage']['total']}")

    if a.demo:
        demo = build(demo_sessions(now), now)
        demo["demo"] = True
        (out.parent / "demo.json").write_text(json.dumps(demo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"demo.json: sessions={demo['totals']['sessions']}")


if __name__ == "__main__":
    main()
