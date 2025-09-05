from urllib.parse import urlparse
import os
import subprocess
import shutil
import time
import re

def trim_bilibili_url(url: str) -> str:
    """
    将类似 https://www.bilibili.com/video/BV1gQetekE5P/?spm=... 的链接
    截断为 https://www.bilibili.com/video/BV1gQetekE5P
    也会处理类似 kmd 链接被包裹的情况：[...](url)
    """
    from urllib.parse import urlparse
    if not url:
        return url
    # 处理被 kmd 包裹的情况
    if 'http' in url and '[' in url and ']' in url:
        url = url.split('[')[1].split(']')[0]
    url = url.strip()
    parsed = urlparse(url)
    if not parsed.scheme:
        # 若没有 scheme，默认加上 https
        url = 'https://' + url
        parsed = urlparse(url)
    # 保留 scheme + netloc + path，去掉末尾斜杠与所有查询/片段
    cleaned = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
    return cleaned

def download_bilibili_audio(url: str) -> str:
    """
    下载 B 站音频到项目下的 cache/<视频ID> 文件夹，返回本地文件路径。
    可能会抛出异常以便上层处理。
    """

    trimmed = trim_bilibili_url(url)
    if not trimmed:
        raise ValueError("empty url")

    root = os.path.dirname(__file__)
    base_cache_dir = os.path.join(root, "cache")
    os.makedirs(base_cache_dir, exist_ok=True)

    # 尝试从 URL 路径中提取 BV / av / ep 标识，作为二级目录名
    parsed = urlparse(trimmed)
    segments = [s for s in parsed.path.strip("/").split("/") if s]
    folder_name = None
    if segments:
        # 倒序查找，优先匹配 BVxxxx / av123 / ep123 等常见格式
        for seg in reversed(segments):
            if re.match(r'^(BV[a-zA-Z0-9]+|av\d+|ep\d+)$', seg):
                folder_name = seg
                break
        if not folder_name:
            # 若没匹配到上述格式，使用最后一段作为兜底目录名
            folder_name = segments[-1]
    else:
        folder_name = parsed.netloc.replace(":", "_")

    cache_dir = os.path.join(base_cache_dir, folder_name)
    os.makedirs(cache_dir, exist_ok=True)

    # 记录开始时间，用于在下载后识别新文件
    start_ts = time.time()

    # 调用 yutto 下载（将输出目录设为 cache/<id>）
    # 备注：若 yutto 的 CLI 参数与此处不符，请参考 https://yutto.nyakku.moe/guide/cli/basic 调整
    cmd = ["yutto", trimmed, "--no-danmaku", "--audio-only", "--dir", cache_dir, "--no-color", "--no-progress"]

    # 在 Windows 上有时子进程内的打印包含 emoji，导致 colorama 写入主终端时报 gbk 编码错误
    env = os.environ.copy()
    env.update({
        'PYTHONIOENCODING': 'utf-8',
        'PYTHONUTF8': '1'
    })

    try:
        proc = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    except FileNotFoundError:
        raise RuntimeError("yutto 未安装或不在 PATH 中，请参考 https://yutto.nyakku.moe/guide/cli/basic 进行安装和配置")
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"yutto 运行失败，错误信息:\n{e.stderr or e.stdout}")

    # 查找下载产生的音频文件（按修改时间选择最新的）
    audio_exts = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".opus", ".ogg")
    candidates = []
    for fname in os.listdir(cache_dir):
        fpath = os.path.join(cache_dir, fname)
        if os.path.isfile(fpath) and fname.lower().endswith(audio_exts):
            if os.path.getmtime(fpath) >= start_ts - 1:
                candidates.append((os.path.getmtime(fpath), fpath))

    # 如果没有在时间窗口内找到，退回到选取目录中最新的音频文件
    if not candidates:
        for fname in os.listdir(cache_dir):
            fpath = os.path.join(cache_dir, fname)
            if os.path.isfile(fpath) and fname.lower().endswith(audio_exts):
                candidates.append((os.path.getmtime(fpath), fpath))

    if not candidates:
        stdout = proc.stdout if "proc" in locals() and proc.stdout else ""
        raise RuntimeError("未在 cache 目录找到下载的音频文件。yutto 输出:\n" + stdout)

    candidates.sort(reverse=True)
    return candidates[0][1].replace('\\', '/')

def get_display_name(path_or_url: str) -> str:
    """
    返回路径或 URL 的最后文件名，尽量避免显示整串地址。
    例如:
      - 本地路径 -> os.path.basename
    """
    if not path_or_url:
        return ''
    s = path_or_url.strip()

    if os.path.exists(s):
        return os.path.basename(s)

    # 兜底：取最后一段
    return os.path.basename(s)