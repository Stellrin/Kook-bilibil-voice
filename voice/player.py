import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable

from voice.events import emit_event
from voice.models import PlayInfo, Status, Track
from voice.requestor import VoiceRequestor
import voice.settings as settings


AUDIO_RATE = 48000
AUDIO_CHANNELS = 2
SAMPLE_BYTES = 2
BYTES_PER_SECOND = AUDIO_RATE * AUDIO_CHANNELS * SAMPLE_BYTES
CHUNK_SECONDS = 0.1
CHUNK_BYTES = int(BYTES_PER_SECOND * CHUNK_SECONDS)


class GuildPlayer(threading.Thread):
    def __init__(
        self,
        guild_id: str,
        voice_channel_id: str,
        token: str,
        volume: float,
        idle_timeout: int,
        on_stopped: Callable[["GuildPlayer"], None] | None = None,
    ):
        super().__init__(daemon=True)
        self.guild_id = guild_id
        self.voice_channel_id = voice_channel_id
        self.token = token
        self.volume = volume
        self.idle_timeout = idle_timeout
        self.requestor = VoiceRequestor(token, timeout=settings.request_timeout_seconds)
        self.on_stopped = on_stopped

        self.lock = threading.RLock()
        self.queue: deque[Track] = deque()
        self.now_playing: Track | None = None
        self.status = Status.EMPTY
        self.channel_id: str | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.encoder: asyncio.subprocess.Process | None = None

        self.stop_requested = False
        self.skip_requested = False
        self.pause_requested = False
        self.seek_seconds: int | None = None
        self.started_once = threading.Event()
        self.ready_once = threading.Event()
        self.startup_error: BaseException | None = None
        self.runtime_error: BaseException | None = None

    def update_connection(self, voice_channel_id: str | None, token: str | None) -> None:
        with self.lock:
            if token is not None and token != self.token:
                raise ValueError("播放歌曲过程中无法更换 token")
            if voice_channel_id is not None and voice_channel_id != self.voice_channel_id:
                raise ValueError("播放歌曲过程中无法更换语音频道")

    def ensure_started(self) -> None:
        if not self.is_alive():
            try:
                self.start()
            except RuntimeError as exc:
                raise RuntimeError("播放器线程无法启动") from exc

        if not self.started_once.wait(timeout=5):
            raise TimeoutError("播放器线程启动超时")

        startup_timeout = max(5, settings.request_timeout_seconds * 2 + 5)
        if not self.ready_once.wait(timeout=startup_timeout):
            raise TimeoutError("播放器加入语音频道超时")

        if self.startup_error is not None:
            raise RuntimeError(f"播放器启动失败: {self.startup_error}") from self.startup_error

    def add_track(self, track: Track) -> int:
        with self.lock:
            self.queue.append(track)
            if self.status in {Status.EMPTY, Status.WAIT}:
                self.status = Status.WAIT
            return len(self.queue)

    def stop(self) -> None:
        with self.lock:
            self.stop_requested = True
            self.queue.clear()
            self.status = Status.STOP

    def skip(self, skip_amount: int = 1) -> None:
        skip_amount = max(1, int(skip_amount))
        with self.lock:
            for _ in range(skip_amount - 1):
                if self.queue:
                    self.queue.popleft()
            self.skip_requested = True
            self.status = Status.SKIP

    def pause(self) -> None:
        with self.lock:
            if self.now_playing:
                self.pause_requested = True
                self.status = Status.PAUSED

    def resume(self) -> None:
        with self.lock:
            self.pause_requested = False
            if self.now_playing:
                self.status = Status.PLAYING

    def seek(self, seconds: int) -> None:
        seconds = max(0, int(seconds))
        with self.lock:
            if self.now_playing:
                self.seek_seconds = seconds
            elif self.queue:
                self.queue[0].ss = seconds
            else:
                raise ValueError("该服务器没有正在播放的歌曲")

    def set_volume(self, volume: float) -> float:
        with self.lock:
            self.volume = max(0.0, min(float(volume), 2.0))
            return self.volume

    def clear(self) -> int:
        with self.lock:
            count = len(self.queue)
            self.queue.clear()
            return count

    def remove(self, index: int) -> Track:
        index = int(index)
        if index < 1:
            raise ValueError("序号必须从 1 开始")

        with self.lock:
            if index > len(self.queue):
                raise ValueError("队列中没有这个序号")
            track = self.queue[index - 1]
            del self.queue[index - 1]
            return track

    def snapshot(self) -> dict:
        with self.lock:
            tracks = []
            if self.now_playing:
                tracks.append(self.now_playing.to_public())
            tracks.extend(track.to_public() for track in self.queue)
            return {
                "guild_id": self.guild_id,
                "voice_channel_id": self.voice_channel_id,
                "status": self.status.name.lower(),
                "volume": self.volume,
                "tracks": tracks,
                "queue_size": len(self.queue),
                "now_playing": self.now_playing.to_public() if self.now_playing else None,
            }

    def active_files(self) -> list[str]:
        with self.lock:
            tracks = []
            if self.now_playing:
                tracks.append(self.now_playing)
            tracks.extend(self.queue)
            return [track.file for track in tracks]

    def run(self) -> None:
        if settings.log_enabled:
            settings.logger.info("starting player for guild %s", self.guild_id)

        loop = asyncio.new_event_loop()
        self.loop = loop
        asyncio.set_event_loop(loop)
        self.started_once.set()

        try:
            loop.run_until_complete(self.main())
        finally:
            if not self.ready_once.is_set():
                self.ready_once.set()
            loop.close()
            if self.on_stopped:
                self.on_stopped(self)
            if settings.log_enabled:
                settings.logger.info("player stopped for guild %s", self.guild_id)

    async def main(self) -> None:
        keepalive_task: asyncio.Task | None = None
        try:
            await self._join_voice()
        except Exception as exc:
            self.startup_error = exc
            with self.lock:
                self.status = Status.EMPTY
                self.now_playing = None
            if settings.log_enabled:
                settings.logger.exception("voice player failed to start for guild %s", self.guild_id)
            self.ready_once.set()
            await self.requestor.close()
            return

        self.ready_once.set()

        try:
            keepalive_task = asyncio.create_task(self._keepalive())
            await self._run_queue()
        except Exception as exc:
            self.runtime_error = exc
            if settings.log_enabled:
                settings.logger.exception("voice player crashed for guild %s", self.guild_id)
        finally:
            if keepalive_task:
                keepalive_task.cancel()
                try:
                    await keepalive_task
                except asyncio.CancelledError:
                    pass
            await self._close_encoder()
            await self._leave_voice()
            await self.requestor.close()
            with self.lock:
                self.status = Status.EMPTY
                self.now_playing = None

    async def _join_voice(self) -> None:
        try:
            await self.requestor.leave(self.voice_channel_id)
        except Exception:
            pass

        res = await self.requestor.join(self.voice_channel_id)
        self.channel_id = self.voice_channel_id

        rtp_url = f"rtp://{res['ip']}:{res['port']}?rtcpport={res['rtcp_port']}"
        bitrate = int(res.get("bitrate", 128000) / 1000)
        if bitrate > 100:
            bitrate = int(bitrate * 0.9)
        bitrate = max(32, bitrate)

        command = [
            settings.ffmpeg_bin,
            "-re",
            "-loglevel",
            "warning",
            "-nostats",
            "-f",
            "s16le",
            "-ar",
            str(AUDIO_RATE),
            "-ac",
            str(AUDIO_CHANNELS),
            "-i",
            "-",
            "-map",
            "0:a:0",
            "-acodec",
            "libopus",
            "-ab",
            f"{bitrate}k",
            "-ac",
            str(AUDIO_CHANNELS),
            "-ar",
            str(AUDIO_RATE),
            "-f",
            "tee",
            f"[select=a:f=rtp:ssrc=1111:payload_type=111]{rtp_url}",
        ]

        if settings.log_enabled:
            settings.logger.info("starting ffmpeg encoder for guild %s", self.guild_id)

        self.encoder = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        with self.lock:
            self.status = Status.WAIT

    async def _leave_voice(self) -> None:
        if not self.channel_id:
            return
        try:
            await self.requestor.leave(self.channel_id)
        except Exception:
            pass

    async def _run_queue(self) -> None:
        idle_since = time.monotonic()

        while True:
            with self.lock:
                if self.stop_requested:
                    break
                track = self.queue.popleft() if self.queue else None
                if track:
                    self.now_playing = track
                    self.status = Status.START
                    self.skip_requested = False
                    self.seek_seconds = None
                else:
                    self.now_playing = None
                    self.status = Status.WAIT

            if track is None:
                if self.idle_timeout and time.monotonic() - idle_since >= self.idle_timeout:
                    break
                await asyncio.sleep(0.5)
                continue

            idle_since = time.monotonic()
            emit_event(Status.START, PlayInfo(self.guild_id, self.voice_channel_id, track, self.token))
            with self.lock:
                if not self.stop_requested:
                    self.status = Status.PLAYING

            result = await self._play_track(track)
            should_emit_idle = False
            with self.lock:
                self.now_playing = None
                if result == "seek":
                    self.queue.appendleft(track)
                if result == "stop":
                    self.stop_requested = True
                if result != "seek" and not self.stop_requested and not self.queue:
                    self.status = Status.WAIT
                    should_emit_idle = True

            if should_emit_idle:
                emit_event(Status.WAIT, self.guild_id)

            if result == "stop":
                break

    async def _play_track(self, track: Track) -> str:
        decoder = await self._start_decoder(track)
        try:
            while True:
                with self.lock:
                    if self.stop_requested:
                        return "stop"
                    if self.seek_seconds is not None:
                        track.ss = float(self.seek_seconds)
                        self.seek_seconds = None
                        return "seek"
                    if self.skip_requested:
                        self.skip_requested = False
                        return "skip"
                    paused = self.pause_requested

                if paused:
                    await asyncio.sleep(0.2)
                    continue

                if decoder.stdout is None:
                    return "ended"
                chunk = await decoder.stdout.read(CHUNK_BYTES)
                if not chunk:
                    return "ended"

                encoder = self.encoder
                if encoder is None or encoder.stdin is None:
                    return "stop"

                try:
                    encoder.stdin.write(chunk)
                    await encoder.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    return "stop"

                with self.lock:
                    track.ss += len(chunk) / BYTES_PER_SECOND
        finally:
            await self._terminate_process(decoder)

    async def _start_decoder(self, track: Track) -> asyncio.subprocess.Process:
        with self.lock:
            volume = self.volume

        command = [
            settings.ffmpeg_bin,
            "-nostats",
            "-loglevel",
            "warning",
        ]

        if track.ss > 0:
            command.extend(["-ss", str(int(track.ss))])

        extra = track.extra or {}
        if extra.get("header"):
            command.extend(["-headers", str(extra["header"])])
        if extra.get("cookies"):
            command.extend(["-cookies", str(extra["cookies"])])
        if extra.get("user_agent"):
            command.extend(["-user_agent", str(extra["user_agent"])])
        if extra.get("referer"):
            command.extend(["-referer", str(extra["referer"])])

        command.extend(
            [
                "-i",
                track.file,
                "-filter:a",
                f"volume={volume}",
                "-f",
                "s16le",
                "-acodec",
                "pcm_s16le",
                "-ac",
                str(AUDIO_CHANNELS),
                "-ar",
                str(AUDIO_RATE),
                "-",
            ]
        )

        if settings.log_enabled:
            settings.logger.info("decoding %s for guild %s", track.file, self.guild_id)

        return await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def _close_encoder(self) -> None:
        encoder = self.encoder
        self.encoder = None
        if encoder is None:
            return

        if encoder.stdin:
            try:
                encoder.stdin.close()
            except Exception:
                pass
        await self._terminate_process(encoder)

    async def _terminate_process(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        try:
            process.terminate()
            await asyncio.wait_for(process.wait(), timeout=3)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
        except ProcessLookupError:
            pass

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(45)
            if not self.channel_id:
                continue
            try:
                await self.requestor.keep_alive(self.channel_id)
            except Exception:
                if settings.log_enabled:
                    settings.logger.exception("keepalive failed for channel %s", self.channel_id)
