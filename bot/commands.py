import asyncio
import subprocess
import time
from pathlib import Path

import voice
from bot.player_card import PlayerPanelManager, parse_player_action, snapshot_player_state
from config import Settings
from khl import Bot, Event, EventTypes, Message, api
from sources.bilibili import (
    BilibiliSearchResult,
    download_bilibili_audio_info,
    looks_like_url,
    search_first_bilibili_video,
)
from storage.cache import cleanup_cache, read_index, write_index
from utils import get_display_name

AUTO_REFRESH_STATUSES = {"start", "playing", "skip"}


def probe_audio_duration_seconds(path: str, ffmpeg_bin: str) -> int | None:
    ffprobe_bin = resolve_ffprobe_bin(ffmpeg_bin)
    try:
        result = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (FileNotFoundError, PermissionError, subprocess.SubprocessError, ValueError):
        return None

    try:
        duration = int(round(float(result.stdout.strip())))
    except ValueError:
        return None
    return max(0, duration)


def resolve_ffprobe_bin(ffmpeg_bin: str) -> str:
    path = Path(ffmpeg_bin)
    name = path.name.lower()
    if name.startswith("ffmpeg"):
        suffix = ".exe" if name.endswith(".exe") else ""
        return str(path.with_name(f"ffprobe{suffix}"))
    return "ffprobe"


class CommandHandlers:
    def __init__(self, bot: Bot, settings: Settings):
        self.bot = bot
        self.settings = settings
        self.panels = PlayerPanelManager()
        self._panel_refresh_tasks: dict[str, asyncio.Task] = {}

    def build_extra(
        self,
        msg: Message,
        title: str,
        source_url: str | None = None,
        duration: int | None = None,
        cover_url: str | None = None,
    ) -> dict:
        extra = {
            "title": title,
            "音乐名字": title,
            "requester_id": msg.author_id,
            "点歌人": msg.author_id,
            "text_channel_id": msg.ctx.channel.id,
            "文字频道": msg.ctx.channel.id,
            "source_url": source_url,
        }
        if duration is not None:
            extra["duration"] = duration
            extra["总时长"] = duration
        if cover_url:
            extra["cover_url"] = cover_url
            extra["封面"] = cover_url
        return extra

    async def upload_cover_asset(self, cover_file: str | None) -> str | None:
        if not cover_file:
            return None

        path = Path(cover_file)
        if not path.exists() or not path.is_file():
            return None

        try:
            with path.open("rb") as file:
                result = await self.bot.client.gate.exec_req(api.Asset.create(file=file))
        except Exception:
            return None

        if isinstance(result, dict):
            url = result.get("url")
            return str(url) if url else None
        return None

    async def ensure_cover_asset(self, audio) -> str | None:
        if audio.cover_url:
            return audio.cover_url

        cover_url = await self.upload_cover_asset(audio.cover_file)
        if not cover_url:
            return None

        cache_dir = self.settings.cache_dir / audio.cache_key
        index = read_index(cache_dir)
        index.update(
            {
                "file": audio.file,
                "title": audio.title,
                "source_url": audio.source_url,
                "cache_key": audio.cache_key,
                "cover_file": audio.cover_file,
                "cover_url": cover_url,
                "updated_at": int(time.time()),
            }
        )
        write_index(cache_dir, index)
        return cover_url

    async def find_user(self, guild_id, user_id):
        voice_channel = await self.bot.client.gate.request(
            "GET",
            "channel-user/get-joined-channel",
            params={"guild_id": guild_id, "user_id": user_id},
        )
        items = voice_channel.get("items") or []
        if not items:
            return None
        return items[0]["id"]

    async def require_voice_channel(self, msg: Message):
        voice_channel_id = await self.find_user(msg.ctx.guild.id, msg.author_id)
        if voice_channel_id is None:
            await msg.ctx.channel.send("请先加入语音频道")
            return None
        return voice_channel_id

    async def send_error(self, msg: Message, prefix: str, exc: Exception) -> None:
        await msg.ctx.channel.send(f"{prefix}: {exc}")

    async def send_temp(self, channel_id: str, user_id: str | None, text: str) -> None:
        if not user_id:
            return
        channel = await self.bot.client.fetch_public_channel(channel_id)
        await channel.send(text, temp_target_id=user_id)

    async def show_player_panel(
        self,
        guild_id: str,
        channel_id: str,
        state: dict | None = None,
        quiet: bool = True,
        replace: bool = False,
    ) -> None:
        try:
            state = state or snapshot_player_state(str(guild_id))
            await self.panels.show(
                self.bot,
                str(guild_id),
                str(channel_id),
                state,
                replace=replace,
            )
            self.schedule_panel_auto_refresh(str(guild_id), state)
        except Exception:
            if not quiet:
                raise

    async def refresh_player_panel(
        self,
        guild_id: str,
        channel_id: str | None = None,
        create: bool = True,
    ) -> None:
        try:
            guild_id = str(guild_id)
            state = snapshot_player_state(guild_id)
            if channel_id is not None and create:
                await self.panels.show(
                    self.bot,
                    guild_id,
                    str(channel_id),
                    state,
                )
            else:
                await self.panels.refresh(self.bot, guild_id)
            self.schedule_panel_auto_refresh(guild_id, state)
        except Exception:
            pass

    def schedule_panel_auto_refresh(self, guild_id: str, state: dict | None = None) -> None:
        if self.settings.player_card_refresh_seconds <= 0:
            return

        if not should_auto_refresh_panel(state or snapshot_player_state(guild_id)):
            return

        existing = self._panel_refresh_tasks.get(str(guild_id))
        if existing and not existing.done():
            return

        self._panel_refresh_tasks[str(guild_id)] = asyncio.create_task(
            self.auto_refresh_player_panel(str(guild_id))
        )

    async def auto_refresh_player_panel(self, guild_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(max(1, self.settings.player_card_refresh_seconds))
                if self.panels.get_by_guild(guild_id) is None:
                    break

                state = snapshot_player_state(guild_id)
                try:
                    await self.panels.refresh(self.bot, guild_id)
                except Exception:
                    break
                if not should_auto_refresh_panel(state):
                    break
        finally:
            current = self._panel_refresh_tasks.get(guild_id)
            if current is asyncio.current_task():
                self._panel_refresh_tasks.pop(guild_id, None)

    async def resolve_bilibili_target(
        self,
        msg: Message,
        target: str,
    ) -> tuple[str, BilibiliSearchResult | None] | None:
        target = (target or "").strip()
        if not target:
            await msg.ctx.channel.send("请输入 B 站链接或搜索关键词")
            return None

        if looks_like_url(target):
            return target, None

        await msg.ctx.channel.send(f"正在搜索 B 站：{target}")
        try:
            result = await asyncio.to_thread(search_first_bilibili_video, target)
        except Exception as exc:
            await self.send_error(msg, "搜索失败", exc)
            return None

        detail = f" - {result.author}" if result.author else ""
        await msg.ctx.channel.send(f"已找到：{result.title}{detail}")
        return result.url, result

    async def enqueue_bilibili(self, msg: Message, target: str) -> None:
        voice_channel_id = await self.require_voice_channel(msg)
        if voice_channel_id is None:
            return

        resolved = await self.resolve_bilibili_target(msg, target)
        if resolved is None:
            return

        music_url, _search_result = resolved
        await msg.ctx.channel.send("正在解析 B 站音频...")
        try:
            audio = await asyncio.to_thread(
                download_bilibili_audio_info,
                music_url,
                self.settings.cache_dir,
            )
        except Exception as exc:
            await self.send_error(msg, "下载失败", exc)
            return

        duration = await asyncio.to_thread(
            probe_audio_duration_seconds,
            str(Path(audio.file).resolve()),
            self.settings.ffmpeg_bin,
        )
        cover_url = await self.ensure_cover_asset(audio)

        player = voice.Player(msg.ctx.guild.id, voice_channel_id, self.settings.kook_token)
        try:
            position = player.add_music(
                str(Path(audio.file).resolve()),
                self.build_extra(msg, audio.title, audio.source_url, duration, cover_url),
            )
        except Exception as exc:
            await self.send_error(msg, "添加失败", exc)
            return

        if self.settings.cache_max_mb > 0:
            await asyncio.to_thread(
                cleanup_cache,
                self.settings.cache_dir,
                self.settings.cache_max_mb * 1024 * 1024,
                voice.get_active_files(),
            )

        cache_hint = "缓存命中" if audio.from_cache else "下载完成"
        await msg.ctx.channel.send(f"{cache_hint}，已加入队列 #{position}: {audio.title}")
        try:
            await self.show_player_panel(
                msg.ctx.guild.id,
                msg.ctx.channel.id,
                snapshot_player_state(msg.ctx.guild.id),
                quiet=False,
                replace=True,
            )
        except Exception as exc:
            await self.send_error(msg, "播放器面板发送失败", exc)

    async def join_vc(self, msg: Message):
        voice_channel_id = await self.require_voice_channel(msg)
        if voice_channel_id is None:
            return

        try:
            player = voice.Player(msg.ctx.guild.id, voice_channel_id, self.settings.kook_token)
            player.join()
            voice_channel = await self.bot.client.fetch_public_channel(voice_channel_id)
        except Exception as exc:
            await self.send_error(msg, "加入失败", exc)
            return

        await msg.ctx.channel.send(f"已加入语音频道 #{voice_channel.name}")

    async def handle_skip(self, msg: Message, amount: int = 1):
        try:
            normalized = max(1, int(amount))
            voice.Player(msg.ctx.guild.id).skip(normalized)
        except Exception as exc:
            await self.send_error(msg, "跳过失败", exc)
            return
        await msg.ctx.channel.send(f"已跳过 {normalized} 首")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_stop(self, msg: Message):
        try:
            voice.Player(msg.ctx.guild.id).stop()
        except Exception as exc:
            await self.send_error(msg, "停止失败", exc)
            return
        await msg.ctx.channel.send("播放已停止")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_pause(self, msg: Message):
        try:
            voice.Player(msg.ctx.guild.id).pause()
        except Exception as exc:
            await self.send_error(msg, "暂停失败", exc)
            return
        await msg.ctx.channel.send("已暂停")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_resume(self, msg: Message):
        try:
            voice.Player(msg.ctx.guild.id).resume()
        except Exception as exc:
            await self.send_error(msg, "继续失败", exc)
            return
        await msg.ctx.channel.send("继续播放")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_list(self, msg: Message):
        try:
            await self.show_player_panel(msg.ctx.guild.id, msg.ctx.channel.id, quiet=False)
        except Exception as exc:
            await self.send_error(msg, "播放器面板发送失败", exc)

    async def handle_seek(self, msg: Message, seconds: int):
        try:
            normalized = max(0, int(seconds))
            voice.Player(msg.ctx.guild.id).seek(normalized)
        except Exception as exc:
            await self.send_error(msg, "跳转失败", exc)
            return
        await msg.ctx.channel.send(f"已跳转到 {normalized} 秒")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_volume(self, msg: Message, volume: int):
        try:
            normalized = max(0, min(int(volume), 200)) / 100
            applied = voice.Player(msg.ctx.guild.id).set_volume(normalized)
        except Exception as exc:
            await self.send_error(msg, "设置音量失败", exc)
            return
        await msg.ctx.channel.send(f"音量已设置为 {int(applied * 100)}%")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_remove(self, msg: Message, index: int):
        try:
            removed = voice.Player(msg.ctx.guild.id).remove(index)
        except Exception as exc:
            await self.send_error(msg, "移除失败", exc)
            return
        await msg.ctx.channel.send(f"已移除: {removed['title']}")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def handle_clear(self, msg: Message):
        try:
            count = voice.Player(msg.ctx.guild.id).clear()
        except Exception as exc:
            await self.send_error(msg, "清空失败", exc)
            return
        await msg.ctx.channel.send(f"已清空 {count} 首待播歌曲")
        await self.refresh_player_panel(msg.ctx.guild.id, msg.ctx.channel.id)

    async def on_music_start(self, play_info: voice.PlayInfo):
        text_channel_id = play_info.text_channel_id or play_info.extra_data.get("文字频道")
        if not text_channel_id:
            return

        title = play_info.title or get_display_name(play_info.file)
        try:
            await self.show_player_panel(
                play_info.guild_id,
                text_channel_id,
                snapshot_player_state(play_info.guild_id),
                quiet=False,
            )
        except Exception:
            text_channel = await self.bot.client.fetch_public_channel(text_channel_id)
            await text_channel.send(f"正在播放: {title}")

    async def on_player_idle(self, guild_id: str):
        await self.refresh_player_panel(guild_id)

    async def handle_player_button(self, event: Event):
        body = event.body or {}
        action = parse_player_action(body.get("value"))
        if action is None:
            return

        channel_id = body.get("target_id") or event.target_id
        ref = self.panels.get_by_message(body.get("msg_id")) or self.panels.get_by_channel(channel_id)
        if ref is None:
            return

        if channel_id and str(channel_id) != ref.channel_id:
            return

        try:
            player = voice.Player(ref.guild_id)
            if action == "pause":
                player.pause()
            elif action == "resume":
                player.resume()
            elif action == "skip":
                player.skip(1)
            elif action == "stop":
                player.stop()
            else:
                return
        except Exception as exc:
            try:
                await self.send_temp(ref.channel_id, body.get("user_id"), f"操作失败: {exc}")
            except Exception:
                pass
            await self.refresh_player_panel(ref.guild_id)
            return

        await self.refresh_player_panel(ref.guild_id)


def should_auto_refresh_panel(state: dict) -> bool:
    if not state.get("now_playing"):
        return False
    return str(state.get("status") or "") in AUTO_REFRESH_STATUSES


def register_commands(bot: Bot, settings: Settings) -> CommandHandlers:
    handlers = CommandHandlers(bot, settings)

    @bot.command(name="join")
    async def join_vc(msg: Message):
        await handlers.join_vc(msg)

    @bot.command(name="play")
    async def play(msg: Message, *target: str):
        await handlers.enqueue_bilibili(msg, " ".join(target))

    @bot.command(name="点歌")
    async def song(msg: Message, *target: str):
        await handlers.enqueue_bilibili(msg, " ".join(target))

    @bot.command(name="跳过")
    async def skip_cn(msg: Message, amount: int = 1):
        await handlers.handle_skip(msg, amount)

    @bot.command(name="skip")
    async def skip_en(msg: Message, amount: int = 1):
        await handlers.handle_skip(msg, amount)

    @bot.command(name="stop")
    async def stop_en(msg: Message):
        await handlers.handle_stop(msg)

    @bot.command(name="停止")
    async def stop_cn(msg: Message):
        await handlers.handle_stop(msg)

    @bot.command(name="暂停")
    async def pause_cn(msg: Message):
        await handlers.handle_pause(msg)

    @bot.command(name="pause")
    async def pause_en(msg: Message):
        await handlers.handle_pause(msg)

    @bot.command(name="继续")
    async def resume_cn(msg: Message):
        await handlers.handle_resume(msg)

    @bot.command(name="resume")
    async def resume_en(msg: Message):
        await handlers.handle_resume(msg)

    @bot.command(name="list")
    async def list_en(msg: Message):
        await handlers.handle_list(msg)

    @bot.command(name="列表")
    async def list_cn(msg: Message):
        await handlers.handle_list(msg)

    @bot.command(name="队列")
    async def queue_cn(msg: Message):
        await handlers.handle_list(msg)

    @bot.command(name="跳转")
    async def seek_cn(msg: Message, seconds: int):
        await handlers.handle_seek(msg, seconds)

    @bot.command(name="seek")
    async def seek_en(msg: Message, seconds: int):
        await handlers.handle_seek(msg, seconds)

    @bot.command(name="音量")
    async def volume_cn(msg: Message, volume: int):
        await handlers.handle_volume(msg, volume)

    @bot.command(name="volume")
    async def volume_en(msg: Message, volume: int):
        await handlers.handle_volume(msg, volume)

    @bot.command(name="移除")
    async def remove_cn(msg: Message, index: int):
        await handlers.handle_remove(msg, index)

    @bot.command(name="remove")
    async def remove_en(msg: Message, index: int):
        await handlers.handle_remove(msg, index)

    @bot.command(name="清空")
    async def clear_cn(msg: Message):
        await handlers.handle_clear(msg)

    @bot.command(name="clear")
    async def clear_en(msg: Message):
        await handlers.handle_clear(msg)

    @bot.on_event(EventTypes.MESSAGE_BTN_CLICK)
    async def on_player_button(_: Bot, event: Event):
        await handlers.handle_player_button(event)

    @voice.on_event(voice.Status.START)
    async def on_music_start(play_info: voice.PlayInfo):
        await handlers.on_music_start(play_info)

    @voice.on_event(voice.Status.WAIT)
    async def on_player_idle(guild_id: str):
        await handlers.on_player_idle(guild_id)

    return handlers
