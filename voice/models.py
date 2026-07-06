import os
import time
from dataclasses import dataclass, field
from enum import Enum, unique
from pathlib import Path
from typing import Any

from utils import get_display_name


@unique
class Status(Enum):
    STOP = 0
    WAIT = 1
    SKIP = 2
    END = 3
    START = 4
    PLAYING = 10
    EMPTY = 11
    PAUSED = 12


@dataclass
class Track:
    file: str
    title: str = ""
    requester_id: str | None = None
    text_channel_id: str | None = None
    source_url: str | None = None
    duration: int | None = None
    cover_url: str | None = None
    ss: float = 0
    extra: dict[str, Any] = field(default_factory=dict)
    added_at: float = field(default_factory=time.time)

    @classmethod
    def from_music(cls, music: str, extra_data: dict[str, Any] | None = None) -> "Track":
        extra = dict(extra_data or {})
        file = _normalize_music_path(music)
        title = extra.get("title") or extra.get("音乐名字") or get_display_name(file)
        requester_id = extra.get("requester_id") or extra.get("点歌人")
        text_channel_id = extra.get("text_channel_id") or extra.get("文字频道")
        source_url = extra.get("source_url") or extra.get("来源")
        duration = _normalize_int(extra.get("duration") or extra.get("总时长"))
        cover_url = extra.get("cover_url") or extra.get("封面")
        ss = float(extra.get("ss") or 0)

        return cls(
            file=file,
            title=title,
            requester_id=str(requester_id) if requester_id is not None else None,
            text_channel_id=str(text_channel_id) if text_channel_id is not None else None,
            source_url=source_url,
            duration=duration,
            cover_url=str(cover_url) if cover_url else None,
            ss=max(0, ss),
            extra=extra,
        )

    def to_public(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "title": self.title or get_display_name(self.file),
            "ss": int(self.ss),
            "requester_id": self.requester_id,
            "text_channel_id": self.text_channel_id,
            "source_url": self.source_url,
            "duration": self.duration,
            "cover_url": self.cover_url,
            "extra": self.extra,
            "extra_data": self.extra,
            "added_at": self.added_at,
        }


class PlayInfo:
    def __init__(self, guild_id: str, voice_channel_id: str, track: Track, bot_token: str):
        self.file = track.file
        self.title = track.title or get_display_name(track.file)
        self.extra_data = track.extra
        self.guild_id = guild_id
        self.voice_channel_id = voice_channel_id
        self.token = bot_token
        self.requester_id = track.requester_id
        self.text_channel_id = track.text_channel_id
        self.source_url = track.source_url


def _normalize_music_path(music: str) -> str:
    if not music:
        raise ValueError("音乐地址不能为空")

    value = music.strip()
    if value.startswith(("http://", "https://")):
        return value

    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        cwd_path = (Path.cwd() / path).resolve()
        module_path = (Path(__file__).resolve().parent / path).resolve()
        if cwd_path.exists():
            path = cwd_path
        elif module_path.exists():
            path = module_path
        else:
            path = cwd_path
    else:
        path = path.resolve()

    if not path.exists():
        raise ValueError(f"文件不存在: {music}")

    return str(path)


def _normalize_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return None
