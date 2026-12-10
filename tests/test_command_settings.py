"""统一 6 模块设置、作用域隔离与引导式数字菜单状态机的集成测试。"""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

import test_review_regressions as harness
from components.event_listeners import diana_features as df
from components.event_listeners import whale_listener as wl


class CommandSettingsRegressions(harness.ListenerHarness):
    def reply(self, ctx):
        chain = ctx.event.reply_message_chain or []
        return "\n".join(getattr(comp, "text", "") for comp in chain)

    async def test_help_is_short_guided_menu_and_bare_name_chats_normally(self):
        result = self.reply(await self.ask("大肥鱼 帮助"))
        for word in ("状态", "设置", "记忆", "朋友圈", "好友"):
            self.assertIn(word, result)
        self.assertLessEqual(len(result.splitlines()), 10)
        self.assertFalse(self.requests)

        # 单发「大肥鱼」必须走正常聊天，不弹数字菜单
        await self.ask("大肥鱼")
        self.assertTrue(self.requests)

    async def test_help_and_settings_work_in_disabled_group(self):
        self.listener._state["enabled_groups"] = []
        for command in ("大肥鱼 帮助", "大肥鱼 设置"):
            with self.subTest(command=command):
                result = self.reply(await self.ask(command, group=True, room="room-A"))
                self.assertTrue(result)
                self.assertIn("本群", result)
                self.assertFalse(self.requests)
        self.assertEqual(self.listener._state["enabled_groups"], [])

    async def test_profile_is_applied_to_current_group_only(self):
        result = self.reply(await self.ask("大肥鱼 设置 安静", group=True, room="room-A"))
        self.assertIn("本群", result)
        self.assertIn("安静", result)
        other = self.reply(await self.ask("大肥鱼 设置", group=True, room="room-B"))
        self.assertNotIn("档位：安静", other)
        self.assertNotEqual(self.listener._state.get("group_interject_enabled"), False)

    async def test_private_profile_does_not_change_another_user(self):
        result = self.reply(await self.ask("大肥鱼 设置 安静"))
        self.assertIn("当前私聊", result)
        self.assertIn("档位：安静", result)
        other = self.reply(await self.ask("大肥鱼 设置", sender="wxid_other", room="wxid_other"))
        self.assertNotIn("档位：安静", other)

    async def test_profile_does_not_change_voice_mode_or_moments(self):
        self.listener._state.update({"voice_reply_enabled": True, "mode": "sweet", "auto_moments_enabled": False})
        await self.ask("大肥鱼 设置 安静", group=True, room="room-A")
        result = self.reply(await self.ask("大肥鱼 设置 高级", group=True, room="room-A"))
        self.assertIn("语音：开", result)
        self.assertIn("甜宠", result)
        self.assertFalse(self.listener._state["auto_moments_enabled"])

    async def test_quiet_profile_blocks_unprompted_continuation(self):
        await self.ask("大肥鱼 设置 安静", group=True, room="room-A")
        self.listener._group_active_conv["bot-A:group:room-A"] = {"last_speaker_id": "wxid_test", "last_bot_ts": time.time()}
        judge = self._patch(df, "evaluate_group_active_continuation", AsyncMock(return_value=(False, "", "", 0)))
        await self.ask("接着刚才的话题", group=True, room="room-A")
        judge.assert_not_awaited()
        self.assertFalse(self.requests)

    async def test_quiet_profile_blocks_automatic_shared_link_reply(self):
        await self.ask("大肥鱼 设置 安静", group=True, room="room-A")
        parser = self._patch(df, "extract_and_parse_link", AsyncMock(return_value=("分享链接", None)))
        await self.ask("https://www.bilibili.com/video/BV1234567890", group=True, room="room-A")
        parser.assert_not_awaited()
        self.assertFalse(self.requests)

    async def test_quiet_profile_still_answers_explicit_wake(self):
        await self.ask("大肥鱼 设置 安静", group=True, room="room-A")
        await self.ask("大肥鱼 今天怎么样", group=True, room="room-A")
        self.assertTrue(self.requests)

    async def test_balanced_profile_does_not_repeat_group_messages(self):
        await self.ask("大肥鱼 设置 均衡", group=True, room="room-A")
        self._patch(df, "evaluate_group_interject", AsyncMock(return_value=(False, "", "", 0)))
        direct = self._patch(self.listener, "_reply_group_no_at", AsyncMock())
        with patch.object(df.random, "random", return_value=0.0):
            await self.ask("大家好", group=True, room="room-A", sender="wxid_A")
            await self.ask("大家好", group=True, room="room-A", sender="wxid_B")
        direct.assert_not_awaited()

    async def test_lively_profile_can_repeat_group_messages(self):
        await self.ask("大肥鱼 设置 热闹", group=True, room="room-A")
        self._patch(df, "evaluate_group_interject", AsyncMock(return_value=(False, "", "", 0)))
        direct = self._patch(self.listener, "_reply_group_no_at", AsyncMock())
        with patch.object(df.random, "random", return_value=0.0):
            await self.ask("大家好", group=True, room="room-A", sender="wxid_A")
            await self.ask("大家好", group=True, room="room-A", sender="wxid_B")
        direct.assert_awaited_once()

    async def test_enable_and_disable_are_conversation_scoped(self):
        await self.ask("大肥鱼 设置 关闭", group=True, room="room-A")
        self.assertNotIn("room-A", self.listener._state["enabled_groups"])
        self.assertIn("room-B", self.listener._state["enabled_groups"])
        await self.ask("大肥鱼 设置 开启", group=True, room="room-A")
        self.assertIn("room-A", self.listener._state["enabled_groups"])
        await self.ask("大肥鱼 设置 关闭")
        self.assertTrue(self.listener._state["enabled"])
        await self.ask("普通私聊")
        self.assertFalse(self.requests)
        await self.ask("普通私聊", sender="wxid_other", room="wxid_other")
        self.assertTrue(self.requests)

    async def test_invalid_setting_does_not_call_model(self):
        before = json.dumps(self.listener._state, sort_keys=True)
        result = self.reply(await self.ask("大肥鱼 设置 不存在的档位"))
        self.assertIn("安静", result)
        self.assertFalse(self.requests)
        self.assertEqual(json.dumps(self.listener._state, sort_keys=True), before)

    async def test_non_owner_cannot_enable_global_auto_moments(self):
        self.listener._state["auto_moments_enabled"] = False
        result = self.reply(await self.ask("大肥鱼 设置 自动朋友圈 开启"))
        self.assertFalse(self.listener._state["auto_moments_enabled"])
        self.assertIn("主人", result)

    async def test_owner_can_enable_auto_moments_in_private(self):
        prior = self.listener._get_config_str
        self.listener._get_config_str = lambda key, default: "wxid_test" if key == "owner_ids" else prior(key, default)
        self.listener._state["auto_moments_enabled"] = False
        result = self.reply(await self.ask("大肥鱼 设置 自动朋友圈 开启"))
        self.assertTrue(self.listener._state["auto_moments_enabled"])
        self.assertIn("全局", result)

    async def test_group_cannot_change_global_moments(self):
        prior = self.listener._get_config_str
        self.listener._get_config_str = lambda key, default: "wxid_test" if key == "owner_ids" else prior(key, default)
        self.listener._state["auto_moments_enabled"] = False
        result = self.reply(await self.ask("大肥鱼 设置 自动朋友圈 开启", group=True, room="room-A"))
        self.assertFalse(self.listener._state["auto_moments_enabled"])
        self.assertIn("私聊", result)

    async def test_new_install_does_not_auto_publish_moments(self):
        with patch.object(wl.os.path, "exists", return_value=False):
            state = wl.WhaleListener._load_persistent_state(self.listener)
        self.assertFalse(state["auto_moments_enabled"])
        self.assertTrue(state["auto_accept_friend_enabled"])

    async def test_owner_can_toggle_auto_accept_friend_in_private(self):
        prior = self.listener._get_config_str
        self.listener._get_config_str = lambda key, default: "wxid_test" if key == "owner_ids" else prior(key, default)
        res_off = self.reply(await self.ask("大肥鱼 设置 自动同意好友 关闭"))
        self.assertFalse(self.listener._state["auto_accept_friend_enabled"])
        self.assertIn("自动同意好友关闭", res_off)
        res_on = self.reply(await self.ask("大肥鱼 设置 自动同意好友 开启"))
        self.assertTrue(self.listener._state["auto_accept_friend_enabled"])
        self.assertIn("自动同意好友开启", res_on)

    async def test_lively_profile_judges_after_four_plain_messages(self):
        judge = self._patch(df, "evaluate_group_interject", AsyncMock(return_value=(False, "", "", 0)))
        await self.ask("大肥鱼 设置 热闹", group=True, room="room-A")
        for index in range(4):
            await self.ask(f"甲乙丙丁{index}", group=True, room="room-A")
        judge.assert_awaited_once()

    async def test_balanced_profile_waits_for_eight_plain_messages(self):
        judge = self._patch(df, "evaluate_group_interject", AsyncMock(return_value=(False, "", "", 0)))
        await self.ask("大肥鱼 设置 均衡", group=True, room="room-A")
        for index in range(4):
            await self.ask(f"甲乙丙丁{index}", group=True, room="room-A")
        judge.assert_not_awaited()

    async def test_group_profiles_use_separate_interjection_cooldowns(self):
        judge = self._patch(df, "evaluate_group_interject", AsyncMock(return_value=(False, "", "", 0)))
        for profile, room, calls in (("均衡", "room-A", 0), ("热闹", "room-B", 1)):
            with self.subTest(profile=profile):
                await self.ask(f"大肥鱼 设置 {profile}", group=True, room=room)
                self.listener._group_interject_meta[f"bot-A:group:{room}"] = {
                    "last_judge_ts": time.time() - 130, "unjudged_count": 7,
                }
                judge.reset_mock()
                await self.ask("甲乙丙丁", group=True, room=room)
                self.assertEqual(judge.await_count, calls)

    async def test_private_voice_switch_only_changes_current_user(self):
        self.listener._state["voice_reply_enabled"] = True
        self.model_reply = "今天过得还不错呀"
        voice = self._patch(df, "synthesize_and_send_wcf_voice", AsyncMock(return_value=False))
        await self.ask("大肥鱼 设置 语音 关闭")
        with patch.object(wl.random, "random", return_value=0.0):
            await self.ask("今天怎么样")
            voice.assert_not_awaited()
            await self.ask("今天怎么样", sender="wxid_other", room="wxid_other")
        voice.assert_awaited_once()
        self.assertTrue(self.listener._state["voice_reply_enabled"])

    async def test_background_speak_up_respects_private_profile(self):
        await self.ask("大肥鱼 设置 安静")
        last_chat = int(time.time() * 1000) - 3600000
        self.listener._state["users"] = {
            "wxid_test": {"hasPrivateChat": True, "lastChatAt": last_chat},
            "wxid_other": {"hasPrivateChat": True, "lastChatAt": last_chat},
        }
        self.listener._trigger_speak_up_for_user = AsyncMock()
        await harness.ListenerRegressions.one_loop_iteration(self, self.listener._speak_up_loop)
        self.listener._trigger_speak_up_for_user.assert_awaited_once_with("wxid_other", manual=False)

    async def test_group_mode_does_not_change_private_persona(self):
        await self.ask("大肥鱼 设置 模式 甜宠", group=True, room="room-A")
        group = self.reply(await self.ask("大肥鱼 设置 高级", group=True, room="room-A"))
        private = self.reply(await self.ask("大肥鱼 设置 高级"))
        self.assertIn("人格：甜宠", group)
        self.assertIn("人格：活人", private)

    async def test_settings_survive_save_and_reload_with_legacy_defaults(self):
        self.listener._state["auto_moments_enabled"] = True
        self.listener._state["voice_reply_enabled"] = True
        await self.ask("大肥鱼 设置 安静", group=True, room="room-A")
        with tempfile.TemporaryDirectory() as directory, patch.object(wl, "STATE_FILE", str(Path(directory) / "state.json")):
            wl.WhaleListener._save_persistent_state(self.listener)
            loaded = wl.WhaleListener._load_persistent_state(self.listener)
        self.listener._state = loaded
        current = self.reply(await self.ask("大肥鱼 设置 高级", group=True, room="room-A"))
        self.assertIn("档位：安静", current)
        self.assertIn("语音：开", current)
        self.assertTrue(loaded["auto_moments_enabled"])
        self.assertTrue(loaded["voice_reply_enabled"])

    async def test_mode_switch_clears_short_history(self):
        session_key = "bot-A:person:wxid_test:wxid_test"
        self.listener._histories[session_key] = [(time.time(), "assistant", "毒舌旧回复")]
        res1 = self.reply(await self.ask("大肥鱼 设置 模式 甜宠"))
        self.assertIn("人格：甜宠", res1)
        self.assertIn("档位：沿用原设置", res1)
        self.assertNotIn(session_key, self.listener._histories)
        res2 = self.reply(await self.ask("大肥鱼 设置 人格 活人"))
        self.assertIn("人格：活人", res2)


class GuidedMenuTests(harness.ListenerHarness):
    """引导式数字菜单状态机：多级步进、发起人隔离、60s 过期、正常聊天自动退出与高危确认。"""

    def reply(self, ctx):
        chain = ctx.event.reply_message_chain or []
        return "\n".join(getattr(comp, "text", "") for comp in chain)

    def _set_owner(self, owner_id: str = "wxid_owner"):
        prior = self.listener._get_config_str
        self.listener._get_config_str = lambda key, default: owner_id if key == "owner_ids" else prior(key, default)

    async def test_root_to_settings_profile_and_mode_guided_flow(self):
        # 帮助 -> 2(设置) -> 1(档位) -> 3(热闹) -> 2(人格) -> 2(甜宠) -> 4(翻转语音) -> 0(退出)
        r_root = self.reply(await self.ask("大肥鱼 帮助"))
        self.assertIn("2. 设置", r_root)
        r_set = self.reply(await self.ask("2"))
        self.assertIn("1. 档位", r_set)
        r_prof = self.reply(await self.ask("1"))
        self.assertIn("3. 热闹", r_prof)
        r_prof_done = self.reply(await self.ask("3"))
        self.assertIn("档位：热闹", r_prof_done)
        self.assertFalse(self.requests)

        session_key = "bot-A:person:wxid_test:wxid_test"
        self.listener._histories[session_key] = [(time.time(), "assistant", "旧对话")]
        r_mode = self.reply(await self.ask("2"))
        self.assertIn("2. 甜宠", r_mode)
        r_mode_done = self.reply(await self.ask("2"))
        self.assertIn("人格：甜宠", r_mode_done)
        self.assertNotIn(session_key, self.listener._histories)

        r_voice = self.reply(await self.ask("4"))
        self.assertIn("语音：开", r_voice)  # 初始为 False，翻转后为开
        r_exit = self.reply(await self.ask("0"))
        self.assertIn("退出菜单", r_exit)

    async def test_disabled_group_can_be_enabled_via_guided_menu(self):
        self.listener._state["enabled_groups"] = []
        r1 = self.reply(await self.ask("大肥鱼 帮助", group=True, room="room-New", sender="wxid_u1"))
        self.assertIn("回复 2", r1)
        r2 = self.reply(await self.ask("2", group=True, room="room-New", sender="wxid_u1"))
        self.assertIn("3. 开关回应", r2)
        r3 = self.reply(await self.ask("3", group=True, room="room-New", sender="wxid_u1"))
        self.assertIn("回应：开", r3)
        self.assertIn("room-New", self.listener._state["enabled_groups"])
        self.assertFalse(self.requests)

    async def test_group_menu_is_isolated_to_initiator_and_auto_exits_on_normal_chat(self):
        await self.ask("大肥鱼 设置", group=True, room="room-A", sender="wxid_alice")
        # 群友 Bob 发 "1" 绝不能误触发 Alice 的设置菜单
        bob_ctx = await self.ask("1", group=True, room="room-A", sender="wxid_bob")
        self.assertEqual(self.reply(bob_ctx), "")

        # Alice 本人发正常聊天 -> 静默退出菜单，走正常对话而非报错
        await self.ask("大肥鱼 今天吃什么好呢", group=True, room="room-A", sender="wxid_alice")
        self.assertTrue(self.requests)
        self.assertNotIn(("bot-A:group:room-A", "wxid_alice"), self.listener._pending_menus)

    async def test_menu_expires_after_60_seconds(self):
        await self.ask("大肥鱼 设置")
        key = ("bot-A:person:wxid_test:wxid_test", "wxid_test")
        self.listener._pending_menus[key]["ts"] = time.time() - (wl.MENU_TTL_SEC + 5)
        await self.ask("1")
        # 过期后 "1" 不再拦截，正常进入聊天流程
        self.assertTrue(self.requests)

    async def test_memory_guided_menu_add_forget_and_two_step_clear_confirm(self):
        r_mem = self.reply(await self.ask("大肥鱼 记忆"))
        self.assertIn("1. 记住新内容", r_mem)
        # 选 1 -> 输入关键词=内容 精准触发记忆
        r_wait = self.reply(await self.ask("1"))
        self.assertIn("请直接发送要记住的内容", r_wait)
        r_saved = self.reply(await self.ask("咖啡 = 只喝燕麦拿铁"))
        self.assertIn("私聊触发记忆", r_saved)
        self.assertEqual(len(df.list_lorebook_entries(self.listener._state, "person:wxid_test")), 1)

        # 再次进入记忆 -> 选 5(清空) -> 选 0(取消) 不删除 -> 再选 5 -> 选 1(确认) 彻底清空
        await self.ask("大肥鱼 记忆")
        r_conf = self.reply(await self.ask("5"))
        self.assertIn("确认清空", r_conf)
        await self.ask("0")
        self.assertEqual(len(df.list_lorebook_entries(self.listener._state, "person:wxid_test")), 1)
        await self.ask("5")
        r_cleared = self.reply(await self.ask("1"))
        self.assertIn("清空重置", r_cleared)
        self.assertEqual(df.list_lorebook_entries(self.listener._state, "person:wxid_test"), [])

    async def test_owner_moments_and_friends_guided_menus(self):
        self._set_owner("wxid_owner")
        sample_rows = [
            {
                "sns_id": "14800001111222233",
                "author": "wxid_f1",
                "nickname": "阿花",
                "is_self": False,
                "time": "2026-12-10T10:00:00",
                "content": "拼了一套乐高海盗船",
                "media_count": 1,
                "content_type": 1,
                "comments": [
                    {"comment_id": "77", "username": "wxid_c1", "nickname": "小李", "content": "真帅啊"},
                ],
            }
        ]
        self._patch(df, "fetch_wcf_moments", AsyncMock(return_value=(True, sample_rows, "")))
        mock_int = self._patch(df, "interact_wcf_moment", AsyncMock(return_value=(True, "completed", "ok")))

        # 朋友圈 -> 选第 1 条 -> 选 3(回复评论) -> 选第 1 条评论 -> 输入文字完成原生回评
        r_list = self.reply(await self.ask("大肥鱼 朋友圈", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("回复 1~1", r_list)
        r_item = self.reply(await self.ask("1", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("3. 回复某条评论", r_item)
        r_pick = self.reply(await self.ask("3", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("1. 小李：真帅啊", r_pick)
        r_wait = self.reply(await self.ask("1", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("原生回复", r_wait)
        r_done = self.reply(await self.ask("拼了整整一下午呢", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("原生回复", r_done)
        mock_int.assert_awaited_once_with("14800001111222233", "comment", "拼了整整一下午呢", reply_comment_id="77")

        # 好友 -> 回复 1 直接通过第 1 条申请
        self._patch(
            df,
            "fetch_wcf_friend_requests",
            AsyncMock(return_value=(True, {"requests": [{"request_id": "req_1", "sender_id": "wxid_new", "nickname": "小周", "verification": "你好", "status": "pending"}]}, "")),
        )
        mock_acc = self._patch(
            df,
            "accept_wcf_friend_request",
            AsyncMock(return_value=(True, {"sender_id": "wxid_new", "nickname": "小周"}, "ok")),
        )
        self._patch(self.listener, "_greet_newly_accepted_friend", AsyncMock())
        r_fr = self.reply(await self.ask("大肥鱼 好友", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("小周", r_fr)
        r_acc = self.reply(await self.ask("1", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("已通过「小周」", r_acc)
        mock_acc.assert_awaited_once_with("req_1")

    async def test_owner_global_settings_guided_menu(self):
        self._set_owner("wxid_owner")
        self.listener._state["auto_moments_enabled"] = False
        await self.ask("大肥鱼 设置", sender="wxid_owner", room="wxid_owner")
        r_g = self.reply(await self.ask("6", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("1. 自动朋友圈", r_g)
        r_t = self.reply(await self.ask("1", sender="wxid_owner", room="wxid_owner"))
        self.assertIn("自动朋友圈开启", r_t)
        self.assertTrue(self.listener._state["auto_moments_enabled"])

        # 非主人私聊选 6 被拒绝且不改状态
        await self.ask("大肥鱼 设置", sender="wxid_stranger", room="wxid_stranger")
        r_deny = self.reply(await self.ask("6", sender="wxid_stranger", room="wxid_stranger"))
        self.assertIn("主人", r_deny)


if __name__ == "__main__":
    unittest.main()
