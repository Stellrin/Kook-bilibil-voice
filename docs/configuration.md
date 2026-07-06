# 配置说明

BiliKook 会在启动时读取项目根目录下的 `.env` 文件。系统环境变量优先级更高：如果同名变量已经存在，`.env` 中的值不会覆盖它。

## 基本用法

复制示例文件：

```powershell
Copy-Item .env.example .env
```

然后编辑 `.env`：

```ini
KOOK_TOKEN=your-kook-bot-token
FFMPEG_BIN=ffmpeg
BILIKOOK_CACHE_DIR=cache
BILIKOOK_CACHE_MAX_MB=2048
BILIKOOK_IDLE_TIMEOUT_SECONDS=300
BILIKOOK_DEFAULT_VOLUME=0.4
BILIKOOK_REQUEST_TIMEOUT_SECONDS=15
BILIKOOK_PLAYER_CARD_REFRESH_SECONDS=10
```

`.env` 只应该保存在本地，不要提交真实 token。

## 配置项

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `KOOK_TOKEN` | 必填 | KOOK 机器人 token。 |
| `BOT_TOKEN` | 无 | 兼容旧配置；仅当 `KOOK_TOKEN` 未设置时使用。 |
| `FFMPEG_BIN` | `ffmpeg` | ffmpeg 可执行文件名称或绝对路径。 |
| `BILIKOOK_CACHE_DIR` | `cache` | Bilibili 音频缓存目录；相对路径会按项目根目录解析。 |
| `BILIKOOK_CACHE_MAX_MB` | `2048` | 缓存最大容量，单位 MB；大于 0 时会在下载后清理最旧的缓存文件。 |
| `BILIKOOK_IDLE_TIMEOUT_SECONDS` | `300` | 队列为空后等待多久自动结束播放器并离开语音频道；`0` 表示不按空闲时间退出。 |
| `BILIKOOK_DEFAULT_VOLUME` | `0.4` | 默认播放音量，`1.0` 为原始音量；运行时会限制在 `0.0` 到 `2.0` 之间。 |
| `BILIKOOK_REQUEST_TIMEOUT_SECONDS` | `15` | KOOK 语音 API 请求超时时间，单位秒。 |
| `BILIKOOK_PLAYER_CARD_REFRESH_SECONDS` | `10` | 播放器消息卡片自动刷新间隔，单位秒；`0` 或负数表示关闭自动刷新。 |

## 运行时依赖

- `ffmpeg`：必须可用，否则机器人启动会失败。
- `yutto`：必须可用，否则机器人启动会失败。它用于下载和解析 Bilibili 音频。

## 敏感信息

`.gitignore` 已忽略 `.env`。如果 token 曾经被提交到仓库，应该立刻在 KOOK 开放平台重置，并更新本地 `.env`。
