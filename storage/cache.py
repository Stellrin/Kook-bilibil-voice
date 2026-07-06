import json
import os
from pathlib import Path
from typing import Iterable


AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".opus", ".ogg")
INDEX_FILE = "index.json"


def read_index(cache_dir: Path) -> dict:
    index_path = cache_dir / INDEX_FILE
    if not index_path.exists():
        return {}

    try:
        return json.loads(index_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def write_index(cache_dir: Path, data: dict) -> None:
    index_path = cache_dir / INDEX_FILE
    index_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def find_audio_files(cache_dir: Path, since: float | None = None) -> list[Path]:
    if not cache_dir.exists():
        return []

    files: list[Path] = []
    for path in cache_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in AUDIO_EXTS:
            continue
        if since is None or path.stat().st_mtime >= since - 1:
            files.append(path)

    return sorted(files, key=lambda item: item.stat().st_mtime, reverse=True)


def _resolve_existing_paths(paths: Iterable[str | os.PathLike[str]] | None) -> set[Path]:
    protected: set[Path] = set()
    for value in paths or []:
        try:
            path = Path(value).expanduser()
            if path.exists():
                protected.add(path.resolve())
        except (OSError, TypeError, ValueError):
            continue
    return protected


def cleanup_cache(
    cache_root: str | os.PathLike[str],
    max_bytes: int,
    protected_paths: Iterable[str | os.PathLike[str]] | None = None,
) -> int:
    cache_root = Path(cache_root).expanduser().resolve()
    if max_bytes <= 0 or not cache_root.exists():
        return 0

    protected = _resolve_existing_paths(protected_paths)
    files = [path for path in cache_root.rglob("*") if path.is_file()]
    total = sum(path.stat().st_size for path in files)
    if total <= max_bytes:
        return 0

    removed = 0
    for path in sorted(files, key=lambda item: item.stat().st_mtime):
        if path.name == INDEX_FILE:
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in protected:
            continue

        try:
            size = path.stat().st_size
            path.unlink()
            total -= size
            removed += 1
        except OSError:
            continue
        if total <= max_bytes:
            break

    for directory in sorted(cache_root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        if directory.is_dir():
            try:
                directory.rmdir()
            except OSError:
                pass

    return removed
