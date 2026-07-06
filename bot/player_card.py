import asyncio
import json
from dataclasses import dataclass
from typing import Any

import voice
from khl import Bot, api
from khl.card import Card, CardMessage, Element, Module, Types


ACTION_PREFIX = "bilikook:player:"


@dataclass(frozen=True)
class PlayerPanelRef:
    guild_id: str
    channel_id: str
    msg_id: str


def parse_player_action(value: str | None) -> str | None:
    if not value or not value.startswith(ACTION_PREFIX):
        return None
    return value[len(ACTION_PREFIX) :]


def empty_player_state(guild_id: str) -> dict[str, Any]:
    return {
        "guild_id": str(guild_id),
        "status": "empty",
        "volume": None,
        "tracks": [],
        "queue_size": 0,
        "now_playing": None,
    }


def snapshot_player_state(guild_id: str) -> dict[str, Any]:
    try:
        return voice.Player(guild_id).state()
    except Exception:
        return empty_player_state(guild_id)


class PlayerPanelManager:
    def __init__(self):
        self._by_guild: dict[str, PlayerPanelRef] = {}
        self._by_channel: dict[str, PlayerPanelRef] = {}
        self._by_message: dict[str, PlayerPanelRef] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def get_by_guild(self, guild_id: str) -> PlayerPanelRef | None:
        return self._by_guild.get(str(guild_id))

    def get_by_channel(self, channel_id: str | None) -> PlayerPanelRef | None:
        if not channel_id:
            return None
        return self._by_channel.get(str(channel_id))

    def get_by_message(self, msg_id: str | None) -> PlayerPanelRef | None:
        if not msg_id:
            return None
        return self._by_message.get(str(msg_id))

    def forget(self, ref: PlayerPanelRef) -> None:
        self._by_message.pop(ref.msg_id, None)
        if self._by_channel.get(ref.channel_id) == ref:
            self._by_channel.pop(ref.channel_id, None)
        if self._by_guild.get(ref.guild_id) == ref:
            self._by_guild.pop(ref.guild_id, None)

    async def refresh(self, bot: Bot, guild_id: str) -> PlayerPanelRef | None:
        ref = self.get_by_guild(guild_id)
        if ref is None:
            return None
        return await self.show(bot, ref.guild_id, ref.channel_id, snapshot_player_state(ref.guild_id))

    async def show(
        self,
        bot: Bot,
        guild_id: str,
        channel_id: str,
        state: dict[str, Any] | None = None,
        replace: bool = False,
    ) -> PlayerPanelRef | None:
        guild_id = str(guild_id)
        channel_id = str(channel_id)
        async with self._lock_for(guild_id):
            state = state or snapshot_player_state(guild_id)
            card = build_player_card(state)
            ref = self.get_by_guild(guild_id)

            if ref and ref.channel_id == channel_id and not replace:
                try:
                    await self._update(bot, ref.msg_id, card)
                    return ref
                except Exception:
                    fallback = _state_without_cover(state)
                    if fallback is not state:
                        await self._update(bot, ref.msg_id, build_player_card(fallback))
                        return ref
                    self.forget(ref)

            channel = await bot.client.fetch_public_channel(channel_id)
            sent = await self._send_with_fallback(channel, state, card)
            msg_id = _sent_message_id(sent)
            if not msg_id:
                return None

            new_ref = PlayerPanelRef(guild_id=guild_id, channel_id=channel_id, msg_id=str(msg_id))
            old_ref = self.get_by_guild(guild_id)
            if old_ref and old_ref != new_ref:
                await self._delete(bot, old_ref.msg_id)
                self.forget(old_ref)
            self._by_guild[guild_id] = new_ref
            self._by_channel[channel_id] = new_ref
            self._by_message[new_ref.msg_id] = new_ref
            return new_ref

    async def _send_with_fallback(self, channel, state: dict[str, Any], card: CardMessage):
        try:
            return await channel.send(card)
        except Exception:
            fallback = _state_without_cover(state)
            if fallback is state:
                raise
            return await channel.send(build_player_card(fallback))

    async def _update(self, bot: Bot, msg_id: str, card: CardMessage) -> None:
        await bot.client.gate.exec_req(
            api.Message.update(
                msg_id=msg_id,
                content=json.dumps(card, ensure_ascii=False),
            )
        )

    async def _delete(self, bot: Bot, msg_id: str) -> None:
        try:
            await bot.client.gate.exec_req(api.Message.delete(msg_id=msg_id))
        except Exception:
            pass

    def _lock_for(self, guild_id: str) -> asyncio.Lock:
        guild_id = str(guild_id)
        lock = self._locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[guild_id] = lock
        return lock


def _sent_message_id(sent: Any) -> str | None:
    if isinstance(sent, dict):
        value = sent.get("msg_id") or sent.get("id")
        return str(value) if value else None

    value = getattr(sent, "id", None) or getattr(sent, "msg_id", None)
    return str(value) if value else None


def _state_without_cover(state: dict[str, Any]) -> dict[str, Any]:
    now = state.get("now_playing")
    if not isinstance(now, dict) or not _track_cover_url(now):
        return state

    clean_now = _track_without_cover(now)
    clean_tracks = []
    for track in state.get("tracks") or []:
        if track is now:
            clean_tracks.append(clean_now)
        elif isinstance(track, dict):
            clean_tracks.append(_track_without_cover(track))
        else:
            clean_tracks.append(track)

    clean_state = dict(state)
    clean_state["now_playing"] = clean_now
    clean_state["tracks"] = clean_tracks
    return clean_state


def _track_without_cover(track: dict[str, Any]) -> dict[str, Any]:
    clean = dict(track)
    clean.pop("cover_url", None)
    for key in ("extra", "extra_data"):
        extra = clean.get(key)
        if isinstance(extra, dict):
            clean_extra = dict(extra)
            clean_extra.pop("cover_url", None)
            clean_extra.pop("封面", None)
            clean[key] = clean_extra
    return clean


def build_player_card(state: dict[str, Any]) -> CardMessage:
    status = str(state.get("status") or "empty")
    now = state.get("now_playing")
    tracks = state.get("tracks") or []
    queue = tracks[1:] if now else tracks

    card = Card(theme=Types.Theme.NONE, size=Types.Size.LG)
    card.append(Module.Header("BiliKook 播放器"))

    if now:
        cover_url = _track_cover_url(now)
        cover = Element.Image(cover_url, alt=_track_title(now), size=Types.Size.SM) if cover_url else None
        card.append(Module.Section(_now_playing_text(now, status, state), accessory=cover, mode=Types.SectionMode.RIGHT))
    else:
        card.append(Module.Section(_idle_text(status, state)))

    card.append(Module.ActionGroup(*_control_buttons(status)))

    if queue:
        card.append(Module.Divider())
        card.append(Module.Context(f"待播队列：{len(queue)} 首"))
        for index, item in enumerate(queue[:5], start=1):
            card.append(Module.Context(f"{index}. {_truncate(_track_title(item), 80)}"))
        if len(queue) > 5:
            card.append(Module.Context(f"还有 {len(queue) - 5} 首未显示"))

    return CardMessage(card)


def _now_playing_text(track: dict[str, Any], status: str, state: dict[str, Any]) -> Element.Text:
    title = _track_title(track)
    requester = track.get("requester_id")
    source_url = track.get("source_url")
    lines = [
        f"**{_escape_kmd(_truncate(title, 90))}**",
        f"状态：{_status_label(status)}",
        *_progress_lines(track),
    ]

    volume = state.get("volume")
    if volume is not None:
        lines.append(f"音量：{int(float(volume) * 100)}%")
    if requester:
        lines.append(f"点歌人：(met){requester}(met)")
    if source_url:
        lines.append(f"[打开来源]({source_url})")

    return Element.Text("\n".join(lines), Types.Text.KMD)


def _idle_text(status: str, state: dict[str, Any]) -> Element.Text:
    queue_size = int(state.get("queue_size") or len(state.get("tracks") or []))
    volume = state.get("volume")
    lines = [
        f"状态：{_status_label(status)}",
        f"队列：{queue_size} 首",
    ]
    if volume is not None:
        lines.append(f"音量：{int(float(volume) * 100)}%")
    lines.append("发送 `/点歌 <B站链接或关键词>` 添加歌曲")
    return Element.Text("\n".join(lines), Types.Text.KMD)


def _control_buttons(status: str) -> list[Element.Button]:
    paused = status == "paused"
    toggle_action = "resume" if paused else "pause"
    toggle_label = "▶️" if paused else "⏸️"

    return [
        _button(toggle_label, toggle_action),
        _button("⏭️", "skip"),
        _button("⏹️", "stop"),
    ]


def _button(label: str, action: str) -> Element.Button:
    return Element.Button(
        Element.Text(label, Types.Text.PLAIN, emoji=True),
        value=f"{ACTION_PREFIX}{action}",
        click=Types.Click.RETURN_VAL,
        theme=Types.Theme.SECONDARY,
    )


def _progress_lines(track: dict[str, Any]) -> list[str]:
    elapsed = _as_int(track.get("ss"), 0)
    duration = _track_duration(track)
    if duration and duration > 0:
        return [
            _progress_bar(elapsed, duration),
            f"{_format_seconds(elapsed)} / {_format_seconds(duration)}",
        ]
    return [
        _progress_bar(0, 1),
        f"{_format_seconds(elapsed)} / --:--",
    ]


def _progress_bar(elapsed: int, duration: int, width: int = 24) -> str:
    if duration <= 0:
        return ""
    filled = max(0, min(width, round(width * elapsed / duration)))
    return "进度：" + "━" * filled + "─" * (width - filled)


def _track_duration(track: dict[str, Any]) -> int | None:
    value = track.get("duration")
    if value is None:
        extra = track.get("extra") or track.get("extra_data") or {}
        value = extra.get("duration")
    if value is None:
        return None
    return _as_int(value, 0)


def _track_cover_url(track: dict[str, Any]) -> str | None:
    value = track.get("cover_url")
    if value is None:
        extra = track.get("extra") or track.get("extra_data") or {}
        value = extra.get("cover_url") or extra.get("封面")
    return str(value) if value else None


def _track_title(track: dict[str, Any]) -> str:
    return str(track.get("title") or track.get("file") or "未知歌曲")


def _format_seconds(seconds: int) -> str:
    seconds = max(0, int(seconds))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{sec:02d}"
    return f"{minutes:02d}:{sec:02d}"


def _status_label(status: str) -> str:
    return {
        "start": "播放中",
        "playing": "播放中",
        "paused": "已暂停",
        "skip": "切歌中",
        "stop": "已停止",
        "wait": "等待点歌",
        "empty": "空闲",
    }.get(status, status)


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)] + "…"


def _escape_kmd(value: str) -> str:
    replacements = {
        "\\": "\\\\",
        "*": "\\*",
        "_": "\\_",
        "~": "\\~",
        "`": "\\`",
        "[": "\\[",
        "]": "\\]",
        "(": "\\(",
        ")": "\\)",
    }
    return "".join(replacements.get(char, char) for char in value)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default
