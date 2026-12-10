"""会话设置、三档交互档位与引导式设置文案的唯一入口。"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


@dataclass(frozen=True)
class Switch:
    key: str
    label: str
    scope: str = "conversation"


SWITCHES = (
    Switch("enabled", "回应", "conversation"),
    Switch("voice_reply_enabled", "语音", "conversation"),
    Switch("meme_enabled", "表情", "conversation"),
    Switch("auto_moments_enabled", "自动朋友圈", "global"),
    Switch("moments_auto_interact_enabled", "朋友圈互动", "global"),
    Switch("auto_accept_friend_enabled", "自动同意好友", "global"),
)
SWITCH_BY_LABEL: dict[str, Switch] = {item.label: item for item in SWITCHES}

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "voice_reply_enabled": True,
    "meme_enabled": True,
    "steal_meme_enabled": True,
    "speak_up_enabled": True,
    "group_interject_enabled": True,
    "continuation_enabled": True,
    "repeat_enabled": True,
    "mode": "live",
    "explicit_only": False,
    "repeat_config": {"min_users": 2, "prob": 0.30, "cooldown_sec": 60},
    "interject_cooldown_sec": 240,
    "interject_min_messages": 8,
}

PROFILES: dict[str, dict[str, Any]] = {
    "安静": {
        "speak_up_enabled": False,
        "group_interject_enabled": False,
        "continuation_enabled": False,
        "repeat_enabled": False,
        "explicit_only": True,
    },
    "均衡": {
        "speak_up_enabled": True,
        "group_interject_enabled": True,
        "continuation_enabled": True,
        "repeat_enabled": False,
        "explicit_only": False,
        "interject_cooldown_sec": 240,
        "interject_min_messages": 8,
    },
    "热闹": {
        "speak_up_enabled": True,
        "group_interject_enabled": True,
        "continuation_enabled": True,
        "repeat_enabled": True,
        "explicit_only": False,
        "interject_cooldown_sec": 120,
        "interject_min_messages": 4,
    },
}

_MODE_MAP: dict[str, str] = {
    "活人": "live",
    "毒舌": "live",
    "甜宠": "sweet",
}

_BOOL_MAP: dict[str, bool] = {
    "开": True,
    "开启": True,
    "关": False,
    "关闭": False,
}


def scope_key(is_group: bool, target_id: str) -> str:
    return f"{'group' if is_group else 'person'}:{target_id}"


def effective_settings(state: dict[str, Any], scope: str) -> dict[str, Any]:
    """旧全局配置只作为默认值；读取不会创建档案或改变原状态。"""
    settings = {key: state.get(key, default) for key, default in DEFAULTS.items()}
    overrides = (state.get("conversation_settings") or {}).get(scope) or {}
    settings.update(overrides)
    # 偷图统一跟随「表情」开关，不再维护独立开关
    settings["steal_meme_enabled"] = bool(settings.get("meme_enabled", True))
    has_profile_override = any(k in overrides for k in {key for p in PROFILES.values() for key in p})
    if "profile" in overrides:
        settings["profile"] = overrides["profile"]
    elif not has_profile_override:
        settings["profile"] = "沿用原设置"
    else:
        settings["profile"] = next(
            (
                p_name
                for p_name, p_vals in PROFILES.items()
                if all(settings.get(k) == v for k, v in p_vals.items())
                and settings.get("explicit_only") == p_vals.get("explicit_only")
            ),
            "自定义",
        )
    return settings


def parse_control(text: str) -> tuple[str, str, Any, str] | None:
    """严格解析 `大肥鱼 帮助` 与 `大肥鱼 设置 ...`（单发 `大肥鱼` 返回 None 走正常聊天）。"""
    s = re.sub(r"\s+", " ", (text or "").strip())
    match = re.fullmatch(r"大肥鱼\s+(.+)", s)
    if not match:
        return None
    body = match.group(1).strip()
    if body == "帮助":
        return "help", "", None, "conversation"
    if body == "设置":
        return "view", "", None, "conversation"
    if not body.startswith("设置 "):
        return None

    arg = body[3:].strip()
    if not arg:
        return "view", "", None, "conversation"
    if arg == "高级":
        return "advanced", "", None, "conversation"
    if arg in PROFILES:
        return "profile", "", arg, "conversation"
    if arg in _BOOL_MAP:
        return "set", "enabled", _BOOL_MAP[arg], "conversation"

    parts = arg.split()
    if len(parts) == 2:
        head, tail = parts
        if head in ("模式", "人格") and tail in _MODE_MAP:
            return "set", "mode", _MODE_MAP[tail], "conversation"
        sw = SWITCH_BY_LABEL.get(head)
        if sw and tail in _BOOL_MAP:
            return "set", sw.key, _BOOL_MAP[tail], sw.scope
    return "invalid", "", None, "conversation"


def help_text(is_group: bool, enabled: bool) -> str:
    lines = [
        "🐋 大肥鱼 · 功能菜单（回复数字进入，60秒有效，发 0 退出）",
        "1. 状态（心情、作息与统计）",
        "2. 设置（档位、人格与开关）",
        "3. 记忆（查看、记住、忘掉与重置）",
        "4. 朋友圈（刷圈、发圈、赞评与回评，主人私聊）",
        "5. 好友（查看申请、通过与验证词，主人私聊）",
        "平时直接聊即可点歌、发语音、搜网、看图或让群里闭嘴；也支持「大肥鱼 <模块> <动作>」一步直达",
    ]
    if is_group and not enabled:
        lines.append("本群尚未启用：回复 2 进入设置开启，或发「大肥鱼 设置 开启」")
    return "\n".join(lines)


def _flag(value: bool) -> str:
    return "开" if value else "关"


def settings_text(state: dict[str, Any], scope: str, *, advanced: bool = False) -> str:
    cfg = effective_settings(state, scope)
    is_group = scope.startswith("group:")
    active = cfg["enabled"] and (not is_group or scope[6:] in state.get("enabled_groups", []))
    mode_label = "活人" if cfg["mode"] == "live" else "甜宠"
    title = "本群设置" if is_group else "当前私聊设置"
    lines = [
        f"⚙️ {title}",
        f"回应：{_flag(active)} | 档位：{cfg['profile']} | 人格：{mode_label} | 语音：{_flag(cfg['voice_reply_enabled'])} | 表情：{_flag(cfg['meme_enabled'])}",
    ]
    if advanced:
        for item in SWITCHES:
            if item.scope == "global":
                default_global = True if item.key == "auto_accept_friend_enabled" else False
                lines.append(f"{item.label}：{_flag(bool(state.get(item.key, default_global)))}（全局，仅主人私聊）")
        lines.extend([
            "直达：大肥鱼 设置 安静/均衡/热闹 | 模式 活人/甜宠 | 语音/表情 开启/关闭",
            "全局：大肥鱼 设置 自动朋友圈 / 朋友圈互动 / 自动同意好友 开启/关闭",
        ])
    lines.extend([
        "回复数字选择（60秒有效，发 0 退出）：",
        "1. 档位（安静 / 均衡 / 热闹）",
        "2. 人格（活人 / 甜宠）",
        f"3. 开关回应（当前：{_flag(active)}）",
        f"4. 开关语音（当前：{_flag(cfg['voice_reply_enabled'])}）",
        f"5. 开关表情（当前：{_flag(cfg['meme_enabled'])}，含偷图）",
    ])
    if not is_group:
        lines.append("6. 全局设置（自动朋友圈 / 朋友圈互动 / 自动同意好友）")
    return "\n".join(lines)


def settings_profile_menu_text(state: dict[str, Any], scope: str) -> str:
    cfg = effective_settings(state, scope)
    return "\n".join([
        f"🎛️ 切换交互档位（当前：{cfg['profile']}）",
        "1. 安静（仅明确点名/@回应，不主动插话/搭话）",
        "2. 均衡（正常接话与插话，不随机复读）",
        "3. 热闹（高频群互动，含随机复读）",
        "0. 返回设置",
    ])


def settings_mode_menu_text(state: dict[str, Any], scope: str) -> str:
    cfg = effective_settings(state, scope)
    cur = "活人" if cfg["mode"] == "live" else "甜宠"
    return "\n".join([
        f"🎭 切换人格模式（当前：{cur}）",
        "1. 活人（傲娇毒舌损友）",
        "2. 甜宠（软糯黏人陪伴）",
        "0. 返回设置",
    ])


def settings_global_menu_text(state: dict[str, Any]) -> str:
    return "\n".join([
        "🌐 全局设置（仅主人私聊，回复数字切换）：",
        f"1. 自动朋友圈（当前：{_flag(bool(state.get('auto_moments_enabled', False)))}）",
        f"2. 朋友圈互动（当前：{_flag(bool(state.get('moments_auto_interact_enabled', False)))}）",
        f"3. 自动同意好友（当前：{_flag(bool(state.get('auto_accept_friend_enabled', True)))}）",
        "0. 返回设置",
    ])


def apply_setting(
    state: dict[str, Any],
    *,
    action: str,
    key: str,
    value: Any,
    required_scope: str,
    is_group: bool,
    target_id: str,
    sender_id: str,
    owner_ids: str = "",
) -> tuple[str, bool]:
    """执行单项设置或档位切换，返回 (提示文本, 是否修改状态)。"""
    scope = scope_key(is_group, target_id)
    if required_scope == "global":
        label = next((item.label for item in SWITCHES if item.key == key), "全局设置")
        if is_group:
            return f"{label}是全局设置，请由主人在私聊中修改", False
        owners = set(re.split(r"[,，;；\s]+", owner_ids.strip())) - {""}
        if sender_id not in owners:
            if not owners:
                return f"仅主人可修改全局{label}，请先在插件配置 owner_ids 中填写主人账号 ID（你当前的账号 ID 为：{sender_id}）", False
            return f"仅主人可修改全局{label}，当前账号无权操作", False
        state[key] = value
        return f"已更新全局设置：{label}{'开启' if value else '关闭'}", True

    overrides = state.setdefault("conversation_settings", {}).setdefault(scope, {})
    if action == "profile":
        overrides.update(PROFILES[value])
        overrides["profile"] = value
    else:
        overrides[key] = value
        if key == "enabled" and is_group:
            groups = state.setdefault("enabled_groups", [])
            if value and target_id not in groups:
                groups.append(target_id)
            elif not value and target_id in groups:
                groups.remove(target_id)
    return "已更新" + settings_text(state, scope), True


def handle_control(
    state: dict[str, Any],
    text: str,
    *,
    is_group: bool,
    target_id: str,
    sender_id: str,
    owner_ids: str = "",
) -> tuple[str, bool] | None:
    """返回（回复、是否修改状态）；普通聊天返回 None，不调用模型。"""
    command = parse_control(text)
    if command is None:
        return None
    action, key, value, required_scope = command
    scope = scope_key(is_group, target_id)
    if action == "help":
        enabled = not is_group or target_id in state.get("enabled_groups", [])
        return help_text(is_group, enabled), False
    if action in ("view", "advanced"):
        return settings_text(state, scope, advanced=action == "advanced"), False
    if action == "invalid":
        return (
            "设置可选：安静 / 均衡 / 热闹 / 高级；"
            "开关示例：大肥鱼 设置 语音 关闭 | 大肥鱼 设置 模式 甜宠（也可发「大肥鱼 设置」按数字引导操作）",
            False,
        )
    return apply_setting(
        state,
        action=action,
        key=key,
        value=value,
        required_scope=required_scope,
        is_group=is_group,
        target_id=target_id,
        sender_id=sender_id,
        owner_ids=owner_ids,
    )
