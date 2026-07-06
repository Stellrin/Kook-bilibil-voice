import shutil
from pathlib import Path
from urllib.parse import urlparse

from sources.bilibili import (
    BilibiliAudio,
    BilibiliSearchResult,
    download_bilibili_audio,
    download_bilibili_audio_info,
    extract_kmd_url,
    looks_like_url,
    resolve_bilibili_cache_key,
    search_bilibili_videos,
    search_first_bilibili_video,
    trim_bilibili_url,
)
from storage.cache import cleanup_cache


def get_display_name(path_or_url: str) -> str:
    if not path_or_url:
        return ""

    value = path_or_url.strip()
    path = Path(value)
    if path.exists():
        return path.name

    parsed = urlparse(value)
    if parsed.scheme and parsed.path:
        return Path(parsed.path).name or parsed.netloc

    return Path(value).name


def ensure_executable(name: str) -> str | None:
    return shutil.which(name)


__all__ = [
    "BilibiliAudio",
    "BilibiliSearchResult",
    "cleanup_cache",
    "download_bilibili_audio",
    "download_bilibili_audio_info",
    "ensure_executable",
    "extract_kmd_url",
    "get_display_name",
    "looks_like_url",
    "resolve_bilibili_cache_key",
    "search_bilibili_videos",
    "search_first_bilibili_video",
    "trim_bilibili_url",
]
