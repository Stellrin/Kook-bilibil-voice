# BiliKook

BiliKook 是一个面向 KOOK 语音频道的轻量点歌机器人。它可以从 Bilibili 视频提取音频并缓存到本地，再通过 ffmpeg 推流到 KOOK 语音频道。

这个项目适合把 KOOK 服务器里的语音频道变成一个简单的共享播放队列：成员在文字频道发起点歌，机器人自动进入语音频道播放，并为每个服务器维护独立队列。

## 功能概览

- Bilibili 链接或关键词点歌，关键词会自动播放搜索结果的第一个视频
- 已下载音频支持缓存命中复用
- 每个服务器独立播放队列
- 在文字频道显示带封面的播放器面板，支持按钮暂停、继续和跳过/停止
- 支持跳过、暂停、继续、跳转、音量、移除和清空队列
- 使用 `.env` 管理 token 和运行参数，避免把敏感信息写进代码

## 快速开始

需要 Python 3.10+，并确保 `ffmpeg` 可用。Bilibili 点歌依赖 `yutto`，它已写入 `requirements.txt`。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

编辑 `.env`，至少填入 KOOK 机器人 token：

```ini
KOOK_TOKEN=你的机器人 token
```

启动机器人：

```powershell
python main.py
```

启动时会同时检查 `ffmpeg` 和 `yutto` 是否可用；任意一个缺失时机器人都会停止启动。

## 文档

- [配置说明](docs/configuration.md)
- [机器人命令](docs/commands.md)

## 许可证

本项目使用 [MIT License](LICENSE)。
