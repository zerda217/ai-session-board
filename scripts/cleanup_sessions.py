#!/usr/bin/env python3
"""
빈 세션 기록을 정리한다. GitHub Actions 의 "[HANA] 빈 세션 정리" 작업이 매일 실행한다.

빈 세션 = 아래를 모두 만족하는 종료된 세션
  - 상태가 active 가 아님 (진행 중 세션은 건드리지 않음)
  - 토큰 사용량 0
  - 작업 흐름(flow)·도구 사용 기록 없음
  - 제목 없음 (사람이 지정한 제목이 있으면 보존)
  - 시작한 지 ASB_CLEANUP_MIN_AGE_HOURS(기본 1) 시간 이상 지남

  python3 scripts/cleanup_sessions.py            # 미리 보기 (삭제 안 함)
  python3 scripts/cleanup_sessions.py --apply    # 실제 삭제
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def is_empty(doc: dict, now: dt.datetime, min_age_hours: float) -> bool:
    if not isinstance(doc, dict) or doc.get("status") == "active":
        return False
    if (doc.get("usage") or {}).get("total"):
        return False
    if doc.get("flow") or doc.get("tools") or doc.get("title"):
        return False
    started = parse_ts(doc.get("started_at"))
    if not started or now - started < dt.timedelta(hours=min_age_hours):
        return False
    return True


def find_empty(data_dir: Path, now: dt.datetime, min_age_hours: float) -> list[Path]:
    out = []
    for f in sorted(data_dir.rglob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if is_empty(doc, now, min_age_hours):
            out.append(f)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=os.environ.get("ASB_DATA_DIR") or "docs/data/sessions")
    ap.add_argument("--apply", action="store_true", help="실제로 삭제")
    ap.add_argument("--min-age-hours", type=float,
                    default=float(os.environ.get("ASB_CLEANUP_MIN_AGE_HOURS") or 1))
    a = ap.parse_args()

    data_dir = ROOT / a.data_dir
    now = dt.datetime.now(dt.timezone.utc)
    targets = find_empty(data_dir, now, a.min_age_hours) if data_dir.exists() else []
    for f in targets:
        print(f"{'삭제' if a.apply else '대상'}: {f.relative_to(ROOT)}")
        if a.apply:
            f.unlink()
    print(f"빈 세션 {len(targets)}건 {'삭제' if a.apply else '발견 (미리 보기)'}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"count={len(targets)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
