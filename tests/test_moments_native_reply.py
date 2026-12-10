"""Regression tests for v0.5.8 native threaded Moments comment reply (`reply_comment_id`)."""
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

_REAL_ASYNC_CLIENT = httpx.AsyncClient


class MomentsNativeReplyCommentTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_interact_wcf_moment_sends_and_validates_reply_comment_id(self):
        captured = []

        def respond(req: httpx.Request) -> httpx.Response:
            self.assertEqual(req.url.path, "/api/interact_moment")
            captured.append(json.loads(req.content))
            return httpx.Response(200, json={"status": 0, "code": "completed", "message": "ok"})

        with patch.object(
            httpx,
            "AsyncClient",
            side_effect=lambda *a, **kw: _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(respond)),
        ):
            ok, code, _ = await df.interact_wcf_moment(
                "15071900661966344762", "comment", "哈哈被发现了", reply_comment_id="90088"
            )
            self.assertTrue(ok)
            self.assertEqual(code, "completed")
            self.assertEqual(
                captured[-1],
                {
                    "sns_id": "15071900661966344762",
                    "action": "comment",
                    "content": "哈哈被发现了",
                    "reply_comment_id": "90088",
                },
            )

            # Invalid reply_comment_id or like+reply_comment_id rejected before HTTP
            for bad_act, bad_txt, bad_cid in (
                ("like", "", "90088"),
                ("comment", "hi", "0"),
                ("comment", "hi", "abc"),
                ("comment", "hi", str(2**64)),
            ):
                ok_bad, code_bad, _ = await df.interact_wcf_moment(
                    "15071900661966344762", bad_act, bad_txt, reply_comment_id=bad_cid
                )
                self.assertFalse(ok_bad)
                self.assertEqual(code_bad, "invalid")
            self.assertEqual(len(captured), 1)

    async def test_owner_manual_reply_moment_comment_command(self):
        now_sec = int(time.time())
        rows = [
            {
                "sns_id": "15071900661966344762",
                "author": "wxid_bot",
                "nickname": "Free",
                "is_self": True,
                "content": "下午拼积木拼到一半突然走神",
                "comments": [
                    {
                        "comment_id": "77001",
                        "username": "wxid_friend_a",
                        "nickname": "阿泽",
                        "content": "拼的啥积木呀",
                        "timestamp": now_sec - 120,
                    },
                    {
                        "comment_id": "77002",
                        "username": "wxid_friend_b",
                        "nickname": "八杯水",
                        "content": "乐高吗",
                        "timestamp": now_sec - 60,
                    },
                ],
            }
        ]
        ev = SimpleNamespace(
            launcher_type="person",
            launcher_id="wxid_owner",
            sender_id="wxid_owner",
            text_message="大肥鱼 回复朋友圈 1 2 是海盗船那套",
            message_chain=MessageChain([Plain(text="大肥鱼 回复朋友圈 1 2 是海盗船那套")]),
            reply_message_chain=None,
            source_platform_object={},
        )
        prevented = []
        ctx = SimpleNamespace(
            event=ev,
            query_id="q-reply-1",
            is_prevented_default=lambda: bool(prevented),
            prevent_default=lambda: prevented.append(True),
            get_bot_uuid=AsyncMock(return_value="bot-1"),
        )
        with (
            patch.object(df, "fetch_wcf_moments", AsyncMock(return_value=(True, rows, ""))),
            patch.object(df, "interact_wcf_moment", AsyncMock(return_value=(True, "completed", "ok"))) as mock_int,
            patch.object(df, "resolve_user_display_name", AsyncMock(return_value="主人")),
            patch.object(df, "refresh_dynamic_bot_names", AsyncMock(return_value=None)),
        ):
            await self.listener._handle_chat(ctx, is_group=False)

        self.assertTrue(prevented)
        mock_int.assert_awaited_once_with(
            "15071900661966344762", "comment", "是海盗船那套", reply_comment_id="77002"
        )
        reply_text = "\n".join(getattr(c, "text", "") for c in (ev.reply_message_chain or []))
        self.assertIn("原生回复 #2「八杯水」", reply_text)
        self.assertIn("是海盗船那套", reply_text)

    async def test_auto_reply_respects_native_reply_comment_id_and_legacy_dedup(self):
        now_sec = int(time.time())
        rows = [
            {
                "sns_id": "15071900661966344762",
                "author": "wxid_bot",
                "nickname": "Free",
                "is_self": True,
                "content": "下午拼积木",
                "comments": [
                    # Already natively replied by bot via reply_comment_id="3" (no prefix text!)
                    {
                        "comment_id": "3",
                        "username": "wxid_friend_a",
                        "nickname": "阿泽",
                        "content": "拼的啥",
                        "timestamp": now_sec - 300,
                    },
                    {
                        "comment_id": "41",
                        "username": "wxid_bot",
                        "nickname": "Free",
                        "content": "海盗船呀",
                        "reply_comment_id": "3",
                        "timestamp": now_sec - 240,
                    },
                    # New unanswered comment -> must trigger native reply with reply_comment_id="99"
                    {
                        "comment_id": "99",
                        "username": "wxid_friend_b",
                        "nickname": "八杯水",
                        "content": "好看吗",
                        "timestamp": now_sec - 60,
                    },
                ],
            }
        ]
        self.listener._state["self_moments_history"] = [
            {"text": "下午拼积木", "ts": now_sec - 600}
        ]
        with (
            patch.object(df, "generate_moment_reply_comment", AsyncMock(return_value=("超好看的！", 20))) as mock_gen,
            patch.object(df, "interact_wcf_moment", AsyncMock(return_value=(True, "completed", "ok"))) as mock_int,
        ):
            res = await self.listener._check_and_reply_moment_comments(rows, max_replies=3)

        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["reply_comment_id"], "99")
        mock_gen.assert_awaited_once()
        self.assertFalse(mock_gen.await_args.kwargs["include_reply_prefix"])
        mock_int.assert_awaited_once_with(
            "15071900661966344762", "comment", "超好看的！", reply_comment_id="99"
        )
        diag = self.listener._state.get("moments_diag") or {}
        self.assertTrue(diag.get("api_key_set"))
        self.assertEqual(diag.get("candidates"), 1)
        self.assertEqual(diag.get("replied"), 1)

    async def test_config_cache_survives_empty_background_invocation(self):
        self.listener._sync_plugin_config_cache()
        # Simulate background task where plugin.get_config() returns empty {}
        self.listener.plugin = type("_EmptyP", (), {"config": {}, "get_config": lambda _s: {}})()
        self.assertEqual(self.listener._get_config_str("deepseek_api_key", ""), "k-test")
        self.assertEqual(self.listener._get_config_str("owner_ids", ""), "wxid_owner")


if __name__ == "__main__":
    unittest.main()
