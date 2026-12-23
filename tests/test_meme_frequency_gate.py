"""Regression tests for v0.6.2 unified meme delivery gate & frequency control:
- Single shared gate across main chat, group active continuation, and group proactive interject.
- Group policy (6 turns / 300s / 12% RNG) vs private policy (5 turns / 180s / 15% RNG).
- Strict `force_meme` whitelist (only sticker-in, explicit meme request, or temper outburst;
  voluntary `send_meme` tool calls no longer bypass RNG).
- Honest tool feedback when `send_meme` is RNG-suppressed, blocking text `[表情: ...]` fallback
  in the same turn while avoiding double RNG roll when approved.
- Cooldown-aware prompt injection (`meme_allowed=False`) for group continuation & interject.
"""
from __future__ import annotations

import json
import random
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

_REAL_ASYNC_CLIENT = httpx.AsyncClient
_TINY_GIF_B64 = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"


def _make_event_ctx(
    *,
    launcher_type: str,
    launcher_id: str,
    sender_id: str,
    text: str,
    sender_name: str = "测试群友",
    query_id: str = "q_meme",
):
    chain = MessageChain([Plain(text=text)])
    ev = SimpleNamespace(
        launcher_type=launcher_type,
        launcher_id=launcher_id,
        sender_id=sender_id,
        sender_name=sender_name,
        source_platform_object={"sender_name": sender_name},
        message_chain=chain,
        query_id=query_id,
        bot_uuid="bot-meme",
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
    ctx.get_bot_uuid = AsyncMock(return_value="bot-meme")
    return ctx


class MemeFrequencyGateTests(unittest.IsolatedAsyncioTestCase):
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
        self.listener._memes_b64 = {"干饭": _TINY_GIF_B64, "得意": _TINY_GIF_B64}
        cfg_dict = {
            "deepseek_api_key": "sk-test",
            "deepseek_base_url": "https://api.deepseek.com",
            "deepseek_model": "deepseek-flash",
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

    def test_meme_gate_policy_and_unified_cooldown_rules(self):
        self.assertEqual(df.get_meme_gate_policy(True), (6, 300, 0.12))
        self.assertEqual(df.get_meme_gate_policy(False), (5, 180, 0.15))

        now = 1_700_000_500
        # 1) Group: blocked at 200s (< 300s) or 4 turns (< 6)
        st = {"turnsSinceMeme": 10, "lastMemeAt": now - 200}
        self.assertFalse(df.is_meme_cooldown_ready(st, now_ts=now, is_group=True))
        res = df.apply_meme_delivery_gate(
            st, _TINY_GIF_B64, now_ts=now, is_group=True, meme_enabled=True, rng_val=0.01
        )
        self.assertIsNone(res)
        self.assertEqual(st["turnsSinceMeme"], 11)

        # 2) Group: passes when >=6 turns, >=300s, rng < 0.12 -> resets counter & timestamp
        st2 = {"turnsSinceMeme": 5, "lastMemeAt": now - 300}
        self.assertTrue(df.is_meme_cooldown_ready(st2, now_ts=now, is_group=True))
        res2 = df.apply_meme_delivery_gate(
            st2, _TINY_GIF_B64, now_ts=now, is_group=True, meme_enabled=True, rng_val=0.11
        )
        self.assertEqual(res2, _TINY_GIF_B64)
        self.assertEqual(st2["turnsSinceMeme"], 0)
        self.assertEqual(st2["lastMemeAt"], now)

        # 3) pre_rolled_allowed skips RNG roll, but still enforces cooldown & meme_enabled
        st3 = {"turnsSinceMeme": 0, "lastMemeAt": now}
        self.assertIsNone(
            df.apply_meme_delivery_gate(
                st3, _TINY_GIF_B64, now_ts=now + 10, is_group=True, meme_enabled=True, pre_rolled_allowed=True
            )
        )
        st4 = {"turnsSinceMeme": 10, "lastMemeAt": 0}
        self.assertIsNone(
            df.apply_meme_delivery_gate(
                st4, _TINY_GIF_B64, now_ts=now, is_group=True, meme_enabled=False, force=True
            )
        )
        self.assertEqual(
            df.apply_meme_delivery_gate(
                st4, _TINY_GIF_B64, now_ts=now, is_group=True, meme_enabled=True, force=True, rng_val=0.99
            ),
            _TINY_GIF_B64,
        )

    async def test_group_active_continuation_enforces_cooldown_and_prevents_burst(self):
        gid = "1001@chatroom"
        skey = f"bot-meme:group:{gid}"
        self.listener._state["enabled_groups"] = [gid]
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))
        self._patch(df, "pick_stolen_or_official_meme", side_effect=lambda _t, b64, *_a: b64)
        send_mock = self._patch(self.listener, "_send_unified_bubbles", AsyncMock())

        g_state = self.listener._get_group_state(gid)
        g_state["turnsSinceMeme"] = 10
        g_state["lastMemeAt"] = 0

        # Active conversation window open for wxid_u1
        self.listener._group_active_conv[skey] = {
            "last_bot_ts": time.time(),
            "last_bot_reply": "你这话说的",
            "last_speaker_id": "wxid_u1",
            "active_speakers": {"wxid_u1"},
            "quiet_speakers": set(),
        }
        cont_mock = self._patch(
            df,
            "evaluate_group_active_continuation",
            AsyncMock(return_value=(True, "哈哈笑死 [表情: 得意]", "接话", 15)),
        )

        # Turn 1: cooldown ready + RNG passes (0.05 < 0.12) -> meme allowed & resets cooldown
        with patch.object(random, "random", return_value=0.05):
            ev1 = _make_event_ctx(
                launcher_type="group", launcher_id=gid, sender_id="wxid_u1", text="真的假的", query_id="q_c1"
            )
            await self.listener._handle_chat(ev1, is_group=True)

        self.assertTrue(cont_mock.await_args.kwargs.get("meme_allowed"))
        self.assertEqual(send_mock.await_args.kwargs.get("image_b64"), _TINY_GIF_B64)
        self.assertEqual(g_state["turnsSinceMeme"], 0)
        self.assertGreater(g_state["lastMemeAt"], 0)

        # Turn 2: 1 second later -> must pass meme_allowed=False and block burst meme even if RNG=0.01
        send_mock.reset_mock()
        cont_mock.reset_mock()
        with patch.object(random, "random", return_value=0.01):
            ev2 = _make_event_ctx(
                launcher_type="group", launcher_id=gid, sender_id="wxid_u1", text="你也太逗了", query_id="q_c2"
            )
            await self.listener._handle_chat(ev2, is_group=True)

        self.assertFalse(cont_mock.await_args.kwargs.get("meme_allowed"))
        self.assertIsNone(send_mock.await_args.kwargs.get("image_b64"))
        self.assertEqual(g_state["turnsSinceMeme"], 1)

    async def test_group_active_continuation_rng_rejects_excess_memes(self):
        gid = "1002@chatroom"
        skey = f"bot-meme:group:{gid}"
        self.listener._state["enabled_groups"] = [gid]
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        send_mock = self._patch(self.listener, "_send_unified_bubbles", AsyncMock())

        g_state = self.listener._get_group_state(gid)
        g_state["turnsSinceMeme"] = 10
        g_state["lastMemeAt"] = 0
        self.listener._group_active_conv[skey] = {
            "last_bot_ts": time.time(),
            "last_bot_reply": "上句",
            "last_speaker_id": "wxid_u2",
            "active_speakers": {"wxid_u2"},
            "quiet_speakers": set(),
        }
        self._patch(
            df,
            "evaluate_group_active_continuation",
            AsyncMock(return_value=(True, "少来这套 [表情: 得意]", "接话", 15)),
        )

        # Cooldown ready, but RNG=0.50 >= 0.12 -> text sends, meme blocked
        with patch.object(random, "random", return_value=0.50):
            ev = _make_event_ctx(
                launcher_type="group", launcher_id=gid, sender_id="wxid_u2", text="就你会说", query_id="q_c3"
            )
            await self.listener._handle_chat(ev, is_group=True)

        send_mock.assert_awaited()
        self.assertEqual(send_mock.await_args.kwargs.get("bubbles"), ["少来这套"])
        self.assertIsNone(send_mock.await_args.kwargs.get("image_b64"))
        self.assertEqual(g_state["turnsSinceMeme"], 11)

    async def test_group_continuation_and_interject_prompts_inject_cooldown_guard(self):
        captured: list[dict] = []

        def respond(req: httpx.Request) -> httpx.Response:
            captured.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"should_reply": True, "reason": "接话", "reply": "笑死"},
                                    ensure_ascii=False,
                                )
                            }
                        }
                    ],
                    "usage": {"total_tokens": 12},
                },
            )

        self._patch_httpx(respond)
        now = time.time()
        line = df.TaggedGroupLine("[小明]: 今晚吃啥", ts=now - 5, sender_id="u1", sender_name="小明", content="今晚吃啥")

        await df.evaluate_group_active_continuation(
            api_key="sk-test",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            group_id="g_prompt",
            sender_id="u1",
            current_text="今晚吃啥",
            recent_lines=[line],
            last_bot_reply="随便",
            is_same_speaker=True,
            state=self.listener._state,
            sender_name="小明",
            meme_allowed=False,
        )
        await df.evaluate_group_interject(
            api_key="sk-test",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            group_id="g_prompt",
            recent_lines=[line],
            state=self.listener._state,
            meme_allowed=False,
        )

        self.assertEqual(len(captured), 2)
        for body in captured:
            user_content = str(body["messages"][-1]["content"])
            self.assertIn("表情包状态", user_content)
            self.assertIn("冷却中或已关闭", user_content)

        # Prompt restraint checks
        self.assertIn("极低频", wl.SEND_MEME_TOOL["function"]["description"])
        self.assertIn("[表情:", wl.SEND_MEME_TOOL["function"]["description"])
        self.assertNotIn("末尾可选带 1 个 [表情: 名称]", df.GROUP_CONTINUATION_SYSTEM)
        self.assertNotIn("末尾可选带 1 个 [表情: 名称]", df.GROUP_INTERJECT_SYSTEM)

    async def test_group_interject_uses_unified_group_300s_cooldown(self):
        gid = "1003@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        self._patch(df, "record_group_message_for_interject", return_value=True)
        self._patch(df, "check_group_random_repeat", return_value=None)
        send_mock = self._patch(self.listener, "_send_unified_bubbles", AsyncMock())

        g_state = self.listener._get_group_state(gid)
        g_state["turnsSinceMeme"] = 10
        g_state["lastMemeAt"] = int(time.time()) - 200  # 200s < 300s group cooldown

        interj_mock = self._patch(
            df,
            "evaluate_group_interject",
            AsyncMock(return_value=(True, "我也想吃火锅 [表情: 干饭]", "聊火锅", 10)),
        )
        with patch.object(random, "random", return_value=0.01):
            ev = _make_event_ctx(
                launcher_type="group", launcher_id=gid, sender_id="wxid_u3", text="今晚吃火锅吗", query_id="q_i1"
            )
            await self.listener._handle_chat(ev, is_group=True)

        self.assertFalse(interj_mock.await_args.kwargs.get("meme_allowed"))
        send_mock.assert_awaited()
        self.assertEqual(send_mock.await_args.kwargs.get("bubbles"), ["我也想吃火锅"])
        self.assertIsNone(send_mock.await_args.kwargs.get("image_b64"))
        self.assertEqual(g_state["turnsSinceMeme"], 11)

    async def test_main_chat_send_meme_tool_respects_rng_gate_and_blocks_text_fallback(self):
        u = self.listener._get_user_state("wxid_rng_block")
        u["turnsSinceMeme"] = 99
        u["lastMemeAt"] = 0
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())

        reqs: list[dict] = []
        call_n = {"n": 0}

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                reqs.append(body)
                call_n["n"] += 1
                if call_n["n"] == 1:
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
                                                "id": "call_m_rng",
                                                "type": "function",
                                                "function": {"name": "send_meme", "arguments": '{"name":"干饭"}'},
                                            }
                                        ],
                                    }
                                }
                            ],
                            "usage": {"total_tokens": 25},
                        },
                    )
                # Even if model tries to sneak a text meme tag on hop 2, delivery must stay text-only
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "好吧纯打字聊 [表情: 干饭]"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        # First roll (0.50 >= 0.15) rejects send_meme; even if a second roll occurred (0.01), text fallback stays blocked
        with patch.object(random, "random", side_effect=[0.50, 0.01, 0.01]):
            ev = _make_event_ctx(
                launcher_type="person",
                launcher_id="wxid_rng_block",
                sender_id="wxid_rng_block",
                text="今天午饭吃啥",
                query_id="q_rb1",
            )
            await self.listener._handle_chat(ev, is_group=False)

        self.assertGreaterEqual(len(reqs), 2)
        tool_msgs = [m for m in reqs[1]["messages"] if m.get("role") == "tool"]
        self.assertTrue(any("保持克制不发图" in str(m.get("content")) for m in tool_msgs))
        reply_mock.assert_awaited()
        args = reply_mock.await_args.args
        self.assertEqual(args[1], "好吧纯打字聊")
        self.assertIsNone(args[2] if len(args) > 2 else None)
        self.assertEqual(u["turnsSinceMeme"], 100)

    async def test_main_chat_send_meme_tool_passes_once_without_double_rng_penalty(self):
        u = self.listener._get_user_state("wxid_rng_pass")
        u["turnsSinceMeme"] = 99
        u["lastMemeAt"] = 0
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))
        self._patch(df, "pick_stolen_or_official_meme", side_effect=lambda _t, b64, *_a: b64)
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())

        call_n = {"n": 0}

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                call_n["n"] += 1
                if call_n["n"] == 1:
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
                                                "id": "call_m_ok",
                                                "type": "function",
                                                "function": {"name": "send_meme", "arguments": '{"name":"干饭"}'},
                                            }
                                        ],
                                    }
                                }
                            ],
                            "usage": {"total_tokens": 25},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "干饭时间到"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        # First roll passes (0.05 < 0.15); subsequent rolls would fail (0.99) -> proves no double RNG penalty!
        with patch.object(random, "random", side_effect=[0.05, 0.99, 0.99]):
            ev = _make_event_ctx(
                launcher_type="person",
                launcher_id="wxid_rng_pass",
                sender_id="wxid_rng_pass",
                text="走干饭去",
                query_id="q_rp1",
            )
            await self.listener._handle_chat(ev, is_group=False)

        reply_mock.assert_awaited()
        args = reply_mock.await_args.args
        self.assertEqual(args[1], "干饭时间到")
        self.assertEqual(args[2], _TINY_GIF_B64)
        self.assertEqual(u["turnsSinceMeme"], 0)
        self.assertGreater(u["lastMemeAt"], 0)

    async def test_main_chat_user_asked_meme_bypasses_cooldown_and_rng(self):
        u = self.listener._get_user_state("wxid_force")
        u["turnsSinceMeme"] = 0
        u["lastMemeAt"] = int(time.time())
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))
        self._patch(df, "pick_stolen_or_official_meme", side_effect=lambda _t, b64, *_a: b64)
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "拿去拿去 [表情: 得意]"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        with patch.object(random, "random", return_value=0.99):
            ev = _make_event_ctx(
                launcher_type="person",
                launcher_id="wxid_force",
                sender_id="wxid_force",
                text="发个表情包给我",
                query_id="q_f1",
            )
            await self.listener._handle_chat(ev, is_group=False)

        reply_mock.assert_awaited()
        args = reply_mock.await_args.args
        self.assertEqual(args[1], "拿去拿去")
        self.assertEqual(args[2], _TINY_GIF_B64)
        self.assertEqual(u["turnsSinceMeme"], 0)

    async def test_main_chat_group_uses_300s_6turn_policy(self):
        gid = "1004@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        g_state = self.listener._get_group_state(gid)
        g_state["turnsSinceMeme"] = 10
        g_state["lastMemeAt"] = int(time.time()) - 200  # 200s passes private 180s, but still cools down in group (300s)
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))
        self._patch(self.listener, "_send_unified_bubbles", AsyncMock())

        reqs: list[dict] = []

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                reqs.append(body)
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "我在呢"}}],
                        "usage": {"total_tokens": 15},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 5}})

        self._patch_httpx(respond)
        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_g1",
            text="@大肥鱼 在干嘛呢",
            query_id="q_g300",
        )
        await self.listener._handle_chat(ev, is_group=True)

        self.assertEqual(len(reqs), 1)
        last_user = str(reqs[0]["messages"][-1]["content"])
        self.assertIn("表情冷却中", last_user)


if __name__ == "__main__":
    unittest.main()
