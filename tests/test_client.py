"""client/asb.py 단위 테스트 (표준 라이브러리 unittest 만 사용)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from helpers import EnvPatch, asb


class TestEnvParsing(unittest.TestCase):
    def test_parse_env_file_handles_bom_quotes_comments(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".env"
            f.write_bytes("﻿A=1\nB=\"two words\"  \nC=val  # 주석\n# skip\nexport D='x'\n".encode("utf-8"))
            env = asb._parse_env_file(f)
        self.assertEqual(env, {"A": "1", "B": "two words", "C": "val", "D": "x"})


class TestRedaction(unittest.TestCase):
    def test_secrets_are_masked(self):
        text = "token=ghp_abcdefghijklmnopqrstuvwxyz123456 mail me@corp.com ip 10.0.0.12 key sk-ant-abcdefghijklmnop1234"
        out = asb.redact(text)
        for leaked in ("ghp_", "me@corp.com", "10.0.0.12", "sk-ant-"):
            self.assertNotIn(leaked, out)

    def test_clean_text_truncates(self):
        with EnvPatch(ASB_PROMPT_MAX_CHARS="10"):
            self.assertEqual(len(asb.clean_text("가" * 50)), 10)


class TestPrivacy(unittest.TestCase):
    def test_marker_and_paths(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "work" / "secret"
            proj.mkdir(parents=True)
            self.assertEqual(asb.decide_private(str(proj), None), (False, "default"))
            with EnvPatch(ASB_PRIVATE_PATHS=str(Path(d) / "work")):
                self.assertEqual(asb.decide_private(str(proj), None), (True, "path"))
            (proj / ".asb-private").touch()
            self.assertEqual(asb.decide_private(str(proj), None), (True, "marker"))
            self.assertEqual(asb.decide_private(str(proj), "0"), (False, "env"))

    def test_default_private_machine(self):
        with EnvPatch(ASB_DEFAULT_VISIBILITY="private"):
            self.assertTrue(asb.decide_private(tempfile.gettempdir(), None)[0])

    def test_private_tag(self):
        self.assertTrue(asb.has_private_tag(["이건 #비공개 작업"]))
        self.assertFalse(asb.has_private_tag(["평범한 작업"]))

    def test_public_view_hides_private_content(self):
        st = {"id": "x", "private": True, "project": "secret", "title": "고객사 작업",
              "flow": [{"t": None, "text": "민감"}], "tools": {"Bash": 3}, "user_kind": "owner"}
        doc = asb.public_view(st)
        self.assertIsNone(doc["project"])
        self.assertEqual(doc["title"], "비공개 세션")
        self.assertEqual(doc["flow"], [])
        self.assertEqual(doc["tools"], {})


class TestSessionDisplay(unittest.TestCase):
    """이슈 #2: 세션 카드에 폴더·기능(실행 경로)·모델 표시"""

    def test_display_folder(self):
        home = Path.home()
        self.assertEqual(asb.display_folder(str(home)), "~")
        self.assertEqual(asb.display_folder(str(home / "dev" / "proj")), "~/dev/proj")
        self.assertIn("[redacted]", asb.display_folder("/data/10.0.0.1/x"))
        long = asb.display_folder(str(home / ("a" * 30) / ("b" * 30) / "leaf"))
        self.assertTrue(long.startswith("…/") and long.endswith("/leaf") and len(long) <= 60)
        self.assertIsNone(asb.display_folder(None))

    def test_public_view_includes_entry_folder_models(self):
        st = {"id": "x", "private": False, "project": "proj", "cwd": str(Path.home() / "dev" / "proj"),
              "entry": "telegram", "models": ["claude-sonnet-5"], "flow": [], "tools": {}}
        doc = asb.public_view(st)
        self.assertEqual((doc["folder"], doc["entry"], doc["models"]), ("~/dev/proj", "telegram", ["claude-sonnet-5"]))

    def test_private_hides_folder(self):
        st = {"id": "x", "private": True, "project": "secret", "cwd": "/srv/secret", "entry": "cli"}
        doc = asb.public_view(st)
        self.assertIsNone(doc["folder"])
        self.assertIsNone(doc["project"])

    def test_folder_can_be_disabled(self):
        with EnvPatch(ASB_SHOW_FOLDER="false"):
            doc = asb.public_view({"id": "x", "private": False, "cwd": "/srv/p", "flow": [], "tools": {}})
        self.assertIsNone(doc["folder"])


class TestTranscript(unittest.TestCase):
    def test_usage_dedup_and_prompts(self):
        lines = [
            {"type": "user", "isMeta": True, "timestamp": "2026-12-03T00:00:00Z", "message": {"content": "meta"}},
            {"type": "user", "timestamp": "2026-12-03T00:01:00Z", "message": {"content": "첫 요청"}},
            {"type": "assistant", "timestamp": "2026-12-03T00:02:00Z", "requestId": "r1",
             "message": {"id": "m1", "model": "m", "content": [{"type": "text"}],
                         "usage": {"input_tokens": 10, "output_tokens": 5}}},
            {"type": "assistant", "timestamp": "2026-12-03T00:02:00Z", "requestId": "r1",
             "message": {"id": "m1", "model": "m", "content": [{"type": "tool_use", "name": "Bash"}],
                         "usage": {"input_tokens": 10, "output_tokens": 5}}},
            {"type": "user", "timestamp": "2026-12-03T00:03:00Z", "message": {"content": [{"type": "tool_result"}]}},
            {"type": "user", "timestamp": "2026-12-03T00:04:00Z",
             "message": {"content": "<command-name>/review</command-name>"}},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(x, ensure_ascii=False) for x in lines))
        try:
            tr = asb.parse_transcript(fh.name)
        finally:
            os.unlink(fh.name)
        self.assertEqual(tr["usage"]["total"], 15)  # 같은 응답이 두 줄로 나뉘어도 한 번만 집계
        self.assertEqual([p["text"] for p in tr["prompts"]], ["첫 요청", "/review"])
        self.assertEqual(tr["tools"], {"Bash": 1})
        self.assertEqual(list(tr["usage_by_day"]), ["2026-12-03"])


class TestHermesUsage(unittest.TestCase):
    def test_anthropic_dict(self):
        u = asb.normalize_usage({"input_tokens": 100, "output_tokens": 20,
                                 "cache_read_input_tokens": 300, "cache_creation_input_tokens": 40})
        self.assertEqual(u, {"input": 100, "output": 20, "cache_write": 40, "cache_read": 300, "total": 460})

    def test_openai_dict_subtracts_cached(self):
        u = asb.normalize_usage({"prompt_tokens": 1000, "completion_tokens": 50,
                                 "prompt_tokens_details": {"cached_tokens": 400}})
        self.assertEqual((u["input"], u["cache_read"], u["output"]), (600, 400, 50))

    def test_stringified_object(self):
        u = asb.normalize_usage("CompletionUsage(completion_tokens=12, prompt_tokens=30, "
                                "prompt_tokens_details=PromptTokensDetails(cached_tokens=5))")
        self.assertEqual((u["input"], u["output"], u["cache_read"]), (25, 12, 5))

    def test_none(self):
        self.assertEqual(asb.normalize_usage(None)["total"], 0)


class TestHermesUsers(unittest.TestCase):
    def test_owner_classification(self):
        with EnvPatch(ASB_OWNER_IDS="telegram:111"):
            self.assertTrue(asb.is_owner("cli", ""))
            self.assertTrue(asb.is_owner("telegram", "111"))
            self.assertFalse(asb.is_owner("telegram", "999"))
            self.assertEqual(asb.classify_users([["telegram", "111"]])["user_kind"], "owner")
            self.assertEqual(asb.classify_users([["telegram", "999"]])["user_kind"], "other")
            mixed = asb.classify_users([["telegram", "111"], ["telegram", "555"]])
            self.assertEqual((mixed["user_kind"], mixed["other_users"]), ("mixed", 1))

    def test_user_tag_is_not_raw_id(self):
        tag = asb.user_tag("telegram", "123456789")
        self.assertEqual(len(tag), 6)
        self.assertNotIn("123456789", tag)


class TestHermesYaml(unittest.TestCase):
    CMD = "/usr/bin/python3 /home/me/.ai-session-board/client/asb.py hermes-hook"

    def _roundtrip(self, text):
        added = asb.yaml_add_hooks(text, self.CMD, asb.HERMES_EVENTS)
        self.assertEqual(added.count("hermes-hook"), len(asb.HERMES_EVENTS))
        again = asb.yaml_add_hooks(asb.yaml_remove_hooks(added), self.CMD, asb.HERMES_EVENTS)
        self.assertEqual(again.count("hermes-hook"), len(asb.HERMES_EVENTS))  # 재설치해도 중복 없음
        return added, asb.yaml_remove_hooks(added)

    def test_no_hooks_section_keeps_comments(self):
        text = "model:\n  default: x  # 내 주석\n"
        added, removed = self._roundtrip(text)
        self.assertIn("# 내 주석", added)
        self.assertEqual(removed.strip(), text.strip())

    def test_existing_hooks_preserved(self):
        text = "hooks:\n  pre_tool_call:\n    - command: block.sh\n      timeout: 10\nother: 1\n"
        added, removed = self._roundtrip(text)
        self.assertIn("block.sh", added)
        self.assertEqual(removed.strip(), text.strip())

    def test_flow_style_is_rejected(self):
        with self.assertRaises(ValueError):
            asb.yaml_add_hooks("hooks: {pre_tool_call: []}\n", self.CMD, asb.HERMES_EVENTS)


class TestCronName(unittest.TestCase):
    def test_hermes_cron_prefix_default(self):
        from pathlib import Path as P

        script = (P(__file__).resolve().parent.parent / "hermes" / "setup-cron.sh").read_text(encoding="utf-8")
        self.assertIn('ASB_CRON_PREFIX:-[HANA]', script)


if __name__ == "__main__":
    unittest.main()
