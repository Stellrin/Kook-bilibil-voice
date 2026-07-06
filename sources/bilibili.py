import hashlib
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

from storage.cache import find_audio_files, read_index, write_index


@dataclass(frozen=True)
class BilibiliAudio:
    file: str
    title: str
    source_url: str
    cache_key: str
    cover_file: str | None = None
    cover_url: str | None = None
    from_cache: bool = False


def extract_kmd_url(text: str) -> str:
    if not text:
        return text

    match = re.search(r"\[[^\]]*]\((https?://[^)]+)\)", text)
    if match:
        return match.group(1)

    match = re.search(r"(https?://\S+)", text)
    if match:
        return match.group(1).rstrip(")>]")

    return text


def trim_bilibili_url(url: str) -> str:
    """
    Normalize a Bilibili URL for cache lookup and yutto.
    """
    if not url:
        return url

    url = extract_kmd_url(url).strip()
    parsed = urlparse(url)
    if not parsed.scheme:
        url = "https://" + url
        parsed = urlparse(url)

    return f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"


def resolve_bilibili_cache_key(url: str) -> str:
    trimmed = trim_bilibili_url(url)
    parsed = urlparse(trimmed)
    segments = [segment for segment in parsed.path.strip("/").split("/") if segment]

    for segment in reversed(segments):
        if re.match(r"^(BV[a-zA-Z0-9]+|av\d+|ep\d+|ss\d+|md\d+)$", segment):
            return segment

    if segments:
        return _safe_folder_name(segments[-1])

    digest = hashlib.sha1(trimmed.encode("utf-8")).hexdigest()[:12]
    return f"bili-{digest}"


def _safe_folder_name(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9._-]+", "_", value).strip("._-")
    return value or "unknown"


def _title_from_file(path: Path) -> str:
    title = path.stem.strip()
    return title or path.name


def find_cover_files(cache_dir: Path, since: float | None = None) -> list[Path]:
    if not cache_dir.exists():
        return []

    files: list[Path] = []
    for path in cache_dir.rglob("*-poster.jpg"):
        if not path.is_file():
            continue
        if since is None or path.stat().st_mtime >= since - 1:
            files.append(path)

    return sorted(files, key=lambda item: item.stat().st_mtime, reverse=True)


def _cover_file_from_index(index: dict, cache_dir: Path) -> str | None:
    cover_file = index.get("cover_file")
    if cover_file:
        path = Path(cover_file)
        if path.exists():
            return str(path)

    covers = find_cover_files(cache_dir)
    return str(covers[0]) if covers else None


def download_bilibili_audio_info(
    url: str,
    cache_root: str | os.PathLike[str] = "cache",
    timeout: int = 900,
) -> BilibiliAudio:
    """
    Download a Bilibili audio track with yutto and return file metadata.
    Existing cache entries are reused when the target file still exists.
    """
    trimmed = trim_bilibili_url(url)
    if not trimmed:
        raise ValueError("empty url")

    cache_root = Path(cache_root).expanduser().resolve()
    cache_key = resolve_bilibili_cache_key(trimmed)
    cache_dir = cache_root / cache_key
    cache_dir.mkdir(parents=True, exist_ok=True)

    index = read_index(cache_dir)
    indexed_file = index.get("file")
    if indexed_file:
        indexed_path = Path(indexed_file)
        if indexed_path.exists():
            return BilibiliAudio(
                file=str(indexed_path),
                title=index.get("title") or _title_from_file(indexed_path),
                source_url=index.get("source_url") or trimmed,
                cache_key=cache_key,
                cover_file=_cover_file_from_index(index, cache_dir),
                cover_url=index.get("cover_url"),
                from_cache=True,
            )

    existing_audio = find_audio_files(cache_dir)
    if existing_audio:
        path = existing_audio[0]
        audio = BilibiliAudio(
            file=str(path),
            title=_title_from_file(path),
            source_url=trimmed,
            cache_key=cache_key,
            cover_file=str(covers[0]) if (covers := find_cover_files(cache_dir)) else None,
            cover_url=index.get("cover_url"),
            from_cache=True,
        )
        write_index(cache_dir, {**asdict(audio), "updated_at": int(time.time())})
        return audio

    start_ts = time.time()
    cmd = [
        "yutto",
        trimmed,
        "--no-danmaku",
        "--audio-only",
        "--save-cover",
        "--dir",
        str(cache_dir),
        "--no-color",
        "--no-progress",
    ]

    env = os.environ.copy()
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})

    try:
        proc = subprocess.run(
            cmd,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("yutto is not installed or is not available in PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"yutto timed out after {timeout} seconds") from exc
    except subprocess.CalledProcessError as exc:
        output = exc.stderr or exc.stdout or ""
        raise RuntimeError(f"yutto failed:\n{output}") from exc

    candidates = find_audio_files(cache_dir, since=start_ts) or find_audio_files(cache_dir)
    if not candidates:
        output = proc.stdout if "proc" in locals() and proc.stdout else ""
        raise RuntimeError("No audio file was found in cache after yutto finished.\n" + output)

    path = candidates[0]
    cover_candidates = find_cover_files(cache_dir, since=start_ts) or find_cover_files(cache_dir)
    audio = BilibiliAudio(
        file=str(path),
        title=_title_from_file(path),
        source_url=trimmed,
        cache_key=cache_key,
        cover_file=str(cover_candidates[0]) if cover_candidates else None,
        from_cache=False,
    )
    write_index(cache_dir, {**asdict(audio), "updated_at": int(time.time())})
    return audio


def download_bilibili_audio(url: str, cache_root: str | os.PathLike[str] = "cache") -> str:
    return download_bilibili_audio_info(url, cache_root=cache_root).file
