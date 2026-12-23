"""Regression tests for v0.6.1 upstream sync (Scheme A):
- P0-1: dsh-feiyu-mood v0.9.7~v0.9.8 (10-dim emotions wronged/guilt, per-dim half-lives,
  minor mood progress accumulation, judge input noise filtering).
- P0-2: SuInk/Diana outbound tag/media-echo stripping, Prefix Cache stable tools across meme cooldown,
  group quoted/referenced image owner attribution (#2181), history <sticker> semantic tag (#2179),
  and anti-empty-lookup-promise 1-shot retry (v0.9.21).
- P0-3: DeepSeek-V4.1-Flash-1214 & deepseek-v4.1-flash-* normalization.
- P1-1: Diana #2160 single-sentence group speaker impression (Tier-3 <turn-context> only).
- P1-2: Diana #2167 15-min time-windowed group interject & post-interject anti-repeat gate.
- Live-audit fix: self_moments_history / moments monotonic ID beyond 30-item cap.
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from components.event_listeners import diana_features as df  # noqa: E402
from components.event_listeners import whale_listener as wl  # noqa: E402

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _make_event_ctx(
    *,
    launcher_type: str,
    launcher_id: str,
    sender_id: str,
    text: str,
    sender_name: str = "测试用户",
    query_id: str = "q_dec23",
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
        bot_uuid="bot-dec23",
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
    return ctx


class Dec23UpstreamSyncTests(unittest.IsolatedAsyncioTestCase):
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
        self.listener._save_persistent_state = lambda: None
        self.listener._state["enabled"] = True
        self.listener._state["enabled_groups"] = []
        self.listener._state["voice_reply_enabled"] = False
        self.listener._state["meme_enabled"] = True
        cfg_dict = {
            "deepseek_api_key": "sk-test",
            "deepseek_base_url": "https://api.deepseek.com",
            "deepseek_model": "deepseek-flash",
            "target_bot_uuid": "",
            "owner_ids": "wxid_owner",
        }
        self.listener.plugin = type(
            "_P",
            (),
            {
                "config": cfg_dict,
                "get_config": lambda self_p: cfg_dict,
            },
        )()
        self._patch(self.listener, "_resolve_bot_uuid", AsyncMock(return_value="bot-dec23"))
        self._patch(wl, "DEFAULT_BOT_UUID", "")
        self._patch(self.listener, "_get_balance_str", AsyncMock(return_value="10.00"))
        self._patch(self.listener, "_synthesize_and_send_voice", AsyncMock(return_value=False))

    def _patch(self, target, attr, value):
        p = patch.object(target, attr, value)
        started = p.start()
        self._patches.append(p)
        return started

    def _patch_httpx(self, respond):
        def _factory(**kw):
            return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(respond), **kw)

        p = patch.object(httpx, "AsyncClient", side_effect=_factory)
        p.start()
        self._patches.append(p)

    def tearDown(self):
        try:
            if getattr(self.listener, "_save_debounce_handle", None):
                self.listener._save_debounce_handle.cancel()
        except Exception:
            pass
        for p in reversed(self._patches):
            p.stop()
        self._tmpdir.cleanup()

    # ------------------------------------------------------------------
    # P0-1: dsh-feiyu-mood v0.9.7 ~ v0.9.8
    # ------------------------------------------------------------------
    async def test_ten_dim_emotions_and_per_dim_half_life_decay(self):
        dim_keys = [k for k, _ in wl.MOOD_DIMS]
        self.assertIn("wronged", dim_keys)
        self.assertIn("guilt", dim_keys)
        self.assertEqual(len(dim_keys), 10)
        self.assertEqual(wl.MOOD_DIM_HALF_LIFE_MIN["angry"], 45.0)
        self.assertEqual(wl.MOOD_DIM_HALF_LIFE_MIN["wronged"], 60.0)
        self.assertEqual(wl.MOOD_DIM_HALF_LIFE_MIN["guilt"], 150.0)

        # Legacy loaded user missing new dims gets auto-backfilled on access
        self.listener._state.setdefault("users", {})["wxid_legacy"] = {
            "mood": 70,
            "dims": {"happy": 10},
            "lastDecayAt": int(time.time() * 1000),
        }
        u = self.listener._get_user_state("wxid_legacy")
        self.assertEqual(u["dims"]["wronged"], 0)
        self.assertEqual(u["dims"]["guilt"], 0)

        # After 90 min from 80: angry(45m)=20 < wronged(60m)~28 < worry(90m)=40 < guilt(150m)~53
        now_ms = int(time.time() * 1000)
        for k in ("angry", "wronged", "worry", "guilt"):
            u["dims"][k] = 80
        u["lastDecayAt"] = now_ms - 90 * 60 * 1000
        self.listener._apply_mood_decay(u)
        self.assertLess(u["dims"]["angry"], u["dims"]["wronged"])
        self.assertLess(u["dims"]["wronged"], u["dims"]["worry"])
        self.assertLess(u["dims"]["worry"], u["dims"]["guilt"])
        self.assertAlmostEqual(u["dims"]["wronged"], 28, delta=2)
        self.assertAlmostEqual(u["dims"]["guilt"], 53, delta=2)

    async def test_protagonist_gating_zeroes_wronged_and_guilt_for_other_none(self):
        for subj in ("other", "none"):
            norm = wl.normalize_mood_judge_delta(
                {
                    "subject": subj,
                    "moodDelta": -4,
                    "dims": {"happy": 2, "wronged": 7, "guilt": 6, "sad": 5},
                }
            )
            self.assertEqual(norm["moodDelta"], 0)
            self.assertEqual(norm["dims"]["wronged"], 0)
            self.assertEqual(norm["dims"]["guilt"], 0)
            self.assertEqual(norm["dims"]["sad"], 0)
            self.assertEqual(norm["dims"]["happy"], 1)

        norm_self = wl.normalize_mood_judge_delta(
            {"subject": "self", "moodDelta": -2, "dims": {"wronged": 5, "guilt": 4}}
        )
        self.assertEqual(norm_self["dims"]["wronged"], 5)
        self.assertEqual(norm_self["dims"]["guilt"], 4)

    async def test_minor_mood_progress_accumulates_and_skips_chitchat(self):
        u = self.listener._get_user_state("wxid_minor")
        u["lastReason"] = "初始原因"
        u["minorMoodProgress"] = 0.0

        responses = [
            # Turn 1: subtle owner shift (moodDelta +1 => 0.33, calm +2 => 0.40 => +0.40), conf=55 (<60)
            {"moodDelta": 1, "subject": "owner", "dims": {"calm": 2}, "reason": "对方报平安1", "confidence": 55},
            # Turn 2: other/none chitchat must NOT accumulate progress
            {"moodDelta": 1, "subject": "none", "dims": {"calm": 1}, "reason": "闲聊天气", "confidence": 80},
            # Turn 3: subtle owner shift (+0.40 -> 0.80), still below 1.0
            {"moodDelta": 1, "subject": "owner", "dims": {"calm": 2}, "reason": "对方报平安2", "confidence": 55},
            # Turn 4: subtle owner shift (+0.40 -> 1.20 >= 1.0 -> elevates & updates lastReason even at conf=55!)
            {"moodDelta": 1, "subject": "owner", "dims": {"calm": 2}, "reason": "连着报平安心里踏实了", "confidence": 55},
        ]
        idx = {"n": 0}

        def respond(req: httpx.Request) -> httpx.Response:
            payload = responses[idx["n"]]
            idx["n"] += 1
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}],
                    "usage": {"total_tokens": 50},
                },
            )

        self._patch_httpx(respond)

        for turn_i in range(4):
            await self.listener._async_post_turn_judge(
                api_key="sk-test",
                base_url="https://api.deepseek.com",
                model="deepseek-flash",
                user_id="wxid_minor",
                user_text=f"我吃完饭啦 {turn_i}",
                reply_text="好嘞 记得多喝水",
                expected_state=u,
            )
            if turn_i == 0:
                self.assertAlmostEqual(u["minorMoodProgress"], 0.4, places=2)
                self.assertEqual(u["lastReason"], "初始原因")
            elif turn_i == 1:
                self.assertAlmostEqual(u["minorMoodProgress"], 0.4, places=2)
            elif turn_i == 2:
                self.assertAlmostEqual(u["minorMoodProgress"], 0.8, places=2)
                self.assertEqual(u["lastReason"], "初始原因")
            elif turn_i == 3:
                self.assertEqual(u["minorMoodProgress"], 0.0)
                self.assertEqual(u["lastReason"], "连着报平安心里踏实了")

    async def test_judge_strips_injected_context_and_skips_pure_system_input(self):
        cleaned = wl.strip_mood_judge_input_noise(
            "<turn-context>\n【表情冷却中】\n</turn-context>\n（注：系统提示不要瞎猜）\n今天加班好累"
        )
        self.assertEqual(cleaned, "今天加班好累")

        pure_sys = wl.strip_mood_judge_input_noise(
            "<turn-context>内部提示</turn-context>\n<speak-up>念头</speak-up>\n（系统提示：请检查格式）"
        )
        self.assertEqual(pure_sys, "")

        called = {"n": 0}

        def respond(req: httpx.Request) -> httpx.Response:
            called["n"] += 1
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

        self._patch_httpx(respond)
        u = self.listener._get_user_state("wxid_sys_skip")
        await self.listener._async_post_turn_judge(
            api_key="sk-test",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            user_id="wxid_sys_skip",
            user_text="<turn-context>警告：格式错误</turn-context>",
            reply_text="好的",
            expected_state=u,
        )
        self.assertEqual(called["n"], 0)

    # ------------------------------------------------------------------
    # P0-2: Outbound leak stripping, prefix-cache tools, quote image owner,
    #       lookup promise retry, sticker history tag
    # ------------------------------------------------------------------
    async def test_outbound_strips_broken_sticker_at_tool_tags_and_media_echo_preserving_code(self):
        raw = (
            "【附图/表情包视觉内容】：一只猫\n"
            "[发了一张图片：截图]\n"
            '笑死 <s sticker=""></s> <at id="123">张三</at><queries>天气</queries>真的假的\n'
            "a < b 且 泛型 List<T> 要保留\n"
            "```html\n<sticker>code_kept</sticker><url>https://example.com</url>\n```"
        )
        cleaned = self.listener._clean_reply(raw)
        self.assertNotIn("附图/表情包视觉内容", cleaned)
        self.assertNotIn("[发了一张图片", cleaned)
        self.assertNotIn("<s sticker", cleaned)
        self.assertNotIn("<at ", cleaned)
        self.assertNotIn("<queries>", cleaned)
        self.assertIn("笑死", cleaned)
        self.assertIn("a < b", cleaned)
        self.assertIn("List<T>", cleaned)
        self.assertIn("<sticker>code_kept</sticker>", cleaned)
        self.assertIn("<url>https://example.com</url>", cleaned)

    async def test_prefix_cache_keeps_meme_tool_during_cooldown_but_blocks_execution(self):
        u = self.listener._get_user_state("wxid_pc")
        u["turnsSinceMeme"] = 0
        u["lastMemeAt"] = int(time.time())
        self.listener._memes_b64 = {"干饭": "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"}
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())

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
                                                "id": "call_m1",
                                                "type": "function",
                                                "function": {"name": "send_meme", "arguments": '{"name":"干饭"}'},
                                            }
                                        ],
                                    }
                                }
                            ],
                            "usage": {"total_tokens": 30},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "行吧那只打字聊"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 10}})

        self._patch_httpx(respond)
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))

        ev = _make_event_ctx(
            launcher_type="person",
            launcher_id="wxid_pc",
            sender_id="wxid_pc",
            text="今天吃啥呀",
            query_id="q_pc_1",
        )
        await self.listener._handle_chat(ev, is_group=False)

        self.assertGreaterEqual(len(reqs), 2)
        tool_names = [t["function"]["name"] for t in (reqs[0].get("tools") or [])]
        self.assertIn("send_meme", tool_names)
        tool_msgs = [m for m in reqs[1]["messages"] if m.get("role") == "tool"]
        self.assertTrue(any("冷却中" in str(m.get("content")) for m in tool_msgs))
        reply_mock.assert_awaited()
        args = reply_mock.await_args.args
        self.assertEqual(args[1], "行吧那只打字聊")
        self.assertIsNone(args[2] if len(args) > 2 else None)

    async def test_group_quoted_image_preserves_original_sender_attribution(self):
        gid = "123456@chatroom"
        self.listener._state["enabled_groups"] = [gid]
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        skey = f"bot-dec23:group:{gid}"
        self.listener._group_recent_images[skey] = {
            "sender_id": "wxid_alice",
            "sender_name": "爱丽丝",
            "b64": "AAAA",
            "ts": time.time(),
        }

        captured: list[dict] = []

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                captured.append(body)
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "这是爱丽丝发的截图啦"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 10}})

        self._patch_httpx(respond)
        self._patch(self.listener, "_reply_group_no_at", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))

        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_bob",
            sender_name="鲍勃",
            text="大肥鱼 这张图里写的是啥呀",
            query_id="q_img_attr_1",
        )
        await self.listener._handle_chat(ev, is_group=True)

        self.assertEqual(len(captured), 1)
        last_content = captured[0]["messages"][-1]["content"]
        text_part = last_content[0]["text"] if isinstance(last_content, list) else str(last_content)
        self.assertIn("群友「爱丽丝」", text_part)
        self.assertIn("并非当前说话人「鲍勃」", text_part)

    async def test_empty_lookup_promise_retries_once_and_runs_web_search(self):
        self._patch(self.listener, "_call_search_web_parallel", AsyncMock(return_value="上海今天晴，20度"))
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        reply_mock = self._patch(self.listener, "_reply", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))

        self.assertTrue(wl.WhaleListener._is_empty_lookup_promise("等我查一下哈"))
        self.assertTrue(wl.WhaleListener._is_empty_lookup_promise("我去搜一下"))
        self.assertFalse(wl.WhaleListener._is_empty_lookup_promise("我刚查了一下，上海今天20度晴转多云，记得添衣"))

        main_calls = {"n": 0}

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                main_calls["n"] += 1
                if main_calls["n"] == 1:
                    return httpx.Response(
                        200,
                        json={
                            "choices": [{"message": {"role": "assistant", "content": "等我查一下"}}],
                            "usage": {"total_tokens": 15},
                        },
                    )
                if main_calls["n"] == 2:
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
                                                "id": "call_s1",
                                                "type": "function",
                                                "function": {"name": "web_search", "arguments": '{"queries":["上海今天天气"]}'},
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
                        "choices": [{"message": {"role": "assistant", "content": "查到了 上海今天晴 20度"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 10}})

        self._patch_httpx(respond)
        ev = _make_event_ctx(
            launcher_type="person",
            launcher_id="wxid_lookup",
            sender_id="wxid_lookup",
            text="帮我查下上海今天天气",
            query_id="q_lookup_1",
        )
        await self.listener._handle_chat(ev, is_group=False)

        self.assertEqual(main_calls["n"], 3)
        reply_mock.assert_awaited()
        self.assertIn("20度", reply_mock.await_args.args[1])

    async def test_history_records_sticker_semantic_tag(self):
        self.listener._memes_b64 = {"得意": "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"}
        self._patch(self.listener, "_async_post_turn_judge", AsyncMock())
        self._patch(self.listener, "_reply", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=False))

        def respond(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"role": "assistant", "content": "那当然啦 [表情: 得意]"}}],
                        "usage": {"total_tokens": 20},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 10}})

        self._patch_httpx(respond)
        ev = _make_event_ctx(
            launcher_type="person",
            launcher_id="wxid_stk",
            sender_id="wxid_stk",
            text="给我发个表情包看看",
            query_id="q_stk_1",
        )
        await self.listener._handle_chat(ev, is_group=False)
        skey = "bot-dec23:person:wxid_stk:wxid_stk"
        hist = self.listener._histories.get(skey) or []
        self.assertTrue(any('<sticker name="得意"/>' in str(c) for _, r, c in hist if r == "assistant"))

    # ------------------------------------------------------------------
    # P0-3: DeepSeek-V4.1-Flash-1214 normalization
    # ------------------------------------------------------------------
    async def test_normalize_api_model_supports_v41_flash_1214_and_snapshots(self):
        for raw in (
            "deepseek-flash",
            "deepseek-v4.1-flash",
            "DeepSeek-V4.1-Flash-1017",
            "DeepSeek-V4.1-Flash-1214",
            "deepseek-v4.1-flash-202612",
        ):
            self.assertEqual(self.listener._normalize_api_model(raw), "deepseek-flash")
        self.assertEqual(self.listener._normalize_api_model("deepseek-reasoner"), "deepseek-reasoner")
        self.assertEqual(self.listener._normalize_api_model("deepseek-chat"), "deepseek-chat")

    # ------------------------------------------------------------------
    # P1-1: Diana #2160 single-sentence group speaker impression
    # ------------------------------------------------------------------
    async def test_group_speaker_one_sentence_impression_stored_and_injected_tier3_only(self):
        gid = "888888@chatroom"
        g = self.listener._get_group_state(gid)

        def respond_judge(req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "moodDelta": 1,
                                        "reason": "群友聊上海夜宵挺热闹",
                                        "group_fact": "",
                                        "group_event": "",
                                        "member_tag": "夜宵达人",
                                        "member_summary": "在上海做后端，爱熬夜聊烧烤和游戏",
                                    },
                                    ensure_ascii=False,
                                )
                            }
                        }
                    ],
                    "usage": {"total_tokens": 30},
                },
            )

        self._patch_httpx(respond_judge)
        await self.listener._async_post_group_turn_judge(
            api_key="sk-test",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            group_id=gid,
            user_text="[小王] 上海半夜点烧烤太香了",
            reply_text="大晚上放毒是吧",
            sender_id="wxid_wang",
            sender_name="小王",
            expected_state=g,
        )
        imp = g["member_impressions"]["wxid_wang"]
        self.assertEqual(imp["summary"], "在上海做后端，爱熬夜聊烧烤和游戏")

        card = self.listener._format_group_archive_card(gid, g)
        self.assertIn("在上海做后端，爱熬夜聊烧烤和游戏", card)

        # Verify main group reply puts speaker impression ONLY in Tier-3 <turn-context>, NOT Tier-1 system
        self.listener._state["enabled_groups"] = [gid]
        self._patch(self.listener, "_async_post_group_turn_judge", AsyncMock())
        captured: list[dict] = []

        def respond_chat(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if "/chat/completions" in str(req.url) and body.get("max_tokens", 0) >= 600:
                captured.append(body)
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"role": "assistant", "content": "又熬夜呢"}}], "usage": {"total_tokens": 15}},
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 10}})

        self._patch_httpx(respond_chat)
        self._patch(self.listener, "_reply_group_no_at", AsyncMock())
        self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))

        ev = _make_event_ctx(
            launcher_type="group",
            launcher_id=gid,
            sender_id="wxid_wang",
            sender_name="小王",
            text="大肥鱼 晚上好呀",
            query_id="q_imp_1",
        )
        await self.listener._handle_chat(ev, is_group=True)
        self.assertEqual(len(captured), 1)
        sys_msg = captured[0]["messages"][0]["content"]
        usr_msg = captured[0]["messages"][-1]["content"]
        self.assertNotIn("在上海做后端", sys_msg)
        self.assertIn("在上海做后端，爱熬夜聊烧烤和游戏", usr_msg)

    # ------------------------------------------------------------------
    # P1-2: Diana #2167 15-min window & anti-repeat interject gate
    # ------------------------------------------------------------------
    async def test_group_interject_drops_stale_messages_and_blocks_rapid_repeat(self):
        now = time.time()
        stale_line = df.TaggedGroupLine(
            "[08:00 路人]: 昨晚加班崩了",
            ts=now - 3600,
            sender_id="wxid_a",
            sender_name="路人",
            content="昨晚加班崩了",
            is_self=False,
        )
        called = {"n": 0}

        def respond(req: httpx.Request) -> httpx.Response:
            called["n"] += 1
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

        self._patch_httpx(respond)
        state: dict = {}
        ok, rep, reason, tok = await df.evaluate_group_interject(
            api_key="sk-test",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            group_id="g_stale@chatroom",
            recent_lines=[stale_line],
            state=state,
        )
        self.assertFalse(ok)
        self.assertEqual(tok, 0)
        self.assertEqual(called["n"], 0)
        self.assertIn("翻旧账", reason)

        # Post-interject anti-repeat gate in record_group_message_for_interject
        bufs: dict = {}
        meta = {
            "g_rep": {
                "last_judge_ts": now - 300,
                "unjudged_count": 0,
                "last_interject_ts": now - 300,
                "msgs_since_interject": 0,
            }
        }
        self.assertFalse(
            df.record_group_message_for_interject(bufs, meta, "g_rep", "u1", "今晚吃火锅吗", "甲", cooldown_sec=120, min_messages=4)
        )
        self.assertFalse(
            df.record_group_message_for_interject(bufs, meta, "g_rep", "u2", "我也想吃火锅", "乙", cooldown_sec=120, min_messages=4)
        )
        self.assertTrue(
            df.record_group_message_for_interject(bufs, meta, "g_rep", "u3", "走起吃火锅", "丙", cooldown_sec=120, min_messages=4)
        )

    # ------------------------------------------------------------------
    # Live-audit fix: self_moments_history monotonic ID beyond 30-item cap
    # ------------------------------------------------------------------
    async def test_self_moments_id_stays_monotonic_past_30_items(self):
        existing = [{"id": i, "at": "2026-12-20 12:00", "text": f"旧动态{i}", "meme": "得意"} for i in range(2, 32)]
        self.listener._state["moments"] = list(existing)
        self.listener._state["self_moments_history"] = list(existing)
        self._patch(df, "publish_wcf_moment", AsyncMock(return_value=(True, "ok")))

        def respond(req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "今天天气真好想吃烤红薯 [表情: 干饭]"}}], "usage": {"total_tokens": 20}},
            )

        self._patch_httpx(respond)
        card, _ = await self.listener._generate_and_post_moment(topic="烤红薯")
        self.assertIn("#32", card)
        self.assertEqual(self.listener._state["self_moments_history"][-1]["id"], 32)
        self.assertEqual(len(self.listener._state["self_moments_history"]), 30)


if __name__ == "__main__":
    unittest.main()
