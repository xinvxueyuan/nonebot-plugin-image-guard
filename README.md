# nonebot-plugin-image-guard

群图片 / 表情包守卫：在**指定群**里监控图片与表情包消息，命中已登记指纹的自动撤回。
超管在群里**引用一条图片消息**即可登记或删除规则，不用改配置、不用重启。

- 适配器：OneBot V11（`nonebot-adapter-onebot>=2.4.6`）
- Python：>= 3.11（Pillow 13 不支持 3.10）
- 数据：sqlite，由 `nonebot-plugin-localstore` 落在插件数据目录下的 `guard.sqlite3`

## 前置条件

> **Bot 必须是目标群的管理员，否则撤回一定失败。**
> `delete_msg` 没有管理员权限会抛错，插件只记一条 warning，不重试、不刷屏。
> 另外 QQ 对**超过 2 分钟**的消息不允许撤回，这类漏网同样只会出现在日志里。

- 目标群必须写进 `IMAGE_GUARD_GROUPS`；**留空 = 插件完全不工作**（宁可不动，也不误伤全群）。
- 执行 `添加` / `删除` 的人必须在 NoneBot 的 `SUPERUSERS` 里（按 `str(user_id)` 精确匹配），
  普通群员发命令只会收到「仅超级用户」。

## 安装

### 作为 git 子模块接入宿主（生产用法）

```bash
# 在宿主仓库根目录
git submodule add https://github.com/xinvxueyuan/nonebot-plugin-image-guard.git \
  vendor/nonebot-plugin-image-guard
```

宿主 `pyproject.toml` 的 `[tool.nonebot]` 里追加一行（保留原有条目）：

```toml
[tool.nonebot]
plugin_dirs = ["src/plugins", "vendor/nonebot-plugin-image-guard/src/plugins"]
```

子模块必须钉在合并后的 SHA 上，不要跟分支漂。

### 本地开发

```bash
uv sync --group dev
```

## 配置

写在宿主的 `.env` / `.env.dev` 里（键名大小写不敏感，前缀固定 `IMAGE_GUARD_`）：

```dotenv
# 必填：生效的群号（JSON 数组）。留空 = 插件完全不工作
IMAGE_GUARD_GROUPS=[1094538078]

# 谁能执行添加/删除：NoneBot 内置配置，不是本插件的键
SUPERUSERS=["123456789"]

# 命令词根，默认「守卫」
IMAGE_GUARD_CMD=守卫

# 匹配阈值（默认值，通常不用改）
IMAGE_GUARD_HAM_MAX=8
IMAGE_GUARD_PIXEL_MIN=0.90
IMAGE_GUARD_SCORE_MIN=0.90

# 动图抽检帧数与覆盖率门槛
IMAGE_GUARD_MAX_FRAMES=6
IMAGE_GUARD_MIN_FRAME_COVERAGE=0.5
```

全部配置项：

| 配置 | 默认 | 说明 |
|---|---|---|
| `IMAGE_GUARD_GROUPS` | `[]` | 生效群号集合，**必填**；空集合时插件不下载、不判定、不撤回 |
| `IMAGE_GUARD_CMD` | `守卫` | 命令词根 |
| `IMAGE_GUARD_HAM_MAX` | `8` | dHash 汉明距离上限（64 bit）；同图重编码通常 0~4，不同图通常 20+ |
| `IMAGE_GUARD_PIXEL_MIN` | `0.90` | 32×32 灰度 L1 相似度下限（硬门槛） |
| `IMAGE_GUARD_ASPECT_TOL` | `0.08` | 宽高比相对偏差上限（硬门槛，挡裁切图） |
| `IMAGE_GUARD_SIZE_TOL` | `0.35` | 字节数相对偏差上限（只进加权分，不是硬门槛） |
| `IMAGE_GUARD_SCORE_MIN` | `0.90` | 加权总分下限 |
| `IMAGE_GUARD_MAX_FRAMES` | `6` | 动图最多抽检帧数（含首帧），范围 1~30 |
| `IMAGE_GUARD_MIN_FRAME_COVERAGE` | `0.5` | 命中帧占来图帧数的比例下限，防「只有一帧碰巧像」 |
| `IMAGE_GUARD_W_HASH` / `_W_PIXEL` / `_W_SIZE` / `_W_ASPECT` | `0.45` / `0.35` / `0.10` / `0.10` | 加权分权重，代码按总和归一，不必手动凑 1.0 |
| `IMAGE_GUARD_MAX_BYTES` | `20971520` | 单张图下载上限（20 MB），超限直接跳过 |
| `IMAGE_GUARD_TIMEOUT_SECONDS` | `8.0` | 下载超时（秒） |
| `IMAGE_GUARD_MAX_PIXELS` | `40000000` | 解码前的像素预算，挡「小文件大像素」的压缩炸弹 |

## 命令

| 命令 | 前置 | 行为 |
|---|---|---|
| `守卫 添加 [备注]` | **引用**一条含图片的消息 | 计算被引用图的指纹并入库；重复添加返回「已经在守了」 |
| `守卫 删除` | **引用**一条含图片的消息 | 先按 sha256 精确命中删除；否则用匹配器在本群规则里找，唯一命中才删，多条会提示先用 `守卫 列表` 看 id |
| `守卫 列表` | 无 | 列出本群规则：`#id 尺寸 体积 备注` |
| `守卫 状态` | 无 | 打印当前阈值与权重 |

用法示例：

1. 群里发一张要禁的图（或表情包）；
2. 超管**引用**它，发送 `守卫 添加 广告图`；
3. 之后任何人再发同一张图（含重编码、缩放、同款表情包），消息会被撤回；
4. 不想守了，**引用**这张图发 `守卫 删除`。

命令走 NoneBot 的 `COMMAND_START`：默认前缀是 `/`，即 `/守卫 列表`；
若 `COMMAND_START` 里包含空串（`["", "/"]`），直接发 `守卫 列表` 也可以。
命令 matcher 的 priority 比自动撤回更高，所以「引用图片 + 发命令」不会被自己的撤回逻辑抢走。

## 判定逻辑

收到群消息后先过三道闸门，任何一道不过就直接返回，不产生下载：

1. 群号不在 `IMAGE_GUARD_GROUPS` → 返回；
2. 本群没有任何规则（一次带索引的 sqlite 查询）→ 返回；
3. 消息里没有 `image` / `mface` 段 → 返回。

过闸后取图片字节（httpx，`follow_redirects=True`，超时 8 s，体积上限 20 MB，解码前校验像素预算），
然后按下面的顺序判定：

- **sha256 快路径**：字节完全相同 → 直接命中，不计算任何相似度。
- **多帧指纹**：其余情况逐帧计算 64 bit dHash（9×8 灰度相邻比较）与 32×32 灰度像素；
  GIF / 表情包等距抽检最多 `MAX_FRAMES=6` 帧（首帧必含），静态图天然只有 1 帧。
- **硬门槛**：最佳帧对的汉明距离 ≤ `HAM_MAX`、像素 L1 相似度 ≥ `PIXEL_MIN`、
  宽高比相对偏差 ≤ `ASPECT_TOL`，三者全过才继续算分。
- **加权总分**：`0.45 × hash 相似度 + 0.35 × 像素相似度 + 0.10 × 体积相似度 + 0.10 × 比例相似度`
  （权重按总和归一）≥ `SCORE_MIN`。体积只影响分数，不是硬门槛——同图压到 1/3 体积仍能命中。
- **帧覆盖率**：命中帧数 / 来图帧数 ≥ `MIN_FRAME_COVERAGE`（默认 0.5）。
  4 帧动图里只有 1 帧像（覆盖率 0.25）不撤回；静态图覆盖率恒为 1.0。
- **纯色图只认 sha256**：`flat` 帧不参与模糊比对，避免两张纯白图互相命中。

表情包（`mface`）按协议端给的 `url` 下载（LLBot 给的是 `raw300.gif`，Pillow 取帧比对）；
`emoji_id` 为空时协议端会拼出畸形 URL，插件直接跳过，不下载、不误判。
图片段只有 `file` 没有 `url` 时走 `get_image` 兜底换 URL，失败同样跳过。

## 开发

```bash
uv sync --group dev

uv run pytest -q -p no:cacheprovider          # 单测
uv run ruff check src/ tests/ scripts/         # lint
uv run ruff format --check src/ tests/         # 格式
uv run pyright                                  # 类型
uv run python scripts/mutation_check.py        # 变异门禁，期望 === 捕获 10/10 ===
```

CI（`.github/workflows/ci.yml`）三个 job：`lint`（ruff check + ruff format --check + pyright）、
`pytest`、`mutation gate`（30 分钟超时）。三个全绿才合并。

## 已知限制

- 撤回依赖管理员权限与 2 分钟时限，超出范围只能记日志。
- 精确到「同一张图的变体」（重编码 / 缩放 / 同款表情包）；裁切超过 8% 宽高比、或内容改动较大时不命中，
  这是刻意的取舍——宁可漏，不可误伤。
- 只支持 OneBot V11 群消息；私聊、频道消息不处理。
