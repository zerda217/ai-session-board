#!/usr/bin/env python3
"""
이 레포의 GitHub Actions 예약 작업(schedule)과 최근 실행 결과를 docs/data/actions.json 으로 저장한다.
Pages 배포 워크플로에서 GITHUB_TOKEN 으로 실행된다. 토큰이 없거나 API 가 실패하면 조용히 빈 목록을 쓴다.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def workflow_schedules(path: Path) -> tuple[str | None, list[str]]:
    """워크플로 YAML 에서 name 과 schedule 의 cron 식을 뽑는다 (PyYAML 없이)."""
    text = path.read_text(encoding="utf-8")
    m = re.search(r"^name:\s*(.+?)\s*$", text, re.M)
    name = m.group(1).strip().strip("\"'") if m else None
    crons = re.findall(r"^\s*-\s*cron:\s*[\"']([^\"']+)[\"']", text, re.M)
    return name, crons


def api(path: str, token: str) -> dict:
    req = urllib.request.Request("https://api.github.com" + path)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def main() -> int:
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    jobs = []
    for f in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        name, crons = workflow_schedules(f)
        if not crons:
            continue
        job = {"source": "actions", "host": "GitHub Actions", "name": name or f.stem, "file": f.name,
               "crons": crons, "timezone": "UTC", "enabled": True, "last_run_at": None, "last_status": None,
               "url": f"https://github.com/{repo}/actions/workflows/{f.name}" if repo else None}
        if repo and token:
            try:
                runs = api(f"/repos/{repo}/actions/workflows/{f.name}/runs?per_page=1&event=schedule", token)
                run = (runs.get("workflow_runs") or [None])[0]
                if run:
                    job["last_run_at"] = run.get("run_started_at") or run.get("created_at")
                    job["last_status"] = run.get("conclusion") or run.get("status")
                    job["last_url"] = run.get("html_url")
                wf = api(f"/repos/{repo}/actions/workflows/{f.name}", token)
                job["enabled"] = wf.get("state") == "active"
            except Exception as e:  # noqa: BLE001
                print(f"skip API for {f.name}: {e}")
        jobs.append(job)
    out = ROOT / "docs" / "data" / "actions.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"actions.json: {len(jobs)} scheduled workflows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
