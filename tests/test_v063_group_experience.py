"""Regression tests for v0.6.3 group chat experience fixes:
- P0-1: 5-hop tool calling, final-hop stop-tool reminder, and DeepSeek raw `<｜DSML｜...>` leak stripping + recovery.
- P0-2: Unsolicited group file uploads (.mp4/etc.) stay silent; woken unreadable group files reply without `@nickname`.
- P1-1: Native WeChat `<type>5</type>` share cards reply directly as Dafeiyu (no repeated card dump / `🐟 大肥鱼：` prefix),
        while plain text URLs keep parsed card summaries.
- P1-2: Group meme gate tuned to 5 turns / 300s / 38% RNG (covered jointly with test_meme_frequency_gate.py).
- P1-3: Active continuation ignores pre-reply queued messages (`msg_recv_ts < last_bot_ts`) and bare system emoji (`[捂脸]`).
- P2: Voice ASR exception logs exception type name, repeat machine skips work check-ins (`已签`/`收到`),
      fact dedup merges near-duplicate group facts, and broadened `member_summary` judge rule.
"""
from __future__ import annotations

import base64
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from components.event_listeners import diana_features as df  # noqa: E402
from components.event_listeners import whale_listener as wl  # noqa: E402
from components.whale_core import mood_memory as mm  # noqa: E402

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _make_event_ctx(
    *,
    launcher_type: str,
    launcher_id: str,
    sender_id: str,
    text: str,
    sender_name: str = "测试群友",
    query_id: str = "q_v063",
    is_at: bool = False,
):
    chain = MessageChain([Plain(text=text)])
    ev = SimpleNamespace(
        launcher_type=launcher_type,
        launcher_id=launcher_id,
        sender_id=sender_id,
        sender_name=sender_name,
        source_platform_object={"sender_name": sender_name, "is_at": is_at},
        message_chain=chain,
        query_id=query_id,
        bot_uuid="bot-v063",
        reply_message_chain=None,
    )
    ctx = SimpleNamespace(
        event=ev,
        query=ev,
        query_id=query_id,
        _prevented=False,
    )
    ctx.prevent_default = lambda: setattr(ctx, "_prevented", True)
    ctx.is_prevented_default = lambda: bool(ctx._prevented)
    ctx.get_bot_uuid = AsyncMock(return_value="bot-v063")
    return ctx


class V063GroupExperienceTests(unittest.IsolatedAsyncioTestCase):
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
            patch.object(df, "resolve_user_display_name", AsyncMock(return_value="测试群友")),
            patch.object(df, "refresh_dynamic_bot_names", AsyncMock()),
        ]
        for p in self._patches:
            p.start()
        self.listener = wl.WhaleListener()
        self.listener._save_persistent_state = lambda: None
        self.listener._state["enabled"] = True
        self.listener._state["enabled_groups"] = []
        self.listener._state["voice_reply_enabled"] = False
        self.listener._state["meme_enabled"] = True
        cfg_dict = {
            "deepseek_api_key": "sk-test",
            "deepseek_base_url": "https://api.deepseek.com",
            "deepseek_model": "deepseek-flash",
            "siliconflow_api_key": "sf-test",
            "target_bot_uuid": "",
            "owner_ids": "wxid_owner",
        }
        self.listener.plugin = type("P", (), {"get_config": lambda _s: dict(cfg_dict)})()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmpdir.cleanup()

    def _patch(self, obj, attr, *args, **kwargs):
        p = patch.object(obj, attr, *args, **kwargs)
        self._patches.append(p)
        return p.start()

    def _patch_httpx(self, handler):
        transport = httpx.MockTransport(handler)
        self._patch(
            httpx,
            "AsyncClient",
            side_effect=lambda *a, **kw: _REAL_ASYNC_CLIENT(transport=transport),
        )

    def test_dsml_detection_and_stripping_preserves_code_blocks(self):
        raw_truncated = (
            '<｜｜DSML｜｜ calls>\n'
            '<｜｜DSML｜｜ invoke name="read_webpage">\n'
            '<｜｜DSML｜｜ parameter name="url">https://example.com</｜｜DSML｜｜ parameter>'
        )
        self.assertTrue(df._has_leaked_dsml(raw_truncated))
        self.assertEqual(df._strip_leaked_tags_and_media_echo(raw_truncated), "")

        raw_mixed = (
            "查到了结果如下\n"
            "<｜DSML｜function_calls><｜DSML｜invoke name=\"web_search\"/></｜DSML｜function_calls>\n"
            "```xml\n<｜DSML｜demo>keep_inside_code</｜DSML｜demo>\n```"
        )
        self.assertTrue(df._has_leaked_dsml(raw_mixed))
        cleaned = df._strip_leaked_tags_and_media_echo(raw_mixed)
        self.assertIn("查到了结果如下", cleaned)
        self.assertNotIn("function_calls", cleaned)
        self.assertIn("<｜DSML｜demo>keep_inside_code</｜DSML｜demo>", cleaned)

        only_code = "```\n<｜DSML｜calls>\n```"
        self.assertFalse(df._has_leaked_dsml(only_code))

    async def test_tool_loop_supports_up_to_5_hops_and_injects_final_hop_stop_reminder(self):
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        self._patch(df, "search_web_parallel", AsyncMock(return_value="结果片段"))
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())

        reqs: list[dict] = []

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                idx = len(reqs)
                reqs.append(body)
                if idx < 5:
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "message": {
                                        "role": "assistant",
                                        "content": "",
                                        "tool_calls": [
                                            {
                                                "id": f"call_h{idx}",
                                                "type": "function",
                                                "function": {
                                                    "name": "web_search",
                                                    "arguments": json.dumps({"queries": [f"查询{idx}"]}),
                                                },
                                            }
                                        ],
                                    }
                                }
                            ],
                            "usage": {"total_tokens": 20},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "五轮查完啦，全部整理好了"}}],
                        "usage": {"total_tokens": 25},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        ev = _make_event_ctx(
            launcher_type="person",
            launcher_id="wxid_h5",
            sender_id="wxid_h5",
            text="帮我查一下全部 9 个地方的负责人名单",
            query_id="q_h5",
        )
        await self.listener._handle_chat(ev, is_group=False)

        # Initial request + 5 post-tool requests = 6 completions total
        self.assertEqual(len(reqs), 6)
        # Requests 0..4 (initial + hops 0..3) carry tools; final request 5 (after hop 4) omits tools
        for i in range(5):
            self.assertTrue(bool(reqs[i].get("tools")), f"req[{i}] should carry tools")
        self.assertNotIn("tools", reqs[5])
        last_tool_msg = [m for m in reqs[5]["messages"] if m.get("role") == "tool"][-1]
        self.assertIn("工具调用次数已达上限", str(last_tool_msg.get("content")))
        self.assertIn("DSML", str(last_tool_msg.get("content")))
        reply_mock.assert_awaited()
        self.assertEqual(reply_mock.await_args.args[1], "五轮查完啦，全部整理好了")

    async def test_leaked_dsml_triggers_no_tools_recovery_completion(self):
        gid = "9001@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))
        send_mock = self._patch(self.listener, "_send_unified_bubbles", AsyncMock())

        reqs: list[dict] = []

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                idx = len(reqs)
                reqs.append(body)
                if idx == 0:
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "message": {
                                        "role": "assistant",
                                        "content": '<｜｜DSML｜｜ calls>\n<｜｜DSML｜｜ invoke name="read_webpage">',
                                    }
                                }
                            ],
                            "usage": {"total_tokens": 18},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "查到了，名单按公开资料给你整理在这"}}],
                        "usage": {"total_tokens": 22},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_u1",
            text="@大肥鱼 帮我查一下名单",
            query_id="q_dsml",
            is_at=True,
        )
        await self.listener._handle_chat(ev, is_group=True)

        self.assertEqual(len(reqs), 2)
        self.assertNotIn("tools", reqs[1])
        send_mock.assert_awaited()
        sent_bubbles = send_mock.await_args.kwargs.get("bubbles") or []
        self.assertTrue(sent_bubbles)
        self.assertNotIn("DSML", " ".join(sent_bubbles))
        self.assertIn("整理在这", " ".join(sent_bubbles))

    async def test_unsolicited_group_mp4_file_is_ignored_silently(self):
        gid = "9002@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())
        group_no_at_mock = self._patch(self.listener, "_reply_group_no_at", AsyncMock())
        unified_mock = self._patch(self.listener, "_send_unified_bubbles", AsyncMock())
        self._patch(df, "evaluate_group_interject", AsyncMock(return_value=(False, "", "", 0)))

        mp4_xml = (
            '<?xml version="1.0"?><msg><appmsg appid="wx123">'
            "<title>我的2026修道报告.mp4</title><type>6</type>"
            "<appattach><fileext>mp4</fileext></appattach></appmsg></msg>"
        )
        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_u2",
            text=mp4_xml,
            query_id="q_mp4_silent",
            is_at=False,
        )
        await self.listener._handle_chat(ev, is_group=True)

        reply_mock.assert_not_awaited()
        group_no_at_mock.assert_not_awaited()
        unified_mock.assert_not_awaited()

    async def test_woken_group_unreadable_file_replies_without_at_prefix(self):
        gid = "9003@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())
        group_no_at_mock = self._patch(self.listener, "_reply_group_no_at", AsyncMock())

        mp4_xml = (
            '<?xml version="1.0"?><msg><appmsg appid="wx123">'
            "<title>演示视频.mp4</title><type>6</type>"
            "<appattach><fileext>mp4</fileext></appattach></appmsg></msg>"
        )
        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_u3",
            text=mp4_xml,
            query_id="q_mp4_woken",
            is_at=True,
        )
        await self.listener._handle_chat(ev, is_group=True)

        reply_mock.assert_not_awaited()
        group_no_at_mock.assert_awaited_once()
        sent_text = group_no_at_mock.await_args.args[2]
        self.assertIn("演示视频.mp4", sent_text)
        self.assertFalse(sent_text.startswith("@"))

    async def test_native_wechat_share_card_replies_directly_without_card_echo_or_bot_prefix(self):
        gid = "9004@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))
        send_mock = self._patch(self.listener, "_send_unified_bubbles", AsyncMock())

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "30万98平还带精装 一平三千出头 这价听着比我零食预算划算多了",
                                }
                            }
                        ],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        card_xml = (
            '<?xml version="1.0"?><msg><appmsg>'
            "<title>帝景首府</title>"
            "<des>30万 | 98m² | 住宅</des>"
            "<type>5</type>"
            "<url>https://propertyshare.example.com/house/123</url>"
            "</appmsg></msg>"
        )
        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_u4",
            text=card_xml,
            query_id="q_card_clean",
        )
        await self.listener._handle_chat(ev, is_group=True)

        send_mock.assert_awaited()
        sent_text = " ".join(send_mock.await_args.kwargs.get("bubbles") or [])
        self.assertEqual(sent_text, "30万98平还带精装 一平三千出头 这价听着比我零食预算划算多了")
        self.assertNotIn("【微信分享卡片】", sent_text)
        self.assertNotIn("━━━━━━━━━━━━━━", sent_text)
        self.assertNotIn("🐟 大肥鱼：", sent_text)
        self.assertIsNone(send_mock.await_args.kwargs.get("image_b64"))

    async def test_plain_url_keeps_parsed_card_summary_and_comment(self):
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        self._patch(
            df,
            "extract_and_parse_link",
            AsyncMock(return_value=("📺 【B站视频】测试视频标题\n📌 UP主：测试UP", None)),
        )
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "这视频看着还挺有意思"}}],
                        "usage": {"total_tokens": 15},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        ev = _make_event_ctx(
            launcher_type="person",
            launcher_id="wxid_url",
            sender_id="wxid_url",
            text="https://www.bilibili.com/video/BV1234567890",
            query_id="q_plain_url",
        )
        await self.listener._handle_chat(ev, is_group=False)

        reply_mock.assert_awaited()
        sent_text = reply_mock.await_args.args[1]
        self.assertIn("📺 【B站视频】测试视频标题", sent_text)
        self.assertIn("🐟 大肥鱼：这视频看着还挺有意思", sent_text)

    def test_continuation_blocks_stale_pre_reply_message_and_bare_system_emoji(self):
        gid = "9005@chatroom"
        skey = f"bot-v063:group:{gid}"
        self.listener._state["enabled_groups"] = [gid]
        now = time.time()
        self.listener._group_active_conv[skey] = {
            "last_bot_ts": now,
            "last_bot_reply": "我脾气可比机器人大多了",
            "last_speaker_id": "wxid_u5",
            "active_speakers": {"wxid_u5"},
            "quiet_speakers": set(),
        }
        # 1) Bare system emoji -> blocked
        self.assertFalse(
            self.listener._should_check_active_continuation(
                gid, "wxid_u5", None, "[捂脸]", None, session_key=skey, msg_recv_ts=now + 1.0
            )
        )
        self.assertFalse(
            self.listener._should_check_active_continuation(
                gid, "wxid_u5", None, "[旺柴][捂脸]", None, session_key=skey, msg_recv_ts=now + 1.0
            )
        )
        # 2) Pre-reply queued message (arrived 1.2s BEFORE bot replied) -> blocked
        self.assertFalse(
            self.listener._should_check_active_continuation(
                gid, "wxid_u5", None, "真的是个机器人", None, session_key=skey, msg_recv_ts=now - 1.2
            )
        )
        # 3) Real follow-up message after bot replied -> allowed
        self.assertTrue(
            self.listener._should_check_active_continuation(
                gid, "wxid_u5", None, "真的是个机器人", None, session_key=skey, msg_recv_ts=now + 1.0
            )
        )

    def test_repeat_machine_skips_work_checkin_words_and_dedup_facts_merges_similar(self):
        for word in ("已签", "收到", "好的", "OK", "ok", "1", "+1"):
            self.assertFalse(df.is_repeatable_plain_text(None, word), f"{word} should not be repeated")
        self.assertTrue(df.is_repeatable_plain_text(None, "哈哈哈哈笑死我了"))

        facts: list[str] = ["群友会叫大肥鱼「胖鱼」，大肥鱼会拿酸笋威胁"]
        mm._add_dedup_fact(facts, "群友常叫大肥鱼「胖鱼」，大肥鱼总拿酸笋威胁")
        self.assertEqual(len(facts), 1)

    async def test_voice_exception_logs_exception_type_and_member_summary_prompt(self):
        def raise_timeout(_req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("")

        self._patch_httpx(raise_timeout)
        self._patch(df, "transcribe_audio_via_deepseek", AsyncMock(return_value=""))
        fake_b64 = base64.b64encode(b"ID3test").decode("ascii")
        xml = f'<msg><voicemsg voicelength="3000" audio_b64="{fake_b64}"/></msg>'
        with self.assertLogs("components.whale_core.media_parsers", level="WARNING") as cm:
            await self.listener._transcribe_incoming_voice(xml)
        self.assertTrue(any("ReadTimeout" in ln for ln in cm.output), f"Expected ReadTimeout in {cm.output}")
        self.assertIn("常聊的话题/领域", mm.GROUP_MOOD_JUDGE_SYSTEM)


if __name__ == "__main__":
    unittest.main()
