"""Command and wake routing: 6-module unified command tree, 60s guided numeric menu state machine,
owner authorization, real WeChat Moments/friend helpers and group wake/mute detection.
"""
from __future__ import annotations

import json
import langbot_plugin.api.entities.builtin.platform.message as platform_message
import logging
import re
import time
from datetime import datetime
from typing import Any

from langbot_plugin.api.entities import context

from . import df, ui  # live facade proxies (see whale_core.__init__)
from .http_gateway import (
    TZ,
)
from .mood_memory import (
    DIMS,
    _add_dedup_fact,
    _clamp,
    _dedup_facts_in_place,
)
from .state_repo import (
    DEFAULT_API_KEY,
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_OWNER_IDS,
)
from .prompts import (
    LIVE_PERSONA_BASE,
)

logger = logging.getLogger(__name__)

__all__ = [
    "CMD_WAKE_PREFIX_RE",
    "CommandMixin",
    "GROUP_MUTE_EXPLICIT_RE",
    "GROUP_MUTE_PRONOUN_RE",
    "GROUP_MUTE_RE",
    "GROUP_WAKE_RE",
    "IGNORE_PREFIXES",
    "MENU_TTL_SEC",
    "NATURAL_RANDOM_MUSIC_RE",
    "NATURAL_SONG_QUERY_RE",
    "NON_SONG_WORDS",
    "SMS_OR_PHONE_RE",
    "STRIP_TRIGGER_RE",
    "WOKEN_MUTE_RE",
    "_shares_topic_keyword",
    "_strip_urls_emails_and_paths_for_wake",
]

MENU_TTL_SEC = 60.0
_TOP_MODULES = frozenset({"帮助", "状态", "记忆", "朋友圈", "好友", "设置"})
_WAIT_INPUT_MENUS = frozenset(
    {
        "memory_add_wait",
        "memory_forget_wait",
        "moments_post_wait",
        "moments_comment_wait",
        "moments_reply_wait",
        "friends_kw_wait",
    }
)

IGNORE_PREFIXES = (
    "问道",
    "道道",
    "vivo",
    "VIVO",
    "Vivo",
    "群聊回复",
    "积分",
    "绑定",
    "签到",
    "补签",
    "周报",
    "道缘",
    "刷道",
    "推广",
    "商店",
    "兑换",
    "<msg",
    "<?xml",
    "<sysmsg",
    "[图片]",
    "[未知类型",
    "[动画表情]",
    "[语音]",
    "[视频]",
    "[文件]",
    "[链接]",
)
SMS_OR_PHONE_RE = re.compile(r"^\d{4,11}$")
_WAKE_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_WAKE_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+(?:\.[A-Za-z]{2,})?")
_WAKE_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9_@])(?:www\.\S+|(?:[A-Za-z0-9-]+\.)+(?:com|cn|org|net|io|dev|app|ai|gg|tv|me|co|edu|gov|xyz|top|cc|uk|jp|de|fr|hk|tw)(?:/\S*)?)",
    re.IGNORECASE,
)
_WAKE_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s]+")
_WAKE_UNIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:~|\.{1,2})?/[A-Za-z0-9._/\-]+|(?<![A-Za-z0-9_])(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+"
)
_WAKE_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z0-9_-]+\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|hpp|json|yaml|yml|toml|ini|cfg|conf|md|txt|log|sh|bat|ps1|exe|dll|zip|tar|gz|png|jpg|jpeg|gif|webp|pdf|docx|xlsx|pptx)\b",
    re.IGNORECASE,
)

_CONTINUATION_STOP_BIGRAMS = frozenset({
    "什么", "怎么", "这样", "那样", "可以", "没有", "不是", "还是", "就是",
    "觉得", "感觉", "我们", "你们", "他们", "大家", "一下", "一点", "时候",
    "今天", "明天", "昨天", "现在", "刚才", "真的", "哈哈", "好的", "行吧",
    "没事", "知道", "不会", "不能", "应该", "但是", "不过", "因为", "所以",
    "如果", "虽然", "已经", "一直", "比较", "非常", "确实", "可能", "大概",
    "肯定", "其实", "反正", "顺便", "有点", "一起", "一样", "一个", "这个",
    "那个", "这些", "那些", "哪里", "哪个", "这么", "那么", "出来", "进来",
    "回去", "过去", "起来", "下去", "自己", "别人", "东西", "事情",
})
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _shares_topic_keyword(text: str, last_bot_reply: str) -> bool:
    """True when a follow-up mentions a substantive 2-char CJK keyword from the bot's last reply."""
    s = (text or "").strip()
    bot = (last_bot_reply or "").strip()
    if not s or not bot or s == bot:
        return False
    for run in _CJK_RUN_RE.findall(s):
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in _CONTINUATION_STOP_BIGRAMS and bg in bot:
                return True
    return False


def _strip_urls_emails_and_paths_for_wake(text: str) -> str:
    """Masks URLs, bare domains, email addresses, and file paths before text-based wake matching."""
    s = (text or "").strip()
    if not s:
        return ""
    s = _WAKE_URL_RE.sub(" ", s)
    s = _WAKE_EMAIL_RE.sub(" ", s)
    s = _WAKE_DOMAIN_RE.sub(" ", s)
    s = _WAKE_WIN_PATH_RE.sub(" ", s)
    s = _WAKE_UNIX_PATH_RE.sub(" ", s)
    s = _WAKE_FILENAME_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


STRIP_TRIGGER_RE = re.compile(r"^(?:@[^\s\u2005]+[\s\u2005]*)*(?:ai|AI|大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设)?[,，:：\s]*")
GROUP_WAKE_RE = re.compile(
    r"(?:^(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设)(?:[,，:：\s]|$))|(?:(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设)[,，:：？\?\!\s]*$)"
)
GROUP_MUTE_EXPLICIT_RE = re.compile(
    r"(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设).*(?:闭嘴|别说话|禁止.*说话|少插嘴|安静点|别吵|退下|闭麦)|^(?:大肥鱼\s*)?本群禁止你说话$"
)
GROUP_MUTE_PRONOUN_RE = re.compile(
    r"它.*(?:闭嘴|别说话|禁止.*说话|少插嘴|安静点|别吵|退下|闭麦)"
)
GROUP_MUTE_RE = re.compile(
    r"(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设|它).*(?:闭嘴|别说话|禁止.*说话|少插嘴|安静点|别吵|退下|闭麦)|^(?:大肥鱼\s*)?本群禁止你说话$"
)
WOKEN_MUTE_RE = re.compile(
    r"^(?:请你?|你|给我|先)?(?:闭嘴|别说话|安静(?:点|会儿|一下)?|少插嘴|别吵|退下|闭麦|禁止说话|本群禁止你说话)[！!。~～\s]*$"
)
NATURAL_RANDOM_MUSIC_RE = re.compile(
    r"^(?:大肥鱼[,，:：\s]*|鲸鱼娘[,，:：\s]*|小鲸鱼[,，:：\s]*|鲸鱼人设[,，:：\s]*)?(?:我想听歌|想听歌|来一?首歌|放一?首歌|唱一?首歌|播放音乐|随便来一?首歌|我要播放音乐.*)$"
)
NATURAL_SONG_QUERY_RE = re.compile(
    r"^(?:大肥鱼[,，:：\s]*|鲸鱼娘[,，:：\s]*|小鲸鱼[,，:：\s]*|鲸鱼人设[,，:：\s]*)?(?:我想听|想听|给我放|给我来|来一?首|放一?首|播放|点一?首|唱一?首)\s*(?:歌\s*[:：]?\s*)?《?([^》，。！？\?\!\s]{1,24})》?$"
)
NON_SONG_WORDS = ("你说", "你讲", "故事", "笑话", "八卦", "语音", "声音", "大肥鱼", "鲸鱼", "啥", "什么", "歌", "音乐")
# 命令前缀严格只认「大肥鱼 <模块>」（日常聊天唤醒仍支持 鲸鱼娘/小鲸鱼）
CMD_WAKE_PREFIX_RE = re.compile(r"^大肥鱼\s+(.+)$")


class CommandMixin:
    """``WhaleListener`` methods for commands and guided menus (mixed into the listener class)."""

    # ------------------------------------------------------------------
    # Guided menu session helpers (scoped by (session_key, sender_id), 60s TTL)
    # ------------------------------------------------------------------
    def _ensure_pending_menus(self) -> dict[tuple[str, str], dict[str, Any]]:
        menus = getattr(self, "_pending_menus", None)
        if not isinstance(menus, dict):
            menus = {}
            self._pending_menus = menus
        return menus

    def _set_pending_menu(
        self,
        session_key: str,
        sender_id: str,
        menu: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        menus = self._ensure_pending_menus()
        self._lru_set(
            menus,
            (session_key, sender_id),
            {"menu": menu, "ts": time.time(), "data": dict(data or {})},
            maxsize=128,
        )

    def _clear_pending_menu(self, session_key: str, sender_id: str) -> None:
        self._ensure_pending_menus().pop((session_key, sender_id), None)

    def _get_pending_menu(self, session_key: str, sender_id: str) -> dict[str, Any] | None:
        menus = self._ensure_pending_menus()
        key = (session_key, sender_id)
        entry = menus.get(key)
        if not isinstance(entry, dict):
            return None
        if (time.time() - float(entry.get("ts", 0.0) or 0.0)) > MENU_TTL_SEC:
            menus.pop(key, None)
            return None
        return entry

    @staticmethod
    def _is_top_module_command(cmd_norm: str) -> bool:
        m = CMD_WAKE_PREFIX_RE.match((cmd_norm or "").strip())
        if not m:
            return False
        head = m.group(1).strip().split(None, 1)[0]
        return head in _TOP_MODULES

    # ------------------------------------------------------------------
    # Owner auth helpers
    # ------------------------------------------------------------------
    def _is_configured_owner(self, sender_id: str) -> bool:
        if not sender_id:
            return False
        owner_ids_raw = self._get_config_str("owner_ids", DEFAULT_OWNER_IDS).strip()
        if not owner_ids_raw:
            return False
        owners = set(re.split(r"[,，;；\s]+", owner_ids_raw)) - {""}
        return sender_id in owners

    def _owner_denied_id_hint(self, sender_id: str) -> str:
        owner_ids_raw = self._get_config_str("owner_ids", DEFAULT_OWNER_IDS).strip()
        if not owner_ids_raw and sender_id:
            return f"你当前的账号 ID 为：{sender_id}（请号主将其填入插件配置 owner_ids）"
        return ""

    def _owner_denied_msg(self, *, is_group: bool, sender_id: str, feature_name: str) -> str:
        if is_group:
            return f"💡 「{feature_name}」仅限号主在私聊中使用哦~"
        id_hint = self._owner_denied_id_hint(sender_id)
        suffix = f"\n{id_hint}" if id_hint else ""
        return f"哼，「{feature_name}」只有主人私聊能操作哦~{suffix}"

    # ------------------------------------------------------------------
    # Real WeChat Moments & Friend Request helpers (owner private chat only)
    # ------------------------------------------------------------------
    async def _browse_and_roast_moments(
        self, *, is_group: bool, sender_id: str, session_key: str = ""
    ) -> tuple[str, str | None]:
        """Reads loaded WeChat 4.x Moments feed in owner private chat and generates Dafeiyu commentary."""
        if is_group or not self._is_configured_owner(sender_id):
            return self._owner_denied_msg(is_group=is_group, sender_id=sender_id, feature_name="朋友圈"), None

        ok_m, rows, err_msg = await df.fetch_wcf_moments(limit=8)
        if not ok_m or not rows:
            res_meme = self._resolve_meme_b64("偷看")
            msg = (
                f"🐟 刚刚探头瞄了一眼微信朋友圈，暂时没读到列表（{err_msg or '列表为空'}）。\n"
                "回复「发」可立即发一条新朋友圈，或发 0 退出（直达：大肥鱼 朋友圈 发 [主题]）"
            )
            return msg, (res_meme[1] if res_meme else None)

        if session_key:
            self._lru_set(self._owner_moments_cache, session_key, list(rows[:8]))
        self._cached_wcf_moments = (time.time(), list(rows))

        replied_list = await self._check_and_reply_moment_comments(rows, max_replies=2)
        replied_note = ""
        if replied_list:
            replied_lines = [
                f"• 回评 {r['nick']}（「{r['comment']}」）：{r['reply']}" for r in replied_list
            ]
            replied_note = "\n\n💬 顺手回复了朋友圈新评论：\n" + "\n".join(replied_lines)

        digest = df.format_wcf_moments_digest(rows, max_items=8)
        n_rows = min(len(rows), 8)
        interact_tip = (
            f"{replied_note}\n\n"
            f"回复数字操作（60秒有效，发 0 退出）：\n"
            f"• 回复 1~{n_rows}：选中对应动态点赞 / 评论 / 回评\n"
            "• 回复 发：发布一条新朋友圈\n"
            "（直达：大肥鱼 朋友圈 发/赞/评/回）"
        )
        res_default = self._resolve_meme_b64("偷看")
        default_meme_b64 = res_default[1] if res_default else None
        api_key = self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
        if api_key:
            sys_prompt = (
                f"{LIVE_PERSONA_BASE}\n\n"
                "现在主人让你帮忙刷一下微信朋友圈。请以「大肥鱼」（毒舌傲娇又护短的小鲸鱼娘）的口吻，"
                "对下面刷到的朋友圈动态做一段「朋友圈锐评」：挑 2~4 条最有意思的动态吐槽或点评，"
                "控制在 120 字以内，不要使用 Markdown 标题或列表符号，不要加括号动作旁白，"
                "可在最末尾附带一个 `[表情: 偷看]` 或 `[表情: 得意]` 等表情标签。"
            )
            user_prompt = f"刚刚刷到的最新微信朋友圈列表：\n{digest}\n\n请给出你的大肥鱼锐评："
            try:
                raw_roast = await self._call_deepseek(
                    sys_prompt, user_prompt, temperature=0.95, max_tokens=260
                )
                if raw_roast:
                    roast_clean, _, roast_meme_b64 = self._extract_text_and_meme(
                        self._clean_reply(raw_roast)
                    )
                    roast_clean = roast_clean.replace("||", " ").strip()
                    if roast_clean:
                        return (
                            f"📱 最新微信朋友圈：\n{digest}\n\n🐟 大肥鱼锐评：\n{roast_clean}{interact_tip}",
                            roast_meme_b64 or default_meme_b64,
                        )
            except Exception as e:
                logger.warning("Browse moments DeepSeek roast failed: %s", e)

        return (
            f"📱 最新微信朋友圈：\n{digest}\n\n🐟 啧，大家今天动态还挺热闹嘛！{interact_tip}",
            default_meme_b64,
        )

    @staticmethod
    def _format_moment_item_menu(rows: list[dict[str, Any]], index_num: int) -> str:
        row = rows[index_num - 1]
        nick = str(row.get("nickname") or row.get("author") or "微信好友").strip()
        content = re.sub(r"\s+", " ", str(row.get("content") or "").strip())[:60] or "[纯图/分享动态]"
        comments = [c for c in (row.get("comments") or []) if isinstance(c, dict)]
        lines = [
            f"📌 已选中朋友圈 #{index_num}（{nick}）：「{content}」",
            "1. 点赞这条动态",
            "2. 评论这条动态",
        ]
        if comments:
            lines.append(f"3. 回复某条评论（当前 {len(comments)} 条评论）")
        lines.append("0. 返回朋友圈列表")
        return "\n".join(lines)

    @staticmethod
    def _format_moment_comments_pick(rows: list[dict[str, Any]], index_num: int) -> str:
        row = rows[index_num - 1]
        comments = [c for c in (row.get("comments") or []) if isinstance(c, dict)]
        lines = [f"💬 请选择要原生回复的评论（朋友圈 #{index_num}，发 0 返回）："]
        for i, c in enumerate(comments[:10], 1):
            cnick = str(c.get("nickname") or c.get("username") or "好友").strip()
            ctxt = re.sub(r"\s+", " ", str(c.get("content") or "").strip())[:40]
            lines.append(f"{i}. {cnick}：{ctxt}")
        lines.append("0. 返回上一级")
        return "\n".join(lines)

    async def _handle_owner_moment_interaction_cmd(
        self,
        *,
        is_group: bool,
        sender_id: str,
        session_key: str,
        action: str,
        index_num: int,
        custom_comment: str = "",
        comment_index: int = 0,
    ) -> tuple[str, str | None]:
        """Handles owner-only commands to like, comment, or natively reply to a specific comment
        on a real WeChat 4.x Moment by index (#1~#8).
        """
        if is_group or not self._is_configured_owner(sender_id):
            return self._owner_denied_msg(is_group=is_group, sender_id=sender_id, feature_name="朋友圈互动"), None

        rows = self._owner_moments_cache.get(session_key)
        if not rows:
            ok_m, fetched_rows, err_msg = await df.fetch_wcf_moments(limit=8)
            if not ok_m or not fetched_rows:
                return f"🐟 暂时没读到朋友圈列表（{err_msg or '列表为空'}），请先发「大肥鱼 朋友圈」加载后再试~", None
            rows = list(fetched_rows[:8])
            if session_key:
                self._lru_set(self._owner_moments_cache, session_key, rows)

        if index_num < 1 or index_num > len(rows):
            return f"当前只缓存了最近 {len(rows)} 条朋友圈，请输入 1~{len(rows)} 之间的序号哦~", None

        target_row = rows[index_num - 1]
        sns_id = str(target_row.get("sns_id") or "").strip()
        nick = str(target_row.get("nickname") or target_row.get("author") or "微信好友").strip()
        m_content = str(target_row.get("content") or "").strip()
        if not sns_id:
            return f"⚠️ 第 #{index_num} 条动态缺少有效的朋友圈 ID，请重新发送「大肥鱼 朋友圈」刷新列表。", None

        if action == "like":
            ok, status_code, msg = await df.interact_wcf_moment(sns_id, "like")
            if ok or status_code == "already_liked":
                async with self._state_lock:
                    interacted = self._state.setdefault("interacted_moments", {})
                    rec = interacted.setdefault(
                        sns_id, {"author": str(target_row.get("author") or ""), "ts": int(time.time())}
                    )
                    rec["liked"] = True
                    self._mark_state_dirty()
            if status_code == "already_liked":
                return f"❤️ 第 #{index_num} 条（{nick}）的朋友圈刚才已经点过赞啦，再点就把赞取消了，本鱼才不干呢！", None
            if ok:
                res_meme = self._resolve_meme_b64("比心") or self._resolve_meme_b64("得意")
                return f"👍 已帮你在微信朋友圈给 #{index_num}「{nick}」的动态点上真赞啦！", (res_meme[1] if res_meme else None)
            return f"⚠️ 给 #{index_num}「{nick}」点赞未成功（{msg or status_code}），请确认电脑微信已打开过朋友圈列表。", None

        comment_txt = (custom_comment or "").strip()
        comments_list = target_row.get("comments") if isinstance(target_row.get("comments"), list) else []
        if comment_index > 0:
            if comment_index > len(comments_list):
                return f"第 #{index_num} 条动态目前只有 {len(comments_list)} 条评论，请先发「大肥鱼 朋友圈」核对评论序号~", None
            target_c = comments_list[comment_index - 1]
            if not isinstance(target_c, dict):
                return f"⚠️ 第 #{index_num} 条动态的评论 #{comment_index} 数据无效，请刷新后再试。", None
            target_cid = str(target_c.get("comment_id") or "").strip()
            target_cuser = str(target_c.get("username") or "").strip()
            target_cnick = str(target_c.get("nickname") or target_cuser or "好友").strip()
            target_ctext = re.sub(r"\s+", " ", str(target_c.get("content") or "").strip())
            if not target_cid or not re.fullmatch(r"[1-9][0-9]{0,19}", target_cid):
                return f"⚠️ 评论 #{comment_index} 缺少有效的微信评论 ID，无法发起原生嵌套回复。", None
            if not comment_txt:
                api_key = self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
                base_url = self._get_config_str("deepseek_base_url", DEFAULT_BASE_URL).rstrip("/")
                model = self._normalize_api_model(self._get_config_str("deepseek_model", DEFAULT_MODEL))
                u = self._get_user_state(sender_id)
                gen_txt, used_tok = await df.generate_moment_reply_comment(
                    api_key,
                    base_url,
                    model,
                    moment_content=m_content,
                    commenter_name=target_cnick,
                    comment_text=target_ctext or "[评论]",
                    is_self_moment=bool(target_row.get("is_self")),
                    mode=self._settings_for(sender_id)["mode"],
                    existing_comments=comments_list[:comment_index],
                    mood=int(u.get("mood", 75)),
                    include_reply_prefix=False,
                )
                if used_tok:
                    await self._record_tokens_safe(used_tok)
                comment_txt = gen_txt.strip()
            if not comment_txt:
                return "⚠️ 暂时没能生成回评内容，你可以直接带上文字再试一次，例如：「大肥鱼 朋友圈 回 1 1 哈哈确实！」", None
            ok, status_code, msg = await df.interact_wcf_moment(
                sns_id, "comment", comment_txt, reply_comment_id=target_cid
            )
            if ok:
                now_sec = int(time.time())
                async with self._state_lock:
                    rmap = self._state.setdefault("replied_moment_comments", {})
                    rmap[f"{sns_id}:{target_cid}"] = {
                        "sns_id": sns_id,
                        "user": target_cuser,
                        "nick": target_cnick,
                        "comment": target_ctext,
                        "reply": comment_txt,
                        "reply_comment_id": target_cid,
                        "ts": now_sec,
                        "is_self": bool(target_row.get("is_self")),
                    }
                    self._mark_state_dirty()
                res_meme = self._resolve_meme_b64("得意")
                return (
                    f"💬 已在微信朋友圈 #{index_num} 原生回复 #{comment_index}「{target_cnick}」的评论：\n「{comment_txt}」",
                    res_meme[1] if res_meme else None,
                )
            return f"⚠️ 原生回复 #{index_num} 评论 #{comment_index}「{target_cnick}」未成功（{msg or status_code}），拟好的回复是：「{comment_txt}」", None

        if not comment_txt:
            api_key = self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
            base_url = self._get_config_str("deepseek_base_url", DEFAULT_BASE_URL).rstrip("/")
            model = self._normalize_api_model(self._get_config_str("deepseek_model", DEFAULT_MODEL))
            u = self._get_user_state(sender_id)
            gen_txt, used_tok = await df.generate_moment_comment(
                api_key,
                base_url,
                model,
                author_name=nick,
                moment_content=m_content,
                mode=self._settings_for(sender_id)["mode"],
                existing_comments=comments_list or None,
                mood=int(u.get("mood", 75)),
            )
            if used_tok:
                await self._record_tokens_safe(used_tok)
            comment_txt = gen_txt.strip()

        if not comment_txt:
            return "⚠️ 暂时没能生成评论内容，你可以直接带上文字再试一次，例如：「大肥鱼 朋友圈 评 1 周末愉快！」", None

        ok, status_code, msg = await df.interact_wcf_moment(sns_id, "comment", comment_txt)
        if ok:
            async with self._state_lock:
                interacted = self._state.setdefault("interacted_moments", {})
                rec = interacted.setdefault(
                    sns_id, {"author": str(target_row.get("author") or ""), "ts": int(time.time())}
                )
                rec["commented"] = True
                rec["comment"] = comment_txt
                self._mark_state_dirty()
            res_meme = self._resolve_meme_b64("得意")
            return (
                f"💬 已在微信朋友圈 #{index_num}「{nick}」动态下发表评论：\n「{comment_txt}」",
                res_meme[1] if res_meme else None,
            )
        return f"⚠️ 评论 #{index_num}「{nick}」的朋友圈未成功（{msg or status_code}），拟好的评论是：「{comment_txt}」", None

    async def _handle_owner_friend_request_cmd(
        self,
        *,
        is_group: bool,
        sender_id: str,
        session_key: str,
        action: str,
        arg: str = "",
    ) -> tuple[str, str | None]:
        """Handles owner-only commands for viewing, accepting, or configuring WeChat 4.x friend requests."""
        if is_group or not self._is_configured_owner(sender_id):
            return self._owner_denied_msg(is_group=is_group, sender_id=sender_id, feature_name="好友管理"), None

        local_enabled = bool(self._state.get("auto_accept_friend_enabled", True))
        local_kw = list(self._state.get("friend_verify_keywords") or [])

        if action == "keywords":
            raw_arg = (arg or "").strip()
            if raw_arg in ("清空", "无", "关闭", "全部", "clear", "none"):
                new_kw: list[str] = []
            else:
                new_kw = [w.strip()[:64] for w in re.split(r"[,，;；\s]+", raw_arg) if w.strip()][:16]
            async with self._state_lock:
                self._state["friend_verify_keywords"] = new_kw
                self._mark_state_dirty(immediate=True)
            await df.set_wcf_friend_auto_accept(local_enabled, new_kw)
            if not new_kw:
                return "✅ 已清空好友验证关键词过滤，当前所有入站好友申请将自动通过（需保持自动同意好友开启）。", None
            return f"✅ 已设置好友申请验证关键词：{'、'.join(new_kw)}（仅验证留言包含任一关键词时自动通过）。", None

        if action == "list":
            ok, data, err_msg = await df.fetch_wcf_friend_requests()
            if not ok and not data:
                return (
                    f"🤝 【大肥鱼 · 微信好友管理】\n"
                    f"• 自动同意好友：{'开启 ✅' if local_enabled else '关闭 ⏸️'}\n"
                    f"• 验证词过滤：{'、'.join(local_kw) if local_kw else '无限制（收到申请自动通过）'}\n"
                    f"• 网关状态：{err_msg or '暂未连接'}\n\n"
                    "回复 9 设置验证词 | 回复 0 退出",
                    None,
                )
            digest, reqs = df.format_wcf_friend_requests_digest(
                data, local_enabled=local_enabled, local_keywords=local_kw
            )
            if session_key:
                self._lru_set(self._owner_friend_requests_cache, session_key, reqs)
            guide = (
                f"\n\n回复数字操作（60秒有效，发 0 退出）：\n"
                + (f"• 回复 1~{len(reqs)}：直接通过对应好友申请\n" if reqs else "")
                + "• 回复 9：设置 / 清空自动通过验证词\n"
                "（直达：大肥鱼 好友 同意 <序号> | 验证词 <关键词|清空>）"
            )
            return digest + guide, None

        target_arg = (arg or "").strip()
        req_id = ""
        target_row: dict[str, Any] = {}
        cached_reqs = self._owner_friend_requests_cache.get(session_key) or []
        if not cached_reqs:
            ok_f, f_data, _ = await df.fetch_wcf_friend_requests()
            if ok_f and isinstance(f_data, dict):
                cached_reqs = [r for r in (f_data.get("requests") or []) if isinstance(r, dict)][:8]
                if session_key:
                    self._lru_set(self._owner_friend_requests_cache, session_key, cached_reqs)

        if target_arg.isdigit():
            idx = int(target_arg)
            if 1 <= idx <= len(cached_reqs):
                target_row = cached_reqs[idx - 1]
                req_id = str(target_row.get("request_id") or "").strip()
            else:
                return f"⚠️ 当前共有 {len(cached_reqs)} 条好友申请记录，请先发「大肥鱼 好友」确认序号后再试~", None
        else:
            req_id = target_arg
            for r in cached_reqs:
                if str(r.get("request_id") or "").startswith(req_id):
                    req_id = str(r.get("request_id") or "")
                    target_row = r
                    break

        if not req_id:
            return "⚠️ 未找到对应的好友申请 ID，请先发送「大肥鱼 好友」查看列表~", None

        ok, acc_data, err_msg = await df.accept_wcf_friend_request(req_id)
        nick = str(acc_data.get("nickname") or target_row.get("nickname") or "新好友").strip()
        f_wxid = str(acc_data.get("sender_id") or target_row.get("sender_id") or "").strip()
        verif = str(target_row.get("verification") or "").strip()
        if ok:
            await self._greet_newly_accepted_friend(req_id, f_wxid, nick, verif)
            res_meme = self._resolve_meme_b64("比心") or self._resolve_meme_b64("得意")
            return (
                f"✅ 已通过「{nick}」的好友申请" + (f"（{f_wxid}），并主动发消息打过招呼啦！" if f_wxid else "！"),
                res_meme[1] if res_meme else None,
            )
        return f"⚠️ 通过好友申请失败（{err_msg or '申请可能已过期或已处理'}）。", None

    # ------------------------------------------------------------------
    # Unified module builders (shared by direct commands and guided menus)
    # ------------------------------------------------------------------
    async def _build_status_text(
        self,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
        bot_uuid: str,
    ) -> str:
        now_dt = datetime.now(TZ)
        sched_dict = await self._get_or_update_daily_schedule(now_dt)
        sched_line = df.format_daily_schedule_line(sched_dict, now_dt.hour).strip()

        if is_group:
            g = self._get_group_state(launcher_id)
            g_mood = int(g.get("mood", 75))
            log_str = df.format_interject_logs(self._state, bot_uuid=bot_uuid, group_id=launcher_id)
            return (
                f"🐟 【大肥鱼 · 本群状态】\n"
                f"• 本群气氛：{g_mood}/100（{self._mood_label(g_mood)}）\n"
                f"• 本群印象：{g.get('lastReason', '在群里看大家聊天')}\n"
                + (f"📅 {sched_line}\n" if sched_line else "")
                + f"\n{log_str}"
            )

        u = self._get_user_state(sender_id)
        mood = int(u.get("mood", 70))
        dims = u.get("dims", {})
        dim_lines = []
        for k, label in DIMS:
            val = int(dims.get(k, 0))
            bars = "█" * (val // 10) + "░" * (10 - (val // 10))
            dim_lines.append(f"  {label}：{bars} {val}")
        raw_arch = u.get("archive")
        archive = raw_arch if isinstance(raw_arch, dict) else {}
        total_mem = (
            len(u.get("facts") or [])
            + len(u.get("stable_profile") or [])
            + len(u.get("events") or [])
            + sum(len(v) if isinstance(v, list) else (1 if v else 0) for v in archive.values())
        )
        if mood < 35:
            intimacy_stage = "冷战防御（说话别太冲哦）"
        elif total_mem >= 8 or (total_mem >= 4 and mood >= 85):
            intimacy_stage = "偏爱熟透 / 嘴硬心软"
        elif total_mem >= 2 or mood >= 75:
            intimacy_stage = "熟络上心 / 偶尔撒娇"
        else:
            intimacy_stage = "慢热试探 / 嘴硬观察"
        tl = u.get("timeline", [])[-3:]
        tl_lines = [
            f"  - [{item.get('at')}] {item.get('mood')} ({item.get('delta'):+d})：{item.get('reason')}"
            for item in reversed(tl)
        ]
        parts = [
            f"🐟 【大肥鱼 · 状态面板】",
            f"• 当前心情：{mood}/100（{self._mood_label(mood)}）",
            f"• 亲密阶段：{intimacy_stage}（已攒 {total_mem} 条记忆）",
        ]
        if sched_line:
            parts.append(f"📅 {sched_line}")
        parts.append(f"💭 心底状态：{u.get('lastReason', '平平常常')}")
        parts.append("\n📊 十维情绪：\n" + "\n".join(dim_lines))
        if tl_lines:
            parts.append("\n🕒 最近情绪波动：\n" + "\n".join(tl_lines))

        # 仅主人私聊展示 DeepSeek 余额/粮仓与跨群搭话记录，绝不在群聊或外人私聊暴露
        if self._is_configured_owner(sender_id):
            api_key = self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
            base_url = self._get_config_str("deepseek_base_url", DEFAULT_BASE_URL).rstrip("/")
            bal = await self._get_balance_str(api_key, base_url)
            stats = await self._record_tokens_safe(0)
            parts.append(
                f"\n🍚 粮仓余额：{bal} | 今日：{stats.get('today_tokens', 0)} tokens | 总计：{stats.get('total_tokens', 0)} tokens"
            )
            log_str = df.format_interject_logs(self._state, bot_uuid=bot_uuid, group_id=None)
            parts.append(f"\n{log_str}")
        return "\n".join(parts)

    def _build_memory_view_text(
        self,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
    ) -> str:
        local_scope = f"group:{launcher_id}" if is_group else f"person:{sender_id}"
        if is_group:
            base_card = self._format_group_archive_card(launcher_id, self._get_group_state(launcher_id))
        else:
            base_card = self._format_archive_card(self._get_user_state(sender_id))

        local_triggers = df.list_lorebook_entries(self._state, local_scope)
        global_triggers = df.list_lorebook_entries(self._state, "global")
        trig_lines: list[str] = []
        if local_triggers:
            trig_lines.append(f"\n🔑 精准触发记忆（{len(local_triggers)} 条，聊到关键词自动生效）：")
            for item in local_triggers[:8]:
                ks = "/".join(str(k) for k in (item.get("keys") or []))
                ex = [str(k) for k in (item.get("exclude_keys") or [])]
                ex_s = f"（排除:{'/'.join(ex)}）" if ex else ""
                trig_lines.append(f"  • [{ks}]{ex_s} → {item.get('content', '')}")
        if global_triggers:
            trig_lines.append(f"\n🌐 全局公开记忆（{len(global_triggers)} 条）：")
            for item in global_triggers[:6]:
                ks = "/".join(str(k) for k in (item.get("keys") or []))
                trig_lines.append(f"  • [{ks}] → {item.get('content', '')}")

        menu_footer = (
            "\n\n回复数字操作（60秒有效，发 0 退出）：\n"
            "1. 记住新内容（支持「关键词 = 内容」精准触发）\n"
            "2. 忘掉某条记忆\n"
            "3. 整理归档\n"
            "4. 重置短期对话（保留长期记忆）\n"
            "5. 清空全部记忆"
        )
        return base_card + "".join(trig_lines) + menu_footer

    async def _exec_memory_remember(
        self,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
        raw_content: str,
    ) -> str:
        payload = (raw_content or "").strip()
        if not payload:
            return "要记住什么呀？普通事实直接写内容，精准触发请写「关键词1/关键词2 = 内容」~"

        is_global_mem = False
        if payload.startswith("全局 "):
            is_global_mem = True
            payload = payload[3:].strip()
        elif payload.startswith("全局"):
            cand_rest = payload[2:].strip()
            if "=" in cand_rest or "＝" in cand_rest:
                is_global_mem = True
                payload = cand_rest

        m_kv = re.match(r"^([^=＝]+?)\s*[=＝]\s*(.+)$", payload)
        if m_kv:
            if is_global_mem and (is_group or not self._is_configured_owner(sender_id)):
                return self._owner_denied_msg(is_group=is_group, sender_id=sender_id, feature_name="全局公开记忆")
            target_scope = "global" if is_global_mem else (f"group:{launcher_id}" if is_group else f"person:{sender_id}")
            keys_list, excl_list = df.normalize_lorebook_keys(m_kv.group(1))
            content_val = m_kv.group(2).strip()
            async with self._state_lock:
                ok_lb, status_lb, entry_lb = df.add_lorebook_entry(
                    self._state,
                    target_scope,
                    keys_list,
                    content_val,
                    exclude_keys=excl_list,
                )
                if ok_lb:
                    self._mark_state_dirty(immediate=True)
            if not ok_lb:
                return f"没存上：{status_lb}"
            scope_cn = "全局公开记忆" if is_global_mem else ("本群触发记忆" if is_group else "私聊触发记忆")
            act_cn = "更新" if status_lb == "updated" else "记下"
            ks_show = "/".join(entry_lb.get("keys", [])) if isinstance(entry_lb, dict) else "/".join(keys_list)
            txt_show = entry_lb.get("content", content_val) if isinstance(entry_lb, dict) else content_val
            return f"好嘞，已{act_cn}到{scope_cn}：[{ks_show}] → {txt_show}"

        if is_global_mem:
            return "写入全局公开记忆请用精准触发格式：「大肥鱼 记忆 记住 全局 关键词 = 设定内容」"

        async with self._state_lock:
            if is_group:
                g = self._get_group_state(launcher_id)
                _add_dedup_fact(g.setdefault("facts", []), payload, max_len=25)
            else:
                u = self._get_user_state(sender_id)
                u["hasPrivateChat"] = True
                if _add_dedup_fact(u.setdefault("facts", []), payload, max_len=25):
                    u["factsSinceArchive"] = int(u.get("factsSinceArchive", 0)) + 1
            self._mark_state_dirty(immediate=True)
        if not is_group:
            self._flush_memory_recall_cache(sender_id)
        if is_group:
            return f"记进咱们群的群聊记忆里啦：「{payload}」"
        return f"记下了记下了：「{payload}」，我记性好着呢"

    async def _exec_memory_forget(
        self,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
        raw_kw: str,
    ) -> str:
        kw = (raw_kw or "").strip()
        if not kw:
            return "请告诉我想要忘掉的关键词哦，例如：「大肥鱼 记忆 忘掉 美式」"

        if kw.startswith("全局 "):
            if is_group or not self._is_configured_owner(sender_id):
                return self._owner_denied_msg(is_group=is_group, sender_id=sender_id, feature_name="删除全局公开记忆")
            g_kw = kw[3:].strip()
            async with self._state_lock:
                cnt_g = df.remove_lorebook_entry(self._state, "global", g_kw)
                if cnt_g > 0:
                    self._mark_state_dirty(immediate=True)
            if cnt_g > 0:
                return f"好嘞，已从全局公开记忆划掉包含「{g_kw}」的 {cnt_g} 条记录~"
            return f"全局公开记忆里没找到包含「{g_kw}」的记录呀"

        kw_l = kw.lower()
        removed_cnt = 0
        local_scope = f"group:{launcher_id}" if is_group else f"person:{sender_id}"

        def _entry_contains_kw(entry: Any) -> bool:
            if isinstance(entry, dict):
                txt = " ".join(
                    str(entry.get(k) or "")
                    for k in ("text", "content", "fact", "date", "at", "summary", "old", "replaced_by", "lesson")
                )
                if not txt.strip():
                    txt = json.dumps(entry, ensure_ascii=False)
                return kw_l in txt.lower()
            return kw_l in str(entry).lower()

        async with self._state_lock:
            if is_group:
                g = self._get_group_state(launcher_id)
                for list_key in ("facts", "events"):
                    old_items = g.get(list_key)
                    if isinstance(old_items, list):
                        kept_items = [x for x in old_items if not _entry_contains_kw(x)]
                        removed_cnt += len(old_items) - len(kept_items)
                        g[list_key] = kept_items
                imps = g.get("member_impressions")
                if isinstance(imps, dict):
                    sender_imp = imps.get(sender_id)
                    if isinstance(sender_imp, dict) and isinstance(sender_imp.get("tags"), list):
                        old_tags = sender_imp["tags"]
                        kept_tags = [t for t in old_tags if kw_l not in str(t).lower()]
                        removed_cnt += len(old_tags) - len(kept_tags)
                        sender_imp["tags"] = kept_tags
            else:
                u = self._get_user_state(sender_id)
                for list_key in (
                    "facts",
                    "events",
                    "stable_profile",
                    "memories",
                    "superseded_facts",
                    "interaction_lessons",
                ):
                    old_items = u.get(list_key)
                    if isinstance(old_items, list):
                        kept_items = [x for x in old_items if not _entry_contains_kw(x)]
                        removed_cnt += len(old_items) - len(kept_items)
                        u[list_key] = kept_items
                raw_arch = u.get("archive")
                archive = dict(raw_arch) if isinstance(raw_arch, dict) else {}
                arch_changed = False
                for ak, av in list(archive.items()):
                    if isinstance(av, list):
                        kept_arch = [item for item in av if not _entry_contains_kw(item)]
                        diff_arch = len(av) - len(kept_arch)
                        if diff_arch > 0:
                            removed_cnt += diff_arch
                            archive[ak] = kept_arch
                            arch_changed = True
                    elif isinstance(av, str) and kw_l in av.lower():
                        clauses = [c for c in re.split(r"[；;\n。]+", av) if c.strip() and kw_l not in c.lower()]
                        archive[ak] = "；".join(clauses)
                        removed_cnt += 1
                        arch_changed = True
                if arch_changed:
                    u["archive"] = archive
            # 同步清理同作用域下的精准触发记忆
            removed_cnt += df.remove_lorebook_entry(self._state, local_scope, kw)
            if removed_cnt > 0:
                self._mark_state_dirty(immediate=True)
        if removed_cnt > 0:
            if not is_group:
                self._flush_memory_recall_cache(sender_id)
            return f"好嘞，已经把包含「{kw}」的 {removed_cnt} 条相关记忆划掉啦~"
        return f"翻遍记忆本也没找到包含「{kw}」的记录呀（要全清空可用「大肥鱼 记忆 清空」）"

    async def _exec_memory_consolidate(self, *, is_group: bool, launcher_id: str, sender_id: str) -> str:
        if is_group:
            async with self._state_lock:
                g = self._get_group_state(launcher_id)
                g["facts"] = _dedup_facts_in_place(list(g.get("facts") or []))
                self._mark_state_dirty(immediate=True)
            return self._format_group_archive_card(launcher_id, g)
        api_key = self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
        base_url = self._get_config_str("deepseek_base_url", DEFAULT_BASE_URL).rstrip("/")
        model = self._normalize_api_model(self._get_config_str("deepseek_model", DEFAULT_MODEL))
        _, card_msg = await self._consolidate_user_archive(
            api_key=api_key,
            base_url=base_url,
            model=model,
            user_id=sender_id,
        )
        return card_msg

    def _exec_memory_reset(self, *, session_key: str, doc_key: tuple[str, str, str]) -> str:
        self._reset_session(session_key, doc_key)
        return "行啦，刚才聊的这几句翻篇了！长期记忆还留着呢（要彻底清空请发「大肥鱼 记忆 清空」）"

    async def _exec_memory_clear(
        self,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
        session_key: str,
        doc_key: tuple[str, str, str],
    ) -> str:
        local_scope = f"group:{launcher_id}" if is_group else f"person:{sender_id}"
        async with self._state_lock:
            self._reset_session(session_key, doc_key)
            if is_group:
                self._state.setdefault("groups", {}).pop(launcher_id, None)
            else:
                self._state.get("users", {}).pop(sender_id, None)
            books = self._state.get("lorebooks")
            if isinstance(books, dict):
                books.pop(local_scope, None)
            self._mark_state_dirty(immediate=True)
        if not is_group:
            self._flush_memory_recall_cache(sender_id)
        if is_group:
            return "行，本群的群聊记忆和刚才聊的话已经全部清空重置啦（大家的私聊记忆不受影响）"
        return "行，关于你的长期记忆、触发设定和刚才聊的话全都清空重置啦，咱们重新认识"

    # ------------------------------------------------------------------
    # Guided numeric menu dispatcher (zero LLM cost, sender-scoped)
    # ------------------------------------------------------------------
    async def _handle_pending_menu(
        self,
        event_ctx: context.EventContext,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
        session_key: str,
        doc_key: tuple[str, str, str],
        bot_uuid: str,
        raw_input: str,
    ) -> bool:
        entry = self._get_pending_menu(session_key, sender_id)
        if not entry:
            return False

        menu = str(entry.get("menu") or "")
        data = dict(entry.get("data") or {})
        choice = (raw_input or "").strip()
        if not choice:
            return False

        target_id = launcher_id if is_group else sender_id
        scope = ui.scope_key(is_group, target_id)
        settings = self._settings_for(target_id, is_group=is_group)
        owner_ids = self._get_config_str("owner_ids", DEFAULT_OWNER_IDS)

        # ---- Text-input waiting states ----
        if menu in _WAIT_INPUT_MENUS:
            if choice in ("0", "取消", "退出"):
                if menu in ("memory_add_wait", "memory_forget_wait"):
                    self._set_pending_menu(session_key, sender_id, "memory")
                    await self._reply(event_ctx, self._build_memory_view_text(is_group=is_group, launcher_id=launcher_id, sender_id=sender_id))
                elif menu in ("moments_post_wait", "moments_comment_wait", "moments_reply_wait"):
                    self._set_pending_menu(session_key, sender_id, "moments")
                    await self._reply(event_ctx, "已取消当前输入，可继续回复朋友圈编号或发 0 退出~")
                elif menu == "friends_kw_wait":
                    self._set_pending_menu(session_key, sender_id, "friends")
                    await self._reply(event_ctx, "已取消设置验证词，可继续回复编号或发 0 退出~")
                else:
                    self._clear_pending_menu(session_key, sender_id)
                    await self._reply(event_ctx, "已退出菜单~")
                return True

            self._clear_pending_menu(session_key, sender_id)
            if menu == "memory_add_wait":
                msg = await self._exec_memory_remember(
                    is_group=is_group, launcher_id=launcher_id, sender_id=sender_id, raw_content=choice
                )
                await self._reply(event_ctx, msg)
                return True
            if menu == "memory_forget_wait":
                msg = await self._exec_memory_forget(
                    is_group=is_group, launcher_id=launcher_id, sender_id=sender_id, raw_kw=choice
                )
                await self._reply(event_ctx, msg)
                return True
            if menu == "moments_post_wait":
                topic = "" if choice in ("随机", "跳过", "自动") else choice
                card_txt, meme_b64 = await self._generate_and_post_moment(topic)
                await self._reply(event_ctx, card_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            if menu == "moments_comment_wait":
                idx_num = int(data.get("moment_index", 1))
                custom_txt = "" if choice in ("自动", "随机", "跳过") else choice
                msg_txt, meme_b64 = await self._handle_owner_moment_interaction_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="comment",
                    index_num=idx_num,
                    custom_comment=custom_txt,
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            if menu == "moments_reply_wait":
                idx_num = int(data.get("moment_index", 1))
                c_idx = int(data.get("comment_index", 1))
                custom_txt = "" if choice in ("自动", "随机", "跳过") else choice
                msg_txt, meme_b64 = await self._handle_owner_moment_interaction_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="comment",
                    index_num=idx_num,
                    comment_index=c_idx,
                    custom_comment=custom_txt,
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            if menu == "friends_kw_wait":
                msg_txt, meme_b64 = await self._handle_owner_friend_request_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="keywords",
                    arg=choice,
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            return False

        # ---- Numeric selection states ----
        # Moments menu also allows quick "发" shortcut
        if menu == "moments" and choice in ("发", "发朋友圈"):
            self._set_pending_menu(session_key, sender_id, "moments_post_wait")
            await self._reply(event_ctx, "✍️ 请直接发送朋友圈主题（回复「随机」由大肥鱼自由发挥，发 0 取消）：")
            return True

        # Non-numeric normal chat silently closes the menu so conversation is never stuck
        if choice not in ("退出", "取消") and not choice.isdigit():
            self._clear_pending_menu(session_key, sender_id)
            return False

        if choice in ("0", "退出", "取消"):
            if menu in ("settings_profile", "settings_mode", "settings_global"):
                self._set_pending_menu(session_key, sender_id, "settings")
                await self._reply(event_ctx, ui.settings_text(self._state, scope))
                return True
            if menu == "memory_clear_confirm":
                self._set_pending_menu(session_key, sender_id, "memory")
                await self._reply(event_ctx, self._build_memory_view_text(is_group=is_group, launcher_id=launcher_id, sender_id=sender_id))
                return True
            if menu == "moments_item":
                self._set_pending_menu(session_key, sender_id, "moments")
                await self._reply(event_ctx, "已返回朋友圈菜单：可继续回复动态编号 1~8、回复「发」发新动态，或发 0 退出~")
                return True
            if menu == "moments_reply_pick":
                rows = self._owner_moments_cache.get(session_key) or []
                idx_num = int(data.get("moment_index", 1))
                if rows and 1 <= idx_num <= len(rows):
                    self._set_pending_menu(session_key, sender_id, "moments_item", {"moment_index": idx_num})
                    await self._reply(event_ctx, self._format_moment_item_menu(rows, idx_num))
                else:
                    self._clear_pending_menu(session_key, sender_id)
                    await self._reply(event_ctx, "已退出菜单~")
                return True
            self._clear_pending_menu(session_key, sender_id)
            await self._reply(event_ctx, "已退出菜单~")
            return True

        num = int(choice)

        # Disabled group only allows navigating root -> settings and settings submenu
        group_enabled = (not is_group) or (
            settings["enabled"] and launcher_id in (self._state.get("enabled_groups") or [])
        )

        if menu == "root":
            if num == 2:
                self._set_pending_menu(session_key, sender_id, "settings")
                await self._reply(event_ctx, ui.settings_text(self._state, scope))
                return True
            if is_group and not group_enabled:
                await self._reply(event_ctx, "本群尚未启用大肥鱼，请先回复 2 进入设置开启（或发 0 退出）")
                return True
            if num == 1:
                self._clear_pending_menu(session_key, sender_id)
                await self._reply(
                    event_ctx,
                    await self._build_status_text(
                        is_group=is_group, launcher_id=launcher_id, sender_id=sender_id, bot_uuid=bot_uuid
                    ),
                )
                return True
            if num == 3:
                self._set_pending_menu(session_key, sender_id, "memory")
                await self._reply(
                    event_ctx,
                    self._build_memory_view_text(is_group=is_group, launcher_id=launcher_id, sender_id=sender_id),
                )
                return True
            if num == 4:
                msg_txt, meme_b64 = await self._browse_and_roast_moments(
                    is_group=is_group, sender_id=sender_id, session_key=session_key
                )
                if not is_group and self._is_configured_owner(sender_id):
                    self._set_pending_menu(session_key, sender_id, "moments")
                else:
                    self._clear_pending_menu(session_key, sender_id)
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            if num == 5:
                msg_txt, meme_b64 = await self._handle_owner_friend_request_cmd(
                    is_group=is_group, sender_id=sender_id, session_key=session_key, action="list"
                )
                if not is_group and self._is_configured_owner(sender_id):
                    self._set_pending_menu(session_key, sender_id, "friends")
                else:
                    self._clear_pending_menu(session_key, sender_id)
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            await self._reply(event_ctx, "请输入 1~5 选择模块，或发 0 退出菜单~")
            return True

        if menu == "settings":
            if num == 1:
                self._set_pending_menu(session_key, sender_id, "settings_profile")
                await self._reply(event_ctx, ui.settings_profile_menu_text(self._state, scope))
                return True
            if num == 2:
                self._set_pending_menu(session_key, sender_id, "settings_mode")
                await self._reply(event_ctx, ui.settings_mode_menu_text(self._state, scope))
                return True
            if num in (3, 4, 5):
                key_map = {3: "enabled", 4: "voice_reply_enabled", 5: "meme_enabled"}
                target_key = key_map[num]
                cfg_now = ui.effective_settings(self._state, scope)
                if target_key == "enabled":
                    cur_val = cfg_now["enabled"] and (not is_group or target_id in (self._state.get("enabled_groups") or []))
                else:
                    cur_val = bool(cfg_now.get(target_key, True))
                async with self._state_lock:
                    reply_msg, changed = ui.apply_setting(
                        self._state,
                        action="set",
                        key=target_key,
                        value=not cur_val,
                        required_scope="conversation",
                        is_group=is_group,
                        target_id=target_id,
                        sender_id=sender_id,
                        owner_ids=owner_ids,
                    )
                    if changed:
                        self._mark_state_dirty(immediate=True)
                self._set_pending_menu(session_key, sender_id, "settings")
                await self._reply(event_ctx, reply_msg)
                return True
            if num == 6 and not is_group:
                if not self._is_configured_owner(sender_id):
                    self._clear_pending_menu(session_key, sender_id)
                    await self._reply(
                        event_ctx,
                        self._owner_denied_msg(is_group=False, sender_id=sender_id, feature_name="全局设置"),
                    )
                    return True
                self._set_pending_menu(session_key, sender_id, "settings_global")
                await self._reply(event_ctx, ui.settings_global_menu_text(self._state))
                return True
            max_opt = 5 if is_group else 6
            await self._reply(event_ctx, f"请输入 1~{max_opt} 选择设置项，或发 0 退出~")
            return True

        if menu == "settings_profile":
            prof_map = {1: "安静", 2: "均衡", 3: "热闹"}
            if num in prof_map:
                async with self._state_lock:
                    reply_msg, changed = ui.apply_setting(
                        self._state,
                        action="profile",
                        key="",
                        value=prof_map[num],
                        required_scope="conversation",
                        is_group=is_group,
                        target_id=target_id,
                        sender_id=sender_id,
                        owner_ids=owner_ids,
                    )
                    if changed:
                        self._mark_state_dirty(immediate=True)
                self._set_pending_menu(session_key, sender_id, "settings")
                await self._reply(event_ctx, reply_msg)
                return True
            await self._reply(event_ctx, "请输入 1（安静）、2（均衡）、3（热闹），或发 0 返回设置~")
            return True

        if menu == "settings_mode":
            mode_map = {1: "live", 2: "sweet"}
            if num in mode_map:
                async with self._state_lock:
                    reply_msg, changed = ui.apply_setting(
                        self._state,
                        action="set",
                        key="mode",
                        value=mode_map[num],
                        required_scope="conversation",
                        is_group=is_group,
                        target_id=target_id,
                        sender_id=sender_id,
                        owner_ids=owner_ids,
                    )
                    if changed:
                        self._mark_state_dirty(immediate=True)
                self._set_pending_menu(session_key, sender_id, "settings")
                await self._reply(event_ctx, reply_msg)
                return True
            await self._reply(event_ctx, "请输入 1（活人）或 2（甜宠），或发 0 返回设置~")
            return True

        if menu == "settings_global":
            g_map = {
                1: ("auto_moments_enabled", False),
                2: ("moments_auto_interact_enabled", False),
                3: ("auto_accept_friend_enabled", True),
            }
            if num in g_map:
                g_key, g_default = g_map[num]
                cur_val = bool(self._state.get(g_key, g_default))
                async with self._state_lock:
                    reply_msg, changed = ui.apply_setting(
                        self._state,
                        action="set",
                        key=g_key,
                        value=not cur_val,
                        required_scope="global",
                        is_group=is_group,
                        target_id=target_id,
                        sender_id=sender_id,
                        owner_ids=owner_ids,
                    )
                    if changed:
                        self._mark_state_dirty(immediate=True)
                if changed:
                    self._set_pending_menu(session_key, sender_id, "settings_global")
                    await self._reply(event_ctx, f"{reply_msg}\n\n{ui.settings_global_menu_text(self._state)}")
                else:
                    self._clear_pending_menu(session_key, sender_id)
                    await self._reply(event_ctx, reply_msg)
                return True
            await self._reply(event_ctx, "请输入 1~3 切换全局开关，或发 0 返回设置~")
            return True

        if menu == "memory":
            if num == 1:
                self._set_pending_menu(session_key, sender_id, "memory_add_wait")
                await self._reply(
                    event_ctx,
                    "✏️ 请直接发送要记住的内容（发 0 取消）：\n"
                    "• 普通事实：直接发句子（如：我改喝燕麦拿铁了）\n"
                    "• 精准触发：发「关键词1/关键词2 = 设定内容」（主人私聊加「全局 」写公开设定）",
                )
                return True
            if num == 2:
                self._set_pending_menu(session_key, sender_id, "memory_forget_wait")
                await self._reply(event_ctx, "🗑️ 请直接发送要忘掉的关键词（发 0 取消）：")
                return True
            if num == 3:
                self._clear_pending_menu(session_key, sender_id)
                card = await self._exec_memory_consolidate(is_group=is_group, launcher_id=launcher_id, sender_id=sender_id)
                await self._reply(event_ctx, card)
                return True
            if num == 4:
                self._clear_pending_menu(session_key, sender_id)
                await self._reply(event_ctx, self._exec_memory_reset(session_key=session_key, doc_key=doc_key))
                return True
            if num == 5:
                self._set_pending_menu(session_key, sender_id, "memory_clear_confirm")
                scope_cn = "本群全部长期记忆与短期对话" if is_group else "关于你的全部长期记忆、触发设定与短期对话"
                await self._reply(event_ctx, f"⚠️ 确认清空{scope_cn}吗？\n1. 确认清空\n0. 返回取消")
                return True
            await self._reply(event_ctx, "请输入 1~5 选择记忆操作，或发 0 退出~")
            return True

        if menu == "memory_clear_confirm":
            if num == 1:
                self._clear_pending_menu(session_key, sender_id)
                msg = await self._exec_memory_clear(
                    is_group=is_group,
                    launcher_id=launcher_id,
                    sender_id=sender_id,
                    session_key=session_key,
                    doc_key=doc_key,
                )
                await self._reply(event_ctx, msg)
                return True
            await self._reply(event_ctx, "回复 1 确认清空，回复 0 返回取消~")
            return True

        if menu == "moments":
            rows = self._owner_moments_cache.get(session_key) or []
            if 1 <= num <= len(rows):
                self._set_pending_menu(session_key, sender_id, "moments_item", {"moment_index": num})
                await self._reply(event_ctx, self._format_moment_item_menu(rows, num))
                return True
            await self._reply(event_ctx, f"当前列表共 {len(rows)} 条，请回复 1~{len(rows)}、回复「发」发新动态，或发 0 退出~")
            return True

        if menu == "moments_item":
            rows = self._owner_moments_cache.get(session_key) or []
            idx_num = int(data.get("moment_index", 1))
            if not rows or not (1 <= idx_num <= len(rows)):
                self._clear_pending_menu(session_key, sender_id)
                await self._reply(event_ctx, "朋友圈列表已过期，请发「大肥鱼 朋友圈」重新加载~")
                return True
            if num == 1:
                self._clear_pending_menu(session_key, sender_id)
                msg_txt, meme_b64 = await self._handle_owner_moment_interaction_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="like",
                    index_num=idx_num,
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            if num == 2:
                self._set_pending_menu(session_key, sender_id, "moments_comment_wait", {"moment_index": idx_num})
                await self._reply(event_ctx, f"💬 请发送要给第 #{idx_num} 条朋友圈留的评论（发「自动」由大肥鱼自由发挥，发 0 取消）：")
                return True
            if num == 3:
                comments = [c for c in (rows[idx_num - 1].get("comments") or []) if isinstance(c, dict)]
                if not comments:
                    await self._reply(event_ctx, "这条动态暂时还没有评论可以回复，请选 1 点赞、2 评论，或发 0 返回~")
                    return True
                self._set_pending_menu(session_key, sender_id, "moments_reply_pick", {"moment_index": idx_num})
                await self._reply(event_ctx, self._format_moment_comments_pick(rows, idx_num))
                return True
            await self._reply(event_ctx, "请输入 1（点赞）、2（评论）、3（回复评论），或发 0 返回~")
            return True

        if menu == "moments_reply_pick":
            rows = self._owner_moments_cache.get(session_key) or []
            idx_num = int(data.get("moment_index", 1))
            comments = (
                [c for c in (rows[idx_num - 1].get("comments") or []) if isinstance(c, dict)]
                if rows and 1 <= idx_num <= len(rows)
                else []
            )
            if 1 <= num <= len(comments):
                self._set_pending_menu(
                    session_key,
                    sender_id,
                    "moments_reply_wait",
                    {"moment_index": idx_num, "comment_index": num},
                )
                cnick = str(comments[num - 1].get("nickname") or comments[num - 1].get("username") or "好友").strip()
                await self._reply(
                    event_ctx,
                    f"💬 请发送要原生回复给「{cnick}」（评论 #{num}）的内容（发「自动」由大肥鱼自由发挥，发 0 取消）：",
                )
                return True
            await self._reply(event_ctx, f"请输入 1~{len(comments)} 选择评论，或发 0 返回~")
            return True

        if menu == "friends":
            if num == 9:
                self._set_pending_menu(session_key, sender_id, "friends_kw_wait")
                await self._reply(event_ctx, "🔑 请发送自动通过好友的验证关键词（多个用空格分隔，发「清空」恢复无限制，发 0 取消）：")
                return True
            cached_reqs = self._owner_friend_requests_cache.get(session_key) or []
            if 1 <= num <= len(cached_reqs):
                self._clear_pending_menu(session_key, sender_id)
                msg_txt, meme_b64 = await self._handle_owner_friend_request_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="accept",
                    arg=str(num),
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True
            await self._reply(
                event_ctx,
                f"当前共 {len(cached_reqs)} 条好友申请，请回复 1~{len(cached_reqs)} 通过申请、回复 9 设置验证词，或发 0 退出~"
                if cached_reqs
                else "当前暂无待处理申请，请回复 9 设置验证词，或发 0 退出~",
            )
            return True

        self._clear_pending_menu(session_key, sender_id)
        return False

    # ------------------------------------------------------------------
    # Group wake & continuation checks
    # ------------------------------------------------------------------
    @staticmethod
    def _should_ignore_plugin_command(text: str) -> bool:
        if not text:
            return True
        stripped = text.strip()
        if not stripped:
            return True
        if (
            stripped in ("[图片]", "[动画表情]", "[语音]", "[语音消息]")
            or "<emoji " in stripped
            or stripped.startswith("<msg><emoji")
            or "<voicemsg " in stripped
            or stripped.startswith("<msg><voicemsg")
            or "<img_b64>" in stripped
            or "<file_b64" in stripped
            or "<type>5</type>" in stripped
            or "<type>6</type>" in stripped
            or "<type>19</type>" in stripped
            or "<recorditem>" in stripped
            or "<type>57</type>" in stripped
            or "<refermsg>" in stripped
        ):
            return False
        if stripped.startswith(IGNORE_PREFIXES):
            return True
        if SMS_OR_PHONE_RE.fullmatch(stripped):
            return True
        if stripped.startswith("{") and stripped.endswith("}"):
            return True
        if "token" in stripped.lower() and ("device" in stripped.lower() or "openid" in stripped.lower()):
            return True
        return False

    def _record_group_bot_activity(self, group_id: str, speaker_id: str, reply_text: str) -> None:
        now = time.time()
        conv = self._group_active_conv.get(group_id)
        active_speakers: set[str] = (
            set(conv.get("active_speakers", set()))
            if isinstance(conv, dict) and (now - float(conv.get("last_bot_ts", 0.0))) < 180.0
            else set()
        )
        if speaker_id:
            active_speakers.add(speaker_id)
        self._lru_set(
            self._group_active_conv,
            group_id,
            {
                "last_bot_ts": now,
                "last_speaker_id": speaker_id,
                "active_speakers": active_speakers,
                "quiet_speakers": set(),
                "last_bot_reply": (reply_text or "").strip()[:120],
            },
        )
        self._lru_set(self._group_interject_meta, group_id, {"last_judge_ts": now, "unjudged_count": 0})
        self._record_bot_sent(reply_text, group_id)

    def _should_check_active_continuation(
        self,
        group_id: str,
        sender_id: str,
        msg_chain: Any,
        text: str,
        raw_source_obj: Any = None,
        *,
        session_key: str,
        msg_recv_ts: float | None = None,
    ) -> bool:
        settings = self._settings_for(group_id, is_group=True)
        if not settings["enabled"] or not settings["continuation_enabled"] or settings["explicit_only"]:
            return False
        s = (text or "").strip()
        if not s or len(s) > 200 or s.startswith(df.NON_REPEAT_PREFIXES):
            return False
        # Bare WeChat built-in emoji reactions (e.g. "[捂脸]", "[旺柴]") alone should not trigger continuation
        if re.fullmatch(r"(?:\[[^\[\]\s]{1,8}\]\s*)+", s):
            return False
        if self._should_ignore_plugin_command(s):
            return False
        has_at_comp = False
        if msg_chain:
            try:
                has_at_comp = any(isinstance(c, platform_message.At) for c in msg_chain)
            except Exception:
                has_at_comp = False
        if (s.startswith("@") or has_at_comp) and not self._is_group_woken(msg_chain, s, raw_source_obj):
            return False
        conv = self._group_active_conv.get(session_key)
        if not isinstance(conv, dict):
            return False
        last_bot_ts = float(conv.get("last_bot_ts", 0.0))
        if msg_recv_ts is not None and last_bot_ts > 0.0 and float(msg_recv_ts) < last_bot_ts:
            return False
        elapsed = time.time() - last_bot_ts
        if elapsed < 0 or elapsed > 180.0:
            return False
        last_speaker = str(conv.get("last_speaker_id", ""))
        active_speakers: set[str] = conv.get("active_speakers") or set()
        quiet_speakers: set[str] = conv.get("quiet_speakers") or set()
        if (sender_id == last_speaker or sender_id in active_speakers) and elapsed <= 90.0:
            return True
        if elapsed <= 60.0 and sender_id not in quiet_speakers:
            return True
        discussion_kws = (
            "这家伙", "这货", "这鱼", "肥鱼", "鲸鱼", "鲸鱼娘", "小鲸鱼",
            "机器人", "AI", "ai", "人机",
        )
        if elapsed <= 120.0 and any(kw in s for kw in discussion_kws):
            return True
        if (
            elapsed <= 120.0
            and sender_id not in quiet_speakers
            and _shares_topic_keyword(s, str(conv.get("last_bot_reply", "")))
        ):
            return True
        return False

    @staticmethod
    def _is_group_woken(message_chain: Any, raw_text: str, raw_source_obj: Any = None) -> bool:
        if isinstance(raw_source_obj, dict) and bool(raw_source_obj.get("is_at")):
            return True
        bot_names = tuple(str(n).strip().lower() for n in df.get_dynamic_bot_names() if str(n).strip())
        has_other_at = False
        if message_chain:
            try:
                for comp in message_chain:
                    if isinstance(comp, platform_message.At):
                        target = str(
                            getattr(comp, "target", "")
                            or getattr(comp, "member_id", "")
                            or getattr(comp, "user_id", "")
                            or ""
                        ).strip().lower()
                        display = str(
                            getattr(comp, "display", "")
                            or getattr(comp, "name", "")
                            or getattr(comp, "nickname", "")
                            or ""
                        ).strip().lstrip("@").lower()
                        if not target and not display:
                            return True
                        if (
                            target in bot_names
                            or display in bot_names
                            or any(w in display for w in ("大肥鱼", "鲸鱼娘", "小鲸鱼", "肥鱼"))
                        ):
                            return True
                        has_other_at = True
            except Exception:
                pass
        s = (raw_text or "").strip()
        s_safe = _strip_urls_emails_and_paths_for_wake(s)
        for m_name in re.findall(r"(?<![A-Za-z0-9._%+-])@([^\s\u2005,，:：？\?!！]+)", s_safe):
            if m_name.lower() in bot_names or any(w in m_name for w in ("大肥鱼", "鲸鱼娘", "小鲸鱼", "鲸鱼人设", "肥鱼")):
                return True
        m_lead = re.match(r"^(?:@[^\s\u2005]+[\s\u2005]*)+", s)
        if m_lead:
            leading_mentions = re.findall(r"@([^\s\u2005,，:：？\?!！]+)", m_lead.group(0))
            for m_name in leading_mentions:
                if m_name.lower() in bot_names or any(w in m_name for w in ("大肥鱼", "鲸鱼娘", "小鲸鱼", "肥鱼")):
                    return True
                has_other_at = True
        s_no_at = re.sub(r"^(?:@[^\s\u2005]+[\s\u2005]*)+", "", s).strip()
        s_no_at_safe = _strip_urls_emails_and_paths_for_wake(s_no_at)
        if has_other_at:
            return bool(re.match(r"^(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设)(?:[,，:：？\?!！\s]|$)", s_no_at_safe))
        if GROUP_WAKE_RE.match(s_safe) or GROUP_WAKE_RE.match(s_no_at_safe):
            return True
        for bn in bot_names:
            if len(bn) >= 2 and not bn.startswith("wxid_"):
                esc_bn = re.escape(bn)
                is_ascii_bn = bn.isascii() and any(ch.isalnum() for ch in bn)
                lead_pat = (
                    rf"^(?:{esc_bn})(?![A-Za-z0-9_])(?:[,，:：？\?!！\s]|$)"
                    if is_ascii_bn
                    else rf"^(?:{esc_bn})(?:[,，:：？\?!！\s]|$)"
                )
                tail_pat = (
                    rf"[,，:：]\s*(?:{esc_bn})(?![A-Za-z0-9_])[,，:：？\?!！\s]*$"
                    if is_ascii_bn
                    else rf"(?:^|[,，:：\s])(?:{esc_bn})[,，:：？\?!！\s]*$"
                )
                if re.match(lead_pat, s_no_at_safe, re.IGNORECASE) or (
                    re.search(tail_pat, s_no_at_safe, re.IGNORECASE)
                ):
                    return True
        return False

    @staticmethod
    def _is_explicit_at_wake(message_chain: Any, raw_text: str, raw_source_obj: Any = None) -> bool:
        if isinstance(raw_source_obj, dict) and bool(raw_source_obj.get("is_at")):
            return True
        bot_names = {n.lower() for n in df.get_dynamic_bot_names()} | {"大肥鱼", "鲸鱼娘", "小鲸鱼", "鲸鱼人设", "肥鱼"}
        if message_chain:
            try:
                for comp in message_chain:
                    if isinstance(comp, platform_message.At):
                        target = str(
                            getattr(comp, "target", "")
                            or getattr(comp, "id", "")
                            or getattr(comp, "user_id", "")
                            or ""
                        ).strip().lower()
                        display = str(
                            getattr(comp, "display", "")
                            or getattr(comp, "name", "")
                            or getattr(comp, "nickname", "")
                            or ""
                        ).strip().lstrip("@").lower()
                        if not target and not display:
                            return True
                        if (
                            target in bot_names
                            or display in bot_names
                            or any(w in display for w in ("大肥鱼", "鲸鱼娘", "小鲸鱼", "鲸鱼人设", "肥鱼"))
                        ):
                            return True
            except Exception:
                pass
        s_safe = _strip_urls_emails_and_paths_for_wake(raw_text)
        for m_name in re.findall(r"(?<![A-Za-z0-9._%+-])@([^\s\u2005,，:：？\?!！]+)", s_safe):
            if m_name.lower() in bot_names or any(w in m_name for w in ("大肥鱼", "鲸鱼娘", "小鲸鱼", "鲸鱼人设", "肥鱼")):
                return True
        return False

    @classmethod
    def _is_explicit_unmute_wake(cls, message_chain: Any, raw_text: str, raw_source_obj: Any = None) -> bool:
        if cls._is_explicit_at_wake(message_chain, raw_text, raw_source_obj):
            return True
        s = (raw_text or "").strip()
        s_no_at = re.sub(r"^(?:@[^\s\u2005]+[\s\u2005]*)+", "", s).strip()
        s_no_at_safe = _strip_urls_emails_and_paths_for_wake(s_no_at)
        bot_names = tuple(
            str(n).strip()
            for n in (*df.get_dynamic_bot_names(), "大肥鱼", "鲸鱼娘", "小鲸鱼", "鲸鱼人设")
            if str(n).strip() and not str(n).strip().lower().startswith("wxid_")
        )
        for bn in bot_names:
            if len(bn) < 2:
                continue
            esc_bn = re.escape(bn)
            is_ascii_bn = bn.isascii() and any(ch.isalnum() for ch in bn)
            pat = (
                rf"^(?:{esc_bn})(?![A-Za-z0-9_])(?:[,，:：？\?!！\s]|$)"
                if is_ascii_bn
                else rf"^(?:{esc_bn})(?:[,，:：？\?!！\s]|$)"
            )
            if re.match(pat, s_no_at_safe, re.IGNORECASE):
                return True
        return False

    @staticmethod
    def _strip_wake_prefix(text: str) -> str:
        s = STRIP_TRIGGER_RE.sub("", text or "").strip()
        bot_names = set(df.get_dynamic_bot_names()) | {"大肥鱼", "鲸鱼娘", "小鲸鱼", "鲸鱼人设", "肥鱼"}
        for bn in bot_names:
            bn_str = str(bn).strip()
            if not bn_str:
                continue
            esc = re.escape(bn_str)
            is_ascii_bn = bn_str.isascii() and any(ch.isalnum() for ch in bn_str)
            at_pat = (
                rf"(?<![A-Za-z0-9._%+-])@(?:{esc})(?![A-Za-z0-9_])[\s\u2005,，:：]*"
                if is_ascii_bn
                else rf"(?<![A-Za-z0-9._%+-])@(?:{esc})[\s\u2005,，:：]*"
            )
            s = re.sub(at_pat, " ", s, flags=re.IGNORECASE).strip()
            if len(bn_str) >= 2 and not bn_str.lower().startswith("wxid_"):
                lead_pat = (
                    rf"^(?:{esc})(?![A-Za-z0-9_])(?:[,，:：\s]+|$)"
                    if is_ascii_bn
                    else rf"^(?:{esc})(?:[,，:：\s]+|$)"
                )
                s = re.sub(lead_pat, "", s, flags=re.IGNORECASE).strip()
        s = re.sub(r"[ \t]{2,}", " ", s)
        return re.sub(r"[ \t]+([？\?!！,，。:：])", r"\1", s).strip()

    # ------------------------------------------------------------------
    # Unified 6-module command dispatcher (strict `大肥鱼 <模块> [动作]`)
    # ------------------------------------------------------------------
    async def _dispatch_prefix_command(
        self,
        event_ctx: context.EventContext,
        *,
        is_group: bool,
        launcher_id: str,
        sender_id: str,
        session_key: str,
        doc_key: tuple[str, str, str],
        bot_uuid: str,
        settings: dict[str, Any],
        cmd_norm: str,
        cmd_body: str,
        has_cmd_wake: bool,
        effective_text: str,
    ) -> tuple[bool, str]:
        """Handles the 4 non-settings top-level modules (`状态`, `记忆`, `朋友圈`, `好友`)
        plus natural-language music playback (`来首歌`/`我想听`).
        (`帮助` and `设置` are handled earlier so they work even in disabled groups.)
        """
        # 1. 大肥鱼 状态
        if has_cmd_wake and cmd_body == "状态":
            self._clear_pending_menu(session_key, sender_id)
            msg = await self._build_status_text(
                is_group=is_group, launcher_id=launcher_id, sender_id=sender_id, bot_uuid=bot_uuid
            )
            await self._reply(event_ctx, msg)
            return True, effective_text

        # 2. 大肥鱼 记忆 [记住 / 忘掉 / 整理 / 重置 / 清空]
        if has_cmd_wake and (cmd_body == "记忆" or cmd_body.startswith("记忆 ")):
            raw_after_wake = re.sub(r"^(?:@[^\s\u2005]+[\s\u2005]*)*大肥鱼\s*记忆\s*", "", effective_text.strip()).strip()
            if not raw_after_wake:
                self._set_pending_menu(session_key, sender_id, "memory")
                await self._reply(
                    event_ctx,
                    self._build_memory_view_text(is_group=is_group, launcher_id=launcher_id, sender_id=sender_id),
                )
                return True, effective_text

            self._clear_pending_menu(session_key, sender_id)
            if raw_after_wake == "整理":
                card = await self._exec_memory_consolidate(is_group=is_group, launcher_id=launcher_id, sender_id=sender_id)
                await self._reply(event_ctx, card)
                return True, effective_text
            if raw_after_wake == "重置":
                await self._reply(event_ctx, self._exec_memory_reset(session_key=session_key, doc_key=doc_key))
                return True, effective_text
            if raw_after_wake == "清空":
                msg = await self._exec_memory_clear(
                    is_group=is_group,
                    launcher_id=launcher_id,
                    sender_id=sender_id,
                    session_key=session_key,
                    doc_key=doc_key,
                )
                await self._reply(event_ctx, msg)
                return True, effective_text
            if raw_after_wake.startswith("记住"):
                content = raw_after_wake[2:].lstrip("：: ").strip()
                msg = await self._exec_memory_remember(
                    is_group=is_group, launcher_id=launcher_id, sender_id=sender_id, raw_content=content
                )
                await self._reply(event_ctx, msg)
                return True, effective_text
            if raw_after_wake.startswith("忘掉"):
                kw = raw_after_wake[2:].lstrip("：: ").strip()
                msg = await self._exec_memory_forget(
                    is_group=is_group, launcher_id=launcher_id, sender_id=sender_id, raw_kw=kw
                )
                await self._reply(event_ctx, msg)
                return True, effective_text

            await self._reply(
                event_ctx,
                "记忆用法：「大肥鱼 记忆」（引导菜单）|「大肥鱼 记忆 记住 <内容 或 词=内容>」|「大肥鱼 记忆 忘掉 <词>」|「大肥鱼 记忆 整理 / 重置 / 清空」",
            )
            return True, effective_text

        # 3. 大肥鱼 朋友圈 [发 / 赞 / 评 / 回]（纯真实微信朋友圈，仅主人私聊）
        if has_cmd_wake and (cmd_body == "朋友圈" or cmd_body.startswith("朋友圈 ")):
            raw_arg = re.sub(r"^(?:@[^\s\u2005]+[\s\u2005]*)*大肥鱼\s*朋友圈\s*", "", effective_text.strip()).strip()
            if not raw_arg:
                msg_txt, meme_b64 = await self._browse_and_roast_moments(
                    is_group=is_group, sender_id=sender_id, session_key=session_key
                )
                if not is_group and self._is_configured_owner(sender_id):
                    self._set_pending_menu(session_key, sender_id, "moments")
                else:
                    self._clear_pending_menu(session_key, sender_id)
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            self._clear_pending_menu(session_key, sender_id)
            if raw_arg == "发" or raw_arg.startswith("发 "):
                if is_group or not self._is_configured_owner(sender_id):
                    await self._reply(
                        event_ctx,
                        self._owner_denied_msg(is_group=is_group, sender_id=sender_id, feature_name="发朋友圈"),
                    )
                    return True, effective_text
                topic = raw_arg[1:].strip()
                card_txt, meme_b64 = await self._generate_and_post_moment(topic)
                await self._reply(event_ctx, card_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            m_like = re.match(r"^赞\s+(\d+)$", raw_arg)
            if m_like:
                msg_txt, meme_b64 = await self._handle_owner_moment_interaction_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="like",
                    index_num=int(m_like.group(1)),
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            m_reply = re.match(r"^回\s+(\d+)\s+(\d+)(?:\s+(.+))?$", raw_arg)
            if m_reply:
                msg_txt, meme_b64 = await self._handle_owner_moment_interaction_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="comment",
                    index_num=int(m_reply.group(1)),
                    comment_index=int(m_reply.group(2)),
                    custom_comment=(m_reply.group(3) or "").strip(),
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            m_comment = re.match(r"^评\s+(\d+)(?:\s+(.+))?$", raw_arg)
            if m_comment:
                msg_txt, meme_b64 = await self._handle_owner_moment_interaction_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="comment",
                    index_num=int(m_comment.group(1)),
                    custom_comment=(m_comment.group(2) or "").strip(),
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            await self._reply(
                event_ctx,
                "朋友圈用法（主人私聊）：「大肥鱼 朋友圈」（刷圈并引导操作）|「发 [主题]」|「赞 <序号>」|「评 <序号> [内容]」|「回 <序号> <评论号> [内容]」",
            )
            return True, effective_text

        # 4. 大肥鱼 好友 [同意 / 验证词]（仅主人私聊）
        if has_cmd_wake and (cmd_body == "好友" or cmd_body.startswith("好友 ")):
            raw_arg = re.sub(r"^(?:@[^\s\u2005]+[\s\u2005]*)*大肥鱼\s*好友\s*", "", effective_text.strip()).strip()
            if not raw_arg:
                msg_txt, meme_b64 = await self._handle_owner_friend_request_cmd(
                    is_group=is_group, sender_id=sender_id, session_key=session_key, action="list"
                )
                if not is_group and self._is_configured_owner(sender_id):
                    self._set_pending_menu(session_key, sender_id, "friends")
                else:
                    self._clear_pending_menu(session_key, sender_id)
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            self._clear_pending_menu(session_key, sender_id)
            m_acc = re.match(r"^同意\s+(\S+)$", raw_arg)
            if m_acc:
                msg_txt, meme_b64 = await self._handle_owner_friend_request_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="accept",
                    arg=m_acc.group(1).strip(),
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            m_kw = re.match(r"^验证词\s+(.+)$", raw_arg)
            if m_kw:
                msg_txt, meme_b64 = await self._handle_owner_friend_request_cmd(
                    is_group=is_group,
                    sender_id=sender_id,
                    session_key=session_key,
                    action="keywords",
                    arg=m_kw.group(1).strip(),
                )
                await self._reply(event_ctx, msg_txt, meme_b64 if settings["meme_enabled"] else None)
                return True, effective_text

            await self._reply(
                event_ctx,
                "好友用法（主人私聊）：「大肥鱼 好友」（查看并引导通过）|「大肥鱼 好友 同意 <序号或ID>」|「大肥鱼 好友 验证词 <关键词|清空>」",
            )
            return True, effective_text

        # 5. 免指令自然语言点歌（我想听歌 / 来首歌 晴天 / 给我放一首七里香）
        is_random_music = bool(NATURAL_RANDOM_MUSIC_RE.match(cmd_norm))
        m_nat_song = None if is_random_music else NATURAL_SONG_QUERY_RE.match(cmd_norm)
        nat_song_name = m_nat_song.group(1).strip() if m_nat_song else ""
        if nat_song_name and any(w in nat_song_name for w in NON_SONG_WORDS):
            nat_song_name = ""

        if is_random_music or nat_song_name:
            if is_random_music:
                song = await df.pick_random_playable_song()
                song_q = "随机歌曲"
            else:
                song_q = nat_song_name
                song = await df.search_and_fetch_music(song_q)
            if not song:
                await self._reply(event_ctx, f"翻遍了网易云和 QQ 音乐都没搜到「{song_q}」，换个歌名或者加上歌手名再试试？")
                return True, effective_text
            target_recv = launcher_id if is_group else sender_id
            card_ok, audio_ok = await df.send_music_to_wechat(target_recv, song)
            cover_b64 = await df._download_image_as_jpeg_b64(song.get("cover_url") or "")
            audio_note = (
                "✅ 已同步将歌曲 MP3 音频文件直接发到聊天窗口，点开就能听！"
                if audio_ok
                else f"⚠️ 该曲目受版权限制无法直接提取 MP3 音频流，已为你提供 {song.get('source')} 歌曲来源页链接。"
            )
            prefix_note = "🎲 顺手给你随机挑了一首好听的：\n" if is_random_music else ""
            msg = (
                f"{prefix_note}🎵 【大肥鱼点歌台 · {song.get('source')}】\n"
                f"• 歌名：{song.get('title')}\n"
                f"• 歌手：{song.get('artist')}\n"
                + (f"• 专辑：{song.get('album')}\n" if song.get("album") else "")
                + f"• 链接：{song.get('page_url')}\n"
                + f"{audio_note}"
            )
            await self._reply(event_ctx, msg, None if card_ok else cover_b64)
            return True, effective_text

        return False, effective_text
