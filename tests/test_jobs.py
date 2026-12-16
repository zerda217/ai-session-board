"""예약 작업 수집·집계와 cron 세션 종료 처리 테스트."""
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import EnvPatch, asb
import build_index


class TestReadHermesJobs(unittest.TestCase):
    def _write(self, data):
        d = tempfile.mkdtemp()
        (Path(d) / "cron").mkdir()
        (Path(d) / "cron" / "jobs.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return Path(d)

    def test_list_format_hides_prompt_and_delivery_target(self):
        home = self._write([{"id": "abc123", "name": "[HANA] ai-session-board 이슈 처리", "prompt": "비밀 프롬프트",
                             "schedule": {"display": "every 1h"}, "enabled": True, "deliver": "telegram:987654321",
                             "next_run_at": "2026-12-17T01:00:00Z", "last_status": "ok", "failure_streak": 0}])
        jobs = asb.read_hermes_jobs(home)
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual((j["name"], j["schedule"], j["deliver"], j["enabled"]),
                         ("[HANA] ai-session-board 이슈 처리", "every 1h", "telegram", True))
        dump = json.dumps(jobs, ensure_ascii=False)
        self.assertNotIn("비밀 프롬프트", dump)
        self.assertNotIn("987654321", dump)
        self.assertNotIn("abc123", dump)  # 원본 id 대신 해시

    def test_dict_format_and_paused(self):
        home = self._write({"jobs": [{"id": "x", "name": "작업", "schedule": "0 9 * * 1-5", "state": "paused"}]})
        j = asb.read_hermes_jobs(home)[0]
        self.assertFalse(j["enabled"])
        self.assertEqual(j["schedule"], "0 9 * * 1-5")

    def test_missing_file(self):
        self.assertIsNone(asb.read_hermes_jobs(Path(tempfile.mkdtemp())))

    def test_jobs_only_enqueued_when_changed(self):
        home = self._write([{"id": "a", "name": "작업", "schedule": "every 1h", "next_run_at": "2026-12-17T01:00:00Z"}])
        with EnvPatch(HERMES_HOME=str(home)), mock.patch.object(asb, "enqueue") as enq:
            self.assertTrue(asb.maybe_enqueue_jobs())
            (asb.home_dir() / "state" / "jobs.sig").write_text(enq.call_args[0][0]["sig"], encoding="utf-8")
            # next_run_at 만 바뀌면 커밋하지 않음
            (home / "cron" / "jobs.json").write_text(json.dumps(
                [{"id": "a", "name": "작업", "schedule": "every 1h", "next_run_at": "2026-12-17T02:00:00Z"}]), encoding="utf-8")
            self.assertFalse(asb.maybe_enqueue_jobs())
            # 결과가 바뀌면 커밋
            (home / "cron" / "jobs.json").write_text(json.dumps(
                [{"id": "a", "name": "작업", "schedule": "every 1h", "last_status": "error"}]), encoding="utf-8")
            self.assertTrue(asb.maybe_enqueue_jobs())
        (asb.home_dir() / "state" / "jobs.sig").unlink(missing_ok=True)


class TestCronSessionEnd(unittest.TestCase):
    def _hook(self, payload):
        with mock.patch.object(asb, "enqueue") as enq, mock.patch.object(asb, "spawn_flush"), \
                mock.patch.object(asb, "maybe_enqueue_jobs"), mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
            asb.cmd_hermes_hook(None)
        return [c[0][0] for c in enq.call_args_list]

    def test_cron_turn_end_closes_session(self):
        evs = self._hook({"hook_event_name": "on_session_end", "session_id": "c1", "cwd": "/x",
                          "extra": {"platform": "cron"}})
        self.assertEqual([(e["event"], e["reason"]) for e in evs], [("end", "cron-done")])

    def test_normal_turn_end_is_ignored(self):
        evs = self._hook({"hook_event_name": "on_session_end", "session_id": "t1", "cwd": "/x",
                          "extra": {"platform": "tui"}})
        self.assertEqual(evs, [])

    def test_on_session_end_is_registered(self):
        self.assertIn("on_session_end", asb.HERMES_EVENTS)


class TestJobAggregation(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.timezone.utc)

    def test_cron_next(self):
        self.assertEqual(build_index.cron_next("0 19 * * *", self.NOW), dt.datetime(2026, 12, 16, 19, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(build_index.cron_next("17 * * * *", self.NOW), dt.datetime(2026, 12, 16, 15, 17, tzinfo=dt.timezone.utc))
        self.assertEqual(build_index.cron_next("*/30 9-10 * * 1-5", self.NOW).weekday(), 3)  # 다음 평일(목) 09:00
        self.assertIsNone(build_index.cron_next("bad expr", self.NOW))

    def test_health_and_merge(self):
        root = Path(tempfile.mkdtemp())
        data = root / "docs" / "data"
        (data / "sessions").mkdir(parents=True)
        (data / "jobs").mkdir()
        (data / "jobs" / "wsl.json").write_text(json.dumps({"host": "wsl-hermes", "jobs": [
            {"name": "밀린 작업", "enabled": True, "next_run_at": "2026-12-16T12:00:00Z", "last_status": "ok"},
            {"name": "정상 작업", "enabled": True, "next_run_at": "2026-12-16T16:00:00Z", "last_status": "ok"},
            {"name": "멈춘 작업", "enabled": False, "next_run_at": None},
        ]}), encoding="utf-8")
        (data / "actions.json").write_text(json.dumps({"jobs": [
            {"source": "actions", "name": "[HANA] 빈 세션 정리", "crons": ["0 19 * * *"], "enabled": True,
             "last_status": "failure"}]}), encoding="utf-8")
        jobs = build_index.load_jobs(root, data / "sessions", self.NOW)
        health = {j["name"]: j["health"] for j in jobs}
        self.assertEqual(health, {"밀린 작업": "overdue", "정상 작업": "ok", "멈춘 작업": "paused", "[HANA] 빈 세션 정리": "failed"})
        self.assertEqual(jobs[0]["name"], "밀린 작업")  # 문제 있는 작업이 먼저
        self.assertEqual(next(j for j in jobs if j["source"] == "actions")["next_run_at"], "2026-12-16T19:00:00Z")

    def test_workflow_schedule_parsing(self):
        import fetch_actions

        name, crons = fetch_actions.workflow_schedules(Path(__file__).resolve().parent.parent / ".github" / "workflows" / "cleanup.yml")
        self.assertEqual((name, crons), ("[HANA] 빈 세션 정리", ["0 19 * * *"]))


if __name__ == "__main__":
    unittest.main()
