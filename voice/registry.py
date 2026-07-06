import threading
from pathlib import Path
from typing import Any

from voice.models import Track
from voice.player import GuildPlayer
import voice.settings as settings


_players: dict[str, GuildPlayer] = {}
_registry_lock = threading.RLock()


def _remove_player(guild_id: str, player: GuildPlayer) -> None:
    with _registry_lock:
        if _players.get(guild_id) is player:
            _players.pop(guild_id, None)


def _get_or_create_player(
    guild_id: str,
    voice_channel_id: str | None = None,
    token: str | None = None,
) -> GuildPlayer | None:
    guild_id = str(guild_id)
    voice_channel_id = str(voice_channel_id) if voice_channel_id is not None else None

    with _registry_lock:
        existing = _players.get(guild_id)
        if existing and existing.is_alive():
            existing.update_connection(voice_channel_id=voice_channel_id, token=token)
            return existing

        if existing and not existing.is_alive():
            _players.pop(guild_id, None)

        if voice_channel_id is None or token is None:
            return None

        player = GuildPlayer(
            guild_id=guild_id,
            voice_channel_id=voice_channel_id,
            token=token,
            volume=settings.default_volume,
            idle_timeout=settings.idle_timeout_seconds,
            on_stopped=lambda stopped: _remove_player(guild_id, stopped),
        )
        _players[guild_id] = player
        return player


def get_active_files() -> list[str]:
    with _registry_lock:
        players = list(_players.values())

    files: list[str] = []
    for player in players:
        if not player.is_alive():
            continue
        for value in player.active_files():
            path = Path(value)
            if path.exists():
                files.append(str(path.resolve()))
    return files


class Player:
    def __init__(self, guild_id, voice_channel_id=None, token=None):
        self.guild_id = str(guild_id)
        self.handler = _get_or_create_player(self.guild_id, voice_channel_id, token)

    def _require_handler(self) -> GuildPlayer:
        if self.handler is None:
            raise ValueError("该服务器没有正在播放的歌曲")
        return self.handler

    def join(self) -> None:
        self._require_handler().ensure_started()

    def add_music(self, music: str, extra_data: dict[str, Any] | None = None) -> int:
        handler = self._require_handler()
        track = Track.from_music(music, extra_data)
        position = handler.add_track(track)
        handler.ensure_started()
        return position

    def stop(self) -> None:
        self._require_handler().stop()

    def skip(self, skip_amount: int = 1) -> None:
        self._require_handler().skip(skip_amount)

    def pause(self) -> None:
        self._require_handler().pause()

    def resume(self) -> None:
        self._require_handler().resume()

    def clear(self) -> int:
        return self._require_handler().clear()

    def remove(self, index: int) -> dict[str, Any]:
        return self._require_handler().remove(index).to_public()

    def set_volume(self, volume: float) -> float:
        return self._require_handler().set_volume(volume)

    def list(self, json: bool = True):
        snapshot = self._require_handler().snapshot()
        if json:
            return snapshot["tracks"]
        return snapshot

    def state(self) -> dict[str, Any]:
        return self._require_handler().snapshot()

    def seek(self, music_seconds: int) -> None:
        self._require_handler().seek(music_seconds)
