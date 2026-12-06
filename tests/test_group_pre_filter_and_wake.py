"""Regression tests for v0.5.7 group pre-filter event hook, wake fixes & continuation window:
- Subscribe to `events.GroupMessageReceived` so non-@ group messages reach context buffer,
  active continuation, proactive interjection, random repeat, and sticker stealing even when
  LangBot `group-respond-rules` (`at: true`) is enabled.
- Deliver replies safely on Pydantic `GroupMessageReceived` (no `reply_message_chain` field)
  via `await event_ctx.reply(chain)` + `prevent_default()`, while leaving unhandled messages
  and sibling plugin commands (`签到`/`问道`/`vivo`) untouched (no `prevent_default()`).
- Extract `sender` and `source_platform_object` from nested `event.message_event`.
- Fix `_is_group_woken` / `_is_explicit_at_wake` / `_strip_wake_prefix` for inline/trailing
  `@<bot>` mentions and trailing CJK/punctuated ASCII bot names without false-waking on
  ordinary English ("I am free", "feel free").
- Widen active continuation windows (90s same-speaker, 60s other-member with `quiet_speakers`
  suppression, 120s substantive topic-keyword echo like "除了火锅勒").
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langbot_plugin.api.entities import events
from langbot_plugin.api.entities.builtin.platform import entities as platform_entities
from langbot_plugin.api.entities.builtin.platform import events as platform_events
from langbot_plugin.api.entities.builtin.platform.message import At, MessageChain, Plain

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from components.event_listeners import diana_features as df  # noqa: E402
from components.event_listeners import whale_listener as wl  # noqa: E402
from components.whale_core import commands as cmd_mod  # noqa: E402


class _FakeGroupEventCtx:
    """Wraps a real Pydantic `events.GroupMessageReceived` event for unit tests."""

    def __init__(self, event: events.GroupMessageReceived, bot_uuid: str = "bot-wcf"):
        self.event = event
        self.query_id = f"q-{time.time_ns()}"
        self._bot_uuid = bot_uuid
        self._prevented = False
        self.replied_chains: list[MessageChain] = []

    def is_prevented_default(self) -> bool:
        return self._prevented

    def prevent_default(self) -> None:
        self._prevented = True

    async def get_bot_uuid(self) -> str:
        return self._bot_uuid

    async def reply(self, message_chain: MessageChain, quote_origin: bool = False) -> None:
        self.replied_chains.append(message_chain)


def _make_group_message_received(
    text: str,
    *,
    room_id: str = "49294517072@chatroom",
    sender_id: str = "wxid_member1",
    sender_name: str = "八杯水",
    is_at: bool = False,
    at_target: str | None = None,
) -> _FakeGroupEventCtx:
    comps = []
    if at_target:
        comps.append(At(target=at_target))
    comps.append(Plain(text=text))
    chain = MessageChain(comps)
    raw_obj = {"is_at": is_at, "content": text, "sender": sender_id, "sender_name": sender_name}
    legacy_msg = platform_events.GroupMessage(
        sender=platform_entities.GroupMember(
            id=sender_id,
            member_name=sender_name,
            permission=platform_entities.Permission.Member,
            group=platform_entities.Group(
                id=room_id,
                name="测试群",
                permission=platform_entities.Permission.Member,
            ),
            special_title="",
        ),
        message_chain=chain,
        time=int(time.time()),
        source_platform_object=raw_obj,
    )
    ev = events.GroupMessageReceived(
        launcher_type="group",
        launcher_id=room_id,
        sender_id=sender_id,
        message_event=legacy_msg,
        message_chain=chain,
    )
    return _FakeGroupEventCtx(ev)


class TrailingAtAndWakeTests(unittest.TestCase):
    """Inline/trailing @<bot> and trailing name wake without English false positives."""

    def test_trailing_and_inline_at_wake_and_strip(self):
        fake_names = ("Free", "wxid_bot_demo", "大肥鱼")
        should_wake = [
            "三个人一起吃的@Free\u2005",
            "大冬天是吃海鲜的季节吗@Free\u2005",
            "行，菏泽哪个店最贵@Free\u2005",
            "真的吗@Free？",
            "@张三 三个人一起吃的@Free\u2005",
            "你觉得呢，Free?",
            "帮我看看, Free",
            "今天吃啥 大肥鱼",
            "今天吃啥，大肥鱼？",
            "Free?",
        ]
        must_not_wake = [
            "I am free",
            "feel free",
            "今天好 free",
            "tax-free",
            "alice@free.com",
            "发邮件给 test@Free",
            "https://github.com/a251231/free",
            "@张三 吃啥",
            "我们都想好吃啥了",
        ]
        with patch.object(df, "get_dynamic_bot_names", return_value=fake_names):
            for text in should_wake:
                with self.subTest(should_wake=text):
                    self.assertTrue(wl.WhaleListener._is_group_woken(None, text, {}))
            for text in must_not_wake:
                with self.subTest(must_not_wake=text):
                    self.assertFalse(wl.WhaleListener._is_group_woken(None, text, {}))

            # Explicit @ wake handles trailing punctuation without space
            self.assertTrue(wl.WhaleListener._is_explicit_at_wake(None, "真的吗@Free？", {}))
            self.assertTrue(wl.WhaleListener._is_explicit_at_wake(None, "三个人一起吃的@Free\u2005", {}))

            # _strip_wake_prefix removes trailing/inline @Free cleanly without corrupting emails
            self.assertEqual(wl.WhaleListener._strip_wake_prefix("三个人一起吃的@Free\u2005"), "三个人一起吃的")
            self.assertEqual(wl.WhaleListener._strip_wake_prefix("真的吗@Free？"), "真的吗？")
            self.assertEqual(wl.WhaleListener._strip_wake_prefix("联系 alice@free.com"), "联系 alice@free.com")


class GroupMessageReceivedAndContinuationTests(unittest.IsolatedAsyncioTestCase):
    """Real Pydantic GroupMessageReceived dispatch, meta extraction, and continuation windows."""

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
        self.listener._state["enabled_groups"] = ["49294517072@chatroom"]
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

    async def test_initialize_registers_group_message_received_hook(self):
        registered = []
        orig_handler = self.listener.handler

        def _capture_handler(event_cls):
            registered.append(event_cls)
            return orig_handler(event_cls)

        with patch.object(self.listener, "handler", side_effect=_capture_handler):
            await self.listener.initialize()
            try:
                self.assertIn(events.GroupMessageReceived, registered)
                self.assertNotIn(events.GroupNormalMessageReceived, registered)
                self.assertIn(events.PersonNormalMessageReceived, registered)
            finally:
                await self.listener.shutdown()

    async def test_command_reply_works_on_pydantic_group_message_received_without_reply_chain_field(self):
        ctx = _make_group_message_received("大肥鱼 帮助")
        self.assertFalse(hasattr(ctx.event, "reply_message_chain"))
        await self.listener._handle_chat(ctx, is_group=True)
        self.assertTrue(ctx.is_prevented_default())
        self.assertEqual(len(ctx.replied_chains), 1)
        self.assertIn("大肥鱼", str(ctx.replied_chains[0]))

    async def test_disabled_group_and_sibling_plugin_commands_do_not_prevent_default(self):
        # 1) Disabled group plain message: never calls prevent_default
        ctx_disabled = _make_group_message_received("吃火锅吗", room_id="99999@chatroom")
        await self.listener._handle_chat(ctx_disabled, is_group=True)
        self.assertFalse(ctx_disabled.is_prevented_default())
        self.assertEqual(ctx_disabled.replied_chains, [])

        # 2) Enabled group sibling plugin command: never triggers repeat or interject or prevent_default
        with (
            patch.object(df, "check_group_random_repeat", return_value="签到") as mock_rep,
            patch.object(df, "record_group_message_for_interject", return_value=True) as mock_interj,
            patch.object(df, "resolve_user_display_name", AsyncMock(return_value="八杯水")),
            patch.object(df, "refresh_dynamic_bot_names", AsyncMock(return_value=None)),
        ):
            for cmd_txt in ("签到", "问道签到", "vivo积分"):
                ctx_cmd = _make_group_message_received(cmd_txt)
                await self.listener._handle_chat(ctx_cmd, is_group=True)
                self.assertFalse(ctx_cmd.is_prevented_default())
            mock_rep.assert_not_called()
            mock_interj.assert_not_called()

    async def test_nested_message_event_extracts_sender_name_and_is_at(self):
        ctx = _make_group_message_received("吃啥好呢", sender_name="八杯水", is_at=True)
        ev_sender, ev_raw = self.listener._extract_event_meta(ctx.event)
        self.assertEqual(getattr(ev_sender, "member_name", ""), "八杯水")
        self.assertTrue(isinstance(ev_raw, dict) and ev_raw.get("is_at") is True)
        self.assertTrue(self.listener._is_group_woken(ctx.event.message_chain, "吃啥好呢", ev_raw))

    async def test_active_continuation_windows_topic_echo_and_quiet_speakers(self):
        room = "49294517072@chatroom"
        session_key = f"bot-wcf:group:{room}"
        now = time.time()

        # Simulate Dafeiyu just replied about 火锅 to speaker A
        self.listener._record_group_bot_activity(session_key, "wxid_A", "这还用想 火锅啊 一锅下去整个人都活过来了")

        # 1) Same speaker 85s later (<= 90s Golden Window) -> True
        self.listener._group_active_conv[session_key]["last_bot_ts"] = now - 85.0
        self.assertTrue(
            self.listener._should_check_active_continuation(
                room, "wxid_A", None, "适合多人一起吃的呢", {}, session_key=session_key
            )
        )

        # 2) Other group member 45s later (<= 60s Hot Group Window) -> True
        self.listener._group_active_conv[session_key]["last_bot_ts"] = now - 45.0
        self.assertTrue(
            self.listener._should_check_active_continuation(
                room, "wxid_B", None, "那明天呢", {}, session_key=session_key
            )
        )

        # 3) Other group member 107s later echoing substantive topic word ("火锅") -> True
        self.listener._group_active_conv[session_key]["last_bot_ts"] = now - 107.0
        self.assertTrue(
            self.listener._should_check_active_continuation(
                room, "wxid_B", None, "除了火锅勒", {}, session_key=session_key
            )
        )

        # 4) Other group member 107s later with unrelated / stopword-only text -> False
        self.assertFalse(
            self.listener._should_check_active_continuation(
                room, "wxid_B", None, "我们明天一起去吗", {}, session_key=session_key
            )
        )
        self.assertFalse(cmd_mod._shares_topic_keyword("我们明天去吗", "明天可以一起去啊"))
        self.assertTrue(cmd_mod._shares_topic_keyword("除了火锅勒", "这还用想 火锅啊 一锅下去整个人都活过来了"))

        # 5) Once continuation judges speaker B off-topic, B enters quiet_speakers and won't re-trigger within 60s
        self.listener._group_active_conv[session_key]["last_bot_ts"] = now - 25.0
        with (
            patch.object(df, "resolve_user_display_name", AsyncMock(return_value="路人乙")),
            patch.object(df, "refresh_dynamic_bot_names", AsyncMock(return_value=None)),
            patch.object(df, "evaluate_group_active_continuation", AsyncMock(return_value=(False, "", "聊工作", 50))),
        ):
            ctx_b1 = _make_group_message_received("物料今天到货了吗", sender_id="wxid_B", sender_name="路人乙")
            await self.listener._handle_chat(ctx_b1, is_group=True)
            self.assertFalse(ctx_b1.is_prevented_default())
        self.assertIn("wxid_B", self.listener._group_active_conv[session_key]["quiet_speakers"])
        self.assertFalse(
            self.listener._should_check_active_continuation(
                room, "wxid_B", None, "明天几点开会", {}, session_key=session_key
            )
        )

        # 6) New bot reply resets quiet_speakers
        self.listener._record_group_bot_activity(session_key, "wxid_A", "烤红薯啊")
        self.assertEqual(self.listener._group_active_conv[session_key]["quiet_speakers"], set())


if __name__ == "__main__":
    unittest.main()
