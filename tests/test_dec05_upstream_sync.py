"""Regression tests for Dec 5 upstream sync (v0.5.6):
- SuInk/Diana #1708: ignore URLs, bare domains, emails, file paths, and ASCII word-interior
  substrings when evaluating group wake / explicit @ / unmute triggers
- SuInk/Diana #1779: detect lookalike/duplicate group nicknames across distinct accounts
  (case/fullwidth/whitespace variants) and inject `【同名提醒】` strictly into `<turn-context>`
  (never Tier-1 `system_prompt`, preserving Prefix-Cache byte stability)
- SuInk/Diana #1718: prevent enumerated/question-numbered lines (`1)`, `(1)`, `①`, `一、`,
  `A.`, `第1题`) from being split into multiple spam bubbles
- SuInk/Diana #1724 + #1742: casual chat naturalness, no-fence-sitting, anti-template, and
  long-term memory restraint rules in persona prompts
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from langbot_plugin.api.entities.builtin.platform.message import MessageChain, Plain

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from components.event_listeners import diana_features as df  # noqa: E402
from components.event_listeners import whale_listener as wl  # noqa: E402
from components.whale_core import commands as cmd_mod  # noqa: E402

_REAL_ASYNC_CLIENT = httpx.AsyncClient


class WakeUrlPathGuardTests(unittest.TestCase):
    """SuInk/Diana #1708: URLs, domains, emails, file paths, and substrings never wake the bot."""

    def test_strip_urls_emails_and_paths_masks_noise_without_eating_real_mentions(self):
        self.assertEqual(cmd_mod._strip_urls_emails_and_paths_for_wake("https://github.com/a251231/free"), "")
        self.assertEqual(cmd_mod._strip_urls_emails_and_paths_for_wake("github.com/suink/free"), "")
        self.assertEqual(cmd_mod._strip_urls_emails_and_paths_for_wake("alice@free.com"), "")
        self.assertEqual(cmd_mod._strip_urls_emails_and_paths_for_wake("free.py"), "")
        self.assertEqual(cmd_mod._strip_urls_emails_and_paths_for_wake(r"C:\app\free\main.py"), "")
        self.assertEqual(
            cmd_mod._strip_urls_emails_and_paths_for_wake("@Free 看看 https://github.com/a251231/whale_persona_plugin"),
            "@Free 看看",
        )

    def test_group_wake_and_explicit_at_ignore_urls_domains_emails_paths_and_substrings(self):
        fake_names = ("Free", "wxid_bot_demo", "大肥鱼")
        false_positives = [
            "https://github.com/a251231/free",
            "https://example.com/大肥鱼",
            "github.com/suink/free",
            "free.dev",
            "alice@free.com",
            "contact bot@大肥鱼.com",
            "free.py",
            "src/free/index.ts",
            r"C:\wcf_service\free.log",
            "carefree",
            "freeway 挺顺的",
        ]
        true_positives = [
            "@Free 帮我看下 https://github.com/a251231/whale_persona_plugin",
            "Free 帮我看下这个报错",
            "大肥鱼 看看 github.com/a251231/free",
            "大肥鱼？",
        ]
        with patch.object(df, "get_dynamic_bot_names", return_value=fake_names):
            for text in false_positives:
                with self.subTest(false_pos=text):
                    self.assertFalse(wl.WhaleListener._is_group_woken(None, text, {}))
                    self.assertFalse(wl.WhaleListener._is_explicit_at_wake(None, text, {}))
                    self.assertFalse(wl.WhaleListener._is_explicit_unmute_wake(None, text, {}))

            for text in true_positives:
                with self.subTest(true_pos=text):
                    self.assertTrue(wl.WhaleListener._is_group_woken(None, text, {}))
                    self.assertTrue(wl.WhaleListener._is_explicit_unmute_wake(None, text, {}))

            # Explicit @ mention outside email still triggers _is_explicit_at_wake
            self.assertTrue(wl.WhaleListener._is_explicit_at_wake(None, "快看 @Free 来了", {}))
            self.assertFalse(wl.WhaleListener._is_explicit_at_wake(None, "发邮件给 test@Free", {}))


class SpeakerLookalikeNoticeTests(unittest.IsolatedAsyncioTestCase):
    """SuInk/Diana #1779: lookalike group speaker detection and `<turn-context>` reminder."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        tmp = Path(self._tmpdir.name)
        self._patches = [
            patch.object(wl, "STATE_FILE", str(tmp / "state.json")),
            patch.object(wl, "STATE_BACKUP_FILE", str(tmp / "state.bak.json")),
            patch.object(wl, "SECRETS_FILE", str(tmp / "secrets.json")),
            patch.object(wl, "SECRETS_BACKUP_FILE", str(tmp / "secrets.bak.json")),
            patch.object(df, "STOLEN_MEMES_FILE", str(tmp / "stolen.json")),
            patch.object(df, "STOLEN_MEMES_BACKUP_FILE", str(tmp / "stolen.bak.json")),
        ]
        for p in self._patches:
            p.start()
        self.listener = wl.WhaleListener()
        self.listener._state["enabled"] = True
        self.listener._state["enabled_groups"] = ["room-lookalike"]
        self.listener._state["group_chat_enabled"] = True
        cfg = {"deepseek_api_key": "k-test", "deepseek_model": "deepseek-flash", "owner_ids": "wxid_owner"}
        self.listener.plugin = type(
            "_P",
            (),
            {"config": cfg, "get_config": lambda _self: cfg, "send_message": AsyncMock(return_value=None)},
        )()

    def tearDown(self):
        try:
            if getattr(self.listener, "_save_debounce_handle", None):
                self.listener._save_debounce_handle.cancel()
        except Exception:
            pass
        for p in reversed(self._patches):
            p.stop()
        self._tmpdir.cleanup()

    def test_normalize_lookalike_nickname_folds_case_fullwidth_and_punctuation(self):
        self.assertEqual(df.normalize_lookalike_nickname("Alice"), "alice")
        self.assertEqual(df.normalize_lookalike_nickname("aLiCe"), "alice")
        self.assertEqual(df.normalize_lookalike_nickname("Ａｌｉｃｅ "), "alice")
        self.assertEqual(df.normalize_lookalike_nickname("Alice·"), "alice")
        self.assertEqual(df.normalize_lookalike_nickname("wxid_123456"), "")
        self.assertEqual(df.normalize_lookalike_nickname("群友"), "")

    def test_build_speaker_lookalike_notice_detects_collisions_without_leaking_wxid(self):
        # Collision via member_map (case + fullwidth variants)
        notice = df.build_speaker_lookalike_notice(
            "wxid_alice_1",
            "Alice",
            {"wxid_alice_1": "Alice", "wxid_alice_2": "ａＬｉＣｅ", "wxid_bob": "Bob"},
        )
        self.assertIn("【同名提醒】", notice)
        self.assertIn("Alice", notice)
        self.assertIn("ａＬｉＣｅ", notice)
        self.assertNotIn("wxid_alice_1", notice)
        self.assertNotIn("wxid_alice_2", notice)

        # Collision discovered via group_impressions when member_map is incomplete
        notice_imp = df.build_speaker_lookalike_notice(
            "wxid_alice_1",
            "Alice",
            {"wxid_alice_1": "Alice"},
            group_impressions={"wxid_alice_3": {"name": "alice", "tags": ["夜猫子"]}},
        )
        self.assertIn("【同名提醒】", notice_imp)
        self.assertNotIn("wxid_alice_3", notice_imp)

        # No collision when all other nicknames are distinct
        self.assertEqual(
            df.build_speaker_lookalike_notice(
                "wxid_alice_1",
                "Alice",
                {"wxid_alice_1": "Alice", "wxid_bob": "Bob"},
            ),
            "",
        )

    async def test_group_chat_injects_lookalike_notice_into_turn_context_only(self):
        self.listener._resolve_bot_uuid = AsyncMock(return_value="bot-A")
        self.listener._save_persistent_state = lambda: None
        self.listener._async_post_turn_judge = AsyncMock(return_value=None)
        self.listener._async_post_group_turn_judge = AsyncMock(return_value=None)

        captured_payloads: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/chat/completions"):
                captured_payloads.append(json.loads(request.content.decode("utf-8")))
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "收到啦"}}], "usage": {"total_tokens": 12}},
                )
            return httpx.Response(200, json={"is_available": True, "balance_infos": [{"total_balance": "50.00"}]})

        def _mk_ctx(text: str, sender_id: str):
            return SimpleNamespace(
                event=SimpleNamespace(
                    message_chain=MessageChain([Plain(text=text)]),
                    sender_id=sender_id,
                    launcher_id="room-lookalike",
                    source_platform_object={},
                    reply_message_chain=None,
                ),
                reply=AsyncMock(),
                query_id=None,
                is_prevented_default=lambda: False,
                prevent_default=lambda: None,
            )

        member_map = {"wxid_a1": "Alice", "wxid_a2": "ａｌｉｃｅ", "wxid_bob": "Bob"}
        with (
            patch.object(
                httpx,
                "AsyncClient",
                side_effect=lambda **kw: _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kw),
            ),
            patch.object(df, "get_cached_group_member_map", return_value=member_map),
            patch.object(df, "get_cached_group_member_names", return_value=["Alice", "ａｌｉｃｅ", "Bob"]),
            patch.object(df, "refresh_dynamic_bot_names", AsyncMock(return_value=None)),
            patch.object(df, "send_wcf_text_or_image", AsyncMock(return_value=True)),
        ):
            with patch.object(df, "resolve_user_display_name", AsyncMock(return_value="Alice")):
                await self.listener._handle_chat(_mk_ctx("大肥鱼 你好呀", "wxid_a1"), is_group=True)
            with patch.object(df, "resolve_user_display_name", AsyncMock(return_value="Bob")):
                await self.listener._handle_chat(_mk_ctx("大肥鱼 我也来打招呼", "wxid_bob"), is_group=True)

        self.assertEqual(len(captured_payloads), 2)
        # Tier-1 system prompt must stay byte-identical across speakers (Prefix-Cache preserved!)
        self.assertEqual(captured_payloads[0]["messages"][0]["content"], captured_payloads[1]["messages"][0]["content"])
        self.assertNotIn("【同名提醒】", captured_payloads[0]["messages"][0]["content"])
        # Alice's turn gets 【同名提醒】 in <turn-context>; Bob's turn does not
        self.assertIn("【同名提醒】", captured_payloads[0]["messages"][-1]["content"])
        self.assertNotIn("【同名提醒】", captured_payloads[1]["messages"][-1]["content"])


class EnumeratedListBubbleGuardTests(unittest.TestCase):
    """SuInk/Diana #1718: question/list numbered lines must not be split into multi-bubble spam."""

    def test_enumerated_and_question_number_lines_stay_single_bubble(self):
        list_replies = [
            "1) 先检查配置文件是否齐全\n2) 再重新运行回归测试",
            "(1) 方案一更省内存\n(2) 方案二延迟更低",
            "（1）先重启网关服务\n（2）再确认微信挂载状态",
            "① 先看日志尾部报错\n② 再核对超时设置",
            "一、排查计划任务超时\n二、确认后台刷屏告警",
            "A. 选左边那个更划算\nB. 选右边那个更稳妥",
            "第1题 选A就行\n第2题 选C更准确",
        ]
        for raw in list_replies:
            with self.subTest(raw=raw):
                self.assertEqual(wl.WhaleListener._split_reply_bubbles(raw), [raw])

        # Normal 2-line casual chat (no list prefix) still splits cleanly
        self.assertEqual(
            wl.WhaleListener._split_reply_bubbles("今天加班真是累死我了\n一会去吃顿火锅吧"),
            ["今天加班真是累死我了", "一会去吃顿火锅吧"],
        )


class CasualNaturalnessAndMemoryRestraintTests(unittest.TestCase):
    """SuInk/Diana #1724 + #1742: naturalness, no fence-sitting, memory restraint."""

    def test_persona_prompts_include_naturalness_restraint_and_anti_fence_sitting_rules(self):
        self.assertIn("不两头端水", wl.LIVE_PERSONA_BASE)
        self.assertIn("自曝 AI 能力限制", wl.LIVE_PERSONA_BASE)
        self.assertIn("固定两行模板", wl.LIVE_PERSONA_BASE)
        self.assertIn("长期记忆仅供背景拿捏熟悉度", wl.LIVE_PERSONA_BASE)

        self.assertIn("不两头端水", wl.SWEET_PERSONA_BASE)
        self.assertIn("长期记忆仅供背景拿捏熟悉度", wl.SWEET_PERSONA_BASE)


if __name__ == "__main__":
    unittest.main()
