import asyncio
import subprocess

import voice
from bot.commands import register_commands
from config import Settings, get_settings
from khl import Bot


def require_command(command: str, version_arg: str, label: str) -> None:
    try:
        subprocess.run(
            [command, version_arg],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=10,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"{label} not found: {command}") from exc
    except PermissionError as exc:
        raise RuntimeError(f"{label} is not executable: {command}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{label} check timed out: {command}") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"{label} check failed: {command}") from exc


def check_runtime_dependencies(settings: Settings) -> None:
    require_command(settings.ffmpeg_bin, "-version", "ffmpeg")
    require_command("yutto", "--version", "yutto")


def configure_voice(settings: Settings) -> None:
    voice.set_ffmpeg(settings.ffmpeg_bin)
    voice.set_default_volume(settings.default_volume)
    voice.set_idle_timeout(settings.idle_timeout_seconds)
    voice.set_request_timeout(settings.request_timeout_seconds)
    voice.configure_logging()


def create_bot(settings: Settings) -> Bot:
    bot = Bot(token=settings.kook_token)
    register_commands(bot, settings)
    return bot


async def main():
    settings = get_settings()
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    check_runtime_dependencies(settings)
    configure_voice(settings)
    bot = create_bot(settings)
    await asyncio.gather(bot.start(), voice.start())


if __name__ == "__main__":
    asyncio.run(main())
