import hashlib
import html
import json
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener

from storage.cache import find_audio_files, read_index, write_index

BILIBILI_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
BILIBILI_SEARCH_URL = "https://api.bilibili.com/x/web-interface/wbi/search/type"
BILIBILI_BANGUMI_URL = "https://www.bilibili.com/bangumi/play/{episode_id}"
BILIBILI_VIDEO_URL = "https://www.bilibili.com/video/{bvid}"
BILIBILI_ID_RE = re.compile(r"^(BV[a-zA-Z0-9]+|av\d+|ep\d+|ss\d+|md\d+)$")
BILIBILI_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
    "Accept": "application/json, text/plain, */*",
}
BILIBILI_WBI_MIXIN_KEY_TABLE = [
    46,
    47,
    18,
    2,
    53,
    8,
    23,
    32,
    15,
    50,
    10,
    31,
    58,
    3,
    45,
    35,
    27,
    43,
    5,
    49,
    33,
    9,
    42,
    19,
    29,
    28,
    14,
    39,
    12,
    38,
    41,
    13,
    37,
    48,
    7,
    16,
    24,
    55,
    40,
    61,
    26,
    17,
    0,
    1,
    60,
    51,
    30,
    4,
    22,
    25,
    54,
    21,
    56,
    59,
    6,
    63,
    57,
    62,
    11,
    36,
    20,
    34,
    44,
    52,
]


@dataclass(frozen=True)
class BilibiliAudio:
    file: str
    title: str
    source_url: str
    cache_key: str
    cover_file: str | None = None
    cover_url: str | None = None
    from_cache: bool = False


@dataclass(frozen=True)
class BilibiliSearchResult:
    bvid: str
    title: str
    url: str
    author: str = ""
    duration: str = ""
    play_count: int = 0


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


def looks_like_url(text: str) -> bool:
    value = extract_kmd_url(text or "").strip()
    if not value:
        return False

    if BILIBILI_ID_RE.match(value):
        return True

    if re.search(r"https?://", value, re.IGNORECASE):
        return True

    parsed = urlparse(value if "://" in value else "https://" + value)
    host = (parsed.netloc or "").lower()
    return host.endswith("bilibili.com") or host.endswith("b23.tv")


def trim_bilibili_url(url: str) -> str:
    """
    Normalize a Bilibili URL for cache lookup and yutto.
    """
    if not url:
        return url

    url = extract_kmd_url(url).strip()
    if BILIBILI_ID_RE.match(url):
        if url.startswith(("ep", "ss", "md")):
            return BILIBILI_BANGUMI_URL.format(episode_id=url)
        return BILIBILI_VIDEO_URL.format(bvid=url)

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


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    return html.unescape(re.sub(r"<[^>]+>", "", str(value))).strip()


def _to_int(value) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _request_json(opener, url: str, timeout: int) -> dict:
    request = Request(url, headers=BILIBILI_HEADERS)
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _file_stem_from_url(url: str) -> str:
    filename = urlparse(url).path.rsplit("/", 1)[-1]
    return filename.split(".", 1)[0]


def _get_wbi_mixin_key(opener, timeout: int) -> str:
    payload = _request_json(opener, BILIBILI_NAV_URL, timeout)
    wbi_img = (payload.get("data") or {}).get("wbi_img") or {}
    raw_key = _file_stem_from_url(wbi_img.get("img_url") or "") + _file_stem_from_url(
        wbi_img.get("sub_url") or ""
    )
    if not raw_key:
        raise RuntimeError("Bilibili WBI key is unavailable")
    return "".join(raw_key[index] for index in BILIBILI_WBI_MIXIN_KEY_TABLE if index < len(raw_key))[:32]


def _signed_wbi_query(params: dict, mixin_key: str) -> str:
    clean_params = {key: re.sub(r"[!'()*]", "", str(value)) for key, value in params.items()}
    clean_params["wts"] = str(int(time.time()))
    query = urlencode(sorted(clean_params.items()))
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    return f"{query}&w_rid={w_rid}"


def search_bilibili_videos(keyword: str, page: int = 1, timeout: int = 15) -> list[BilibiliSearchResult]:
    keyword = (keyword or "").strip()
    if not keyword:
        raise ValueError("搜索关键词不能为空")

    try:
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        query = _signed_wbi_query(
            {"search_type": "video", "keyword": keyword, "page": max(1, int(page))},
            _get_wbi_mixin_key(opener, timeout),
        )
        payload = _request_json(opener, f"{BILIBILI_SEARCH_URL}?{query}", timeout)
    except HTTPError as exc:
        raise RuntimeError(f"Bilibili 搜索失败，HTTP {exc.code}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"Bilibili 搜索失败: {exc}") from exc

    if payload.get("code") != 0:
        message = payload.get("message") or payload.get("msg") or "unknown error"
        raise RuntimeError(f"Bilibili 搜索失败: {message}")

    data = payload.get("data") or {}
    items = data.get("result") or []
    results: list[BilibiliSearchResult] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        bvid = str(item.get("bvid") or "").strip()
        if not bvid:
            continue
        results.append(
            BilibiliSearchResult(
                bvid=bvid,
                title=_strip_html(item.get("title")) or bvid,
                url=BILIBILI_VIDEO_URL.format(bvid=bvid),
                author=str(item.get("author") or "").strip(),
                duration=str(item.get("duration") or "").strip(),
                play_count=_to_int(item.get("play")),
            )
        )
    return results


def search_first_bilibili_video(keyword: str, timeout: int = 15) -> BilibiliSearchResult:
    results = search_bilibili_videos(keyword, timeout=timeout)
    if not results:
        raise LookupError(f"未找到与“{keyword}”相关的 B 站视频")
    return results[0]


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
