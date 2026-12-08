"""세션 시작→종료 전체 흐름 테스트. GitHub API 는 메모리 속 가짜 저장소로 대체한다."""
import json
import os
import unittest
from unittest import mock

from helpers import EnvPatch, asb


class FakeRepo:
    def __init__(self):
        self.files, self.commits = {}, []

    def get(self, path):
        doc = self.files.get(path)
        return (json.loads(json.dumps(doc)), str(len(self.commits))) if doc else (None, None)

    def put(self, path, doc, message):
        self.files[path] = json.loads(json.dumps(doc))
        self.commits.append(message)


class TestSessionFlow(unittest.TestCase):
    def setUp(self):
        self.repo = FakeRepo()
        self.p1 = mock.patch.object(asb, "gh_get_file", side_effect=self.repo.get)
        self.p2 = mock.patch.object(asb, "gh_put_file", side_effect=self.repo.put)
        self.p1.start()
        self.p2.start()
        self.env = EnvPatch(ASB_REPO="me/board", ASB_HOST_LABEL="test-host")
        self.env.__enter__()

    def tearDown(self):
        self.p1.stop()
        self.p2.stop()
        self.env.__exit__()

    def _ev(self, kind, sid, **kw):
        return {"event": kind, "agent": "hermes", "session_id": sid, "cwd": os.getcwd(),
                "project": "proj", "at": asb.now_iso(), **kw}

    def test_hermes_session_commits_only_start_and_end(self):
        asb.process_event(self._ev("start", "s1"))
        pid = asb.public_id("hermes", "s1")
        asb.append_event(pid, {"kind": "who", "platform": "cli", "sender": ""})
        asb.append_event(pid, {"kind": "prompt", "text": "대본 3개 작성", "model": "m"})
        asb.append_event(pid, {"kind": "usage", "usage": asb.normalize_usage({"input_tokens": 7, "output_tokens": 3})})
        asb.append_event(pid, {"kind": "tool", "name": "terminal"})
        self.assertEqual(len(self.repo.commits), 1)  # 진행 중 이벤트는 커밋하지 않음
        asb.process_event(self._ev("end", "s1", reason="finalize"))
        self.assertEqual(len(self.repo.commits), 2)
        doc = next(iter(self.repo.files.values()))
        self.assertEqual((doc["status"], doc["title"], doc["usage"]["total"], doc["tools"]),
                         ("ended", "대본 3개 작성", 10, {"terminal": 1}))
        self.assertEqual(doc["entry"], "cli")  # 실행 경로가 기록됨 (이슈 #2)
        self.assertEqual(doc["models"], ["m"])

    def test_empty_end_without_start_is_skipped(self):
        asb.process_event(self._ev("end", "ghost", reason="ws_orphan_reap"))
        self.assertEqual(self.repo.commits, [])

    def test_other_user_session_becomes_private(self):
        with EnvPatch(ASB_OWNER_IDS="telegram:111"):
            asb.process_event(self._ev("start", "s2"))
            pid = asb.public_id("hermes", "s2")
            asb.append_event(pid, {"kind": "who", "platform": "telegram", "sender": "999"})
            asb.append_event(pid, {"kind": "prompt", "text": "남의 개인 질문"})
            asb.process_event(self._ev("end", "s2"))
        doc = next(iter(self.repo.files.values()))
        self.assertTrue(doc["private"])
        self.assertEqual(doc["title"], "다른 사용자 세션")
        self.assertNotIn("999", json.dumps(doc))
        self.assertNotIn("남의 개인 질문", json.dumps(doc, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
