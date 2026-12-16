#!/usr/bin/env python3
"""
ai-session-board client (asb.py)

여러 환경(서버·PC·노트북)에서 실행되는 AI 세션을 GitHub 레포에 기록한다.
- 세션 시작/종료 시점에만 커밋한다 (GitHub Contents API, git clone 불필요).
- 모든 설정은 .env 에서 읽는다 (환경 변수가 .env 보다 우선).
- 표준 라이브러리만 사용한다 (pip 설치 불필요, Python 3.10+).

사용법 요약:
  python3 asb.py install          # Claude Code hooks 자동 등록
  python3 asb.py install --hermes # Hermes Agent hooks 자동 등록 (~/.hermes/config.yaml)
  python3 asb.py doctor           # 토큰·레포·설정 점검
  python3 asb.py hook             # (Claude Code 가 호출) stdin 의 hook 이벤트 처리
  python3 asb.py hermes-hook      # (Hermes 가 호출) stdin 의 shell hook 이벤트 처리
  python3 asb.py start ...        # 범용 에이전트용 세션 시작
  python3 asb.py step ...         # 범용 에이전트용 진행 단계 기록 (로컬, 커밋 없음)
  python3 asb.py end ...          # 범용 에이전트용 세션 종료
  python3 asb.py run -- <cmd>     # 명령 실행 전후로 start/end 자동 처리
  python3 asb.py flush            # 전송 대기열 재전송
  python3 asb.py status           # 로컬 상태·대기열 확인
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

VERSION = "1.4.0"
SCHEMA = 1
SCRIPT_PATH = Path(__file__).resolve()

# ---------------------------------------------------------------------------
# .env
# ---------------------------------------------------------------------------

_ENV: dict[str, str] = {}
_ENV_FILE: Path | None = None


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():  # 메모장 BOM 대응
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        else:
            # 따옴표 없는 값의 인라인 주석 제거:  KEY=value  # comment
            val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
        out[key] = val
    return out


def load_env() -> None:
    """ASB_ENV_FILE → asb.py 옆/상위 폴더의 .env → ~/.ai-session-board/.env 순서로 찾는다."""
    global _ENV, _ENV_FILE
    candidates = []
    if os.environ.get("ASB_ENV_FILE"):
        candidates.append(Path(os.path.expanduser(os.environ["ASB_ENV_FILE"])))
    candidates += [
        SCRIPT_PATH.parent / ".env",
        SCRIPT_PATH.parent.parent / ".env",
        Path.home() / ".ai-session-board" / ".env",
    ]
    for c in candidates:
        if c.is_file():
            _ENV = _parse_env_file(c)
            _ENV_FILE = c
            return


def cfg(key: str, default: str = "") -> str:
    v = os.environ.get(key)
    if v is None or v == "":
        v = _ENV.get(key, default)
    return v if v is not None else default


def cfg_bool(key: str, default: bool) -> bool:
    v = cfg(key, "").strip().lower()
    if v == "":
        return default
    return v in ("1", "true", "yes", "y", "on")


def cfg_int(key: str, default: int) -> int:
    try:
        return int(cfg(key, str(default)))
    except ValueError:
        return default


def cfg_list(key: str, sep: str = ",") -> list[str]:
    return [x.strip() for x in cfg(key, "").split(sep) if x.strip()]


def token() -> str:
    return cfg("ASB_GITHUB_TOKEN") or cfg("GITHUB_TOKEN")


# ---------------------------------------------------------------------------
# 로컬 경로·로그
# ---------------------------------------------------------------------------


def home_dir() -> Path:
    p = Path(os.path.expanduser(cfg("ASB_HOME", "~/.ai-session-board")))
    for sub in ("queue", "state", "logs"):
        (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def log(msg: str) -> None:
    try:
        f = home_dir() / "logs" / "asb.log"
        if f.exists() and f.stat().st_size > 1_000_000:
            f.replace(f.with_suffix(".log.1"))
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 시간
# ---------------------------------------------------------------------------


def tz():
    name = cfg("ASB_TIMEZONE", "Asia/Seoul")
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        # Windows 에 tzdata 가 없으면 시스템 로컬 시간대로 대체
        return dt.datetime.now().astimezone().tzinfo


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_ts(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def to_iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def local_day(d: dt.datetime) -> str:
    return d.astimezone(tz()).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 개인정보 마스킹
# ---------------------------------------------------------------------------

DEFAULT_REDACT = [
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"sk-[A-Za-z0-9_\-]{16,}",
    r"AKIA[0-9A-Z]{16}",
    r"xox[abpr]-[A-Za-z0-9\-]{10,}",
    r"(?i)bearer\s+[A-Za-z0-9._\-]+",
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key)\s*[:=]\s*\S+",
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
    r"[A-Za-z0-9+/_\-]{40,}",
]


def redact(text: str) -> str:
    pats = DEFAULT_REDACT + [p for p in cfg("ASB_REDACT_PATTERNS").split("||") if p.strip()]
    for p in pats:
        try:
            text = re.sub(p, "[redacted]", text)
        except re.error:
            pass
    home = str(Path.home())
    if home and home != "/":
        text = text.replace(home, "~")
    return text


def clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = redact(text)
    n = cfg_int("ASB_PROMPT_MAX_CHARS", 80)
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# 프로젝트·비공개 판정
# ---------------------------------------------------------------------------


def project_name(cwd: str | None) -> str:
    if not cwd:
        return "unknown"
    p = Path(cwd)
    for d in [p, *p.parents]:
        if (d / ".git").exists():
            return d.name
    try:
        if p.resolve() == Path.home().resolve():
            return "home"  # 홈 폴더에서 시작한 세션 (사용자명 노출 방지)
    except OSError:
        pass
    return p.name or "root"


def _find_marker(cwd: str | None) -> str | None:
    """가장 가까운 상위 폴더의 .asb-private / .asb-public 파일을 찾는다."""
    if not cwd:
        return None
    p = Path(cwd)
    for d in [p, *p.parents]:
        if (d / ".asb-private").exists():
            return "private"
        if (d / ".asb-public").exists():
            return "public"
    return None


def _path_matches(cwd: str, pattern: str) -> bool:
    pat = os.path.normpath(os.path.expanduser(pattern))
    c = os.path.normpath(cwd)
    if os.name == "nt":
        pat, c = pat.lower(), c.lower()
    if c == pat or c.startswith(pat.rstrip("/\\") + os.sep):
        return True
    return fnmatch.fnmatch(c, pat) or fnmatch.fnmatch(c, pat.rstrip("/\\") + os.sep + "*")


def decide_private(cwd: str | None, env_flag: str | None) -> tuple[bool, str]:
    if env_flag:
        f = env_flag.strip().lower()
        if f in ("1", "true", "yes", "on", "private"):
            return True, "env"
        if f in ("0", "false", "no", "off", "public"):
            return False, "env"
    marker = _find_marker(cwd)
    if marker:
        return marker == "private", "marker"
    if cwd:
        for pat in cfg_list("ASB_PRIVATE_PATHS"):
            if _path_matches(cwd, pat):
                return True, "path"
    default_private = cfg("ASB_DEFAULT_VISIBILITY", "public").lower() == "private"
    return default_private, "default"


def has_private_tag(texts: list[str]) -> bool:
    tags = [t.lower() for t in cfg_list("ASB_PRIVATE_TAGS")] or ["#비공개", "#private"]
    return any(tag in t.lower() for t in texts for tag in tags)


# ---------------------------------------------------------------------------
# Claude Code transcript 파싱
# ---------------------------------------------------------------------------

USAGE_KEYS = ("input", "output", "cache_write", "cache_read")


def empty_usage() -> dict:
    return {k: 0 for k in USAGE_KEYS} | {"total": 0}


def add_usage(u: dict, other: dict) -> None:
    for k in USAGE_KEYS:
        u[k] = u.get(k, 0) + int(other.get(k, 0) or 0)
    u["total"] = sum(u[k] for k in USAGE_KEYS)


def _user_text(msg: dict) -> str | None:
    content = (msg.get("message") or {}).get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        text = " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    else:
        return None
    text = text.strip()
    if not text:
        return None
    m = re.search(r"<command-name>\s*(/?[\w:\-]+)\s*</command-name>", text)
    if m:
        name = m.group(1)
        return name if name.startswith("/") else "/" + name
    if text.startswith(("<local-command", "Caveat:", "[Request interrupted", "<system-reminder")):
        return None
    return text


def parse_transcript(path: str | None) -> dict:
    res = {
        "prompts": [],
        "raw_prompts": [],
        "tools": {},
        "models": [],
        "usage": empty_usage(),
        "usage_by_day": {},
        "first_ts": None,
        "last_ts": None,
    }
    if not path or not os.path.isfile(path):
        return res
    seen: set[str] = set()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = parse_ts(e.get("timestamp"))
            if ts:
                res["first_ts"] = res["first_ts"] or ts
                res["last_ts"] = ts
            typ = e.get("type")
            if typ == "user" and not e.get("isMeta") and not e.get("isSidechain"):
                t = _user_text(e)
                if t:
                    res["raw_prompts"].append(t)
                    res["prompts"].append({"t": to_iso(ts) if ts else None, "text": t})
            elif typ == "assistant":
                msg = e.get("message") or {}
                for b in msg.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        name = str(b.get("name", "tool"))
                        if name.startswith("mcp__"):
                            name = "mcp:" + name.split("__")[1] if "__" in name[5:] else name
                        res["tools"][name] = res["tools"].get(name, 0) + 1
                model = msg.get("model")
                if model and model != "<synthetic>" and model not in res["models"]:
                    res["models"].append(model)
                usage = msg.get("usage")
                if not usage:
                    continue
                key = f"{msg.get('id')}:{e.get('requestId')}"
                if msg.get("id") and key in seen:
                    continue  # 하나의 응답이 여러 줄로 나뉘어 기록되는 경우 중복 집계 방지
                seen.add(key)
                u = {
                    "input": usage.get("input_tokens", 0),
                    "output": usage.get("output_tokens", 0),
                    "cache_write": usage.get("cache_creation_input_tokens", 0),
                    "cache_read": usage.get("cache_read_input_tokens", 0),
                }
                add_usage(res["usage"], u)
                day = local_day(ts) if ts else local_day(dt.datetime.now(dt.timezone.utc))
                add_usage(res["usage_by_day"].setdefault(day, empty_usage()), u)
    return res


# ---------------------------------------------------------------------------
# GitHub Contents API
# ---------------------------------------------------------------------------


class GitHubError(RuntimeError):
    def __init__(self, status: int, msg: str):
        super().__init__(f"GitHub API {status}: {msg}")
        self.status = status


def gh_request(method: str, path: str, body: dict | None = None) -> dict:
    api = cfg("ASB_API_URL", "https://api.github.com").rstrip("/")
    req = urllib.request.Request(api + path, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", f"ai-session-board/{VERSION}")
    if token():
        req.add_header("Authorization", f"Bearer {token()}")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("message", "")
        except Exception:
            msg = e.reason
        raise GitHubError(e.code, msg) from None


def repo() -> str:
    r = cfg("ASB_REPO")
    if not r or "/" not in r:
        raise SystemExit("ASB_REPO 가 설정되지 않았습니다. 예: ASB_REPO=your-id/ai-session-board")
    return r


def branch() -> str:
    return cfg("ASB_BRANCH", "main")


def gh_get_file(path: str) -> tuple[dict | None, str | None]:
    try:
        r = gh_request("GET", f"/repos/{repo()}/contents/{path}?ref={branch()}")
    except GitHubError as e:
        if e.status == 404:
            return None, None
        raise
    try:
        content = json.loads(base64.b64decode(r.get("content", "")).decode("utf-8"))
    except Exception:
        content = None
    return content, r.get("sha")


def gh_put_file(path: str, doc: dict, message: str) -> None:
    body = {
        "message": message,
        "content": base64.b64encode((json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode()).decode(),
        "branch": branch(),
    }
    name, email = cfg("ASB_COMMIT_NAME"), cfg("ASB_COMMIT_EMAIL")
    if name and email:
        body["committer"] = body["author"] = {"name": name, "email": email}
    for attempt in range(3):
        _, sha = gh_get_file(path)
        if sha:
            body["sha"] = sha
        else:
            body.pop("sha", None)
        try:
            gh_request("PUT", f"/repos/{repo()}/contents/{path}", body)
            return
        except GitHubError as e:
            if e.status in (409, 422) and attempt < 2:  # sha 충돌 → 다시 읽고 재시도
                time.sleep(1 + attempt)
                continue
            raise


# ---------------------------------------------------------------------------
# 로컬 상태·대기열
# ---------------------------------------------------------------------------


def public_id(agent: str, raw_id: str) -> str:
    return hashlib.sha256(f"{agent}:{raw_id}".encode()).hexdigest()[:12]


def state_path(pid: str) -> Path:
    return home_dir() / "state" / f"{pid}.json"


def load_state(pid: str) -> dict | None:
    p = state_path(pid)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def save_state(pid: str, st: dict) -> None:
    state_path(pid).write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def enqueue(event: dict) -> Path:
    q = home_dir() / "queue"
    f = q / f"{time.time_ns()}-{event.get('event')}-{uuid.uuid4().hex[:6]}.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)
    return f


class Lock:
    def __init__(self, name="flush"):
        self.path = home_dir() / f"{name}.lock"
        self.ok = False

    def __enter__(self):
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.ok = True
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 180:
                        self.path.unlink()  # 오래된 잠금 해제
                        continue
                except FileNotFoundError:
                    continue
                return self
        return self

    def __exit__(self, *a):
        if self.ok:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass


def spawn_flush() -> None:
    args = [sys.executable, str(SCRIPT_PATH), "flush", "--quiet"]
    kw: dict = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(args, **kw)


# ---------------------------------------------------------------------------
# 레코드 생성
# ---------------------------------------------------------------------------


def host_label() -> str:
    return cfg("ASB_HOST_LABEL") or socket.gethostname().split(".")[0]


def record_path(pid: str, started_at: str) -> str:
    d = parse_ts(started_at) or dt.datetime.now(dt.timezone.utc)
    month = d.astimezone(tz()).strftime("%Y-%m")
    return f"{cfg('ASB_DATA_DIR', 'docs/data/sessions').strip('/')}/{month}/{pid}.json"


def display_folder(cwd: str | None) -> str | None:
    """작업 폴더를 공개용으로 바꾼다: 홈 경로는 ~ 로, 민감 패턴은 마스킹, 너무 길면 앞부분 생략."""
    if not cwd:
        return None
    try:
        p = Path(cwd)
        home = Path.home()
        rel = p.relative_to(home)
        text = "~" if str(rel) == "." else str(Path("~") / rel)
    except (ValueError, OSError):
        text = str(cwd)
    # 경로 전체에 redact 를 걸면 긴 경로가 "긴 키 문자열"로 오인되므로 폴더 이름 단위로 검사
    parts = re.split(r"[\\/]", text)
    parts = [redact(x) if x not in ("~", "") else x for x in parts]
    text = "/".join(parts)
    while len(text) > 60 and len(parts) > 1:  # 앞쪽 폴더부터 생략
        parts = parts[1:]
        text = "…/" + "/".join(parts)
    return text if len(text) <= 60 else "…" + text[-59:]


def public_view(st: dict) -> dict:
    """로컬 상태에서 GitHub 에 올릴 공개 레코드를 만든다. 비공개면 내용 필드를 비운다."""
    private = bool(st.get("private"))
    doc = {
        "schema": SCHEMA,
        "id": st["id"],
        "agent": st.get("agent", "claude-code"),
        "host": host_label() if (not private or cfg_bool("ASB_PRIVATE_SHOW_HOST", True)) else None,
        "status": st.get("status", "active"),
        "private": private,
        "started_at": st.get("started_at"),
        "ended_at": st.get("ended_at"),
        "duration_sec": st.get("duration_sec"),
        "end_reason": st.get("end_reason"),
        "usage": st.get("usage") or empty_usage(),
        "usage_by_day": st.get("usage_by_day") or {},
        "models": st.get("models") or [],
        "entry": st.get("entry") or None,
        "platforms": st.get("platforms") or [],
        "user_kind": st.get("user_kind") or "owner",
        "other_users": st.get("other_users") or 0,
        "user_tags": [] if private else (st.get("user_tags") or []),
        "client_version": VERSION,
    }
    if private:
        title = "다른 사용자 세션" if st.get("user_kind") in ("other", "mixed") else "비공개 세션"
        doc |= {"project": None, "folder": None, "title": title, "flow": [], "tools": {}}
    else:
        show = cfg_bool("ASB_SHOW_PROMPTS", True)
        flow = st.get("flow") or []
        maxn = cfg_int("ASB_FLOW_MAX_ITEMS", 12)
        if len(flow) > maxn:  # 처음 2개 + 최근 항목 유지
            flow = flow[:2] + [{"t": None, "text": f"… {len(flow) - maxn} 단계 생략 …"}] + flow[-(maxn - 2):]
        doc |= {
            "project": st.get("project"),
            "folder": display_folder(st.get("cwd")) if cfg_bool("ASB_SHOW_FOLDER", True) else None,
            "title": st.get("title") if show else None,
            "flow": [{"t": f.get("t"), "text": clean_text(f["text"])} for f in flow] if show else [],
            "tools": dict(sorted((st.get("tools") or {}).items(), key=lambda kv: -kv[1])[:12]),
        }
        if doc["title"]:
            doc["title"] = clean_text(doc["title"])
    return doc


def commit_msg(kind: str, doc: dict) -> str:
    who = doc.get("host") or "host"
    what = "private" if doc["private"] else (doc.get("project") or "session")
    if kind == "start":
        return f"🟢 session start · {who} · {what}"
    tok = doc["usage"].get("total", 0)
    return f"⏹ session end · {who} · {what} · {fmt_num(tok)} tokens"


def fmt_num(n: int) -> str:
    for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if n >= div:
            return f"{n / div:.1f}{unit}"
    return str(n)


# ---------------------------------------------------------------------------
# 이벤트 처리
# ---------------------------------------------------------------------------


def process_event(ev: dict) -> None:
    kind = ev["event"]
    if kind == "jobs":
        doc = {"schema": 1, "source": "hermes", "host": host_label(), "synced_at": ev["at"],
               "jobs": ev.get("jobs") or [], "client_version": VERSION}
        gh_put_file(jobs_path(), doc, f"🗓 예약 작업 갱신 · {host_label()} · {len(doc['jobs'])}개")
        (home_dir() / "state" / "jobs.sig").write_text(ev.get("sig", ""), encoding="utf-8")
        log(f"jobs committed ({len(doc['jobs'])})")
        return
    agent = ev.get("agent", "claude-code")
    pid = public_id(agent, ev["session_id"])
    st = load_state(pid)

    if kind == "start":
        if ev.get("source") == "compact" or (st and st.get("status") == "active" and st.get("committed_start")):
            return  # 컨텍스트 압축 등 같은 세션의 재시작은 새로 커밋하지 않음
        if ev.get("private_flag") not in (None, ""):
            private, reason = decide_private(ev.get("cwd"), ev.get("private_flag"))
        else:
            private, reason = decide_private(ev.get("cwd"), None)
        st = st or {}
        st |= {
            "id": pid,
            "agent": agent,
            "raw_session_id": ev["session_id"],
            "cwd": ev.get("cwd"),
            "transcript_path": ev.get("transcript_path"),
            "entry": ev.get("entry") or st.get("entry"),
            "project": ev.get("project") or project_name(ev.get("cwd")),
            "title": ev.get("title") or st.get("title"),
            "status": "active",
            "private": private,
            "private_reason": reason,
            "started_at": st.get("started_at") or ev["at"],
            "flow": st.get("flow") or [],
        }
        st["path"] = st.get("path") or record_path(pid, st["started_at"])
        # 같은 세션을 resume 한 경우 기존 시작 시각을 유지
        remote, _ = gh_get_file(st["path"])
        if remote and remote.get("started_at"):
            st["started_at"] = remote["started_at"]
            if remote.get("private"):
                st["private"], st["private_reason"] = True, "remote"
        save_state(pid, st)
        doc = public_view(st)
        gh_put_file(st["path"], doc, commit_msg("start", doc))
        st["committed_start"] = True
        save_state(pid, st)
        log(f"start committed {pid} private={st['private']}({reason})")

    elif kind == "end":
        st = st or {
            "id": pid,
            "agent": agent,
            "raw_session_id": ev["session_id"],
            "cwd": ev.get("cwd"),
            "entry": ev.get("entry"),
            "project": ev.get("project") or project_name(ev.get("cwd")),
            "flow": [],
        }
        if ev.get("cwd") and not st.get("private_reason"):
            st["private"], st["private_reason"] = decide_private(ev.get("cwd"), ev.get("private_flag"))
        tp = ev.get("transcript_path") or st.get("transcript_path")
        tr = parse_transcript(tp)
        if not tr["prompts"] and not tr["usage"]["total"] and events_path(pid).exists():
            tr = parse_local_events(pid)  # Hermes 등 transcript 가 없는 에이전트
        started = st.get("started_at") or (to_iso(tr["first_ts"]) if tr["first_ts"] else ev["at"])
        st["started_at"] = started
        st["path"] = st.get("path") or record_path(pid, started)

        if tr["prompts"] or tr["usage"]["total"] or tr["tools"]:
            st["flow"] = tr["prompts"] + [f for f in st.get("flow", []) if f.get("manual")]
            if tr["prompts"]:
                st["title"] = st.get("title") or tr["prompts"][0]["text"]
            st["tools"] = tr["tools"]
            st["models"] = tr["models"]
            st["usage"] = tr["usage"]
            st["usage_by_day"] = tr["usage_by_day"]
        manual = ev.get("usage")
        if manual and any(manual.get(k) for k in USAGE_KEYS):
            day = local_day(dt.datetime.now(dt.timezone.utc))
            st.setdefault("usage", empty_usage())
            st.setdefault("usage_by_day", {})
            add_usage(st["usage"], manual)
            add_usage(st["usage_by_day"].setdefault(day, empty_usage()), manual)
        if ev.get("models"):
            st["models"] = list(dict.fromkeys((st.get("models") or []) + ev["models"]))

        if not st.get("title") and st.get("flow"):
            st["title"] = st["flow"][0]["text"]

        if not st.get("committed_start") and not (tr["prompts"] or tr["usage"]["total"] or tr["tools"] or st.get("flow")) \
                and not (ev.get("usage") and any(ev["usage"].get(k) for k in USAGE_KEYS)):
            # 시작 기록도 내용도 없는 종료 (예: Hermes 내부 연결 정리) → 대시보드 잡음이므로 커밋하지 않음
            log(f"end skipped (empty, no start) {pid} reason={ev.get('reason')}")
            state_path(pid).unlink(missing_ok=True)
            events_path(pid).unlink(missing_ok=True)
            return

        users = classify_users(tr.get("who") or [])
        st.update(users)
        if not st.get("entry") and users["platforms"]:
            st["entry"] = users["platforms"][0]
        if users["user_kind"] != "owner" and not st.get("private") \
                and cfg("ASB_OTHERS_VISIBILITY", "private").lower() == "private":
            st["private"], st["private_reason"] = True, "others"

        texts = tr["raw_prompts"] + [f["text"] for f in st.get("flow", [])]
        if not st.get("private") and has_private_tag(texts):
            st["private"], st["private_reason"] = True, "tag"

        ended = ev["at"]
        st["status"] = "ended"
        st["ended_at"] = ended
        st["end_reason"] = ev.get("reason")
        s, e = parse_ts(started), parse_ts(ended)
        st["duration_sec"] = int((e - s).total_seconds()) if s and e else None
        save_state(pid, st)
        doc = public_view(st)
        gh_put_file(st["path"], doc, commit_msg("end", doc))
        log(f"end committed {pid} tokens={doc['usage']['total']} private={doc['private']}")
        # 종료된 세션의 로컬 상태는 보관 폴더로 이동
        done = home_dir() / "state" / "done"
        done.mkdir(exist_ok=True)
        state_path(pid).replace(done / f"{pid}.json")
        if events_path(pid).exists():
            events_path(pid).replace(done / f"{pid}.events.jsonl")
        _cleanup_done(done)


def _cleanup_done(done: Path, days: int = 14) -> None:
    cutoff = time.time() - days * 86400
    for f in done.glob("*.json*"):
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)


def flush(quiet: bool = False) -> int:
    if not token():
        log("flush skipped: token missing")
        if not quiet:
            print("토큰이 없습니다 (.env 의 ASB_GITHUB_TOKEN 확인).", file=sys.stderr)
        return 1
    with Lock() as lk:
        if not lk.ok:
            return 0  # 다른 flush 가 처리 중
        failed = 0
        for f in sorted((home_dir() / "queue").glob("*.json")):
            try:
                ev = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                f.rename(f.with_suffix(".bad"))
                continue
            try:
                process_event(ev)
                f.unlink(missing_ok=True)
                if not quiet:
                    print(f"✓ {ev['event']} {public_id(ev.get('agent', 'claude-code'), ev['session_id'])}")
            except (GitHubError, urllib.error.URLError, OSError, TimeoutError) as e:
                failed += 1
                log(f"flush failed {f.name}: {e}")
                if not quiet:
                    print(f"✗ {f.name}: {e}", file=sys.stderr)
                # 인증·권한 오류가 아니면 다음 기회에 재시도. 같은 세션의 순서를 지키기 위해 여기서 중단
                break
        return 1 if failed else 0


# ---------------------------------------------------------------------------
# Hermes Agent 연동
#   세션 시작(on_session_start)·종료(on_session_finalize/on_session_reset)에만 커밋하고,
#   프롬프트(pre_llm_call)·토큰(post_api_request)·도구(post_tool_call)는 로컬에 누적했다가
#   종료 커밋에 함께 담는다.
# ---------------------------------------------------------------------------

HERMES_EVENTS = [
    "on_session_start",
    "on_session_end",  # 대화 턴마다 실행됨. 예약 작업(cron) 세션의 종료 판정에만 사용
    "on_session_finalize",
    "on_session_reset",
    "pre_llm_call",
    "post_api_request",
    "post_tool_call",
]
HERMES_MARK = "hermes-hook"


LOCAL_PLATFORMS = {"", "cli", "tui", "desktop", "local", "terminal", "acp", "rl"}


def is_owner(platform: str, sender: str) -> bool:
    """ASB_OWNER_IDS 에 있는 ID 이거나 로컬 터미널(cli 등)에서 온 메시지면 본인으로 본다.
    같은 리눅스 계정으로 SSH 접속한 다른 사람의 cli 세션은 구분할 수 없다."""
    p, s = (platform or "").lower(), (sender or "").lower()
    owners = {o.lower() for o in cfg_list("ASB_OWNER_IDS")}
    if s and (s in owners or f"{p}:{s}" in owners):
        return True
    return p in LOCAL_PLATFORMS


def _id_salt() -> bytes:
    f = home_dir() / "id_salt"
    if not f.exists():
        f.write_text(uuid.uuid4().hex + uuid.uuid4().hex, encoding="utf-8")
    return f.read_text(encoding="utf-8").strip().encode()


def user_tag(platform: str, sender: str) -> str:
    """다른 사용자 ID 를 되돌릴 수 없는 짧은 태그로 바꾼다 (기기별 비밀 salt 사용)."""
    import hmac

    return hmac.new(_id_salt(), f"{platform}:{sender}".encode(), hashlib.sha256).hexdigest()[:6]


def classify_users(who: list) -> dict:
    if not who:
        return {"user_kind": "owner", "platforms": [], "other_users": 0, "user_tags": []}
    owners = [w for w in who if is_owner(w[0], w[1])]
    others = [w for w in who if not is_owner(w[0], w[1])]
    kind = "owner" if not others else ("other" if not owners else "mixed")
    return {
        "user_kind": kind,
        "platforms": sorted({w[0] for w in who if w[0]}),
        "other_users": len({tuple(w) for w in others}),
        "user_tags": sorted({user_tag(*w) for w in others}),
    }


def events_path(pid: str) -> Path:
    return home_dir() / "state" / f"{pid}.events.jsonl"


def append_event(pid: str, item: dict) -> None:
    item = {"t": now_iso(), **item}
    # 짧은 한 줄 append 는 프로세스 간에도 줄 단위로 안전하다
    with events_path(pid).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(item, ensure_ascii=False) + "\n")


def _flatten(obj, prefix="") -> dict:
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(_flatten(v, f"{prefix}{k}."))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[prefix[:-1]] = obj
    return out


def normalize_usage(raw) -> dict:
    """Anthropic·OpenAI·OpenRouter 형식, 또는 문자열로 직렬화된 usage 객체를 공통 형식으로 바꾼다."""
    if raw is None:
        return empty_usage()
    flat: dict = {}
    if isinstance(raw, str):
        try:
            flat = _flatten(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            # 예: "CompletionUsage(completion_tokens=12, prompt_tokens=30, prompt_tokens_details=...(cached_tokens=5))"
            for k, v in re.findall(r"['\"]?(\w+)['\"]?\s*[:=]\s*(\d+)", raw):
                flat.setdefault(k, int(v))
    else:
        flat = _flatten(raw)
    short = {}
    for k, v in flat.items():
        short.setdefault(k.split(".")[-1], v)
        short[k] = v

    def pick(*names):
        for n in names:
            if n in short and short[n] is not None:
                return int(short[n])
        return 0

    cache_read = pick("cache_read_input_tokens", "cache_read_tokens", "prompt_tokens_details.cached_tokens",
                      "input_tokens_details.cached_tokens", "cached_tokens")
    cache_write = pick("cache_creation_input_tokens", "cache_write_tokens", "cache_creation_tokens")
    output = pick("output_tokens", "completion_tokens", "output")
    if "input_tokens" in short:  # Anthropic: input_tokens 에 캐시가 포함되지 않음
        inp = pick("input_tokens")
    else:  # OpenAI 계열: prompt_tokens 에 캐시 읽기가 포함됨
        inp = max(pick("prompt_tokens", "input") - cache_read, 0)
    u = {"input": inp, "output": output, "cache_write": cache_write, "cache_read": cache_read}
    if not any(u.values()) and short.get("total_tokens"):
        u["input"] = int(short["total_tokens"])
    u["total"] = sum(u.values())
    return u


def parse_local_events(pid: str) -> dict:
    res = {
        "prompts": [], "raw_prompts": [], "tools": {}, "models": [], "who": [],
        "usage": empty_usage(), "usage_by_day": {}, "first_ts": None, "last_ts": None,
    }
    p = events_path(pid)
    if not p.exists():
        return res
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = parse_ts(e.get("t"))
        if ts:
            res["first_ts"] = res["first_ts"] or ts
            res["last_ts"] = ts
        if e.get("model") and e["model"] not in res["models"]:
            res["models"].append(e["model"])
        kind = e.get("kind")
        if kind == "prompt" and e.get("text"):
            res["raw_prompts"].append(e["text"])
            res["prompts"].append({"t": e.get("t"), "text": e["text"]})
        elif kind == "tool" and e.get("name"):
            res["tools"][e["name"]] = res["tools"].get(e["name"], 0) + 1
        elif kind == "who":
            pair = [e.get("platform") or "", e.get("sender") or ""]
            if pair not in res["who"]:
                res["who"].append(pair)
        elif kind == "usage" and e.get("usage"):
            u = e["usage"]
            add_usage(res["usage"], u)
            day = local_day(ts) if ts else local_day(dt.datetime.now(dt.timezone.utc))
            add_usage(res["usage_by_day"].setdefault(day, empty_usage()), u)
    return res


def _hermes_get(data: dict, extra: dict, *keys):
    for k in keys:
        for src in (data, extra):
            v = src.get(k) if isinstance(src, dict) else None
            if v not in (None, ""):
                return v
    return None


def _hermes_project(cwd: str | None, profile: str | None) -> str:
    name = project_name(cwd)
    if name == "home":
        return "hermes" if not profile or profile == "default" else f"hermes-{profile}"
    return name


def _shape(v, depth=0):
    """디버그용: 값의 형태만 남긴다 (문자열은 앞 24자, 메시지 본문은 길이만)."""
    if isinstance(v, dict):
        return {k: (f"<{len(str(x))}자>" if k in ("user_message", "assistant_response", "result", "content")
                    else _shape(x, depth + 1)) for k, x in list(v.items())[:40]} if depth < 4 else "{…}"
    if isinstance(v, list):
        return [_shape(x, depth + 1) for x in v[:3]] + (["…"] if len(v) > 3 else [])
    if isinstance(v, str):
        return redact(v[:24]) + ("…" if len(v) > 24 else "")
    return v


def debug_payload(data: dict) -> None:
    """실제 Hermes payload 형식을 확인하기 위해 로컬 로그에 형태만 남긴다 (레포에는 올라가지 않음)."""
    try:
        f = home_dir() / "logs" / "hermes-payloads.jsonl"
        if f.exists() and f.stat().st_size > 500_000:
            f.replace(f.with_suffix(".jsonl.1"))
        with f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": now_iso(), "payload": _shape(data)}, ensure_ascii=False) + "\n")
    except Exception:
        pass


# --- Hermes 예약 작업(cron) 목록 → 대시보드 ---


def _first(d: dict, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return None


def _schedule_text(sch) -> str:
    if isinstance(sch, str):
        return sch
    if isinstance(sch, dict):
        v = _first(sch, "display", "expr", "expression", "cron", "text", "raw", "value")
        if v:
            return str(v)
        if sch.get("minutes"):
            return f"every {sch['minutes']}m"
        return " ".join(f"{k}={v}" for k, v in sch.items() if not isinstance(v, (dict, list)))[:60]
    return str(sch or "")


def read_hermes_jobs(home: Path | None = None) -> list[dict] | None:
    """~/.hermes/cron/jobs.json 을 읽어 공개용 요약으로 바꾼다. 프롬프트·전달 대상 ID 는 제외한다."""
    f = (home or hermes_home()) / "cron" / "jobs.json"
    if not f.exists():
        return None
    try:
        raw = json.loads(f.read_text(encoding="utf-8") or "[]")
    except (json.JSONDecodeError, OSError):
        return None
    if isinstance(raw, dict):
        raw = raw.get("jobs") if isinstance(raw.get("jobs"), (list, dict)) else list(raw.values())
    if isinstance(raw, dict):
        raw = [dict(v, id=k) if isinstance(v, dict) else v for k, v in raw.items()]
    jobs = []
    for j in raw or []:
        if not isinstance(j, dict):
            continue
        state = str(_first(j, "state", "status") or "")
        enabled = j.get("enabled")
        if enabled is None:
            enabled = state.lower() not in ("paused", "disabled", "completed", "done")
        deliver = _first(j, "deliver", "delivery")
        if isinstance(deliver, (dict, list)):
            deliver = _first(deliver, "platform", "target") if isinstance(deliver, dict) else ",".join(map(str, deliver))
        err = _first(j, "last_fire_error", "last_error", "last_delivery_error")
        jobs.append({
            "id": hashlib.sha256(str(_first(j, "id", "job_id", "name") or "").encode()).hexdigest()[:8],
            "name": redact(str(_first(j, "name", "title") or "이름 없는 작업"))[:80],
            "schedule": redact(_schedule_text(j.get("schedule")))[:60],
            "timezone": _first(j, "timezone", "tz"),
            "enabled": bool(enabled),
            "state": state or ("active" if enabled else "paused"),
            "next_run_at": _first(j, "next_run_at", "next_run"),
            "last_run_at": _first(j, "last_run_at", "last_run", "last_fired_at"),
            "last_status": _first(j, "last_status", "last_result"),
            "failure_streak": j.get("failure_streak") or 0,
            "last_error": redact(str(err))[:120] if err else None,
            "deliver": str(deliver).split(":")[0] if deliver else None,  # telegram:12345 → telegram
        })
    return jobs


def jobs_path() -> str:
    data_dir = cfg("ASB_DATA_DIR", "docs/data/sessions").strip("/")
    base = data_dir.rsplit("/", 1)[0] if "/" in data_dir else "docs/data"
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", host_label()) or "host"
    return f"{base}/jobs/{safe}.json"


def maybe_enqueue_jobs(force: bool = False) -> bool:
    """예약 작업 목록이 마지막 전송 이후 바뀌었을 때만 전송 대기열에 넣는다 (불필요한 커밋 방지)."""
    if not cfg_bool("ASB_SHOW_JOBS", True):
        return False
    jobs = read_hermes_jobs()
    if jobs is None:
        return False
    # next_run_at 처럼 매번 바뀌는 값 때문에 커밋이 늘지 않도록, 구성과 결과 위주로 비교
    sig_src = [{k: j[k] for k in ("id", "name", "schedule", "enabled", "state", "last_status", "failure_streak", "last_run_at")}
               for j in jobs]
    sig = hashlib.sha256(json.dumps(sig_src, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    marker = home_dir() / "state" / "jobs.sig"
    if not force and marker.exists() and marker.read_text(encoding="utf-8").strip() == sig:
        return False
    enqueue({"event": "jobs", "agent": "hermes", "session_id": "jobs", "jobs": jobs, "sig": sig, "at": now_iso()})
    return True


def cmd_jobs(a) -> int:
    jobs = read_hermes_jobs()
    if jobs is None:
        print(f"Hermes 예약 작업 파일이 없습니다: {hermes_home() / 'cron' / 'jobs.json'}")
        return 1
    for j in jobs:
        mark = "●" if j["enabled"] else "⏸"
        print(f"{mark} {j['name']}  [{j['schedule']}]  다음 {j['next_run_at'] or '-'}  마지막 {j['last_status'] or '-'}")
    if a.sync:
        maybe_enqueue_jobs(force=True)
        return flush(quiet=False)
    return 0


def cmd_hermes_hook(_a) -> int:
    """Hermes shell hook 진입점. 출력 없이 빠르게 끝나야 한다 (실패해도 Hermes 는 계속 진행)."""
    try:
        data = json.loads(sys.stdin.read() or "{}")
        extra = data.get("extra") or {}
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except json.JSONDecodeError:
                extra = {}
        name = data.get("hook_event_name") or ""
        sid = _hermes_get(data, extra, "session_id")
        cwd = data.get("cwd") or os.getcwd()
        profile = data.get("profile")
        if cfg_bool("ASB_DEBUG_HOOKS", True):
            debug_payload(data)
        base = {
            "agent": "hermes",
            "entry": str(_hermes_get(data, extra, "platform", "source") or ""),
            "cwd": cwd,
            "project": _hermes_project(cwd, profile),
            "private_flag": os.environ.get("ASB_PRIVATE"),
            "at": now_iso(),
        }
        queued = False
        if name == "on_session_start" and sid:
            enqueue({"event": "start", "session_id": str(sid), **base})
            queued = True
        elif name == "on_session_finalize" and sid:
            reason = "interrupted" if _hermes_get(data, extra, "interrupted") else (_hermes_get(data, extra, "reason") or "finalize")
            enqueue({"event": "end", "session_id": str(sid), "reason": str(reason), **base})
            queued = True
        elif name == "on_session_end" and sid:
            # cron 은 실행 1회가 세션 1개라서 finalize 가 오지 않을 수 있다 → 턴 종료를 세션 종료로 본다
            st = load_state(public_id("hermes", str(sid))) or {}
            if base["entry"] == "cron" or st.get("entry") == "cron":
                enqueue({"event": "end", "session_id": str(sid), "reason": "cron-done", **base})
                queued = True
        elif name == "on_session_reset":
            old, new = _hermes_get(data, extra, "old_session_id"), _hermes_get(data, extra, "new_session_id")
            if old:
                enqueue({"event": "end", "session_id": str(old), "reason": "reset", **base})
            if new:
                enqueue({"event": "start", "session_id": str(new), **base})
            queued = bool(old or new)
        elif sid and name in ("pre_llm_call", "post_api_request", "post_tool_call"):
            pid = public_id("hermes", str(sid))
            model = _hermes_get(data, extra, "response_model", "model")
            if name == "pre_llm_call":
                msg = _hermes_get(data, extra, "user_message")
                if isinstance(msg, (dict, list)):
                    msg = json.dumps(msg, ensure_ascii=False)
                platform = _hermes_get(data, extra, "platform")
                sender = _hermes_get(data, extra, "sender_id", "user_id")
                if platform or sender:
                    append_event(pid, {"kind": "who", "platform": str(platform or ""), "sender": str(sender or "")})
                if msg and str(msg).strip():
                    append_event(pid, {"kind": "prompt", "text": str(msg).strip()[:2000], "model": model})
            elif name == "post_api_request":
                u = normalize_usage(_hermes_get(data, extra, "usage"))
                if u["total"] or model:
                    append_event(pid, {"kind": "usage", "usage": u, "model": model})
            else:
                tool = _hermes_get(data, extra, "tool_name") or "tool"
                append_event(pid, {"kind": "tool", "name": str(tool)})
        if queued:
            maybe_enqueue_jobs()  # 예약 작업 목록이 바뀌었으면 함께 전송
            spawn_flush()
    except Exception as e:  # noqa: BLE001
        log(f"hermes-hook error: {e!r}")
    return 0


# --- ~/.hermes/config.yaml 편집 (PyYAML 없이, 주석과 기존 설정을 보존) ---


def hermes_home(arg: str | None = None) -> Path:
    return Path(os.path.expanduser(arg or os.environ.get("HERMES_HOME") or "~/.hermes"))


def hermes_hook_cmd() -> str:
    import shlex

    return f"{shlex.quote(sys.executable)} {shlex.quote(str(SCRIPT_PATH))} {HERMES_MARK}"


def _block_range(lines: list[str], idx: int) -> int:
    end = idx + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][:1] in (" ", "\t")):
        end += 1
    while end > idx + 1 and not lines[end - 1].strip():  # 블록 끝의 빈 줄은 블록 밖으로
        end -= 1
    return end


def yaml_add_hooks(text: str, cmd: str, events: list[str]) -> str:
    lines = text.splitlines()
    cmd_q = json.dumps(cmd)
    top = [i for i, l in enumerate(lines) if re.match(r"^hooks\s*:", l)]
    if not top:
        block = ["", "# ai-session-board: 세션 기록 (asb.py install --hermes)", "hooks:"]
        for ev in events:
            block += [f"  {ev}:", f"    - command: {cmd_q}", "      timeout: 15"]
        return (text.rstrip("\n") + "\n" if text.strip() else "") + "\n".join(block).lstrip("\n") + "\n"
    idx = top[0]
    rest = lines[idx].split(":", 1)[1].split("#", 1)[0].strip()
    if rest in ("{}", "null", "~"):
        lines[idx] = "hooks:"
    elif rest:
        raise ValueError("hooks 가 한 줄(flow) 형식이라 자동 병합할 수 없습니다")
    end = _block_range(lines, idx)
    children = [l for l in lines[idx + 1:end] if l.strip() and not l.lstrip().startswith("#")]
    ind = re.match(r"^(\s*)", children[0]).group(1) if children else "  "
    for ev in events:
        end = _block_range(lines, idx)
        key = next((i for i in range(idx + 1, end) if re.match(rf"^{re.escape(ind)}{ev}\s*:", lines[i])), None)
        if key is None:
            lines[end:end] = [f"{ind}{ev}:", f"{ind}  - command: {cmd_q}", f"{ind}    timeout: 15"]
            continue
        val = lines[key].split(":", 1)[1].split("#", 1)[0].strip()
        if val in ("[]", "null", "~"):
            lines[key] = f"{ind}{ev}:"
        elif val:
            raise ValueError(f"hooks.{ev} 가 한 줄 형식이라 자동 병합할 수 없습니다")
        nxt = next((lines[i] for i in range(key + 1, end) if lines[i].strip()), "")
        m = re.match(r"^(\s*)- ", nxt)
        item_ind = m.group(1) if m and len(m.group(1)) >= len(ind) else ind + "  "
        lines[key + 1:key + 1] = [f"{item_ind}- command: {cmd_q}", f"{item_ind}  timeout: 15"]
    return "\n".join(lines) + "\n"


def yaml_remove_hooks(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    skip_ind = None
    for l in lines:
        if skip_ind is not None:
            cur = len(l) - len(l.lstrip())
            if l.strip() and cur > skip_ind and not l.lstrip().startswith("- "):
                continue  # 우리 항목의 timeout 등 하위 줄
            skip_ind = None
        if "- command:" in l and HERMES_MARK in l and "asb.py" in l:
            skip_ind = len(l) - len(l.lstrip())
            continue
        out.append(l)
    # 비어 버린 이벤트 키 제거
    cleaned: list[str] = []
    for i, l in enumerate(out):
        m = re.match(r"^(\s+)(\w+)\s*:\s*$", l)
        if m and m.group(2) in HERMES_EVENTS:
            nxt = next((x for x in out[i + 1:] if x.strip()), "")
            nind = len(nxt) - len(nxt.lstrip())
            is_child = nxt and (nind > len(m.group(1)) or (nind == len(m.group(1)) and nxt.lstrip().startswith("- ")))
            if not is_child:
                continue
        cleaned.append(l)
    # 비어 버린 hooks: 와 우리 주석 제거
    final: list[str] = []
    for i, l in enumerate(cleaned):
        if re.match(r"^hooks\s*:\s*$", l):
            nxt = next((x for x in cleaned[i + 1:] if x.strip()), "")
            if not nxt or not nxt[:1].isspace():
                if final and final[-1].startswith("# ai-session-board"):
                    final.pop()
                continue
        final.append(l)
    return "\n".join(final).rstrip("\n") + "\n"


def hermes_allowlist_add(home: Path, cmd: str, events: list[str]) -> int:
    p = home / "shell-hooks-allowlist.json"
    data = {}
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError:
            return -1
    approvals = data.setdefault("approvals", [])
    have = {(a.get("event"), a.get("command")) for a in approvals if isinstance(a, dict)}
    added = 0
    for ev in events:
        if (ev, cmd) not in have:
            approvals.append({"event": ev, "command": cmd, "approved_at": now_iso()})
            added += 1
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return added


def hermes_allowlist_remove(home: Path) -> None:
    p = home / "shell-hooks-allowlist.json"
    if not p.exists():
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError:
        return
    data["approvals"] = [a for a in data.get("approvals", []) if HERMES_MARK not in str(a.get("command", ""))]
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def install_hermes(a) -> int:
    home = hermes_home(getattr(a, "hermes_home", None))
    cfgp = home / "config.yaml"
    if not home.exists():
        print(f"Hermes 폴더가 없습니다: {home}  (--hermes-home 으로 지정하거나 Hermes 를 먼저 설치하세요)")
        return 1
    cmd = hermes_hook_cmd()
    text = cfgp.read_text(encoding="utf-8") if cfgp.exists() else ""
    text = yaml_remove_hooks(text) if text else text  # 재설치 시 중복 방지
    try:
        new = yaml_add_hooks(text, cmd, HERMES_EVENTS)
    except ValueError as e:
        print(f"✗ 자동 등록 실패: {e}\n  아래 내용을 {cfgp} 의 hooks: 아래에 직접 추가하세요:\n")
        for ev in HERMES_EVENTS:
            print(f"  {ev}:\n    - command: {json.dumps(cmd)}\n      timeout: 15")
        return 1
    if cfgp.exists():
        backup = cfgp.with_name(f"config.yaml.bak-{dt.datetime.now():%Y%m%d%H%M%S}")
        shutil.copy2(cfgp, backup)
        print(f"기존 설정 백업: {backup}")
    cfgp.write_text(new, encoding="utf-8")
    print(f"✓ Hermes hooks 등록 완료: {cfgp}")
    print(f"  이벤트: {', '.join(HERMES_EVENTS)}")
    print(f"  명령: {cmd}")
    if getattr(a, "no_approve", False):
        print("  승인 목록은 건드리지 않았습니다. 첫 'hermes chat' 실행 시 승인 질문에 yes 로 답하세요.")
    else:
        n = hermes_allowlist_add(home, cmd, HERMES_EVENTS)
        if n < 0:
            print("  ! shell-hooks-allowlist.json 을 읽지 못해 승인 등록을 건너뜀 → 첫 실행 시 승인하세요")
        else:
            print(f"  승인 목록(shell-hooks-allowlist.json)에 {n}건 추가 → gateway·cron 에서도 동작")
    print("  확인: hermes hooks list   /   hermes hooks doctor")
    return 0


def uninstall_hermes(a) -> int:
    home = hermes_home(getattr(a, "hermes_home", None))
    cfgp = home / "config.yaml"
    if cfgp.exists():
        shutil.copy2(cfgp, cfgp.with_name(f"config.yaml.bak-{dt.datetime.now():%Y%m%d%H%M%S}"))
        cfgp.write_text(yaml_remove_hooks(cfgp.read_text(encoding="utf-8")), encoding="utf-8")
    hermes_allowlist_remove(home)
    print(f"✓ Hermes hooks 제거 완료: {cfgp}")
    return 0


# ---------------------------------------------------------------------------
# 명령
# ---------------------------------------------------------------------------


def cmd_hook(_args) -> int:
    """Claude Code hook 진입점. 어떤 경우에도 Claude 를 막지 않도록 조용히 종료한다."""
    try:
        data = json.loads(sys.stdin.read() or "{}")
        name = data.get("hook_event_name", "")
        kind = {"SessionStart": "start", "SessionEnd": "end"}.get(name)
        if not kind or not data.get("session_id"):
            return 0
        ev = {
            "event": kind,
            "agent": "claude-code",
            "session_id": data["session_id"],
            "cwd": data.get("cwd") or os.getcwd(),
            "transcript_path": data.get("transcript_path"),
            "source": data.get("source"),
            "reason": data.get("reason"),
            "entry": os.environ.get("CLAUDE_CODE_ENTRYPOINT") or "cli",
            "private_flag": os.environ.get("ASB_PRIVATE"),
            "at": now_iso(),
        }
        enqueue(ev)
        spawn_flush()
    except Exception as e:  # noqa: BLE001
        log(f"hook error: {e!r}")
    return 0


def _cli_event(kind: str, a, session_id: str) -> dict:
    ev = {
        "event": kind,
        "agent": a.agent,
        "session_id": session_id,
        "cwd": a.cwd or os.getcwd(),
        "entry": "run" if getattr(a, "command", None) else "manual",
        "at": now_iso(),
        "private_flag": "1" if getattr(a, "private", False) else ("0" if getattr(a, "public", False) else os.environ.get("ASB_PRIVATE")),
    }
    if getattr(a, "project", None):
        ev["project"] = a.project
    if getattr(a, "title", None):
        ev["title"] = a.title
    return ev


def cmd_start(a) -> int:
    sid = a.session_id or uuid.uuid4().hex
    enqueue(_cli_event("start", a, sid))
    rc = flush(quiet=True)
    print(sid)
    return rc


def cmd_step(a) -> int:
    pid = public_id(a.agent, a.session_id)
    st = load_state(pid)
    if not st:
        print("해당 세션의 로컬 상태가 없습니다 (start 가 먼저 필요).", file=sys.stderr)
        return 1
    st.setdefault("flow", []).append({"t": now_iso(), "text": a.text, "manual": True})
    save_state(pid, st)
    return 0


def cmd_end(a) -> int:
    ev = _cli_event("end", a, a.session_id)
    ev["reason"] = a.reason
    ev["usage"] = {"input": a.input_tokens, "output": a.output_tokens, "cache_write": a.cache_write, "cache_read": a.cache_read}
    if a.model:
        ev["models"] = [a.model]
    enqueue(ev)
    return flush(quiet=False)


def cmd_run(a) -> int:
    if not a.command:
        print("실행할 명령이 없습니다. 예: asb.py run --agent hermes -- hermes chat", file=sys.stderr)
        return 2
    cmd = a.command[1:] if a.command[0] == "--" else a.command
    sid = uuid.uuid4().hex
    enqueue(_cli_event("start", a, sid))
    flush(quiet=True)
    env = os.environ | {"ASB_SESSION_ID": sid, "ASB_AGENT": a.agent}
    try:
        rc = subprocess.call(cmd, env=env)
    except KeyboardInterrupt:
        rc = 130
    a.session_id = sid
    a.reason = f"exit:{rc}"
    a.input_tokens = a.output_tokens = a.cache_write = a.cache_read = 0
    a.model = None
    ev = _cli_event("end", a, sid)
    ev["reason"] = a.reason
    enqueue(ev)
    flush(quiet=True)
    return rc


def claude_settings_path(project: bool) -> Path:
    return (Path.cwd() / ".claude" / "settings.json") if project else (Path.home() / ".claude" / "settings.json")


def _hook_cmd() -> str:
    # Windows 에서도 Git Bash·cmd 양쪽에서 안전하도록 슬래시 경로 사용
    return f'"{Path(sys.executable).as_posix()}" "{SCRIPT_PATH.as_posix()}" hook'


def cmd_install(a) -> int:
    if a.hermes:
        return install_hermes(a)
    p = claude_settings_path(a.project)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
        backup = p.with_name(f"settings.json.bak-{dt.datetime.now():%Y%m%d%H%M%S}")
        shutil.copy2(p, backup)
        print(f"기존 설정 백업: {backup}")
    hooks = data.setdefault("hooks", {})
    for ev in ("SessionStart", "SessionEnd"):
        groups = hooks.setdefault(ev, [])
        groups[:] = [g for g in groups if not any("asb.py" in h.get("command", "") and " hook" in h.get("command", "") for h in g.get("hooks", []))]
        groups.append({"hooks": [{"type": "command", "command": _hook_cmd(), "timeout": 10}]})
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✓ Claude Code hooks 등록 완료: {p}")
    print(f"  명령: {_hook_cmd()}")
    print("  이제 새로 시작하는 모든 Claude Code 세션이 자동 등록됩니다.")
    return 0


def cmd_uninstall(a) -> int:
    if a.hermes:
        return uninstall_hermes(a)
    p = claude_settings_path(a.project)
    if not p.exists():
        print("설정 파일이 없습니다.")
        return 0
    data = json.loads(p.read_text(encoding="utf-8") or "{}")
    for ev in ("SessionStart", "SessionEnd"):
        groups = data.get("hooks", {}).get(ev, [])
        groups[:] = [g for g in groups if not any("asb.py" in h.get("command", "") for h in g.get("hooks", []))]
        if not groups and ev in data.get("hooks", {}):
            del data["hooks"][ev]
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✓ hooks 제거 완료: {p}")
    return 0


def cmd_doctor(_a) -> int:
    ok = True

    def line(good: bool, label: str, detail: str = ""):
        nonlocal ok
        ok &= good
        print(f"{'✓' if good else '✗'} {label}{(' — ' + detail) if detail else ''}")

    line(_ENV_FILE is not None, ".env 파일", str(_ENV_FILE) if _ENV_FILE else "찾지 못함 (.env.example 을 복사하세요)")
    t = token()
    line(bool(t), "GitHub 토큰", (t[:11] + "…" + t[-4:]) if t else "ASB_GITHUB_TOKEN 비어 있음")
    line(bool(cfg("ASB_REPO")), "레포", cfg("ASB_REPO") or "ASB_REPO 비어 있음")
    print(f"• 호스트 표시명: {host_label()}")
    print(f"• 시간대: {cfg('ASB_TIMEZONE', 'Asia/Seoul')}  기본 공개범위: {cfg('ASB_DEFAULT_VISIBILITY', 'public')}")
    print(f"• 비공개 경로: {cfg_list('ASB_PRIVATE_PATHS') or '-'}  태그: {cfg_list('ASB_PRIVATE_TAGS') or ['#비공개', '#private']}")
    print(f"• 현재 폴더 판정: {'비공개' if decide_private(os.getcwd(), os.environ.get('ASB_PRIVATE'))[0] else '공개'} ({decide_private(os.getcwd(), os.environ.get('ASB_PRIVATE'))[1]})")
    if t and cfg("ASB_REPO"):
        try:
            r = gh_request("GET", f"/repos/{repo()}")
            line(True, "레포 접근", f"{r.get('full_name')} ({'public' if not r.get('private') else 'private'})")
            perms = r.get("permissions") or {}
            if perms:
                line(bool(perms.get("push")), "쓰기 권한", "Contents: Read and write 필요" if not perms.get("push") else "OK")
            try:
                gh_request("GET", f"/repos/{repo()}/branches/{branch()}")
                line(True, "브랜치", branch())
            except GitHubError as e:
                line(False, "브랜치", f"{branch()} 없음 ({e})")
        except GitHubError as e:
            line(False, "레포 접근", str(e))
        except urllib.error.URLError as e:
            line(False, "네트워크", str(e))
    s = claude_settings_path(False)
    installed = s.exists() and "asb.py" in s.read_text(encoding="utf-8")
    hcfg = hermes_home() / "config.yaml"
    h_installed = hcfg.exists() and HERMES_MARK in hcfg.read_text(encoding="utf-8")
    if installed or not hcfg.exists():
        line(installed, "Claude Code hooks", str(s) if installed else f"미설치 → {Path(sys.executable).name} asb.py install")
    else:
        print(f"• Claude Code hooks: 미설치 (Claude Code 를 쓰면 {Path(sys.executable).name} asb.py install)")
    if hcfg.exists():
        n = len(re.findall(re.escape(HERMES_MARK), hcfg.read_text(encoding="utf-8")))
        line(h_installed, "Hermes hooks", f"{hcfg} ({n}/{len(HERMES_EVENTS)} 이벤트)" if h_installed
             else f"미설치 → {Path(sys.executable).name} asb.py install --hermes")
    q = list((home_dir() / "queue").glob("*.json"))
    line(not q, "전송 대기열", f"{len(q)}건 대기 중 → python3 asb.py flush" if q else "비어 있음")
    return 0 if ok else 1


def cmd_status(a) -> int:
    if getattr(a, "senders", False):
        seen: dict = {}
        for f in sorted((home_dir() / "state").rglob("*.events.jsonl")):
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("kind") == "who":
                    k = (e.get("platform") or "", e.get("sender") or "")
                    seen[k] = e.get("t") or ""
        if not seen:
            print("기록된 발신자가 없습니다. Hermes 로 대화한 뒤 다시 확인하세요 (최근 14일 이내 세션).")
            return 0
        print("최근 Hermes 발신자 (이 기기에만 저장된 원본 ID)")
        for (p, snd), t in sorted(seen.items(), key=lambda kv: kv[1], reverse=True):
            mark = "본인" if is_owner(p, snd) else "다른 사용자"
            print(f"  {p or '-':10s} {snd or '-':24s} {mark:6s} 마지막 {t}")
        print("\n본인 ID 는 .env 의 ASB_OWNER_IDS 에 추가하세요. 예: ASB_OWNER_IDS=telegram:12345678")
        return 0
    return _status()


def _status() -> int:
    act = sorted((home_dir() / "state").glob("*.json"))
    print(f"진행 중(로컬) 세션 {len(act)}개")
    for f in act:
        st = json.loads(f.read_text(encoding="utf-8"))
        flag = "🔒" if st.get("private") else "  "
        print(f" {flag} {st['id']}  {st.get('project')}  {st.get('started_at')}  start커밋={'O' if st.get('committed_start') else 'X'}")
    q = sorted((home_dir() / "queue").glob("*.json"))
    print(f"전송 대기열 {len(q)}건")
    for f in q:
        print("  ", f.name)
    return 0


def main(argv=None) -> int:
    load_env()
    ap = argparse.ArgumentParser(prog="asb.py", description="AI Session Board client")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("hook", help="Claude Code hook 진입점 (stdin JSON)").set_defaults(fn=cmd_hook)
    sub.add_parser(HERMES_MARK, help="Hermes shell hook 진입점 (stdin JSON)").set_defaults(fn=cmd_hermes_hook)
    p = sub.add_parser("flush", help="전송 대기열 처리")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(fn=lambda a: flush(a.quiet))

    def common(p, need_id=False):
        p.add_argument("--agent", default=os.environ.get("ASB_AGENT", "agent"), help="에이전트 이름 (예: hermes, codex)")
        p.add_argument("--project", help="프로젝트 이름 (기본: 현재 git 폴더명)")
        p.add_argument("--title", help="작업 제목")
        p.add_argument("--cwd", help="작업 폴더 (기본: 현재 폴더)")
        p.add_argument("--private", action="store_true", help="비공개 세션으로 기록")
        p.add_argument("--public", action="store_true", help="공개 세션으로 기록")
        if need_id:
            p.add_argument("--session-id", default=os.environ.get("ASB_SESSION_ID"), required=not os.environ.get("ASB_SESSION_ID"))

    p = sub.add_parser("start", help="세션 시작 (세션 ID 출력)")
    common(p)
    p.add_argument("--session-id")
    p.set_defaults(fn=cmd_start)

    p = sub.add_parser("step", help="진행 단계 기록 (로컬만, 종료 시 함께 커밋)")
    p.add_argument("text")
    p.add_argument("--agent", default=os.environ.get("ASB_AGENT", "agent"))
    p.add_argument("--session-id", default=os.environ.get("ASB_SESSION_ID"), required=not os.environ.get("ASB_SESSION_ID"))
    p.set_defaults(fn=cmd_step)

    p = sub.add_parser("end", help="세션 종료")
    common(p, need_id=True)
    p.add_argument("--reason", default="done")
    p.add_argument("--input-tokens", type=int, default=0)
    p.add_argument("--output-tokens", type=int, default=0)
    p.add_argument("--cache-read", type=int, default=0)
    p.add_argument("--cache-write", type=int, default=0)
    p.add_argument("--model")
    p.set_defaults(fn=cmd_end)

    p = sub.add_parser("run", help="명령을 세션으로 감싸 실행: run --agent hermes -- <cmd>")
    common(p)
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_run)

    for name, fn, h in (("install", cmd_install, "Claude Code hooks 등록"), ("uninstall", cmd_uninstall, "hooks 제거")):
        p = sub.add_parser(name, help=h)
        p.add_argument("--project", action="store_true", help="현재 폴더의 .claude/settings.json 에 적용")
        p.add_argument("--hermes", action="store_true", help="Claude Code 대신 Hermes Agent(~/.hermes/config.yaml)에 적용")
        p.add_argument("--hermes-home", help="Hermes 설정 폴더 (기본: $HERMES_HOME 또는 ~/.hermes)")
        p.add_argument("--no-approve", action="store_true", help="Hermes 승인 목록을 수정하지 않음 (첫 실행 시 직접 승인)")
        p.set_defaults(fn=fn)
    p = sub.add_parser("jobs", help="Hermes 예약 작업 목록 (--sync: 대시보드로 전송)")
    p.add_argument("--sync", action="store_true")
    p.set_defaults(fn=cmd_jobs)
    sub.add_parser("doctor", help="설정 점검").set_defaults(fn=cmd_doctor)
    p = sub.add_parser("status", help="로컬 상태 확인")
    p.add_argument("--senders", action="store_true", help="Hermes 발신자 목록 (ASB_OWNER_IDS 설정용)")
    p.set_defaults(fn=cmd_status)

    a = ap.parse_args(argv)
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
