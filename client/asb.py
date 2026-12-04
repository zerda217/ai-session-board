#!/usr/bin/env python3
"""
ai-session-board client (asb.py)

여러 환경(서버·PC·노트북)에서 실행되는 AI 세션을 GitHub 레포에 기록한다.
- 세션 시작/종료 시점에만 커밋한다 (GitHub Contents API, git clone 불필요).
- 모든 설정은 .env 에서 읽는다 (환경 변수가 .env 보다 우선).
- 표준 라이브러리만 사용한다 (pip 설치 불필요, Python 3.9+).

사용법 요약:
  python3 asb.py install          # Claude Code hooks 자동 등록
  python3 asb.py doctor           # 토큰·레포·설정 점검
  python3 asb.py hook             # (Claude Code 가 호출) stdin 의 hook 이벤트 처리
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

VERSION = "1.0.0"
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
        "client_version": VERSION,
    }
    if private:
        doc |= {"project": None, "title": "비공개 세션", "flow": [], "tools": {}}
    else:
        show = cfg_bool("ASB_SHOW_PROMPTS", True)
        flow = st.get("flow") or []
        maxn = cfg_int("ASB_FLOW_MAX_ITEMS", 12)
        if len(flow) > maxn:  # 처음 2개 + 최근 항목 유지
            flow = flow[:2] + [{"t": None, "text": f"… {len(flow) - maxn} 단계 생략 …"}] + flow[-(maxn - 2):]
        doc |= {
            "project": st.get("project"),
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
            "project": ev.get("project") or project_name(ev.get("cwd")),
            "flow": [],
        }
        if ev.get("cwd") and not st.get("private_reason"):
            st["private"], st["private_reason"] = decide_private(ev.get("cwd"), ev.get("private_flag"))
        tp = ev.get("transcript_path") or st.get("transcript_path")
        tr = parse_transcript(tp)
        started = st.get("started_at") or (to_iso(tr["first_ts"]) if tr["first_ts"] else ev["at"])
        st["started_at"] = started
        st["path"] = st.get("path") or record_path(pid, started)

        if tr["prompts"]:
            st["flow"] = tr["prompts"] + [f for f in st.get("flow", []) if f.get("manual")]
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
        _cleanup_done(done)


def _cleanup_done(done: Path, days: int = 14) -> None:
    cutoff = time.time() - days * 86400
    for f in done.glob("*.json"):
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
    line(installed, "Claude Code hooks", str(s) if installed else "미설치 → python3 asb.py install")
    q = list((home_dir() / "queue").glob("*.json"))
    line(not q, "전송 대기열", f"{len(q)}건 대기 중 → python3 asb.py flush" if q else "비어 있음")
    return 0 if ok else 1


def cmd_status(_a) -> int:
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
        p.set_defaults(fn=fn)
    sub.add_parser("doctor", help="설정 점검").set_defaults(fn=cmd_doctor)
    sub.add_parser("status", help="로컬 상태 확인").set_defaults(fn=cmd_status)

    a = ap.parse_args(argv)
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
