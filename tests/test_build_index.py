"""scripts/build_index.py 집계 테스트."""
import datetime as dt
import unittest

import helpers  # noqa: F401  (경로 설정)
import build_index


def sess(i, started, status="ended", usage=10, private=False, project="p"):
    day = started.astimezone(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d")
    u = {"input": usage, "output": 0, "cache_write": 0, "cache_read": 0, "total": usage}
    return {"id": f"s{i}", "started_at": started.isoformat().replace("+00:00", "Z"), "status": status,
            "private": private, "project": None if private else project, "host": "h", "agent": "a",
            "usage": u, "usage_by_day": {day: u}}


class TestBuild(unittest.TestCase):
    def test_aggregates_and_stale(self):
        now = dt.datetime(2026, 12, 7, 5, 0, tzinfo=dt.timezone.utc)
        rows = [
            sess(1, now - dt.timedelta(hours=1), usage=100),
            sess(2, now - dt.timedelta(hours=30), status="active"),  # 오래된 active → stale
            sess(3, now - dt.timedelta(hours=2), usage=5, private=True),
        ]
        idx = build_index.build(rows, now)
        self.assertEqual(idx["totals"]["sessions"], 3)
        self.assertEqual(idx["totals"]["usage"]["total"], 115)
        self.assertEqual({s["id"]: s["status"] for s in idx["sessions"]}["s2"], "stale")
        self.assertIn(build_index.PRIVATE_KEY, idx["projects"])
        self.assertEqual(idx["sessions"][0]["id"], "s1")  # 최신순

    def test_demo_generation(self):
        now = dt.datetime.now(dt.timezone.utc)
        demo = build_index.build(build_index.demo_sessions(now), now)
        self.assertGreater(demo["totals"]["sessions"], 10)


if __name__ == "__main__":
    unittest.main()
