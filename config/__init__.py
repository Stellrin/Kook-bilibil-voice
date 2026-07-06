import os
from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def load_env(path: Path | None = None) -> None:
    env_path = path or ROOT_DIR / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue

        os.environ[key] = _strip_quotes(value)


def _get_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc


def _get_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number") from exc


@dataclass(frozen=True)
class Settings:
    kook_token: str
    ffmpeg_bin: str
    cache_dir: Path
    cache_max_mb: int
    idle_timeout_seconds: int
    default_volume: float
    request_timeout_seconds: int
    player_card_refresh_seconds: int


def get_settings() -> Settings:
    load_env()

    token = os.environ.get("KOOK_TOKEN") or os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("KOOK_TOKEN is required. Copy .env.example to .env and fill it in.")

    cache_dir = Path(os.environ.get("BILIKOOK_CACHE_DIR", ROOT_DIR / "cache")).expanduser()
    if not cache_dir.is_absolute():
        cache_dir = (ROOT_DIR / cache_dir).resolve()

    return Settings(
        kook_token=token,
        ffmpeg_bin=os.environ.get("FFMPEG_BIN", "ffmpeg"),
        cache_dir=cache_dir,
        cache_max_mb=_get_int("BILIKOOK_CACHE_MAX_MB", 2048),
        idle_timeout_seconds=_get_int("BILIKOOK_IDLE_TIMEOUT_SECONDS", 300),
        default_volume=_get_float("BILIKOOK_DEFAULT_VOLUME", 0.4),
        request_timeout_seconds=_get_int("BILIKOOK_REQUEST_TIMEOUT_SECONDS", 15),
        player_card_refresh_seconds=_get_int("BILIKOOK_PLAYER_CARD_REFRESH_SECONDS", 10),
    )
