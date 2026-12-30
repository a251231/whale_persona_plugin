"""Outbound delivery: reply cleaning/anti-echo guard, multi-bubble splitting, memes, voice and the
unified WCF-or-LangBot bubble dispatcher.

Extracted from ``components/event_listeners/whale_listener.py`` / ``diana_features.py``
(v0.5.2 A-12). Those modules remain the public compatibility facades: tests and callers keep
patching ``whale_listener`` / ``diana_features`` attributes, which the facades propagate here.
"""
from __future__ import annotations

import asyncio
import base64
import inspect
import langbot_plugin.api.entities.builtin.platform.message as platform_message
import logging
import os
import random
import re
import time
from collections import deque
from typing import Any


from langbot_plugin.api.entities import context

from . import df  # live facade proxies (see whale_core.__init__)
from .state_repo import (
    DEFAULT_API_KEY,
    DEFAULT_BASE_URL,
    DEFAULT_BOT_UUID,
    DEFAULT_SF_API_KEY,
)
from .prompts import (
    MEME_ALIASES,
    MEME_MAP,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ACTION_ASTERISK_RE",
    "ACTION_PAREN_RE",
    "BOT_PREFIX_RE",
    "INLINE_REPLY_ORDINAL_RE",
    "MD_BULLET_LINE_RE",
    "MEME_COOLDOWN_SEC_GROUP",
    "MEME_COOLDOWN_SEC_PRIVATE",
    "MEME_COOLDOWN_TURNS_GROUP",
    "MEME_COOLDOWN_TURNS_PRIVATE",
    "MEME_SEND_PROB_GROUP",
    "MEME_SEND_PROB_PRIVATE",
    "MEME_TAG_RE",
    "OutboundMixin",
    "PAREN_MEME_TAG_RE",
    "SHORT_REACTION_BUBBLES",
    "SPEAK_UP_META_ECHO_RE",
    "SPEAK_UP_TAG_RE",
    "_find_protected_spans",
    "_find_tone_mark_split",
    "_has_leaked_dsml",
    "_split_outside_protected_spans",
    "_strip_leaked_tags_and_media_echo",
    "apply_meme_delivery_gate",
    "get_meme_gate_policy",
    "is_meme_cooldown_ready",
    "plain_markdown_bullets",
]


MEME_COOLDOWN_TURNS_PRIVATE = 5
MEME_COOLDOWN_SEC_PRIVATE = 180
MEME_SEND_PROB_PRIVATE = 0.15

MEME_COOLDOWN_TURNS_GROUP = 5
MEME_COOLDOWN_SEC_GROUP = 300
MEME_SEND_PROB_GROUP = 0.38


def get_meme_gate_policy(is_group: bool) -> tuple[int, int, float]:
    """Returns `(min_turns, cooldown_sec, send_prob)` for group or private chats."""
    if is_group:
        return (
            MEME_COOLDOWN_TURNS_GROUP,
            MEME_COOLDOWN_SEC_GROUP,
            MEME_SEND_PROB_GROUP,
        )
    return (
        MEME_COOLDOWN_TURNS_PRIVATE,
        MEME_COOLDOWN_SEC_PRIVATE,
        MEME_SEND_PROB_PRIVATE,
    )


def is_meme_cooldown_ready(
    cooldown_state: dict[str, Any] | None,
    *,
    now_ts: int,
    is_group: bool,
) -> bool:
    """Checks whether the next outgoing reply satisfies turn & time cooldown for sending a meme."""
    state = cooldown_state if isinstance(cooldown_state, dict) else {}
    min_turns, cooldown_sec, _ = get_meme_gate_policy(is_group)
    turns_since_meme = int(state.get("turnsSinceMeme", 99)) + 1
    last_meme_at = int(state.get("lastMemeAt", 0))
    return turns_since_meme >= min_turns and (int(now_ts) - last_meme_at) >= cooldown_sec


def apply_meme_delivery_gate(
    cooldown_state: dict[str, Any],
    meme_b64: str | None,
    *,
    now_ts: int,
    is_group: bool,
    meme_enabled: bool,
    force: bool = False,
    pre_rolled_allowed: bool = False,
    rng_val: float | None = None,
) -> str | None:
    """Unified cooldown + real RNG delivery gate shared by main chat, group continuation and interject.

    Always advances `turnsSinceMeme` (or resets `turnsSinceMeme=0` & `lastMemeAt=now_ts` when a
    meme is actually approved to send) so all outgoing reply paths share a single cooldown budget.
    """
    min_turns, cooldown_sec, send_prob = get_meme_gate_policy(is_group)
    turns_since_meme = int(cooldown_state.get("turnsSinceMeme", 99)) + 1
    last_meme_at = int(cooldown_state.get("lastMemeAt", 0))

    effective_b64 = meme_b64 if (meme_b64 and meme_enabled) else None
    if effective_b64 and not force:
        if turns_since_meme < min_turns or (int(now_ts) - last_meme_at) < cooldown_sec:
            effective_b64 = None
        elif not pre_rolled_allowed:
            roll = random.random() if rng_val is None else float(rng_val)
            if roll >= send_prob:
                effective_b64 = None

    if effective_b64:
        cooldown_state["turnsSinceMeme"] = 0
        cooldown_state["lastMemeAt"] = int(now_ts)
    else:
        cooldown_state["turnsSinceMeme"] = turns_since_meme
    return effective_b64


# ==============================================================================
# from diana_features.py
# ==============================================================================
MD_BULLET_LINE_RE = re.compile(r"^(\s*)(?:[-*•])\s+(.+)$")
INLINE_REPLY_ORDINAL_RE = re.compile(r"^第\s*[0-9一二三四五六七八九十百千万]+\s*[步代条项点层阶段章节部分]")


def plain_markdown_bullets(text: str) -> str:
    """Converts top-level Markdown unordered list bullets (- / * / •) into plain-text
    numbered items (1. 2. 3.), while stripping the bullet symbol without double-numbering
    when an item already begins with '第 N 步/代/条' (Diana #1388).
    """
    if not text or "\n" not in text and not text.lstrip().startswith(("- ", "* ", "• ")):
        return text
    lines = text.split("\n")
    number = 0
    for i, line in enumerate(lines):
        m = MD_BULLET_LINE_RE.match(line)
        if not m:
            if not line.strip() or line == line.lstrip(" \t"):
                number = 0
            continue
        indent, item = m.group(1), m.group(2).strip()
        if indent:
            lines[i] = f"{indent}- {item}"
            continue
        if INLINE_REPLY_ORDINAL_RE.match(item):
            lines[i] = item
            continue
        number += 1
        lines[i] = f"{number}. {item}"
    return "\n".join(lines)


# ==============================================================================
# from whale_listener.py
# ==============================================================================
SHORT_REACTION_BUBBLES = frozenset(
    ("？", "?", "？？", "笑死", "不是", "不是吧", "行", "行吧", "好家伙", "啧", "切", "哼", "哇", "卧槽", "天呐", "服了", "救命")
)
_ACTION_WORDS_PATTERN = (
    r"抬头|饭碗|米饭|尾巴|腮帮|喷水|水柱|水花|扒拉|低头|哼了|拍了拍|鼓起|嚼着|咽下|擦了擦|抱起|"
    r"翻了个白眼|叹气|打了个哈欠|歪头|叉腰|戳了戳|鱼鳍|冒泡|吐泡泡|嘟囔|小声|默念|观察|嫌弃|得意|"
    r"委屈|脸红|捂脸|擦汗|星星眼|敲碗|缩回|探头|瞄了|瞥了|清嗓|挠头|摊手|抱臂|晃了晃|眯起|瞪大"
)
ACTION_PAREN_RE = re.compile(rf"[（(][^）)\n]{{0,40}}(?:{_ACTION_WORDS_PATTERN})[^）)\n]*[）)]\s*")
ACTION_ASTERISK_RE = re.compile(rf"(?<!\*)\*[^*\n]{{0,36}}(?:{_ACTION_WORDS_PATTERN})[^*\n]*\*(?!\*)\s*")
BOT_PREFIX_RE = re.compile(
    r"^(?:\[\d{1,2}:\d{2}\s+[^\]]+\]\s*[:：]?\s*|\[?(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设|本鱼)\]?\s*[:：]\s*)+"
)
MEME_TAG_RE = re.compile(r"\[(?:表情|表情包|meme)\s*[:：]\s*([^\]\s]{1,12})\s*\]", re.IGNORECASE)
PAREN_MEME_TAG_RE = re.compile(r"[（(](?:表情|表情包|meme)\s*[:：]\s*([^）)\s]{1,12})\s*[）)]", re.IGNORECASE)
SPEAK_UP_TAG_RE = re.compile(r"</?speak-up\b[^>]*>", re.IGNORECASE)
SPEAK_UP_META_ECHO_RE = re.compile(r"[（(]这个块里的内容是你自己心里冒出来的念头[^）)\n]*[）)]\s*")

# Diana v0.9.21 / #2179 / #2183 / #2184 / v0.9.30 outbound leak guards
_CODE_FENCE_SPLIT_RE = re.compile(r"(```[\s\S]*?```)")
_BROKEN_STICKER_TAG_RE = re.compile(
    r"<(?:s\s+sticker\b[^>]*|sticker\b[^>]*|/\s*s(?:_[a-z0-9_]+)?|/\s*sticker)\s*/?>(?:</\s*s\s*>|</\s*sticker\s*>)?|"
    r"<sticker\b[^>]*>[^<\n]{0,60}</sticker>|"
    r"<>\s*</\s*s_[a-z0-9_]+\s*>",
    re.IGNORECASE,
)
_LEAKED_AT_TAG_RE = re.compile(
    r"<at\b[^>]*/>|<at\b[^>]*>[^<\n]{0,40}</at>",
    re.IGNORECASE,
)
_LEAKED_TOOL_PARAM_TAG_RE = re.compile(
    r"</?(?:queries|query|url|meme|rich|send_meme|web_search|read_webpage)\b[^>]*>",
    re.IGNORECASE,
)
# DeepSeek V3.2 / V4.1 raw DSML tool-call markup leak guard (handles fullwidth ｜ U+FF5C & ASCII |,
# including paired blocks and truncated trailing <｜DSML｜function_calls> / <｜｜DSML｜｜ calls> dumps)
_LEAKED_DSML_BLOCK_RE = re.compile(
    r"<[｜|]+DSML[｜|]+[^>]*>[\s\S]*?(?:</[｜|]+DSML[｜|]+[^>]*>|$)",
    re.IGNORECASE,
)
_LEAKED_DSML_TAG_RE = re.compile(r"</?[｜|]+DSML[｜|]+[^>]*>", re.IGNORECASE)
_COPIED_MEDIA_ANNOTATION_LINE_RE = re.compile(
    r"^\s*(?:【(?:附图/表情包视觉内容|图片视觉内容|系统提醒|对方引用了消息)[^】\n]*】.*|"
    r"\[(?:发了一张图片(?:[：:][^\]]*)?|发来了一张[^\]]*|表情包[：:][^\]]*|动画表情|分享链接|合并转发[^\]]*|微信语音[^\]]*)\])\s*$"
)


def _has_leaked_dsml(text: str) -> bool:
    """Returns True when raw DeepSeek DSML tool-call markup leaked outside fenced code blocks."""
    if not text or "DSML" not in text.upper():
        return False
    parts = _CODE_FENCE_SPLIT_RE.split(text)
    for idx, seg in enumerate(parts):
        if idx % 2 == 1:
            continue
        if _LEAKED_DSML_TAG_RE.search(seg):
            return True
    return False


def _strip_leaked_tags_and_media_echo(text: str) -> str:
    """Strips broken sticker/at/declared-tool-param/DSML XML fragments and echoed internal media
    annotation lines outside fenced code blocks while preserving normal angle brackets (Diana #2179/#2183/#2184).
    """
    if not text:
        return ""
    parts = _CODE_FENCE_SPLIT_RE.split(text)
    cleaned_parts: list[str] = []
    for idx, seg in enumerate(parts):
        if idx % 2 == 1:
            # Inside fenced code block: never mutate
            cleaned_parts.append(seg)
            continue
        seg = _LEAKED_DSML_BLOCK_RE.sub("", seg)
        seg = _LEAKED_DSML_TAG_RE.sub("", seg)
        seg = _BROKEN_STICKER_TAG_RE.sub("", seg)
        seg = _LEAKED_AT_TAG_RE.sub("", seg)
        seg = _LEAKED_TOOL_PARAM_TAG_RE.sub("", seg)
        lines = seg.splitlines()
        kept_lines = [ln for ln in lines if not _COPIED_MEDIA_ANNOTATION_LINE_RE.match(ln)]
        cleaned_parts.append("\n".join(kept_lines))
    return "".join(cleaned_parts).strip()


_PROTECTED_OPEN_TO_CLOSE: dict[str, str] = {
    "《": "》",
    "〈": "〉",
    "【": "】",
    "〔": "〕",
    "「": "」",
    "『": "』",
    "“": "”",
    "‘": "’",
    "（": "）",
    "(": ")",
}
_URL_SPAN_RE = re.compile(r"https?://[^\s）)】」』》〉”’]+", re.IGNORECASE)


def _find_protected_spans(text: str) -> list[tuple[int, int]]:
    """Returns non-overlapping `[start, end)` spans that bubble splitting must never cut through:
    URLs, inline code backticks, paired CJK/ASCII brackets & quotes (ignoring English apostrophes
    like `character's` or `don't`; Diana #1639/#1645).
    """
    n = len(text)
    spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        ch = text[i]
        # 1) URLs (opaque span; trim unbalanced trailing ')' and trailing '||')
        if (ch == "h" or ch == "H") and text[i : i + 8].lower().startswith(("http://", "https://")):
            m = _URL_SPAN_RE.match(text, i)
            if m:
                end = m.end()
                while end > i and text[end - 1] == ")":
                    sub = text[i:end]
                    if sub.count(")") > sub.count("("):
                        end -= 1
                    else:
                        break
                while end - i >= 2 and text[end - 2 : end] == "||":
                    end -= 2
                if end > i:
                    spans.append((i, end))
                    i = end
                    continue
        # 2) Inline code backtick runs (`...`, ``...``)
        if ch == "`":
            run = 1
            while i + run < n and text[i + run] == "`":
                run += 1
            fence = "`" * run
            close_idx = text.find(fence, i + run)
            if close_idx != -1:
                end = close_idx + run
                spans.append((i, end))
                i = end
                continue
            i += run
            continue
        # 3) Double quotes ("...")
        if ch == '"':
            j = i + 1
            found = -1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == '"':
                    found = j
                    break
                j += 1
            if found != -1:
                spans.append((i, found + 1))
                i = found + 1
                continue
            i += 1
            continue
        # 4) Single quotes ('...'), skipping English contractions/possessives (character's, don't)
        if ch == "'":
            if i > 0 and text[i - 1].isascii() and text[i - 1].isalnum():
                i += 1
                continue
            j = i + 1
            found = -1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == "'":
                    if j + 1 < n and text[j + 1].isascii() and text[j + 1].isalnum():
                        j += 1
                        continue
                    found = j
                    break
                j += 1
            if found != -1:
                spans.append((i, found + 1))
                i = found + 1
                continue
            i += 1
            continue
        # 5) Paired CJK/ASCII brackets & smart quotes with nesting
        close_ch = _PROTECTED_OPEN_TO_CLOSE.get(ch)
        if close_ch is not None:
            depth = 1
            j = i + 1
            found = -1
            while j < n:
                cj = text[j]
                if cj == ch:
                    depth += 1
                elif cj == close_ch:
                    depth -= 1
                    if depth == 0:
                        found = j
                        break
                j += 1
            if found != -1:
                spans.append((i, found + 1))
                i = found + 1
                continue
        i += 1
    return spans


def _split_outside_protected_spans(text: str, sep: str) -> list[str]:
    """Splits `text` by `sep` only at occurrences strictly outside `_find_protected_spans(text)`."""
    if not text or not sep:
        return [text] if text else []
    spans = _find_protected_spans(text)
    parts: list[str] = []
    n = len(text)
    sep_len = len(sep)
    start = 0
    span_idx = 0
    num_spans = len(spans)
    i = 0
    while i <= n - sep_len:
        while span_idx < num_spans and spans[span_idx][1] <= i:
            span_idx += 1
        if span_idx < num_spans and spans[span_idx][0] <= i < spans[span_idx][1]:
            i = spans[span_idx][1]
            continue
        if text[i : i + sep_len] == sep:
            parts.append(text[start:i])
            i += sep_len
            start = i
            continue
        i += 1
    parts.append(text[start:])
    return parts


_TONE_MARK_SPLIT_RE = re.compile(r"（）|\(\)|[wW]{2,}|h{2,}|23{2,}")
_TONE_MARK_END_RE = re.compile(r"(?:（）|\(\)|(?:^|[^A-Za-z0-9_./])(?:[wW]{2,}|h{2,}|23{2,}))$")
_ENUMERATED_LIST_LINE_RE = re.compile(
    r"^\s*(?:[-*•]\s+|(?:\d{1,2}|[A-Za-z]|[一二三四五六七八九十]+)\s*[.、)）]\s*|"
    r"[(（]\s*(?:\d{1,2}|[A-Za-z]|[一二三四五六七八九十]+)\s*[)）]\s*|"
    r"[①②③④⑤⑥⑦⑧⑨⑩]\s*|第\s*[0-9一二三四五六七八九十]+\s*[题问步条项点]\s*)\S"
)


def _find_tone_mark_split(text: str) -> tuple[str, str] | None:
    """Splits a single-line reply right after a trailing comedic/laughter tone mark
    (`（）`, CJK+`()`, `ww`, `hhh`, `233+`), keeping the tone mark at the end of bubble 1
    while strictly skipping protected spans (URLs, code, brackets, quotes), English words
    (`aww`, `Ohh`), function calls (`main()`), bare domains (`www.example.com`), and numbers
    (`1233`, `2333.5`) (Diana #1639/#1658).
    """
    if not text or "\n" in text:
        return None
    spans = _find_protected_spans(text)
    n = len(text)
    for m in _TONE_MARK_SPLIT_RE.finditer(text):
        a, b = m.start(), m.end()
        token = m.group(0)
        is_paren = token in ("（）", "()")
        if is_paren:
            if any(sa < a and b <= sb for sa, sb in spans):
                continue
            if token == "()" and a > 0 and (text[a - 1].isascii() and (text[a - 1].isalnum() or text[a - 1] in "_.")):
                continue
            min_left = 4
        else:
            if any(sa <= a < sb or sa < b <= sb for sa, sb in spans):
                continue
            if a > 0 and text[a - 1].isascii() and (text[a - 1].isalnum() or text[a - 1] in "_./"):
                continue
            if b < n and text[b].isascii() and (text[b].isalnum() or text[b] in "_./"):
                continue
            min_left = 3
        left = text[:b].strip()
        right = text[b:].lstrip(" \t，,、").strip()
        if len(left) >= min_left and len(right) >= 2:
            return left, right
    return None


class OutboundMixin:
    """``WhaleListener`` methods for outbound (mixed into the listener class)."""

    def _load_bundled_memes(self) -> dict[str, str]:
        loaded: dict[str, str] = {}
        here = os.path.dirname(os.path.abspath(__file__))
        meme_dir = os.path.abspath(os.path.join(here, "..", "..", "assets", "memes"))
        for tag_name, (filename, _) in MEME_MAP.items():
            fpath = os.path.join(meme_dir, filename)
            if os.path.exists(fpath):
                try:
                    with open(fpath, "rb") as f:
                        loaded[tag_name] = base64.b64encode(f.read()).decode("ascii")
                except Exception as e:
                    logger.warning("Failed to load meme %s: %s", fpath, e)
        logger.info("Loaded %d bundled Dafeiyu memes from %s", len(loaded), meme_dir)
        return loaded

    def _resolve_meme_b64(self, name: str) -> tuple[str, str] | None:
        key = name.strip()
        if key in self._memes_b64:
            return key, self._memes_b64[key]
        if key in MEME_ALIASES:
            mapped = MEME_ALIASES[key]
            if mapped in self._memes_b64:
                return mapped, self._memes_b64[mapped]
        for k, b64 in self._memes_b64.items():
            if k in key or key in k:
                return k, b64
        return None

    @staticmethod
    def _sanitize_reply_echo_and_catchphrases(
        reply: str,
        user_text: str = "",
        recent_bot_texts: Any = None,
    ) -> str:
        s = (reply or "").strip()
        if not s:
            return ""
        # 1) Strip leading verbatim echo of user's message opener/catchphrase (len >= 4)
        u_clean = re.sub(r"【对方引用了消息[\s\S]*?并回复】：\s*", "", user_text or "").strip()
        u_clean = re.sub(r"^(?:@[^\s\u2005]+[\s\u2005]*)*(?:大肥鱼|鲸鱼娘|小鲸鱼|鲸鱼人设)[,，:：\s]*", "", u_clean).strip()
        if u_clean and not u_clean.startswith(("（", "(", "<", "http", "[")):
            cand_segments: list[str] = []
            if 4 <= len(u_clean) <= 36:
                cand_segments.append(u_clean)
            for seg in re.split(r"[，。！？!?、：:;；\s\n~～…]+", u_clean):
                seg = seg.strip("「」『』\"'“”()（）")
                if len(seg) >= 4 and not seg.startswith(("http", "[")):
                    cand_segments.append(seg)
            # Longest match first
            for seg in sorted(set(cand_segments), key=len, reverse=True):
                esc = re.escape(seg)
                m_echo = re.match(
                    rf"^[「『\"“]?\s*{esc}\s*[」』\"”]?[，,。！!？?、：:\s\|]+(.*)$",
                    s,
                    re.S,
                )
                if m_echo:
                    rest = m_echo.group(1).strip()
                    rest_no_meme = PAREN_MEME_TAG_RE.sub("", MEME_TAG_RE.sub("", rest)).strip()
                    if len(rest_no_meme) >= 2:
                        s = rest
                        break

        # 2) Deduplicate consecutive catchphrases within this reply & cap repetitions across recent turns
        s = re.sub(r"(哼|切)([，,！!\s]*\1)+([，,！!\s]*)", r"\1\3", s)
        s = re.sub(r"(笨蛋)([，,！!\s]*\1)+", r"\1", s)
        recent_list = [str(x or "") for x in list(recent_bot_texts or [])[-4:] if x]
        recent_benyu = sum(1 for x in recent_list[-3:] if "本鱼" in x)
        if s.count("本鱼") >= 2 or (recent_benyu >= 1 and "本鱼" in s):
            first_seen = recent_benyu >= 1
            out_parts: list[str] = []
            idx = 0
            while idx < len(s):
                pos = s.find("本鱼", idx)
                if pos < 0:
                    out_parts.append(s[idx:])
                    break
                out_parts.append(s[idx:pos])
                if not first_seen:
                    out_parts.append("本鱼")
                    first_seen = True
                else:
                    out_parts.append("我")
                idx = pos + 2
            s = "".join(out_parts)

        if recent_list:
            last_two = recent_list[-2:]
            for starter in ("哼", "切", "笨蛋"):
                if any(re.match(rf"^(?:{re.escape(starter)})(?:[，,！!\s\|]|$)", prev.strip()) for prev in last_two):
                    m_st = re.match(rf"^{re.escape(starter)}[，,！!\s\|]+(.*)$", s, re.S)
                    if m_st and len(PAREN_MEME_TAG_RE.sub("", MEME_TAG_RE.sub("", m_st.group(1))).strip()) >= 2:
                        s = m_st.group(1).strip()
                        break

        return s.strip()

    @staticmethod
    def _clean_reply(
        text: str,
        user_text: str = "",
        recent_bot_texts: Any = None,
    ) -> str:
        raw_no_tag = SPEAK_UP_META_ECHO_RE.sub("", SPEAK_UP_TAG_RE.sub("", text or "")).strip()
        raw_no_tag = _strip_leaked_tags_and_media_echo(raw_no_tag)
        s = BOT_PREFIX_RE.sub("", raw_no_tag).strip()
        s = ACTION_PAREN_RE.sub("", s)
        s = ACTION_ASTERISK_RE.sub("", s).strip()
        s = df.plain_markdown_bullets(s)
        cleaned = s if s else raw_no_tag
        if user_text or recent_bot_texts is not None:
            cleaned = OutboundMixin._sanitize_reply_echo_and_catchphrases(cleaned, user_text, recent_bot_texts)
        if len(cleaned) <= 45 and cleaned.endswith("。") and not cleaned.endswith("。。"):
            cleaned = cleaned[:-1].strip()
        return cleaned

    @staticmethod
    def _is_suitable_for_random_voice(reply_flat: str) -> bool:
        if not reply_flat:
            return False
        if "大肥鱼 " in reply_flat or "鲸鱼娘 " in reply_flat:
            return False
        low = reply_flat.lower()
        if "http" in low or "www." in low:
            return False
        if "```" in reply_flat or "`" in reply_flat or "\n" in reply_flat:
            return False
        if re.search(r"\d{4,}", reply_flat) is not None:
            return False
        if re.search(r"[A-Za-z_]{5,}", reply_flat) is not None:
            return False
        return True

    @staticmethod
    def _format_data_uri_b64(image_b64: str | None) -> str | None:
        if not image_b64:
            return None
        s = image_b64.strip()
        if not s:
            return None
        if s.startswith("data:image/"):
            return s
        if s.startswith("R0lGOD"):
            return f"data:image/gif;base64,{s}"
        if s.startswith("iVBOR"):
            return f"data:image/png;base64,{s}"
        return f"data:image/jpeg;base64,{s}"

    @staticmethod
    def _split_reply_bubbles(
        text: str,
        *,
        allow_split: bool = True,
        last_was_multi: bool = False,
    ) -> list[str]:
        s = (text or "").strip()
        if not s:
            return []
        if "```" in s:
            return [s]
        if (
            not allow_split
            or len(s) > 160
            or "\n- " in s
            or "\n• " in s
            or "\n1." in s
            or ("\n" in s and any(_ENUMERATED_LIST_LINE_RE.match(ln) for ln in s.splitlines()))
        ):
            pipe_clean = [p.strip() for p in _split_outside_protected_spans(s, "||") if p.strip()]
            return [" ".join(pipe_clean) if pipe_clean else s]

        pipe_parts = [p.strip() for p in _split_outside_protected_spans(s, "||") if p.strip()]
        if len(pipe_parts) > 1:
            raw_parts = pipe_parts
        else:
            lines = [ln.strip() for ln in _split_outside_protected_spans(s, "\n") if ln.strip()]
            if len(lines) == 2 and all(len(ln) <= 45 for ln in lines):
                raw_parts = lines
            else:
                # Comedic empty-parens (`（）` / CJK+`()`) & trailing laughter (`ww` / `hhh` / `233+`)
                # boundary: split right AFTER the tone mark, keeping it at the end of bubble 1 (Diana #1639/#1658).
                tone_split = _find_tone_mark_split(s)
                raw_parts = list(tone_split) if tone_split else [s]

        bubbles: list[str] = []
        for p in raw_parts:
            cp = p[:-1].strip() if (len(p) <= 45 and p.endswith("。") and not p.endswith("。。")) else p
            if cp:
                bubbles.append(cp)
        if not bubbles:
            return [s]

        # Cap at 2 bubbles max
        if len(bubbles) > 2:
            bubbles = [bubbles[0], " ".join(bubbles[1:])]

        # Anti-mechanical rhythm gate:
        # 1) Never split into 2 bubbles on two consecutive turns in the same session
        # 2) Never send a standalone '?' bubble when followed by a second bubble
        # 3) Merge very short 2-part splits (<16 chars total) unless the first bubble is a short reaction
        #    word or ends with a comedic/laughter tone mark (`（）`/`()`/`ww`/`hhh`/`233+`)
        if len(bubbles) == 2:
            if bubbles[0] in ("？", "?", "？？", "!", "！", "…", "..."):
                return [bubbles[1]]
            total_chars = len(bubbles[0]) + len(bubbles[1])
            is_reaction_lead = bubbles[0] in SHORT_REACTION_BUBBLES
            is_tone_mark_lead = bool(_TONE_MARK_END_RE.search(bubbles[0]))
            if last_was_multi or (total_chars < 16 and not is_reaction_lead and not is_tone_mark_lead):
                return [f"{bubbles[0]} {bubbles[1]}"]

        return bubbles

    async def _send_followup_bubbles(
        self,
        target_id: str,
        bubbles: list[str],
        final_image_b64: str | None = None,
        *,
        is_group: bool = False,
        bot_uuid: str,
    ) -> None:
        target_type = "group" if is_group else "person"
        for b_txt in bubbles:
            delay = min(2.0, max(0.75, len(b_txt) * 0.065))
            await asyncio.sleep(delay)
            sent_wcf = await df.send_wcf_text_or_image(target_id, text=b_txt)
            if not sent_wcf:
                try:
                    chain = platform_message.MessageChain([platform_message.Plain(text=b_txt)])
                    await self.plugin.send_message(
                        bot_uuid=bot_uuid,
                        target_type=target_type,
                        target_id=target_id,
                        message_chain=chain,
                    )
                except Exception as e:
                    logger.debug("Fallback send_message text failed: %s", e)

        if final_image_b64:
            await asyncio.sleep(0.65)
            sent_img = await df.send_wcf_text_or_image(target_id, image_b64=final_image_b64)
            if not sent_img:
                try:
                    uri_b64 = self._format_data_uri_b64(final_image_b64) or final_image_b64
                    chain = platform_message.MessageChain([platform_message.Image(base64=uri_b64)])
                    await self.plugin.send_message(
                        bot_uuid=bot_uuid,
                        target_type=target_type,
                        target_id=target_id,
                        message_chain=chain,
                    )
                except Exception as e:
                    logger.debug("Fallback send_message image failed: %s", e)

    def _extract_text_and_meme(self, text: str) -> tuple[str, str | None, str | None]:
        meme_tag: str | None = None
        meme_b64: str | None = None
        for pattern in (MEME_TAG_RE, PAREN_MEME_TAG_RE):
            if meme_b64 is not None:
                break
            for m in pattern.finditer(text or ""):
                raw_tag = m.group(1).strip()
                resolved = self._resolve_meme_b64(raw_tag)
                if resolved:
                    meme_tag, meme_b64 = resolved
                    break
        cleaned = PAREN_MEME_TAG_RE.sub("", MEME_TAG_RE.sub("", text or "")).strip()
        return cleaned, meme_tag, meme_b64

    async def _synthesize_tts_mp3(
        self,
        text: str,
        *,
        sf_api_key: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> str | None:
        sf_key = (
            sf_api_key
            if sf_api_key is not None
            else self._get_config_str("siliconflow_api_key", DEFAULT_SF_API_KEY)
        )
        ds_key = (
            api_key
            if api_key is not None
            else self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
        )
        ds_url = (
            base_url
            if base_url is not None
            else self._get_config_str("deepseek_base_url", DEFAULT_BASE_URL)
        ).rstrip("/")
        try:
            return await df.synthesize_tts_mp3_b64(
                text,
                sf_api_key=sf_key,
                deepseek_api_key=ds_key,
                deepseek_base_url=ds_url,
            )
        except TypeError:
            return await df.synthesize_tts_mp3_b64(text, sf_api_key=sf_key)

    async def _synthesize_and_send_voice(
        self,
        receiver: str,
        text: str,
        *,
        sf_api_key: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> bool:
        sf_key = (
            sf_api_key
            if sf_api_key is not None
            else self._get_config_str("siliconflow_api_key", DEFAULT_SF_API_KEY)
        )
        ds_key = (
            api_key
            if api_key is not None
            else self._get_config_str("deepseek_api_key", DEFAULT_API_KEY)
        )
        ds_url = (
            base_url
            if base_url is not None
            else self._get_config_str("deepseek_base_url", DEFAULT_BASE_URL)
        ).rstrip("/")
        try:
            return await df.synthesize_and_send_wcf_voice(
                receiver,
                text,
                sf_api_key=sf_key,
                deepseek_api_key=ds_key,
                deepseek_base_url=ds_url,
            )
        except TypeError:
            return await df.synthesize_and_send_wcf_voice(receiver, text, sf_api_key=sf_key)

    async def _send_proactive_wechat(self, target_id: str, text: str, image_b64: str | None = None) -> bool:
        self._clear_ended_invocation()
        clean_text = SPEAK_UP_META_ECHO_RE.sub("", SPEAK_UP_TAG_RE.sub("", text or "")).strip()
        bubbles = self._split_reply_bubbles(clean_text) if clean_text else []
        send_img = image_b64 if self._settings_for(target_id)["meme_enabled"] else None
        if not bubbles and not send_img:
            return False
        if bubbles:
            bot_uuid = self._get_config_str("target_bot_uuid", DEFAULT_BOT_UUID)
            self._record_bot_sent(" || ".join(bubbles), f"{bot_uuid}:person:{target_id}:{target_id}")

        # Prefer direct WCF gateway delivery (supports multi-bubble typing rhythm reliably in background tasks)
        if bubbles:
            ok_first = await df.send_wcf_text_or_image(
                target_id, bubbles[0], send_img if len(bubbles) == 1 else None
            )
            if ok_first:
                if len(bubbles) > 1:
                    await self._send_followup_bubbles(
                        target_id, bubbles[1:], send_img,
                        bot_uuid=self._get_config_str("target_bot_uuid", DEFAULT_BOT_UUID),
                    )
                return True
        elif send_img:
            if await df.send_wcf_text_or_image(target_id, "", send_img):
                return True

        # Fallback to LangBot plugin send_message API
        try:
            joined_text = "\n".join(bubbles) if bubbles else ""
            comps: list[Any] = []
            if joined_text:
                comps.append(platform_message.Plain(text=joined_text))
            if send_img:
                uri_img = self._format_data_uri_b64(send_img) or send_img
                comps.append(platform_message.Image(base64=uri_img))
            if not comps:
                return False
            chain = platform_message.MessageChain(comps)
            await self.plugin.send_message(
                bot_uuid=self._get_config_str("target_bot_uuid", DEFAULT_BOT_UUID),
                target_type="person",
                target_id=target_id,
                message_chain=chain,
            )
            return True
        except Exception:
            return False

    def _record_bot_sent(self, text: str, session_key: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        q = self._recent_bot_sent_texts.get(session_key)
        if q is None:
            q = self._lru_set(self._recent_bot_sent_texts, session_key, deque(maxlen=40))
        else:
            self._lru_touch(self._recent_bot_sent_texts, session_key)
        for part in re.split(r"\|\||/", clean):
            p = part.strip()
            if len(p) >= 4:
                q.append(p[:80])

    @staticmethod
    def _supports_reply_message_chain(event: Any) -> bool:
        if event is None:
            return False
        model_fields = getattr(type(event), "model_fields", None)
        if isinstance(model_fields, dict):
            return "reply_message_chain" in model_fields
        return hasattr(event, "reply_message_chain")

    @staticmethod
    async def _reply(event_ctx: context.EventContext, text: str = "", image_b64: str | None = None) -> None:
        comps: list[Any] = []
        if text:
            comps.append(platform_message.Plain(text=text))
        if image_b64:
            uri_b64 = OutboundMixin._format_data_uri_b64(image_b64) or image_b64
            comps.append(platform_message.Image(base64=uri_b64))
        if not comps:
            return
        chain = platform_message.MessageChain(comps)
        ev = getattr(event_ctx, "event", None)
        if OutboundMixin._supports_reply_message_chain(ev):
            ev.reply_message_chain = chain
        else:
            reply_fn = getattr(event_ctx, "reply", None)
            if callable(reply_fn):
                res = reply_fn(chain)
                if inspect.isawaitable(res):
                    await res
        event_ctx.prevent_default()

    async def _reply_group_no_at(
        self,
        event_ctx: context.EventContext,
        group_id: str,
        text: str = "",
        image_b64: str | None = None,
    ) -> None:
        """Sends a group reply directly via WCF gateway without @-mentioning the speaker."""
        if not text and not image_b64:
            return
        ok = await df.send_wcf_text_or_image(group_id, text=text, image_b64=image_b64)
        if ok:
            event_ctx.prevent_default()
        else:
            await self._reply(event_ctx, text, image_b64)


    def _record_group_side_reply(
        self,
        session_key: str,
        sender_name: str,
        user_text: str,
        bubbles: list[str],
        *,
        meme_tag: str | None = None,
    ) -> tuple[str, float]:
        """Shared bookkeeping for unprompted group replies (continuation / interjection).

        Records the multi-bubble flag, the user/assistant history pair, the group context line and
        the anti-repeat ledger. Returns ``(joined_log, now_ts)``.
        """
        self._lru_set(self._last_multi_bubble, session_key, len(bubbles) > 1)
        joined_log = " ".join(bubbles)
        hist_assistant = f'{joined_log} <sticker name="{meme_tag}"/>'.strip() if meme_tag else joined_log
        now_ts = time.time()
        hist = list(self._histories.get(session_key, []))
        hist.append((now_ts, "user", f"[{sender_name}] {user_text}"))
        hist.append((now_ts, "assistant", hist_assistant))
        self._lru_set(self._histories, session_key, hist[-24:])
        df.append_group_context_line(
            self._group_msg_buffers,
            session_key,
            "__self__",
            hist_assistant[:120],
            sender_name="大肥鱼",
            is_self=True,
            now_ts=now_ts,
        )
        self._record_bot_sent(joined_log, session_key)
        return joined_log, now_ts

    async def _apply_meme_delivery_gate(
        self,
        cooldown_state: dict[str, Any],
        meme_b64: str | None,
        *,
        meme_tag: str | None,
        settings: dict[str, Any],
        now_ts: int,
        is_group: bool,
        force: bool = False,
        pre_rolled_allowed: bool = False,
        rng_val: float | None = None,
    ) -> str | None:
        """Applies the unified cooldown + RNG gate across main chat, group continuation, and interject."""
        async with self._state_lock:
            approved_b64 = df.apply_meme_delivery_gate(
                cooldown_state,
                meme_b64,
                now_ts=now_ts,
                is_group=is_group,
                meme_enabled=bool(settings.get("meme_enabled", True)),
                force=force,
                pre_rolled_allowed=pre_rolled_allowed,
                rng_val=rng_val,
            )
        self._mark_state_dirty()
        if not approved_b64:
            return None
        return df.pick_stolen_or_official_meme(
            meme_tag or "搞笑", approved_b64, settings, self._stolen_memes
        )

    async def _send_unified_bubbles(
        self,
        event_ctx: context.EventContext,
        *,
        session_key: str,
        target_id: str,
        bubbles: list[str],
        image_b64: str | None = None,
        is_group: bool,
        bot_uuid: str = "",
        fallback_text: str = "",
    ) -> None:
        """Unified multi-bubble delivery for group continuation, group interjection and main replies.

        * The first bubble goes out immediately: groups via ``self._reply_group_no_at`` (WCF direct
          send, never an ``@nickname`` prefix, LangBot reply as fallback), private chats via
          ``self._reply``.
        * A single bubble carries the image/meme; with several bubbles the image is deferred to the
          end of the follow-up task so it never interrupts the text rhythm.
        * Remaining bubbles are paced by ``self._send_followup_bubbles`` as a session task.

        The hooks are looked up on ``self`` so tests that patch ``_reply_group_no_at`` /
        ``_send_followup_bubbles`` on the listener instance keep intercepting delivery.
        """
        first_txt = bubbles[0] if bubbles else fallback_text
        first_img = image_b64 if len(bubbles) <= 1 else None
        if is_group:
            await self._reply_group_no_at(event_ctx, target_id, first_txt, first_img)
        else:
            await self._reply(event_ctx, first_txt, first_img)
        if len(bubbles) > 1:
            self._start_session_task(
                session_key,
                self._send_followup_bubbles(
                    target_id,
                    bubbles[1:],
                    image_b64,
                    is_group=is_group,
                    bot_uuid=bot_uuid,
                ),
            )
