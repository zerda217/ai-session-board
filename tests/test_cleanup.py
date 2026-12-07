"""scripts/cleanup_sessions.py 테스트."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (경로 설정)
import cleanup_sessions as cs

NOW = dt.datetime(2026, 12, 7, 19, 0, tzinfo=dt.timezone.utc)


def doc(**kw):
    base = {"id": "x", "status": "ended", "started_at": "2026-12-07T10:00:00Z",
            "usage": {"total": 0}, "flow": [], "tools": {}, "title": None}
    base.update(kw)
    return base


class TestIsEmpty(unittest.TestCase):
    def test_empty_end_only_session(self):
        self.assertTrue(cs.is_empty(doc(), NOW, 1))

    def test_keeps_sessions_with_content(self):
        self.assertFalse(cs.is_empty(doc(usage={"total": 5}), NOW, 1))
        self.assertFalse(cs.is_empty(doc(flow=[{"text": "요청"}]), NOW, 1))
        self.assertFalse(cs.is_empty(doc(tools={"Bash": 1}), NOW, 1))
        self.assertFalse(cs.is_empty(doc(title="대시보드 테스트"), NOW, 1))

    def test_keeps_active_and_recent(self):
        self.assertFalse(cs.is_empty(doc(status="active"), NOW, 1))
        self.assertFalse(cs.is_empty(doc(started_at="2026-12-07T18:30:00Z"), NOW, 1))

    def test_private_session_title_is_content(self):
        # 비공개 세션은 제목이 "비공개 세션"이라 사용량이 0이어도 보존된다
        self.assertFalse(cs.is_empty(doc(private=True, title="비공개 세션"), NOW, 1))

    def test_find_empty_in_dir(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "2026-12"
            p.mkdir()
            (p / "a.json").write_text(json.dumps(doc()), encoding="utf-8")
            (p / "b.json").write_text(json.dumps(doc(usage={"total": 3})), encoding="utf-8")
            (p / "c.json").write_text("{broken", encoding="utf-8")
            self.assertEqual([f.name for f in cs.find_empty(Path(d), NOW, 1)], ["a.json"])


if __name__ == "__main__":
    unittest.main()
