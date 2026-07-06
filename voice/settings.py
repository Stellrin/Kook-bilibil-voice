import logging
import os


logger = logging.getLogger("voice")
log_enabled = False

ffmpeg_bin = os.environ.get("FFMPEG_BIN", "ffmpeg")
default_volume = 0.4
idle_timeout_seconds = 300
request_timeout_seconds = 15


def configure_logging(enabled: bool = True) -> None:
    global log_enabled
    log_enabled = enabled
    if enabled:
        logging.disable(logging.NOTSET)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    else:
        logging.disable(logging.CRITICAL)


def set_ffmpeg(path: str) -> None:
    global ffmpeg_bin
    ffmpeg_bin = path


def set_default_volume(volume: float) -> None:
    global default_volume
    default_volume = max(0.0, min(float(volume), 2.0))


def set_idle_timeout(seconds: int) -> None:
    global idle_timeout_seconds
    idle_timeout_seconds = max(0, int(seconds))


def set_request_timeout(seconds: int) -> None:
    global request_timeout_seconds
    request_timeout_seconds = max(1, int(seconds))
