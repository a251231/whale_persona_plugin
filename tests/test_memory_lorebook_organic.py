"""回归测试：记忆 Z/E 轴升级、三作用域轻量世界书（Lorebook）、有机生活事件表与私聊隐式风格微调。"""

import asyncio
import json
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from langbot_plugin.api.entities.builtin.platform.message import MessageChain, Plain

from components.event_listeners import diana_features as df
from components.event_listeners import whale_listener as wl


class Phase123Harness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        state = {
            "enabled": True,
            "enabled_groups": ["room-A", "room-B"],
            "users": {},
            "groups": {},
            "voice_reply_enabled": False,
            "meme_enabled": False,
            "speak_up_enabled": True,
            "auto_moments_enabled": False,
        }
        with patch.object(wl.WhaleListener, "_load_persistent_state", return_value=state), \
                patch.object(wl.WhaleListener, "_load_bundled_memes", return_value={}), \
                patch.object(df, "load_stolen_memes", return_value=[]):
            self.listener = wl.WhaleListener()
        obj = self.listener
        obj._save_persistent_state = lambda: None
        self.owner_ids = "wxid_owner"
        obj._get_config_str = lambda key, default: {
            "deepseek_api_key": "test-key",
            "deepseek_base_url": "https://model.invalid",
            "target_bot_uuid": "",
            "owner_ids": self.owner_ids,
        }.get(key, default)
        obj._resolve_bot_uuid = AsyncMock(return_value="bot-A")
        obj._get_balance_str = AsyncMock(return_value="10")
        obj._async_post_group_turn_judge = AsyncMock()
        obj._async_post_turn_judge = AsyncMock()
        obj._synthesize_and_send_voice = AsyncMock(return_value=False)
        obj._split_reply_bubbles = lambda text, **kwargs: [text]
        self.requests = []
        self.model_reply = "好的收到"
        original_client = httpx.AsyncClient

        def respond(req):
            self.requests.append(req)
            if req.url.path.endswith("/chat/completions"):
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": self.model_reply}}],
                        "usage": {"total_tokens": 10},
                    },
                )
            raise AssertionError(f"未预期的外部请求：{req.url}")

        self._patch(
            httpx,
            "AsyncClient",
            side_effect=lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs),
        )
        self._patch(df, "resolve_user_display_name", AsyncMock(return_value="测试用户"))
        self._patch(df, "refresh_dynamic_bot_names", AsyncMock())
        self.publisher = self._patch(df, "publish_wcf_moment", AsyncMock(return_value=True))
        self.wcf_sender = self._patch(df, "send_wcf_text_or_image", AsyncMock(return_value=True))

    def _patch(self, target, name, *args, **kwargs):
        item = patch.object(target, name, *args, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    async def ask(self, text, *, group=False, room="wxid_test", sender="wxid_test"):
        ctx = SimpleNamespace(
            event=SimpleNamespace(
                message_chain=MessageChain([Plain(text=text)]),
                sender_id=sender,
                launcher_id=room,
                source_platform_object={},
                reply_message_chain=None,
            ),
            query_id=None,
            is_prevented_default=lambda: False,
            prevent_default=lambda: None,
        )
        self.requests.clear()
        await self.listener._handle_chat(ctx, is_group=group)
        await asyncio.sleep(0)
        return ctx

    def last_payload(self):
        chat_reqs = [r for r in self.requests if r.url.path.endswith("/chat/completions")]
        self.assertTrue(chat_reqs, "未捕获到任何模型请求")
        return json.loads(chat_reqs[-1].content.decode("utf-8"))

    def reply_text(self, ctx):
        chain = ctx.event.reply_message_chain
        if not chain:
            return ""
        return "".join(getattr(c, "text", "") for c in chain)


class MemoryZEAxisTests(Phase123Harness):
    """Phase 1: Z 轴事实取代（superseded_facts）+ E 轴相处经验（interaction_lessons）。"""

    def test_superseded_fact_prunes_stale_and_recalls_only_on_historical_query(self):
        u = self.listener._get_user_state("wxid_coffee")
        u["facts"] = ["对方平时咖啡爱喝冰美式", "对方养了一只橘猫"]
        u["archive"] = {"三": ["[2026-10-01] 对方平时咖啡爱喝冰美式"]}

        changed = df.record_superseded_fact(u, "对方平时咖啡爱喝冰美式", "对方现在咖啡改喝燕麦拿铁", "2026-12-10")
        self.assertTrue(changed)
        u["facts"].append("对方现在咖啡改喝燕麦拿铁")

        # Stale fact pruned from active facts & archive
        self.assertNotIn("对方平时咖啡爱喝冰美式", u["facts"])
        self.assertEqual(u["archive"]["三"], [])
        self.assertEqual(len(u["superseded_facts"]), 1)

        # Normal coffee chat: recalls latte, does NOT inject stale americano
        normal_mem = self.listener._recall_memories(
            u, "今天想买杯咖啡喝", current_turn_text="今天想买杯咖啡喝", session_id="person:wxid_coffee"
        )
        self.assertIn("燕麦拿铁", normal_mem)
        self.assertNotIn("历史旧记录", normal_mem)
        self.assertNotIn("冰美式", normal_mem)

        # Historical query: recalls superseded record explicitly
        hist_mem = self.listener._recall_memories(
            u, "你还记得我刚认识你的时候以前喝什么咖啡吗", current_turn_text="你还记得我刚认识你的时候以前喝什么咖啡吗", session_id="person:wxid_coffee"
        )
        self.assertIn("历史旧记录·已变更", hist_mem)
        self.assertIn("冰美式", hist_mem)
        self.assertIn("燕麦拿铁", hist_mem)

    async def test_implicit_polarity_flip_records_superseded_fact_automatically(self):
        u = self.listener._get_user_state("wxid_flip")
        u["facts"] = ["对方喜欢吃香菜"]
        self.model_reply = json.dumps(
            {
                "moodDelta": 0,
                "subject": "owner",
                "dims": {"calm": 1},
                "reason": "对方口味变了",
                "confidence": 85,
                "memory_fact": "对方不喜欢吃香菜",
                "memory_event": "",
            },
            ensure_ascii=False,
        )
        await wl.WhaleListener._async_post_turn_judge(
            self.listener,
            api_key="test-key",
            base_url="https://model.invalid",
            model="deepseek-flash",
            user_id="wxid_flip",
            user_text="我现在完全不喜欢吃香菜了",
            reply_text="好嘞记住了",
        )
        self.assertEqual(len(u["superseded_facts"]), 1)
        self.assertEqual(u["superseded_facts"][0]["old"], "对方喜欢吃香菜")
        self.assertEqual(u["superseded_facts"][0]["replaced_by"], "对方不喜欢吃香菜")

    def test_interaction_lesson_dedups_increments_hits_and_recalls(self):
        u = self.listener._get_user_state("wxid_lesson")
        self.assertTrue(df.record_interaction_lesson(u, "对方加班吐槽时别先抬杠，先顺着夸再逗", "2026-12-09"))
        self.assertTrue(df.record_interaction_lesson(u, "对方加班吐槽时别先抬杠，先顺着夸再逗", "2026-12-10"))
        self.assertEqual(len(u["interaction_lessons"]), 1)
        self.assertEqual(u["interaction_lessons"][0]["hits"], 2)

        mem = self.listener._recall_memories(
            u, "今天又加班好累", current_turn_text="今天又加班好累", session_id="person:wxid_lesson"
        )
        self.assertIn("[相处经验]", mem)
        self.assertIn("先顺着夸再逗", mem)

    async def test_post_turn_judge_saves_z_and_e_axis_and_forget_clears_them(self):
        u = self.listener._get_user_state("wxid_ze")
        u["facts"] = ["对方爱喝冰美式"]
        self.model_reply = json.dumps(
            {
                "moodDelta": 2,
                "subject": "owner",
                "dims": {"happy": 3, "calm": 2},
                "reason": "对方分享了新口味",
                "confidence": 88,
                "memory_fact": "对方最近改喝燕麦拿铁了",
                "memory_event": "",
                "superseded_old": "对方爱喝冰美式",
                "interaction_lesson": "对方吐槽困的时候别催睡觉，先陪着聊两句咖啡",
            },
            ensure_ascii=False,
        )
        await wl.WhaleListener._async_post_turn_judge(
            self.listener,
            api_key="test-key",
            base_url="https://model.invalid",
            model="deepseek-flash",
            user_id="wxid_ze",
            user_text="我最近不喝美式改喝燕麦拿铁啦",
            reply_text="燕麦拿铁挺香的呀",
        )
        self.assertEqual(len(u["superseded_facts"]), 1)
        self.assertIn("冰美式", u["superseded_facts"][0]["old"])
        self.assertEqual(len(u["interaction_lessons"]), 1)
        self.assertIn("陪着聊两句咖啡", u["interaction_lessons"][0]["lesson"])

        # Archive card renders both new sections
        card = self.listener._format_archive_card(u)
        self.assertIn("相处经验笔记", card)
        self.assertIn("已变更旧记录", card)

        # Forget command removes superseded_facts & interaction_lessons matching keyword
        ctx_forget = await self.ask("大肥鱼 记忆 忘掉 美式", sender="wxid_ze", room="wxid_ze")
        self.assertIn("划掉", self.reply_text(ctx_forget))
        self.assertEqual(u["superseded_facts"], [])

        ctx_forget2 = await self.ask("大肥鱼 记忆 忘掉 催睡觉", sender="wxid_ze", room="wxid_ze")
        self.assertIn("划掉", self.reply_text(ctx_forget2))
        self.assertEqual(u["interaction_lessons"], [])

    async def test_consolidate_archive_parses_supersede_line_without_restoring_stale_fact(self):
        u = self.listener._get_user_state("wxid_arch")
        u["facts"] = ["对方爱吃香菜", "对方现在不爱吃香菜了"]
        self.model_reply = (
            "三|2026-12-10|对方现在不爱吃香菜了\n"
            "取代|对方爱吃香菜|对方现在不爱吃香菜了"
        )
        ok, _ = await self.listener._consolidate_user_archive(
            api_key="test-key",
            base_url="https://model.invalid",
            model="deepseek-flash",
            user_id="wxid_arch",
        )
        self.assertTrue(ok)
        self.assertEqual(len(u["superseded_facts"]), 1)
        self.assertEqual(u["superseded_facts"][0]["old"], "对方爱吃香菜")
        self.assertTrue(all("爱吃香菜" not in f or "不爱吃香菜" in f for f in u["facts"]))


class LorebookTests(Phase123Harness):
    """Phase 2: 三作用域轻量 Lorebook（隔离、排除词、递归、Tier-3 注入与主人鉴权）。"""

    def test_lorebook_scope_isolation_exclude_and_recursion(self):
        state = {}
        df.add_lorebook_entry(state, "global", ["深海"], "大肥鱼出身于深海珊瑚礁", priority=40)
        df.add_lorebook_entry(state, "person:wxid_A", ["小橘"], "小橘是私聊好友养的胖橘猫，最爱吃冻干", priority=80)
        df.add_lorebook_entry(state, "person:wxid_A", ["冻干"], "双方约定周五给小橘买鸡肉冻干", priority=70)
        df.add_lorebook_entry(
            state,
            "person:wxid_A",
            ["咖啡"],
            "私聊咖啡暗语：只喝手冲",
            exclude_keys=["速溶"],
            priority=60,
        )
        df.add_lorebook_entry(state, "group:room-A", ["群主"], "本群群主叫老王，平时爱发红包", priority=80)

        # 1-hop recursion: mentioning 小橘 pulls in 冻干
        hit_a = df.match_lorebook_entries(
            state, is_group=False, target_id="wxid_A", query_text="小橘今天又胖了"
        )
        contents_a = " ".join(x["content"] for x in hit_a)
        self.assertIn("胖橘猫", contents_a)
        self.assertIn("鸡肉冻干", contents_a)

        # Exclude key blocks match
        hit_excl = df.match_lorebook_entries(
            state, is_group=False, target_id="wxid_A", query_text="今天喝了速溶咖啡"
        )
        self.assertEqual(hit_excl, [])

        # Strict isolation: wxid_B and room-A cannot see person:wxid_A
        hit_b = df.match_lorebook_entries(
            state, is_group=False, target_id="wxid_B", query_text="小橘和群主在深海"
        )
        contents_b = " ".join(x["content"] for x in hit_b)
        self.assertIn("深海珊瑚礁", contents_b)
        self.assertNotIn("胖橘猫", contents_b)
        self.assertNotIn("老王", contents_b)

        hit_grp = df.match_lorebook_entries(
            state, is_group=True, target_id="room-A", query_text="小橘和群主在深海"
        )
        contents_grp = " ".join(x["content"] for x in hit_grp)
        self.assertIn("老王", contents_grp)
        self.assertIn("深海珊瑚礁", contents_grp)
        self.assertNotIn("胖橘猫", contents_grp)

    def test_lorebook_dedups_against_memory_and_caps_items_and_chars(self):
        state = {}
        df.add_lorebook_entry(state, "person:wxid_cap", ["测试词"], "对方养了一只爱吃冻干的胖橘猫", priority=90)
        for idx in range(5):
            df.add_lorebook_entry(
                state,
                "person:wxid_cap",
                [f"测试词{idx}", "测试词"],
                f"第{idx}号设定卡内容：" + ("星海奇闻" * 28),
                priority=80 - idx,
            )
        hits = df.match_lorebook_entries(
            state,
            is_group=False,
            target_id="wxid_cap",
            query_text="聊聊测试词吧",
            existing_memory_lines="- [长期事实] 对方养了一只爱吃冻干的胖橘猫",
        )
        # Duplicated memory line skipped, total items <= 3 and total chars <= 350
        self.assertTrue(all("胖橘猫" not in x["content"] for x in hits))
        self.assertLessEqual(len(hits), df.LOREBOOK_MAX_INJECT_ITEMS)
        self.assertLessEqual(sum(len(x["content"]) for x in hits), df.LOREBOOK_MAX_INJECT_CHARS)

    async def test_lorebook_injects_into_tier3_only_preserving_prefix_cache_and_moments_isolation(self):
        df.add_lorebook_entry(
            self.listener._state,
            "person:wxid_test",
            ["暗语星星"],
            "PRIVATE-LORE-SENTINEL：约定看到星星就互相发晚安",
            priority=90,
        )
        # Turn 1: no lorebook match
        await self.ask("今天天气真不错")
        p1 = self.last_payload()["messages"]
        sys1 = p1[0]["content"]
        user1 = p1[-1]["content"]
        self.assertNotIn("PRIVATE-LORE-SENTINEL", sys1)
        self.assertNotIn("PRIVATE-LORE-SENTINEL", user1)

        # Turn 2: lorebook matches -> Tier-1 system prompt MUST be byte-identical, lore only in Tier-3
        await self.ask("今晚有暗语星星哦")
        p2 = self.last_payload()["messages"]
        sys2 = p2[0]["content"]
        user2 = p2[-1]["content"]
        self.assertEqual(sys1, sys2, "Lorebook 不得污染 Tier-1 system_prompt")
        self.assertIn("PRIVATE-LORE-SENTINEL", user2)
        self.assertIn("<turn-context>", user2)

        # Public moment generation must NEVER read person:* lorebook
        self.requests.clear()
        await self.listener._generate_and_post_moment()
        moment_sys = self.last_payload()["messages"][0]["content"]
        self.assertNotIn("PRIVATE-LORE-SENTINEL", moment_sys)

    async def test_lorebook_commands_and_global_owner_auth(self):
        # Private user adds local triggered memory via unified "大肥鱼 记忆 记住 词=内容"
        ctx_add = await self.ask("大肥鱼 记忆 记住 猫咪/小橘/!狗 = 小橘是一只胖橘猫", sender="wxid_user1", room="wxid_user1")
        self.assertIn("私聊触发记忆", self.reply_text(ctx_add))
        self.assertEqual(len(df.list_lorebook_entries(self.listener._state, "person:wxid_user1")), 1)

        # Unified "大肥鱼 记忆" view shows it
        ctx_list = await self.ask("大肥鱼 记忆", sender="wxid_user1", room="wxid_user1")
        self.assertIn("小橘是一只胖橘猫", self.reply_text(ctx_list))

        # Non-owner denied global add
        ctx_deny = await self.ask("大肥鱼 记忆 记住 全局 暗号 = 秘密", sender="wxid_user1", room="wxid_user1")
        self.assertIn("主人", self.reply_text(ctx_deny))
        self.assertEqual(df.list_lorebook_entries(self.listener._state, "global"), [])

        # Owner in group denied global add
        ctx_grp_deny = await self.ask("大肥鱼 记忆 记住 全局 暗号 = 秘密", group=True, room="room-A", sender="wxid_owner")
        self.assertIn("私聊", self.reply_text(ctx_grp_deny))
        self.assertEqual(df.list_lorebook_entries(self.listener._state, "global"), [])

        # Owner in private allowed global add & delete
        ctx_ok = await self.ask("大肥鱼 记忆 记住 全局 珊瑚礁 = 大肥鱼老家在珊瑚礁", sender="wxid_owner", room="wxid_owner")
        self.assertIn("全局公开记忆", self.reply_text(ctx_ok))
        self.assertEqual(len(df.list_lorebook_entries(self.listener._state, "global")), 1)

        ctx_del = await self.ask("大肥鱼 记忆 忘掉 全局 珊瑚礁", sender="wxid_owner", room="wxid_owner")
        self.assertIn("划掉", self.reply_text(ctx_del))
        self.assertEqual(df.list_lorebook_entries(self.listener._state, "global"), [])


class OrganicScheduleAndStylePrefTests(Phase123Harness):
    """Phase 3: 有机生活事件表（自动跳过/生活火花/2次红线）+ 私聊隐式风格旋钮。"""

    def test_organic_schedule_fields_and_hour_stable_formatting(self):
        state = {}
        day1 = datetime(2026, 12, 10, 10, 0, tzinfo=wl.TZ)
        sched = df.get_or_create_daily_schedule(state, day1)
        self.assertIn("moment_skip_today", sched)
        self.assertIsInstance(sched["moment_skip_today"], bool)
        self.assertIsInstance(sched.get("organic_sparks"), list)
        self.assertGreaterEqual(len(sched["organic_sparks"]), 1)

        # Hour-boundary stability: format_daily_schedule_line stays identical within the same hour
        line_a = df.format_daily_schedule_line(sched, hour=15)
        line_b = df.format_daily_schedule_line(sched, hour=15)
        self.assertEqual(line_a, line_b)

        # Active spark lookup respects time window and consumed_ids
        spark0 = sched["organic_sparks"][0]
        sp_h, sp_m = divmod(int(spark0["minute"]) + 10, 60)
        hit = df.pick_active_organic_spark(sched, datetime(2026, 12, 10, sp_h, sp_m, tzinfo=wl.TZ))
        self.assertIsNotNone(hit)
        self.assertEqual(hit["id"], spark0["id"])

        hit_consumed = df.pick_active_organic_spark(
            sched,
            datetime(2026, 12, 10, sp_h, sp_m, tzinfo=wl.TZ),
            consumed_ids=[spark0["id"]],
        )
        self.assertIsNone(hit_consumed)

    async def test_auto_moments_honors_moment_skip_today_while_manual_still_works(self):
        self.listener._state["auto_moments_enabled"] = True
        self.listener._state["daily_schedule"] = {
            "date": "2026-12-10",
            "wake": "早起",
            "breakfast": "豆浆",
            "lunch": "排骨饭",
            "dinner": "乌冬面",
            "activity": "听歌",
            "small_event": "捡到糖",
            "moment_skip_today": True,
            "organic_sparks": [{"id": "2026-12-10-s1", "minute": 900, "topic": "果茶洒键盘边上"}],
        }
        self.listener._generate_and_post_moment = AsyncMock(return_value=("测试动态", None))
        fixed = SimpleNamespace(now=lambda _: datetime(2026, 12, 10, 15, 30, tzinfo=wl.TZ))
        with patch.object(wl.asyncio, "sleep", AsyncMock(side_effect=[None, asyncio.CancelledError()])), \
                patch.object(wl, "datetime", fixed):
            with self.assertRaises(asyncio.CancelledError):
                await self.listener._auto_moments_loop()
        self.listener._generate_and_post_moment.assert_not_awaited()
        self.assertEqual(self.listener._state.get("lastAutoMomentDate"), "2026-12-10")
        self.assertEqual(self.listener._state.get("autoMomentTargetMin"), -1)

        # Manual owner command still publishes regardless of moment_skip_today
        ctx = await self.ask("大肥鱼 朋友圈 发 今天想晒太阳", sender="wxid_owner", room="wxid_owner")
        self.listener._generate_and_post_moment.assert_awaited_once_with("今天想晒太阳")
        self.assertIn("测试动态", self.reply_text(ctx))

    async def test_speak_up_uses_organic_spark_and_enforces_max_two_unanswered_cap(self):
        now_dt = datetime(2026, 12, 10, 15, 15, tzinfo=wl.TZ)
        self.listener._state["daily_schedule"] = {
            "date": "2026-12-10",
            "wake": "早起",
            "breakfast": "豆浆",
            "lunch": "排骨饭",
            "dinner": "乌冬面",
            "activity": "听歌",
            "small_event": "捡到糖",
            "moment_skip_today": False,
            "organic_sparks": [{"id": "2026-12-10-s1", "minute": 900, "topic": "ORGANIC-SPARK-SENTINEL-云朵像鲸鱼"}],
        }
        now_ms = int(time.time() * 1000)
        u = self.listener._get_user_state("wxid_su")
        u["hasPrivateChat"] = True
        u["lastChatAt"] = now_ms - 5 * 3600 * 1000
        u["speakUpCountSinceReply"] = 0

        fixed = SimpleNamespace(now=lambda _: now_dt)
        with patch.object(wl, "datetime", fixed):
            rep, _ = await self.listener._trigger_speak_up_for_user("wxid_su", manual=False)
        self.assertTrue(rep)
        sent_user_prompt = self.last_payload()["messages"][-1]["content"]
        self.assertIn("ORGANIC-SPARK-SENTINEL-云朵像鲸鱼", sent_user_prompt)
        self.assertIn("2026-12-10-s1", u["usedSparkIds"])
        self.assertEqual(u["speakUpCountSinceReply"], 1)

        # Hard cap check: when speakUpCountSinceReply == 2, even an unconsumed spark NEVER triggers speak-up
        u["speakUpCountSinceReply"] = 2
        u["lastSpeakUpAt"] = now_ms - 5 * 3600 * 1000
        u["lastChatAt"] = now_ms - 10 * 3600 * 1000
        u["usedSparkIds"] = []
        self.listener._trigger_speak_up_for_user = AsyncMock()
        with patch.object(wl.random, "uniform", return_value=1.0), \
                patch.object(wl.asyncio, "sleep", AsyncMock(side_effect=[None, asyncio.CancelledError()])), \
                patch.object(wl, "datetime", fixed):
            with self.assertRaises(asyncio.CancelledError):
                await self.listener._speak_up_loop()
        self.listener._trigger_speak_up_for_user.assert_not_awaited()

    async def test_private_style_pref_ema_and_tier3_only_hint(self):
        u = self.listener._get_user_state("wxid_style")
        # Media placeholders must be ignored
        df.update_private_style_pref(u, "[图片]")
        df.update_private_style_pref(u, "[动画表情]")
        self.assertEqual(u.get("style_pref", {}).get("turns", 0), 0)

        # 9 short turns -> still below 10-turn threshold
        for _ in range(9):
            df.update_private_style_pref(u, "嗯好", prev_bot_text="你今天吃啥了？")
        self.assertEqual(df.build_style_pref_hint(u), "")

        # 10th short turn -> activates short-message & low-question-engage soft hint
        df.update_private_style_pref(u, "还行", prev_bot_text="累不累呀？")
        hint = df.build_style_pref_hint(u)
        self.assertIn("简短利落", hint)
        self.assertIn("少用反问句", hint)

        # Verify hint goes into Tier-3 <turn-context> only, NOT Tier-1 system_prompt, and skipped on voice requests
        await self.ask("晚上好呀", sender="wxid_style", room="wxid_style")
        p_txt = self.last_payload()["messages"]
        self.assertNotIn("聊天节奏微调", p_txt[0]["content"])
        self.assertIn("聊天节奏微调", p_txt[-1]["content"])

        await self.ask("大肥鱼 发语音", sender="wxid_style", room="wxid_style")
        p_voice = self.last_payload()["messages"]
        self.assertNotIn("聊天节奏微调", p_voice[-1]["content"])
        # Explicit conversation_settings untouched
        self.assertNotIn("person:wxid_style", self.listener._state.get("conversation_settings") or {})

        # Long-message user triggers expanded-reply hint
        u_long = self.listener._get_user_state("wxid_long")
        for _ in range(10):
            df.update_private_style_pref(
                u_long,
                "今天下午我在公司把那个复杂的数据管道重构了一遍，顺手把缓存命中率和日志监控都重新压测了一轮，感觉顺畅多了",
            )
        self.assertIn("更细致展开", df.build_style_pref_hint(u_long))


if __name__ == "__main__":
    unittest.main()
